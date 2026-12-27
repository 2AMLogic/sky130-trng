#!/usr/bin/env python3
"""``sim/tests/test_whole_block_ir.py`` -- the #308 load and limit contract of
``sim/post-layout-whole-block/ir/run-ir.py`` and ``collect-currents.py``.

What this pins, and why each would rot silently:

* the measured-load contract: a missing, negative, non-finite, boolean or
  mis-signed delivered current is REFUSED (never clamped to 0, which would
  quietly under-load the grid), an UNMET point is refused, and the worst
  point is selected by the summed current of the requested window;
* the EM limit contract: ``DCCURRENTDENSITY AVERAGE`` of a sky130 tech LEF
  is converted mA/um -> A/um and mA per via -> A with its 90 C applicability
  kept on every role, a role the LEF publishes no limit for comes back as
  ``unchecked`` (so an ``em_verdict`` of ``not_checked`` / ``pass_partial``
  stays VISIBLE instead of reading as a pass), and a unit the parser does
  not recognise fails closed;
* the independent checks: KCL and the path sum of I*R against the solved
  node voltages on a hand-built three-node network (exact), and the same
  check catching a tampered branch current;
* scenario identity, verified full-stack pad membership, source PDK stamp,
  per-corner leakage mapping and collision-safe record publication;
* the committed ``measured-currents.json``: every point's W1 / W2 sums and
  powers recompute from its five rails, the ground return is within 0.01 %
  of the W2 rail sum, and the worst W1 point is ff / 125 C / 1.98 V.

Stdlib only; no klt, no PDK, no GDS read, no ngspice. Run on every pull
request (``.github/workflows/ci.yml``). Nothing skips.
"""
from __future__ import annotations

import gzip
import io
import hashlib
import importlib.util
import json
import math
import shutil
import sys
import tarfile
import tempfile
import unittest
from unittest import mock
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
IR = REPO / "sim" / "post-layout-whole-block" / "ir"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, IR / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


R = _load("run-ir")
C = _load("collect-currents")

GOOD = {"vdd_w1_a": 2.0e-4, "vdd_w2_a": 1.0e-4, "vddr1_w1_a": 2.0e-5, "vddr1_w2_a": 1.0e-5,
        "vddr2_w1_a": 2.0e-5, "vddr2_w2_a": 1.0e-5, "vddr3_w1_a": 2.0e-5, "vddr3_w2_a": 1.0e-5,
        "vddr4_w1_a": 2.0e-5, "vddr4_w2_a": 1.0e-5, "vss_w2_return_a": 1.4e-4}
def _row(point, v, scale=1.0, status="MET"):
    cur = {k: v_ * scale for k, v_ in GOOD.items()}
    s1 = sum(cur[f"{r}_w1_a"] for r in R.SUPPLIES)
    s2 = sum(cur[f"{r}_w2_a"] for r in R.SUPPLIES)
    return {"point": point, "status": status, "vdd_v": v, "currents": cur, "process": point[:2],
            "temperature_c": 27.0, "source": "grid-x", "report_sha256": "0" * 64, "netlist_sha256": "1" * 64,
            "remote_job_id": "j", "sum_w1_a": s1, "sum_w2_a": s2, "p_w1_w": v * s1, "p_w2_w": v * s2}


ROW = _row("ff/125C/1.98V", 1.98)
SMALL = _row("tt/27C/1.80V", 1.8, 0.5)
TABLE = {"points": [ROW, SMALL, _row("ss/-40C/1.62V", 1.62, 0.4, "UNMET")], "windows": {"w1": "w1", "w2": "w2"}}

LEF = """VERSION 5.7 ;
LAYER mcon
  TYPE CUT ;
  DCCURRENTDENSITY AVERAGE 0.36 ; # mA per via Iavg_max at Tj = 90oC
END mcon
LAYER li1
  TYPE ROUTING ;
END li1
LAYER met1
  TYPE ROUTING ;
  DCCURRENTDENSITY AVERAGE 2.8 ; # mA/um Iavg_max at Tj = 90oC
END met1
LAYER via
  TYPE CUT ;
  DCCURRENTDENSITY AVERAGE 0.29 ; # mA per via Iavg_max at Tj = 90oC
END via
"""


