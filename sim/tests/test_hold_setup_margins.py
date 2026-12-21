#!/usr/bin/env python3
"""Unit tests of ``analysis/hold-setup-margins.py``'s graph timer (issue #853).

Standard library only -- no klt, no PDK, no ngspice::

    python3 sim/tests/test_hold_setup_margins.py

The timer reads an emitted XSPICE gate model back as a timing graph and
computes, from the ``.model`` cards alone, the clock tree's leaf arrivals,
every register-to-register hold / setup margin and every sampler-pin-to-flop
slack. Those are the numbers the ff / -40 C / 1.98 V record concludes from,
so they are pinned here on a synthetic model whose every delay is chosen by
hand and whose margins are worked out in this file:

* the clock arrivals through a buffer (rise -> rise), through an inverter
  pair (rise -> fall -> rise) and the leaf spread between them;
* one launch / capture pair across two leaves with a known inverter between
  them: hold = a(launch) + clk_delay + min(clk->Q) + min(logic) - a(cap) in
  the STA sign, the control being that a capture clock 100 ps late is NOT a
  hold race when clk->Q is 200 ps (the finding of the real table, on a model
  small enough to see it on), and that it IS one once the capture clock is
  more than clk->Q + logic late;
* a sampler-pin capture: racy by lot when the slack range straddles 0, and
  the two ends of the range with the crossing quantum;
* a testbench input's setup margin against the 20 ns skew;
* the three refusals: a multi-input cell in the clock cone, a clock net read
  as data, a combinational loop;
* ``gate_model_section`` stops at the observed-output bridge, so probe cards
  appended after it (the X probe's) are not timed;
* the CLI over a synthetic model file: JSON and Markdown written, exit 0; a
  refusal exits 2 and writes nothing.
"""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
BLOCK = REPO / "sim" / "post-layout-whole-block"
sys.path.insert(0, str(REPO / "sim" / "bin"))
sys.path.insert(0, str(BLOCK))
from loadmod import load_module  # noqa: E402
import pvt_deck_map as PVT  # noqa: E402

SCRIPT = BLOCK / "analysis" / "hold-setup-margins.py"
HSM = load_module("hold_setup_margins", SCRIPT)

#: the synthetic model's delays (ps), named so the expected margins below
#: read as the formulas in the script's docstring
ROOT_BUF_RISE, ROOT_BUF_FALL = 100, 120
LEAF_A_RISE, LEAF_A_FALL = 50, 60
INV_RISE, INV_FALL = 70, 80
CLK_DELAY = 1
F1_CLKQ_RISE, F1_CLKQ_FALL = 200, 220
INV1_RISE, INV1_FALL = 40, 30
RB_BUF = 60
TS_PS = 100_000


