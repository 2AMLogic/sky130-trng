#!/usr/bin/env python3
"""Whole-block physical verification of the composed TRNG: DRC, extraction,
mixed-level LVS, coverage matrix and isolated fault controls.

Issue #173 (part of #170, contributes to #18 AC3). Consumes the composition
artifacts from issue #172 (``layout/trng_whole/``) as **immutable inputs** and
writes only into ``layout/trng_whole/verify/``. Provisional until silicon. This
is whole-block *project* verification on the curated open-source sky130 decks
-- it is **not** foundry sign-off, and says so in every artifact it writes.

Usage (from the repo root, with the pinned klt first on PATH or via --klt)::

    python3 layout/bin/verify-whole.py run          # DRC + extract + LVS + coverage -> verify/
    python3 layout/bin/verify-whole.py controls     # fault controls + baseline re-run -> verify/controls/
    python3 layout/bin/verify-whole.py check        # audit + estimates drift + isolated baseline re-run, diff vs committed
    python3 layout/bin/verify-whole.py check --audit-only   # DRC coverage audit drift only (seconds)
    python3 layout/bin/verify-whole.py check --estimates-only   # physical-estimates drift only (seconds; #283)
    python3 layout/bin/verify-whole.py audit        # regenerate the DRC coverage audit tables only
    python3 layout/bin/verify-whole.py audit-controls   # DRC coverage audit controls -> verify/controls/
    python3 layout/bin/verify-whole.py estimates    # informational density + naive antenna estimates -> verify/ (#283)
    python3 layout/bin/verify-whole.py estimates-controls   # estimate calculator controls -> verify/controls/
    python3 layout/bin/verify-whole.py all          # run + controls

``run`` and ``controls`` take a few minutes each (``klt extract`` of the 8605
placed cells dominates; one extraction per variant). The interpreter must be
the one that carries ``klayout_tools`` and ``klayout`` (the pinned venv's
``python``), because the reference is built with ``klayout_tools.
verilog_netlist`` and the controls edit GDS with ``klayout.db``.

Mixed-level comparison boundary
-------------------------------

See ``verify_whole_lib`` for the exact statement. In short: the analog macro is
compared at transistor level (264 MOSFETs, flat), the digital macro at
standard-cell level (every placed cell an opaque pin-only black box, power pins
included except the substrate-only ``VNB``), and the check that the black boxes
do not hide boundary defects is the independent per-port *endpoint audit* in
``verify_whole_lib`` plus ``options.anchor_top_level_pins`` in the LVS
request.
"""

from __future__ import annotations

import argparse
import copy
import gzip
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from _gds_geometry import flat_extract, net_labels, probe  # noqa: E402
from _hashing import sha256_file, sha256_text  # noqa: E402
from area_record_lib import layout_netlist_matches  # noqa: E402
from _klt_common import (pdk_find, BuildError, dumps, klt_env, klayout_db as _klayout,  # noqa: E402
                         klt_version, load_json, pdk_root as klt_pdk_root, rel,
                         run_klt, write_json)
import drc_coverage_audit as A  # noqa: E402
import physical_estimates as PE  # noqa: E402
import verify_whole_lib as V  # noqa: E402

REPO_ROOT = HERE.parents[1]
SPEC_DIR = REPO_ROOT / "layout" / "trng_whole"
VERIFY_DIR = SPEC_DIR / "verify"
CONTROLS_DIR = VERIFY_DIR / "controls"
TOP = V.TOP
AUDIT_JSON = V.AUDIT_JSON
AUDIT_MD = V.AUDIT_MD
AUDIT_CONTROLS_JSON = "drc_coverage_audit_controls.json"
AUDIT_CONTROLS_MD = "drc_coverage_audit_controls.md"
LEF_REL = "sky130A/libs.ref/sky130_fd_sc_hd/lef/sky130_fd_sc_hd.lef"
SPICE_REL = "sky130A/libs.ref/sky130_fd_sc_hd/spice/sky130_fd_sc_hd.spice"
REUSE = False  # set by --reuse-extract (debugging); refused when publishing
NOT_SIGNOFF = V.NOT_SIGNOFF


# --------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------


def use_spec_dir(spec_dir: Path) -> None:
    """Point the module (and the library's committed path strings) at one
    composition directory. ``--spec-dir`` calls it; default layout/trng_whole."""
    global SPEC_DIR, VERIFY_DIR, CONTROLS_DIR
    SPEC_DIR = spec_dir.resolve()
    VERIFY_DIR = SPEC_DIR / "verify"
    CONTROLS_DIR = VERIFY_DIR / "controls"
    V.SPEC_REL = SPEC_DIR.relative_to(REPO_ROOT).as_posix()
    V.VERIFY_REL = V.SPEC_REL + "/verify"


def resolve_pdk_root(klt: str, env: dict[str, str]) -> str:
    """The install root, absolute against the caller's directory. ``klt
    extract`` runs in a scratch directory, where a relative root would name a
    different install from the one the pins and the reference read."""
    return str(Path(klt_pdk_root("sky130A", env=env, klt=klt)).resolve())


def installed_open_pdks(klt: str, env: dict[str, str], pdk_root: str) -> str:
    """The open_pdks commit of the install at *pdk_root*, as klt reports it."""
    version = pdk_find("sky130A", env={**env, "PDK_ROOT": pdk_root}, klt=klt, warn=False).get("version")
    match = re.search(r"\b[0-9a-f]{40}\b", str(version))
    if not match:
        raise BuildError(f"cannot read the installed open_pdks commit from klt pdk find: {version!r}")
    return match.group(0)


def tool_pins(klt: str, env: dict[str, str], pdk_root: str) -> dict:
    pdk_json = load_json(REPO_ROOT / "layout" / "pdk.json")
    lef = Path(pdk_root) / LEF_REL
    lib = Path(pdk_root) / SPICE_REL
    pins = {
        "klt_version": klt_version(env=env, klt=klt),
        "klt_pin_expected": pdk_json["klt_version_pin"],
        "klt_pin_source": pdk_json["ci_klt_install"],
        "open_pdks_commit_expected": pdk_json["open_pdks_commit"],
        "open_pdks_commit_installed": installed_open_pdks(klt, env, pdk_root),
        "pdk_variant": pdk_json["variant"],
        "deck": pdk_json["klt_deck"],
        "std_cell_lef_sha256": sha256_file(lef),
        "std_cell_spice_sha256": sha256_file(lib),
    }
    try:
        import klayout.db as db  # noqa: PLC0415

        pins["python_klayout"] = db.__version__ if hasattr(db, "__version__") else "unknown"
    except ImportError:
        pins["python_klayout"] = "not importable"
    return pins


# --------------------------------------------------------------------------
# inputs
# --------------------------------------------------------------------------


