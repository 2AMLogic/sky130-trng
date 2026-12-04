#!/usr/bin/env python3
"""Unit tests of ``analysis/fifo-probe.py``, the raw FIFO census probe's
reducer (issue #853).

Standard library only -- no klt, no PDK, no ngspice::

    python3 sim/tests/test_fifo_probe_reduce.py

The reducer reads a ``--set fifo-probe`` unit's report back into the counter's
per-edge steps, the leaf clock's edges and the oracle's verdict. Pinned here on
synthetic measurements:

* the probe's levels decode to 0 / 1 and never round (5 V is UNKNOWN);
* the census words from ``xq_<register>_<bit>_k<k>`` cards, with an absent or
  UNKNOWN bit making the register ``None`` at that cycle and the card
  undecodable -- an absent bit must not read as 0;
* the clock cards: a clean leaf (rise ~ +1.37 ns, fall ~ +51 ns, next rise ~
  +101 ns) has no glitch, a fall within 10 ns of the edge has;
* the model's own counter after every edge on the program's bit budget:
  1 .. 31 at cycles 5 .. 35, pushed at 36, popped at 38 -- the numbers
  ``records/20261130-195809-ba5306bb.md`` reads off the #843 probe -- and the
  snapshot replay equals ``program.model_replay`` row for row;
* ``analyse()`` over a synthetic report whose census IS the model's: pushed
  at 36, no irregular step; and over one whose counter steps by two at cycle
  20 with the leaf glitching there: the double step and the glitch are named,
  and ``first_cycle_off_model`` is 20.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "sim" / "bin"))
from loadmod import load_module  # noqa: E402

SCRIPT = REPO / "sim" / "post-layout-whole-block" / "analysis" / "fifo-probe.py"
FP = load_module("fifo_probe_reduce", SCRIPT)
P = FP.P
SUPPLY = 1.98


def _meas_from_model(measured: dict, bits: list[int], valid: list[int]) -> dict:
    """The grid deck's own cards, filled from the model's replay of ``bits``."""
    rows = P.model_replay(bits, captured_valid=valid)
    n = len(rows)
    for k in range(n):
        m = rows[k]["model"]
        for sig in ("out_valid", "alarm", "gated", "startup_done"):
            measured[f"{sig}_k{k}"] = SUPPLY if m[sig] else 0.0
        for b in range(32):
            measured[f"odata_k{k}_b{b}"] = SUPPLY if (m["out_data"] >> b) & 1 else 0.0
            if k + 1 < n:
                measured[f"rdata_k{k}_b{b}"] = SUPPLY if (rows[k + 1]["model"]["bus_rdata"] >> b) & 1 else 0.0
    return measured


def _census_cards(measured: dict, trace: list[dict], glitch_cycles=(), double_at=()) -> dict:
    """``xq_*`` cards from a model trace (state after edge k), optionally
    stepping the counter by two at the given cycles and glitching the leaf."""
    counts = [t["raw_count"] for t in trace]
    for k in double_at:
        # what a double-clocked counter does: one extra count at k, carried
        # forward until the word is pushed one cycle early
        for j in range(k, len(counts)):
            if counts[j] == 0 and j > k:
                break
            counts[j] += 1
            if counts[j] == 32:
                counts[j] = 0
    for k, t in enumerate(trace):
        for reg, w in (("raw_count", 6), ("raw_level", 3), ("ctrl", 3), ("raw_sr", 32)):
            val = counts[k] if reg == "raw_count" else t[reg]
            for b in range(w):
                measured[f"xq_{reg}_{b}__k{k}"] = 1.0 if (val >> b) & 1 else 0.0
        e = P.t_edge_ns(k)
        measured[f"clk_rise1_k{k}"] = (e + 1.37) * 1e-9
        if k + 1 < len(trace):
            measured[f"clk_fall1_k{k}"] = (e + (1.5 if k in glitch_cycles else 51.2)) * 1e-9
            measured[f"clk_rise2_k{k}"] = (e + (1.6 if k in glitch_cycles else 101.37)) * 1e-9
    return measured


def _plan(census="fifo"):
    return {"name": "fifo-probe-fifo-ff-m40C-1.98V", "corners": {"supply_v": {"Vvdd": [SUPPLY]}},
            "fifo_probe": {"census": census, "clock_leaf": "dn_clknet_leaf_52_clk",
                           "census_flop_outputs": []}}


def _report(measured: dict) -> dict:
    return {"corners": [{"status": "pass", "engine_exit_code": 0, "runtime_s": 470.0,
                         "measurements": [{"name": n, "value": v} for n, v in measured.items()]}]}


def _bits() -> tuple[list[int], list[int]]:
    """75 bits -- the sampler strobes every cycle -- from the program's
    standalone pattern, repeated."""
    pat = P.RAW_BIT_PATTERN
    return [int(pat[k % len(pat)]) for k in range(75)], [1] * 75


class TestDecode(unittest.TestCase):
    def test_levels(self):
        self.assertEqual(FP.decode_level(0.0), 0)
        self.assertEqual(FP.decode_level(0.04), 0)
        self.assertEqual(FP.decode_level(1.0), 1)
        self.assertEqual(FP.decode_level(0.96), 1)
        self.assertIsNone(FP.decode_level(FP.X_V))        # UNKNOWN
        self.assertIsNone(FP.decode_level(0.6))           # off both rails
        self.assertIsNone(FP.decode_level(None))

    def test_census_words(self):
        meas = {"xq_raw_count_0__k5": 1.0, "xq_raw_count_1__k5": 1.0, "xq_raw_count_2__k5": 0.0,
                "xq_raw_count_3__k5": 1.0, "xq_raw_count_4__k5": 0.0, "xq_raw_count_5__k5": 0.0,
                "xq_raw_level_0__k5": 1.0, "xq_raw_level_1__k5": 0.0, "xq_raw_level_2__k5": 0.0,
                "xq_ctrl_0__k5": 1.0, "xq_ctrl_1__k5": 0.0, "xq_ctrl_2__k5": 0.0}
        for b in range(32):
            meas[f"xq_raw_sr_{b}__k5"] = 1.0 if b in (0, 31) else 0.0
        c = FP.census_from_measurements(meas, 8)
        self.assertEqual(c["per_cycle"][5], {"raw_count": 0b1011, "raw_level": 1, "ctrl": 1,
                                             "raw_sr": 0x80000001})
        # cycles with no card at all read None for every register
        self.assertEqual(c["per_cycle"][4], {"raw_count": None, "raw_level": None, "ctrl": None, "raw_sr": None})
        self.assertEqual(c["undecodable"], [])

    def test_absent_or_unknown_bit_is_not_zero(self):
        meas = {"xq_raw_count_0__k5": 1.0, "xq_raw_count_1__k5": 5.0}   # bit 1 UNKNOWN, bits 2-5 absent
        c = FP.census_from_measurements(meas, 8)
        self.assertIsNone(c["per_cycle"][5]["raw_count"])
        self.assertEqual(c["undecodable"], [{"measurement": "xq_raw_count_1__k5", "value": 5.0}])
        meas = {"xq_raw_count_0__k5": 1.0}
        self.assertIsNone(FP.census_from_measurements(meas, 8)["per_cycle"][5]["raw_count"])

    def test_clock_cards(self):
        meas = {}
        for k in range(4):
            e = P.t_edge_ns(k)
            meas[f"clk_rise1_k{k}"] = (e + 1.372) * 1e-9
            if k < 3:
                meas[f"clk_fall1_k{k}"] = (e + (1.48 if k == 2 else 51.17)) * 1e-9
                meas[f"clk_rise2_k{k}"] = (e + (1.6 if k == 2 else 101.372)) * 1e-9
        c = FP.clock_from_measurements(meas, 4, P.t_edge_ns)
        self.assertEqual(c["glitch_cycles"], [2])
        self.assertAlmostEqual(c["per_cycle"][0]["rise1"], 1.372, places=6)
        self.assertAlmostEqual(c["per_cycle"][0]["fall1"], 51.17, places=6)
        self.assertFalse(c["per_cycle"][3]["glitch"])    # no fall card: not a glitch, not clean either
        self.assertIsNone(c["per_cycle"][3]["fall1"])
        self.assertEqual(c["cards_missing"], 0)
        self.assertAlmostEqual(c["rise1_min_ns"], 1.372, places=6)


    def test_edge_times(self):
        meas = {"xq_raw_count_0__rise_k5": (P.t_edge_ns(5) + 1.589) * 1e-9,
                "xq_raw_count_1__fall_k5": None,               # quiet: not_reached
                "xq_raw_count_1__fall_k7": (P.t_edge_ns(7) + 2.05) * 1e-9,
                "xq_raw_count_0__rise_k7": (P.t_edge_ns(7) + 1.59) * 1e-9}
        e = FP.edge_times_from_measurements(meas, 8, P.t_edge_ns)
        self.assertEqual(set(e["per_cycle"][5]), {"raw_count_0_", "raw_count_1_"})
        self.assertAlmostEqual(e["per_cycle"][5]["raw_count_0_"]["rise"], 1.589, places=9)
        self.assertIsNone(e["per_cycle"][5]["raw_count_0_"]["fall"])     # quiet that cycle
        self.assertEqual(e["per_cycle"][5]["raw_count_1_"], {"rise": None, "fall": None})
        self.assertAlmostEqual(e["per_cycle"][7]["raw_count_1_"]["fall"], 2.05, places=9)
        steps = FP.bit_steps(e, 8)
        self.assertEqual([(s["cycle"], s["bit"], s["sense"], round(s["after_ns"], 3)) for s in steps],
                         [(5, "raw_count_0", "rise", 1.589), (7, "raw_count_0", "rise", 1.59),
                          (7, "raw_count_1", "fall", 2.05)])
        self.assertEqual(FP.edge_times_from_measurements({}, 8, P.t_edge_ns)["cards"], 0)

    def test_edge_time_cards_are_not_census_readings(self):
        # a --edge-times run puts xq_<bit>_<rise|fall>_k<k> cards beside the
        # census cards, and _CENSUS_RE matches both: a reached edge (~1e-6 s,
        # within LEVEL_TOL_V of 0 V) must not decode as a 0 into the census,
        # and a quiet bit (not_reached -> None) must not be an undecodable
        # census reading drowning a real UNKNOWN (5 V) alert
        meas = {"xq_raw_count_0__k5": 1.0, "xq_raw_count_1__k5": 0.0, "xq_raw_count_2__k5": 0.0,
                "xq_raw_count_3__k5": 0.0, "xq_raw_count_4__k5": 0.0, "xq_raw_count_5__k5": 0.0,
                "xq_raw_count_0__rise_k5": (P.t_edge_ns(5) + 1.589) * 1e-9,
                "xq_raw_count_1__fall_k5": None,
                "xq_raw_count_1__k6": 5.0,                   # a real UNKNOWN beside an edge card
                "xq_raw_count_0__rise_k6": (P.t_edge_ns(6) + 1.0) * 1e-9}
        c = FP.census_from_measurements(meas, 8)
        self.assertEqual(c["undecodable"], [{"measurement": "xq_raw_count_1__k6", "value": 5.0}])
        self.assertEqual(c["per_cycle"][5]["raw_count"], 1)
        self.assertIsNone(c["per_cycle"][6]["raw_count"])
        # an edge card alone at a cycle leaves every register absent, as before
        self.assertEqual(c["per_cycle"][4], {"raw_count": None, "raw_level": None, "ctrl": None, "raw_sr": None})
        # and the same cards still read as edge times
        e = FP.edge_times_from_measurements(meas, 8, P.t_edge_ns)
        self.assertAlmostEqual(e["per_cycle"][5]["raw_count_0_"]["rise"], 1.589, places=9)
        self.assertEqual(e["per_cycle"][5]["raw_count_1_"], {"rise": None, "fall": None})
        self.assertAlmostEqual(e["per_cycle"][6]["raw_count_0_"]["rise"], 1.0, places=9)

    def test_bit_steps_are_alphabetical_by_bit_not_by_time(self):
        # the documented order: by bit name within a cycle, rise before fall
        # within a bit -- a bit named later that moved earlier still lists
        # after its alphabetically-earlier sibling; the ns says which moved first
        meas = {"xq_raw_count_1__rise_k5": (P.t_edge_ns(5) + 1.1) * 1e-9,
                "xq_raw_count_0__rise_k5": (P.t_edge_ns(5) + 2.2) * 1e-9,
                "xq_raw_count_0__fall_k5": (P.t_edge_ns(5) + 0.3) * 1e-9}
        steps = FP.bit_steps(FP.edge_times_from_measurements(meas, 8, P.t_edge_ns), 8)
        self.assertEqual([(s["cycle"], s["bit"], s["sense"], round(s["after_ns"], 3)) for s in steps],
                         [(5, "raw_count_0", "rise", 2.2), (5, "raw_count_0", "fall", 0.3),
                          (5, "raw_count_1", "rise", 1.1)])


class TestModel(unittest.TestCase):
    def test_model_counter_after_every_edge(self):
        bits, valid = _bits()
        trace = FP.model_trace(bits, valid)
        self.assertEqual(len(trace), 75)
        self.assertEqual([trace[k]["raw_count"] for k in range(4, 9)], [0, 1, 2, 3, 4])
        self.assertEqual([trace[k]["raw_count"] for k in (34, 35, 36, 37, 38)], [30, 31, 0, 1, 2])
        self.assertEqual([trace[k]["raw_level"] for k in (35, 36, 37, 38)], [0, 1, 1, 0])
        self.assertEqual(trace[0], FP.RESET)
        self.assertEqual(trace[4]["ctrl"] & 1, 1)
        self.assertEqual(trace[3]["ctrl"] & 1, 0)


class TestAnalyse(unittest.TestCase):
    def test_a_census_that_is_the_model(self):
        bits, valid = _bits()
        trace = FP.model_trace(bits, valid)
        meas = {}
        for k in range(75):
            meas[f"raw_valid_k{k}"] = SUPPLY
            meas[f"raw_bit_k{k}"] = SUPPLY if bits[k] else 0.0
        meas = _meas_from_model(meas, bits, valid)
        meas = _census_cards(meas, trace)
        res = FP.analyse(_plan(), _report(meas), supply_v=SUPPLY)
        self.assertEqual(res["count"]["pushed_cycle"], 36)
        self.assertEqual(res["count"]["model_pushed_cycle"], 36)
        self.assertIsNone(res["count"]["first_cycle_off_model"])
        self.assertEqual(res["count"]["irregular_steps"], [])
        self.assertEqual(res["count"]["double_steps"], [])
        self.assertEqual(res["clock"]["glitch_cycles"], [])
        self.assertEqual((res["oracle"]["mismatches"], res["oracle"]["checks"]), (0, res["oracle"]["checks"]))
        # the second word is pushed at 68 with out_ready high: it is visible
        # for that one cycle and taken at 69 (#909 -- it used to vanish on
        # its own push edge, and this expectation said so)
        # cycle 37 coincides with a RAW_DATA read of the selected FIFO: the
        # register owns that word, so the model's stream shows no valid there
        # (#909 register ownership; the pre-fix capture still shows it)
        self.assertEqual(res["oracle"]["out_valid_cycles"], [36, 68])
        self.assertEqual(res["sampler"]["bits"], 75)
        self.assertIn("pushed at cycle 36 (model 36)", FP.render(res))

    def test_a_counter_that_steps_by_two_on_a_glitching_leaf(self):
        bits, valid = _bits()
        trace = FP.model_trace(bits, valid)
        meas = {}
        for k in range(75):
            meas[f"raw_valid_k{k}"] = SUPPLY
            meas[f"raw_bit_k{k}"] = SUPPLY if bits[k] else 0.0
        meas = _meas_from_model(meas, bits, valid)
        meas = _census_cards(meas, trace, glitch_cycles=(20,), double_at=(20,))
        res = FP.analyse(_plan(), _report(meas), supply_v=SUPPLY)
        self.assertEqual(res["count"]["first_cycle_off_model"], 20)
        doubles = res["count"]["double_steps"]
        self.assertEqual([s["cycle"] for s in doubles][:1], [20])       # the step at the glitch
        self.assertEqual((doubles[0]["from"], doubles[0]["to"]), (15, 17))
        self.assertTrue(doubles[0]["clock_glitch"])
        self.assertEqual(res["clock"]["glitch_cycles"], [20])
        # the counter reaches 31 one cycle early and wraps at 35 (the
        # synthetic's raw_level stays the model's, so pushed_cycle is not it)
        self.assertEqual([res["count"]["trace"][k] for k in (34, 35)], [31, 0])
        self.assertEqual([res["count"]["model_trace"][k] for k in (34, 35)], [30, 31])
        self.assertIn(20, [s["cycle"] for s in res["count"]["irregular_steps"]])
        text = FP.render(res)
        self.assertIn("glitch cycles [20]", text)
        self.assertIn("(20, True)", text)

    def test_no_oracle_when_a_sampler_capture_is_undecodable(self):
        bits, valid = _bits()
        trace = FP.model_trace(bits, valid)
        meas = _census_cards({}, trace)
        meas["raw_bit_k7"] = SUPPLY / 2          # Vdd/2: undecodable
        for k in range(75):
            meas[f"raw_valid_k{k}"] = SUPPLY
            meas[f"raw_bit_k{k}"] = meas.get(f"raw_bit_k{k}", 0.0)
        res = FP.analyse(_plan(), _report(meas), supply_v=SUPPLY)
        self.assertNotIn("oracle", res)
        self.assertEqual(res["sampler"]["undecodable"], [{"measurement": "raw_bit_k7", "value": SUPPLY / 2}])
        self.assertIn("oracle not scored", FP.render(res))


if __name__ == "__main__":
    unittest.main()
