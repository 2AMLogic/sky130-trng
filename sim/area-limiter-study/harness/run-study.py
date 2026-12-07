#!/usr/bin/env python3
"""Run the area-limiter study (issue #599) end to end and mint its record.

Steps, in the order the issue numbers them:

1. resolve the Liberty deck the committed synthesis record pins
   (``sha256:8e78e14...``), asserting the hash, from the installed sky130A
   PDK roots (``sim/pdk.json`` search order);
2. item 1 -- ``attribute_digital_area`` over the committed unconstrained
   netlist (baseline attribution) and over this host's baseline-control and
   variant netlists (same attribution rule, as cross-checks);
3. item 1 -- ``klt synthesize`` twice through the installed ``klt``: a
   baseline control (four-word RTL from the September synthesis record) and the depth-2 FIFO variant
   (``harness/variant_fifo2.v``);
4. item 1 -- the functional suite against the normative model: the exact
   directed program of ``sim/digital-rtl-equivalence/`` (``build_program``) run against the variant RTL
   and against the variant mapped netlist (Icarus, FUNCTIONAL +
   UNIT_DELAY), with per-phase match/divergence classification;
5. item 2 -- ``fold_sampler_core`` (placement dry run);
6. item 3 -- ``composition_overhead`` (exact rectangle account);
7. item 4 -- ``combine_options`` (both baselines);
8. mint the append-only record (``level: gate`` for the netlist
   measurements; every layout figure carries its own confidence label
   in-body) with all raw outputs stored in the fleet artifact store.

Usage::

    python3 sim/area-limiter-study/harness/run-study.py            # dry run
    python3 sim/area-limiter-study/harness/run-study.py --emit-record

Nothing outside ``sim/area-limiter-study/`` is written.  ``digital/rtl/``,
``layout/``, ``spec/`` are read-only inputs.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
HARNESS = Path(__file__).resolve().parent
sys.path.insert(0, str(HARNESS))
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "sim" / "bin"))
sys.path.insert(0, str(REPO_ROOT / "sim" / "digital-synthesis" / "harness"))
sys.path.insert(0, str(REPO_ROOT / "sim" / "digital-rtl-equivalence" / "harness"))
sys.path.insert(0, str(REPO_ROOT / "sim" / "tests"))
sys.path.insert(0, str(REPO_ROOT / "layout" / "bin"))

import attribute_digital_area as ada  # noqa: E402
import combine_options  # noqa: E402
import composition_overhead  # noqa: E402
import fold_sampler_core  # noqa: E402
import gate_cosim  # noqa: E402
from _hashing import sha256_file  # noqa: E402
from loadmod import load_module  # noqa: E402

rtl_cosim = load_module(
    "rtl_cosim", REPO_ROOT / "sim" / "digital-rtl-equivalence" / "harness" /
    "rtl-cosim.py")
build_program = rtl_cosim.build_program
FOUR_WORD_REV = "a4c3194f38b9a13225ad6ebd0c70d82ec73df90c"

SEED = 20260905  # the committed suite's seed (digital-rtl-equivalence)
DECK_BASENAME = "sky130_fd_sc_hd__tt_025C_1v80.lib"


def resolve_liberty() -> Path:
    for root in (Path.home() / ".volare", Path.home() / ".ciel"):
        cand = root / "sky130A" / "libs.ref" / "sky130_fd_sc_hd" / "lib" / \
            DECK_BASENAME
        if cand.exists():
            digest = sha256_file(cand)
            if digest == ada.DECK_SHA256:
                return cand
    raise SystemExit(
        f"error: no installed sky130A deck matches the pinned hash "
        f"{ada.DECK_SHA256}")


def run_klt_synthesize(request: dict, workdir: Path, label: str) -> dict:
    """Run ``klt synthesize`` in workdir; return response + netlist path."""
    workdir.mkdir(parents=True, exist_ok=True)
    req_path = workdir / f"{label}.json"
    req_path.write_text(json.dumps(request, indent=2) + "\n")
    proc = subprocess.run(
        ["klt", "synthesize", str(req_path), "--format", "json"],
        cwd=workdir, capture_output=True, text=True, timeout=900)
    (workdir / f"{label}-stderr.log").write_text(proc.stderr)
    if proc.returncode != 0:
        raise SystemExit(
            f"error: klt synthesize ({label}) failed rc={proc.returncode}:\n"
            f"{proc.stderr[-2000:]}")
    response = json.loads(proc.stdout)
    (workdir / f"{label}-response.json").write_text(json.dumps(
        response, indent=2, sort_keys=True) + "\n")
    # klt writes the netlist under <cwd>/.klt/synthesize/<run_id>/
    run_id = response.get("run_id")
    klt_dir = workdir / ".klt" / "synthesize" / run_id
    netlists = sorted(klt_dir.glob("*_synth.v"))
    netlist = netlists[0] if netlists else None
    return {"response": response, "request_path": req_path,
            "netlist": netlist, "stderr_log": workdir / f"{label}-stderr.log"}


def four_word_control(workdir: Path) -> Path:
    """Materialise the RTL input identified by the four-word mapping record."""
    path = workdir / "four-word-control.v"
    path.write_bytes(subprocess.check_output(
        ["git", "show", f"{FOUR_WORD_REV}:digital/rtl/trng_digital.v"], cwd=REPO_ROOT))
    provenance = json.loads(ada.COMMITTED_RESPONSE.read_text())["provenance"]
    if sha256_file(path, prefix=True) != provenance["input"]["content_hash"]:
        raise SystemExit("four-word control differs from the recorded synthesis input")
    return path


def synthesize_request(template: str, rtl_path: Path) -> dict:
    request = json.loads((HARNESS / "requests" / template).read_text())
    request["sources"] = [str(rtl_path)]
    return request


def rtl_trace_rtl(cycles, workdir: Path, rtl: Path) -> list[str]:
    """The committed suite's RTL observation trace, against `rtl`."""
    workdir.mkdir(parents=True, exist_ok=True)
    lines, _ = rtl_cosim.rtl_trace(cycles, workdir, rtl=rtl)
    return lines