def _model(extra: str = "", dac_cont: bool = False, after: str = "") -> str:
    """The synthetic model. ``extra`` goes among the cells (before the
    observed-output bridge); ``after`` is appended past that bridge, where
    ``XProbe.cards()`` puts the probe's cards."""
    dac = (".model dac_b dac_bridge(out_low=0 out_high=1.98 out_undef=0.99 "
           "t_rise=1e-10\n+ t_fall=1e-10)") if dac_cont else \
          ".model dac_b dac_bridge(out_low=0 out_high=1.98 out_undef=0.99 t_rise=1e-10 t_fall=1e-10)"
    return "\n".join([
        "* gate-level model of tiny -- DR-0017 option (b), digital half",
        "* Liberty deck: /x/sky130_fd_sc_hd__ff_n40C_1v95.lib",
        "*   sha256 abc123",
        "* operating point: slew 0.1 ns, port load 0.0 pF, supply 1.98 V",
        "",
        "Aadc_boundary [clk rst_n] [dn_clk dn_rst_n] adc_b",
        "Aadc_raw [raw_bit raw_valid] [dn_raw_bit dn_raw_valid] adc_b",
        "Aadc_tb [bus_we] [dn_bus_we] adc_b",
        ".model adc_b adc_bridge(in_low=0.99 in_high=0.99)",
        "",
        "Aclkbuf_0 [dn_clk] [dn_clknet_0] mclkbuf_0",
        ".model mclkbuf_0 d_genlut(table_values=\"01\" rise_delay=[1e-10] fall_delay=[1.2e-10] input_load=[0])",
        "Aclkbuf_A [dn_clknet_0] [dn_leaf_A] mclkbuf_A",
        ".model mclkbuf_A d_genlut(table_values=\"01\" rise_delay=[5e-11] fall_delay=[6e-11] input_load=[0])",
        "Aclkinv_B1 [dn_clknet_0] [dn_n_B] mclkinv_B1",
        ".model mclkinv_B1 d_genlut(table_values=\"10\" rise_delay=[7e-11] fall_delay=[8e-11] input_load=[0])",
        "Aclkinv_B2 [dn_n_B] [dn_leaf_B] mclkinv_B2",
        ".model mclkinv_B2 d_genlut(table_values=\"10\" rise_delay=[7e-11] fall_delay=[8e-11] input_load=[0])",
        "",
        "Apol0 dn_rst_n dn_pol0_rst_n pol_inv",
        ".model pol_inv d_inverter(rise_delay=1e-12 fall_delay=1e-12 input_load=0)",
        "",
        "Abuf_we [dn_bus_we] [we_buf] mbuf_we",
        ".model mbuf_we d_genlut(table_values=\"01\" rise_delay=[5e-11] fall_delay=[5e-11] input_load=[0])",
        "AF1 we_buf dn_leaf_A null dn_pol0_rst_n q1 null mF1",
        ".model mF1 d_dff(rise_delay=2e-10 fall_delay=2.2e-10 clk_delay=1e-12 set_delay=1p",
        "+ reset_delay=1e-12 ic=0)",
        "Ainv1 [q1] [nq1] minv1",
        ".model minv1 d_genlut(table_values=\"10\" rise_delay=[4e-11] fall_delay=[3e-11] input_load=[0])",
        "AF2 nq1 dn_leaf_B null dn_pol0_rst_n q2 null mF2",
        ".model mF2 d_dff(rise_delay=2.1e-10 fall_delay=2.3e-10 clk_delay=1e-12 set_delay=1e-12 reset_delay=1e-12 ic=0)",
        "",
        "Abuf_rb [dn_raw_bit] [rb_buf] mbuf_rb",
        ".model mbuf_rb d_genlut(table_values=\"01\" rise_delay=[6e-11] fall_delay=[6e-11] input_load=[0])",
        "AF3 rb_buf dn_leaf_A null dn_pol0_rst_n q3 null mF3",
        ".model mF3 d_dff(rise_delay=2e-10 fall_delay=2.2e-10 clk_delay=1e-12 set_delay=1e-12 reset_delay=1e-12 ic=0)",
        "",
        "AF4 dn_bus_we dn_leaf_B null dn_pol0_rst_n q4 null mF4",
        ".model mF4 d_dff(rise_delay=2.1e-10 fall_delay=2.3e-10 clk_delay=1e-12 set_delay=1e-12 reset_delay=1e-12 ic=0)",
        "",
        extra,
        "Adac_obs [q2 q3 q4] [out_valid out_data out_x] dac_b",
        dac,
        after,
        "",
    ])


def _time(text: str, **kw) -> dict:
    g = HSM.parse_model(text)
    params = dict(sampler_offset_ps=(70.0, 137.0), quantum_ps=20.0, ts_ns=100.0, tb_skew_ns=20.0)
    params.update(kw)
    return HSM.time_design(g, **params)


