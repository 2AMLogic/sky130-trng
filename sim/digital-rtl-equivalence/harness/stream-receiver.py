#!/usr/bin/env python3
"""Measure delivery from empty and register/stream arbitration on both paths (#909).

Print the observations as JSON. Exit 1 if either port loses, reorders or
duplicates a word. The expected payload is derived directly from the input bits.

``--emit-record`` writes the observations as an append-only record of slug
``digital-rtl-equivalence`` (read by ``sim/bin/characterization_report.py``
for DR-0010 row 10). It records what was observed, pass or fail.
"""
import argparse
import json
import random
import sys
import tempfile
from pathlib import Path

HARNESS = Path(__file__).resolve().parent
REPO_ROOT = HARNESS.parents[2]
sys.path.insert(0, str(REPO_ROOT / "sim" / "bin"))
from loadmod import load_module  # noqa: E402
from evidence_record import mint_behavioral_record  # noqa: E402

cosim = load_module("rtl_cosim", HARNESS / "rtl-cosim.py")
from model import params, regmap  # noqa: E402
from model.conditioner import crc32_polynomial_remainder  # noqa: E402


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
        trace, _ = cosim.rtl_trace(cycles, Path(workdir))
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


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--emit-record", action="store_true")
    ap.add_argument("--supersedes", default=None,
                    help="record id this measurement supersedes")
    args = ap.parse_args(argv)

    paths = {}
    passed = True
    for mode, conditioned in (("raw", False), ("conditioned", True)):
        path = measure(conditioned)
        collisions = {str(n): measure(conditioned, queued=n) for n in (1, 2)}
        paths[mode] = {**path, "register_pop": collisions}
        passed &= path["delivered_in_order"] and all(c["delivered_in_order"] for c in collisions.values())
    print(json.dumps(paths, indent=2))
    if args.emit_record:
        rid = mint_behavioral_record(
            repo_root=REPO_ROOT,
            slug="digital-rtl-equivalence",
            claim=("an always-ready streaming receiver takes all three words in "
                   "order from an empty FIFO on each path, and a register read "
                   "of the selected FIFO with READY high is the only consumer "
                   "of its word (issue #909)") if passed else
                  ("stream-receiver measurement: at least one path loses, "
                   "reorders or duplicates a word (issue #909 unresolved)"),
            body_md="\n".join([
                "## Receiver delivery and register-read arbitration",
                "",
                "Expected and received words per path, derived from the seeded "
                "input bits (LSB-first packing for raw, the CRC-32 polynomial "
                "remainder per 256-bit post-start-up block for conditioned). "
                "An entry `bus` is a registered read response; `stream` is "
                "a valid/ready handshake before the rising edge.",
                "",
                "```json",
                json.dumps(paths, indent=2),
                "```",
                "",
                f"Run `python3 sim/digital-rtl-equivalence/harness/stream-receiver.py` "
                f"with {cosim.iverilog_version()}. Exit {0 if passed else 1}. "
                "An ideal-clock RTL simulation with no PVT corner.",
            ]),
            summary={"ok": passed, "paths": paths},
            level="functional RTL, ideal clock",
            seeds={"python_random": cosim.DEFAULT_SEED},
            tools={"iverilog": cosim.iverilog_version()},
            supersedes=args.supersedes,
        )
        print(f"record id: {rid}", file=sys.stderr)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