def suite_vs_model(actual: list[str], expected: list[str],
                   phases: list[tuple[str, int, int]]) -> dict:
    n = min(len(expected), len(actual))
    diffs = [i for i in range(n) if expected[i] != actual[i]]
    per_phase = []
    for name, start, end in phases:
        seg = [i for i in diffs if start <= i < end]
        per_phase.append({"phase": name, "start": start, "end": end,
                          "mismatches": len(seg),
                          "first_mismatch": seg[0] if seg else None,
                          "match": not seg})
    return {
        "length_ok": len(expected) == len(actual),
        "cycles": len(expected),
        "mismatch_count": len(diffs),
        "first_mismatch_cycle": diffs[0] if diffs else None,
        "pass": not diffs and len(expected) == len(actual),
        "per_phase": per_phase,
    }


def model_trace(cycles, fifo_depth: int) -> list[str]:
    """Run the normative model at the depth under comparison."""
    import digital.model as dm
    dut = dm.TrngDigital(fifo_depth=fifo_depth)
    out = []
    for (raw_bit, raw_valid, addr, we, re, wdata, ready) in cycles:
        obs = dut.cycle(raw_bit=raw_bit, raw_valid=raw_valid, addr=addr,
                        we=we, wdata=wdata, re=re, out_ready=ready)
        out.append(f"{obs['bus_rdata']:08x} {obs['out_valid']} "
                   f"{obs['out_data']:08x} {obs['alarm']} {obs['gated']} "
                   f"{obs['startup_done']}")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--emit-record", action="store_true")
    ap.add_argument("--keep", type=Path, default=None,
                    help="keep run artifacts here (default: a tempdir)")
    ap.add_argument("--geometry-from", metavar="RECORD_ID",
                    help="recalculate items 2-4 using the FIFO-2 synthesis area "
                         "in this study's named gate record")
    ap.add_argument("--supersedes", default=None,
                    help="record id this run's record corrects; written to "
                         "the record's Supersedes field")
    args = ap.parse_args(argv)

    if args.geometry_from:
        return replay_geometry(args.geometry_from, args.emit_record, args.supersedes)

    for tool in ("klt", "yosys", "iverilog"):
        if shutil.which(tool) is None:
            print(f"error: {tool} not on PATH -- a missing tool is not "
                  "evidence", file=sys.stderr)
            return 2

    # resolve once: klt runs with cwd = the request's parent, so a relative
    # --keep would otherwise be re-resolved against that directory
    workdir = (args.keep or Path(tempfile.mkdtemp(
        prefix="area-limiter-"))).resolve()
    workdir.mkdir(parents=True, exist_ok=True)

    liberty = resolve_liberty()

    # ---- item 1a: baseline attribution over the committed netlist --------
    attr_out = workdir / "attribution-baseline-committed.json"
    rc = ada.main(["--liberty", str(liberty), "--out", str(attr_out)])
    if rc != 0:
        print("error: baseline attribution failed", file=sys.stderr)
        return rc
    attribution = json.loads(attr_out.read_text())

    # ---- item 1b: syntheses through klt ----------------------------------
    base = run_klt_synthesize(
        synthesize_request("baseline-control.json", four_word_control(workdir)),
        workdir / "synthesize", "baseline-control")
    var = run_klt_synthesize(
        synthesize_request("variant-fifo2.json", HARNESS / "variant_fifo2.v"),
        workdir / "synthesize", "variant-fifo2")

    # attribution of the same-tool baseline control (cross-check) and the
    # variant netlist, same rule (the variant's storage anchors are 64+64
    # bits: FIFO depth 2 keeps the same names but half the words)
    base_resp = json.loads((workdir / "synthesize" /
                            "baseline-control-response.json").read_text())
    var_resp = json.loads((workdir / "synthesize" /
                           "variant-fifo2-response.json").read_text())
    ctrl_counts_path = workdir / "baseline-control-counts.json"
    ctrl_counts_path.write_text(json.dumps({
        "instance_count": base_resp["instance_count"],
        "area_um2": base_resp["area_um2"],
        "instance_counts_by_type": base_resp["instance_counts_by_type"],
    }, indent=2) + "\n")
    attr_ctrl_out = workdir / "attribution-baseline-control.json"
    rc = ada.main(["--liberty", str(liberty),
                   "--netlist", str(base["netlist"]),
                   "--response", str(ctrl_counts_path),
                   "--out", str(attr_ctrl_out)])
    if rc != 0:
        return rc
    attr_ctrl = json.loads(attr_ctrl_out.read_text())

    var_counts_path = workdir / "variant-fifo2-counts.json"
    var_counts_path.write_text(json.dumps({
        "instance_count": var_resp["instance_count"],
        "area_um2": var_resp["area_um2"],
        "instance_counts_by_type": var_resp["instance_counts_by_type"],
    }, indent=2) + "\n")
    attr_var_out = workdir / "attribution-variant-fifo2.json"
    rc = ada.main(["--liberty", str(liberty),
                   "--netlist", str(var["netlist"]),
                   "--response", str(var_counts_path),
                   "--expect-raw-bits", "64", "--expect-cond-bits", "64",
                   "--out", str(attr_var_out)])
    if rc != 0:
        print("error: variant attribution failed", file=sys.stderr)
        return rc
    attr_var = json.loads(attr_var_out.read_text())

    # ---- item 1c: functional suite vs the normative model ----------------
    cycles, phases = build_program(SEED)
    expected = model_trace(cycles, fifo_depth=4)
    var_rtl_obs = rtl_trace_rtl(cycles, workdir / "suite-rtl",
                                HARNESS / "variant_fifo2.v")
    suite_rtl = suite_vs_model(var_rtl_obs, expected, phases)
    libs_ref = liberty.parents[2]
    (workdir / "suite-gate").mkdir(parents=True, exist_ok=True)
    var_gate_obs, _stdout = gate_cosim.gate_trace(
        cycles, workdir / "suite-gate", var["netlist"], libs_ref)
    suite_gate = suite_vs_model(var_gate_obs, expected, phases)
    suite_gate["gate_matches_rtl"] = var_gate_obs == var_rtl_obs
    # the meaningful functional check: the variant vs the normative model
    # with the model's OWN fifo_depth parameter set to 2
    expected_d2 = model_trace(cycles, fifo_depth=2)
    suite_rtl_d2 = suite_vs_model(var_rtl_obs, expected_d2, phases)
    suite_gate_d2 = suite_vs_model(var_gate_obs, expected_d2, phases)
    suite_gate_d2["gate_matches_rtl"] = var_gate_obs == var_rtl_obs
    (workdir / "suite-rtl.json").write_text(json.dumps(
        {"seed": SEED, "rtl_vs_model": suite_rtl,
         "rtl_vs_model_depth2": suite_rtl_d2}, indent=2) + "\n")
    (workdir / "suite-gate.json").write_text(json.dumps(
        {"seed": SEED, "gate_vs_model": suite_gate,
         "gate_vs_model_depth2": suite_gate_d2}, indent=2) + "\n")

    # ---- items 2-4 --------------------------------------------------------
    summary = {
        "item1_attribution": {
            "rows": attribution["rows"],
            "reconciliation": attribution["reconciliation"],
            "anchors": attribution["n_anchors"],
            "liberty_sha256": attribution["liberty_sha256"],
            "baseline_control_same_tool": {
                "klt": base_resp["provenance"]["klt_version"],
                "yosys": base_resp["engine_version"],
                "instance_count": base_resp["instance_count"],
                "area_um2": base_resp["area_um2"],
                "attribution_reconciles":
                    attr_ctrl["reconciliation"],
            },
            "variant_fifo2": {
                "instance_count": var_resp["instance_count"],
                "area_um2": var_resp["area_um2"],
                "sequential_area_um2": var_resp["sequential_area_um2"],
                "delta_vs_same_tool_baseline_um2": round(
                    var_resp["area_um2"] - base_resp["area_um2"], 4),
                "delta_pct": round(
                    100.0 * (var_resp["area_um2"] - base_resp["area_um2"])
                    / base_resp["area_um2"], 2),
                "attribution_rows": attr_var["rows"],
                "attribution_reconciliation": attr_var["reconciliation"],
            },
        },
        "item1_functional_suite": {
            "seed": SEED,
            "rtl_vs_model": suite_rtl,
            "gate_vs_model": suite_gate,
            "rtl_vs_model_depth2": suite_rtl_d2,
            "gate_vs_model_depth2": suite_gate_d2,
        },
        **geometry_summary(var_resp["area_um2"]),
    }
    (workdir / "study-summary.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n")

    combine = summary["item4_combine"]
    print(json.dumps({
        "workdir": str(workdir),
        "attribution_total": attribution["reconciliation"],
        "baseline_control": {
            "instances": base_resp["instance_count"],
            "area_um2": base_resp["area_um2"]},
        "variant": {
            "instances": var_resp["instance_count"],
            "area_um2": var_resp["area_um2"]},
        "suite_rtl_pass": suite_rtl["pass"],
        "suite_gate_pass": suite_gate["pass"],
        "rtl_vs_four_word_first_mismatch": suite_rtl["first_mismatch_cycle"],
        "gate_vs_four_word_first_mismatch": suite_gate["first_mismatch_cycle"],
        "rtl_vs_two_word_pass": suite_rtl_d2["pass"],
        "gate_vs_two_word_pass": suite_gate_d2["pass"],
        "best_combined_mm2": combine["best_area_mm2"],
        "reaches_target": combine["reaches_target"],
    }, indent=2))

    # The study variant must agree at depth two and expose the depth change
    # under the historical four-word comparison on the same stimulus.
    if not (suite_rtl_d2["pass"] and suite_gate_d2["pass"]
            and suite_gate["gate_matches_rtl"] and suite_rtl["length_ok"]
            and suite_rtl["mismatch_count"] > 0):
        print("error: FIFO-depth comparisons did not reproduce", file=sys.stderr)
        return 1

    if not args.emit_record:
        print("dry run (no record minted); rerun with --emit-record",
              file=sys.stderr)
        return 0

    # ---- item 5: mint the record ------------------------------------------
    from evidence_record import mint_behavioral_record
    tools = {
        "klt": base_resp["provenance"]["klt_version"],
        "yosys": base_resp["engine_version"],
        "iverilog": rtl_cosim.iverilog_version(),
        "open_pdks": base_resp["provenance"]["pdk"]["version"],
        "liberty_deck": attribution["liberty_sha256"],
    }
    artifacts = [
        attr_out, attr_ctrl_out, attr_var_out,
        workdir / "synthesize" / "baseline-control.json",
        workdir / "synthesize" / "baseline-control-response.json",
        workdir / "synthesize" / "variant-fifo2.json",
        workdir / "synthesize" / "variant-fifo2-response.json",
        workdir / "suite-rtl.json",
        workdir / "suite-gate.json",
        workdir / "study-summary.json",
    ]
    netlist_copy = workdir / "variant-fifo2-trng_digital_synth.v"
    shutil.copy2(var["netlist"], netlist_copy)
    artifacts.append(netlist_copy)
    suite_copy_rtl = workdir / "variant-fifo2-rtl-observations.txt"
    shutil.copy2(workdir / "suite-rtl" / "rtl-observations.txt", suite_copy_rtl)
    artifacts.append(suite_copy_rtl)
    suite_copy_gate = workdir / "variant-fifo2-gate-observations.txt"
    shutil.copy2(workdir / "suite-gate" / "gate-observations.txt",
                 suite_copy_gate)
    artifacts.append(suite_copy_gate)

    body = build_record_body(summary, var_resp, base_resp)
    claim = build_claim(summary, var_resp, base_resp)
    rid = mint_behavioral_record(
        REPO_ROOT, "area-limiter-study", claim, body, summary,
        level="gate", seeds={"suite_stimulus_seed": SEED},
        artifacts=artifacts, tools=tools, supersedes=args.supersedes)
    print(f"record minted: {rid}", file=sys.stderr)
    return 0


