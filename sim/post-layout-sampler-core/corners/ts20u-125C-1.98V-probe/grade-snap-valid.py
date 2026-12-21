#!/usr/bin/env python3
"""Grade the four archived `*_snap_valid` readings with klt's own evaluator.

Issue #865. `make-ts20u-requests.py` now puts the VDD +/- 50 mV rail limits on
the two deterministic `*_snap_valid` cards. PR #628's archived reports were
run before that and carry no limit, so all four readings came back `pass` --
including the hot extracted 0.000397 V. This script feeds those four archived
values, and the probe run's own, through the evaluator `klt sim` grades a
measurement with (`klayout_tools.sim._evaluate_limits`: inclusive bounds,
margin = the nearer bound's headroom or the violation) and checks the
outcome the issue asks for:

* the archived hot extracted `x_snap_valid` (0.000397 V) **fails**;
* the three archived near-rail readings **pass**;
* a deliberately wrong expectation fails: the rail-high readings graded
  against a low band, and the low reading graded against the rail band.

It needs klt (unlike the klt-free `test_make_ts20u_requests.py`, which mirrors
the grade and checks the same four readings). Run it from anywhere:

    python3 sim/post-layout-sampler-core/corners/ts20u-125C-1.98V-probe/grade-snap-valid.py

Writes `grading.json` beside itself (the committed evidence); `--check`
compares against that file instead and exits 1 on any difference.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CORNERS = HERE.parent
ARCHIVED = ("ts20u-125C-1.98V", "ts20u-m40C-1.98V")
PROBE = "ts20u-125C-1.98V-probe"
NAMES = ("x_snap_valid", "s_snap_valid")
LOW_BAND = {"min": 0.0, "max": 0.05}   # a deliberately wrong expectation


def _klt_evaluate():
    try:
        from klayout_tools.sim import _evaluate_limits  # noqa: PLC0415
        from importlib.metadata import version  # noqa: PLC0415
        return _evaluate_limits, version("klayout-tools")
    except ImportError as exc:
        raise SystemExit("klt is not installed; run with the klt environment's python") from exc


def readings() -> list[dict]:
    """Every `*_snap_valid` value: the two archived reports, then the probe's."""
    rows = []
    sources = [(d, "archived (PR #628, no limit in the request)") for d in ARCHIVED]
    if (CORNERS / PROBE / "report.json").exists():
        sources.append((PROBE, "issue #865 probe (limit in the request)"))
    for name, kind in sources:
        report = json.loads((CORNERS / name / "report.json").read_text())
        for m in report["measurements"]:
            if m["name"] in NAMES:
                rows.append({
                    "run": name, "kind": kind, "measurement": m["name"],
                    "value_v": m["worst_case"]["value"],
                    "reported_limits": m["limits"],
                    "reported_status": m["status"],
                    "reported_margin": m["worst_case"]["margin"],
                })
    return rows


def limits() -> dict[str, dict]:
    gen_dir = CORNERS.parent
    sys.path.insert(0, str(gen_dir))
    import importlib.util  # noqa: PLC0415
    spec = importlib.util.spec_from_file_location(
        "make_ts20u_requests", gen_dir / "make-ts20u-requests.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return {n: dict(mod.VALID_SNAP_LIMITS) for n in NAMES}


def build() -> dict:
    evaluate, version = _klt_evaluate()
    lim = limits()
    out = {"klt_version": version, "evaluator": "klayout_tools.sim._evaluate_limits",
           "limits": lim, "readings": [], "wrong_expectations": []}
    for r in readings():
        status, margin = evaluate(r["value_v"], lim[r["measurement"]])
        out["readings"].append({**r, "graded_status": status, "graded_margin": margin})
    hot = next(r for r in out["readings"]
               if r["run"] == "ts20u-125C-1.98V" and r["measurement"] == "x_snap_valid")
    rail = next(r for r in out["readings"]
                if r["run"] == "ts20u-125C-1.98V" and r["measurement"] == "s_snap_valid")
    out["wrong_expectations"].append({
        "what": "the archived LOW value against the rail band (the limit is right, the reading is wrong)",
        "value_v": hot["value_v"], "limits": lim["x_snap_valid"],
        "graded": list(evaluate(hot["value_v"], lim["x_snap_valid"]))})
    out["wrong_expectations"].append({
        "what": "a rail-high value against a low band (a wrong expected value must fail)",
        "value_v": rail["value_v"], "limits": LOW_BAND,
        "graded": list(evaluate(rail["value_v"], LOW_BAND))})
    return out


def verdict(g: dict) -> list[str]:
    bad = []
    archived = [r for r in g["readings"] if r["kind"].startswith("archived")]
    if len(archived) != 4:
        bad.append(f"expected four archived readings, found {len(archived)}")
    for r in archived:
        low = r["run"] == "ts20u-125C-1.98V" and r["measurement"] == "x_snap_valid"
        want = "fail" if low else "pass"
        if r["graded_status"] != want:
            bad.append(f"{r['run']} {r['measurement']} = {r['value_v']} graded "
                       f"{r['graded_status']}, expected {want}")
        if r["reported_status"] != "pass" or r["reported_limits"] is not None:
            bad.append(f"{r['run']} {r['measurement']}: archived report did not carry the old no-limit pass")
    probe = [r for r in g["readings"] if not r["kind"].startswith("archived")]
    if probe:
        for r in probe:
            if r["graded_status"] != r["reported_status"]:
                bad.append(f"{r['run']} {r['measurement']}: klt reported {r['reported_status']} "
                           f"but the evaluator grades {r['graded_status']}")
    for w in g["wrong_expectations"]:
        if w["graded"][0] != "fail":
            bad.append(f"wrong expectation graded {w['graded'][0]}: {w['what']}")
    return bad


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true",
                    help="compare against the committed grading.json instead of writing it "
                         "(the klt build is reported, not compared: CI pins another release)")
    args = ap.parse_args(argv)
    g = build()
    bad = verdict(g)
    for r in g["readings"]:
        print(f"  {r['run']:22s} {r['measurement']:12s} {r['value_v']: .7f} V -> "
              f"{r['graded_status']} (margin {r['graded_margin']:+.6f} V); "
              f"report said {r['reported_status']}")
    for w in g["wrong_expectations"]:
        print(f"  wrong expectation: {w['what']} -> {w['graded'][0]}")
    print(f"  klt {g['klt_version']}")
    target = HERE / "grading.json"
    text = json.dumps(g, indent=2) + "\n"
    if args.check:
        committed = json.loads(target.read_text()) if target.exists() else None
        if committed is None or committed["klt_version"] != g["klt_version"]:
            print(f"  committed grading.json was minted with klt "
                  f"{committed and committed['klt_version']}")
        if committed is None or {k: v for k, v in committed.items() if k != "klt_version"} \
                != {k: v for k, v in g.items() if k != "klt_version"}:
            print("grading.json does not match a fresh grade")
            return 1
    else:
        target.write_text(text)
    if bad:
        print("\n" + "\n".join(bad))
        return 1
    print("\nall grades as expected")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
