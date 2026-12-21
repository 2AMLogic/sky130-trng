#!/usr/bin/env python3
"""Reduce a raw FIFO census probe directory (issue #853) to what the counter did.

``make-requests.py --set fifo-probe`` emits one matrix point's grid deck with
the raw FIFO's registers censused each cycle and one leaf clock watched for
extra rising edges (``gate_model_lib.FifoProbe``). This reads the unit's
``report.json`` back and writes ``fifo-probe.{json,txt}`` beside it:

* **The census**: ``raw_count``, ``raw_level``, ``ctrl``, ``raw_ovf`` and the
  ``raw_sr`` word at every cycle's mid-point, decoded from the ``xq_*`` cards
  (the probe dac_bridge swings 0 / 1 V and sits at 5 V for UNKNOWN), beside
  the normative model's own registers after the same edge, replayed from the
  deck's captured sampler bits exactly as the matrix oracle replays them
  (``program.model_replay`` -- the local snapshot replay is asserted equal to
  it, row for row, so it cannot drift).
* **The count**: the per-edge increment of ``raw_count`` while it counts, the
  cycle it first leaves the model's, and the edge the word was pushed at
  (``raw_level`` first non-zero) against the model's.
* **The clock**: the leaf's first rise, first fall and second rise per cycle,
  and a glitch flag -- a fall within 10 ns of the edge, where a clean clock
  falls at ~ +51 ns -- so a cycle in which the counter stepped by two is read
  together with whether its clock rang twice.
* **The oracle**: the deck's own grid cards scored the way the 12-point
  reducer scores a point (``program.response_checks``), so the record can say
  whether this probe deck reproduced the grid deck's early word or not.

Pure reading, no simulator. Stdlib only plus this block's own modules.

    python3 sim/post-layout-whole-block/analysis/fifo-probe.py <unit-dir>

Level of anything concluded: the gate model's -- mixed-level (analog
transistor / digital gate-level), connectivity-only extract (no R/C).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BLOCK = HERE.parent
sys.path.insert(0, str(BLOCK))
import program as P  # noqa: E402

#: the probe dac_bridge's levels (V): 0 / 1 / UNKNOWN
ZERO_V, ONE_V, X_V = 0.0, 1.0, 5.0
#: a census reading this close to a rail decodes to it; at or above this, UNKNOWN
LEVEL_TOL_V = 0.05
X_LEVEL_V = X_V / 2.0
#: a leaf clock's fall within this many ns of its edge is a glitch (a clean
#: one falls ~51 ns after the edge; the detector's window opens at +0.9 ns)
GLITCH_FALL_NS = 10.0
#: the registers the census decodes, bit by bit, into integers
WORDS = {"raw_count": 6, "raw_level": 3, "ctrl": 3, "raw_sr": 32}
#: a census card is ``xq_<flop output>_k<k>`` with the output net as the
#: emitter names it minus ``dn_`` -- ``raw_count_0_``, trailing underscore
#: included (``gate_model_lib.XProbe.census``)
_CENSUS_RE = re.compile(r"^xq_(\S+)_k(\d+)$")
#: the reset state the model shows during cycle 0 (``cycle()`` applies the
#: edge that ENDS a cycle, so the reading at ``t_edge(0) + 50 ns`` is it)
RESET = {"raw_count": 0, "raw_sr": 0, "raw_level": 0, "ctrl": 0}
#: ``xq_<flop output>_<rise|fall>_k<k>``: a censused bit's first rise / fall
#: after an edge (``--edge-times``), ``not_reached`` when the bit was quiet
_EDGE_RE = re.compile(r"^xq_(\S+?)_(rise|fall)_k(\d+)$")


def decode_level(value: float | None) -> int | None:
    """``0`` / ``1`` at the probe's rails, ``None`` for UNKNOWN or anything
    else (never rounded: a reading off both rails is a finding, not a bit)."""
    if value is None:
        return None
    if abs(value - ZERO_V) <= LEVEL_TOL_V:
        return 0
    if abs(value - ONE_V) <= LEVEL_TOL_V:
        return 1
    return None


def _word(levels: dict[str, int | None], register: str, width: int) -> int | None:
    word = 0
    for b in range(width):
        v = levels.get(f"{register}_{b}")
        if v is None:
            return None
        word |= v << b
    return word


def census_from_measurements(measured: dict[str, float | None], n_cycles: int) -> dict:
    """``{"per_cycle": [{register: int | None}], "undecodable": [names]}`` from
    the ``xq_<register>_<bit>_k<k>`` cards; a register with any bit absent or
    off both rails is ``None`` at that cycle. The ``--edge-times`` cards
    (``_EDGE_RE``) share the ``xq_`` prefix and are not census readings: a
    reached edge is ~1e-6 s, within ``LEVEL_TOL_V`` of 0 V, and a quiet bit is
    ``None`` -- either would otherwise drown a real UNKNOWN alert."""
    per_cycle: list[dict[str, int | None]] = []
    undecodable: list[dict] = []
    levels: list[dict[str, int | None]] = [{} for _ in range(n_cycles)]
    for name, value in measured.items():
        if _EDGE_RE.match(name):
            continue
        m = _CENSUS_RE.match(name)
        if not m:
            continue
        k = int(m.group(2))
        if k >= n_cycles:
            continue
        bit = decode_level(value)
        if bit is None:
            undecodable.append({"measurement": name, "value": value})
        levels[k][m.group(1).rstrip("_")] = bit
    for k in range(n_cycles):
        row: dict[str, int | None] = {}
        for register, width in WORDS.items():
            row[register] = (_word(levels[k], register, width)
                             if any(key.startswith(register + "_") for key in levels[k]) else None)
        per_cycle.append(row)
    return {"per_cycle": per_cycle, "undecodable": undecodable}


def clock_from_measurements(measured: dict[str, float | None], n_cycles: int,
                            t_edge_ns) -> dict:
    """Per cycle the leaf's first rise, first fall and second rise (ns after
    the edge) and ``glitch``: a fall within ``GLITCH_FALL_NS`` of the edge."""
    per_cycle: list[dict] = []
    for k in range(n_cycles):
        e = t_edge_ns(k)
        row: dict = {"cycle": k}
        for card in ("rise1", "fall1", "rise2"):
            v = measured.get(f"clk_{card}_k{k}")
            row[card] = None if v is None else v * 1e9 - e
        row["glitch"] = (row["fall1"] is not None and 0.0 <= row["fall1"] < GLITCH_FALL_NS)
        per_cycle.append(row)
    glitches = [r["cycle"] for r in per_cycle if r["glitch"]]
    rises = [r["rise1"] for r in per_cycle if r["rise1"] is not None]
    return {"per_cycle": per_cycle, "glitch_cycles": glitches,
            "rise1_min_ns": min(rises) if rises else None,
            "rise1_max_ns": max(rises) if rises else None,
            "cards_missing": sum(1 for r in per_cycle for c in ("rise1",) if r[c] is None)}


def edge_times_from_measurements(measured: dict[str, float | None], n_cycles: int,
                                 t_edge_ns) -> dict:
    """Per cycle, per censused bit: ``{bit: {"rise": ns | None, "fall": ns | None}}``
    after the edge -- when each bit moved. Empty when the deck ran without
    ``--edge-times``."""
    per_cycle: list[dict[str, dict[str, float | None]]] = [{} for _ in range(n_cycles)]
    for name, value in measured.items():
        m = _EDGE_RE.match(name)
        if not m:
            continue
        k = int(m.group(3))
        if k >= n_cycles:
            continue
        e = per_cycle[k].setdefault(m.group(1), {"rise": None, "fall": None})
        e[m.group(2)] = None if value is None else value * 1e9 - t_edge_ns(k)
    return {"per_cycle": per_cycle, "cards": sum(len(c) for c in per_cycle)}


def bit_steps(edge_times: dict, n_cycles: int) -> list[dict]:
    """Every move of every censused bit: ``(cycle, bit, sense, ns after the
    edge)``, alphabetical by bit name within a cycle and rise before fall
    within a bit -- a bit that moved twice in one cycle reads straight off
    this; the ns says where each move falls among its siblings' moves.
    ``render()`` lists them in this order."""
    out = []
    for k in range(min(n_cycles, len(edge_times["per_cycle"]))):
        for bit, mv in sorted(edge_times["per_cycle"][k].items()):
            for sense in ("rise", "fall"):
                if mv[sense] is not None:
                    out.append({"cycle": k, "bit": bit.rstrip("_"), "sense": sense, "after_ns": mv[sense]})
    return out


def model_trace(captured_bits: list[int], captured_valid: list[int]) -> list[dict]:
    """The normative model's ``raw_count``, ``raw_level``, ``ctrl`` and
    ``raw_sr`` AFTER each cycle's closing edge, beside the rows
    ``program.model_replay`` returns for the same input (asserted equal)."""
    from model.digital_top import TrngDigital  # noqa: E402  (repo model)
    cycles, phases = P.build_program()
    inputs = P.cycle_inputs(cycles)
    for inp, valid in zip(inputs, captured_valid, strict=True):
        inp["raw_valid"] = valid
    dut = TrngDigital()
    trace: list[dict] = []
    rows_check: list[dict] = []
    bit_i = 0
    for k, inp in enumerate(inputs):
        raw_bit = captured_bits[bit_i] if inp["raw_valid"] else 0
        if inp["raw_valid"]:
            bit_i += 1
        out = dut.cycle(raw_bit=raw_bit, raw_valid=inp["raw_valid"],
                        addr=inp["addr"], we=inp["we"], re=inp["re"],
                        wdata=inp["wdata"], out_ready=inp["out_ready"])
        rows_check.append(out)
        trace.append({"raw_count": dut.raw_count, "raw_sr": dut.raw_sr,
                      "raw_level": dut.raw_fifo.level, "ctrl": dut.ctrl})
    rows = P.model_replay(captured_bits, captured_valid=captured_valid)
    assert [r["model"] for r in rows] == rows_check, "snapshot replay drifted from model_replay"
    # trace[k] is the state after cycle k's closing edge, i.e. edge k+1, which
    # is what a reading at t_edge(k+1) + 50 ns sees; shift by one so entry j
    # is the model's registers after edge j (edge 0: the reset state)
    return [dict(RESET)] + trace[:-1]


def analyse(plan: dict, report: dict, *, supply_v: float) -> dict:
    """The whole reduction of one probe unit's plan and report."""
    cycles, _ = P.build_program()
    n = len(cycles)
    corner = report["corners"][0] if report.get("corners") else {}
    measured = {m["name"]: m["value"] for m in corner.get("measurements", [])}
    probe = plan.get("fifo_probe") or {}
    census = census_from_measurements(measured, n)
    clock = clock_from_measurements(measured, n, P.t_edge_ns)
    edges = edge_times_from_measurements(measured, n, P.t_edge_ns)
    cap = P.coupled_capture_decode(measured, supply_v, cycles)
    out: dict = {
        "unit": plan.get("name"), "corner_status": corner.get("status"),
        "engine_exit_code": corner.get("engine_exit_code"), "runtime_s": corner.get("runtime_s"),
        "probe": {k: probe.get(k) for k in ("census", "clock_leaf", "census_flop_outputs")},
        "census": census, "clock": clock,
        "edge_times": edges, "bit_steps": bit_steps(edges, n),
        "sampler": {"strobes": len(cap["strobes"]), "bits": len(cap["bits"]),
                    "valid_mismatches": cap["valid_mismatches"], "undecodable": cap["undecodable"]},
    }
    rows = None
    if not cap["undecodable"]:
        rows = P.model_replay(cap["bits"], captured_valid=cap["strobes"])
        trace = model_trace(cap["bits"], cap["strobes"])
        checks, undec = P.response_checks(measured, rows, supply_v, n)
        mism = [c for c in checks if not c["match"]]
        out["oracle"] = {"checks": len(checks), "mismatches": len(mism), "first": mism[:3],
                         "undecodable": undec,
                         "t_out_valid_first_ns": (measured.get("t_out_valid_first") or 0) * 1e9 or None,
                         "out_valid_cycles": [k for k in range(n)
                                              if (measured.get(f"out_valid_k{k}") or 0) > supply_v / 2]}
        out["model"] = trace
        # -- the count against the model's, edge by edge
        first_diff = next((k for k in range(n)
                           if census["per_cycle"][k]["raw_count"] is not None
                           and trace[k]["raw_count"] is not None
                           and census["per_cycle"][k]["raw_count"] != trace[k]["raw_count"]), None)
        counts = [c["raw_count"] for c in census["per_cycle"]]
        steps = [{"cycle": k, "from": counts[k - 1], "to": counts[k],
                  "delta": (counts[k] - counts[k - 1]) % 64,
                  "model_delta": trace[k]["raw_count"] - trace[k - 1]["raw_count"],
                  "clock_glitch": clock["per_cycle"][k]["glitch"]}
                 for k in range(1, n) if counts[k] is not None and counts[k - 1] is not None]

        def regular(s: dict) -> bool:
            """hold, +1, or the push (31 -> 0): what a race-free counter does."""
            return s["delta"] in (0, 1) or (s["from"] == 31 and s["to"] == 0)

        out["count"] = {
            "trace": counts, "model_trace": [t["raw_count"] for t in trace],
            "first_cycle_off_model": first_diff,
            "irregular_steps": [s for s in steps if not regular(s)],
            "double_steps": [s for s in steps if s["delta"] == 2 and s["model_delta"] == 1],
            "pushed_cycle": next((k for k in range(n) if (census["per_cycle"][k]["raw_level"] or 0) != 0), None),
            "model_pushed_cycle": next((k for k in range(n) if (trace[k]["raw_level"] or 0) != 0), None),
        }
        out["raw_sr"] = {"census": [c["raw_sr"] for c in census["per_cycle"]],
                         "model": [t["raw_sr"] for t in trace]}
    return out