def geometry_summary(variant_area: float, source: str | None = None) -> dict:
    return {
        "item2_fold": fold_sampler_core.main(),
        "item3_composition_overhead": composition_overhead.main(),
        "item4_combine": combine_options.main(variant_area, synthesis_record=source),
    }


def replay_geometry(record_id: str, emit: bool, supersedes: str | None) -> int:
    records = HARNESS.parent / "records"
    if Path(record_id).name != record_id:
        raise SystemExit("--geometry-from expects a record ID in this study")
    source = json.loads((records / f"{record_id}.json").read_text())
    if (source["slug"] != "area-limiter-study" or source["record_id"] != record_id
            or source["level"] != "gate"):
        raise SystemExit("expected the named gate-level synthesis record")
    variant_area = source["item1_attribution"]["variant_fifo2"]["area_um2"]
    summary = geometry_summary(variant_area, record_id)
    summary["source_gate_record"] = record_id
    summary["source_artifact_manifest"] = source["artifact_manifest"]
    if not emit:
        print(json.dumps(summary, indent=2))
        return 0

    from evidence_record import mint_behavioral_record
    cb = summary["item4_combine"]
    f2 = summary["item2_fold"]["fold_f2"]
    f2_bare = cb["f2_bare_ring_edge_aligned"]
    claim = ("Among the modeled square digital macros (aspect ratio 1.0), "
             f"the lowest fixed-pin-edge estimate is {cb['best_area_mm2']:.6f} "
             f"mm2 (F1). The lowest edge-aligned estimate is "
             f"{cb['best_edge_aligned_area_mm2']:.6f} mm2 (F2, recorded, not "
             f"recommended) against the {cb['target_mm2']} mm2 target. The "
             "fixed-pin-edge folded figures are bbox packing bounds (no east "
             "routing corridor sized). Both depend on fitting the folded "
             "Q fanout and use a synthesis-scaled die (cross-run scale from "
             "unconstrained synthesis to rep65 die). F2 reuses "
             f"ro_array_core's {f2['reused_array_span_um']['width_um']:.3f} x "
             f"{f2['reused_array_span_um']['height_um']:.3f} um spans as an "
             "unverified buffer/XOR/routing allowance (bare "
             f"{f2['ring_master_bbox_um']['height_um']:.3f} um ro_ring5 height "
             f"gives {f2_bare['area_mm2']:.6f} mm2) and leaves vertical ring "
             "decorrelation unmeasured.")
    body = (f"## Item 1 — source measurement\n\n"
            f"The [gate record]({record_id}.md) supplies the FIFO-2 synthesis "
            f"area of {variant_area:,.4f} um2 at tt, 25 °C, 1.80 V. "
            f"It contains the functional area attribution and the RTL and gate "
            f"comparisons. This reduction recalculates items 2–4 from that "
            f"measurement and the committed layout geometry. "
            f"[Area comparison, electrical baseline and market context](../README.md#area-comparison) · "
            f"[Gate and geometry replay revisions](../README.md#reproducing)\n\n"
            + build_geometry_body(summary))
    rid = mint_behavioral_record(
        REPO_ROOT, "area-limiter-study", claim, body, summary,
        level="geometric estimate", supersedes=supersedes or record_id)
    print(f"record minted: {rid}", file=sys.stderr)
    return 0


