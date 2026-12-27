#!/usr/bin/env python3
"""Where the gate model first reads UNKNOWN, from one X probe (issue #823).

Reads a finished ``--set x-probe`` run -- its ``plan.json`` (the program's
edge times, the probe's description, the bridges' thresholds) and
``report.json`` (the ``xq_*`` census, ``t_x_*``) plus the corner's waveform
JSON (``options.waveforms``) -- and names, in time order, every probe net's
first UNKNOWN, the clock edge it falls in, the first cycle any flop output
reads UNKNOWN, and what the sampler's pins and the clock tree were doing
around it.

Probe levels (``gate_model_lib.XProbe``): every ``xp_*`` / ``xq_*`` node is a
digital net through a dac_bridge with ``out_undef`` outside the 0/1 swing, so
0 V is 0, 1 V is 1 and 5 V is UNKNOWN. Nothing here simulates anything.

    python3 sim/post-layout-whole-block/analysis/first-x.py <probe-dir> [--json OUT]
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import program as P  # noqa: E402
from gate_model_lib import (  # noqa: E402
    X_PROBE_MID_V,
    X_PROBE_PREFIX,
    X_PROBE_Q_PREFIX,
)

#: a level at or above this is UNKNOWN (0.5 of out_undef; 0 and 1 sit below it)
X_LEVEL_V = X_PROBE_MID_V


def _column(points: list[list[float]], index: int) -> tuple[list[float], list[float]]:
    ts = [row[0] for row in points]
    vs = [row[index] for row in points]
    return ts, vs


def _first_crossing(ts: list[float], vs: list[float], level: float, *, rising: bool,
                    t_from: float = 0.0) -> float | None:
    """First time ``v`` crosses ``level`` in the given direction after ``t_from``,
    linearly interpolated between the bracketing points."""
    for i in range(1, len(ts)):
        if ts[i] < t_from or ts[i - 1] < t_from:
            continue
        a, b = vs[i - 1], vs[i]
        if (rising and a < level <= b) or (not rising and a > level >= b):
            if b == a:
                return ts[i]
            return ts[i - 1] + (level - a) / (b - a) * (ts[i] - ts[i - 1])
    return None


def first_unknown(ts: list[float], vs: list[float]) -> float | None:
    """First time the net reads UNKNOWN (a dac_bridge holds out_undef for a
    10 ps edge after the digital event, so this is the event time + edge)."""
    for t, v in zip(ts, vs):
        if v >= X_LEVEL_V:
            return t
    return None


def edge_of(t: float) -> tuple[int, float]:
    """``(k, offset_ns)``: the clock edge ``t_edge(k)`` ``t`` falls after."""
    k = math.floor((t * 1e9 - P.T0_NS) / P.TS_NS)
    return k, t * 1e9 - P.t_edge_ns(k)


def census_from_measurements(meas: dict[str, object]) -> dict:
    """The report's ``census_*`` keys from the ``xq_<flop>_k<k>`` cards: the
    first cycle any flop output reads UNKNOWN, the flop outputs X at that
    cycle and every flop output ever X. Pure -- reads nothing but ``meas``."""
    census: dict[str, list[int]] = {}
    for name, value in meas.items():
        if name.startswith(X_PROBE_Q_PREFIX) and "_k" in name and value is not None \
                and float(value) >= X_LEVEL_V:
            net, k = name.rsplit("_k", 1)
            census.setdefault(net[len(X_PROBE_Q_PREFIX):], []).append(int(k))
    first_cycle = min((k for ks in census.values() for k in ks), default=None)
    return {
        "census_first_cycle": first_cycle,
        "census_flops_x_at_first_cycle": sorted(n for n, ks in census.items()
                                                if first_cycle in ks) if first_cycle is not None else [],
        "census_flops_ever_x": sorted(census),
    }


def analyse(probe_dir: Path) -> dict:
    plan = json.loads((probe_dir / "plan.json").read_text())
    report = json.loads((probe_dir / "report.json").read_text())
    corners = [c for c in report.get("corners", []) if c.get("artifacts")]
    if len(corners) != 1:
        raise SystemExit(f"{probe_dir}: expected one corner with artifacts, got {len(corners)}")
    corner = corners[0]
    # a probe that saves its census nodes writes a rawfile over klt's
    # waveform_max_bytes and comes home without the waveform JSON (#843):
    # the reduction is then the census and the t_x_* cards alone
    wf_path = (corner.get("artifacts") or {}).get("waveform")
    waveform_available = bool(wf_path) and Path(wf_path).is_file()
    wf = (json.loads(Path(wf_path).read_text()) if waveform_available
          else {"variables": [], "points": []})
    supply = plan["corners"]["supply_v"]["Vvdd"][0]
    # the bridge thresholds the deck ran with (``plan["reductions"]``): the
    # clock reads 1 above ``adc_bridge_in_high_v``; the sampler's pins above
    # their own card's threshold, which since #843 is the same comparator
    red = plan.get("reductions", {})
    half = supply * P.EXPECTED_THRESHOLD_PCT / 100.0
    clk_thr = red.get("adc_bridge_in_high_v", half)
    raw_thr = red.get("adc_raw_bridge_in_v", red.get("adc_bridge_in_high_v", half))
    col = {v["name"]: i for i, v in enumerate(wf["variables"])}
    points = wf["points"]

    # -- the census: which flop output reads UNKNOWN at which cycle ---------
    meas = {m["name"]: m.get("value") for m in corner.get("measurements", [])}
    cycles = plan["program"]["cycles"]
    census = census_from_measurements(meas)

    # -- the waveforms: first UNKNOWN per probe net, in time order -----------
    first_x: list[tuple[float, str]] = []
    for name, idx in col.items():
        if name.startswith("v(" + X_PROBE_PREFIX) and name.endswith(")"):
            ts, vs = _column(points, idx)
            t = first_unknown(ts, vs)
            if t is not None:
                first_x.append((t, name[2:-1]))
    first_x.sort()
    t_x = {name: (None if meas.get(name) in (None, "") else float(meas[name]) * 1e9)
           for name in meas if name.startswith("t_x_")}

    # -- per clock edge: what the boundary and the clock tree did -------------
    def series(node: str) -> tuple[list[float], list[float]]:
        key = f"v({node})"
        if key not in col:
            return [], []
        return _column(points, col[key])

    clk_t, clk_v = series("clk")
    dclk_t, dclk_v = series(X_PROBE_PREFIX + "dn_clk")   # not bridged since #843
    raw_t = {}
    for sig in ("raw_bit", "raw_valid"):
        raw_t[sig] = series(sig)
    dn_raw_t = {sig: series(X_PROBE_PREFIX + "dn_" + sig) for sig in ("raw_bit", "raw_valid")}
    leaves = [n for n in plan["x_probe"]["waveform_nets"] if "leaf_" in n]
    edges = []
    for k in range(cycles):
        t0 = P.t_edge_ns(k) * 1e-9
        e: dict = {"k": k, "t_edge_ns": t0 * 1e9}
        e["clk_thr_ns"] = (x * 1e9 if (x := _first_crossing(clk_t, clk_v, clk_thr, rising=True, t_from=t0 - 1e-9)) is not None else None)
        e["dn_clk_rise_ns"] = (x * 1e9 if (x := _first_crossing(dclk_t, dclk_v, 0.5, rising=True, t_from=t0 - 1e-9)) is not None else None)
        leaf_rise = []
        for n in leaves:
            lt, lv = series(X_PROBE_PREFIX + n)
            x = _first_crossing(lt, lv, 0.5, rising=True, t_from=t0 - 1e-9)
            if x is not None:
                leaf_rise.append(x * 1e9)
        e["leaf_rise_min_ns"] = min(leaf_rise) if leaf_rise else None
        e["leaf_rise_max_ns"] = max(leaf_rise) if leaf_rise else None
        for sig in ("raw_bit", "raw_valid"):
            # the sampler's pin crosses its bridge threshold, either way,
            # after this clock edge
            at, av = raw_t[sig]
            hits = [x * 1e9 for up in (True, False)
                    if (x := _first_crossing(at, av, raw_thr, rising=up, t_from=t0 - 1e-9)) is not None]
            e[f"{sig}_thr_ns"] = min(hits) if hits else None
            dt, dv = dn_raw_t[sig]
            x = first_unknown([t for t in dt if t >= t0 - 1e-9], [v for t, v in zip(dt, dv) if t >= t0 - 1e-9])
            e[f"dn_{sig}_x_ns"] = x * 1e9 if x is not None else None
        edges.append(e)

    out = {
        "probe": plan["name"], "corner": corner["corner_id"], "supply_v": supply,
        "bridge_threshold_v": {"clk": clk_thr, "raw_pins": raw_thr}, "cycles": cycles,
        "corner_status": corner.get("status"),
        "waveform_available": waveform_available, "waveform_points": len(points),
        "t_x_boundary_ns": t_x,
        "first_unknown_nets": [{"net": n, "t_ns": t * 1e9, "edge_k": edge_of(t)[0],
                                "after_edge_ns": edge_of(t)[1]} for t, n in first_x],
        "first_unknown_net": first_x[0][1] if first_x else None,
        "first_unknown_ns": first_x[0][0] * 1e9 if first_x else None,
        **census,
        "edges": edges,
    }
    return out


def render(r: dict) -> str:
    L = [f"probe {r['probe']} ({r['corner']}): status {r['corner_status']}, "
         f"{r['waveform_points']} waveform points, bridge thresholds clk "
         f"{r['bridge_threshold_v']['clk']:.3f} V, raw pins {r['bridge_threshold_v']['raw_pins']:.3f} V",
         f"t_x_* cards (ns): {r['t_x_boundary_ns']}",
         ("waveform not captured (over klt's waveform_max_bytes, or not requested): "
          "saved-net and per-edge columns are absent") if not r["waveform_available"] else
         (f"first UNKNOWN on any saved net: {r['first_unknown_net']} at {r['first_unknown_ns']} ns"
          if r["first_unknown_net"] else "no saved net reads UNKNOWN"),
         f"census: first cycle with an X flop output: {r['census_first_cycle']}; "
         f"{len(r['census_flops_ever_x'])} flop outputs ever X",
         "", "first UNKNOWN per saved net (time order):"]
    for e in r["first_unknown_nets"][:40]:
        L.append(f"  {e['t_ns']:12.6f} ns  edge {e['edge_k']}  +{e['after_edge_ns']:9.6f} ns  {e['net']}")
    L += ["", "per clock edge (ns, absolute time):",
          "  k   clk>thr       dn_clk rise   leaf rise min .. max     raw_bit thr   dn_raw_bit X  raw_valid thr   dn_raw_valid X"]
    for e in r["edges"]:
        f = lambda x: f"{x:12.6f}" if x is not None else "         -- "  # noqa: E731
        L.append(f"  {e['k']:<3d} {f(e['clk_thr_ns'])}  {f(e['dn_clk_rise_ns'])}  "
                 f"{f(e['leaf_rise_min_ns'])} .. {f(e['leaf_rise_max_ns'])}  "
                 f"{f(e['raw_bit_thr_ns'])}  {f(e['dn_raw_bit_x_ns'])}  "
                 f"{f(e['raw_valid_thr_ns'])}  {f(e['dn_raw_valid_x_ns'])}")
    if r["census_flops_x_at_first_cycle"]:
        L += ["", f"flop outputs X at cycle {r['census_first_cycle']}: "
              + " ".join(r["census_flops_x_at_first_cycle"])]
    return "\n".join(L) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("probe_dir", type=Path, help="a --set x-probe request directory with report.json")
    ap.add_argument("--json", type=Path, default=None, help="also write the reduction as JSON")
    args = ap.parse_args(argv)
    r = analyse(args.probe_dir)
    text = render(r)
    sys.stdout.write(text)
    if args.json is not None:
        args.json.write_text(json.dumps(r, indent=1, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
