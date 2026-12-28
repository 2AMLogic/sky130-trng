#!/usr/bin/env python3
"""Run the G+X measurement's two local probes (make-gx-requests.py, ``--points probes``).

    python3 sim/sampler-core-sizing-study/run-gx-probes.py \\
        sim/sampler-core-sizing-study/corners [--variants gxbase,gx]

Each probe is a SINGLE corner, so ``klt sim --backend local`` keeps it on this
host: one ``ngspice -b`` each, sequentially, through run-probes.py's own
``run_one`` under its saved-report decision ``request_action`` (never a
hand-launched grid). The probes exist only to choose the late crossing rise
counts of the entropy-corner requests: the control deck's rise=3 / rise=13
estimator over a 1 us transient at ss / -40 C / 1.62 V. A directory whose
saved report is for this deck is skipped unless ``--force``; one for another
deck is refused.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "bin"))
sys.path.insert(0, str(HERE))
from loadmod import load_module  # noqa: E402

gen = load_module("make_gx_requests", HERE / "make-gx-requests.py")
probes = load_module("run_probes", HERE / "run-probes.py")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("corners", type=Path,
                    help="the corners directory (sim/sampler-core-sizing-study/corners)")
    ap.add_argument("--variants", default=",".join(gen.VARIANTS))
    ap.add_argument("--force", action="store_true",
                    help="re-run directories that already report (the old report is kept "
                         "unless the new run completes)")
    args = ap.parse_args(argv)
    variants = tuple(v for v in args.variants.split(",") if v)
    bad = [v for v in variants if v not in gen.VARIANTS]
    if bad:
        ap.error(f"unknown variant(s): {bad}")
    try:
        batch = gen.render_set(args.corners, "probes", variants)
    except (ValueError, OSError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    try:
        gen._publish.publish_batch(batch)
    except gen._publish.EvidenceConflict as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    rc = 0
    for d, files in batch:
        action = probes.request_action(d, files, args.force)
        if action == "refuse":
            print(f"ERR  {d.name:<44} saved report is for a different deck; kept, use --force",
                  flush=True)
            rc = 1
            continue
        if action == "reuse":
            ok, dt = True, 0.0
        else:
            ok, dt = probes.run_one(d)
        rep = json.loads((d / "report.json").read_text()) if (d / "report.json").is_file() else {}
        print(f"{'ok  ' if ok else 'ERR '} {d.name:<44} {rep.get('status', '-'):>5} {dt:6.1f}s",
              flush=True)
        rc = rc or (0 if ok else 1)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
