#!/usr/bin/env python3
"""Run the issue #921 probe requests on the local ngspice, one at a time.

    python3 sim/sampler-core-sizing-study/run-probes.py \\
        sim/sampler-core-sizing-study/corners [--set split|entropy|w90|all]

Each request directory written by make-probe-requests.py is a SINGLE corner,
so `klt sim --backend local` keeps it on this host (one `ngspice -b` each,
sequentially -- never a hand-launched grid). The report lands in the request
directory as `report.json` (klt's own `<outdir>/report.json` copy); a request
that errors keeps the error envelope as `error.json` and the exit status is
non-zero. A directory that already holds a `status`-bearing report is skipped
unless `--force`.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "bin"))
from loadmod import load_module  # noqa: E402

gen = load_module("make_probe_requests", HERE / "make-probe-requests.py")


def has_report(d: Path) -> bool:
    """True only for a COMPLETED report (`pass`/`fail`); an `error` envelope re-runs."""
    f = d / "report.json"
    if not f.is_file():
        return False
    try:
        return json.loads(f.read_text()).get("status") in ("pass", "fail")
    except (OSError, ValueError):
        return False


def run_one(d: Path, force: bool) -> tuple[bool, float]:
    if has_report(d) and not force:
        return True, 0.0
    for name in ("report.json", "error.json"):
        (d / name).unlink(missing_ok=True)
    t0 = time.monotonic()
    p = subprocess.run(
        ["klt", "sim", str(d / "request.json"), "-o", str(d),
         "--backend", "local", "--format", "json"],
        capture_output=True, text=True)
    dt = time.monotonic() - t0
    try:
        env = json.loads(p.stdout)
    except ValueError:
        env = {"status": "unparseable", "stdout": p.stdout[-2000:],
               "stderr": p.stderr[-2000:]}
    if "status" in env and env["status"] in ("pass", "fail"):
        return True, dt
    (d / "error.json").write_text(json.dumps(env, indent=2) + "\n")
    return False, dt


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("corners", type=Path,
                    help="the probe corners directory (sim/sampler-core-sizing-study/corners)")
    ap.add_argument("--set", choices=("split", "entropy", "w90", "all"), default="all")
    ap.add_argument("--force", action="store_true", help="re-run directories that already report")
    args = ap.parse_args(argv)
    rc = 0
    for d in gen.emit(args.corners, args.set):
        ok, dt = run_one(d, args.force)
        rep = {}
        if has_report(d):
            rep = json.loads((d / "report.json").read_text())
        print(f"{'ok  ' if ok else 'ERR '} {d.name:<40} {rep.get('status', '-'):>5} "
              f"passed={rep.get('passed', '-')} {dt:6.1f}s", flush=True)
        rc = rc or (0 if ok else 1)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