def overhead_share_phrase(oh: dict, cb: dict) -> str:
    share = oh["removable_by_tighter_floorplan"]["share_of_non_macro_pct"]
    recovery = [row["recovered_vs_fixed_um2"] for row in cb["rows"]
                if row["topology"] == "edge-aligned"]
    return (f"{share:.0f}% of it sits in the two stacking-artifact rectangles. "
            f"Subtracting the aligned bounding-box area from the fixed area "
            f"for each pair of identical macros gives estimated recovery "
            f"of {min(recovery):+,.0f} to {max(recovery):+,.0f} um2 "
            f"(the fixed side is a bbox packing bound with no east routing "
            f"corridor sized)")


def ranking_margin(rows: dict) -> tuple[float, float, float, float, str]:
    """(fifo, runner_up, residual, margin, runner_up_name) for the ranking.

    margin = fifo - runner_up - residual: what FIFO storage keeps over the
    runner-up even if the whole shared/unassigned residual were the
    runner-up's. The ranking is conclusive only when margin > 0.
    """
    skip = ("fifo_storage_raw", "fifo_storage_cond", "shared", "unassigned")
    fifo = rows["fifo_storage_raw"]["area_um2"] + \
        rows["fifo_storage_cond"]["area_um2"]
    name, runner_up = max(((k, v["area_um2"]) for k, v in rows.items()
                           if k not in skip),
                          key=lambda kv: kv[1], default=("(none)", 0.0))
    residual = rows.get("shared", {"area_um2": 0})["area_um2"] + \
        rows.get("unassigned", {"area_um2": 0})["area_um2"]
    return fifo, runner_up, residual, fifo - runner_up - residual, name


