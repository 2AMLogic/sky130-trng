#!/usr/bin/env python3
"""Place and route `trng_digital` (DR-0004 digital section) and gather
physical sign-off evidence -- issues #166 and #702.

Chain (every step shells out to `klt ... --format json`, same plumbing as
`sim/digital-synthesis/harness/synthesize-and-verify.py`). `--target` (default
`depth2`, the two-word production design; `fourword` is the retired macro)
selects the request, the tool pins and the committed macro directory
(`sim/bin/digital_targets.py`):

1. Tool/PDK/input pin check against the target's `tool-pins.json`
   (a drifted tool is a hard stop unless `--allow-tool-drift`, which marks
   the record): the PDK build, the input netlist digest, the RTL digest the
   pinned synthesis record carries and, where the pins name it, the committed
   RTL itself.
2. `klt place-and-route <request>` -- floorplan -> place -> CTS -> global/
   detailed route, with PDN/tap/filler (`power` block), post-route SPEF + SDF,
   and the flow's own 16-corner post-route sweep. The input netlist is the
   committed-by-digest, klt-equiv-proven 50 kHz-constrained synthesis netlist.
3. `klt drc --deck sky130` on the routed, standard-cell-merged GDS.
4. `klt extract --abstract-cells` (cell-level black boxes, DEF-derived top
   pins) + `klt lvs` against the routed as-built Verilog
   (`reference.form: gate-level-verilog`).
5. `klt sta` -- the SAME routed DEF + extracted SPEF analysed at every
   Liberty corner the pinned PDK ships for `sky130_fd_sc_hd`.
6. Routed-netlist functional co-simulation, reusing
   `sim/digital-synthesis/harness/gate_cosim.py` (FUNCTIONAL / UNIT_DELAY --
   NOT an SDF-timing simulation) against the normative model.
7. Negative controls: a pin-swapped and an instance-deleted routed netlist
   must FAIL LVS; a too-short clock period must produce setup violations in
   `klt sta`; an xor->and mutated routed netlist must FAIL co-simulation.
   A run whose controls do not fail refuses to mint a record.
8. Final-route electrical limits (issue #250): the SAME routed DEF + extracted
   SPEF is audited at every Liberty corner against the library max-slew /
   max-capacitance limits (`sim/digital-electrical-repair/analysis/
   final_route_audit.py`, a sibling OpenSTA session per corner; klt has no
   native check). This is a separately named verdict, `electrical_final_route`,
   required for overall success and for `--emit-record`. A missing or
   unsupported corner, a failed session, or any violation FAILS it; the
   other checks' results are preserved unchanged. The in-flow slew/cap
   columns remain global-route ESTIMATES and are labelled as such.
9. `--emit-record` publishes the macro under the target's layout directory
   (geometry and the tool reports, in git), stores the controls, audit and
   co-simulation transcripts in the artifact store as one private archive,
   and mints an append-only record under `sim/digital-pnr/records/`.

Needs: `klt` (pinned, see the target's tool-pins.json), an `openroad` on
`$PATH` (klt's own contract), iverilog, installed sky130A PDK
(`sim/pdk.json`'s pin). Run from anywhere; klt is invoked with cwd = repo
root because a containerised `openroad` wrapper mounts only `$PWD`.

    python3 sim/digital-pnr/harness/pnr-and-verify.py --emit-record
    python3 sim/digital-pnr/harness/pnr-and-verify.py --target fourword --emit-record
    python3 sim/digital-pnr/harness/pnr-and-verify.py --skip-flow   # reuse .klt/ outputs of the last run
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import shutil
import sys
import tempfile
from functools import partial
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "layout" / "bin"))
from _hashing import sha256_file  # noqa: E402
sys.path.insert(0, str(REPO_ROOT / "sim" / "bin"))
sys.path.insert(0, str(REPO_ROOT / "sim" / "digital-synthesis" / "harness"))

import gate_cosim  # noqa: E402
from _klt_common import (  # noqa: E402
    BuildError,
    libs_ref_of,
    pdk_find,
    pdk_root_of,
    rel,
    run_klt,
    write_json,
)
from evidence_paths import sanitize_paths  # noqa: E402
from evidence_record import mint_behavioral_record  # noqa: E402
from loadmod import load_module  # noqa: E402
from digital_targets import (  # noqa: E402
    DEFAULT_TARGET,
    MANIFEST_DIR,
    PRIVATE_EVIDENCE,
    add_target_argument,
    archive_files,
    stored_objects,
    target as resolve_target,
)

final_route_audit = load_module(
    "final_route_audit",
    REPO_ROOT / "sim" / "digital-electrical-repair" / "analysis" / "final_route_audit.py",
    register=True)
electrical = final_route_audit.E

FLOW_DIR = REPO_ROOT / "digital" / "flow" / "place-and-route"
RTL = REPO_ROOT / "digital" / "rtl" / "trng_digital.v"
# The default target's request, pins, scratch and committed macro directory.
# main() re-resolves all four from --target; a study --request overrides
# REQUEST and KLT_OUT only.
_DEFAULT = resolve_target(DEFAULT_TARGET)
REQUEST = _DEFAULT.request_path
PINS = _DEFAULT.tool_pins_path
KLT_OUT = _DEFAULT.klt_out
LAYOUT_DIR = _DEFAULT.layout_path
TOP = "trng_digital"
DEFAULT_SEED = 20260905

sha256 = partial(sha256_file, prefix=True)


def _constrained(synth_rec: dict) -> dict:
    cfgs = [c for c in synth_rec["configs"] if c.get("label") == "50khz-constrained"]
    if len(cfgs) != 1:
        raise KeyError("the synthesis record has no single 50khz-constrained config")
    return cfgs[0]


def _prefixed(digest: str) -> str:
    return digest if digest.startswith("sha256:") else "sha256:" + digest


def synthesis_rtl_hash(synth_rec: dict) -> str:
    """The RTL digest a synthesis record pins, as ``sha256:<hex>``: the
    constrained config's ``netlist_content_hash_input`` (klt's synthesize
    input digest, the shape of the 2026-09 records) or, when the record has
    none, its top-level ``rtl_sha256`` (the 2026-12 replay records spell it
    bare). Both are the SHA-256 of the RTL the mapped netlist was synthesized
    from."""
    return _prefixed(_constrained(synth_rec).get("netlist_content_hash_input")
                     or synth_rec["rtl_sha256"])


def synthesis_netlist_hash(synth_rec: dict) -> str | None:
    """The mapped 50 kHz-constrained netlist file digest the synthesis record
    carries (``sha256:<hex>``), or None when the record predates the field."""
    h = _constrained(synth_rec).get("netlist_sha256")
    return h and _prefixed(h)


def annotation_summary(sta_rows: list[dict]) -> str:
    """SPEF annotation of the STA sweep in one phrase; per corner when the
    corners disagree."""
    pairs = sorted({(r["spef_annotation"]["design_nets_annotated"],
                     r["spef_annotation"]["design_nets_total"]) for r in sta_rows})
    if len(pairs) == 1:
        return f"{pairs[0][0]}/{pairs[0][1]} design nets annotated"
    return "per corner: " + ", ".join(
        f"{r['corner']} {r['spef_annotation']['design_nets_annotated']}/"
        f"{r['spef_annotation']['design_nets_total']}" for r in sta_rows) + " design nets annotated"


def stored_clashes(committed: list, artifacts: list, manifest_dir) -> list:
    """``committed`` paths whose bytes are already in the artifact store (a
    committed manifest names them) or are about to be (this run's
    ``artifacts``). Committed and stored must stay disjoint: committing a
    stored object fails ``sim/bin/check_artifact_manifests.py``."""
    stored = stored_objects(manifest_dir)
    stored |= {(sha256_file(p), p.stat().st_size) for p in artifacts}
    return [str(p) for p in committed if (sha256_file(p), p.stat().st_size) in stored]


def run_klt_cwd(klt, args, env):
    return run_klt(args, env=env, cwd=REPO_ROOT, klt=klt)


def gz_copy(src: Path, dst: Path) -> None:
    # mtime=0 + fixed name -> byte-stable gzip for a given input
    with open(src, "rb") as fi, open(dst, "wb") as raw, \
            gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0,
                          compresslevel=9) as fo:
        shutil.copyfileobj(fi, fo)


def electrical_check(deff, spef, request_path, corners, log_dir, env, audit=None) -> dict:
    """Run the final-route Liberty slew/capacitance audit and return
    ``{"ok": bool, "audit": <electrical-audit dict>}``.

    ok is True only for a ``clean`` reduction (every expected corner audited,
    all counts zero). An audit that raises is recorded as ``incomplete`` with
    the error -- it never becomes zero violations. ``audit`` is injectable
    for tests.
    """
    audit = audit or final_route_audit.audit
    try:
        res = audit(deff, spef, request_path, corners, log_dir, env)
    except Exception as exc:  # diagnostics are kept; the verdict is a failure
        red = electrical.reduce_evidence(corners, None, "final")
        res = {"schema": "sky130-trng.electrical-audit/1", "error": f"{type(exc).__name__}: {exc}",
               "reduction": red, "corners": {}, "violators": {},
               "coverage_disclosure": final_route_audit.COVERAGE_DISCLOSURE}
    return {"ok": res["reduction"]["verdict"] == "clean", "audit": res}


def assemble_verdict(checks: dict, elec: dict) -> tuple[dict, bool]:
    """Combine the pre-existing check results (unchanged) with the separately
    named ``electrical_final_route`` verdict. Returns (verdict, all_ok)."""
    verdict = {**checks, "electrical_final_route": bool(elec["ok"])}
    return verdict, all(verdict.values())


def mutate_swap_pins(text: str) -> tuple[str, str]:
    """Swap the nets on pins A_N and B of the first nand2b instance whose two
    nets differ (an asymmetric cell, so a swap is a real wiring change)."""
    pat = re.compile(r"(sky130_fd_sc_hd__nand2b_\d+ \S+ \(\.A_N\()([^)]*)(\),\s*\.B\()([^)]*)(\))")
    for m in pat.finditer(text):
        if m.group(2) != m.group(4):
            new = (m.group(1) + m.group(4) + m.group(3) + m.group(2) + m.group(5))
            return text[:m.start()] + new + text[m.end():], \
                f"swapped A_N/B nets on one nand2b ({m.group(2)} <-> {m.group(4)})"
    raise SystemExit("error: no swappable nand2b instance found for the LVS negative control")


def mutate_delete_instance(text: str) -> tuple[str, str]:
    m = re.search(r"\n sky130_fd_sc_hd__nor2_1 (\S+) \([^;]*\);", text)
    if not m:
        raise SystemExit("error: no nor2_1 instance found for the LVS negative control")
    return text[:m.start()] + text[m.end():], f"deleted nor2_1 instance {m.group(1)}"


SUBSTRATE_PIN = "VNB"   # substrate-only pin klt 0.8.0 keeps on abstracted standard-cell stubs


def rail_connectivity(lvs: dict) -> dict:
    """Reduce klt's ``power_connectivity`` block of an abstract-cell LVS run
    over the supply rails; returns the tool's own status, the findings that
    are not about the substrate pin, and ``ok``.

    klt 0.8.0 keeps the substrate-only ``VNB`` pin on every abstracted
    standard cell and binds it to whatever conductor sits at the centre of
    its LEF box (klayout-tools#4571; measured in
    ``layout/trng_whole/verify/README.md``), so ``status`` reads ``mismatch``
    whatever the rails do. The rails are what this flow routes and what an
    abstract-cell extraction can see: a finding on any other pin fails, and
    so does a status that is neither ``match`` nor a ``mismatch`` explained
    entirely by ``VNB`` findings. Those are counted and disclosed here, in
    the record and in the report; the tool's block is never edited.
    """
    pc = lvs.get("power_connectivity") or {}
    findings = pc.get("findings") or []
    rails = [str(f.get("description", f))[:300] for f in findings if f.get("pin") != SUBSTRATE_PIN]
    status = pc.get("status")
    return {"status": status, "power_pins": pc.get("power_pins"),
            "rail_findings": rails, "substrate_pin_findings": len(findings) - len(rails),
            "ok": status == "match" or (status == "mismatch" and bool(findings) and not rails)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--klt", default=os.environ.get("KLT", "klt"))
    ap.add_argument("--pdk", default="sky130A")
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED)
    ap.add_argument("--skip-flow", action="store_true",
                    help="reuse the .klt/ outputs + saved response of a previous run "
                         "(fast iteration; --emit-record then records that the flow was reused)")
    ap.add_argument("--allow-tool-drift", action="store_true")
    ap.add_argument("--emit-record", action="store_true")
    ap.add_argument("--request", type=Path, default=None,
                    help="alternate klt place-and-route request (study runs, e.g. "
                         "sim/digital-floorplan-compaction/); klt writes its outputs under "
                         "<request dir>/.klt/place-and-route. Default: the committed request. "
                         "--emit-record is refused with a non-default request so production "
                         "geometry under layout/trng_digital/ is never replaced by a study run")
    ap.add_argument("--out-dir", type=Path, default=None,
                    help="write this run's report, klt responses, negative controls, verdict "
                         "and a gzipped copy of the routed artifacts here (kept even when a "
                         "step fails); default: nothing extra is written")
    add_target_argument(ap)
    args = ap.parse_args(argv)

    global REQUEST, KLT_OUT, PINS, LAYOUT_DIR
    tgt = resolve_target(args.target)
    REQUEST, PINS, LAYOUT_DIR = tgt.request_path, tgt.tool_pins_path, tgt.layout_path
    KLT_OUT = tgt.klt_out
    if args.request is not None:
        req = args.request.resolve()
        if req != REQUEST.resolve():
            if args.emit_record:
                print("error: --emit-record is refused with a non-default --request "
                      "(study runs must not replace committed geometry)", file=sys.stderr)
                return 2
            REQUEST = req
            KLT_OUT = req.parent / ".klt" / "place-and-route"
    out_dir = args.out_dir.resolve() if args.out_dir else None
    if out_dir:
        out_dir.mkdir(parents=True, exist_ok=True)

    def save(name, obj):
        if out_dir:
            write_json(out_dir / name, sanitize_paths(obj))

    for tool in (args.klt, "iverilog", "openroad"):
        if shutil.which(tool) is None:
            print(f"error: {tool!r} not found -- a missing tool is not evidence, "
                  "so nothing is minted", file=sys.stderr)
            return 2

    # One `klt pdk find` (the shared pdk_find, which also surfaces klt's
    # compatibility / broken_symlinks flags) answers both the root the
    # flow pins into $PDK_ROOT and the libs_ref the extract step needs --
    # the single-response contract libs_ref_of/pdk_root_of exist for. An
    # EMPTY $PDK_ROOT counts as unset, the same reading pdk_root() gives
    # it (issue #653 retired the double call + `in env` check here).
    env = {**os.environ, "PDK": args.pdk}
    pdk_info = pdk_find(args.pdk, env=env, klt=args.klt, cwd=REPO_ROOT)
    if not env.get("PDK_ROOT"):
        env["PDK_ROOT"] = pdk_root_of(pdk_info, pdk=args.pdk, klt=args.klt)
    libs_ref = libs_ref_of(pdk_info)

    pins = json.loads(PINS.read_text())
    request = json.loads(REQUEST.read_text())
    netlist_in = (REQUEST.parent / request["netlist"]).resolve()
    if not netlist_in.is_file():
        print(f"error: input netlist {rel(netlist_in)} is absent -- restore it from the "
              "artifact store (see this target's tool-pins.json) before routing; a missing "
              "input is not evidence, so nothing is minted", file=sys.stderr)
        return 2
    all_ok = True
    notes: list[str] = []

    # 1. pins ---------------------------------------------------------------
    drift = []
    if pdk_info["version"] != pins["open_pdks"]:
        drift.append(f"PDK {pdk_info['version']!r} != pinned {pins['open_pdks']!r}")
    if sha256(netlist_in) != pins["input_netlist_sha256"]:
        drift.append("input netlist sha256 != tool-pins.json input_netlist_sha256")
    synth_rec = json.loads((REPO_ROOT / pins["input_netlist_synthesis_record"]).read_text())
    if synthesis_rtl_hash(synth_rec) != pins["input_netlist_klt_content_hash"]:
        drift.append("synthesis record's RTL content hash != pinned")
    synth_netlist_hash = synthesis_netlist_hash(synth_rec)
    if synth_netlist_hash is not None and synth_netlist_hash != pins["input_netlist_sha256"]:
        drift.append("synthesis record's netlist sha256 != pinned input_netlist_sha256")
    rtl_hash = sha256(RTL)
    if "input_rtl_sha256" in pins and rtl_hash != pins["input_rtl_sha256"]:
        drift.append("digital/rtl/trng_digital.v sha256 != pinned input_rtl_sha256 "
                     "(the RTL changed after the netlist was synthesized)")

    # 2. place and route ----------------------------------------------------
    resp_saved = KLT_OUT / "last-response.json"
    if args.skip_flow:
        pnr = json.loads(resp_saved.read_text())
        notes.append("flow reused from an earlier run in this working tree (--skip-flow)")
    else:
        if KLT_OUT.exists():
            shutil.rmtree(KLT_OUT)
        pnr = run_klt_cwd(args.klt, ["place-and-route", str(REQUEST.relative_to(REPO_ROOT))], env)
        resp_saved.write_text(json.dumps(pnr))
    save("pnr-output.json", pnr)
    if out_dir and KLT_OUT.exists():
        # keep the per-stage OpenROAD logs/metrics/scripts with the run: the
        # scratch dir is wiped by the next run, and a congested or failed
        # route is only diagnosable from these.
        eng = out_dir / "pnr-engine"
        for src in sorted(KLT_OUT.rglob("*")):
            if src.is_file() and (src.suffix in (".tcl", ".log") or src.name.endswith(
                    "_metrics.json") or src.name == "invocation.json"):
                dst = eng / src.relative_to(KLT_OUT)
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
    prov = pnr["provenance"]
    if not prov["klt_version"] == pins["klt_version"]:
        drift.append(f"klt {prov['klt_version']!r} != pinned {pins['klt_version']!r}")
    if pnr["engine_version"] != pins["openroad"]:
        drift.append(f"openroad {pnr['engine_version']!r} != pinned {pins['openroad']!r}")
    if prov["klayout_version"] != pins["klayout"]:
        drift.append(f"klayout {prov['klayout_version']!r} != pinned {pins['klayout']!r}")
    if prov["input"]["content_hash"] != pins["input_netlist_sha256"]:
        drift.append("klt-recorded P&R input content_hash != pinned netlist sha256")
    if drift and not args.allow_tool_drift:
        print("error: tool/PDK/input drift vs tool-pins.json (use --allow-tool-drift "
              "to proceed and mark the record):\n  " + "\n  ".join(drift), file=sys.stderr)
        save("verdict.json", {"error": "tool drift", "drift": drift})
        return 2
    if pnr["status"] != "ok" or pnr["stage_reached"] != "route":
        print(f"error: P&R did not reach route: {pnr['status']}", file=sys.stderr)
        save("verdict.json", {"error": "P&R did not reach route", "status": pnr["status"],
                              "stage_reached": pnr.get("stage_reached"), "drift": drift})
        return 1

    gds = Path(pnr["gds_path"])
    deff = Path(pnr["def_path"])
    routed_v = Path(pnr["verilog_path"])
    spef = Path(pnr["spef_sta"]["spef_path"])
    sdf = Path(pnr["spef_sta"]["sdf_path"])

    work = Path(tempfile.mkdtemp(prefix="digital-pnr-"))

    # 3. DRC ----------------------------------------------------------------
    drc = run_klt_cwd(args.klt, ["drc", rel(gds), "--deck", "sky130"], env)
    drc_ok = drc["status"] == "clean" and drc["violation_count"] == 0
    all_ok &= drc_ok

    # 4. extract + LVS ------------------------------------------------------
    layout_spice = work / "trng_digital.layout.spice"
    ext = run_klt_cwd(args.klt, [
        "extract", rel(gds), "--deck", "sky130", "--top", TOP,
        "--abstract-cells", "sky130_fd_sc_hd__*",
        "--abstract-cell-lef", str(libs_ref / "sky130_fd_sc_hd" / "lef" / "sky130_fd_sc_hd.lef"),
        "--def-pins", rel(deff), "--def-net-names", "-o", str(layout_spice)], env)

    def lvs_request(ref_v: Path, name: str) -> dict:
        req = {"layout": {"netlist": str(layout_spice), "top": TOP},
               "reference": {"netlist": str(ref_v), "form": "gate-level-verilog",
                             "library": "sky130_fd_sc_hd", "top": TOP, "deck": "sky130"}}
        p = work / name
        p.write_text(json.dumps(req))
        return run_klt_cwd(args.klt, ["lvs", str(p)], env)

    lvs = lvs_request(routed_v, "lvs-request.json")
    rails = rail_connectivity(lvs)
    lvs_ok = lvs["status"] == "match" and lvs["error_count"] == 0 and rails["ok"]
    all_ok &= lvs_ok

    # 5. STA ----------------------------------------------------------------
    corners = [c["name"] for c in pnr["corners"]]
    cons = request["constraints"]

    def sta_request(period_ns, corner_list, name, io_delay_ns=None):
        c = {**cons, "clock_period_ns": period_ns}
        if io_delay_ns is not None:
            c["input_delay_ns"] = c["output_delay_ns"] = io_delay_ns
        req = {"def": str(deff), "spef": str(spef),
               "pdk": {"cell_library": "sky130_fd_sc_hd", "corners": corner_list},
               "constraints": c}
        p = work / name
        p.write_text(json.dumps(req))
        return run_klt_cwd(args.klt, ["sta", str(p)], env)

    sta = sta_request(cons["clock_period_ns"], corners, "sta-request.json")
    sta_rows = sta["corners"]
    sta_ok = (len(sta_rows) == len(corners)
              and all(r["timing_status"] == "constrained"
                      and r["setup_violation_count"] == 0
                      and r["hold_violation_count"] == 0 for r in sta_rows))
    all_ok &= sta_ok

    # 6. functional cosim on the routed netlist -----------------------------
    cosim = gate_cosim.run(routed_v, libs_ref, work / "cosim", args.seed)
    all_ok &= cosim["ok"]

    # 7. negative controls --------------------------------------------------
    routed_text = routed_v.read_text()
    controls = {}
    for label, mut in (("lvs-pin-swap", mutate_swap_pins),
                       ("lvs-instance-deleted", mutate_delete_instance)):
        txt, what = mut(routed_text)
        mv = work / f"{label}.v"
        mv.write_text(txt)
        r = lvs_request(mv, f"{label}-request.json")
        controls[label] = {"mutation": what, "status": r["status"],
                           "error_count": r["error_count"],
                           "detected": r["status"] != "match"}
    neg_sta = sta_request(
        1.0, ["tt_025C_1v80"], "sta-neg-request.json", io_delay_ns=0.2)["corners"][0]
    controls["sta-clock-period-1ns"] = {
        "mutation": "same routed DEF+SPEF at tt_025C_1v80, clock_period_ns 1.0 with IO delays 0.2 ns "
                    "(a 1 GHz target the routed design must miss; a 5000 ns clock with the "
                    "4000 ns IO delays unchanged was tried first and still passed, so it is not a valid control)",
        "worst_slack_ns": neg_sta["worst_slack_ns"],
        "setup_violation_count": neg_sta["setup_violation_count"],
        "detected": neg_sta["setup_violation_count"] > 0 and neg_sta["worst_slack_ns"] < 0}
    xor_text = routed_text.replace("sky130_fd_sc_hd__xor2_1 ", "sky130_fd_sc_hd__and2_1 ")
    n_xor = routed_text.count("sky130_fd_sc_hd__xor2_1 ")
    mv = work / "cosim-xor-to-and.v"
    mv.write_text(xor_text)
    neg_cosim = gate_cosim.run(mv, libs_ref, work / "cosim-neg", args.seed)
    controls["cosim-xor-to-and"] = {
        "mutation": f"{n_xor} xor2_1 instances replaced by and2_1 in the routed netlist",
        "mismatches": neg_cosim["mismatches"], "detected": not neg_cosim["ok"]}
    controls_ok = all(c["detected"] for c in controls.values())
    all_ok &= controls_ok

    # 8. final-route electrical limits ---------------------------------------
    # Runs on the very DEF/SPEF this run produced; logs are retained under
    # out_dir (or the scratch dir) before any verdict can refuse promotion.
    elec_log_dir = (out_dir / "electrical-audit") if out_dir else (work / "electrical-audit")
    elec = electrical_check(deff, spef, REQUEST, corners, elec_log_dir, env)
    ea = elec["audit"]
    ered = ea["reduction"]
    all_ok &= elec["ok"]

    # ---- report ------------------------------------------------------------
    L = []
    a = L.append
    a("## Configuration")
    a("")
    a(f"- target: `{tgt.name}` ({tgt.fifo_depth_words}-word FIFO design; macro published under "
      f"`{rel(LAYOUT_DIR)}`)")
    a(f"- request: `{rel(REQUEST)}` (floorplan {request['floorplan']}, io {request['io']}, "
      f"power {request['power']}, constraints {cons}, seed {request['seed']})")
    a(f"- input netlist: `{rel(netlist_in)}` sha256 `{sha256(netlist_in)}` (= klt's P&R "
      f"input content_hash `{prov['input']['content_hash']}`); synthesized from RTL sha256 "
      f"`{synthesis_rtl_hash(synth_rec)}` by `{pins['input_netlist_synthesis_record']}` "
      f"(committed `digital/rtl/trng_digital.v` hashes `{rtl_hash}`)")
    a(f"- klt `{prov['klt_version']}`, OpenROAD `{pnr['engine_version']}`, KLayout "
      f"`{prov['klayout_version']}`, iverilog `{cosim['iverilog_version']}`, PDK {pdk_info['variant']} "
      f"({pdk_info['version']}); liberty deck content_hash `{prov['deck']['content_hash']}`")
    if drift:
        a(f"- **TOOL DRIFT ALLOWED**: {'; '.join(drift)}")
    for n in notes:
        a(f"- note: {n}")
    a("")
    a("## Results")
    a("")
    a(f"- P&R: stage `{pnr['stage_reached']}`, die {pnr['die_area_um2']} um2, core "
      f"{pnr['core_area_um2']} um2, utilisation {pnr['utilization_pct']}%, wirelength "
      f"{pnr['wirelength_um']} um, std-cell instance area "
      f"{pnr['stages'][-1].get('instance_area_um2', 'n/a')}, route DRC {pnr['route_drc_violation_count']}, "
      f"antenna violations {pnr['antenna_violation_count']}")
    a(f"- DRC (`klt drc --deck sky130`): **{drc['status']}**, {drc['violation_count']} violations")
    a(f"- LVS (`gate-level-verilog` reference, cell-abstracted layout): **{lvs['status']}**, "
      f"{lvs['error_count']} errors")
    a(f"- Supply rails, klt `power_connectivity` over {rails['power_pins']}: tool status "
      f"`{rails['status']}`, findings on a rail pin {len(rails['rail_findings'])}, on the "
      f"substrate-only pin `{SUBSTRATE_PIN}` {rails['substrate_pin_findings']} -> rails each one "
      f"net: **{rails['ok']}** (the `{SUBSTRATE_PIN}` finding is the abstract-stub artefact of "
      "klayout-tools#4571; substrate continuity is not checked)")
    a(f"- Functional co-sim of the routed netlist: **{'PASS' if cosim['ok'] else 'FAIL'}** "
      f"({cosim['cycles']} cycles, {cosim['mismatches']} mismatches)")
    a("")
    a(f"### Post-route timing (routed DEF + extracted SPEF, {cons['clock_period_ns']} ns clock, "
      f"IO delay {cons['input_delay_ns']} ns)")
    a("")
    a("| corner | setup slack ns | hold slack ns | setup viol | hold viol | clock skew ns | max-slew viol (lib) | max-cap viol (lib) |")
    a("|---|---|---|---|---|---|---|---|")
    pnr_by = {c["name"]: c for c in pnr["corners"]}
    for r in sta_rows:
        pc = pnr_by.get(r["corner"], {})
        a(f"| {r['corner']} | {r['worst_slack_ns']} | {r['worst_hold_slack_ns']} | "
          f"{r['setup_violation_count']} | {r['hold_violation_count']} | {r.get('clock_skew_ns')} | "
          f"{pc.get('max_transition_violation_count_vs_library', pc.get('max_transition_violation_count'))} | "
          f"{pc.get('max_capacitance_violation_count_vs_library', pc.get('max_capacitance_violation_count'))} |")
    a("")
    a("(slew/cap columns are the in-flow `klt place-and-route` sweep's ESTIMATES from global-route "
      "parasitics and gate nothing; setup/hold are from `klt sta` with the extracted SPEF. The "
      "gating electrical check is the final-route section below.)")
    a("")
    a("### Final-route electrical limits (extracted SPEF; gating verdict `electrical_final_route`)")
    a("")
    a(f"- verdict: **{ered['verdict']}** ({ered['corners_audited']}/{ered['corners_expected']} expected "
      f"corners audited; max-slew violations {ered['totals']['max_slew']}, max-capacitance "
      f"violations {ered['totals']['max_capacitance']}, summed over corners)")
    if ea.get("error"):
        a(f"- audit error (no corner counted as clean): `{ea['error']}`")
    bad_cov = {k: v for k, v in ered["coverage"].items() if v != "audited"}
    if bad_cov:
        a(f"- corners NOT audited (fail the verdict): {bad_cov}")
    a("")
    a("| corner | status | max-slew viol | max-cap viol |")
    a("|---|---|---|---|")
    for cn in corners:
        pc = ea.get("corners", {}).get(cn, {})
        a(f"| {cn} | {pc.get('status', 'missing')} | "
          f"{pc.get('max_slew', {}).get('count', 'n/a')} | {pc.get('max_capacitance', {}).get('count', 'n/a')} |")
    a("")
    for line in ea.get("coverage_disclosure", []):
        a(f"- {line}")
    a("")
    a("### Negative controls")
    a("")
    for k, v in controls.items():
        a(f"- `{k}`: {v['mutation']} -> detected = **{v['detected']}**")
    a("")
    a("## What this record does and does not establish")
    a("")
    repair = ", ".join(f"`constraints.{k}` = {cons[k]}" for k in ("max_transition_ns", "max_capacitance_pf")
                       if k in cons) or "none (the request sets no slew or capacitance limit)"
    for line in COVERAGE:
        a(f"- {line.format(annotation=annotation_summary(sta_rows), repair=repair)}")
    body = "\n".join(L)
    print(body)

    verdict, all_ok = assemble_verdict(
        {"drc": drc_ok, "lvs": lvs_ok, "sta": sta_ok,
         "cosim": cosim["ok"], "negative_controls": controls_ok}, elec)
    print("\nverdict:", verdict, file=sys.stderr)
    if out_dir:
        (out_dir / "report.md").write_text(body + "\n")
        for k, v in (("drc", drc), ("extract", ext), ("lvs", lvs), ("sta", sta)):
            save(f"{k}-output.json", v)
        save("negative-controls.json", controls)
        save("electrical-audit.json", {**ea, "request": rel(REQUEST),
                                       "evidence_kind": "final-route (extracted SPEF), not a global-route estimate"})
        save("verdict.json", {"verdict": verdict, "tool_drift": drift, "notes": notes,
                              "request_sha256": sha256(REQUEST), "netlist_sha256": sha256(netlist_in),
                              "pdk": pdk_info, "gate_cosim": {k: v for k, v in cosim.items()
                                                              if k not in ("stimulus_path", "observations_path")}})
        shutil.copy2(REQUEST, out_dir / REQUEST.name)
        for src in (gds, deff, routed_v, spef, sdf):
            gz_copy(src, out_dir / (Path(src).name + ".gz"))

    if not args.emit_record:
        return 0 if all_ok else 1
    if not all_ok:
        print("refusing to mint a record: at least one check was not clean"
              + ("" if elec["ok"] else f" (electrical_final_route: {ered['verdict']}; diagnostics kept)"),
              file=sys.stderr)
        return 1
    if args.skip_flow:
        print("refusing to mint a record from a reused flow (--skip-flow)", file=sys.stderr)
        return 1

    # ---- stage committed geometry + reports --------------------------------
    # Two destinations, deliberately disjoint (issue #347): the macro directory
    # carries, in git, the geometry and the tool reports a reader needs to
    # re-check it; the run's controls, audit and co-simulation transcripts go to
    # the artifact store as ONE private archive. Not one object per file: the
    # directed program's stimulus is byte-identical to the blob committed for
    # the four-word macro, and sim/bin/check_artifact_manifests.py fails a tree
    # that tracks the bytes of a stored object.
    LAYOUT_DIR.mkdir(parents=True, exist_ok=True)
    geo = {}
    for src, name in ((gds, "trng_digital.gds"), (deff, "trng_digital.def"),
                      (routed_v, "trng_digital.routed.v")):
        shutil.copy2(src, LAYOUT_DIR / name)
        geo[name] = sha256(LAYOUT_DIR / name)
    for src, name in ((spef, "trng_digital.spef.gz"), (sdf, "trng_digital.sdf.gz")):
        gz_copy(src, LAYOUT_DIR / name)
        geo[name] = sha256(LAYOUT_DIR / name)
        geo[name.replace(".gz", "") + " (uncompressed)"] = sha256(src)
    shutil.copy2(layout_spice, LAYOUT_DIR / "trng_digital.layout.abstract.spice")
    geo["trng_digital.layout.abstract.spice"] = sha256(layout_spice)
    for k, v in {"pnr": pnr, "drc": drc, "extract": ext, "lvs": lvs, "sta": sta}.items():
        write_json(LAYOUT_DIR / f"{k}.json", sanitize_paths(v))
    stage = work / "private-evidence"
    stage.mkdir()
    write_json(stage / "negative-controls.json", controls)
    write_json(stage / "electrical-audit.json", sanitize_paths({**ea, "request": rel(REQUEST)}))
    for lg in sorted(elec_log_dir.glob("*.log.gz")):
        shutil.copy2(lg, stage / f"electrical-audit-{lg.name}")
    for f in ("stimulus.txt", "gate-observations.txt"):
        shutil.copy2(work / "cosim" / f, stage / f"routed-gate-cosim-{f}")
    arts = [work / PRIVATE_EVIDENCE]
    members = archive_files(stage, arts[0])
    clash = stored_clashes([*sorted(LAYOUT_DIR.iterdir()), REQUEST, PINS], arts,
                           REPO_ROOT / MANIFEST_DIR)
    if clash:
        print("refusing to mint a record: committed files whose bytes are in the artifact "
              "store (sim/bin/check_artifact_manifests.py would fail the tree): "
              + ", ".join(clash), file=sys.stderr)
        return 1

    rid = mint_behavioral_record(
        repo_root=REPO_ROOT, slug="digital-pnr",
        claim=(f"digital/rtl/trng_digital.v at the {tgt.fifo_depth_words}-word FIFO depth "
               "(50 kHz-constrained sky130_fd_sc_hd netlist) places "
               f"and routes at {pnr['utilization_pct']}% utilisation; the routed GDS is DRC-clean "
               "(sky130 klt deck), cell-level LVS-clean against the as-built netlist with every "
               "supply rail one net, meets the "
               f"{cons['clock_period_ns']} ns clock at all {len(corners)} shipped Liberty corners with "
               "extracted SPEF parasitics, the final-route max-slew / max-capacitance audit is clean "
               "at every one of those corners, and the routed netlist reproduces the normative model "
               "over the directed program; negative controls fail as they must"),
        body_md=body,
        summary={"verdict": verdict, "geometry_sha256": geo, "controls": controls,
                 "target": tgt.name, "fifo_depth_words": tgt.fifo_depth_words,
                 "macro_dir": rel(LAYOUT_DIR),
                 "area": {k: pnr[k] for k in ("die_area_um2", "core_area_um2", "utilization_pct",
                                              "wirelength_um")},
                 "power_delivery": sanitize_paths(pnr["power"]),
                 "corners": [{k: r.get(k) for k in ("corner", "worst_slack_ns", "worst_hold_slack_ns",
                                                    "setup_violation_count", "hold_violation_count",
                                                    "clock_skew_ns", "timing_status",
                                                    "spef_annotation")} for r in sta_rows],
                 "pnr_corner_sweep": pnr["corners"],
                 "pnr_corner_sweep_kind": "global-route ESTIMATE (in-flow klt place-and-route); not gating",
                 "electrical_final_route": {
                     "kind": "final-route (extracted post-route SPEF)",
                     "reduction": ered, "input_hashes": ea.get("input_hashes"),
                     "coverage_disclosure": ea.get("coverage_disclosure")},
                 "spef_sta": sanitize_paths(pnr["spef_sta"]),
                 "input_hashes": {"request": sha256(REQUEST), "netlist": sha256(netlist_in),
                                  "rtl": rtl_hash,
                                  "testbench": sha256(gate_cosim.TB),
                                  "tool_pins": sha256(PINS)},
                 "synthesis_record": {"path": pins["input_netlist_synthesis_record"],
                                      "rtl_sha256": synthesis_rtl_hash(synth_rec),
                                      "netlist_sha256": synth_netlist_hash},
                 "gate_cosim": {k: v for k, v in cosim.items()
                                if k not in ("stimulus_path", "observations_path")},
                 "power_connectivity": rails,
                 "private_evidence": {"archive": PRIVATE_EVIDENCE, "members": members},
                 "pdk": sanitize_paths(pdk_info), "tool_drift": drift},
        level="gate (post-route: placed-and-routed as-built netlist, extracted parasitics)",
        seeds={"cosim_stimulus_seed": args.seed, "pnr_seed": request["seed"]},
        tools={"klt": prov["klt_version"], "openroad": pnr["engine_version"],
               "klayout": prov["klayout_version"], "iverilog": cosim["iverilog_version"]},
        artifacts=arts)
    print(f"\nrecord id: {rid}", file=sys.stderr)
    return 0


COVERAGE = [
    "Established: the committed request places and routes `trng_digital` with sky130_fd_sc_hd; "
    "geometry, as-built netlist, SPEF and SDF are produced and hashed.",
    "Electrical repair in the request: {repair}. `repair_design` runs once, in the place stage, "
    "with only the request's `pdk.corner` Liberty loaded; the slow corners are analysed afterwards, "
    "so a limit there is a tt-deck budget (derived in `sim/digital-electrical-repair`, issue #236) "
    "and the final-route audit below is what tests it.",
    "DRC is the **klt `sky130` curated deck** (`klt drc --deck sky130`) over the standard-cell-merged "
    "GDS -- not the foundry signoff deck; its `coverage` block lists unsupported/skipped rules (see "
    "the macro directory's `drc.json`). Metal fill / density rules are not covered by this flow "
    "(no fill step), so density-rule cleanliness is NOT claimed.",
    "LVS is **cell-level**: layout is extracted with standard cells as opaque black boxes "
    "(`--abstract-cells`), reference is the as-built Verilog, which carries **signal pins only** -- "
    "intra-cell transistors are not compared (cell internals are the PDK's), and a power-net defect is "
    "invisible to the Verilog-derived compare except for klt's own `power_connectivity` check, "
    "which gates here over the supply rails (a finding on VPWR, VGND or VPB fails the run): the "
    "substrate-only `VNB` pin that klt 0.8.0 keeps on abstracted stubs is bound to whatever "
    "conductor sits at its LEF-box centre (klayout-tools#4571), so the tool's own status can read "
    "`mismatch` while every rail is one net; substrate continuity is not checked. "
    "Filler/tap cells inserted by the flow are pruned from the compare (`topology.power_only_pruned`), "
    "not matched. The top-level `VPWR`/`VGND` supply ports exist only as layout pins/labels.",
    "Timing is `klt sta` (OpenSTA) on the routed DEF with SPEF extracted from the routed GDS, at every "
    "shipped `sky130_fd_sc_hd` Liberty corner (16, incl. the 1.28-1.95 V ss/ff voltages). The routed "
    "interconnect corner is `nom` only; the SPEF is a first-order lumped RC (no coupling-aware "
    "signoff extraction). Clock is ideal-propagated through the CTS tree. Constraints: one clock "
    "(`clk`, 20000 ns), input/output delays 4000 ns, no false-path / multicycle exceptions; "
    "`rst_n` is analysed as an ordinary constrained input. klt reports `timing_status: constrained` "
    "but no explicit unconstrained-endpoint list -- completeness of constraint coverage is therefore "
    "not independently enumerated.",
    "SPEF annotation: {annotation}; the SPEF also contains non-design (`$N`) "
    "fragments OpenSTA ignores (reader warnings recorded in `sta.json`).",
    "Library max-slew / max-capacitance limits are GATED on the **final route** (issue #250): a "
    "sibling OpenSTA session per Liberty corner over the routed DEF + extracted SPEF "
    "(`electrical_final_route`; missing/unsupported corners and any violation fail it and refuse "
    "to mint). The in-flow columns of the timing table are global-route ESTIMATES, which miss "
    "violations at fast corners, and are not the gate. Coverage: interconnect corner `nom` only, "
    "port loading/driving are OpenSTA defaults (no set_load / set_driving_cell), Liberty limits "
    "with no set_max_* override, not a foundry sign-off. A record is only minted when this verdict "
    "is clean.",
    "Functional co-simulation of the routed netlist uses `FUNCTIONAL`/`UNIT_DELAY #1` cell models: it "
    "verifies logic equivalence to the normative model over the directed program, NOT timing "
    "(no SDF annotation; the generated SDF is committed but not simulated).",
    "Not covered here (remains on #18): analog/digital top-level composition, the 1.8 V supply "
    "distribution across the full block, IR drop (`klt power`), dynamic-power numbers, antenna/ESD "
    "at pad level, whole-block brief reconciliation. Simulation-derived; provisional until silicon.",
]

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except BuildError as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1)