def _fake_resp(padded_nodes, extra_islands=()):
    """A ``klt power`` response with one padded ``vdd`` island and optional
    pad-less ``vdd`` islands inside the analog bbox."""
    nets = [{"net": "vdd", "islands": [
        {"island_id": "vdd#0", "nodes": list(padded_nodes), "edges": []},
        *[{"island_id": f"vdd#{k + 1}", "nodes": list(n), "edges": []} for k, n in enumerate(extra_islands)]]}]
    for k in (1, 2, 3, 4):
        nets.append({"net": f"vddr{k}", "islands": [{"island_id": f"vddr{k}#0",
                    "nodes": [{"x_um": 10.0 * k, "y_um": 300.0}, {"x_um": 10.0 * k + 4.0, "y_um": 300.0}], "edges": []}]})
    return {"networks": nets,
            "ir_drop_map": {"pads": [{"name": "pad_vdd", "net": "vdd", "island_id": "vdd#0", "node_id": "n0"}]
                            + [{"name": f"pad_vddr{k}", "net": f"vddr{k}", "island_id": f"vddr{k}#0", "node_id": "n0"} for k in (1, 2, 3, 4)]}}


class LoadContract(unittest.TestCase):
    def test_good_row_passes_and_sums(self):
        cur = R.validate_load_row(ROW)
        self.assertAlmostEqual(sum(cur[f"{r}_w1_a"] for r in R.SUPPLIES), ROW["sum_w1_a"])
        self.assertEqual(cur["vss_w2_return_a"], 1.4e-4)

    def test_missing_negative_nonfinite_bool_unrefused(self):
        bad = []
        bad.append({"status": "MET", "currents": {k: v for k, v in GOOD.items() if k != "vddr3_w1_a"}})
        bad.append({"status": "MET", "currents": GOOD | {"vdd_w1_a": -1e-9}})
        bad.append({"status": "MET", "currents": GOOD | {"vddr2_w2_a": float("nan")}})
        bad.append({"status": "MET", "currents": GOOD | {"vss_w2_return_a": float("inf")}})
        bad.append({"status": "MET", "currents": GOOD | {"vdd_w1_a": True}})
        bad.append({"status": "MET", "currents": GOOD | {"vss_w2_return_a": -1e-6}})
        bad.append({"status": "MET", "currents": GOOD | {"vddr4_w1_a": "1e-5"}})
        bad.append({"status": "MET", "currents": None})
        bad.append({"status": "UNMET", "currents": dict(GOOD)})
        bad.append({"point": "x", "status": "MET", "currents": {k: v for k, v in GOOD.items() if k != "vss_w2_return_a"}})
        for i, row in enumerate(bad):
            with self.subTest(i=i), self.assertRaises(ValueError):
                R.validate_load_row(row)

    def test_select_point_by_window_and_by_name(self):
        self.assertEqual(R.select_point(TABLE, None, "w1")["point"], "ff/125C/1.98V")
        self.assertEqual(R.select_point(TABLE, "tt/27C/1.80V", "w2")["point"], "tt/27C/1.80V")
        self.assertEqual(R.select_point(TABLE, None, "w2")["point"], "ff/125C/1.98V")
        with self.assertRaises(ValueError):
            R.select_point(TABLE, "ff/27C/1.80V", "w1")
        with self.assertRaises(ValueError):
            R.select_point({"points": []}, None, "w1")


