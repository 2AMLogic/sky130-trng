#!/usr/bin/env python3
"""Synthesize `digital/rtl/trng_digital.v` against `sky130_fd_sc_hd`, gate the
result through `klt equiv`, re-run the RTL-equivalence stimulus program
against the mapped netlist, and mint the first `level: gate` evidence
record (`sim/digital-synthesis/records/`).

This is the harness `digital/README.md`/DR-0004's follow-up list/
`docs/chipalooza/challenge-4-proposal.md` row G all point at -- see
`spec/decision-records/DR-0004-sky130-digital-section-architecture.md`
"Follow-up required" and issue #117.

Runs (per `digital/flow/*/synthesize-trng-digital*.json`):

1. `klt synthesize` -- unconstrained (`clock_period_ns: null`, the
   reproducible cell-count baseline) and constrained at this design's own
   50 kHz sample clock (`clock_period_ns: 20000`) -- for each: cell count,
   area, ABC's pre-layout `timing.critical_path_ps` estimate.
2. Leakage at `tt_025C_1v80`, summed from the same Liberty file
   `klt synthesize` itself resolved (`liberty_leakage.py` -- `klt
   synthesize`'s own response has no leakage field; see that module's
   docstring and the friction issue it cites).
3. `klt equiv` (`"yosys-sequential"` engine -- the design has flip-flops,
   so the default combinational engine is a hard scope error) proving RTL
   <-> gate equivalence, for both netlists.
4. `sim/digital-rtl-equivalence/harness/rtl-cosim.py`'s own directed
   stimulus program and normative-model trace, re-run against each mapped
   netlist via Icarus + the `sky130_fd_sc_hd` Verilog cell models
   (`gate_cosim.py`).

Requires: `klt` (>= 0.4.0, `sky130_fd_sc_hd` + `yosys-sequential`
support), a native `yosys` on `$PATH` (not a YoWASP build -- see
`docs/cli/synthesize.md`'s "Which yosys matters"), `iverilog`, and an
installed `sky130A` PDK (`sim/pdk.json`'s pin).

Usage::

    python3 sim/digital-synthesis/harness/synthesize-and-verify.py
    python3 sim/digital-synthesis/harness/synthesize-and-verify.py --emit-record
    python3 sim/digital-synthesis/harness/synthesize-and-verify.py --skip-equiv  # fast iteration; no level:gate record without it
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(REPO_ROOT / "sim" / "bin"))
sys.path.insert(0, str(REPO_ROOT / "layout" / "bin"))

import gate_cosim  # noqa: E402
import liberty_leakage as ll  # noqa: E402
from _klt_common import BuildError, libs_ref_of, pdk_find, run_klt  # noqa: E402
from evidence_paths import sanitize_paths  # noqa: E402
from evidence_record import mint_behavioral_record  # noqa: E402

DEFAULT_SEED = 20260905


def _display_path(path) -> str:
    """Sanitized string form of a single path, for inline report text."""
    return sanitize_paths(str(path))


CONFIGS = [
    {
        "label": "unconstrained",
        "request": REPO_ROOT / "digital" / "flow" / "unconstrained" /
                   "synthesize-trng-digital.json",
        "clock_period_ns": None,
    },
    {
        "label": "50khz-constrained",
        "request": REPO_ROOT / "digital" / "flow" / "constrained-50khz" /
                   "synthesize-trng-digital-50khz.json",
        "clock_period_ns": 20000.0,
    },
]

RTL = REPO_ROOT / "digital" / "rtl" / "trng_digital.v"


def synthesize(klt: str, pdk: str, request: Path, env: dict[str, str]) -> dict:
    return run_klt(["synthesize", str(request), "--pdk", pdk],
                   env=env, klt=klt)


def resolve_netlist_path(value, *, label: str, repo_root: Path) -> Path:
    """The on-disk netlist a ``klt synthesize`` response's ``netlist_path``
    names -- the one place that field is read (issue #857).

    ``klt synthesize`` has spelled the field two ways, and both must open,
    since the committed records were minted under the older spelling:

    * a bare path string (``schema_version`` 1, every build before
      klayout-tools #1844): ``Path(value)`` unchanged, the pre-#857
      behaviour -- absolute opens as is, relative anchors to the cwd.
    * ``{"path": "<repo-relative POSIX path>", "scope": "repo"}``, the
      envelope ``klayout_tools.env_provenance.repo_relative_path`` builds
      (``schema_version`` 2; reader contract klayout-tools#6046). klt makes
      that path relative to the repo root it discovered from the
      synthesis request's own directory, which is this checkout, so it is
      anchored at *repo_root* here and never at the cwd: the harness must
      run the same from any directory the operator starts it in. The
      envelope's other scopes carry ``path: null`` on purpose --
      ``external`` (written outside the repo), ``absent`` (none resolved) --
      so there is nothing to open.

    Anything else -- a missing field, ``external``/``absent``, an unknown
    scope, a ``repo`` envelope with no path, an empty or non-string value
    -- raises :class:`BuildError` naming ``netlist_path`` and *label*: the
    ``__main__`` handler turns that into a one-line ``error: ...`` (exit 1)
    before the proof, the cosim, or artifact staging touches a path that
    does not exist, instead of the ``TypeError`` a ``Path(dict)`` raised.
    The response is never mutated: the record serializes ``synth`` exactly
    as klt wrote it, envelope included.
    """
    if isinstance(value, str) and value:
        return Path(value)
    if isinstance(value, dict) and value.get("scope") == "repo":
        relative = value.get("path")
        if isinstance(relative, str) and relative:
            return repo_root / relative
    raise BuildError(
        f"{label}: klt synthesize response carries no usable netlist_path "
        f"({value!r}); expected a path string or a "
        f"{{'path': <repo-relative>, 'scope': 'repo'}} envelope -- "
        f"scope 'external'/'absent' records no path to open"
    )


def equiv(klt: str, gold: Path, gate_netlist: Path, liberty: Path,
         timeout_s: float, workdir: Path, env: dict[str, str]) -> dict:
    req = {
        "gold": {"sources": [str(gold)], "top": "trng_digital"},
        "gate": {"sources": [str(gate_netlist)], "top": "trng_digital",
                "liberty": str(liberty)},
        "port_map": None,
        "engine": "yosys-sequential",
        "timeout_s": timeout_s,
    }
    req_path = workdir / "equiv-request.json"
    req_path.write_text(json.dumps(req, indent=2))
    # `klt equiv` exits 3 on a proven counterexample and 4 on an
    # inconclusive (timed-out) proof, both with a complete report on stdout;
    # the shared helper deliberately does not treat those as fatal, so the
    # caller below can fold a non-"equivalent" status into `all_ok` and still
    # print/record the verdict it actually got.
    return run_klt(["equiv", str(req_path)], env=env, klt=klt)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--klt", default=os.environ.get("KLT", "klt"))
    ap.add_argument("--pdk", default="sky130A")
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED)
    ap.add_argument("--skip-equiv", action="store_true",
                    help="skip the klt equiv sequential proof (minutes per "
                         "netlist) -- fast local iteration only; refuses "
                         "--emit-record when given")
    ap.add_argument("--equiv-timeout-s", type=float, default=1800.0)
    ap.add_argument("--emit-record", action="store_true")
    ap.add_argument("--supersedes", default=None,
                    help="record id this run's record supersedes (a corrected "
                         "design re-mints the mapping evidence)")
    ap.add_argument("--keep", type=Path, default=None,
                    help="keep run artifacts under this directory")
    args = ap.parse_args(argv)

    if shutil.which(args.klt) is None:
        print(f"error: klt not found ({args.klt!r}) -- a missing tool is not "
              "evidence, so nothing is minted", file=sys.stderr)
        return 2
    if shutil.which("iverilog") is None:
        print("error: iverilog not found -- a missing tool is not evidence, "
              "so nothing is minted", file=sys.stderr)
        return 2
    if args.emit_record and args.skip_equiv:
        print("error: --emit-record requires the klt equiv proof; refusing "
              "to mint a level:gate record without it (drop --skip-equiv, "
              "or drop --emit-record)", file=sys.stderr)
        return 2

    # Same `{**os.environ, "PDK": variant}` shape layout/bin/compose-cell.py
    # passes the shared helper -- built once here and threaded through, rather
    # than rebuilt per call.
    env = {**os.environ, "PDK": args.pdk}

    pdk_info = pdk_find(args.pdk, env=env, klt=args.klt)
    libs_ref = libs_ref_of(pdk_info)

    workdir = args.keep or Path(tempfile.mkdtemp(prefix="digital-synthesis-"))
    workdir.mkdir(parents=True, exist_ok=True)

    results = []
    all_ok = True
    for cfg in CONFIGS:
        label = cfg["label"]
        cfg_dir = workdir / label
        cfg_dir.mkdir(parents=True, exist_ok=True)

        synth = synthesize(args.klt, args.pdk, cfg["request"], env)
        netlist_path = resolve_netlist_path(synth.get("netlist_path"),
                                            label=label, repo_root=REPO_ROOT)
        deck = synth["provenance"]["deck"]
        liberty_path = libs_ref / "sky130_fd_sc_hd" / "lib" / f"{deck['name']}.lib"
        if not liberty_path.exists():
            raise SystemExit(f"error: expected liberty not found: {liberty_path}")

        leak_by_cell, _ = ll.parse_cell_leakage_nw(liberty_path)
        leakage_nw, missing = ll.total_leakage_nw(synth["instance_counts_by_type"],
                                                   leak_by_cell)
        if missing:
            raise SystemExit(
                f"error: {label}: {len(missing)} mapped cell type(s) have no "
                f"leakage entry in {liberty_path}: {missing[:10]}")

        equiv_result = None
        if not args.skip_equiv:
            equiv_result = equiv(args.klt, RTL, netlist_path, liberty_path,
                                 args.equiv_timeout_s, cfg_dir, env)
            if equiv_result["status"] != "equivalent":
                all_ok = False

        cosim = gate_cosim.run(netlist_path, libs_ref, cfg_dir / "gate-cosim", args.seed)
        if not cosim["ok"]:
            all_ok = False

        results.append({
            "label": label,
            "clock_period_ns": cfg["clock_period_ns"],
            "synth": synth,
            "netlist_path": netlist_path,
            "liberty_path": liberty_path,
            "leakage_nw": leakage_nw,
            "equiv": equiv_result,
            "cosim": cosim,
        })

    lines: list[str] = []
    a = lines.append
    a("## Configuration")
    a("")
    a(f"- RTL: `digital/rtl/trng_digital.v`; testbench (unmodified): "
      f"`digital/tb/tb_trng_digital.v`")
    a(f"- engine: yosys (`klt synthesize`); PDK: {pdk_info['variant']} "
      f"({pdk_info['version']})")
    a(f"- cell library / corner: `sky130_fd_sc_hd` / `tt_025C_1v80`")
    a(f"- equivalence engine: `klt equiv`, `\"yosys-sequential\"` "
      f"(register-correspondence; the default combinational engine is a "
      f"hard scope error on a design with flip-flops)"
      f"{' -- SKIPPED (--skip-equiv)' if args.skip_equiv else ''}")
    a(f"- gate-level cosim: `iverilog` + `sky130_fd_sc_hd` Verilog cell "
      f"models (`` `define FUNCTIONAL``, `` `define UNIT_DELAY #1``), same "
      f"stimulus program as `sim/digital-rtl-equivalence/`, seed {args.seed}")
    a("")
    a("## Results")
    a("")
    a("| Config | clock_period_ns | instance_count | area_um2 | "
      "seq_area_um2 | leakage_nW | critical_path_ps (ABC, wire-free) | "
      "equiv | gate cosim |")
    a("|---|---|---|---|---|---|---|---|---|")
    for r in results:
        s = r["synth"]
        timing = s.get("timing") or {}
        cp = timing.get("critical_path_ps")
        eq = r["equiv"]
        eq_str = "SKIPPED" if eq is None else eq["status"]
        co = r["cosim"]
        co_str = (f"PASS ({co['cycles']} cyc)" if co["ok"]
                  else f"FAIL ({co['mismatches']} mismatches)")
        a(f"| {r['label']} | {r['clock_period_ns']} | {s['instance_count']} | "
          f"{s['area_um2']} | {s.get('sequential_area_um2')} | "
          f"{r['leakage_nw']:.4f} | {cp} | {eq_str} | {co_str} |")
    a("")
    for r in results:
        a(f"### {r['label']}")
        a("")
        s = r["synth"]
        a(f"- `klt synthesize` `engine_version`: {s.get('engine_version')}")
        a(f"- netlist: `{_display_path(r['netlist_path'])}`")
        a(f"- liberty: `{_display_path(r['liberty_path'])}`")
        a(f"- input `content_hash`: "
          f"`{s['provenance']['input']['content_hash']}`")
        a(f"- deck `content_hash`: "
          f"`{s['provenance']['deck']['content_hash']}`")
        if r["equiv"] is not None:
            eq = r["equiv"]
            a(f"- `klt equiv`: status **{eq['status']}**, engine "
              f"`{eq['engine']}` {eq.get('engine_version')}, "
              f"elapsed {eq.get('elapsed_s')}s")
        co = r["cosim"]
        a(f"- gate cosim: **{'PASS' if co['ok'] else 'FAIL'}** -- "
          f"{co['cycles']} cycles, {co['mismatches']} mismatches, "
          f"length_ok={co['length_ok']}")
        a("")
    # Scope notes only (issue #766): the per-configuration table above is
    # the single place the observed outcomes appear; the guarded claim
    # lives in the minted record's `claim` field, which only a fully
    # passing `--emit-record` run reaches.
    a("## Scope and caveats")
    a("")
    a("- `timing.critical_path_ps` is ABC's own pre-layout, wire-free, "
      "largest-combinational-cone `stime -p` estimate -- not signoff STA, "
      "not a register-to-register path, no placement/no wire RCs. `klt "
      "sta` (a real per-hop timing-graph walk) requires an already-routed "
      "DEF; place-and-route is out of scope for this record (issue #117's "
      "own scope).")
    a("- Leakage is a Liberty `cell_leakage_power` sum over the mapped "
      "instance list, not a field `klt synthesize` reports itself -- see "
      "`liberty_leakage.py`'s docstring and the cited friction issue.")
    a("- No place-and-route, no DRC/LVS, no post-route/SDF simulation, no "
      "whole-block `trng_top` integration with the analog `sampler_core` "
      "layout -- all explicitly out of scope (issue #117).")

    body = "\n".join(lines)
    print(body)

    if args.emit_record:
        if not all_ok:
            print("\nrefusing to mint a record: at least one config's "
                  "equivalence/cosim result was not a clean pass",
                  file=sys.stderr)
            return 1
        artifact_stage = workdir / "artifacts"
        artifact_stage.mkdir(parents=True, exist_ok=True)
        artifacts: list[Path] = []

        def stage(path: Path, name: str) -> Path:
            dest = artifact_stage / name
            shutil.copy2(path, dest)
            artifacts.append(dest)
            return dest

        summary_configs = []
        for r in results:
            label = r["label"]
            s = r["synth"]
            stage(r["netlist_path"], f"{label}-trng_digital_synth.v")
            synth_json_path = artifact_stage / f"{label}-synthesize-output.json"
            synth_json_path.write_text(json.dumps(sanitize_paths(s), indent=2))
            artifacts.append(synth_json_path)
            if r["equiv"] is not None:
                equiv_json_path = artifact_stage / f"{label}-equiv-output.json"
                equiv_json_path.write_text(
                    json.dumps(sanitize_paths(r["equiv"]), indent=2))
                artifacts.append(equiv_json_path)
            co = r["cosim"]
            stage(Path(co["stimulus_path"]), f"{label}-gate-cosim-stimulus.txt")
            stage(Path(co["observations_path"]), f"{label}-gate-cosim-observations.txt")

            summary_configs.append({
                "label": label,
                "clock_period_ns": r["clock_period_ns"],
                "instance_count": s["instance_count"],
                "area_um2": s["area_um2"],
                "sequential_area_um2": s.get("sequential_area_um2"),
                "leakage_nw": r["leakage_nw"],
                "timing": s.get("timing"),
                "engine_version": s.get("engine_version"),
                "netlist_content_hash_input": s["provenance"]["input"]["content_hash"],
                "deck_content_hash": s["provenance"]["deck"]["content_hash"],
                "equivalence": sanitize_paths(r["equiv"]),
                "gate_cosim": {k: v for k, v in co.items()
                              if k not in ("stimulus_path", "observations_path")},
                "klt_provenance": sanitize_paths(s["provenance"]),
            })

        rid = mint_behavioral_record(
            repo_root=REPO_ROOT,
            slug="digital-synthesis",
            claim=("digital/rtl/trng_digital.v synthesizes cleanly against "
                   "sky130_fd_sc_hd at tt_025C_1v80, both unconstrained and "
                   "at the block's own 50 kHz sample-clock period; the "
                   "mapped netlist is klt-equiv-proven sequentially "
                   "equivalent to the source RTL and reproduces "
                   "sim/digital-rtl-equivalence/'s directed stimulus "
                   "program bit-for-bit"),
            body_md=body,
            summary={"configs": summary_configs,
                    "pdk": sanitize_paths(pdk_info),
                    # the one deck both mappings and the leakage sum used
                    "pvt": {"process": "tt", "temp_c": 25, "vdd_v": 1.8}},
            level="gate",
            seeds={"cosim_stimulus_seed": args.seed},
            tools={"klt": results[0]["synth"]["provenance"].get("klt_version"),
                  "yosys": results[0]["synth"].get("engine_version"),
                  "iverilog": results[0]["cosim"]["iverilog_version"]},
            supersedes=args.supersedes,
            artifacts=artifacts,
        )
        print(f"\nrecord id: {rid}", file=sys.stderr)

    return 0 if all_ok else 1


if __name__ == "__main__":
    # Same `BuildError` -> "error: ..." on stderr, exit 1 spelling
    # layout/bin/compose-cell.py and layout/bin/pex-netlist.py use for the
    # shared helper's two fatal cases (no JSON response, or an `error`
    # object) -- and for an unusable `netlist_path` envelope, which
    # `resolve_netlist_path` raises before any downstream tool runs -- so a
    # klt failure stays a one-line diagnostic rather than a traceback.
    # Raised out of `main()` rather than swallowed inside it, so an
    # importing caller can still handle it itself.
    try:
        raise SystemExit(main())
    except BuildError as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1)
