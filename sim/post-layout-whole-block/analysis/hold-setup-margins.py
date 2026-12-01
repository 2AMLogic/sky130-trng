#!/usr/bin/env python3
"""Hold / setup margins of one matrix point's gate model, from the model's own
delays (issue #853).

ff / -40 C / 1.98 V is the one UNMET point of the 12-point coupled matrix:
its digital half assembled the first raw word six cycles early on the grid
deck while the same point's probe decks assembled it exactly
(``records/20261130-195809-ba5306bb.md``), and the record left the mechanism
open between two readings -- (a) a sampler-to-register race on
``raw_bit`` / ``raw_valid`` at the boundary, (b) a register-to-register hold
race inside the gate model at the fastest Liberty deck. This script settles
what the model's own delays allow, statically, before any deck is run: it
times the emitted XSPICE netlist the way an STA would, with the one difference
that every number is read back from the ``.model`` cards the generator
emitted (``gate_model_lib.build_gate_model``: one scalar rise / fall pair per
cell, bilinear NLDM at (slew, C_load)) rather than from a separate Liberty
read, so the table cannot disagree with the deck that ran.

What it computes, per matrix point
----------------------------------

* **Clock arrivals.** The rising edge of ``dn_clk`` is the reference (0 ps).
  Every clock-tree net is a chain of single-input ``d_genlut`` buffers and
  inverters behind it, so each leaf clock's arrival is the exact sum of the
  stage delays on its path -- a buffer propagates the rise with ``rise_delay``,
  an inverter turns it into a fall with ``fall_delay`` and flips the sense for
  the next stage. The leaf spread is the max minus the min leaf arrival.
  (Measured on the #823 probe at ff / -40 C / 1.98 V: leaves at
  ``dn_clk`` + 209.7 .. 309.4 ps, which this reproduces to 0.1 ps.)
* **Register-to-register paths.** For every capture flop and every launch
  flop in its D cone, in the STA sign (positive slack meets the check):
  ``hold = a(launch) + clk_delay + min(clk->Q) + min(logic) - a(cap)`` and
  ``setup = a(cap) + Ts - a(launch) - clk_delay - max(clk->Q) - max(logic)``,
  where ``a()`` is the clock arrival and the logic delay is summed over the
  ``d_genlut`` stages of the path (min of rise / fall per stage for hold, max
  for setup; polarity-blind, so conservative). A negative hold margin is a
  capture clock that arrives AFTER the new data has already reached D: the
  flop latches the same-edge value -- the register-to-register hold race of
  reading (b). The sky130_fd_sc_hd Liberty decks carry no setup / hold
  constraint arcs (only ``rising_edge`` and ``clear`` delay arcs), so the
  ``d_dff`` samples D exactly at its edge and the model's own threshold is
  0 ps: there is no hold time to add.
* **Boundary paths.** ``raw_bit`` / ``raw_valid`` come from the sampler, a
  transistor-level flop clocked by the pad clock; its output crosses the
  comparator some tens of ps after the clock does, so the new bit's digital
  event lands ``--sampler-offset-ps`` after ``dn_clk``'s and the capture
  geometry is ``slack = a(cap) - offset - logic``: positive means the new
  bit reaches D before the capture clock (a same-edge capture, what the
  normative model's one-cycle-later convention forbids), negative means after
  it. Reported at both ends of the offset range and for both the shortest and
  the longest cone, so a flop is either racy for certain, racy by lot, or
  safe. The default range is the #823 probe's measured band entries at the
  three UNMET points (``raw_bit`` enters the band 119-187 ps after the edge
  against the clock's 49.5 ps; 70 .. 137 ps after the clock) widened by the
  crossing-detection quantum (``tmax``, 20 ps) on each side. Testbench
  inputs switch 20 ns after the edge and get the setup margin only.

Usage
-----

::

    # from the PDK: build the point's gate model through the generator
    python3 sim/post-layout-whole-block/analysis/hold-setup-margins.py \\
        --point ff:-40:1.98 --libs-ref ~/.ciel/sky130A/libs.ref \\
        --out margins.json --md margins.md
    # from a deck that ran (the fleet bundle's netlist.cir or a gate-model.cir)
    python3 sim/post-layout-whole-block/analysis/hold-setup-margins.py \\
        --model netlist.cir --out margins.json --md margins.md

Pure reading: builds or reads a model, times it, writes JSON and Markdown.
No klt, no PDK (with ``--model``), no simulator, nothing submitted. The
graph timer (``parse_model``, ``clock_arrivals``, ``time_design``) is pure
and is pinned on a synthetic model by ``sim/tests/test_hold_setup_margins.py``.

Level of anything concluded from the table: the gate model's, i.e. **mixed-
level (analog transistor / digital gate-level), connectivity-only extract
(no R/C)** -- a Liberty-deck timing property, not silicon.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BLOCK = HERE.parent
REPO = BLOCK.parents[1]
sys.path.insert(0, str(REPO / "sim" / "bin"))
sys.path.insert(0, str(BLOCK))
from loadmod import load_module  # noqa: E402
import program as P  # noqa: E402
from gate_model_lib import register_of  # noqa: E402  (gate_model_lib)

PS = 1e-12
#: the clock period of every whole-block deck (ns); ``program.TS_NS``
TS_NS = P.TS_NS
#: the raw-FIFO registers of ``digital/rtl/trng_digital.v``, in the order the
#: issue names them: the counter, the shift register, the level, the memory
FIFO_REGISTERS = ("raw_count", "raw_sr", "raw_level", "raw_mem", "raw_ovf",
                  "raw_tap_valid", "ctrl")
#: the sampler's pins at the DR-0017 boundary (``program.boundary_signals``)
SAMPLER_PINS = ("dn_raw_bit", "dn_raw_valid")
#: the #823 probe's measured offsets (ps) of the sampler's ``raw_bit`` band
#: entry behind the clock's at the three UNMET points: 119-187 ps after the
#: edge for the bit, 49.5 ps for the clock (a 100 ps PULSE edge to 1.8 V
#: crossing 0.891 V), i.e. 70 .. 137 ps behind the clock's crossing
#: (``records/20261130-141500-823-x-probe.md``, findings 1-2)
SAMPLER_OFFSET_PS = (70.0, 137.0)
#: the crossing-detection quantum (ps): an adc_bridge output changes at the
#: first solver timepoint at or after its input crosses, and the deck's
#: ``tmax`` is 20 ps, so each of the two crossings carries up to 20 ps of
#: jitter relative to the other (``make-requests.TMAX``)
CROSSING_QUANTUM_PS = 20.0
#: how many worst paths the Markdown lists per table
WORST_N = 25


class MarginError(RuntimeError):
    """Any structural condition the timer refuses (a clock cone through a
    multi-input cell, a combinational loop, a clock net read as data)."""


# --------------------------------------------------------------------------
# The emitted model read back as a timing graph
# --------------------------------------------------------------------------

_A_DFF_RE = re.compile(r"^A(\S+) (\S+) (\S+) (\S+) (\S+) (\S+) (\S+) m(\S+)$")
_A_LUT_RE = re.compile(r"^A(\S+) \[([^\]]*)\] \[(\S+)\] m(\S+)$")
_A_INV_RE = re.compile(r"^A(\S+) (\S+) (\S+) (\S+)$")
_A_BRIDGE_RE = re.compile(r"^A(\S+) \[([^\]]*)\] \[([^\]]*)\] (\S+)$")
_MODEL_RE = re.compile(r"^\.model (\S+) (d_genlut|d_dff|d_inverter)\((.*)$")
_TABLE_RE = re.compile(r'\btable_values="([^"]*)"')
_NUM_RE = r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?"


def _unwrap(text: str) -> list[str]:
    """``+`` continuations joined (the emitter wraps every long card)."""
    lines: list[str] = []
    for ln in text.splitlines():
        if ln.startswith("+") and lines:
            lines[-1] += " " + ln[1:].strip()
        else:
            lines.append(ln)
    return lines


def _scalar(params: str, key: str, where: str) -> float:
    """One delay of a ``.model`` card, in seconds as the emitter writes it
    (``_eng``: ``1.01941e-10``). A SPICE scale suffix (``100p``) is refused:
    the emitter never writes one, and ``float("100p"[:3])`` would silently
    read picoseconds as seconds."""
    # a SPICE scale suffix is a letter run glued to the number ("100p"); the
    # next parameter is separated by whitespace and is not one
    m = re.search(rf"\b{key}=\[?\s*({_NUM_RE})([a-zA-Z]+)?", params)
    if not m:
        raise MarginError(f"{where}: no {key}= in the model card")
    if m.group(2):
        raise MarginError(f"{where}: {key} carries the SPICE suffix {m.group(2)!r}; "
                          "the emitter writes plain seconds")
    return float(m.group(1))


def gate_model_section(text: str) -> str:
    """The gate-model body inside a deck: from the emitter's header comment
    to the end of the observed-output ``dac_b`` model card."""
    lines = text.splitlines()
    try:
        s = next(i for i, ln in enumerate(lines) if ln.startswith("* gate-level model of "))
    except StopIteration as exc:
        raise MarginError("no '* gate-level model of' header: not a gate model or a coupled deck") from exc
    try:
        e = next(i for i, ln in enumerate(lines) if ln.startswith(".model dac_b "))
    except StopIteration as exc:
        raise MarginError("no '.model dac_b' card: the observed-output bridge is missing") from exc
    while e + 1 < len(lines) and lines[e + 1].startswith("+"):
        e += 1
    return "\n".join(lines[s:e + 1]) + "\n"


class TimingGraph:
    """An emitted gate model as a timing graph, every delay in ps.

    ``flops``: instance -> ``{d, clk, q, set, reset, clk_delay, rise, fall}``
    (the ``d_dff``'s ``rise_delay`` / ``fall_delay`` are its CLK->Q delays; the
    generator already folds the async clear / preset arcs into them; ``q`` is
    its first observed output, Q or else QN -- every observed output is in
    ``driver``, so a flop driving both reads as the driver of either).
    ``gates``: instance -> ``{ins, out, rise, fall, table}`` for every
    ``d_genlut`` and every declared polarity ``d_inverter`` (table "10").
    ``driver``: net -> the instance driving it. ``inputs``: every net an
    ``adc_bridge`` drives (the boundary, the sampler's pins, the testbench).
    """

    def __init__(self, text: str):
        self.header = [ln for ln in text.splitlines()
                       if ln.startswith("* Liberty deck:") or ln.startswith("*   sha256")
                       or ln.startswith("* operating point")]
        self.flops: dict[str, dict] = {}
        self.gates: dict[str, dict] = {}
        self.driver: dict[str, str] = {}
        self.inputs: list[str] = []
        self.clock_root = "dn_clk"
        models: dict[str, str] = {}          # model name -> kind
        params: dict[str, str] = {}          # model name -> parameter text
        for ln in _unwrap(text):
            if not ln.startswith(".model "):
                continue
            toks = ln.split(None, 2)
            if len(toks) == 3:
                models[toks[1]] = toks[2].split("(", 1)[0].strip()
                params[toks[1]] = toks[2].split("(", 1)[1].rstrip(")") if "(" in toks[2] else ""
        for card in _unwrap(gate_model_section(text)):
            if not card.startswith("A"):
                continue
            toks = card.split()
            kind = models.get(toks[-1], "")
            inst = toks[0][1:]
            if kind == "adc_bridge":
                m = _A_BRIDGE_RE.match(card)
                if m:
                    self.inputs.extend(m.group(3).split())
                continue
            if kind == "dac_bridge" or not kind:
                continue
            if kind == "d_dff":
                m = _A_DFF_RE.match(card)
                if not m:
                    raise MarginError(f"{inst}: d_dff card does not parse: {card}")
                q = [gname for gname in m.groups()[5:7] if gname != "null"]
                self.flops[inst] = {
                    "d": m.group(2), "clk": m.group(3), "q": q[0] if q else None, "outs": q,
                    "set": m.group(4), "reset": m.group(5),
                    "clk_delay": _scalar(params[toks[-1]], "clk_delay", inst) / PS,
                    "rise": _scalar(params[toks[-1]], "rise_delay", inst) / PS,
                    "fall": _scalar(params[toks[-1]], "fall_delay", inst) / PS}
                for n in q:
                    self.driver[n] = inst
                continue
            if kind == "d_genlut":
                m = _A_LUT_RE.match(card)
                if not m:
                    raise MarginError(f"{inst}: d_genlut card does not parse: {card}")
                t = _TABLE_RE.search(params[toks[-1]])
                if not t:
                    raise MarginError(f"{inst}: d_genlut without table_values")
                self.gates[inst] = {"ins": m.group(2).split(), "out": m.group(3),
                                    "rise": _scalar(params[toks[-1]], "rise_delay", inst) / PS,
                                    "fall": _scalar(params[toks[-1]], "fall_delay", inst) / PS,
                                    "table": t.group(1)}
                self.driver[m.group(3)] = inst
                continue
            if kind == "d_inverter":
                m = _A_INV_RE.match(card)
                if not m:
                    raise MarginError(f"{inst}: d_inverter card does not parse: {card}")
                self.gates[inst] = {"ins": [m.group(2)], "out": m.group(3),
                                    "rise": _scalar(params[toks[-1]], "rise_delay", inst) / PS,
                                    "fall": _scalar(params[toks[-1]], "fall_delay", inst) / PS,
                                    "table": "10"}
                self.driver[m.group(3)] = inst
        if not self.flops or not self.gates:
            raise MarginError(f"not a gate model: {len(self.flops)} flops, {len(self.gates)} gates")
        self.inputs = list(dict.fromkeys(self.inputs))
        for inst, f in self.flops.items():
            if f["q"] is None:
                raise MarginError(f"{inst}: a d_dff with neither Q nor QN observed")

    # -- lookups -----------------------------------------------------------
    def register_of_flop(self, inst: str) -> str:
        """The register a flop belongs to, from whichever of its outputs
        (Q and/or QN) carries the name: a FIFO register's name wins, else the
        first output's."""
        regs = [register_of(n) for n in self.flops[inst]["outs"]]
        return next((r for r in regs if r in FIFO_REGISTERS), regs[0])

    def flop_of(self, net: str) -> str | None:
        d = self.driver.get(net)
        return d if d in self.flops else None

def parse_model(text: str) -> TimingGraph:
    """``TimingGraph`` of an emitted gate model (or of a coupled deck
    containing one)."""
    return TimingGraph(text)


# --------------------------------------------------------------------------
# Clock arrival
# --------------------------------------------------------------------------

def _sense(table: str) -> bool:
    """Does a single-input LUT's output RISE when its input rises?"""
    if len(table) != 2:
        raise MarginError(f"a single-input cell with table {table!r}")
    return int(table[1]) > int(table[0])


def clock_arrivals(g: TimingGraph, root: str = "dn_clk") -> dict[str, float]:
    """Rising-edge arrival (ps) of every net in the clock cone behind
    ``root``, relative to ``root``'s own rising event.

    Only single-input cells may sit in the clock cone: an arrival is only
    meaningful for one input transition at a time, and the tree is buffers
    and inverters. A multi-input cell there is refused.
    """
    readers: dict[str, list[str]] = {}
    for inst, gt in g.gates.items():
        for n in gt["ins"]:
            readers.setdefault(n, []).append(inst)
    arr = {root: 0.0}
    rises = {root: True}
    stack = [root]
    while stack:
        n = stack.pop()
        for inst in readers.get(n, ()):
            gt = g.gates[inst]
            out = gt["out"]
            if len(gt["ins"]) != 1:
                raise MarginError(f"clock cone: {inst} ({out}) has {len(gt['ins'])} inputs")
            out_rises = _sense(gt["table"]) if rises[n] else not _sense(gt["table"])
            if out in arr:
                raise MarginError(f"clock cone reconverges at {out}")
            arr[out] = arr[n] + (gt["rise"] if out_rises else gt["fall"])
            rises[out] = out_rises
            stack.append(out)
    return arr


def _clock_stage_delays(g: TimingGraph, arr: dict[str, float]) -> list[dict]:
    """Per tree depth (root buffer = 1): how many nets, and the arrival
    range -- the structure of the tree at a glance."""
    depth = {g.clock_root: 0}
    readers: dict[str, list[str]] = {}
    for inst, gt in g.gates.items():
        for n in gt["ins"]:
            readers.setdefault(n, []).append(inst)
    stack = [g.clock_root]
    while stack:
        n = stack.pop()
        for inst in readers.get(n, ()):
            out = g.gates[inst]["out"]
            if out in arr and out not in depth:
                depth[out] = depth[n] + 1
                stack.append(out)
    out: list[dict] = []
    for d in sorted(set(depth.values())):
        nets = [n for n, v in depth.items() if v == d]
        out.append({"depth": d, "nets": len(nets),
                    "arrival_min_ps": min(arr[n] for n in nets),
                    "arrival_max_ps": max(arr[n] for n in nets)})
    return out


def clock_tree_leaves(g: TimingGraph, arr: dict[str, float]) -> list[str]:
    """The clock nets that gate a flop (the leaves), sorted by arrival."""
    return sorted({f["clk"] for f in g.flops.values() if f["clk"] in arr},
                  key=lambda n: arr[n])


# --------------------------------------------------------------------------
# Data-cone delays
# --------------------------------------------------------------------------

def fanin_delays(g: TimingGraph, target: str) -> dict[str, tuple[float, float]]:
    """``{source net: (min ps, max ps)}`` over every path from a source to
    ``target``.

    A source is a flop output, an adc_bridge output or a ``dac_bridge`` input
    that nothing drives -- anything the combinational logic does not drive.
    The delay of a stage is its min(rise, fall) for the minimum and its
    max(rise, fall) for the maximum (polarity-blind, so the bounds hold for
    every transition direction). Raises on a combinational loop.
    """
    memo: dict[str, dict[str, tuple[float, float]]] = {}
    visiting: set[str] = set()

    def go(net: str) -> dict[str, tuple[float, float]]:
        if net in memo:
            return memo[net]
        if net in visiting:
            raise MarginError(f"combinational loop through {net}")
        d = g.driver.get(net)
        if d is None or d in g.flops:
            out = {net: (0.0, 0.0)}
        else:
            visiting.add(net)
            gt = g.gates[d]
            acc: dict[str, tuple[float, float]] = {}
            for i in gt["ins"]:
                lo_stage, hi_stage = min(gt["rise"], gt["fall"]), max(gt["rise"], gt["fall"])
                for src, (lo, hi) in go(i).items():
                    cand = (lo + lo_stage, hi + hi_stage)
                    prev = acc.get(src)
                    acc[src] = cand if prev is None else (min(prev[0], cand[0]), max(prev[1], cand[1]))
            visiting.discard(net)
            out = acc
        memo[net] = out
        return out

    return go(target)


# --------------------------------------------------------------------------
# The timing check
# --------------------------------------------------------------------------

def time_design(g: TimingGraph, *, sampler_offset_ps: tuple[float, float],
                quantum_ps: float, ts_ns: float, tb_skew_ns: float,
                sampler_pins=SAMPLER_PINS) -> dict:
    """The whole table: clock tree, register-to-register paths, boundary
    paths, and the per-register summary. All delays in ps unless named."""
    arr = clock_arrivals(g)
    leaves = clock_tree_leaves(g, arr)
    unclocked = sorted(f["clk"] for f in g.flops.values() if f["clk"] not in arr)
    if unclocked:
        raise MarginError(f"flops clocked outside the clock cone: {unclocked[:5]}")
    a_clk = {inst: arr[f["clk"]] + f["clk_delay"] for inst, f in g.flops.items()}
    # every observed output of every flop, Q and QN both -- the same nets
    # fanin_delays stops at (driver in flops), so a cone reading QN finds its launch
    flop_by_q = {n: inst for n, inst in g.driver.items() if inst in g.flops}

    reg_paths: list[dict] = []
    boundary_paths: list[dict] = []
    for cap, cf in sorted(g.flops.items()):
        if cf["d"] in arr:
            raise MarginError(f"{cap}: D is the clock net {cf['d']}")
        cones = fanin_delays(g, cf["d"])
        for src, (lo, hi) in sorted(cones.items()):
            launch = flop_by_q.get(src)
            if launch is not None:
                lf = g.flops[launch]
                base = a_clk[launch]
                # STA sign: the slack by which the EARLIEST new data clears the
                # capture clock (the deck has no hold time to subtract)
                hold = (base + min(lf["rise"], lf["fall"]) + lo) - a_clk[cap]
                setup = a_clk[cap] + ts_ns * 1e3 - (base + max(lf["rise"], lf["fall"]) + hi)
                reg_paths.append({
                    "launch": launch, "launch_q": src, "launch_register": g.register_of_flop(launch),
                    "capture": cap, "capture_register": g.register_of_flop(cap),
                    "capture_clk": cf["clk"],
                    "a_launch_ps": a_clk[launch], "a_capture_ps": a_clk[cap],
                    "clk_to_q_min_ps": min(lf["rise"], lf["fall"]), "clk_to_q_max_ps": max(lf["rise"], lf["fall"]),
                    "logic_min_ps": lo, "logic_max_ps": hi,
                    "hold_margin_ps": hold, "setup_margin_ps": setup})
            else:
                if src == g.clock_root or src in arr:
                    raise MarginError(f"{cap}: its D cone reads the clock net {src} as data")
                early = late = None
                if src in sampler_pins:
                    early, late = sampler_offset_ps[0] - quantum_ps, sampler_offset_ps[1] + quantum_ps
                else:
                    # a testbench input: it switches tb_skew_ns after the edge
                    early = late = tb_skew_ns * 1e3
                # slack > 0: the new value reaches D before the capture clock
                # (same-edge capture); slack < 0: after it
                boundary_paths.append({
                    "source": src, "kind": "sampler" if src in sampler_pins else "input",
                    "capture": cap, "capture_register": g.register_of_flop(cap),
                    "capture_clk": cf["clk"], "a_capture_ps": a_clk[cap],
                    "logic_min_ps": lo, "logic_max_ps": hi,
                    "launch_min_ps": early, "launch_max_ps": late,
                    "slack_min_ps": a_clk[cap] - (late + hi),
                    "slack_max_ps": a_clk[cap] - (early + lo),
                    "setup_margin_ps": a_clk[cap] + ts_ns * 1e3 - (late + hi)})

    def reg_table(paths: list[dict]) -> dict:
        if not paths:
            return {"paths": 0, "min_hold_margin_ps": None, "min_setup_margin_ps": None,
                    "negative_hold": 0}
        return {"paths": len(paths),
                "min_hold_margin_ps": min(p["hold_margin_ps"] for p in paths),
                "min_setup_margin_ps": min(p["setup_margin_ps"] for p in paths),
                "negative_hold": sum(1 for p in paths if p["hold_margin_ps"] < 0)}

    fifo_regs = {r: {"reg_to_reg": reg_table([p for p in reg_paths
                                              if r in (p["launch_register"], p["capture_register"])]),
                     "from_sampler": [p for p in boundary_paths
                                      if p["kind"] == "sampler" and p["capture_register"] == r]}
                 for r in FIFO_REGISTERS}
    clk_to_q = sorted({(round(f["rise"], 3), round(f["fall"], 3)) for f in g.flops.values()})
    sampler = [p for p in boundary_paths if p["kind"] == "sampler"]
    return {
        "clock": {
            "root": g.clock_root,
            "tree_nets": len(arr) - 1,
            "stage_delays_ps": _clock_stage_delays(g, arr),
            "leaf_arrival_min_ps": arr[leaves[0]] if leaves else None,
            "leaf_arrival_max_ps": arr[leaves[-1]] if leaves else None,
            "leaf_spread_ps": (arr[leaves[-1]] - arr[leaves[0]]) if leaves else None,
            "leaves": len(leaves),
            "flops": len(g.flops),
            "flop_clock_arrival_min_ps": min(a_clk.values()),
            "flop_clock_arrival_max_ps": max(a_clk.values()),
            "leaf_arrivals": {n: arr[n] for n in leaves},
        },
        "clk_to_q_ps": {"min": min(min(p) for p in clk_to_q), "max": max(max(p) for p in clk_to_q),
                        "pairs": clk_to_q},
        "reg_to_reg": {"summary": reg_table(reg_paths), "paths": sorted(
            reg_paths, key=lambda p: (p["hold_margin_ps"], -p["setup_margin_ps"]))},
        "boundary": {
            "sampler_offset_ps": {"measured": list(sampler_offset_ps),
                                  "quantum_ps": quantum_ps,
                                  "range": [sampler_offset_ps[0] - quantum_ps, sampler_offset_ps[1] + quantum_ps]},
            "inputs": sorted({p["source"] for p in boundary_paths if p["kind"] == "input"}),
            "sampler_summary": {
                "flops": len({p["capture"] for p in sampler}),
                "same_edge_certain": sorted({p["capture_register"] + ":" + p["capture"] for p in sampler
                                             if p["slack_min_ps"] > 0}),
                "same_edge_by_lot": sorted({p["capture_register"] + ":" + p["capture"] for p in sampler
                                            if p["slack_min_ps"] <= 0 < p["slack_max_ps"]}),
                "safe": sum(1 for p in sampler if p["slack_max_ps"] <= 0),
                "max_slack_ps": max((p["slack_max_ps"] for p in sampler), default=None),
            },
            "sampler_paths": sorted(sampler, key=lambda p: -p["slack_max_ps"]),
            "input_min_setup_margin_ps": min((p["setup_margin_ps"] for p in boundary_paths
                                              if p["kind"] == "input"), default=None),
        },
        "fifo_registers": fifo_regs,
        "params": {"ts_ns": ts_ns, "tb_skew_ns": tb_skew_ns, "sampler_pins": list(sampler_pins)},
    }


# --------------------------------------------------------------------------
# Building / reading the model, rendering, CLI
# --------------------------------------------------------------------------

def build_point_model(libs_ref: Path, proc: str, temp: float, supply: float) -> tuple[str, dict]:
    """The point's gate model through the generator's own emitter
    (``make-requests.point_gate_model``): ``(text, plan fields)``."""
    mr = load_module("make_requests", BLOCK / "make-requests.py")
    deck = mr.point_gate_model(Path(libs_ref), proc, temp, supply)
    return deck.text, deck.fields


def _fmt(x: float | None, nd: int = 1) -> str:
    return "--" if x is None else f"{x:.{nd}f}"


def render_md(res: dict, title: str) -> str:
    c = res["clock"]
    out = [f"# {title}", "",
           "Every delay is the gate model's own, read back from the emitted `.model` cards "
           "(ps, relative to `dn_clk`'s rising event unless named). Level: mixed-level "
           "(analog transistor / digital gate-level), connectivity-only extract (no R/C).",
           "", "## Clock tree", "",
           f"- {c['tree_nets']} nets behind `dn_clk`; {c['leaves']} leaves gating {c['flops']} flops",
           f"- leaf arrival: {_fmt(c['leaf_arrival_min_ps'])} .. {_fmt(c['leaf_arrival_max_ps'])} ps, "
           f"spread **{_fmt(c['leaf_spread_ps'])} ps**",
           f"- flop clk->Q in this deck: {_fmt(res['clk_to_q_ps']['min'])} .. {_fmt(res['clk_to_q_ps']['max'])} ps "
           f"({len(res['clk_to_q_ps']['pairs'])} distinct rise/fall pairs over {c['flops']} flops; the JSON lists them)",
           f"- clock period Ts = {res['params']['ts_ns']:.0f} ns; the sky130_fd_sc_hd decks carry no setup/hold "
           "constraint arcs, so the d_dff samples D exactly at its edge and both thresholds are 0 ps",
           "", "## Register-to-register paths", ""]
    s = res["reg_to_reg"]["summary"]
    out += [f"- {s['paths']} launch/capture pairs; min hold margin **{_fmt(s['min_hold_margin_ps'])} ps**, "
            f"min setup margin {_fmt(s['min_setup_margin_ps'])} ps; **{s['negative_hold']} negative hold margins**",
           "", "### Raw FIFO first", "",
           "| register | paths | min hold margin ps | min setup margin ps | negative hold |",
           "|---|---:|---:|---:|---:|"]
    for r, v in res["fifo_registers"].items():
        t = v["reg_to_reg"]
        out.append(f"| `{r}` | {t['paths']} | {_fmt(t['min_hold_margin_ps'])} | "
                   f"{_fmt(t['min_setup_margin_ps'])} | {t['negative_hold']} |")
    out += ["", f"### The {WORST_N} tightest hold margins (any register)", "",
            "| launch | capture | a(launch) ps | a(capture) ps | clk->Q min ps | logic min ps | hold margin ps | setup margin ps |",
            "|---|---|---:|---:|---:|---:|---:|---:|"]
    for p in res["reg_to_reg"]["paths"][:WORST_N]:
        out.append(f"| `{p['launch']}` ({p['launch_register']}) | `{p['capture']}` ({p['capture_register']}) | "
                   f"{_fmt(p['a_launch_ps'])} | {_fmt(p['a_capture_ps'])} | {_fmt(p['clk_to_q_min_ps'])} | "
                   f"{_fmt(p['logic_min_ps'])} | **{_fmt(p['hold_margin_ps'])}** | {_fmt(p['setup_margin_ps'])} |")
    b = res["boundary"]
    out += ["", "## Boundary paths: the sampler's pins to the flops", "",
            f"`raw_bit` / `raw_valid` land {b['sampler_offset_ps']['range'][0]:.0f} .. "
            f"{b['sampler_offset_ps']['range'][1]:.0f} ps after `dn_clk` (measured "
            f"{b['sampler_offset_ps']['measured'][0]:.0f} .. {b['sampler_offset_ps']['measured'][1]:.0f} ps, "
            f"widened by the {b['sampler_offset_ps']['quantum_ps']:.0f} ps crossing quantum). "
            "`slack = a(capture) - offset - logic`: **positive** = the new bit reaches D before the "
            "capture clock (a same-edge capture); negative = after it.",
            "",
            f"- sampler-cone flops: {b['sampler_summary']['flops']}; same-edge capture certain at "
            f"{len(b['sampler_summary']['same_edge_certain'])}, by lot at "
            f"{len(b['sampler_summary']['same_edge_by_lot'])}, safe {b['sampler_summary']['safe']}; "
            f"largest slack {_fmt(b['sampler_summary']['max_slack_ps'])} ps",
            f"- testbench inputs ({', '.join(b['inputs'])}): min setup margin "
            f"{_fmt(b['input_min_setup_margin_ps'], 0)} ps; no hold exposure (they switch "
            f"{res['params']['tb_skew_ns']:.0f} ns after the edge)",
            "", "### Raw FIFO first", "",
            "| source | capture | a(capture) ps | logic min .. max ps | slack min ps (late launch, long cone) | slack max ps (early launch, short cone) |",
            "|---|---|---:|---:|---:|---:|"]
    for r, v in res["fifo_registers"].items():
        for p in sorted(v["from_sampler"], key=lambda p: -p["slack_max_ps"]):
            out.append(f"| `{p['source']}` | `{p['capture']}` ({p['capture_register']}) | {_fmt(p['a_capture_ps'])} | "
                       f"{_fmt(p['logic_min_ps'])} .. {_fmt(p['logic_max_ps'])} | **{_fmt(p['slack_min_ps'])}** | "
                       f"**{_fmt(p['slack_max_ps'])}** |")
    out += ["", f"### The {WORST_N} most exposed sampler-cone flops (any register)", "",
            "| source | capture | a(capture) ps | logic min .. max ps | slack min ps | slack max ps |",
            "|---|---|---:|---:|---:|---:|"]
    for p in res["boundary"]["sampler_paths"][:WORST_N]:
        out.append(f"| `{p['source']}` | `{p['capture']}` ({p['capture_register']}) | {_fmt(p['a_capture_ps'])} | "
                   f"{_fmt(p['logic_min_ps'])} .. {_fmt(p['logic_max_ps'])} | {_fmt(p['slack_min_ps'])} | "
                   f"**{_fmt(p['slack_max_ps'])}** |")
    return "\n".join(out) + "\n"


def _parse_point(spec: str) -> tuple[str, float, float]:
    m = re.match(r"^(tt|ss|ff):(-?\d+(?:\.\d+)?):(\d+(?:\.\d+)?)$", spec.strip())
    if not m:
        raise ValueError(f"--point {spec!r} is not PROC:TEMP_C:VDD (e.g. ff:-40:1.98)")
    return m.group(1), float(m.group(2)), float(m.group(3))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--point", metavar="PROC:TEMP_C:VDD", help="build the point's model from the PDK")
    ap.add_argument("--libs-ref", default=None, metavar="DIR",
                    help="a sky130A libs.ref directory (default: what `klt pdk find` resolves)")
    ap.add_argument("--model", type=Path, help="read an emitted gate model or a coupled deck instead")
    ap.add_argument("--sampler-offset-ps", type=float, nargs=2, default=list(SAMPLER_OFFSET_PS),
                    metavar=("MIN", "MAX"), help="raw_bit's crossing behind the clock's (default: the #823 probe's)")
    ap.add_argument("--crossing-quantum-ps", type=float, default=CROSSING_QUANTUM_PS,
                    help="the crossing-detection quantum, the deck's tmax (default 20)")
    ap.add_argument("--out", type=Path, required=True, help="JSON table")
    ap.add_argument("--md", type=Path, default=None, help="Markdown table")
    args = ap.parse_args(argv)
    if args.point and args.model:
        ap.error("--point and --model are alternatives")
    if not args.point and not args.model:
        ap.error("one of --point or --model")
    if args.model:
        text = args.model.read_text()
        g = parse_model(text)
        hdr = {ln.lstrip("* ").split(":")[0].strip(): ln.split(":", 1)[1].strip()
               for ln in g.header if ":" in ln}
        ident = {"source": str(args.model), "liberty_deck": hdr.get("Liberty deck"),
                 "liberty_sha256": next((ln.split()[-1] for ln in g.header if "sha256" in ln), None),
                 "operating_point": hdr.get("operating point")}
        title = f"Hold / setup margins -- {args.model.name}"
    else:
        try:
            proc, temp, supply = _parse_point(args.point)
        except ValueError as exc:
            ap.error(str(exc))
        if args.libs_ref is not None:
            libs_ref = Path(args.libs_ref).expanduser().resolve()
        else:
            mr = load_module("make_requests", BLOCK / "make-requests.py")
            libs_ref = mr.resolve_libs_ref(None)
            if libs_ref is None:
                ap.error("--point needs the PDK's Liberty decks: pass --libs-ref or run where `klt pdk find` resolves")
        text, fields = build_point_model(libs_ref, proc, temp, supply)
        g = parse_model(text)
        ident = {"source": "built by make-requests.point_gate_model", "point": args.point,
                 "liberty_deck": fields["liberty_deck"], "liberty_sha256": fields["liberty_sha256"],
                 "gate_model_sha256": fields["gate_model_sha256"],
                 "routed_netlist_sha256": fields["routed_netlist_sha256"]}
        title = f"Hold / setup margins -- {proc} / {temp:.0f} C / {supply:.2f} V ({Path(fields['liberty_deck']).name})"
    try:
        res = time_design(g, sampler_offset_ps=tuple(args.sampler_offset_ps),
                          quantum_ps=args.crossing_quantum_ps, ts_ns=TS_NS, tb_skew_ns=P.SKEW_NS)
    except MarginError as exc:
        print(f"hold-setup-margins: {exc}", file=sys.stderr)
        return 2
    res["identity"] = ident
    res["level"] = "mixed-level (analog transistor / digital gate-level), connectivity-only extract (no R/C)"
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(res, indent=2, sort_keys=True) + "\n")
    md = render_md(res, title)
    if args.md:
        args.md.parent.mkdir(parents=True, exist_ok=True)
        args.md.write_text(md)
    s = res["reg_to_reg"]["summary"]
    b = res["boundary"]["sampler_summary"]
    print(f"clock: {res['clock']['leaves']} leaves at {_fmt(res['clock']['leaf_arrival_min_ps'])} .. "
          f"{_fmt(res['clock']['leaf_arrival_max_ps'])} ps (spread {_fmt(res['clock']['leaf_spread_ps'])} ps); "
          f"clk->Q {_fmt(res['clk_to_q_ps']['min'])} .. {_fmt(res['clk_to_q_ps']['max'])} ps")
    print(f"register-to-register: {s['paths']} paths, min hold margin {_fmt(s['min_hold_margin_ps'])} ps "
          f"({s['negative_hold']} negative), min setup margin {_fmt(s['min_setup_margin_ps'])} ps")
    print(f"sampler cone: {b['flops']} flops, same-edge capture certain at {len(b['same_edge_certain'])}, "
          f"by lot at {len(b['same_edge_by_lot'])}, safe {b['safe']}")
    print(f"wrote {args.out}" + (f", {args.md}" if args.md else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