class Inputs:
    """The immutable #172 inputs plus the child evidence the reference needs."""

    def __init__(self) -> None:
        self.gds = SPEC_DIR / "trng_whole.gds"
        self.ref172 = SPEC_DIR / "trng_whole.ref.spice"
        self.iface = load_json(SPEC_DIR / "interface.json")
        self.report172 = load_json(SPEC_DIR / "report.json")
        ref_text = self.ref172.read_text()
        m = re.search(r"^\.subckt trng_whole\s+(.*)$", ref_text, re.M)
        if not m:
            raise BuildError("trng_whole.ref.spice has no .subckt trng_whole")
        self.ports = m.group(1).split()
        dm = re.search(r"^\.subckt trng_digital\s+(.*)$", ref_text, re.M)
        if not dm:
            raise BuildError("trng_whole.ref.spice has no .subckt trng_digital")
        self.digital_ports = dm.group(1).split()
        # the digital macro is the one the composition under verification
        # placed: its directory is read from the composition's own floorplan
        # (layout/trng_digital for layout/trng_whole, layout/trng_digital_depth2
        # for layout/trng_whole_depth2, issue #703)
        floorplan = load_json(SPEC_DIR / "floorplan.json")
        digital = (SPEC_DIR / floorplan["macros"]["digital"]["gds"]).resolve().parent
        self.spec_dir_rel = SPEC_DIR.resolve().relative_to(REPO_ROOT).as_posix()
        self.digital_dir_rel = digital.relative_to(REPO_ROOT).as_posix()
        self.analog_ref = REPO_ROOT / "layout/sampler_core/sampler_core.ref.spice"
        self.verilog = digital / "trng_digital.routed.v"
        self.deff = digital / "trng_digital.def"
        self.hashes = {
            rel(p): sha256_file(p)
            for p in (
                self.gds,
                self.ref172,
                SPEC_DIR / "interface.json",
                SPEC_DIR / "report.json",
                self.analog_ref,
                self.verilog,
                self.deff,
                REPO_ROOT / "layout/sampler_core/sampler_core.gds",
                digital / "trng_digital.gds",
                REPO_ROOT / "layout/pdk.json",
            )
        }
        # cross-check #172's own recorded hashes against the files on disk
        recorded = self.report172["inputs_sha256"]
        for path, digest in recorded.items():
            if path in self.hashes and "sha256:" + self.hashes[path] != digest:
                raise BuildError(f"{path}: hash differs from {self.spec_dir_rel}/report.json")
        out = self.report172["outputs"]
        flat = json.dumps(out)
        for path in (self.gds, self.ref172, SPEC_DIR / "interface.json"):
            if self.hashes[rel(path)] not in flat:
                raise BuildError(
                    f"{path.name} hash is not the one recorded in {self.spec_dir_rel}/report.json"
                )

    def port_class(self) -> dict[str, dict]:
        classes: dict[str, dict] = {}
        for net in self.iface["whole_block_nets"]:
            classes[net["whole_block_pin"]] = {
                "class": net["class"],
                "direction": net["direction"],
                "analog_pin": net.get("analog_pin"),
                "digital_pin": net.get("digital_pin"),
            }
        for pin in self.iface["digital_pins"]:
            classes.setdefault(
                pin["pin"],
                {"class": "digital_external", "direction": pin["direction"], "analog_pin": None, "digital_pin": pin["pin"]},
            )
        return classes


# --------------------------------------------------------------------------
# reference
# --------------------------------------------------------------------------


def build_reference_text(inp: Inputs, pdk_root: str) -> tuple[str, dict]:
    from klayout_tools import verilog_netlist as vn  # noqa: PLC0415

    lib = Path(pdk_root) / SPICE_REL
    orders = vn.parse_subckt_pin_orders(lib.read_text())
    to_whole = {p: p for p in inp.digital_ports}
    to_whole["VPWR"] = "vdd"
    to_whole["VGND"] = "vss"
    header = [
        "* trng_whole -- mixed-level whole-block LVS reference, GENERATED by",
        "* layout/bin/verify-whole.py (issue #173). Do not edit by hand; `verify-whole.py check`",
        "* rebuilds it and fails on drift.",
        "*",
        "* Analog sampler_core: TRANSISTOR LEVEL. The committed, LVS-matched",
        "*   layout/sampler_core/sampler_core.ref.spice hierarchy flattened into this circuit",
        "*   (every MOSFET kept; internal nets/instances carry an a_ path prefix).",
        "* Digital trng_digital: STANDARD-CELL LEVEL. Each placed sky130_fd_sc_hd cell is a",
        "*   pin-only black box (stub at the end of this file). Signal pins come from",
        f"*   {inp.digital_dir_rel}/trng_digital.routed.v; VPWR/VPB -> vdd, VGND -> vss (the",
        "*   macro's documented supply aliases); cells the Verilog never instantiates (fill,",
        "*   tap) come from the routed DEF COMPONENTS and must be power-only. Internal nets",
        "*   carry a d_ prefix; unconnected output pins get unique NC_ nets.",
        "* VNB (substrate-only pin) is omitted from every stub: the layout side has it",
        "*   stripped after extraction (klt 0.8.0 binds it by an access-point probe that",
        "*   lands on unrelated nets for a minority of instances), so substrate/VNB",
        "*   connectivity of the digital cells is NOT checked by this reference.",
        "* The digital module boundary (trng_digital) is flattened away: the extraction is flat.",
        f"* Port order/names: {inp.spec_dir_rel}/trng_whole.ref.spice (.subckt trng_whole).",
    ]
    return V.build_reference(
        analog_ref_text=inp.analog_ref.read_text(),
        analog_top="sampler_core",
        whole_ports=inp.ports,
        verilog_text=inp.verilog.read_text(),
        def_text=inp.deff.read_text(),
        lib_pin_orders=orders,
        digital_module="trng_digital",
        digital_to_whole=to_whole,
        header=header,
        verilog_parser=vn.parse_gate_level_verilog,
    )


# --------------------------------------------------------------------------
# one verification pass over a stream (extract -> canonicalise -> LVS)
# --------------------------------------------------------------------------


def run_pass(
    label: str,
    gds: Path,
    ref: Path,
    inp: Inputs,
    workdir: Path,
    *,
    klt: str,
    env: dict[str, str],
    pdk_root: str,
) -> dict:
    """extract (abstracted std cells, declared pins) -> canonicalise -> LVS.

    Returns the responses plus the canonical layout netlist path. Nothing
    outside *workdir* is written.
    """
    workdir.mkdir(parents=True, exist_ok=True)
    lef = str(Path(pdk_root) / LEF_REL)
    reqs = V.write_requests(workdir, gds, ref, inp.ports, lef)
    ext_req_path = workdir / "extract.request.json"
    write_json(ext_req_path, reqs["extract"])
    raw = workdir / "trng_whole.layout.raw.spice"
    saved = workdir / "extract.response.json"
    if REUSE and raw.is_file() and saved.is_file():
        extract = load_json(saved)  # debugging aid only: never used for committed evidence
    else:
        extract = run_klt(["extract", str(ext_req_path)], env=env, cwd=workdir, klt=klt)
        write_json(saved, extract)
    if extract.get("status") != "extracted" or not raw.is_file():
        raise BuildError(f"{label}: klt extract did not produce a netlist (status {extract.get('status')!r})")
    canon_text, canon = V.canonicalise_pins(raw.read_text(), TOP, inp.ports)
    canon_text, substrate = V.strip_substrate_pins(canon_text, TOP)
    canon["substrate_pin_strip"] = substrate
    layout = workdir / "trng_whole.layout.spice"
    layout.write_text(canon_text)
    lvs_req_path = workdir / "lvs.request.json"
    write_json(lvs_req_path, reqs["lvs"])
    lvs = run_klt(["lvs", str(lvs_req_path)], env=env, cwd=workdir, klt=klt)
    return {
        "label": label,
        "extract": extract,
        "extract_request": reqs["extract"],
        "canon": canon,
        "layout_netlist": layout,
        "raw_netlist_sha256": sha256_file(raw),
        "lvs": lvs,
        "lvs_request": reqs["lvs"],
    }


# --------------------------------------------------------------------------
# baseline
# --------------------------------------------------------------------------