def build_claim(s: dict, var_resp: dict, base_resp: dict) -> str:
    """The record's headline, generated from this run's measured values."""
    rows = s["item1_attribution"]["rows"]
    total = s["item1_attribution"]["reconciliation"]["area_total_um2"]
    fifo = rows["fifo_storage_raw"]["area_um2"] + \
        rows["fifo_storage_cond"]["area_um2"]
    f1, f2 = s["item2_fold"]["fold_f1"], s["item2_fold"]["fold_f2"]
    oh = s["item3_composition_overhead"]
    cb = s["item4_combine"]
    d2 = s["item1_functional_suite"]["rtl_vs_model_depth2"]
    delta_pct = s["item1_attribution"]["variant_fifo2"]["delta_pct"]
    margin = ranking_margin(rows)[3]
    lead = ("conclusive against the shared/unassigned residual"
            if margin > 0 else
            "INCONCLUSIVE: the shared/unassigned residual could change the "
            "winner")
    leader = ("is the largest functional consumer" if margin > 0 else
              "leads the attributable functional consumers")
    reach = "meets" if cb["reaches_target"] else "misses"
    return (
        f"FIFO storage {leader} of the four-word "
        f"unconstrained trng_digital netlist ({fifo:,.1f} um2 of "
        f"{total:,.1f}, {100.0 * fifo / total:.1f}%, {lead}); a depth-2 FIFO variant synthesizes at "
        f"{var_resp['area_um2']:,.1f} um2 ({delta_pct:+.1f}% vs same-tool "
        f"baseline) and, while it diverges from the depth-4 normative model "
        f"at the depth-observable checks, it MATCHES the normative model's "
        f"own fifo_depth=2 parameterisation bit-for-bit over the full "
        f"{d2['cycles']}-cycle directed program (RTL and mapped netlist); a "
        f"folded sampler_core (F1) estimates {f1['width_um']} x "
        f"{f1['height_um']} um with ring symmetry intact; composition "
        f"overhead is {oh['non_macro_share_pct']}% of the committed whole "
        f"block and {overhead_share_phrase(oh, cb)}. With the digital aspect "
        f"ratio fixed at 1.0 (square macros), the best fixed-pin-edge estimate "
        f"is {cb['best_area_mm2']:.6f} mm2 and {reach} the {cb['target_mm2']} mm2 "
        f"target ({cb['best_area_mm2'] / cb['target_mm2']:.3f}x). Folded "
        f"fixed-pin-edge estimates omit the east routing corridor. The best "
        f"edge-aligned estimate is {cb['best_edge_aligned_area_mm2']:.6f} mm2 "
        f"(F2, recorded, not recommended). Both assume Q fanout fits and use "
        f"scaled digital area. F2 reuses ro_array_core's full spans as an "
        f"unverified buffer/XOR/routing allowance and leaves vertical ring "
        f"decorrelation unmeasured. The digital macro is the largest "
        f"contributor in the best fixed-pin-edge row."
    )


