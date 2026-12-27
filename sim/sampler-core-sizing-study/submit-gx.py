#!/usr/bin/env python3
"""Submit, read and collect the measured G+X fleet jobs (make-gx-requests.py).

    python3 sim/sampler-core-sizing-study/submit-gx.py submit  [--points power|entropy|both]
    python3 sim/sampler-core-sizing-study/submit-gx.py status
    python3 sim/sampler-core-sizing-study/submit-gx.py collect

The same three commands, submission client rule (``KLT_CMD``; the fleet
runner refuses a client whose major.minor differs) and collect-only-a-completed-
report contract as submit-ts20u.py, whose functions this drives unchanged;
only the directory list differs -- the six request directories of the G+X
measurement instead of the study's original three variants. Every job goes to
the batch fleet with ``--wait-for-capacity`` (600 s, the host rule's floor;
``GX_CAPACITY_WAIT_S`` raises it for a full fleet); never a hand-launched grid.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "bin"))
sys.path.insert(0, str(HERE))
from loadmod import load_module  # noqa: E402

gen = load_module("make_gx_requests", HERE / "make-gx-requests.py")
sub = load_module("submit_ts20u", HERE / "submit-ts20u.py")
if os.environ.get("GX_CAPACITY_WAIT_S"):
    seconds = int(os.environ["GX_CAPACITY_WAIT_S"])
    if seconds < sub.CAPACITY_WAIT_S:
        raise SystemExit(f"GX_CAPACITY_WAIT_S={seconds} is below the {sub.CAPACITY_WAIT_S} s floor")
    sub.CAPACITY_WAIT_S = seconds


def request_dirs(corners: Path, variants: tuple[str, ...], points: str) -> list[Path]:
    """The batch request directories (never the local probes), in submit order."""
    out: list[Path] = []
    if points in ("power", "both"):
        out += [corners / f"{v}-ts20u-{tag}-1.98V" for v in variants for _, tag in gen.gen.POINTS]
    if points in ("entropy", "both"):
        out += [corners / f"{v}-entropycorner-{gen.ENTROPY[3]}-{gen.ENTROPY[2]:g}V" for v in variants]
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", choices=("submit", "status", "collect"))
    ap.add_argument("--corners", type=Path, default=gen.CORNERS)
    ap.add_argument("--variants", default=",".join(gen.VARIANTS))
    ap.add_argument("--points", choices=("both", "power", "entropy"), default="both")
    ap.add_argument("--only", default=None,
                    help="restrict to request directories whose name contains this substring")
    args = ap.parse_args(argv)
    variants = tuple(v for v in args.variants.split(",") if v)
    bad = [v for v in variants if v not in gen.VARIANTS]
    if bad:
        ap.error(f"unknown variant(s): {bad}")
    dirs = request_dirs(args.corners, variants, args.points)
    if args.only:
        dirs = [d for d in dirs if args.only in d.name]
        if not dirs:
            ap.error(f"--only {args.only!r} matches no request directory")
    return {"submit": sub.cmd_submit, "status": sub.cmd_status, "collect": sub.cmd_collect}[args.command](args, dirs)


if __name__ == "__main__":
    raise SystemExit(main())