def render(res: dict) -> str:
    lines = [f"probe {res['unit']}: corner {res['corner_status']}, engine exit {res['engine_exit_code']}, "
             f"{res['runtime_s']} s; census {res['probe']['census']}, leaf {res['probe']['clock_leaf']}"]
    c = res["clock"]
    lines.append(f"leaf clock: rise at +{_f(c['rise1_min_ns'])} .. +{_f(c['rise1_max_ns'])} ns after the edge; "
                 f"glitch cycles {c['glitch_cycles'] or 'none'}; missing rise cards {c['cards_missing']}")
    if res["census"]["undecodable"]:
        lines.append(f"undecodable census readings: {len(res['census']['undecodable'])} "
                     f"(first {res['census']['undecodable'][0]})")
    if "oracle" not in res:
        lines.append(f"oracle not scored: {len(res['sampler']['undecodable'])} undecodable sampler captures")
        return "\n".join(lines) + "\n"
    o = res["oracle"]
    lines.append(f"oracle: {o['checks'] - o['mismatches']} of {o['checks']} checks match; "
                 f"t_out_valid_first {_f(o['t_out_valid_first_ns'])} ns; out_valid high at cycles "
                 f"{o['out_valid_cycles']}")
    cnt = res["count"]
    lines.append(f"raw_count: first cycle off the model {cnt['first_cycle_off_model']}; "
                 f"pushed at cycle {cnt['pushed_cycle']} (model {cnt['model_pushed_cycle']}); "
                 f"double steps {[(s['cycle'], s['clock_glitch']) for s in cnt['double_steps']] or 'none'}")
    lines.append("cycle: count (model) level (model) | leaf rise1 fall1 rise2 ns after the edge"
                 " | bit moves ns after the edge (rise/fall)")
    for k, (cv, mv, cc) in enumerate(zip(cnt["trace"], cnt["model_trace"], c["per_cycle"])):
        moves = " ".join(f"{s['bit'].replace('raw_count', 'c').replace('raw_level', 'l')}:{s['sense'][0]}{_f(s['after_ns'])}"
                         for s in res["bit_steps"] if s["cycle"] == k)
        lines.append(f"  {k:2d}: {cv!s:>4} ({mv!s:>4}) {res['census']['per_cycle'][k]['raw_level']!s:>4} "
                     f"({res['model'][k]['raw_level']!s:>4}) | {_f(cc['rise1'])} {_f(cc['fall1'])} "
                     f"{_f(cc['rise2'])}{'  GLITCH' if cc['glitch'] else ''} | {moves}")
    return "\n".join(lines) + "\n"


def _f(x) -> str:
    return "--" if x is None else f"{x:.3f}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("unit", type=Path, help="a fifo-probe unit directory (plan.json, report.json)")
    ap.add_argument("--supply", type=float, default=None, help="the point's supply (default: the plan's)")
    args = ap.parse_args(argv)
    plan = json.loads((args.unit / "plan.json").read_text())
    report = json.loads((args.unit / "report.json").read_text())
    supply = args.supply
    if supply is None:
        supply = plan["corners"]["supply_v"]["Vvdd"][0]
    res = analyse(plan, report, supply_v=supply)
    res["level"] = "mixed-level (analog transistor / digital gate-level), connectivity-only extract (no R/C)"
    (args.unit / "fifo-probe.json").write_text(json.dumps(res, indent=2, sort_keys=True, default=str) + "\n")
    text = render(res)
    (args.unit / "fifo-probe.txt").write_text(text)
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