def stage(root: Path, gds_src: Path | None, ref_text: str, *, copy: bool = False) -> tuple[Path, Path, Path]:
    """Lay out a scratch tree that mirrors the committed one::

        <root>/trng_whole.gds        (symlink to / copy of the stream under test)
        <root>/verify/lvs.ref.spice  (+ every request, netlist and report of a pass)

    so the requests and the reports klt writes carry the same relative paths as
    the committed evidence (``../trng_whole.gds``, ``lvs.ref.spice``) and
    ``klt drc|lvs --check`` works on the committed files.
    """
    vdir = root / "verify"
    vdir.mkdir(parents=True, exist_ok=True)
    link = root / "trng_whole.gds"
    if gds_src is not None:
        if link.exists() or link.is_symlink():
            link.unlink()
        if copy:
            shutil.copy2(gds_src, link)
        else:
            link.symlink_to(gds_src)
    ref = vdir / "lvs.ref.spice"
    ref.write_text(ref_text)
    return link, vdir, ref


def run_drc(gds: Path, workdir: Path, *, klt: str, env: dict[str, str]) -> tuple[dict, dict]:
    req = {"schema": "klt.drc.request/1", "file": os.path.relpath(gds, workdir), "deck": "sky130", "top": TOP}
    path = workdir / "drc.request.json"
    write_json(path, req)
    resp = run_klt(["drc", str(path)], env=env, cwd=workdir, klt=klt)
    return req, resp


def build_baseline(args, workdir: Path) -> dict:
    inp = Inputs()
    env = klt_env(os.environ.get("PDK_ROOT"))
    pdk_root = resolve_pdk_root(args.klt, env)
    env["PDK_ROOT"] = pdk_root
    pins = tool_pins(args.klt, env, pdk_root)
    if pins["klt_version"] != pins["klt_pin_expected"]:
        print(
            f"warning: klt {pins['klt_version']!r} != layout/pdk.json pin {pins['klt_pin_expected']!r}",
            file=sys.stderr,
        )
        if not args.allow_tool_drift:
            raise BuildError("tool drift vs layout/pdk.json (use --allow-tool-drift to proceed and record it)")
    gds_before = sha256_file(inp.gds)

    ref_text, ref_facts = build_reference_text(inp, pdk_root)
    gds_link, vdir, ref_path = stage(workdir / "trng_whole", inp.gds, ref_text)

    drc_req, drc = run_drc(gds_link, vdir, klt=args.klt, env=env)
    if drc["status"] != "clean" or drc["violation_count"] != 0:
        raise BuildError(f"whole-block DRC is not clean: {drc['violation_count']} violations {drc.get('rule_counts')}")
    if "licon1.ongrid.1" not in drc["coverage"]["rules_checked"]:
        raise BuildError("licon1.ongrid.1 is not among the checked DRC rules -- a clean verdict would be vacuous")

    run = run_pass("baseline", gds_link, ref_path, inp, vdir, klt=args.klt, env=env, pdk_root=pdk_root)
    layout_text = run["layout_netlist"].read_text()
    endpoint = V.endpoint_audit(inp, layout_text, ref_text)
    errs = V.baseline_checks(inp, run, endpoint)
    if errs:
        raise BuildError("baseline verification failed:\n  " + "\n  ".join(errs))
    cov = V.coverage_matrix(inp, run, endpoint, ref_facts, drc, pins)
    if sha256_file(inp.gds) != gds_before:
        raise BuildError("trng_whole.gds changed during verification")
    return {
        "inp": inp,
        "klt": args.klt,
        "env": env,
        "pdk_root": pdk_root,
        "pins": pins,
        "ref_text": ref_text,
        "ref_facts": ref_facts,
        "ref_path": ref_path,
        "drc_request": drc_req,
        "drc": drc,
        "run": run,
        "endpoint": endpoint,
        "coverage": cov,
    }


def sanitized_extract_request(req: dict) -> dict:
    out = copy.deepcopy(req)
    out["abstract_cell_lef"] = "${PDK_ROOT}/" + LEF_REL
    out["file"] = "../trng_whole.gds"
    out["output"] = "trng_whole.layout.raw.spice"
    return out


def sanitized_lvs_request(req: dict) -> dict:
    out = copy.deepcopy(req)
    out["reference"]["netlist"] = "lvs.ref.spice"
    return out


def publish_baseline(b: dict) -> None:
    VERIFY_DIR.mkdir(parents=True, exist_ok=True)
    run = b["run"]
    files: dict[str, str | bytes] = {}
    files["lvs.ref.spice"] = b["ref_text"]
    files["drc.request.json"] = dumps(b["drc_request"] | {"file": "../trng_whole.gds"})
    files["drc.json"] = dumps(b["drc"])
    files["extract.request.json"] = dumps(sanitized_extract_request(run["extract_request"]))
    files["extract.json.gz"] = gzip.compress(dumps(run["extract"]).encode(), mtime=0)
    files["trng_whole.layout.spice"] = run["layout_netlist"].read_text()
    files["lvs.request.json"] = dumps(sanitized_lvs_request(run["lvs_request"]))
    files["lvs.json"] = dumps(run["lvs"])
    files["coverage.json"] = dumps(b["coverage"])
    files["coverage.md"] = V.coverage_markdown(b["coverage"])
    files["verify.json"] = dumps(V.verify_report(b))
    pdk_root = b["pdk_root"]
    for name, content in files.items():
        data = content if isinstance(content, bytes) else content.encode()
        text_hits = [] if isinstance(content, bytes) else V.host_path_hits(content)
        if isinstance(content, bytes):
            text_hits = V.host_path_hits(gzip.decompress(content).decode())
        if text_hits:
            # report-local absolute paths (work dir, PDK root): strip, never commit
            if isinstance(content, bytes):
                plain = gzip.decompress(content).decode()
                plain = V.scrub_host(plain, pdk_root)
                data = gzip.compress(plain.encode(), mtime=0)
            else:
                data = V.scrub_host(content, pdk_root).encode()
        (VERIFY_DIR / name).write_bytes(data)
    leftovers = []
    for name in files:
        p = VERIFY_DIR / name
        text = gzip.decompress(p.read_bytes()).decode() if name.endswith(".gz") else p.read_text()
        leftovers += [f"{name}: {h}" for h in V.host_path_hits(text)]
    if leftovers:
        raise BuildError("host paths remain in committed evidence:\n  " + "\n  ".join(leftovers[:10]))
    # the coverage audit reads the drc.json just written, so it always describes this run
    publish_audit(compute_audit(b["klt"], b["env"]))


# --------------------------------------------------------------------------
# fault controls
# --------------------------------------------------------------------------


def swap_texts_everywhere(gds_in: Path, gds_out: Path, a: str, b: str) -> dict:
    """Exchange two label strings in every cell of a GDS copy (a consistent
    identity swap of two nets). Returns per-name edit counts."""
    db = _klayout()
    ly = db.Layout()
    ly.read(str(gds_in))
    counts = Counter()
    for cell in ly.each_cell():
        for li in ly.layer_indexes():
            for sh in cell.shapes(li).each():
                if sh.is_text() and sh.text_string in (a, b):
                    other = b if sh.text_string == a else a
                    counts[sh.text_string] += 1
                    sh.text_string = other
    if counts[a] == 0 or counts[b] == 0:
        raise BuildError(f"swap {a}<->{b}: label not found ({dict(counts)})")
    ly.write(str(gds_out))
    return dict(counts)


def _met5_region(ly, top):
    db = _klayout()
    li = ly.find_layer(72, 20)
    region = db.Region()
    for sh in top.shapes(li).each():
        if sh.is_polygon() or sh.is_box() or sh.is_path():
            region.insert(sh.polygon if not sh.is_path() else sh.path.polygon())
    return li, region


