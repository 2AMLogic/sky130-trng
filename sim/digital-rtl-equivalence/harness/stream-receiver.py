#!/usr/bin/env python3
"""Measure delivery from empty and register/stream arbitration on both paths (#909).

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


def measure(conditioned, queued=0):
    startup = params.STARTUP_SAMPLES if conditioned else 0
    width = params.COND_BLOCK_BITS if conditioned else params.WORD_BITS
    rng = random.Random(cosim.DEFAULT_SEED)
    bits = [rng.getrandbits(1) for _ in range(startup + (queued or 3) * width)]
    expected = []
    for offset in range(startup, len(bits), width):
        block = bits[offset:offset + width]
        word = (crc32_polynomial_remainder(block) if conditioned else
                sum(bit << i for i, bit in enumerate(block)))
        expected.append(f"{word:08x}")

    ctrl = regmap.CTRL_EN | (regmap.CTRL_OUT_MODE if conditioned else 0)
    ready = int(queued == 0)
    cycles = [(0, 0, regmap.CTRL, 1, 0, ctrl, ready)]
    cycles.extend((bit, 1, 0, 0, 0, 0, ready) for bit in bits)
    if queued:
        # Suppress stream pops during fill. Present exactly one register read
        # at the first ready edge, then keep READY high with no more arrivals.
        addr = regmap.DATA if conditioned else regmap.RAW_DATA
        cycles.append((0, 0, addr, 0, 1, 0, 1))
        expected = [{"bus": expected[0]}] + [{"stream": word} for word in expected[1:]]
    cycles.extend([(0, 0, 0, 0, 0, 0, 1)] * 3)
    with tempfile.TemporaryDirectory() as workdir:
        trace, _ = cosim.rtl_trace(cycles, Path(workdir), receiver=True)
    received = []
    for i, (line, cycle) in enumerate(zip(trace, cycles, strict=True)):
        _, valid, data, _, _, _ = line.split()
        if cycle[6] and int(valid):
            # A stream transfer on the read edge precedes the registered
            # response in this trace, even if the two payloads happen to agree.
            received.append({"stream": data} if queued else data)
        if cycle[4]:
            received.append({"bus": trace[i + 1].split()[0]})
    return {"valid_input_bits": len(bits), "expected_words": expected,
            "received_words": received, "transfer_count": len(received),
            "delivered_in_order": received == expected}


if __name__ == "__main__":
    paths = {}
    passed = True
    for mode, conditioned in (("raw", False), ("conditioned", True)):
        path = measure(conditioned)
        collisions = {str(n): measure(conditioned, queued=n) for n in (1, 2)}
        paths[mode] = {**path, "register_pop": collisions}
        passed &= path["delivered_in_order"] and all(c["delivered_in_order"] for c in collisions.values())
    print(json.dumps(paths, indent=2))
    sys.exit(0 if passed else 1)