def build_record_body(s: dict, var_resp: dict, base_resp: dict) -> str:
    rows = s["item1_attribution"]["rows"]
    order = sorted(rows.items(), key=lambda kv: -kv[1]["area_um2"])
    total = s["item1_attribution"]["reconciliation"]["area_total_um2"]
    tbl = ["| function | instances | Liberty area um2 | share |",
           "|---|---|---|---|"]
    for name, r in order:
        tbl.append(f"| {name} | {r['instances']} | {r['area_um2']:.4f} | "
                   f"{100.0 * r['area_um2'] / total:.1f}% |")
    fifo, runner_up, residual, margin, runner_up_name = ranking_margin(rows)
    if margin > 0:
        margin_phrase = "FIFO storage stays the leader by"
        verdict = ("--> the ranking is conclusive; no measured basis forces "
                   "the inconclusive branch.")
    else:
        margin_phrase = "FIFO storage's margin over the runner-up would be"
        verdict = ("--> the ranking is INCONCLUSIVE: the residual could "
                   "change the winner, so FIFO storage is not asserted as "
                   "the leader; adopt the variant on the measured rationale "
                   "above, not on the ranking.")

    n_inst = sum(r["instances"] for r in rows.values())
    cycles = s["item1_functional_suite"]["rtl_vs_model"]["cycles"]
    base_total_committed = 22203.7952  # the committed 0.69-post figure
    ctrl_pct = 100.0 * (base_total_committed - base_resp["area_um2"]) \
        / base_total_committed
    ph_rtl = s["item1_functional_suite"]["rtl_vs_model"]["per_phase"]
    ph_tbl = ["| suite phase (seed 20260905) | RTL vs model | gate vs model |",
              "|---|---|---|"]
    gate_by_name = {p["phase"]: p
                    for p in s["item1_functional_suite"]
                    ["gate_vs_model"]["per_phase"]}
    for p in ph_rtl:
        rtl_cell = ("match" if p["match"]
                    else f"mismatches @ {p['first_mismatch']}")
        g = gate_by_name.get(p["phase"])
        gate_cell = ("match" if g and g["match"]
                     else f"mismatches @ {g['first_mismatch'] if g else '?'}")
        ph_tbl.append(f"| {p['phase']} | {rtl_cell} | {gate_cell} |")
    return "\n".join([
        "## Item 1 -- four-word digital area by function (measured)",
        "",
        f"Attribution rule, anchors and reconciliation: "
        f"`harness/attribute_digital_area.py` docstring. Every one of the "
        f"{n_inst:,} instances owns exactly one row; rows sum to {total:.4f} um2 "
        f"against the Liberty deck the committed record pins "
        f"(sha256:8e78e144...). The storage anchors cover 128 distinct "
        f"`raw_mem` and 128 distinct `cond_mem` Q-driven bits.",
        "",
        *tbl,
        "",
        f"Ranking: FIFO storage (raw + cond) = {fifo:.4f} um2 "
        f"({100.0 * fifo / total:.1f}%) vs runner-up attributable function "
        f"{runner_up_name} at {runner_up:.4f} um2. Even if the entire "
        f"shared + unassigned residual ({residual:.4f} um2) belonged to the "
        f"runner-up, {margin_phrase} "
        f"{margin:.4f} um2 "
        f"{verdict}",
        "",
        f"Same-tool baseline control (this run, klt "
        f"{base_resp['provenance']['klt_version']}, yosys "
        f"{base_resp['engine_version']}, open_pdks "
        f"{base_resp['provenance']['pdk']['version']} -- the forward pin of "
        f"#314; the resolved Liberty deck hashes to the SAME "
        f"sha256:8e78e144... the committed 20260910 record pins, so the "
        f"areas are directly comparable): {base_resp['instance_count']} "
        f"instances, {base_resp['area_um2']} um2 -- {ctrl_pct:.3f}% below the "
        f"committed 0.69-post figure; per-type attribution of the control "
        f"netlist reconciles identically.",
        "",
        f"Variant (depth-2 FIFO per path, `harness/variant_fifo2.v`, exact "
        f"diff vs the four-word RTL at a4c3194): "
        f"{var_resp['instance_count']} instances, {var_resp['area_um2']} "
        f"um2, sequential {var_resp['sequential_area_um2']} um2 = "
        f"{s['item1_attribution']['variant_fifo2']['delta_pct']}% vs the "
        f"same-tool baseline. Under the same attribution rule the variant's "
        f"FIFO rows shrink from "
        f"{rows['fifo_storage_raw']['area_um2'] + rows['fifo_storage_cond']['area_um2']:.1f} "
        f"to "
        f"{s['item1_attribution']['variant_fifo2']['attribution_rows'].get('fifo_storage_raw', {'area_um2': 0})['area_um2'] + s['item1_attribution']['variant_fifo2']['attribution_rows'].get('fifo_storage_cond', {'area_um2': 0})['area_um2']:.1f} "
        f"um2 (the variant's storage anchors cover 64+64 Q-driven bits, "
        f"exactly what depth 2 implies; every other row keeps the same "
        f"rule).",
        "",
        "### Functional suite vs the normative model",
        "",
        *ph_tbl,
        "",
        f"First divergence cycle (RTL vs model): "
        f"{s['item1_functional_suite']['rtl_vs_model']['first_mismatch_cycle']}"
        f" of {s['item1_functional_suite']['rtl_vs_model']['cycles']}; gate "
        f"vs model: "
        f"{s['item1_functional_suite']['gate_vs_model']['first_mismatch_cycle']}"
        f"; the mapped netlist reproduces the variant RTL trace "
        f"{'bit-for-bit' if s['item1_functional_suite']['gate_vs_model']['gate_matches_rtl'] else 'WITH DIFFERENCES (investigate!)'}. "
        "The failing phases are exactly the depth-observable ones: the "
        "first mismatch is a STATUS read whose RAW_LEVEL field saturates at "
        "2 instead of 4, and every later phase that reads the FIFOs or "
        "STATUS inherits the occupancy difference; the phases that never "
        "observe a full FIFO match the model. "
        "The variant is intentionally NOT sequentially equivalent to the "
        "normative model at the historical depth 4 (observable FIFO depth), "
        "so `klt equiv` is not run against it. Against the normative "
        "model's OWN `fifo_depth=2` parameterisation "
        "(`TrngDigital(fifo_depth=2)` -- the model already parameterises "
        "depth; nothing in `digital/model/` is modified) the variant RTL "
        f"{'MATCHES' if s['item1_functional_suite']['rtl_vs_model_depth2']['pass'] else 'DOES NOT MATCH'} "
        f"the full {cycles}-cycle directed program "
        f"({s['item1_functional_suite']['rtl_vs_model_depth2']['mismatch_count']} "
        "mismatches), and the mapped netlist "
        f"{'matches too' if s['item1_functional_suite']['gate_vs_model_depth2']['pass'] else 'does not'}. "
        "DR-0004 §4.4 now specifies two words per path (#610/#701). "
        "This experiment uses the study RTL. The production two-word mapping "
        "and equivalence evidence is in the digital-synthesis study.",
        "",
        build_geometry_body(s),
    ])