def cut_route(gds_in: Path, gds_out: Path, probe_um: tuple[float, float], cut_center_um: tuple[float, float], half_um: float) -> dict:
    """Open a gap in the top-cell met5 route that passes through *probe_um*."""
    db = _klayout()
    ly = db.Layout()
    ly.read(str(gds_in))
    top = ly.top_cell()
    li, region = _met5_region(ly, top)
    merged = region.merged()
    dbu = ly.dbu
    pt = db.Region(db.Box(int(probe_um[0] / dbu) - 1, int(probe_um[1] / dbu) - 1, int(probe_um[0] / dbu) + 1, int(probe_um[1] / dbu) + 1))
    target = merged.interacting(pt)
    if target.count() != 1:
        raise BuildError(f"expected one met5 polygon under {probe_um}, found {target.count()}")
    cx, cy = int(cut_center_um[0] / dbu), int(cut_center_um[1] / dbu)
    h = int(half_um / dbu)
    box = db.Region(db.Box(cx - h, cy - h, cx + h, cy + h))
    hit = merged.interacting(box)
    if hit.count() != 1:
        raise BuildError(f"cut box touches {hit.count()} met5 polygons (want only the target)")
    new = (target - box)
    if new.count() < 2:
        raise BuildError("cut did not split the route polygon")
    others = merged - target
    # rewrite the whole top-cell met5 geometry: untouched polygons + the cut route
    _clear_geometry(top.shapes(li))
    for poly in others.each():
        top.shapes(li).insert(poly)
    for poly in new.each():
        top.shapes(li).insert(poly)
    ly.write(str(gds_out))
    return {"route_pieces_after_cut": new.count(), "cut_um": {"x": cut_center_um[0], "y": cut_center_um[1], "half_width": half_um}}


def _clear_geometry(shapes) -> None:
    for sh in list(shapes.each()):
        if sh.is_polygon() or sh.is_box() or sh.is_path():
            sh.delete()


def bridge_pads(gds_in: Path, gds_out: Path, a_um: tuple[float, float], b_um: tuple[float, float]) -> dict:
    """Add a met5 rectangle joining the two met5 polygons under *a_um* and
    *b_um*, choosing the first candidate row that touches exactly those two."""
    db = _klayout()
    ly = db.Layout()
    ly.read(str(gds_in))
    top = ly.top_cell()
    li, region = _met5_region(ly, top)
    merged = region.merged()
    dbu = ly.dbu

    def at(p):
        return merged.interacting(db.Region(db.Box(int(p[0] / dbu) - 1, int(p[1] / dbu) - 1, int(p[0] / dbu) + 1, int(p[1] / dbu) + 1)))

    ta, tb = at(a_um), at(b_um)
    if ta.count() != 1 or tb.count() != 1:
        raise BuildError("expected one met5 polygon under each supply terminal")
    x0, x1 = sorted((a_um[0], b_um[0]))
    chosen = None
    for y in [a_um[1] + d for d in (0.0, 1.0, -1.0, 2.0, -2.0, 3.0, -3.0, 6.0, -6.0)]:
        box = db.Box(int(x0 / dbu), int((y - 0.8) / dbu), int(x1 / dbu), int((y + 0.8) / dbu))
        hit = merged.interacting(db.Region(box))
        if hit.count() == 2 and (hit & ta).count() == 1 and (hit & tb).count() == 1:
            chosen = (y, box)
            break
    if chosen is None:
        raise BuildError("no bridge row touches exactly the two supply polygons")
    top.shapes(li).insert(chosen[1])
    ly.write(str(gds_out))
    return {"bridge_y_um": chosen[0], "bridge_x_um": [x0, x1], "layer": "72/20 (met5)"}


def probe_clusters(gds: Path, points: dict[str, tuple[float, float, str]]) -> dict:
    """Metal-level cluster id and labels under named points (independent of klt)."""
    db, l2n, regions = flat_extract(gds)
    out = {}
    for name, (x, y, layer) in points.items():
        net = probe(db, l2n, regions, layer, x, y)
        out[name] = None if net is None else {"cluster": net.cluster_id, "labels": sorted(net_labels(net))}
    return out


def lvs_evidence(lvs: dict, nets: list[str], ref_text: str) -> dict:
    """Error-severity mismatches about *nets*: those that name a net directly
    (KLayout upper-cases names) or name a reference device/instance attached to
    one of them in the unmodified reference."""
    want = [n.upper() for n in nets]
    exact, prefixes = V.ref_neighbors(ref_text, nets)
    hits = []
    for m in lvs.get("mismatches", []):
        if m["severity"] != "error":
            continue
        blob = json.dumps(m.get("net")).upper() + json.dumps(m.get("details")).upper()
        via = None
        if any(w in blob for w in want):
            via = "net name"
        else:
            for key in ("device", "instance"):
                ref_name = ((m.get(key) or {}).get("reference") or "").upper()
                if ref_name and (ref_name in exact or any(ref_name.startswith(pf) for pf in prefixes)):
                    via = "device/instance attached to the net in the reference"
                    break
        if via:
            hits.append(
                {
                    "matched_via": via,
                    "category": m["category"],
                    "description": m["description"],
                    "net": m.get("net"),
                    "instance": m.get("instance"),
                    "device": m.get("device"),
                    "property": m.get("property"),
                }
            )
    return {
        "named_nets": nets,
        "errors_naming_them": len(hits),
        "reference_cards_attached": sorted(exact)[:12],
        "examples": hits[:4],
    }


