#!/usr/bin/env python3
"""Replay the committed routed digital netlist against the current oracle.

The routed macro (``layout/<macro dir>/trng_digital.routed.v``, the netlist
the committed STA, SPEF and SDF belong to) is a snapshot of one RTL revision.
This harness runs ``sim/digital-rtl-equivalence``'s directed program through
it -- Icarus with the ``sky130_fd_sc_hd`` functional models and
``UNIT_DELAY #1``, no SDF -- and compares every cycle with the normative
model, so a design change the route does not yet carry is a counted, recorded
fact instead of a silent staleness. Exit 0 only when the netlist matches the
model; ``--emit-record`` writes what was observed either way.

    python3 sim/digital-functional-verification/harness/routed-replay.py
    python3 sim/digital-functional-verification/harness/routed-replay.py --emit-record
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "sim" / "bin"))
sys.path.insert(0, str(REPO_ROOT / "sim" / "digital-synthesis" / "harness"))
sys.path.insert(0, str(REPO_ROOT / "layout" / "bin"))

import digital_targets as dt  # noqa: E402
import gate_cosim  # noqa: E402
from _hashing import sha256_file  # noqa: E402
from _klt_common import libs_ref_of, pdk_find  # noqa: E402
from evidence_record import mint_behavioral_record  # noqa: E402

RTL = REPO_ROOT / "digital" / "rtl" / "trng_digital.v"
DEFAULT_SEED = 20260905


def digest(path: Path) -> str:
    return sha256_file(path, prefix=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--target", default=dt.DEFAULT_TARGET,
                    help="the routed macro to replay (sim/bin/digital_targets.py)")
    ap.add_argument("--pdk", default="sky130A")
    ap.add_argument("--klt", default="klt")
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED)
    ap.add_argument("--emit-record", action="store_true")
    ap.add_argument("--supersedes", default=None,
                    help="record id this run's record supersedes")
    args = ap.parse_args(argv)

    if shutil.which("iverilog") is None:
        print("error: iverilog not found -- a missing tool is not evidence, "
              "so nothing is minted", file=sys.stderr)
        return 2
    tgt = dt.target(args.target)
    routed = tgt.routed_v
    if not routed.is_file():
        print(f"error: {routed.relative_to(REPO_ROOT)} is absent -- route the "
              f"`{tgt.name}` target first; nothing is minted", file=sys.stderr)
        return 2
    env = {**os.environ, "PDK": args.pdk}
    libs_ref = libs_ref_of(pdk_find(args.pdk, env=env, klt=args.klt))

    work = Path(tempfile.mkdtemp(prefix="routed-replay-"))
    result = gate_cosim.run(routed, libs_ref, work / "gate-cosim", args.seed)
    for key in ("stimulus_path", "observations_path"):
        result.pop(key, None)

    body = "\n".join([
        "## Routed netlist against the current oracle",
        "",
        f"- target: `{tgt.name}` (`{routed.relative_to(REPO_ROOT).as_posix()}`, "
        f"sha256 `{digest(routed).split(':')[1]}`)",
        f"- committed RTL: `digital/rtl/trng_digital.v` "
        f"(sha256 `{digest(RTL).split(':')[1]}`)",
        "- oracle: `digital/model/digital_top.py` over "
        "`sim/digital-rtl-equivalence/harness/rtl-cosim.py`'s directed program",
        f"- result: **{'PASS' if result['ok'] else 'FAIL'}** -- {result['cycles']} "
        f"cycles, {result['mismatches']} mismatches, length_ok={result['length_ok']}",
        "- unit-delay gate simulation only: no SDF, no parasitics, no corner.",
    ])
    print(body)
    if args.emit_record:
        rid = mint_behavioral_record(
            repo_root=REPO_ROOT,
            slug="digital-functional-verification",
            claim=(f"the committed routed netlist of `{tgt.name}` reproduces the "
                   "directed program bit-for-bit against the normative model")
            if result["ok"] else
            (f"the committed routed netlist of `{tgt.name}` differs from the "
             f"normative model on {result['mismatches']} of {result['cycles']} "
             "cycles of the directed program (the route predates the current RTL)"),
            body_md=body,
            summary={
                "ok": result["ok"],
                "target": tgt.name,
                "macro_dir": tgt.layout_path.relative_to(REPO_ROOT).as_posix(),
                "routed_verilog": routed.relative_to(REPO_ROOT).as_posix(),
                "routed_sha256": digest(routed),
                "committed_rtl_sha256": digest(RTL),
                **result,
            },
            level="gate (routed netlist replay, unit delay)",
            seeds={"cosim_stimulus_seed": args.seed},
            tools={"iverilog": gate_cosim.iverilog_version()},
            supersedes=args.supersedes,
        )
        print(f"record id: {rid}", file=sys.stderr)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