class TestParse(unittest.TestCase):
    def test_graph_counts_and_delays_in_ps(self):
        g = HSM.parse_model(_model())
        self.assertEqual(sorted(g.flops), ["F1", "F2", "F3", "F4"])
        self.assertEqual(len(g.gates), 4 + 1 + 1 + 1 + 1)   # 4 clock + pol_inv + inv1 + buf_rb + buf_we
        self.assertEqual(g.driver["dn_leaf_A"], "clkbuf_A")
        self.assertEqual(g.driver["dn_pol0_rst_n"], "pol0")
        self.assertEqual(sorted(g.inputs), ["dn_bus_we", "dn_clk", "dn_raw_bit", "dn_raw_valid", "dn_rst_n"])
        self.assertEqual(g.flops["F1"]["clk_delay"], 1.0)
        self.assertEqual(g.flops["F1"]["rise"], 200.0)
        self.assertEqual(g.gates["clkinv_B1"]["fall"], 80.0)
        self.assertEqual(g.gates["pol0"]["table"], "10")
        self.assertEqual(g.gates["pol0"]["rise"], 1.0)
        # the observed-output dac_bridge is not an input
        self.assertNotIn("out_valid", g.inputs)

    def test_wrapped_cards_are_joined(self):
        g = HSM.parse_model(_model(dac_cont=True))
        self.assertEqual(len(g.flops), 4)

    def test_not_a_model_refuses(self):
        with self.assertRaises(HSM.MarginError):
            HSM.parse_model("V1 1 0\n.model adc_b adc_bridge(in_low=1 in_high=1)\n")

    def test_register_name(self):
        self.assertEqual(HSM.register_of("dn_raw_count_5_"), "raw_count")
        self.assertEqual(HSM.register_of("dn_raw_sr_31_"), "raw_sr")
        self.assertEqual(HSM.register_of("dn_raw_mem_0__30_"), "raw_mem")
        self.assertEqual(HSM.register_of("dn_bus_rdata_r_0_"), "bus_rdata_r")
        # an internal net keeps its name rather than vanishing
        self.assertEqual(HSM.register_of("dn__0015__0_"), "_0015__0_")


class TestClock(unittest.TestCase):
    def test_arrivals_follow_the_transition_sense(self):
        g = HSM.parse_model(_model())
        arr = HSM.clock_arrivals(g)
        self.assertEqual(arr["dn_clk"], 0.0)
        self.assertEqual(arr["dn_clknet_0"], ROOT_BUF_RISE)          # buffer: rise -> rise
        self.assertEqual(arr["dn_leaf_A"], ROOT_BUF_RISE + LEAF_A_RISE)
        # inverter 1 turns the rise into a fall (fall_delay), inverter 2 back into a rise
        self.assertEqual(arr["dn_n_B"], ROOT_BUF_RISE + INV_FALL)
        self.assertEqual(arr["dn_leaf_B"], ROOT_BUF_RISE + INV_FALL + INV_RISE)
        self.assertEqual(len(arr), 5)

    def test_leaves_and_stage_structure(self):
        res = _time(_model())
        c = res["clock"]
        self.assertEqual(c["leaves"], 2)
        self.assertEqual(c["leaf_arrival_min_ps"], 150.0)
        self.assertEqual(c["leaf_arrival_max_ps"], 250.0)
        self.assertEqual(c["leaf_spread_ps"], 100.0)
        self.assertEqual(c["tree_nets"], 4)
        self.assertEqual(c["flops"], 4)
        self.assertEqual(c["flop_clock_arrival_min_ps"], 151.0)   # leaf + the 1 ps clk_delay
        self.assertEqual(c["flop_clock_arrival_max_ps"], 251.0)
        stages = c["stage_delays_ps"]
        self.assertEqual([s["depth"] for s in stages], [0, 1, 2, 3])
        self.assertEqual([s["nets"] for s in stages], [1, 1, 2, 1])
        self.assertEqual(stages[3]["arrival_min_ps"], 250.0)

    def test_multi_input_cell_in_the_clock_cone_refuses(self):
        extra = ("Aclkbad [dn_clknet_0 dn_rst_n] [dn_leaf_X] mclkbad\n"
                 ".model mclkbad d_genlut(table_values=\"0001\" rise_delay=[1e-11] fall_delay=[1e-11] input_load=[0 0])\n"
                 "AF9 dq1 dn_leaf_X null dn_pol0_rst_n q9 null mF9\n"
                 ".model mF9 d_dff(rise_delay=1e-12 fall_delay=1e-12 clk_delay=1e-12 set_delay=1e-12 reset_delay=1e-12 ic=0)")
        with self.assertRaisesRegex(HSM.MarginError, "clock cone"):
            _time(_model(extra))

    def test_flop_clocked_outside_the_tree_refuses(self):
        extra = ("AF9 dq1 dn_nowhere null dn_pol0_rst_n q9 null mF9\n"
                 ".model mF9 d_dff(rise_delay=1e-12 fall_delay=1e-12 clk_delay=1e-12 set_delay=1e-12 reset_delay=1e-12 ic=0)")
        with self.assertRaisesRegex(HSM.MarginError, "outside the clock cone"):
            _time(_model(extra))