def run_control(spec: dict, b: dict, work: Path, args) -> dict:
    inp: Inputs = b["inp"]
    gds_base = sha256_file(inp.gds)
    ref_base = sha256_text(b["ref_text"])
    root = work / spec["id"] / "trng_whole"
    gds, vdir, ref = stage(root, None, b["ref_text"])
    defect: dict = {}
    # 1. build the variant and PROVE the defect is present before verification
    if spec["kind"] == "swap_labels":
        a, bb = spec["nets"]
        defect["edit"] = swap_texts_everywhere(inp.gds, gds, a, bb)
        before = {n: probe_clusters(inp.gds, V.terminals(inp, n)) for n in spec["nets"]}
        after = {n: probe_clusters(gds, V.terminals(inp, n)) for n in spec["nets"]}
        for n in spec["nets"]:
            other = bb if n == a else a
            for term, info in after[n].items():
                labs = set(info["labels"]) if info else set()
                if other not in labs or n in labs:
                    raise BuildError(f"{spec['id']}: defect not present at {n} {term}: labels {sorted(labs)}")
        defect["pre_verification_proof"] = {
            "baseline_labels_at_terminals": {n: {t: i["labels"] for t, i in before[n].items() if i} for n in spec["nets"]},
            "variant_labels_at_terminals": {n: {t: i["labels"] for t, i in after[n].items() if i} for n in spec["nets"]},
        }
    elif spec["kind"] == "swap_reference":
        a, bb = spec["nets"]
        new_ref, count = V.swap_reference_nets(b["ref_text"], a, bb)
        if count < 2:
            raise BuildError(f"{spec['id']}: reference swap touched {count} pins")
        ref.write_text(new_ref)
        shutil.copy2(inp.gds, gds)
        old_lines = b["ref_text"].split("\n")
        new_lines = new_ref.split("\n")
        changed = [i for i, (x, y) in enumerate(zip(old_lines, new_lines)) if x != y]
        defect["edit"] = {"reference_cards_changed": len(changed), "net_pins_exchanged": count,
                          "analog_cards_changed": sum(1 for i in changed if "sky130_fd_pr__" in old_lines[i])}
        if defect["edit"]["analog_cards_changed"]:
            raise BuildError(f"{spec['id']}: swap touched analog cards")
        defect["pre_verification_proof"] = {"reference_sha256_before": ref_base, "reference_sha256_after": sha256_text(new_ref)}
    elif spec["kind"] == "disconnect":
        pin = spec["nets"][0]
        t = V.terminals(inp, pin)
        before = probe_clusters(inp.gds, t)
        defect["edit"] = cut_route(inp.gds, gds, tuple(spec["probe_um"]), tuple(spec["cut_um"]), spec["half_um"])
        after = probe_clusters(gds, t)
        if len({v["cluster"] for v in before.values() if v}) != 1:
            raise BuildError(f"{spec['id']}: baseline terminals of {pin} are not one cluster")
        if len({v["cluster"] for v in after.values() if v}) < 2:
            raise BuildError(f"{spec['id']}: {pin} terminals are still one cluster after the cut")
        defect["pre_verification_proof"] = {
            "terminals": {k: [v[0], v[1], v[2]] for k, v in t.items()},
            "baseline_distinct_clusters": len({v["cluster"] for v in before.values() if v}),
            "variant_distinct_clusters": len({v["cluster"] for v in after.values() if v}),
        }
    elif spec["kind"] == "supply_short":
        a, bb = spec["nets"]
        ta, tb = V.terminals(inp, a)["pad"], V.terminals(inp, bb)["pad"]
        before = probe_clusters(inp.gds, {a: ta, bb: tb})
        defect["edit"] = bridge_pads(inp.gds, gds, (ta[0], ta[1]), (tb[0], tb[1]))
        after = probe_clusters(gds, {a: ta, bb: tb})
        if before[a]["cluster"] == before[bb]["cluster"]:
            raise BuildError(f"{spec['id']}: {a} and {bb} already share a cluster in the baseline")
        if after[a]["cluster"] != after[bb]["cluster"]:
            raise BuildError(f"{spec['id']}: bridge did not join {a} and {bb}")
        defect["pre_verification_proof"] = {
            "baseline_clusters_distinct": True,
            "variant_cluster_shared": True,
            "variant_labels_on_shared_net": after[a]["labels"],
        }
    else:
        raise BuildError(f"unknown control kind {spec['kind']}")

    # 2. run the SAME verification (extract -> canonicalise -> LVS) on the variant
    run = run_pass(spec["id"], gds, ref, inp, vdir, klt=args.klt, env=b["env"], pdk_root=b["pdk_root"])
    lvs = run["lvs"]
    layout_text = run["layout_netlist"].read_text()
    ep = V.endpoint_audit(inp, layout_text, ref.read_text())
    # 3. judge: must have reached the compare and failed for the intended reason
    cats_err = {c: n for c, n in lvs.get("category_error_counts", {}).items() if n}
    ev = lvs_evidence(lvs, spec["evidence_nets"], b["ref_text"])
    reached = lvs.get("status") in ("match", "mismatch") and "counts" in lvs and run["extract"]["status"] == "extracted"
    ep_hits = sorted(set(ep["mismatched_ports"]) & set(spec.get("expect_endpoint_ports", [])))
    pin_ev = V.pin_evidence(run["canon"], spec["evidence_nets"])
    detected = (
        reached
        and lvs["status"] == "mismatch"
        and lvs["error_count"] > 0
        and ev["errors_naming_them"] > 0
        and (not spec.get("expect_categories") or bool(set(spec["expect_categories"]) & set(cats_err)))
    )
    result = {
        "id": spec["id"],
        "kind": spec["kind"],
        "intent": spec["intent"],
        "detected": bool(detected),
        "reached_lvs_comparison": bool(reached),
        "defect": defect,
        "variant_gds_sha256": sha256_file(gds),
        "variant_reference_sha256": sha256_file(ref),
        "lvs": {
            "status": lvs["status"],
            "mismatch_count": lvs["mismatch_count"],
            "error_count": lvs["error_count"],
            "error_categories": cats_err,
            "category_counts": lvs["category_counts"],
            "counts": lvs["counts"],
            "evidence": ev,
            "error_sample": V.error_sample(lvs),
            "expected_categories_any_of": spec.get("expect_categories"),
        },
        "pin_canonicalisation": {k: run["canon"][k] for k in ("pins_after", "renamed", "ports_missing", "ports_duplicated", "joined_pins")},
        "pin_evidence": pin_ev,
        "endpoint_audit": {
            "mismatched_ports": ep["mismatched_ports"],
            "expected_ports_flagged": ep_hits,
            "detail": [r for r in ep["rows"] if r["port"] in ep["mismatched_ports"]][:6],
        },
        "golden_unchanged": sha256_file(inp.gds) == gds_base and sha256_text(b["ref_text"]) == ref_base,
    }
    if not result["golden_unchanged"]:
        raise BuildError(f"{spec['id']}: golden inputs changed while injecting the fault")
    return result


#: x of the disconnect control's cut, on raw_bit's horizontal met5 run between
#: the digital pin edge (composed x = 199.6 in both committed floorplans) and
#: the raw_bit tap lane (283.87). The run's row is read from the interface
#: (it is the digital pin's y, 69.7 on the four-word block and 51.655 on the
#: two-word one, issue #703), so one x serves both.
_RAW_BIT_CUT_X_UM = 240.0


def _raw_bit_cut_point(inp: Inputs) -> dict:
    """The disconnect control's probe and cut centre, on raw_bit's run.

    The row comes from the composition's own interface table, never from a
    coordinate typed here: the four-word and two-word digital macros carry
    ``raw_bit`` on different pin rows.
    """
    raw = next(n for n in inp.iface["whole_block_nets"] if n["whole_block_pin"] == "raw_bit")
    pin, tap = raw["digital_port_composed_um"], raw["analog_port_composed_um"]
    x = _RAW_BIT_CUT_X_UM
    if not min(pin["x"], tap["x"]) + 5.0 < x < max(pin["x"], tap["x"]) - 5.0:
        raise BuildError(
            f"raw_bit run spans x {pin['x']}..{tap['x']}: the cut at x={x} is not inside it"
        )
    return {"probe_um": [x, pin["y"]], "cut_um": [x, pin["y"]]}


