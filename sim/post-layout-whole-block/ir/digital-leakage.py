#!/usr/bin/env python3
"""Liberty-summed static leakage of the whole block's routed digital netlist.

Sums ``cell_leakage_power`` over every ``sky130_fd_sc_hd__*`` instance of
``layout/trng_digital/trng_digital.routed.v`` (the gate model's source and
the digital half of ``layout/trng_whole``) with the repo's own Liberty summer
(``sim/digital-synthesis/harness/liberty_leakage.py``), per pinned Liberty
view. A flat, state-independent per-cell estimate at the view's own (T, V):
NOT a transient, NOT a 125 C figure where the view is 100 C, and not the
digital switching power (#308: that term is unmeasured).

Usage: digital-leakage.py [--libs-ref DIR] [--format json]
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import importlib.util
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
ROUTED_V = REPO / "layout" / "trng_digital" / "trng_digital.routed.v"
VIEWS = ("ff_n40C_1v95", "ff_100C_1v95", "tt_025C_1v80", "tt_100C_1v80", "ss_n40C_1v76", "ss_100C_1v60")
DEFAULT_LIBS = Path.home() / ".ciel/ciel/sky130/versions/f6eeac7dad085ffcc829ccfd721f7b4ce39edcf7/sky130A/libs.ref"


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def instance_counts(text: str) -> collections.Counter:
    return collections.Counter("sky130_fd_sc_hd__" + m.group(1)
                               for m in re.finditer(r"^\s*sky130_fd_sc_hd__(\w+)\s+\S+\s*\(", text, re.M))


def leakage_by_view(counts: collections.Counter, libs_ref: Path, views=VIEWS) -> dict:
    spec = importlib.util.spec_from_file_location("liberty_leakage", REPO / "sim/digital-synthesis/harness/liberty_leakage.py")
    ll = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ll)
    out = {}
    for v in views:
        p = libs_ref / "sky130_fd_sc_hd/lib" / f"sky130_fd_sc_hd__{v}.lib"
        leak, scale = ll.parse_cell_leakage_nw(p)
        total, missing = ll.total_leakage_nw(counts, leak)
        if missing:
            raise SystemExit(f"{v}: no Liberty leakage entry for {missing}")
        m = re.match(r"(\w+?)_([nm]?\d+)C_(\d)v(\d+)", v)
        out[v] = {"liberty_sha256": sha256_file(p), "leakage_nw": total, "unit_scale_to_nw": scale,
                  "temperature_c": float(m.group(2).replace("n", "-").replace("m", "-")) if m else None,
                  "vdd_v": float(f"{m.group(3)}.{m.group(4)}") if m else None}
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--libs-ref", type=Path, default=DEFAULT_LIBS)
    ap.add_argument("--format", choices=("text", "json"), default="json")
    a = ap.parse_args(argv)
    text = ROUTED_V.read_text()
    counts = instance_counts(text)
    out = {"netlist": str(ROUTED_V.relative_to(REPO)), "netlist_sha256": sha256_file(ROUTED_V),
           "instance_count": sum(counts.values()), "cell_types": len(counts),
           "level": "Liberty cell_leakage_power summed over the routed netlist's instances (static, state-independent)",
           "views": leakage_by_view(counts, a.libs_ref)}
    if a.format == "json":
        print(json.dumps(out, indent=2))
    else:
        for v, r in out["views"].items():
            print(f"{v:14} {r['leakage_nw']:12.3f} nW  {r['liberty_sha256'][:16]}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