class TestRegToReg(unittest.TestCase):
    def test_one_launch_capture_pair_by_hand(self):
        res = _time(_model())
        paths = {(p["launch"], p["capture"]): p for p in res["reg_to_reg"]["paths"]}
        self.assertEqual(set(paths), {("F1", "F2")})
        p = paths[("F1", "F2")]
        self.assertEqual(p["launch_register"], "q1")
        self.assertEqual(p["a_launch_ps"], 151.0)
        self.assertEqual(p["a_capture_ps"], 251.0)
        self.assertEqual(p["clk_to_q_min_ps"], 200.0)
        self.assertEqual(p["clk_to_q_max_ps"], 220.0)
        self.assertEqual(p["logic_min_ps"], 30.0)      # min(40, 30)
        self.assertEqual(p["logic_max_ps"], 40.0)
        # hold = 151 + 200 + 30 - 251 = +130: the capture clock is 100 ps late but
        # clk->Q alone is 200 ps, so the new Q clears the capture edge by 130 ps
        self.assertEqual(p["hold_margin_ps"], 130.0)
        self.assertEqual(p["setup_margin_ps"], 251.0 + TS_PS - (151.0 + 220.0 + 40.0))
        s = res["reg_to_reg"]["summary"]
        self.assertEqual((s["paths"], s["negative_hold"], s["min_hold_margin_ps"]), (1, 0, 130.0))

    def test_a_capture_clock_later_than_clk_to_q_is_a_hold_race(self):
        # make the leaf-B pair of inverters slow (150 ps each): a(F2) = 100 + 150 + 150 + 1
        # = 401, hold = 151 + 200 + 30 - 401 = -20 -> the same-edge value is latched
        text = _model().replace("rise_delay=[7e-11] fall_delay=[8e-11]", "rise_delay=[1.5e-10] fall_delay=[1.5e-10]")
        res = _time(text)
        p = res["reg_to_reg"]["paths"][0]
        self.assertEqual(p["hold_margin_ps"], -20.0)
        self.assertEqual(res["reg_to_reg"]["summary"]["negative_hold"], 1)

    def test_two_flops_on_one_leaf_never_race(self):
        # F1 and F3 share leaf A: hold = clk->Q + logic > 0 whatever the leaves
        text = _model().replace(
            "Abuf_rb [dn_raw_bit] [rb_buf] mbuf_rb", "Abuf_rb [q1] [rb_buf] mbuf_rb")
        res = _time(text)
        p = {(x["launch"], x["capture"]): x for x in res["reg_to_reg"]["paths"]}[("F1", "F3")]
        self.assertEqual(p["hold_margin_ps"], 200.0 + RB_BUF)
        self.assertEqual(p["a_launch_ps"], p["a_capture_ps"])

    def test_clock_net_read_as_data_refuses(self):
        extra = ("AF9 dn_clknet_0 dn_leaf_A null dn_pol0_rst_n q9 null mF9\n"
                 ".model mF9 d_dff(rise_delay=1e-12 fall_delay=1e-12 clk_delay=1e-12 set_delay=1e-12 reset_delay=1e-12 ic=0)")
        with self.assertRaisesRegex(HSM.MarginError, "D is the clock net"):
            _time(_model(extra))

    def test_combinational_loop_refuses(self):
        extra = ("Aloop1 [n2] [n1] mloop1\n"
                 ".model mloop1 d_genlut(table_values=\"10\" rise_delay=[1e-11] fall_delay=[1e-11] input_load=[0])\n"
                 "Aloop2 [n1] [n2] mloop2\n"
                 ".model mloop2 d_genlut(table_values=\"10\" rise_delay=[1e-11] fall_delay=[1e-11] input_load=[0])\n"
                 "AF9 n1 dn_leaf_A null dn_pol0_rst_n q9 null mF9\n"
                 ".model mF9 d_dff(rise_delay=1e-12 fall_delay=1e-12 clk_delay=1e-12 set_delay=1e-12 reset_delay=1e-12 ic=0)")
        with self.assertRaisesRegex(HSM.MarginError, "combinational loop"):
            _time(_model(extra))

    def test_fifo_register_tables_select_by_register_name(self):
        res = _time(_model().replace("q1 null", "dn_raw_count_0_ null")
                    .replace("[q1] [nq1]", "[dn_raw_count_0_] [nq1]")
                    .replace("AF4 dn_bus_we dn_leaf_B null dn_pol0_rst_n q4 null mF4",
                             "AF4 dn_raw_level_0_ dn_leaf_B null dn_pol0_rst_n dn_raw_sr_0_ null mF4")
                    .replace("rb_buf dn_leaf_A null dn_pol0_rst_n q3", "rb_buf dn_leaf_A null dn_pol0_rst_n dn_raw_level_0_"))
        # F1 = raw_count, F2 captures it; F3 = raw_level captures the sampler; F4 = raw_sr[0] captures raw_level
        self.assertEqual(res["fifo_registers"]["raw_count"]["reg_to_reg"]["paths"], 1)
        self.assertEqual(res["fifo_registers"]["raw_sr"]["reg_to_reg"]["paths"], 1)
        # raw_level launches into raw_sr: its one path is that launch
        self.assertEqual(res["fifo_registers"]["raw_level"]["reg_to_reg"]["paths"], 1)
        self.assertEqual([p["capture"] for p in res["fifo_registers"]["raw_level"]["from_sampler"]], ["F3"])
        self.assertEqual(res["fifo_registers"]["raw_mem"]["reg_to_reg"]["paths"], 0)

    def test_a_flop_driving_both_q_and_qn_launches_on_either(self):
        # Q and QN are both the d_dff's outputs (driver registers both, so
        # fanin_delays stops at either): a cone that reads QN is a
        # register-to-register path from that flop, not a testbench input
        extra = ("Ainvq [qn1] [nqn1] minvq\n"
                 ".model minvq d_genlut(table_values=\"10\" rise_delay=[4e-11] fall_delay=[3e-11] input_load=[0])\n"
                 "AF5 nqn1 dn_leaf_B null dn_pol0_rst_n q5 null mF5\n"
                 ".model mF5 d_dff(rise_delay=2e-10 fall_delay=2.2e-10 clk_delay=1e-12 set_delay=1e-12 reset_delay=1e-12 ic=0)")
        text = _model(extra).replace("dn_pol0_rst_n q1 null mF1", "dn_pol0_rst_n q1 qn1 mF1")
        g = HSM.parse_model(text)
        self.assertEqual((g.driver["q1"], g.driver["qn1"]), ("F1", "F1"))
        self.assertEqual((g.flop_of("q1"), g.flop_of("qn1")), ("F1", "F1"))
        res = _time(text)
        paths = {(p["launch"], p["launch_q"], p["capture"]): p for p in res["reg_to_reg"]["paths"]}
        self.assertEqual(set(paths), {("F1", "q1", "F2"), ("F1", "qn1", "F5")})
        # F1 on leaf A, F5 on leaf B through minvq: the F1 -> F2 numbers by hand
        p = paths[("F1", "qn1", "F5")]
        # the physical net is kept; the register is the flop's, not the net's
        self.assertEqual((p["launch_q"], p["launch_register"]), ("qn1", "q1"))
        self.assertEqual((p["a_launch_ps"], p["a_capture_ps"]), (151.0, 251.0))
        self.assertEqual((p["clk_to_q_min_ps"], p["clk_to_q_max_ps"]), (200.0, 220.0))
        self.assertEqual((p["logic_min_ps"], p["logic_max_ps"]), (30.0, 40.0))
        self.assertEqual(p["hold_margin_ps"], 130.0)
        self.assertEqual(p["setup_margin_ps"], 251.0 + TS_PS - (151.0 + 220.0 + 40.0))
        self.assertEqual(res["reg_to_reg"]["summary"]["paths"], 2)
        # QN never falls into the testbench-input branch
        self.assertEqual(res["boundary"]["inputs"], ["dn_bus_we"])
        self.assertEqual([p["source"] for p in res["boundary"]["sampler_paths"]], ["dn_raw_bit"])

    def _fifo_dual_output_report(self, q_name, qn_name):
        # F1 drives Q and QN; F2 captures Q, F5 captures QN (through minvq).
        # Whichever output carries the FIFO name, both paths launch from the
        # raw_count register, so its table must count both and show the worst.
        extra = ("Ainvq [qn1] [nqn1] minvq\n"
                 ".model minvq d_genlut(table_values=\"10\" rise_delay=[1.5e-10] fall_delay=[1.5e-10] input_load=[0])\n"
                 "AF5 nqn1 dn_leaf_A null dn_pol0_rst_n q5 null mF5\n"
                 ".model mF5 d_dff(rise_delay=2e-10 fall_delay=2.2e-10 clk_delay=1e-12 set_delay=1e-12 reset_delay=1e-12 ic=0)")
        text = (_model(extra).replace("dn_pol0_rst_n q1 null mF1", f"dn_pol0_rst_n {q_name} {qn_name} mF1")
                .replace("[q1]", f"[{q_name}]").replace("[qn1]", f"[{qn_name}]"))
        return _time(text)

    def test_dual_output_flop_counts_under_its_fifo_register_either_name(self):
        for q_name, qn_name in (("dn_raw_count_0_", "qn1"), ("q1", "dn_raw_count_0_")):
            res = self._fifo_dual_output_report(q_name, qn_name)
            by_launch = {p["launch_q"]: p for p in res["reg_to_reg"]["paths"] if p["launch"] == "F1"}
            self.assertEqual(set(by_launch), {q_name, qn_name}, (q_name, qn_name))
            for p in by_launch.values():          # physical net kept, register from the flop
                self.assertEqual(p["launch_register"], "raw_count")
            row = res["fifo_registers"]["raw_count"]["reg_to_reg"]
            self.assertEqual(row["paths"], 2, (q_name, qn_name))
            self.assertEqual(row["min_hold_margin_ps"],
                             min(p["hold_margin_ps"] for p in by_launch.values()))

    def test_dual_output_capture_flop_counts_under_its_fifo_register_either_name(self):
        # The capture side of the flop above: F2 captures F1's Q through inv1,
        # driving Q and QN. Whichever output carries the FIFO name, the path's
        # capture_register -- what fifo_registers.<r>.reg_to_reg also selects
        # on -- is the flop's register, never the first output's net name
        for q_name, qn_name in (("dn_raw_sr_0_", "qn2"), ("q2", "dn_raw_sr_0_")):
            res = _time(_model().replace("dn_pol0_rst_n q2 null mF2",
                                         f"dn_pol0_rst_n {q_name} {qn_name} mF2"))
            p = {(x["launch"], x["capture"]): x for x in res["reg_to_reg"]["paths"]}[("F1", "F2")]
            self.assertEqual(p["capture_register"], "raw_sr", (q_name, qn_name))
            row = res["fifo_registers"]["raw_sr"]["reg_to_reg"]
            self.assertEqual(row["paths"], 1, (q_name, qn_name))
            self.assertEqual(row["min_hold_margin_ps"], p["hold_margin_ps"])