def control_specs(inp: Inputs) -> list[dict]:
    return [
        {
            "id": "swap-analog-ring-bits",
            "kind": "swap_labels",
            "intent": "swapped signal: the identities of two distinct analog boundary outputs (ring_bit1, ring_bit2) "
            "are exchanged on a copy of the composed GDS (every label of both nets, all cells)",
            "nets": ["ring_bit1", "ring_bit2"],
            "evidence_nets": ["ring_bit1", "ring_bit2"],
            "expect_categories": None,
            "expect_endpoint_ports": ["ring_bit1", "ring_bit2"],
        },
        {
            "id": "swap-digital-bus-bits",
            "kind": "swap_labels",
            "intent": "swapped signal: the identities of two distinct digital boundary inputs (bus_wdata[0], "
            "bus_wdata[1]) are exchanged on a copy of the composed GDS (macro pin labels and top promotions)",
            "nets": ["bus_wdata[0]", "bus_wdata[1]"],
            "evidence_nets": ["bus_wdata[0]", "bus_wdata[1]"],
            "expect_categories": None,
            "expect_endpoint_ports": ["bus_wdata[0]", "bus_wdata[1]"],
        },
        {
            "id": "swap-interface-reference",
            "kind": "swap_reference",
            "intent": "swapped signal at the analog-to-digital interface: raw_bit and raw_valid are exchanged on the "
            "digital standard-cell pins of a copy of the reference (the composed GDS is unchanged), so the digital "
            "black boxes' own pins must expose it",
            "nets": ["raw_bit", "raw_valid"],
            "evidence_nets": ["raw_bit", "raw_valid"],
            "expect_categories": ["topology"],
        },
        {
            "id": "disconnect-raw-bit",
            "kind": "disconnect",
            "intent": "disconnected interface: a gap is cut in the met5 route that carries raw_bit from the analog "
            "sampler output to the digital input (copy of the composed GDS)",
            "nets": ["raw_bit"],
            **_raw_bit_cut_point(inp),
            "half_um": 4.0,
            "evidence_nets": ["raw_bit"],
            "expect_categories": None,
        },
        {
            "id": "short-ring-supply-to-logic-supply",
            "kind": "supply_short",
            "intent": "distinct-supply short: the interface contract declares vddr4 (ring 4 supply) and vdd (logic "
            "supply) distinct nets; a met5 bridge joins their boundary pads on a copy of the composed GDS (every "
            "pad-to-pad row between vddr1..vddr3 and their neighbours crosses a third net's route, so this adjacent "
            "pair is the one a single rectangle can short without touching anything else)",
            "nets": ["vddr4", "vdd"],
            "evidence_nets": ["vddr4", "vdd"],
            "expect_categories": None,
            "expect_endpoint_ports": ["vddr4", "vdd"],
        },
    ]


def run_controls(args, b: dict) -> dict:
    inp: Inputs = b["inp"]
    results = []
    gds_before = sha256_file(inp.gds)
    with tempfile.TemporaryDirectory(prefix="verify-whole-controls-") as tmp:
        work = Path(tmp)
        for spec in control_specs(inp):
            if args.only and spec["id"] not in args.only:
                continue
            print(f"control {spec['id']} ...", flush=True)
            res = run_control(spec, b, work, args)
            print(f"  detected={res['detected']} lvs={res['lvs']['status']} errors={res['lvs']['error_count']}", flush=True)
            results.append(res)
        # baseline re-run from the untouched golden inputs after every control
        print("baseline re-run after controls ...", flush=True)
        link, vdir, ref2 = stage(work / "baseline-again" / "trng_whole", inp.gds, b["ref_text"])
        again = run_pass("baseline-after-controls", link, ref2, inp, vdir, klt=args.klt, env=b["env"], pdk_root=b["pdk_root"])
    first, second = V.stable_lvs_view(b["run"]["lvs"]), V.stable_lvs_view(again["lvs"])
    rerun = {
        "status": again["lvs"]["status"],
        "error_count": again["lvs"]["error_count"],
        "stable_fields_equal_to_first_baseline": first == second,
        "stable_view": second,
        "pin_canonicalisation_clean": not (again["canon"]["ports_missing"] or again["canon"]["ports_duplicated"] or again["canon"]["joined_pins"]),
    }
    return {
        "schema_version": 1,
        "issue": 173,
        "not_signoff": V.not_signoff(b["pins"]),
        "golden_gds_sha256": gds_before,
        "golden_gds_unchanged": sha256_file(inp.gds) == gds_before,
        "reference_sha256": sha256_text(b["ref_text"]),
        "all_detected": all(r["detected"] for r in results),
        "controls": results,
        "baseline_rerun_after_controls": rerun,
    }


