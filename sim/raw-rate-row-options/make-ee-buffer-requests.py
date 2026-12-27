#!/usr/bin/env python3
"""Prepare a clocked-DFF buffer-sizing probe at the ring3 hot PVT point."""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "bin"))
from loadmod import load_module  # noqa: E402

BASE = load_module("raw_rate_requests", HERE / "make-requests.py")
VDD = 1.98
POINT = ("ff", 125.0, VDD)
# Parallel copies of the original unit devices, preserving their W/L and
# junction parasitics. These are testbench geometries, not design changes.
SIZES = ((1, 1), (1, 2), (2, 1), (1, 4), (4, 1), (2, 2), (4, 4))


def subckt(text: str, name: str) -> str:
    match = re.search(rf"^\.subckt {name}\b.*?^\.ends\b", text, re.M | re.S)
    if match is None:
        raise ValueError(f"missing {name} subcircuit")
    return match.group()


def sized_buffer(original: str, p_count: int, n_count: int) -> str:
    cards = []
    for device, count in (("XMp", p_count), ("XMn", n_count)):
        match = re.search(rf"^{device}\b.*\n(?:\+.*\n)*", original, re.M)
        if match is None:
            raise ValueError(f"missing {device} in ro_buf")
        unit = match.group()
        cards.extend(unit.replace(device, f"{device}{i}", 1) for i in range(count))
    return ".subckt ro_probe_buf a y vdd vss\n" + "".join(cards) + ".ends"


def build_deck(stages: int, p_count: int, n_count: int, cld_ff: float = 0.5) -> str:
    library = (HERE.parent.parent / "design" / "ro_array_core.spice").read_text()
    sampler = (HERE.parent.parent / "design" / "sampler_core.spice").read_text()
    ring, _ = BASE.sc_ring_bodies(stages)
    ring = ring.replace("cld=0.5f", f"cld={cld_ff:g}f")
    nodes = ["roA"] + [f"a{i}" for i in range(1, stages)]
    ic = " ".join(f"v({node})={VDD if i % 2 else 0}" for i, node in enumerate(nodes))
    return "\n".join([
        "* Hot-corner clocked-DFF buffer sizing diagnostic",
        ".option scale=1u",
        subckt(library, "ro_nand2"), subckt(library, "ro_stage"),
        sized_buffer(subckt(library, "ro_buf"), p_count, n_count),
        subckt(sampler, "sampler_dff"),
        f"VddrA vddrA 0 dc {VDD}",
        f"VenA enA 0 dc {VDD}",
        ring,
        f"Vbuf vbuf 0 dc {VDD}",
        "xbA roA robA vbuf 0 ro_probe_buf",
        f"Vdff vdff 0 dc {VDD}",
        f"Vclk clk 0 PULSE(0 {VDD} 25n 20p 20p 2.5n 5.37n)",
        f"Vrst rst_n 0 PULSE(0 {VDD} 5n 20p 20p 1 2)",
        "xdff robA clk rst_n q vdff 0 sampler_dff",
        f".ic {ic}",
        "",
    ])


def request() -> dict:
    result, _ = BASE.request_for("sc3", POINT[1], POINT[2])
    result["corners"]["process"] = [POINT[0]]
    result["analysis"]["args"] = "5p 80n 0 5p uic"
    measurements = []
    for signal in ("roA", "robA", "q"):
        measurements += [
            {"name": f"{signal}_{kind}",
             "spice": f".meas tran {signal}_{kind} {kind} v({signal}) from=25n to=80n"}
            for kind in ("min", "max")
        ]
        measurements.append({
            "name": f"{signal}_rises",
            "crossings": {"signal": f"v({signal})", "level": VDD / 2,
                          "edge": "rise", "from": "25n", "to": "80n", "max": 1000},
        })
    for rail in ("VddrA", "Vbuf", "Vdff"):
        measurements.append(
            {"name": f"i_{rail}", "spice": f".meas tran i_{rail} avg i({rail}) from=25n to=80n"}
        )
    # Require D to remain inside a rail band for 50 ps either side of the
    # clock's half-supply crossing, then inspect Q over a later 500 ps
    # interval in the same high phase. Ambiguous D edges are excluded.
    for index in range(10):
        edge_ns = 25.01 + index * 5.37
        for signal, start, stop in (("robA", edge_ns - 0.05, edge_ns + 0.05),
                                    ("q", edge_ns + 0.75, edge_ns + 1.25)):
            for kind in ("min", "max"):
                name = f"{signal}_{index}_{kind}"
                measurements.append({
                    "name": name,
                    "spice": f".meas tran {name} {kind} v({signal}) from={start:.4f}n to={stop:.4f}n",
                })
    result["measurements"] = measurements
    result["options"]["threads_per_worker"] = 1
    result["options"]["save_vectors"] = ["v(roA)", "v(robA)", "v(q)",
                                           "i(VddrA)", "i(Vbuf)", "i(Vdff)"]
    return result


def make_requests(outdir: Path) -> int:
    # Same-PVT five-stage loaded comparison, three-stage buffer ratios,
    # and a small load sweep of the original buffer toward loss of swing.
    geometries = [(5, 1, 1, 0.5), *((3, p, n, 0.5) for p, n in SIZES),
                  (3, 1, 1, 0.25), (3, 1, 1, 1.0), (3, 1, 1, 2.0)]
    for stages, p, n, cld in geometries:
        slot = outdir / f"ring{stages}-p{p}-n{n}-cld{cld:g}f"
        slot.mkdir(parents=True, exist_ok=False)
        (slot / "netlist.cir").write_text(build_deck(stages, p, n, cld))
        (slot / "request.json").write_text(json.dumps(request(), indent=2) + "\n")
        (slot / "plan.json").write_text(json.dumps({
            "stages": stages, "p_count": p, "n_count": n, "cld_ff": cld,
            "process": POINT[0], "temp_c": POINT[1], "vdd_v": VDD,
        }, indent=2) + "\n")
    return len(geometries)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("outdir", type=Path)
    args = parser.parse_args()
    print(f"prepared {make_requests(args.outdir)} single-corner sizing requests")
    return 0


if __name__ == "__main__":
    sys.exit(main())