class TestBoundary(unittest.TestCase):
    def test_sampler_capture_is_racy_by_lot_at_the_default_range(self):
        res = _time(_model())
        sam = [p for p in res["boundary"]["sampler_paths"]]
        self.assertEqual(len(sam), 1)
        p = sam[0]
        self.assertEqual((p["source"], p["capture"]), ("dn_raw_bit", "F3"))
        self.assertEqual((p["logic_min_ps"], p["logic_max_ps"]), (RB_BUF, RB_BUF))
        rng = res["boundary"]["sampler_offset_ps"]
        self.assertEqual(rng["measured"], [70.0, 137.0])
        self.assertEqual(rng["range"], [50.0, 157.0])            # widened by the 20 ps quantum
        self.assertEqual(p["launch_min_ps"], 50.0)
        self.assertEqual(p["launch_max_ps"], 157.0)
        self.assertEqual(p["slack_min_ps"], 151.0 - (157.0 + RB_BUF))   # -66
        self.assertEqual(p["slack_max_ps"], 151.0 - (50.0 + RB_BUF))    # +41
        s = res["boundary"]["sampler_summary"]
        self.assertEqual(s["same_edge_certain"], [])
        self.assertEqual(s["same_edge_by_lot"], ["q3:F3"])
        self.assertEqual(s["safe"], 0)
        self.assertEqual(s["max_slack_ps"], 41.0)

    def test_sampler_capture_certain_and_safe_ends(self):
        # F3 on the late leaf B (a = 251): even the late launch leaves the new bit ahead
        text = _model().replace("rb_buf dn_leaf_A null", "rb_buf dn_leaf_B null")
        res = _time(text)
        p = res["boundary"]["sampler_paths"][0]
        self.assertEqual(p["slack_min_ps"], 251.0 - (157.0 + RB_BUF))   # +34 > 0
        self.assertEqual(res["boundary"]["sampler_summary"]["same_edge_certain"], ["q3:F3"])
        # and a long cone (300 ps) on leaf A is safe for certain
        text = _model().replace("rise_delay=[6e-11] fall_delay=[6e-11]", "rise_delay=[3e-10] fall_delay=[3e-10]")
        res = _time(text)
        p = res["boundary"]["sampler_paths"][0]
        self.assertEqual(p["slack_max_ps"], 151.0 - (50.0 + 300.0))     # -199 < 0
        self.assertEqual(res["boundary"]["sampler_summary"]["safe"], 1)

    def test_sampler_capturing_flop_counts_under_its_fifo_register_either_name(self):
        # F3 captures the sampler pin; give it Q and QN with the FIFO name on
        # one of them alone. capture_register -- what fifo_registers.<r>.from_sampler
        # and the sampler_summary labels are built from -- is the flop's
        # register either way, never the first output's net name
        for q_name, qn_name in (("q3", "dn_raw_count_0_"), ("dn_raw_count_0_", "qn3")):
            res = _time(_model().replace("dn_pol0_rst_n q3 null mF3",
                                         f"dn_pol0_rst_n {q_name} {qn_name} mF3"))
            p = res["boundary"]["sampler_paths"][0]
            self.assertEqual((p["source"], p["capture"]), ("dn_raw_bit", "F3"))
            self.assertEqual(p["capture_register"], "raw_count", (q_name, qn_name))
            self.assertEqual([x["capture"] for x in res["fifo_registers"]["raw_count"]["from_sampler"]],
                             ["F3"], (q_name, qn_name))
            # the label is built from the same field: the register, not the net
            self.assertEqual(res["boundary"]["sampler_summary"]["same_edge_by_lot"],
                             ["raw_count:F3"], (q_name, qn_name))

    def test_testbench_input_setup_against_the_skew(self):
        res = _time(_model())
        self.assertEqual(res["boundary"]["inputs"], ["dn_bus_we"])
        # two captures of dn_bus_we: F1 through a 50 ps buffer on leaf A, F4 direct on leaf B
        self.assertEqual(res["boundary"]["input_min_setup_margin_ps"], 151.0 + TS_PS - 20_000.0 - 50.0)
        tb = [p for p in res["boundary"]["sampler_paths"] if p["kind"] == "input"]
        self.assertEqual(tb, [])   # the sampler table lists the sampler's pins only

    def test_quantum_and_range_are_parameters(self):
        res = _time(_model(), sampler_offset_ps=(100.0, 100.0), quantum_ps=0.0)
        p = res["boundary"]["sampler_paths"][0]
        self.assertEqual(p["slack_min_ps"], 151.0 - (100.0 + RB_BUF))
        self.assertEqual(p["slack_max_ps"], 151.0 - (100.0 + RB_BUF))

    def test_sampler_setup_margin_takes_the_late_launch(self):
        # setup against the next edge is worst-case: the LATEST launch through
        # the LONGEST cone, as the register-to-register setup takes max(clk->Q)
        # + max(logic); a testbench input switches at one instant (early ==
        # late), so its margin (test_testbench_input_setup_against_the_skew)
        # is the same number either way
        res = _time(_model())
        p = res["boundary"]["sampler_paths"][0]
        self.assertEqual(p["setup_margin_ps"], p["a_capture_ps"] + TS_PS - (157.0 + RB_BUF))
        self.assertEqual(p["setup_margin_ps"], 151.0 + TS_PS - (157.0 + RB_BUF))


