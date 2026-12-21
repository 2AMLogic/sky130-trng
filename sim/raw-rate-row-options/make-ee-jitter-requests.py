#!/usr/bin/env python3
"""Prepare the binding-corner accumulation experiment requested in PR #620.

Each request has one PVT unit and must be submitted through klt sim batch.
These are additional characterization vehicles, not the 39-unit archive
accepted by reduce.py. Their crossing times must be interpreted separately.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "bin"))
from loadmod import load_module  # noqa: E402

BASE = load_module("raw_rate_requests", HERE / "make-requests.py")

POINTS = (("ctrl5", "ss"), ("ctrl5", "tt"), ("ring3", "ss"))
SETTLE = "20n"


def make_requests(outdir: Path) -> int:
    count = 0
    for config, process in POINTS:
        # Four separate short noise draws, matched deterministic control,
        # and one long noise draw with its own deterministic control.
        for run, seed, noise, long in (
            ("short-1", 1, True, False), ("short-2", 2, True, False),
            ("short-3", 3, True, False), ("short-4", 4, True, False),
            ("short-off", 1, False, False),
            ("long-1", 5, True, True), ("long-off", 5, False, True),
        ):
            deck = BASE.build_deck(config, 1.62)
            deck = deck.replace(".option seed=1", f".option seed={seed}")
            if not noise:
                deck = deck.replace(f" trnoise({BASE.NA} {BASE.NT} 0 0)", "")
            request, _ = BASE.request_for(config, -40.0, 1.62)
            request["corners"]["process"] = [process]
            stop = "25u" if long else "160n"
            request["analysis"]["args"] = f"20p {stop} 0 20p uic"
            # Scalar ngspice .meas crossing times are rounded in the report,
            # losing picosecond resolution at a 20 us offset. klt extracts
            # the full-resolution threshold crossings from the transient.
            measurements = [{
                "name": "ro_rises",
                "crossings": {"signal": "v(ro)", "level": 0.81, "edge": "rise",
                              "from": SETTLE, "to": stop, "max": 20000},
                "limits": {"min": 21},
            }]
            measurements += [
                {"name": f"v{kind}_ss", "spice": f".meas tran v{kind}_ss {kind} v(ro) from={SETTLE} to={stop}"}
                for kind in ("min", "max")
            ]
            request["measurements"] = measurements
            request["options"]["save_vectors"] = ["v(ro)"]
            request["options"]["threads_per_worker"] = 1
            slot = outdir / f"{config}-{process}-{run}"
            slot.mkdir(parents=True, exist_ok=False)
            (slot / "netlist.cir").write_text(deck)
            (slot / "request.json").write_text(json.dumps(request, indent=2) + "\n")
            plan = {"config": config, "process": process, "temp_c": -40, "vdd_v": 1.62,
                    "seed_card": seed, "noise_on": noise, "settle": SETTLE, "stop": stop}
            (slot / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
            count += 1
    return count


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("outdir", type=Path)
    args = parser.parse_args()
    print(f"prepared {make_requests(args.outdir)} one-unit batch requests")
    return 0


if __name__ == "__main__":
    sys.exit(main())