def build_geometry_body(s: dict) -> str:
    rt = s["item2_fold"]["fold_f1"]["routing"]
    legs = ", ".join(f"{net} {length:.2f}" for net, length in rt["omitted_chain_legs_um"].items())
    route_tbl = [
        "F1 added routing, recomputed from the folded net endpoints "
        "(`fold_f1.routing`; Manhattan length between the moved committed "
        "port coordinates, retained detours, and the RO1 bridge. v/h are the "
        "endpoint spans). Lengths count individual recipe polylines. Vertical "
        "spans of the ro2/ro3 hauls are unchanged because the array and "
        "row B move together.",
        "",
        "| net | unfolded um (v / h) | folded um (v / h) | delta um |",
        "|---|---|---|---|",
    ]
    for n in rt["nets"]:
        route_tbl.append(
            f"| {n['net']} | {n['unfolded_um']} "
            f"({n['unfolded_vertical_um']} / {n['unfolded_horizontal_um']}) "
            f"| {n['folded_um']} ({n['folded_vertical_um']} / "
            f"{n['folded_horizontal_um']}) | {n['delta_um']:+} |")
    route_tbl += [
        "",
        f"Data hauls net {rt['data_nets_net_delta_um']:+} um. The folded met1 "
        "rail extensions are " + " and ".join(
            f"{net.upper()} {ext['length_um']:.3f} um "
            f"(x = {ext['rail_end_x_um']:.3f} to {ext['strap_x_um']:.3f} um)"
            for net, ext in rt["supply_extensions"].items()) +
        f", totaling {rt['supply_strap_horizontal_extension_um']:.3f} um. "
        f"Row risers (vdd, vss, clk, rst_n) {rt['row_risers_um']:+} um; "
        f"omitted sr1-to-sr2 chain legs ({legs} um), "
        f"total saving {rt['rail_and_control_chain_saving_um']:+} um. Internal "
        f"routing adds {rt['gross_added_um']} um gross and changes by "
        f"{rt['net_total_um']} um net. Assumptions: "
        + "; ".join(rt["assumed_detours"]) + ". Not modelled: "
        + rt["not_modelled"] + ".",
    ]
    se = s["item2_fold"]["fold_f1"]["supply_estimate"]
    supply = [
        "F1 supply distribution (`fold_f1.supply_estimate`; "
        "estimated, confidence: low). " + se["model"] + ". The met1 "
        f"extensions are {se['width_um']} um wide: VDD "
        f"{se['extension_ohm_nom']['vdd']} ohm, VSS "
        f"{se['extension_ohm_nom']['vss']} ohm at nominal "
        f"{se['sheet_ohm_per_sq']['nom']} ohm/sq; the loop is "
        f"{se['loop_ohm']['min']}-{se['loop_ohm']['max']} ohm over the "
        f"min/max interconnect LEFs. At 50 uA the wire drops "
        f"{se['drop_mv_at_50ua_nom_r']} mV. DR-0012's static bracket is "
        f"{se['dr0012_bracket_mv']} mV, equal to "
        f"{se['equivalent_current_ua_at_bracket']['nom']} uA nominal "
        f"({se['equivalent_current_ua_at_bracket']['max']} uA at max R). "
        f"The committed measured block current "
        f"([{se['block_current_source']}](../../{se['block_current_source']})) "
        f"gives i_block_act "
        + ", ".join(f"{k} {v*1e6:.1f} uA" for k, v in se['block_i_act_a_by_corner'].items())
        + f"; row B is three of six samplers, so about {se['row_b_current_ua_by_corner'][se['worst_corner']]} uA "
        f"at the worst corner ({se['worst_corner']}), dropping "
        f"{se['drop_mv_at_worst_corner_nom_r']} mV at nominal R "
        f"({se['drop_mv_at_worst_corner_max_r']} mV at max R), about twice the bracket. "
        f"{se['confidence']}.",
    ]
    q_table = ["| Row A | Row B | Shared tap x (um) | F1 row-B lane x (um) | F2 row-B lane x (um) |",
               "|---|---|---:|---:|---:|"]
    for f1, f2 in zip(s["item2_fold"]["fold_f1"]["q_access"],
                      s["item2_fold"]["fold_f2"]["q_access"], strict=True):
        q_table.append(f"| {f1['row_a']} | {f1['row_b']} | {f1['common_tap_x_um']:.2f} "
                       f"| {f1['row_b_lane_x_um']:.2f} | {f2['row_b_lane_x_um']:.2f} |")
    comb_tbl = [
        "| option | baseline | topology | area mm2 | delta vs baseline mm2 "
        "| fixed minus aligned um2 | confidence | risk |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for row in s["item4_combine"]["rows"]:
        recovery = (f"{row['recovered_vs_fixed_um2']:+,.3f}"
                    if "recovered_vs_fixed_um2" in row else "")
        comb_tbl.append(
            f"| {row['option']} | {row['on_baseline']} | {row['topology']} "
            f"| {row['area_mm2']:.6f} | {row['delta_vs_baseline_mm2']:+.6f} "
            f"| {recovery} | {row['confidence']} | {row['risk']} |")
    return "\n".join([
        "## Item 2 -- folded sampler_core (estimated: placement dry run)",
        "",
        f"- F1 (samplers 3+3, ring row byte-identical): "
        f"{s['item2_fold']['fold_f1']['width_um']} x "
        f"{s['item2_fold']['fold_f1']['height_um']} um = "
        f"{s['item2_fold']['fold_f1']['area_um2']} um2 "
        f"({s['item2_fold']['fold_f1']['delta_area_um2']} um2 vs committed); "
        f"the west edge is x = {s['item2_fold']['fold_f1']['x0_um']} um and "
        f"the retained VSS via landing sets the east edge at "
        f"x = {s['item2_fold']['fold_f1']['strap_landing_x1_um']} um. "
        f"The ring row retains its spacing. "
        f"The folded endpoints give gross added routing of "
        f"{s['item2_fold']['fold_f1']['routing']['gross_added_um']} um, net "
        f"{s['item2_fold']['fold_f1']['routing']['net_total_um']} um after "
        f"the shorter chains and data hauls (table below).",
        f"- F2 (also 2x2 rings): {s['item2_fold']['fold_f2']['width_um']} x "
        f"{s['item2_fold']['fold_f2']['height_um']} um = "
        f"{s['item2_fold']['fold_f2']['area_um2']} um2 -- macro area GROWS "
        f"by {s['item2_fold']['fold_f2']['delta_area_um2']} um2 and the "
        f"vertical ring adjacency is unmeasured (recorded, not recommended). "
        f"F1 is a placement candidate pending extraction of its row-B rails. "
        f"{s['item2_fold']['fold_f2']['placement_assumption']}",
        "",
        *route_tbl,
        "",
        *supply,
        "",
        "Both folds place the six Q taps in three columns. For either stacking "
        "option, keep row A on its original columns. From each row-B met2 Q "
        "pad, rise to met4, jog 8 um horizontally, then rise to its own met5 "
        "column. These three proposed whole-block escapes add 24 um of horizontal "
        "fanout outside the internal routing total above.",
        "",
        *q_table,
        "",
        "The F1 candidates give at least 7 um pitch against the other committed "
        "met5 columns. F2 also moves the ring grid and needs a new assignment "
        "for its enables and supplies, including VSS near the proposed ring_bit4 "
        "lane. Both fixed-pin-edge and edge-aligned estimates assume all 18 lanes, "
        "vias and pads can be routed within their respective envelopes. "
        "Pin access, DRC and LVS remain to be verified in a composed layout.",
        "",
        "## Item 3 -- composition overhead (measured inputs, exact)",
        "",
        f"Non-macro area {s['item3_composition_overhead']['non_macro_um2']} "
        f"um2 = {s['item3_composition_overhead']['non_macro_share_pct']}% of "
        f"the committed whole block. Rectangles: "
        + json.dumps(s["item3_composition_overhead"]["rectangles_um2"])
        + ". " + overhead_share_phrase(s["item3_composition_overhead"],
                                      s["item4_combine"]) + ". "
        f"Lane band + pads + escape "
        f"({s['item3_composition_overhead']['functional_overhead']['area_um2']} "
        f"um2) are functional and scale with width/height.",
        "",
        "## Item 4 -- combined options",
        "",
        s["item4_combine"]["verdict_text"],
        "",
        *comb_tbl,
        "",
        f"Largest remaining limiter: {s['item4_combine']['largest_remaining_limiter']}.",
        "",
        "Whole-block figures: the four-word baseline column contains the composed "
        "0.126116 mm2 (verified) and the committed-40% rows of the table; "
        "rep65-slew0531 column = #251's estimate B 0.093609 mm2 and this "
        "study's rows on top of it (see `item4_combine.rows` in the JSON "
        "twin for every figure with its confidence label).",
        "",
        "## Item 6 -- follow-ups",
        "",
        "The study tracks #609 (fold-F1 "
        "implementation and re-verification), #610 (the adopted two-word FIFOs), "
        "#702/#703 (production route and composition), and #611 (folded whole block). "
        "The F1 fold has not been dry-run through `klt gen-compose`. Its "
        "`met3` RO1 bridge and `met4` Q-tap jogs need the `layer_role` "
        "values `\"metal4\"` (met3) and `\"metal5\"` (met4, then to "
        "`top_metal` met5) from klayout-tools#2738, available in klt >= "
        "0.8.0; the committed layout pin (0.6.0+g5edb557f91d0) has no met3/"
        "met4 routing roles, so drawing F1 needs a pin bump. Already indexed "
        "in docs/friction-ledger.md; implementation and verification are "
        "tracked in #609 and #611. The fixed-pin-edge folded rows are bbox "
        "packing bounds: all four shared/inter-macro taps land west of "
        "x = 200 um over the digital macro, so the committed nested-L east "
        "corridor is unavailable and a different escape topology is needed.",
    ])


if __name__ == "__main__":
    raise SystemExit(main())
