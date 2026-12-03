#!/usr/bin/env python3
"""Measure delivery to an always-ready receiver on both ports (#909).

Print the observations as JSON. Exit 1 if either port loses, reorders or
duplicates a word. The expected payload is derived directly from the input bits.
"""
import json
import random
import sys
import tempfile
from pathlib import Path

HARNESS = Path(__file__).resolve().parent
sys.path.insert(0, str(HARNESS.parents[1] / "bin"))
from loadmod import load_module

cosim = load_module("rtl_cosim", HARNESS / "rtl-cosim.py")
from model import params, regmap
from model.conditioner import crc32_polynomial_remainder


def measure(conditioned):
    startup = params.STARTUP_SAMPLES if conditioned else 0
    width = params.COND_BLOCK_BITS if conditioned else params.WORD_BITS
    rng = random.Random(cosim.DEFAULT_SEED)
    bits = [rng.getrandbits(1) for _ in range(startup + 3 * width)]
    expected = []
    for offset in range(startup, len(bits), width):
        block = bits[offset:offset + width]
        word = (crc32_polynomial_remainder(block) if conditioned else
                sum(bit << i for i, bit in enumerate(block)))
        expected.append(f"{word:08x}")

    ctrl = regmap.CTRL_EN | (regmap.CTRL_OUT_MODE if conditioned else 0)
    cycles = [(0, 0, regmap.CTRL, 1, 0, ctrl, 1)]
    cycles.extend((bit, 1, 0, 0, 0, 0, 1) for bit in bits)
    cycles.append((0, 0, 0, 0, 0, 0, 1))  # last word can transfer after its arrival edge
    with tempfile.TemporaryDirectory() as workdir:
        trace, _ = cosim.rtl_trace(cycles, Path(workdir))
    received = []
    for line, cycle in zip(trace, cycles, strict=True):
        _, valid, data, _, _, _ = line.split()
        if valid == "1" and cycle[6]:
            received.append(data)
    return {"valid_input_bits": len(bits), "expected_words": expected,
            "received_words": received, "transfer_count": len(received),
            "delivered_in_order": received == expected}


if __name__ == "__main__":
    paths = {"raw": measure(False), "conditioned": measure(True)}
    print(json.dumps(paths, indent=2))
    sys.exit(0 if all(p["delivered_in_order"] for p in paths.values()) else 1)