class EmLimitContract(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.lef = Path(self.tmp.name) / "nom.tlef"
        self.lef.write_text(LEF)
        self.addCleanup(self.tmp.cleanup)

    def test_unit_conversion_and_applicability(self):
        lim = R.parse_em_limits(self.lef)
        self.assertAlmostEqual(lim["met1"]["limit"], 0.0028)
        self.assertEqual(lim["met1"]["unit"], "mA/um")
        self.assertAlmostEqual(lim["via"]["limit"], 0.29e-3)
        self.assertEqual(lim["via"]["unit"], "mA_per_via")
        self.assertAlmostEqual(lim["mcon"]["limit"], 0.36e-3)
        self.assertEqual(lim["met1"]["tj_c"], 90.0)
        self.assertNotIn("li1", lim)

    def test_unrecognised_unit_and_missing_statements_fail_closed(self):
        p = Path(self.tmp.name) / "bad.tlef"
        p.write_text(LEF.replace("mA/um Iavg_max", "A/m Iavg_max"))
        with self.assertRaises(ValueError):
            R.parse_em_limits(p)
        p.write_text(LEF.replace("DCCURRENTDENSITY AVERAGE", "ACCURRENTDENSITY AVERAGE"))
        with self.assertRaises(ValueError):
            R.parse_em_limits(p)

    def test_valid_limit_reaches_the_spec_and_gaps_stay_visible(self):
        lim = R.parse_em_limits(self.lef)
        stack = [dict(x) for x in [R.STACK_LI1] + R.STACK_MET]
        vias = [dict(R.VIA_MCON)] + [dict(x) for x in R.VIAS_MET]
        unchecked = R.apply_em(stack, vias, lim, "a" * 64)
        self.assertEqual(unchecked, ["li1", "met2", "met3", "met4", "met5", "via2", "via3", "via4"])
        m1 = next(s for s in stack if s["name"] == "met1")
        self.assertEqual(m1["current_limit_a_per_um"], 0.0028)
        self.assertIn("Tj = 90.0 C", m1["current_limit_source"])
        self.assertIn("sha256 aaaaaaaaaaaaaaaa", m1["current_limit_source"])
        v = next(s for s in vias if s["name"] == "via")
        self.assertEqual(v["current_limit_a"], 0.29e-3)
        self.assertNotIn("current_limit_a_per_um", v)
        self.assertNotIn("current_limit_a", m1)
        self.assertNotIn("current_limit_a_per_um", next(s for s in stack if s["name"] == "li1"))

    def test_no_limits_declared_leaves_every_role_unchecked(self):
        stack = [dict(x) for x in R.STACK_MET]
        vias = [dict(x) for x in R.VIAS_MET]
        self.assertEqual(R.apply_em(stack, vias, {}, "b" * 64), [s["name"] for s in stack + vias])
        self.assertFalse(any("current_limit_a" in s or "current_limit_a_per_um" in s for s in stack + vias))

    def test_unit_mismatch_between_role_kind_and_lef_is_refused(self):
        stack = [dict(x) for x in R.STACK_MET]
        vias = [dict(x) for x in R.VIAS_MET]
        lim = R.parse_em_limits(self.lef)
        lim["met1"]["unit"] = "mA_per_via"
        with self.assertRaises(ValueError):
            R.apply_em(stack, vias, lim, "c" * 64)

    def test_em_summary_keeps_partial_and_unchecked_visible(self):
        resp = {"em_verdict": {"status": "pass_partial", "checked_edge_count": 10, "unchecked_edge_count": 3,
                              "fail_count": 0, "worst_case": None,
                              "nets": [{"net": "vdd", "status": "pass", "checked_edge_count": 10,
                                        "unchecked_edge_count": 3, "fail_count": 0,
                                        "failing_edges": [{"edge_id": "e1"}]}]}}
        s = R.em_summary(resp)
        self.assertEqual(s["status"], "pass_partial")
        self.assertEqual(s["unchecked_edge_count"], 3)
        self.assertEqual(s["nets"][0]["failing_edge_count"], 1)
        self.assertEqual(R.em_summary({"em_verdict": None})["status"], None)

    def test_em_utilization_reads_worst_edge_per_kind(self):
        resp = {"networks": [{"net": "vdd", "islands": [{"island_id": "vdd#0", "edges": [
            {"id": "e0", "kind": "metal", "layer": "met1", "from": "a", "to": "b", "current_limit_a": 1.0, "cross_um": 0.14},
            {"id": "e1", "kind": "via", "layer": "via", "from": "b", "to": "c", "current_limit_a": 0.29e-3, "area_um2": 0.0225},
            {"id": "e2", "kind": "via", "layer": "via", "from": "c", "to": "d", "current_limit_a": None}]}]}],
            "ir_drop_map": {"nets": [{"net": "vdd", "islands": [{"island_id": "vdd#0", "solved": True, "edges": [
                {"id": "e0", "current_a": 0.5}, {"id": "e1", "current_a": -0.2e-3}, {"id": "e2", "current_a": 1.0}]}]}]}}
        u = R.em_utilization(resp)["vdd"]
        self.assertAlmostEqual(u["metal"]["utilization"], 0.5)
        self.assertAlmostEqual(u["via"]["utilization"], 0.2e-3 / 0.29e-3)
        self.assertAlmostEqual(u["via"]["margin_a"], 0.09e-3)
        self.assertEqual(u["via"]["from"], "b")


class Placement(unittest.TestCase):
    def test_taps_stay_on_the_padded_island_and_off_pad_less_pieces(self):
        padded = [{"x_um": float(x), "y_um": 275.0, "layer": "met1"} for x in range(0, 330, 10)]
        floating = [{"x_um": 7.0, "y_um": 272.8, "layer": "met1"}]
        resp = _fake_resp(padded, [floating])
        nodes = R.sampler_nodes(resp, R.ANALOG_BBOX_UM)
        self.assertEqual(len(nodes), 33)
        self.assertNotIn(7.0, [n["x_um"] for n in nodes])
        self.assertEqual(R.padded_island(resp, "vdd")["island_id"], "vdd#0")
        with self.assertRaises(SystemExit):
            R.sampler_nodes({"networks": resp["networks"], "ir_drop_map": {"pads": []}}, R.ANALOG_BBOX_UM)

    def test_ring_loads_at_centroids_and_sampler_total_conserved(self):
        resp = _fake_resp([{"x_um": float(x), "y_um": 275.0} for x in range(0, 330, 10)])
        model, inst = R.build_loads({}, resp, R.validate_load_row(ROW), "w1", "distributed", n_taps=8)
        rings = [i for i in inst if i["name"].startswith("ring")]
        self.assertEqual([i["current_a"] for i in rings], [2e-5] * 4)
        self.assertEqual([i["supply_net"] for i in rings], ["vddr1", "vddr2", "vddr3", "vddr4"])
        self.assertEqual([(i["x_um"], i["y_um"]) for i in rings], [(10.0 + 2.0, 300.0), (22.0, 300.0), (32.0, 300.0), (42.0, 300.0)])
        taps = [i for i in inst if i["name"].startswith("sampler")]
        self.assertEqual(len(taps), 8)
        self.assertAlmostEqual(sum(t["current_a"] for t in taps), 2.0e-4)
        self.assertTrue(all(t["ground_net"] == "vss" for t in inst))
        self.assertEqual({t["supply_net"] for t in taps}, {"vdd"})
        self.assertEqual(model["instances"], inst)
        _, inst_port = R.build_loads({}, resp, R.validate_load_row(ROW), "w1", "port")
        self.assertEqual(len([i for i in inst_port if "port" in i["name"]]), 1)
        self.assertEqual(inst_port[-1]["current_a"], 2.0e-4)

    def test_census_and_reconcile(self):
        resp = _fake_resp([{"x_um": 1.0, "y_um": 2.0}, {"x_um": 3.0, "y_um": 4.0}], [[{"x_um": 7.0, "y_um": 1.0}]])
        for n in resp["networks"]:
            for i in n["islands"]:
                i.update(node_count=len(i["nodes"]), edge_count=len(i["edges"]), unsolved_reason=None)
        c = R.census(resp)
        self.assertEqual(c["vdd"][0]["bbox_um"], [1.0, 2.0, 3.0, 4.0])
        self.assertEqual(len(c["vdd"]), 2)
        resp["ir_drop_map"]["nets"] = [
            {"net": n, "current_a": v} for n, v in (("vdd", 2.0e-4), ("vddr1", 2e-5), ("vddr2", 2e-5), ("vddr3", 2e-5),
                                                    ("vddr4", 2e-5), ("vss", 2.8e-4))]
        rec = R.reconcile(resp, GOOD, "w1")
        self.assertTrue(all(r["attached_minus_measured_a"] == 0.0 for r in rec["rails"].values() if r["measured_a"] is not None))
        self.assertIsNone(rec["rails"]["vss"]["measured_a"])
        self.assertAlmostEqual(rec["vss"]["expected_return_a"], 2.8e-4)
        self.assertAlmostEqual(rec["vss"]["measured_minus_rail_sum_w2_a"], 1.4e-4 - 1.4e-4)


class IndependentChecks(unittest.TestCase):
    def _net(self):
        # pad n0 --R1=1 ohm--> n1 --R2=1 ohm--> n2 ; 1 mA drawn at n1 and n2
        net = {"edges": [{"id": "e0", "from": "n0", "to": "n1", "resistance_ohm": 1.0},
                         {"id": "e1", "from": "n1", "to": "n2", "resistance_ohm": 1.0}]}
        solved = {"nodes": [{"id": "n0", "voltage_v": 1.8, "injected_current_a": 0.0},
                            {"id": "n1", "voltage_v": 1.8 - 2e-3, "injected_current_a": -1e-3},
                            {"id": "n2", "voltage_v": 1.8 - 3e-3, "injected_current_a": -1e-3}],
                  "edges": [{"id": "e0", "current_a": 2e-3}, {"id": "e1", "current_a": 1e-3}]}
        return net, solved

    def test_kcl_and_path_ir_exact(self):
        net, solved = self._net()
        self.assertLess(R.kcl_residual(net, solved, ("n0",)), 1e-15)
        p = R.path_ir_check(net, solved, "n0", "n2")
        self.assertEqual(p["edges"], 2)
        self.assertAlmostEqual(p["sum_ir_v"], 3e-3)
        self.assertAlmostEqual(p["delta_v"], 3e-3)
        self.assertLess(abs(p["difference_v"]), 1e-15)
        self.assertIsNone(R.path_ir_check(net, solved, "n0", "nX"))

    def test_tampered_current_is_caught(self):
        net, solved = self._net()
        solved["edges"][0]["current_a"] = 1.5e-3
        self.assertGreater(R.kcl_residual(net, solved, ("n0",)), 1e-6)
        p = R.path_ir_check(net, solved, "n0", "n2")
        self.assertGreater(abs(p["difference_v"]), 1e-6)
        solved["edges"][0]["current_a"] = None
        self.assertIsNone(R.path_ir_check(net, solved, "n0", "n2"))


class PowerTerms(unittest.TestCase):
    def test_active_period_uses_both_phases_and_rejects_a_different_deck(self):
        experiment = _load("active-period")
        with tempfile.TemporaryDirectory() as tmp:
            grid = Path(tmp)
            source = [f"Ven{i} en{i} 0 PULSE(0 1.8 5n 100p 100p 1u 2u)" for i in range(1, 5)]
            source += ["Vrstn rst_n 0 PULSE(0 1.8 300n 100p 100p 10u 20u)",
                       "Vclk clk 0 PULSE(0 1.8 320n 100p 100p 49.8n 100n)", ".save clk"]
            netlist = grid / "netlist.cir"
            netlist.write_text("\n".join(source))
            pvt = {"process": ["ff"], "temperature_c": [125.0],
                   "supply_v": {"V" + r: [1.98] for r in experiment.SUPPLIES}}
            (grid / "request.json").write_text(json.dumps({"netlist": netlist.name, "options": {},
                                                           "batch": {}, "corners": pvt}))
            (grid / "plan.json").write_text(json.dumps({"netlist_sha256": R.sha256_file(netlist), "corners": pvt}))
            req, deck = experiment.prepare(grid, 100)
            self.assertEqual(deck.count("30u 60u)"), 5)
            self.assertIn("9959.9n 20u)", deck)
            self.assertEqual(req["analysis"]["args"], "100p 20321n")
            measures = {m["name"]: m["spice"] for m in req["measurements"]}
            self.assertIn("FROM=320n TO=20320n", measures["i_vdd_cycle"])
            self.assertIn("FROM=320n TO=10280n", measures["i_vdd_high"])
            self.assertIn("FROM=10280n TO=20320n", measures["i_vdd_low"])
            output = grid / "output"
            output.mkdir()
            (output / "netlist.cir").write_text(deck)
            (output / "request.json").write_text(json.dumps(req))
            corner_deck = output / "run/ff/corner.cir"
            corner_deck.parent.mkdir(parents=True)
            cards = [*measures.values(), "tran " + req["analysis"]["args"]]
            corner_deck.write_text("\n".join(cards))
            results = [{"name": name, "status": "pass", "value":
                        1.8 if name.startswith("min_") else 5e-4 if name.startswith("i_vss") else -1e-4}
                       for name in measures]
            corner = {"status": "pass", "process": "ff", "temperature_c": 125.0,
                      "supply_v": {k: v[0] for k, v in pvt["supply_v"].items()}, "measurements": results}
            env = {"netlist_sha256": experiment.sha256_text(deck), "models_lib_sha256": "library",
                   "engine_build": {"binary_sha256": "engine"}, "engine_version": "47"}
            report = {"status": "pass", "environment": env, "corners": [corner],
                      "provenance": {"klt_version": "test", "pdk": {"version": "stamp"}}}
            report_path = output / "report.json"
            report_path.write_text(json.dumps(report))
            observed = experiment.reduce_report(grid, output, req, deck)
            self.assertAlmostEqual(observed["phase_power_uw"]["cycle"], 990)
            self.assertIsNone(observed["measured_digital_switching_uw"])
            corner_deck.write_text("\n".join(cards).replace("TO=20320n", "TO=870n"))
            with self.assertRaisesRegex(ValueError, "measurement windows"):
                experiment.reduce_report(grid, output, req, deck)
            corner_deck.write_text("\n".join(cards))
            next(m for m in results if m["name"] == "min_rst_n")["value"] = 0.0
            report_path.write_text(json.dumps(report))
            with self.assertRaisesRegex(ValueError, "reset/enable"):
                experiment.reduce_report(grid, output, req, deck)
            netlist.write_text(deck)
            with self.assertRaisesRegex(ValueError, "hash|differs"):
                experiment.prepare(grid, 100)

    def test_committed_table_recomputes(self):
        table = json.loads((IR / "measured-currents.json").read_text())
        self.assertEqual(len(table["points"]), 12)
        self.assertEqual(table["record_id"], "20261201-034131-ca14b027")
        for row in table["points"]:
            cur = R.validate_load_row(row)
            self.assertAlmostEqual(sum(cur[f"{r}_w1_a"] for r in R.SUPPLIES), row["sum_w1_a"], delta=1e-18)
            self.assertAlmostEqual(sum(cur[f"{r}_w2_a"] for r in R.SUPPLIES), row["sum_w2_a"], delta=1e-18)
            self.assertAlmostEqual(row["p_w1_w"], row["vdd_v"] * row["sum_w1_a"], delta=1e-15)
            self.assertAlmostEqual(row["p_w2_w"], row["vdd_v"] * row["sum_w2_a"], delta=1e-15)
            self.assertLess(abs(row["return_minus_sum_w2_a"]), 1e-4 * row["sum_w2_a"])   # measured: <= 0.006 %
            self.assertAlmostEqual(cur["vss_w2_return_a"], row["sum_w2_a"] + row["return_minus_sum_w2_a"], delta=1e-18)
        worst = R.select_point(table, None, "w1")
        self.assertEqual(worst["point"], "ff/125C/1.98V")
        self.assertAlmostEqual(worst["sum_w1_a"], 336.3786e-6, delta=1e-10)
        self.assertAlmostEqual(worst["p_w1_w"] * 1e6, 666.03, delta=0.01)

    def test_collect_refuses_hash_and_count_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            grid = tmp / "grid" / "grid-x"
            grid.mkdir(parents=True)
            report = {"measurements": []}
            for r in C.RAILS:
                report["measurements"] += [
                    {"name": f"i_{r}_w1", "worst_case": {"value": -1e-6}}, {"name": f"i_{r}_w2", "worst_case": {"value": -5e-7}},
                    {"name": f"q_{r}_w2", "worst_case": {"value": -1e-12}}]
            report["measurements"].append({"name": "i_vss_w2", "worst_case": {"value": 7.25e-6}})
            (grid / "report.json").write_text(json.dumps(report))
            digest = hashlib.sha256((grid / "report.json").read_bytes()).hexdigest()
            src = {"dir": "grid-x", "report_sha256": digest, "netlist_sha256": "n", "remote": {"job_id": "j"}}
            p = {"point": "tt/27C/1.80V", "source": "grid-x", "process": "tt", "temperature_c": 27.0, "vdd_v": 1.8,
                 "status": "MET", "power": {"p_active_w": 1.8 * 5 * 5e-7}}
            rec = {"record_id": "r", "repo_sha": "s", "reduction": {"level": "l", "provenance": {}, "sources": [src], "points": [p]}}
            (tmp / "rec.json").write_text(json.dumps(rec))
            with self.assertRaises(SystemExit):          # 16 measurements, not 917
                C.collect(tmp / "rec.json", tmp / "grid")
            report["measurements"] += [{"name": f"pad_{i}", "worst_case": {"value": 0.0}} for i in range(901)]
            self.assertEqual(len(report["measurements"]), 917)
            (grid / "report.json").write_text(json.dumps(report))
            with self.assertRaises(SystemExit):          # sha256 no longer matches the record
                C.collect(tmp / "rec.json", tmp / "grid")
            src["report_sha256"] = hashlib.sha256((grid / "report.json").read_bytes()).hexdigest()
            (tmp / "rec.json").write_text(json.dumps(rec))
            # A fresh manifest restore has one tar.gz and a Markdown companion per run.
            data = (grid / "report.json").read_bytes()
            (grid / "report.json").unlink()
            with tarfile.open(grid.with_suffix(".tar.gz"), "w:gz") as tar:
                info = tarfile.TarInfo("grid-x/report.json")
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
            (grid.parent / "grid-x.md").write_text("summary")
            out = C.collect(tmp / "rec.json", tmp / "grid")
            row = out["points"][0]
            self.assertEqual(row["currents"]["vdd_w1_a"], 1e-6)
            self.assertEqual(row["currents"]["vss_w2_return_a"], 7.25e-6)
            self.assertAlmostEqual(row["sum_w2_a"], 2.5e-6)
            self.assertAlmostEqual(row["return_minus_sum_w2_a"], 4.75e-6)


class CommittedEvidence(unittest.TestCase):
    def test_solver_specs_can_be_opened_at_their_recorded_paths(self):
        for s in IR.glob("summary.*.json"):
            spec = json.loads(s.read_text())["spec"]
            self.assertEqual(R.sha256_file(IR / spec["path"]), spec["sha256"], s)

    def test_flat_and_corner_decks_and_leakage_views(self):
        report = json.loads((REPO / "signoff/characterization-report.json").read_text())
        evidence = next(r for r in report["rows"] if r["parameter"] == "Power")["evidence"][1]
        record = json.loads((REPO / evidence["record_path"]).read_text())["reduction"]
        with gzip.open(IR.parent / "trng_whole.sim.spice.gz", "rb") as f:
            self.assertEqual(C.sha256_bytes(f.read()), record["inputs"]["flat_whole_netlist_sha256"])
        src = json.loads((IR.parent / "records/20261201-034131-ca14b027.json").read_text())["reduction"]
        hashes = {s["dir"]: s["netlist_sha256"] for s in src["sources"]}
        producer = _load("record-308")
        for point in record["points"]:
            self.assertEqual(point["coupled_grid_deck_sha256"], hashes[point["source"]])
            mapping = producer.deck_row(point["process"], point["temp_c"], point["vdd_v"])
            self.assertEqual(point["digital_leakage_estimate"]["view"], mapping["liberty_corner"])
        cold = next(p for p in record["points"] if p["point"] == "ff/-40C/1.62V")
        self.assertAlmostEqual(cold["digital_leakage_estimate"]["leakage_uw"] * 1000, 2.3347, places=3)

    def test_duplicate_id_preserves_both_record_files(self):
        producer = _load("record-308")
        # Test the normal CLI publication path without requiring a PDK for the Liberty sum.
        with tempfile.TemporaryDirectory() as tmp:
            rid = producer.SUPERSEDES
            src = IR.parent / "records" / rid
            root = Path(tmp)
            pair = [root / (rid + ext) for ext in (".md", ".json")]
            for dst in pair:
                dst.write_bytes(src.with_suffix(dst.suffix).read_bytes())
            before = [R.sha256_file(p) for p in pair]
            rec = json.loads(pair[1].read_text())
            with mock.patch.object(producer, "build", return_value=rec), mock.patch.object(producer, "render_md", return_value="changed"):
                rc = producer.main(["--record-id", rid, "--timestamp", rec["timestamp_utc"], "--out-dir", tmp])
            self.assertNotEqual(rc, 0)
            self.assertEqual([R.sha256_file(p) for p in pair], before)

    def test_swapped_placement_summaries_mint_no_record(self):
        producer = _load("record-308")
        with tempfile.TemporaryDirectory() as tmp:
            ir_dir, out = Path(tmp) / "ir", Path(tmp) / "records"
            shutil.copytree(IR, ir_dir)
            dist, port = (ir_dir / f"summary.measured-loads{s}.json" for s in ("", ".port"))
            a, b = dist.read_bytes(), port.read_bytes()
            for first, second in ((b, a), (b, b), (a, a)):
                dist.write_bytes(first)
                port.write_bytes(second)
                with self.assertRaisesRegex(ValueError, "expected the measured-loads"):
                    producer.main(["--ir-dir", str(ir_dir), "--out-dir", str(out)])
                self.assertFalse(out.exists())

    def test_committed_solver_results_match_their_scenarios(self):
        producer = _load("record-308")
        table = json.loads((IR / "measured-currents.json").read_text())
        for case, stack, window, placement in (
                ("measured-loads", "met1-5", "w1", "distributed"),
                ("measured-loads.port", "met1-5", "w1", "port"),
                ("measured-loads.w2", "met1-5", "w2", "distributed"),
                ("pads-only.measured", "met1-5", None, None),
                ("pads-only.full-stack", "full", None, None)):
            with self.subTest(case=case):
                summary = json.loads((IR / f"summary.{case}.json").read_text())
                producer.check_scenario(R, table, summary, IR, case, stack, window, placement)
                if window:
                    summary["loads"]["instances"][-1]["current_a"] *= 1.01
                    with self.assertRaisesRegex(ValueError, "expected the"):
                        producer.check_scenario(R, table, summary, IR, case, stack, window, placement)

    def test_full_stack_connectivity_requires_pad_on_the_enclosing_solved_island(self):
        classifier = _load("island-classify")
        full = json.loads((IR / "summary.pads-only.full-stack.json").read_text())
        met = json.loads((IR / "summary.pads-only.measured.json").read_text())
        box = met["islands"]["vdd"][1]["bbox_um"]
        self.assertEqual(classifier.full_stack_connection(full, box), ("vdd#0", True))
        net = next(n for n in full["ir_drop_nets"] if n["net"] == "vdd")
        net["pad_count"] = 0
        net["islands"][0].update(solved=False, unsolved_reason="no_pad")
        full["pads"] = [p for p in full["pads"] if p["net"] != "vdd"]
        self.assertEqual(classifier.full_stack_connection(full, box), ("vdd#0", False))
        net["islands"][0].update(solved=True, unsolved_reason=None)
        self.assertEqual(classifier.full_stack_connection(full, box), ("vdd#0", None))

    def test_archived_assumed_load_outputs_untouched(self):
        """The historical assumed-loads outputs stay byte-stable (append-only)."""
        s = json.loads((IR / "summary.json").read_text())
        self.assertEqual(s["ring_current_a_assumed"], 2.055e-5)
        self.assertEqual(s["gds_sha256"], "af2f8dfe2800599e97d769bdedd14924c9fa3f24fc7e1c4f43ccd72ac5572ddd")
        self.assertEqual(s["em_verdict_status"], "not_checked")
        with gzip.open(IR / "response.ring-loads.json.gz", "rt") as fh:
            head = fh.read(64)
        self.assertTrue(head.lstrip().startswith("{"))

    def test_measured_loads_summary_declares_what_is_missing(self):
        s = json.loads((IR / "summary.measured-loads.json").read_text())
        self.assertFalse(s["loads"]["digital"]["modelled"])
        self.assertIsNone(s["loads"]["digital"]["current_a"])
        self.assertTrue(s["partial"])
        self.assertEqual(s["load_case"]["point"], "ff/125C/1.98V")
        self.assertEqual(s["load_case"]["window"], "w1")
        self.assertFalse(s["em_limits"]["pin_verified"])
        self.assertTrue(s["em_limits"]["installed_open_pdks"].startswith("f6eeac7"))
        for area in ("layout", "sim"):
            pin = json.loads((REPO / area / "pdk.json").read_text())["open_pdks_commit"]
            self.assertEqual(s["em_limits"]["repository_open_pdks"][area], pin)
        self.assertEqual(s["em_limits"]["limits"]["met1"]["tj_c"], 90.0)
        self.assertNotEqual(s["em_verdict"]["status"], "fail")
        self.assertTrue(s["warnings_unsolved"])
        self.assertEqual(s["reconciliation"]["rails"]["vdd"]["attached_minus_measured_a"], 0.0)
        self.assertEqual(s["reconciliation"]["rails"]["vss"]["measured_a"], None)
        for net in ("vdd", "vss", "vddr1", "vddr2", "vddr3", "vddr4"):
            chk = s["independent_checks"][net]
            self.assertLess(chk["kcl_max_residual_a"], 1e-9)
            self.assertLess(abs(chk["path"]["difference_v"]), 1e-6)


if __name__ == "__main__":
    unittest.main(verbosity=2)
