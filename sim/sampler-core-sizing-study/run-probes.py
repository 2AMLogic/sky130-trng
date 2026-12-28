#!/usr/bin/env python3
"""Run the issue #921 probe requests on the local ngspice, one at a time.

    python3 sim/sampler-core-sizing-study/run-probes.py \\
        sim/sampler-core-sizing-study/corners [--set split|entropy|w90|all]

Each request directory written by make-probe-requests.py is a SINGLE corner,
so `klt sim --backend local` keeps it on this host (one `ngspice -b` each,
sequentially -- never a hand-launched grid). The report lands in the request
directory as `report.json` (klt's own `<outdir>/report.json` copy); a request
that errors keeps the error envelope as `error.json` and the exit status is
non-zero. A directory whose saved report is for this deck is skipped unless
`--force`; one whose saved report is for a different deck is refused
(`request_action` below is the one decision both local probe runners make),
and the set's inputs are validated before anything is written (see _publish.py).
A failed launch never removes the previous report.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "bin"))
from loadmod import load_module  # noqa: E402

gen = load_module("make_probe_requests", HERE / "make-probe-requests.py")


def report_state(d: Path, netlist_sha256: str) -> str:
    """`none` (no completed report), `match` (a pass/fail report of THIS deck) or
    `stale` (a completed report whose netlist hash is not this deck's).

    An `error` envelope is not a report: it re-runs.
    """
    f = d / "report.json"
    if not f.is_file():
        return "none"
    try:
        rep = json.loads(f.read_text())
    except (OSError, ValueError):
        return "none"
    if rep.get("status") not in ("pass", "fail"):
        return "none"
    return "match" if rep.get("environment", {}).get("netlist_sha256") == netlist_sha256 else "stale"


def request_action(d: Path, files: dict[str, str], force: bool) -> str:
    """What a runner does with request directory `d`, given the plan `files`
    renders for it: `refuse` (a completed report of ANOTHER deck is saved there:
    it is kept, and only `--force` re-runs), `reuse` (a completed report of THIS
    deck is saved: skipped unless `--force`) or `launch`.

    Both local probe runners (this CLI and run-gx-probes.py) decide here.
    """
    state = report_state(d, json.loads(files["plan.json"])["netlist_sha256"])
    if state == "stale" and not force:
        return "refuse"
    if state == "match" and not force:
        return "reuse"
    return "launch"


def run_one(d: Path) -> tuple[bool, float]:
    """Run one request into a scratch directory; publish the report only on a
    completed run, so a failed launch never removes the previous report."""
    t0 = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="issue-921-probe-") as tmp:
        p = subprocess.run(
            ["klt", "sim", str(d / "request.json"), "-o", tmp,
             "--backend", "local", "--format", "json"],
            capture_output=True, text=True)
        dt = time.monotonic() - t0
        try:
            env = json.loads(p.stdout)
        except ValueError:
            env = {"status": "unparseable", "stdout": p.stdout[-2000:],
                   "stderr": p.stderr[-2000:]}
        if env.get("status") in ("pass", "fail"):
            src = Path(tmp) / "report.json"
            if src.is_file():
                shutil.copy(src, d / ".report.json.tmp")
            else:
                (d / ".report.json.tmp").write_text(json.dumps(env, indent=2) + "\n")
            os.replace(d / ".report.json.tmp", d / "report.json")
            (d / "error.json").unlink(missing_ok=True)
            return True, dt
    (d / "error.json").write_text(json.dumps(env, indent=2) + "\n")
    return False, dt


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("corners", type=Path,
                    help="the probe corners directory (sim/sampler-core-sizing-study/corners)")
    ap.add_argument("--set", choices=("split", "entropy", "w90", "all"), default="all")
    ap.add_argument("--force", action="store_true",
                    help="re-run directories that already report (the old report is kept "
                         "unless the new run completes)")
    args = ap.parse_args(argv)
    # Render and validate the whole set BEFORE touching the directory: inputs
    # that would change under an existing report refuse the run, nothing is written.
    batch = gen.render_set(args.corners, args.set)
    try:
        gen._publish.publish_batch(batch)
    except gen._publish.EvidenceConflict as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    rc = 0
    for d, files in batch:
        action = request_action(d, files, args.force)
        if action == "refuse":
            print(f"ERR  {d.name:<40} saved report is for a different deck "
                  f"(netlist_sha256 mismatch); kept, use --force to re-run", flush=True)
            rc = 1
            continue
        if action == "reuse":
            ok, dt = True, 0.0
        else:
            ok, dt = run_one(d)
        rep = {}
        if report_state(d, json.loads(files["plan.json"])["netlist_sha256"]) != "none":
            rep = json.loads((d / "report.json").read_text())
        print(f"{'ok  ' if ok else 'ERR '} {d.name:<40} {rep.get('status', '-'):>5} "
              f"passed={rep.get('passed', '-')} {dt:6.1f}s", flush=True)
        rc = rc or (0 if ok else 1)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