def publish_controls(summary: dict, pdk_root: str) -> None:
    CONTROLS_DIR.mkdir(parents=True, exist_ok=True)
    text = V.scrub_host(dumps(summary), pdk_root)
    (CONTROLS_DIR / "controls.json").write_text(text)
    md = [
        "# Fault controls (issue #173)",
        "",
        summary.get("not_signoff", NOT_SIGNOFF),
        "",
        "Each control is a disposable copy of the composed GDS (or of the LVS reference, where stated) run through the "
        "SAME extract -> pin canonicalisation -> mixed-level LVS pipeline as the baseline. The defect is proven present "
        "by an independent metal-level probe (klayout.db) *before* verification; the golden `trng_whole.gds` and "
        "`verify/lvs.ref.spice` hashes are re-checked after each control, and the unmodified baseline is re-run at the "
        "end.",
        "",
        "| control | kind | reached LVS | LVS | errors | error categories | evidence naming the net(s) | detected |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in summary["controls"]:
        md.append(
            f"| `{r['id']}` | {r['kind']} | {'yes' if r['reached_lvs_comparison'] else '**NO**'} | {r['lvs']['status']} | "
            f"{r['lvs']['error_count']} | {r['lvs']['error_categories']} | {r['lvs']['evidence']['errors_naming_them']} errors name "
            f"{r['lvs']['evidence']['named_nets']} | {'yes' if r['detected'] else '**NO**'} |"
        )
    rr = summary["baseline_rerun_after_controls"]
    md += [
        "",
        f"Baseline re-run after all controls: LVS `{rr['status']}`, {rr['error_count']} errors, stable report fields "
        f"{'identical to' if rr['stable_fields_equal_to_first_baseline'] else '**DIFFER FROM**'} the first baseline.",
        "",
        "Per-control defect proofs, LVS categories and mismatch examples are in `controls.json`.",
    ]
    (CONTROLS_DIR / "controls.md").write_text("\n".join(md) + "\n")


# --------------------------------------------------------------------------
# DRC coverage audit (issue #281)
# --------------------------------------------------------------------------


def klt_layers_doc(klt: str, env: dict[str, str], gds: Path, top: str) -> dict:
    return run_klt(["layers", str(gds), "--top", top, "--flattened", "--include-text"], env=env, klt=klt)


def pinned_deck_rules(klt: str, env: dict[str, str]) -> dict:
    return run_klt(["deck", "rules", "--deck", "sky130"], env=env, klt=klt)


def compute_audit(klt: str, env: dict[str, str]) -> dict:
    """Audit the committed drc.json's not-run rules and unruled layers against
    the committed stream. Raises A.AuditError on a deck-hash mismatch."""
    gds = SPEC_DIR / "trng_whole.gds"
    drc_path = VERIFY_DIR / "drc.json"
    if not drc_path.is_file():
        raise BuildError(f"no {rel(drc_path)} to audit -- run `verify-whole.py run` first")
    drc = load_json(drc_path)
    pinned = A.pinned_deck_hash(drc)
    deck_rules = pinned_deck_rules(klt, env)
    A.require_pinned(deck_rules.get("content_hash"), pinned, f"{klt} deck rules --deck sky130")
    return A.build_audit(
        drc_report=drc,
        deck_rules=deck_rules,
        layer_table=A.load_deck_layer_table(),
        layers_doc=klt_layers_doc(klt, env, gds, TOP),
        gds_sha256=sha256_file(gds),
        gds_rel=rel(gds),
        drc_rel=rel(drc_path),
        top=TOP,
    )


def publish_audit(doc: dict) -> None:
    if not doc["inputs"]["drc_report_input_matches_gds"]:
        raise BuildError("drc.json was not produced from the committed trng_whole.gds; refusing to publish an audit of a stale report")
    VERIFY_DIR.mkdir(parents=True, exist_ok=True)
    (VERIFY_DIR / AUDIT_JSON).write_text(A.dumps(doc))
    (VERIFY_DIR / AUDIT_MD).write_text(A.markdown(doc))
    leftovers = V.host_path_hits((VERIFY_DIR / AUDIT_JSON).read_text() + (VERIFY_DIR / AUDIT_MD).read_text())
    if leftovers:
        raise BuildError(f"host paths in the coverage audit: {leftovers[:5]}")


def audit_check(klt: str, env: dict[str, str]) -> list[str]:
    """Drift between the committed audit tables and a fresh audit."""
    path = VERIFY_DIR / AUDIT_JSON
    if not path.is_file():
        return [f"{AUDIT_JSON} is missing (run `verify-whole.py audit`)"]
    fresh = compute_audit(klt, env)
    drifts = A.drift(load_json(path), fresh)
    md = VERIFY_DIR / AUDIT_MD
    if not md.is_file() or md.read_text() != A.markdown(fresh):
        drifts.append(f"{AUDIT_MD} differs from the regenerated table")
    if not fresh["inputs"]["drc_report_input_matches_gds"]:
        drifts.append("drc.json input hash does not match trng_whole.gds")
    return [f"coverage audit: {d}" for d in drifts]


def audit_controls(klt: str, env: dict[str, str]) -> dict:
    """Controls 1-5 on synthetic GDS fixtures, counted by the real klt."""
    drc = load_json(VERIFY_DIR / "drc.json")
    rules = pinned_deck_rules(klt, env)
    A.require_pinned(rules.get("content_hash"), A.pinned_deck_hash(drc), f"{klt} deck rules --deck sky130")
    table = A.load_deck_layer_table()
    with tempfile.TemporaryDirectory(prefix="verify-whole-audit-controls-") as tmp:
        n = [0]

        def count_fn(spec: dict, extra: dict | None) -> dict:
            n[0] += 1
            gds = Path(tmp) / f"fixture-{n[0]}.gds"
            A.write_fixture(gds, spec, extra)
            return klt_layers_doc(klt, env, gds, A.CONTROL_TOP)

        return A.run_controls(real_drc=drc, real_rules=rules, table=table, count_fn=count_fn)


def publish_audit_controls(summary: dict) -> None:
    CONTROLS_DIR.mkdir(parents=True, exist_ok=True)
    (CONTROLS_DIR / AUDIT_CONTROLS_JSON).write_text(A.dumps(summary))
    (CONTROLS_DIR / AUDIT_CONTROLS_MD).write_text(
        A.controls_markdown(summary, "`klt layers --flattened --include-text` on each fixture GDS written with klayout.db")
    )


# --------------------------------------------------------------------------
# physical estimates (issue #283): informational density + naive antenna
# --------------------------------------------------------------------------


def compute_estimates() -> dict:
    """Fresh whole-block density + naive antenna-ratio document from the
    committed GDS and the committed extraction. Needs the klayout python
    module but no klt run and no PDK. Raises PE.EstimateError on a
    definition-level refusal (missing layer mapping, bad top cell)."""
    gds = SPEC_DIR / "trng_whole.gds"
    extract = VERIFY_DIR / "extract.json.gz"
    for path in (gds, extract):
        if not path.is_file():
            raise BuildError(f"no {rel(path)} -- the estimates read committed evidence, run their "
                             "generating commands first")
    return PE.compute(gds, extract, top=TOP, layer_table=A.load_deck_layer_table(),
                      extract_rel=rel(extract), gds_rel=rel(gds))


def publish_estimates(doc: dict) -> None:
    VERIFY_DIR.mkdir(parents=True, exist_ok=True)
    (VERIFY_DIR / PE.JSON_NAME).write_text(PE.dumps(doc))
    (VERIFY_DIR / PE.MD_NAME).write_text(PE.markdown(doc))
    leftovers = V.host_path_hits((VERIFY_DIR / PE.JSON_NAME).read_text() + (VERIFY_DIR / PE.MD_NAME).read_text())
    if leftovers:
        raise BuildError(f"host paths in the physical estimates: {leftovers[:5]}")


def estimates_check() -> list[str]:
    """Drift between the committed estimates and a fresh computation. A
    check computes in memory and never republishes the committed files."""
    path = VERIFY_DIR / PE.JSON_NAME
    if not path.is_file():
        return [f"{PE.JSON_NAME} is missing (run `verify-whole.py estimates`)"]
    fresh = compute_estimates()
    drifts = PE.drift(load_json(path), fresh)
    md = VERIFY_DIR / PE.MD_NAME
    if not md.is_file() or md.read_text() != PE.markdown(fresh):
        drifts.append(f"{PE.MD_NAME} differs from the regenerated table")
    if not fresh["inputs"]["gate_source_matches_gds"]:
        drifts.append("extract.json.gz input hash does not match trng_whole.gds (stale gate source)")
    return [f"physical estimates: {d}" for d in drifts]


def publish_estimates_controls(summary: dict) -> None:
    CONTROLS_DIR.mkdir(parents=True, exist_ok=True)
    (CONTROLS_DIR / PE.CONTROLS_JSON).write_text(A.dumps(summary))
    (CONTROLS_DIR / PE.CONTROLS_MD).write_text(PE.controls_markdown(summary))


# --------------------------------------------------------------------------
# check
# --------------------------------------------------------------------------


def check(args) -> int:
    if not VERIFY_DIR.joinpath("verify.json").is_file():
        raise BuildError(f"no committed {rel(VERIFY_DIR)}/verify.json -- run `verify-whole.py run` first")
    committed = load_json(VERIFY_DIR / "verify.json")
    # each --*-only flag scopes the check to its own drift gate and skips the
    # others entirely (the audit refuses to run at all on a deck other than
    # the pinned one, so the estimates-only path must not depend on it)
    if args.audit_only:
        audit_drifts = audit_check(args.klt, klt_env(os.environ.get("PDK_ROOT")))
        if audit_drifts:
            print("DRIFT in: " + "; ".join(audit_drifts))
            return 1
        print("verify-whole check --audit-only: DRC coverage audit reproduced")
        return 0
    if args.estimates_only:
        estimate_drifts = estimates_check()
        if estimate_drifts:
            print("DRIFT in: " + "; ".join(estimate_drifts))
            return 1
        print("verify-whole check --estimates-only: physical estimates reproduced")
        return 0
    # the coverage audit first: seconds, and it refuses (naming both hashes) on a deck other than the pinned one
    audit_drifts = audit_check(args.klt, klt_env(os.environ.get("PDK_ROOT")))
    # the physical estimates next: also seconds (klayout geometry, no klt run),
    # and deliberately part of the same drift gate as the audit (issue #283)
    estimate_drifts = estimates_check()
    with tempfile.TemporaryDirectory(prefix="verify-whole-check-") as tmp:
        b = build_baseline(args, Path(tmp))
        fresh = V.verify_report(b)
        drifts = list(audit_drifts) + list(estimate_drifts)
        if not layout_netlist_matches(VERIFY_DIR, committed):
            drifts.append("trng_whole.layout.spice is not the netlist the recorded LVS run read")
        for key in ("inputs_sha256", "reference", "verdict"):
            if committed[key] != fresh[key]:
                drifts.append(key)
        for key in ("status", "violation_count", "input_content_hash", "rules_checked"):
            if committed["drc"][key] != fresh["drc"][key]:
                drifts.append(f"drc.{key}")
        for key in ("status", "device_count", "device_counts", "net_count", "pin_count_raw", "abstracted_cell_types", "abstracted_instances", "warning_count", "dead_metal"):
            if committed["extract"][key] != fresh["extract"][key]:
                drifts.append(f"extract.{key}")
        raw_hash_same = committed["extract"]["raw_netlist_sha256"] == fresh["extract"]["raw_netlist_sha256"]
        for key in ("status", "mismatch_count", "error_count", "counts", "reference_sha256", "warnings_reviewed"):
            if committed["lvs"][key] != fresh["lvs"][key]:
                drifts.append(f"lvs.{key}")
        if raw_hash_same and committed["lvs"]["layout_netlist_sha256"] != fresh["lvs"]["layout_netlist_sha256"]:
            drifts.append("lvs.layout_netlist_sha256")
        if committed["endpoint_audit"] != fresh["endpoint_audit"]:
            drifts.append("endpoint_audit")
        for key in ("pins_before", "pins_after", "renamed", "ports_missing", "ports_duplicated", "joined_pins", "unnamed_pins"):
            if committed["pin_canonicalisation"][key] != fresh["pin_canonicalisation"][key]:
                drifts.append(f"pin_canonicalisation.{key}")
        c_sub = committed["pin_canonicalisation"].get("substrate_pin_strip") or {}
        f_sub = fresh["pin_canonicalisation"].get("substrate_pin_strip") or {}
        for key in ("stub_types_with_substrate_pin", "instances_stripped", "same_net_as_vgnd", "other_net"):
            if c_sub.get(key) != f_sub.get(key):
                drifts.append(f"pin_canonicalisation.substrate_pin_strip.{key}")
        if committed["coverage"] != fresh["coverage"]:
            drifts.append("coverage")
        cov_committed = load_json(VERIFY_DIR / "coverage.json")
        # not_signoff names the install that ran, which is provenance, not a result
        if {**cov_committed, "not_signoff": None} != {**b["coverage"], "not_signoff": None}:
            drifts.append("coverage.json")
        if (VERIFY_DIR / "lvs.ref.spice").read_text() != b["ref_text"]:
            drifts.append("lvs.ref.spice")
        # both raw and pin-canonicalised layout netlists carry klt's internal
        # anonymous $N net numbers (canonicalise_pins only renames top ports),
        # so their sha256 digests are only reproducible when raw_netlist_sha256
        # is; otherwise compare the structural, endpoint-audit and LVS fields
        note = []
        if not raw_hash_same:
            note.append("extracted netlist hashes differ (anonymous $N numbering is not stable across hosts); "
                        "compared the structural, endpoint-audit and LVS fields instead")
    if drifts:
        print("DRIFT in: " + "; ".join(drifts))
        return 1
    print("verify-whole check: committed evidence reproduced" + (" (" + "; ".join(note) + ")" if note else ""))
    return 0


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("command", choices=["run", "controls", "check", "all", "audit", "audit-controls",
                                        "estimates", "estimates-controls"])
    ap.add_argument("--klt", default=shutil.which("klt") or "klt")
    ap.add_argument("--spec-dir",
                    help="composition directory to verify (default layout/trng_whole; the two-word "
                         "block is layout/trng_whole_depth2, issue #703). Omitted, the module's "
                         "SPEC_DIR / VERIFY_DIR / CONTROLS_DIR stand as they are.")
    ap.add_argument("--allow-tool-drift", action="store_true")
    ap.add_argument("--audit-only", action="store_true", help="check: only the DRC coverage audit drift (no DRC/extract/LVS re-run)")
    ap.add_argument("--estimates-only", action="store_true",
                    help="check: only the physical-estimates drift (no audit, no DRC/extract/LVS re-run; issue #283)")
    ap.add_argument("--only", action="append", help="run only this control id (repeatable)")
    ap.add_argument("--no-publish", action="store_true", help="run and report but write nothing under layout/ (debugging)")
    ap.add_argument("--workdir", help="keep scratch output here (debugging; not deleted)")
    ap.add_argument("--reuse-extract", action="store_true", help="reuse an extraction already in --workdir (debugging; refuses to publish)")
    args = ap.parse_args(argv)
    global REUSE
    REUSE = args.reuse_extract
    # only an explicit --spec-dir re-points the module: omitted, callers that
    # set SPEC_DIR / VERIFY_DIR themselves (the dispatcher tests) keep control
    if args.spec_dir:
        global SPEC_DIR, VERIFY_DIR, CONTROLS_DIR
        use_spec_dir(REPO_ROOT / args.spec_dir)
    if args.reuse_extract and (not args.workdir or args.command != "run" or not args.no_publish):
        ap.error("--reuse-extract needs --workdir and only applies to `run --no-publish`")
    if args.only and args.command in ("controls", "all") and not args.no_publish:
        # a filtered run is a partial campaign: publishing it would replace the
        # canonical full fault-control evidence with a subset
        ap.error("--only runs a partial fault-control campaign and would overwrite the canonical full-campaign "
                 f"evidence in {rel(CONTROLS_DIR)}/; add --no-publish for debugging runs")
    try:
        if args.command == "check":
            return check(args)
        if args.command in ("audit", "audit-controls"):
            env = klt_env(os.environ.get("PDK_ROOT"))
            if args.command == "audit":
                doc = compute_audit(args.klt, env)
                if not args.no_publish:
                    publish_audit(doc)
                print(f"audit: rules {doc['summary']['rules_by_verdict']}, unruled layers {doc['summary']['unruled_by_verdict']}")
                return 0
            summary = audit_controls(args.klt, env)
            if not args.no_publish:
                publish_audit_controls(summary)
            for r in summary["controls"]:
                print(f"  {r['id']}: passed={r['passed']}")
            print(f"audit-controls: all_passed={summary['all_passed']}")
            return 0 if summary["all_passed"] else 1
        if args.command == "estimates":
            doc = compute_estimates()
            if not args.no_publish:
                publish_estimates(doc)
            print(f"estimates: {doc['density']['windows_total']} windows x {len(doc['density']['layers'])} layers; "
                  f"{len(doc['antenna']['nets'])} antenna nets rated "
                  f"({doc['coverage']['gate_area']['gate_nets_without_conductor_geometry']} gate nets without "
                  f"conductor geometry)")
            return 0
        if args.command == "estimates-controls":
            summary = PE.run_controls()
            if not args.no_publish:
                publish_estimates_controls(summary)
            for r in summary["controls"]:
                print(f"  {r['id']}: passed={r['passed']}")
            print(f"estimates-controls: all_passed={summary['all_passed']}")
            return 0 if summary["all_passed"] else 1
        import contextlib  # noqa: PLC0415

        ctx = contextlib.nullcontext(args.workdir) if args.workdir else tempfile.TemporaryDirectory(prefix="verify-whole-")
        with ctx as tmp:
            Path(tmp).mkdir(parents=True, exist_ok=True)
            b = build_baseline(args, Path(tmp))
            if args.command in ("run", "all"):
                if not args.no_publish:
                    publish_baseline(b)
                print(f"baseline: DRC {b['drc']['status']} ({b['drc']['violation_count']}), "
                      f"LVS {b['run']['lvs']['status']} ({b['run']['lvs']['error_count']} errors), "
                      f"{b['coverage']['ports_clean']}/{b['coverage']['ports']} ports clean")
            if args.command in ("controls", "all"):
                summary = run_controls(args, b)
                if args.no_publish:
                    print("controls: --no-publish, canonical controls evidence left untouched")
                else:
                    publish_controls(summary, b["pdk_root"])
                print(f"controls: all_detected={summary['all_detected']} baseline_rerun={summary['baseline_rerun_after_controls']['status']}")
                if not summary["all_detected"] or summary["baseline_rerun_after_controls"]["status"] != "match":
                    return 1
        return 0
    except (BuildError, A.AuditError, PE.EstimateError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
