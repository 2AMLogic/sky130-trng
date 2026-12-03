#!/usr/bin/env python3
"""Cross-check the ngspice timed-delay gate model against Icarus + SDF (#812).

Residual verification of #486: drives the SDF-annotated routed netlist
(``layout/trng_digital/trng_digital.routed.v`` +
``layout/trng_digital/trng_digital.sdf.gz``, ``tt_025C_1v80``) under Icarus
Verilog via ``klt functional-verification`` with the exact same
``program.build_program(N)`` stimulus and ``raw_bit`` sequence that drives the
standalone ngspice gate model (``make-gate-model.py``) at the gate model's
100 ns clock period (``program.TS_NS``), then compares both runs word for word
with each other and with the normative model (``program.model_replay()``).

Reuses the SDF preparation and ``klt functional-verification`` invocation of
``sim/digital-sdf-timed-verification/harness/fv-sdf-cosim.py`` (routed netlist,
timing ``specify`` cell models, the 39-entry zero-delay bit-selected-port
``INTERCONNECT`` scrub, ``options.sdf``) without forking a second SDF path.

Scope and limitations:
* One corner only: ``tt_025C_1v80`` (matching the committed #486 gate-model
  run and the committed #227 SDF).
* Icarus 13.0 does not implement SDF ``TIMINGCHECK`` (``sdf.partial: true``):
  setup/hold/recovery/removal limits are not checked in simulation; agreement
  covers output values and cycle timing only.
* Disagreements are always reported and produce a non-zero exit code.

Usage (worktree-local venv, touches nothing host-wide)::

    uv venv --python 3.13 .venv
    uv pip install --python .venv/bin/python "klayout-tools==0.8.0" "cocotb==2.0.1"
    python3 sim/post-layout-whole-block/analysis/cross-check-icarus-sdf.py \\
        --klt "$PWD/.venv/bin/klt" --cycles 75 --emit-json /tmp/xcheck.json
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SLUG = HERE.parent
REPO = SLUG.parents[1]

sys.path.insert(0, str(HERE))
sys.path.insert(0, str(SLUG))
sys.path.insert(0, str(REPO / "sim" / "bin"))
sys.path.insert(0, str(REPO / "layout" / "bin"))

import program as P
from _hashing import sha256_file, sha256_text
from _klt_common import BuildError, klt_version, libs_ref
from cross_check_lib import (
    SCALAR_SIGNALS,
    CrossCheckError,
    _fmt_val,
    compare_traces,
    extract_gate_model_trace,
)
from evidence_paths import sanitize_paths
from loadmod import load_module

_GATE_GEN = None
_FV_SDF = None


def _load_gate_gen():
    global _GATE_GEN
    if _GATE_GEN is None:
        _GATE_GEN = load_module("make_gate_model_cc", SLUG / "make-gate-model.py")
    return _GATE_GEN


def _load_fv_sdf():
    global _FV_SDF
    if _FV_SDF is None:
        _FV_SDF = load_module(
            "fv_sdf_cosim_cc",
            REPO / "sim" / "digital-sdf-timed-verification" / "harness" / "fv-sdf-cosim.py",
        )
    return _FV_SDF


TB_MODULE = "tb_whole_block_program"
TB_FILE = HERE / f"{TB_MODULE}.py"
DEFAULT_GATE_REPORT = SLUG / "runs" / "20261114-gate-model-full" / "report.json"
DEFAULT_GATE_PLAN = SLUG / "corners" / "gate-model-full" / "plan.json"


# ---------------------------------------------------------------------------
# Stimulus vector assembly (extraction / comparison live in cross_check_lib.py)
# ---------------------------------------------------------------------------

def build_stimulus_vectors(
    n_cycles: int,
    raw_bit_pattern: str | None = None,
) -> dict:
    """Build the shared ``program.build_program(n_cycles)`` stimulus and hashes.

    ``shared_input_cards_sha256`` matches ``test_standalone_waveform_bytes``'s
    40-card request hash; ``gate_stimulus_cards_sha256`` matches its full
    gate-model stimulus hash (``Vrst_n``, ``Vclk``, ``Vraw_bit`` + 40 cards).
    The vectors and the ``stimulus.txt`` text are ``program.stimulus_vectors``
    rendered by ``program.format_stimulus_text`` -- the same schedule the
    cocotb bench drives (#826).
    """
    if n_cycles <= 0:
        raise CrossCheckError(f"n_cycles must be positive, got {n_cycles}")
    cycles, phases = P.build_program(limit=n_cycles)
    if len(cycles) != n_cycles:
        raise CrossCheckError(
            f"program has only {len(cycles)} cycles, cannot take N={n_cycles}")
    try:
        vectors = P.stimulus_vectors(cycles, raw_bit_pattern)
    except ValueError as exc:
        raise CrossCheckError(str(exc)) from exc
    n_samples = sum(1 for v in vectors if v["raw_valid"])
    pattern = P.RAW_BIT_PATTERN if raw_bit_pattern is None else raw_bit_pattern
    stimulus_text = P.format_stimulus_text(vectors)

    shared_cards = P.input_cards(cycles, n_cycles, P.VIH)
    gate_cards = _load_gate_gen().stimulus_cards(cycles, P.VIH)
    return {
        "n_cycles": n_cycles,
        "cycles": cycles,
        "phases": phases,
        "vectors": vectors,
        "raw_bit_pattern": pattern[:n_samples],
        "stimulus_text": stimulus_text,
        "stimulus_text_sha256": sha256_text(stimulus_text),
        "shared_input_cards_count": len(shared_cards),
        "shared_input_cards_sha256": sha256_text("\n".join(shared_cards) + "\n"),
        "gate_stimulus_cards_sha256": sha256_text("\n".join(gate_cards) + "\n"),
    }


# ---------------------------------------------------------------------------
# Live simulator execution (Icarus + SDF via klt functional-verification,
# reusing fv-sdf-cosim.py's SDF setup; optional fresh ngspice gate-model run)
# ---------------------------------------------------------------------------

def _iverilog_banner() -> str:
    out = subprocess.run(["iverilog", "-V"], capture_output=True, text=True, check=True)
    return (out.stdout or out.stderr).splitlines()[0].strip()


def _run_icarus_sdf(
    klt: str,
    pdk: str,
    n_cycles: int,
    raw_bit_pattern: str,
    work: Path,
) -> dict:
    """Run ``trng_digital`` routed netlist + ``tt_025C_1v80`` SDF under Icarus.

    Reuses ``fv-sdf-cosim.py``'s ``read_sdf_gz``,
    ``drop_zero_port_source_interconnects``, ``sdf_census``, and ``run_fv`` --
    no second SDF-prep path.
    """
    try:
        lref = libs_ref(pdk, klt=klt, timeout=300)
    except (BuildError, OSError, subprocess.SubprocessError) as exc:
        raise CrossCheckError(f"klt pdk find --pdk {pdk} failed: {exc}") from exc

    prim = lref / "sky130_fd_sc_hd" / "verilog" / "primitives.v"
    cells = lref / "sky130_fd_sc_hd" / "verilog" / "sky130_fd_sc_hd.v"
    for f in (prim, cells):
        if not f.is_file():
            raise CrossCheckError(f"PDK Verilog source missing: {f}")

    fv_sdf = _load_fv_sdf()
    sdf_src = fv_sdf.read_sdf_gz(fv_sdf.SDF_GZ)
    routed_text = fv_sdf.ROUTED.read_text()
    census = fv_sdf.sdf_census(sdf_src, routed_text)
    sdf_clean, dropped = fv_sdf.drop_zero_port_source_interconnects(
        sdf_src, ("bus_addr", "bus_wdata"))
    if not dropped or any("0.000:0.000:0.000" not in d for d in dropped):
        raise CrossCheckError("derived SDF drop set is empty or contains non-zero delay")

    sdf_path = work / "trng_digital.clean.sdf"
    sdf_path.write_text(sdf_clean)

    clk_ns = round(P.TS_NS)
    request = {
        "schema": "klt.functional_verification.request/1",
        "engine": "icarus",
        # Non-FUNCTIONAL (specify) cell models, matching fv-sdf-cosim.py
        "sources": [str(prim), str(cells), str(fv_sdf.ROUTED)],
        "hdl_toplevel": "trng_digital",
        "testbench": {"module": TB_MODULE, "search_path": str(HERE)},
        "options": {
            "random_seed": 1,
            "sdf": {"file": str(sdf_path), "corner": fv_sdf.SDF_CORNER},
        },
    }
    rdir = work / "icarus-sdf"
    obs_dir = rdir / "traces"
    probe_path = rdir / "timing-probe.json"
    run = fv_sdf.run_fv(
        klt,
        request,
        rdir,
        env_extra={
            "TRNG_WB_CYCLES": str(n_cycles),
            "TRNG_WB_CLK_NS": str(clk_ns),
            "TRNG_WB_OBS_OUT": str(obs_dir),
            "TRNG_WB_TIMING_OUT": str(probe_path),
            "TRNG_WB_RAW_BITS": raw_bit_pattern,
        },
    )
    report = run.get("report")
    if not isinstance(report, dict):
        raise CrossCheckError(
            f"klt functional-verification produced no JSON report (rc={run['rc']}): "
            f"{run.get('stderr', '')[:400]}")
    if run["rc"] != 0 or report.get("status") != "pass":
        raise CrossCheckError(
            f"Icarus + SDF run failed (rc={run['rc']}, status={report.get('status')}): "
            f"{run.get('stderr', '')[:400]}")

    envr = report.get("environment") or {}
    sdf_env = envr.get("sdf")
    if not isinstance(sdf_env, dict) or sdf_env.get("annotated") is not True:
        raise CrossCheckError(f"SDF was not annotated: environment.sdf={sdf_env!r}")
    if sdf_env.get("corner") != fv_sdf.SDF_CORNER:
        raise CrossCheckError(
            f"unexpected SDF corner {sdf_env.get('corner')!r} != {fv_sdf.SDF_CORNER!r}")

    obs_json_path = obs_dir / "observations.json"
    stim_txt_path = obs_dir / "stimulus.txt"
    if not obs_json_path.is_file() or not stim_txt_path.is_file():
        raise CrossCheckError(f"cocotb testbench did not write trace files in {obs_dir}")

    probe_raw = json.loads(probe_path.read_text())["probe"] if probe_path.is_file() else {}
    probe_stats = {
        sig: {
            kind: {"n": len(vals), "min_ps": min(vals), "max_ps": max(vals)}
            for kind, vals in data.items() if vals
        }
        for sig, data in sorted(probe_raw.items())
    }
    clk_to_out_all = [
        v
        for d in probe_raw.values()
        for v in (d.get("clk_to_out_ps") or [])
    ]
    if not clk_to_out_all or min(clk_to_out_all) <= 0:
        raise CrossCheckError(
            f"SDF timing probe found no positive clk->out delays: {probe_stats!r}")

    return {
        "observations": json.loads(obs_json_path.read_text()),
        "observations_txt": (obs_dir / "observations.txt").read_text(),
        "stimulus_txt": stim_txt_path.read_text(),
        "stimulus_txt_sha256": sha256_file(stim_txt_path),
        "observations_txt_sha256": sha256_file(obs_dir / "observations.txt"),
        "clk_ns": clk_ns,
        "klt_version": klt_version(klt=klt),
        "engine_version": envr.get("engine_version"),
        "cocotb_version": envr.get("cocotb_version"),
        "iverilog_banner": _iverilog_banner(),
        "sdf_selector": fv_sdf.SDF_CORNER,
        "sdf_env": sdf_env,
        "sdf_gz_sha256": sha256_file(fv_sdf.SDF_GZ),
        "sdf_plain_sha256": sha256_text(sdf_src),
        "sdf_clean_sha256": sha256_file(sdf_path),
        "sdf_dropped_count": len(dropped),
        "sdf_census": census,
        "routed_netlist_sha256": sha256_file(fv_sdf.ROUTED),
        "primitives_v_sha256": sha256_file(prim),
        "cells_v_sha256": sha256_file(cells),
        "tb_sha256": sha256_file(TB_FILE),
        "probe_stats": probe_stats,
        "fv_report_status": report.get("status"),
        "fv_test_count": report.get("test_count"),
        "fv_passed_count": report.get("passed_count"),
    }


def _run_fresh_gate_model(klt: str, n_cycles: int, work: Path) -> tuple[dict, dict]:
    """Generate and run a fresh local single-corner gate-model ngspice sim."""
    gm_dir = work / "gate-model"
    rc = _load_gate_gen().main([str(gm_dir), "--cycles", str(n_cycles), "--backend", "local"])
    if rc != 0:
        raise CrossCheckError(f"make-gate-model.py exited {rc}")
    req_path = (gm_dir / "request.json").resolve()
    rep_path = (gm_dir / "report.json").resolve()
    proc = subprocess.run(
        [klt, "sim", str(req_path), "--backend", "local", "-o", str(rep_path)],
        check=False, capture_output=True, text=True,
    )
    if proc.returncode != 0 or not rep_path.is_file():
        raise CrossCheckError(
            f"klt sim --backend local failed (rc={proc.returncode}): {proc.stderr[:400]}")
    return json.loads(rep_path.read_text()), json.loads((gm_dir / "plan.json").read_text())


def _print_summary(result: dict) -> None:
    c = result["counts"]
    fov = result["first_out_valid"]
    print(f"Cross-check (N={result['n_cycles']} cycles, tt_025C_1v80, Ts={P.TS_NS:.0f} ns):")
    print(f"  stimulus shared input cards sha256: {result['stimulus']['shared_input_cards_sha256']}")
    print(f"  stimulus gate cards sha256:         {result['stimulus']['gate_stimulus_cards_sha256']}")
    print(f"  stimulus Icarus trace sha256:       {result['stimulus']['icarus_stimulus_sha256']} "
          f"(match={result['stimulus']['icarus_matches_program']})")
    print(f"  first out_valid: gate={fov['gate']} icarus={fov['icarus']} "
          f"model={fov['model']} -> {fov['status'].upper()}")
    print("  word-for-word comparison:")
    for w in result["word_checks"]:
        if w.get("not_compared"):
            print(f"    --  cycle {w['cycle']:2d} {w['signal']:<9} ({w['measurement']:<14}) "
                  f"not compared ({w['not_compared']})")
            continue
        flag = "OK  " if w["all_match"] else "DIFF"
        print(f"    {flag} cycle {w['cycle']:2d} {w['signal']:<9} ({w['measurement']:<14}) "
              f"gate={_fmt_val(w['gate'], is_word=True)} "
              f"icarus={_fmt_val(w['icarus'], is_word=True)} "
              f"model={_fmt_val(w['model'], is_word=True)}")
    print(f"  words matched:  {c['words_matched']}/{c['words_compared']} "
          f"({c['words_not_compared']} not compared)")
    print(f"  scalars matched:{c['scalars_matched']}/{c['scalars_compared']}")
    print(f"  gate vs Icarus: {c['gate_vs_icarus_matched']}/{c['gate_vs_icarus_total']}")
    print(f"  Icarus vs model (all {result['n_cycles']} cycles words): "
          f"{c['icarus_full_word_checks_matched']}/{c['icarus_full_word_checks_total']}")
    print(f"  disagreements:  {c['disagreements']}")
    for d in result["disagreements"]:
        print(f"    ! {d['detail']}")
    print(f"  verdict: {result['verdict'].upper()}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--klt", default=os.environ.get("KLT", "klt"),
                    help="path to klt binary (prefer worktree .venv/bin/klt with cocotb)")
    ap.add_argument("--pdk", default="sky130A")
    ap.add_argument("--cycles", type=int, default=75,
                    help="program cycles N to compare (1..75; 0 means full 75)")
    ap.add_argument("--gate-report", type=Path, default=DEFAULT_GATE_REPORT,
                    help="gate-model klt sim report.json (default: committed #486 full run)")
    ap.add_argument("--gate-plan", type=Path, default=DEFAULT_GATE_PLAN,
                    help="gate-model plan.json (default: committed #486 full plan)")
    ap.add_argument("--run-gate-model", action="store_true",
                    help="run a fresh local single-corner ngspice gate-model sim instead "
                         "of reading --gate-report/--gate-plan")
    ap.add_argument("--emit-json", type=Path, default=None,
                    help="write structured cross-check JSON artifact here")
    args = ap.parse_args(argv)

    for tool in (args.klt, "iverilog"):
        if shutil.which(tool) is None:
            print(f"error: {tool!r} not found", file=sys.stderr)
            return 2

    full_cycles, _ = P.build_program()
    n_cycles = len(full_cycles) if args.cycles == 0 else args.cycles
    if not (1 <= n_cycles <= len(full_cycles)):
        print(f"error: --cycles must be in 1..{len(full_cycles)}, got {args.cycles}",
              file=sys.stderr)
        return 2

    with tempfile.TemporaryDirectory(prefix="wb-icarus-sdf-xcheck-") as tmp:
        work = Path(tmp)
        try:
            if args.run_gate_model:
                gate_report, gate_plan = _run_fresh_gate_model(args.klt, n_cycles, work)
                gate_source = "fresh local klt sim run"
            else:
                gate_report = json.loads(args.gate_report.read_text())
                gate_plan = json.loads(args.gate_plan.read_text())
                gate_source = str(args.gate_report.resolve().relative_to(REPO)) \
                    if args.gate_report.resolve().is_relative_to(REPO) else str(args.gate_report)

            gate_obs = extract_gate_model_trace(gate_report, gate_plan, n_cycles)
            stim = build_stimulus_vectors(n_cycles, raw_bit_pattern=gate_obs["raw_bit_pattern"])
            if gate_obs["raw_bit_pattern"][:len(stim["raw_bit_pattern"])] != stim["raw_bit_pattern"]:
                raise CrossCheckError("gate-model raw_bit_pattern does not match stimulus")

            icarus = _run_icarus_sdf(
                args.klt, args.pdk, n_cycles, stim["raw_bit_pattern"], work)

            # Verify Icarus drove the exact same cycle-by-cycle stimulus
            stim_match = (icarus["stimulus_txt_sha256"] == stim["stimulus_text_sha256"])
            if not stim_match:
                raise CrossCheckError(
                    f"Icarus stimulus trace sha256 {icarus['stimulus_txt_sha256']} != "
                    f"expected program stimulus {stim['stimulus_text_sha256']}")
            if icarus["routed_netlist_sha256"] != gate_obs["routed_netlist_sha256"]:
                raise CrossCheckError(
                    f"routed netlist sha256 mismatch: Icarus {icarus['routed_netlist_sha256']} "
                    f"!= gate model {gate_obs['routed_netlist_sha256']}")

            bits = [int(c) for c in stim["raw_bit_pattern"]]
            full_bits = bits + [0] * (P.N_SAMPLES_REG + P.N_SAMPLES_STREAM - len(bits))
            model_rows = P.model_replay(full_bits)
            comparison = compare_traces(gate_obs, icarus["observations"], model_rows, n_cycles)
        except CrossCheckError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1

    payload = {
        **comparison,
        "clock_period_ns": P.TS_NS,
        "stimulus": {
            "program": "sim/post-layout-whole-block/program.py::build_program",
            "n_cycles": n_cycles,
            "raw_bit_pattern": stim["raw_bit_pattern"],
            "shared_input_cards_count": stim["shared_input_cards_count"],
            "shared_input_cards_sha256": stim["shared_input_cards_sha256"],
            "gate_stimulus_cards_sha256": stim["gate_stimulus_cards_sha256"],
            "program_stimulus_sha256": stim["stimulus_text_sha256"],
            "icarus_stimulus_sha256": icarus["stimulus_txt_sha256"],
            "icarus_matches_program": stim_match,
        },
        "gate_model": {
            "source": gate_source,
            "ngspice_version": gate_obs["ngspice_version"],
            "ngspice_binary_sha256": gate_obs["ngspice_binary_sha256"],
            "liberty_corner": "tt_025C_1v80",
            "liberty_sha256": gate_obs["liberty_sha256"],
            "routed_netlist_sha256": gate_obs["routed_netlist_sha256"],
            "netlist_sha256": gate_obs["netlist_sha256"],
            "gate_model_sha256": gate_obs["gate_model_sha256"],
            "corner_id": gate_obs["corner_id"],
            "corner_status": gate_obs["corner_status"],
            "supply_v": gate_obs["supply_v"],
        },
        "icarus_sdf": {
            "klt_version": icarus["klt_version"],
            "engine_version": icarus["engine_version"],
            "cocotb_version": icarus["cocotb_version"],
            "iverilog_banner": icarus["iverilog_banner"],
            "sdf_corner_pdk": "tt_025C_1v80",
            "sdf_selector": icarus.get("sdf_selector", icarus["sdf_env"].get("corner")),
            "sdf_gz_sha256": icarus["sdf_gz_sha256"],
            "sdf_plain_sha256": icarus["sdf_plain_sha256"],
            "sdf_clean_sha256": icarus["sdf_clean_sha256"],
            "sdf_dropped_zero_port_interconnects": icarus["sdf_dropped_count"],
            "sdf_env": icarus["sdf_env"],
            "sdf_census": icarus["sdf_census"],
            "routed_netlist_sha256": icarus["routed_netlist_sha256"],
            "primitives_v_sha256": icarus["primitives_v_sha256"],
            "cells_v_sha256": icarus["cells_v_sha256"],
            "tb_sha256": icarus["tb_sha256"],
            "observations_txt_sha256": icarus["observations_txt_sha256"],
            "probe_stats": icarus["probe_stats"],
            "timingcheck_note": (
                "Icarus 13.0 does not implement SDF TIMINGCHECK (sdf.partial=true); "
                "setup/hold/recovery/removal limits are not checked in simulation. "
                "Agreement covers output values and cycle timing only."
            ),
        },
    }

    if args.emit_json:
        args.emit_json.parent.mkdir(parents=True, exist_ok=True)
        args.emit_json.write_text(
            json.dumps(sanitize_paths(payload), indent=2, sort_keys=True) + "\n")

    _print_summary(payload)
    return 0 if payload["verdict"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