class TestSectionAndCli(unittest.TestCase):
    def test_section_stops_at_the_observed_bridge(self):
        extra = ("Axdac_q_0 [q1] [xq_q1] x_probe_dac\n"
                 ".model x_probe_dac dac_bridge(out_low=0 out_high=1 out_undef=5 t_rise=1e-11 t_fall=1e-11)")
        g = HSM.parse_model(_model(after=extra))
        self.assertEqual(len(g.gates), 8)
        self.assertNotIn("xq_q1", g.inputs)
        self.assertEqual(len(g.header), 3)

    def test_cli_writes_json_and_markdown(self):
        with tempfile.TemporaryDirectory() as td:
            model = Path(td) / "model.cir"
            model.write_text(_model())
            out, md = Path(td) / "t.json", Path(td) / "t.md"
            rc = HSM.main(["--model", str(model), "--out", str(out), "--md", str(md)])
            self.assertEqual(rc, 0)
            res = json.loads(out.read_text())
            self.assertEqual(res["identity"]["liberty_deck"], "/x/sky130_fd_sc_hd__ff_n40C_1v95.lib")
            self.assertEqual(res["identity"]["liberty_sha256"], "abc123")
            self.assertIn("connectivity-only extract", res["level"])
            text = md.read_text()
            self.assertIn("spread **100.0 ps**", text)
            self.assertIn("**130.0**", text)
            self.assertIn("raw_count", text)   # the FIFO registers are named first

    def test_cli_refusal_writes_nothing(self):
        extra = ("AF9 dn_clknet_0 dn_leaf_A null dn_pol0_rst_n q9 null mF9\n"
                 ".model mF9 d_dff(rise_delay=1e-12 fall_delay=1e-12 clk_delay=1e-12 set_delay=1e-12 reset_delay=1e-12 ic=0)")
        with tempfile.TemporaryDirectory() as td:
            model = Path(td) / "model.cir"
            model.write_text(_model(extra))
            out = Path(td) / "t.json"
            rc = HSM.main(["--model", str(model), "--out", str(out)])
            self.assertEqual(rc, 2)
            self.assertFalse(out.exists())

    def test_point_argument_shape(self):
        self.assertEqual(HSM.parse_point("ff:-40:1.98"), ("ff", -40.0, 1.98))
        self.assertEqual(HSM.parse_point("tt:27:1.8"), ("tt", 27.0, 1.8))
        with self.assertRaises(ValueError):
            HSM.parse_point("ff:-40")
        with self.assertRaises(PVT.DeckMapError):
            HSM.parse_point("tt:25:1.8")

    def test_cli_unmapped_point_refuses_before_pdk(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "t.json"
            for extra in ([], ["--libs-ref", td]):
                err = io.StringIO()
                with mock.patch.object(HSM, "load_module",
                                       side_effect=AssertionError("should not load make-requests")):
                    with redirect_stderr(err), self.assertRaises(SystemExit) as cm:
                        HSM.main(["--point", "tt:25:1.8", *extra, "--out", str(out)])
                self.assertEqual(cm.exception.code, 2, extra)
                self.assertIn("no Liberty deck mapping", err.getvalue())
                self.assertFalse(out.exists())

    def test_parse_point_single_definition(self):
        G = load_module("test_hsm_make_gate_model", BLOCK / "make-gate-model.py")
        mr = load_module("test_hsm_make_requests", BLOCK / "make-requests.py")
        self.assertIs(G.parse_point, PVT.parse_point)
        self.assertIs(mr.parse_point, PVT.parse_point)
        self.assertIs(HSM.parse_point, PVT.parse_point)

    def test_point_without_libs_ref_loads_make_requests_once(self):
        calls = []
        fake_deck = SimpleNamespace(
            text=_model(),
            fields={
                "liberty_deck": "/x/sky130_fd_sc_hd__ff_n40C_1v95.lib",
                "liberty_sha256": "abc123",
                "gate_model_sha256": "def456",
                "routed_netlist_sha256": "789abc",
            },
        )
        fake_mr = SimpleNamespace(
            resolve_libs_ref=lambda arg: Path("/fake/libs.ref"),
            point_gate_model=lambda libs_ref, proc, temp, supply: fake_deck,
        )

        def fake_load(name, path, register=False):
            calls.append((name, Path(path)))
            return fake_mr

        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "t.json"
            with mock.patch.object(HSM, "load_module", side_effect=fake_load):
                rc = HSM.main(["--point", "ff:-40:1.98", "--out", str(out)])
            self.assertEqual(rc, 0)
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0][0], "make_requests")
            self.assertTrue(out.exists())


if __name__ == "__main__":
    unittest.main()
