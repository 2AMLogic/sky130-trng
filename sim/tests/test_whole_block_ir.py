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
* scenario identity, including wrong-circuit full-period observations, stale
  retained responses after a retry and verified record-relative artifact copies;
* verified full-stack pad membership, source PDK stamp, per-corner leakage
  mapping and collision-safe record publication;
* the committed ``measured-currents.json``: every point's W1 / W2 sums and
  powers recompute from its five rails, the ground return is within 0.01 %
  of the W2 rail sum, and the worst W1 point is ff / 125 C / 1.98 V.

Stdlib only, using committed inputs and a synthetic Liberty fixture. Run on every pull
request (``.github/workflows/ci.yml``). Nothing skips.
"""
from __future__ import annotations

import contextlib
import gzip
import io
import hashlib
import importlib.util
import copy
import os
import json
import math
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
IR = REPO / "sim" / "post-layout-whole-block" / "ir"
sys.path.insert(0, str(REPO / "sim/bin"))
from replay_equal import replay_equal


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, IR / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


R = _load("run-ir")
C = _load("collect-currents")
_spec = importlib.util.spec_from_file_location("pvt_deck_map", IR.parent / "pvt_deck_map.py")
PVT = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(PVT)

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
        self.assertEqual(R.select_point(TABLE, "tt:27:1.8", "w1")["point"], "tt/27C/1.80V")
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
        resp["coverage"] = {"skipped": [{"reason": "missing_current_limit"}] * 2
                            + [{"reason": "unavailable_branch_current"}]}
        s = R.em_summary(resp)
        self.assertEqual(s["status"], "pass_partial")
        self.assertEqual(s["unchecked_edge_count"], 3)
        self.assertEqual(s["unchecked_reasons"], {"missing_current_limit": 2, "unavailable_branch_current": 1})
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

        # W2 has an independent ground measurement. The model still returns
        # exactly the sum of the supply loads, even when the measurement differs.
        cur = GOOD | {"vss_w2_return_a": 1.39e-4}
        resp["ir_drop_map"]["nets"][-1]["current_a"] = 1.4e-4
        rec = R.reconcile(resp, cur, "w2")
        ground = rec["rails"]["vss"]
        self.assertAlmostEqual(ground["expected_a"], 1.4e-4, delta=1e-16)
        self.assertEqual(ground["expected_a"], rec["vss"]["expected_return_a"])
        self.assertAlmostEqual(ground["attached_minus_expected_a"], 0.0, delta=1e-16)
        self.assertAlmostEqual(ground["attached_minus_measured_a"], 1e-6, delta=1e-16)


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


def completed_run(experiment, output, request, deck):
    """Native output shapes of one successful klt/ngspice attempt."""
    output.mkdir(parents=True, exist_ok=True)
    (output / request["netlist"]).write_text(deck)
    (output / "request.json").write_text(json.dumps(request))
    corner_deck = output / "run/ff/corner.cir"
    corner_deck.parent.mkdir(parents=True, exist_ok=True)
    corner_deck.write_text("\n".join([m["spice"] for m in request["measurements"]]
                                     + ["tran " + request["analysis"]["args"]]))
    matrix = json.loads((experiment.BLOCK / "records" / experiment.COUPLED_MATRIX_RECORD).read_text())
    point = next(p for p in matrix["reduction"]["points"] if p["source"] == "grid-ff-125C-1.98V")
    source = next(s["remote"] for s in matrix["reduction"]["sources"] if s["dir"] == "grid-ff-125C-1.98V")
    results, lines = [], []
    for measurement in request["measurements"]:
        name = measurement["name"]
        value = 1.8
        suffix = " at= 1.0e-6"
        if name.startswith("i_"):
            value = 5e-4 if name.startswith("i_vss") else -1e-4
            if name.endswith("_w1"):
                # W1 is re-measured against #307's own currents: match them.
                rail = name[2:-3]
                value = sum(point["power"]["currents_a"][r]["w1_a"] for r in experiment.SUPPLIES) if rail == "vss" \
                    else -point["power"]["currents_a"][rail]["w1_a"]
            start, stop = re.search(r"FROM=(\d+)n TO=(\d+)n", measurement["spice"]).groups()
            suffix = f" from= {int(start) * 1e-9:e} to= {int(stop) * 1e-9:e}"
        results.append({"name": name, "status": "pass", "value": value})
        lines.append(f"{name} = {value}{suffix}")
    log = corner_deck.parent / "ngspice.log"
    log.write_text("\n".join(lines))
    pvt = request["corners"]
    corner = {"status": "pass", "process": pvt["process"][0], "temperature_c": pvt["temperature_c"][0],
              "engine_exit_code": 0, "engine_killed_by_signal": None,
              "supply_v": {k: v[0] for k, v in pvt["supply_v"].items()}, "measurements": results}
    pdk = source["worker_environment"]["pdk"]
    env = {"netlist_sha256": experiment.sha256_text(deck), "models_lib_sha256": source["runner_models_lib_sha256"],
           "models_lib_sha256_scope": "local",
           "engine_build": {"binary_sha256": "engine"}, "engine_version": "47"}
    report = {"status": "pass", "environment": env, "corners": [corner],
              "provenance": {"klt_version": "test", "pdk": {"name": pdk["variant"], "version": pdk["stamp_text"]}}}
    report_path = output / "report.json"
    report_path.write_text(json.dumps(report))
    return corner_deck, report_path, report, log


def fleet_report(experiment, report, source):
    """Reshape a completed local report into the fleet's own evidence shape.

    The client never executed anything: its library digest has ``client``
    scope, the executed identity sits under ``environment.remote`` and the
    report's engine is the worker's.
    """
    remote = source
    env = report["environment"]
    env["backend"] = {"resolved": "batch", "source": "flag", "requested": "batch"}
    env["engine_host"] = "worker"
    env["models_lib_sha256_scope"] = "client"
    env["netlist_sha256_scope"] = "client-at-collection"
    env["remote"] = {"provider": "aws-batch-fleet", "job_id": "klt-sim-fleet", "state": "done", "exit_code": "0",
                     "netlist_closure_verified_by": "worker",
                     "runner_netlist_closure": [{"sha256": env["netlist_sha256"]}],
                     "runner_compatibility": "match", "models_lib_comparison": {"status": "match"},
                     "engine_build_comparison": {"status": "match", "digest": "mismatch"},
                     "runner_models_lib_sha256": remote["runner_models_lib_sha256"],
                     "worker_environment": json.loads(json.dumps(remote["worker_environment"]))}
    env["engine_build"] = dict(remote["worker_environment"]["simulator"]) | {"probe": "ok", "reason": None}
    return env["remote"]


def pinned_test_grid(root, producer):
    """Pin the coupled generator's synthetic Liberty fixture like the #307 record."""
    from test_make_requests import run_grid

    grid = root / "grid"
    rc, error = run_grid(grid)
    if rc:
        raise AssertionError(error)
    unit = grid / "grid-ff-125C-1.98V"
    source = json.loads(producer.SOURCE_RECORD.read_text())
    corner = next(p for p in source["reduction"]["points"] if p["source"] == unit.name)
    plan = json.loads((unit / "plan.json").read_text())
    deck = (unit / "netlist.cir").read_bytes()
    archived = deck.replace(plan["liberty_deck"].encode(), corner["digital_deck"]["liberty_deck"].encode(), 1)
    pinned = next(s for s in source["reduction"]["sources"] if s["dir"] == unit.name)
    pinned["netlist_sha256"] = C.sha256_bytes(archived)
    matrix = root / "matrix.json"
    matrix.write_text(json.dumps(source))
    return unit, source, matrix


class PowerTerms(unittest.TestCase):
    def test_active_period_uses_both_phases_and_rejects_a_different_deck(self):
        experiment = _load("active-period")
        with tempfile.TemporaryDirectory() as tmp:
            grid = Path(tmp) / "grid-ff-125C-1.98V"
            grid.mkdir()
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
            corner_deck, report_path, report, log = completed_run(experiment, output, req, deck)
            private = "/client-volume/.loom/worktrees/issue-308"
            corner_deck.write_text(f'.include "{private}/netlist.cir"\n' + corner_deck.read_text())
            log.write_text(f"Loading models from {private}/models.lib\n" + log.read_text())
            report["corners"][0]["artifacts"] = {"log": f"{private}/ngspice.log"}
            report["environment"]["client_ngspice_binary"] = f"{private}/ngspice"
            report["environment"]["remote"] = dict(job_id="j1", instance_type="test", instance_id="i-private",
                                                    ami_id="ami-private", availability_zone="private")
            report_path.write_text(json.dumps(report))
            cards = corner_deck.read_text().splitlines()
            observed = experiment.reduce_report(grid, output, req, deck)
            public = observed["run_evidence"]
            self.assertNotIn(private, json.dumps(observed))
            saved = json.loads(public["report"])
            self.assertEqual(saved["environment"]["remote"], {"job_id": "j1", "instance_type": "test"})
            self.assertNotIn("client_ngspice_binary", saved["environment"])
            self.assertIsNone(saved["corners"][0]["artifacts"]["log"])
            self.assertEqual(observed["report_sha256"], experiment.sha256_text(public["report"]))
            self.assertEqual(observed["measurement_cards_sha256"], experiment.sha256_text(public["corner_deck"]))
            self.assertEqual(observed["measurement_log_sha256"], experiment.sha256_text(public["engine_log"]))
            self.assertAlmostEqual(observed["phase_power_uw"]["cycle"], 990)
            self.assertIsNone(observed["measured_digital_switching_uw"])
            corner_deck.write_text("\n".join(cards).replace("TO=20320n", "TO=870n"))
            with self.assertRaisesRegex(ValueError, "measurement windows"):
                experiment.reduce_report(grid, output, req, deck)
            corner_deck.write_text("\n".join(cards))
            next(m for m in report["corners"][0]["measurements"] if m["name"] == "min_rst_n")["value"] = 0.0
            log.write_text(log.read_text().replace("min_rst_n = 1.8", "min_rst_n = 0.0"))
            report_path.write_text(json.dumps(report))
            with self.assertRaisesRegex(ValueError, "reset/enable"):
                experiment.reduce_report(grid, output, req, deck)
            netlist.write_text(deck)
            with self.assertRaisesRegex(ValueError, "hash|differs"):
                experiment.prepare(grid, 100)

    def test_external_model_change_is_refused_by_reducer_and_record_writer(self):
        producer, experiment = _load("record-308"), _load("active-period")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            grid, src, matrix = pinned_test_grid(root, producer)
            output, ir_dir, out = root / "period", root / "ir", root / "records"
            shutil.copytree(IR, ir_dir)
            request, deck = experiment.prepare(grid, 100)
            _, report_path, report, _ = completed_run(experiment, output, request, deck)
            valid = experiment.reduce_report(grid, output, request, deck)
            producer.verify_period_circuits([valid], src, grid.parent)

            # The circuit, request, corner and completed measurements all
            # match. Only the external model library changed.
            different_library = "5" * 64
            report["environment"]["models_lib_sha256"] = different_library
            report_path.write_text(json.dumps(report))
            with self.assertRaisesRegex(ValueError, "executed model library differs from #307"):
                experiment.reduce_report(grid, output, request, deck)
            evidence = valid["run_evidence"] | {"report": json.dumps(report, indent=2)}
            alternate = valid | {"run_evidence": evidence, "model_library_sha256": different_library,
                                 "report_sha256": experiment.sha256_text(evidence["report"])}
            (ir_dir / "active-period.json").write_text(json.dumps([alternate]))
            with mock.patch.object(producer, "SOURCE_RECORD", matrix):
                with self.assertRaisesRegex(ValueError, "executed model library differs from #307"):
                    producer.main(["--ir-dir", str(ir_dir), "--out-dir", str(out), "--grid-dir", str(grid.parent)])
            self.assertFalse(out.exists())

            report["environment"]["models_lib_sha256"] = valid["model_library_sha256"]
            report["provenance"]["pdk"]["version"] = "open_pdks different"
            report_path.write_text(json.dumps(report))
            with self.assertRaisesRegex(ValueError, "executed PDK differs from #307"):
                experiment.reduce_report(grid, output, request, deck)

    def test_fleet_report_is_admitted_only_through_its_executed_runner_identity(self):
        producer, experiment = _load("record-308"), _load("active-period")
        source = next(s["remote"] for s in json.loads(producer.SOURCE_RECORD.read_text())["reduction"]["sources"]
                      if s["dir"] == "grid-ff-125C-1.98V")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            grid, src, matrix = pinned_test_grid(root, producer)
            output, ir_dir, out = root / "period", root / "ir", root / "records"
            shutil.copytree(IR, ir_dir)
            request, deck = experiment.prepare(grid, 100, backend="batch")
            self.assertEqual(request["backend"], "batch")
            self.assertEqual(request["options"]["timeout_s"] + 120, 3120)
            self.assertLess(request["options"]["timeout_s"] + 120, request["batch"]["poll_timeout_s"])
            corner_deck, report_path, report, log = completed_run(experiment, output, request, deck)
            fleet_report(experiment, report, source)

            # The client's library digest is not evidence of what ran.
            report["environment"]["models_lib_sha256"] = "5" * 64
            report_path.write_text(json.dumps(report))
            fleet_env = json.loads(json.dumps(report["environment"]))
            valid = experiment.reduce_report(grid, output, request, deck)
            self.assertEqual(valid["backend"], "batch")
            self.assertEqual(valid["model_library_sha256"], source["runner_models_lib_sha256"])
            self.assertTrue(valid["engine_binary_same_as_307"])
            self.assertEqual(valid["engine_comparison"], "match")  # client vs worker: recorded, not a gate
            self.assertAlmostEqual(valid["w1_power_uw"] / valid["w1_power_uw_307"], 1.0)
            (ir_dir / "active-period.json").write_text(json.dumps([valid]))
            producer.verify_period_circuits([valid], src, grid.parent)
            # The client digest stays correct in every negative control.
            # Check both the native reducer and a self-consistently rehashed replay.
            for field, value in (
                    ("netlist_closure_verified_by", None),
                    ("netlist_closure_verified_by", "client"),
                    ("runner_netlist_closure", None),
                    ("runner_netlist_closure", []),
                    ("runner_netlist_closure", [{"sha256": "5" * 64}]),
                    ("runner_netlist_closure", [{"sha256": valid["active_deck_sha256"]}, {"sha256": "5" * 64}])):
                with self.subTest(field=field, value=value):
                    changed = json.loads(valid["run_evidence"]["report"])
                    remote = changed["environment"]["remote"]
                    if value is None:
                        del remote[field]
                    else:
                        remote[field] = value
                    body = json.dumps(changed, indent=2)
                    report_path.write_text(body)
                    with self.assertRaisesRegex(ValueError, "worker-verified netlist closure"):
                        experiment.reduce_report(grid, output, request, deck)
                    tampered = valid | {"run_evidence": valid["run_evidence"] | {"report": body},
                                        "report_sha256": experiment.sha256_text(body)}
                    with self.assertRaisesRegex(ValueError, "worker-verified netlist closure"):
                        producer.verify_period_circuits([tampered], src, grid.parent)
            # The re-measured W1 window binds this run to #307's reused currents
            # whichever engine produced it; a drifted W1 is refused at both entry points.
            w1 = next(m for m in report["corners"][0]["measurements"] if m["name"] == "i_vdd_w1")
            w1["value"] *= 1.1
            log.write_text(re.sub(r"(i_vdd_w1 = )\S+", lambda m: m[1] + f"{w1['value']}", log.read_text()))
            report_path.write_text(json.dumps(report))
            with self.assertRaisesRegex(ValueError, "W1 power .* differs from #307"):
                experiment.reduce_report(grid, output, request, deck)
            public = json.loads(valid["run_evidence"]["report"])
            next(m for m in public["corners"][0]["measurements"] if m["name"] == "i_vdd_w1")["value"] = w1["value"]
            evidence = valid["run_evidence"] | {"engine_log": log.read_text(),
                                                "report": json.dumps(public, indent=2)}
            drifted = valid | {"run_evidence": evidence, "w1_power_uw": valid["w1_power_uw"] * 1.1,
                               "phase_power_uw": valid["phase_power_uw"] | {"w1": valid["w1_power_uw"] * 1.1},
                               "report_sha256": experiment.sha256_text(evidence["report"]),
                               "measurement_log_sha256": experiment.sha256_text(evidence["engine_log"])}
            (ir_dir / "active-period.json").write_text(json.dumps([drifted]))
            with mock.patch.object(producer, "SOURCE_RECORD", matrix), self.assertRaisesRegex(ValueError, "W1 power"):
                producer.main(["--ir-dir", str(ir_dir), "--out-dir", str(out), "--grid-dir", str(grid.parent)])
            self.assertFalse(out.exists())
            w1["value"] /= 1.1
            log.write_text(re.sub(r"(i_vdd_w1 = )\S+", lambda m: m[1] + f"{w1['value']}", log.read_text()))
            report_path.write_text(json.dumps(report))
            for tamper, pattern in (("runner_models_lib_sha256", "executed model library differs from #307"),
                                    ("models_lib_comparison", "executed runner identity")):
                evidence = json.loads(valid["run_evidence"]["report"])
                value = "5" * 64 if tamper == "runner_models_lib_sha256" else {"status": "mismatch"}
                evidence["environment"]["remote"][tamper] = value
                altered = valid | {"run_evidence": valid["run_evidence"] | {"report": json.dumps(evidence, indent=2)},
                                   "report_sha256": experiment.sha256_text(json.dumps(evidence, indent=2))}
                (ir_dir / "active-period.json").write_text(json.dumps([altered]))
                with mock.patch.object(producer, "SOURCE_RECORD", matrix), self.assertRaisesRegex(ValueError, pattern):
                    producer.main(["--ir-dir", str(ir_dir), "--out-dir", str(out), "--grid-dir", str(grid.parent)])
                self.assertFalse(out.exists())
            # A stale reduction written for the local backend cannot be replayed
            # as a fleet observation, whatever the public evidence says.
            (ir_dir / "active-period.json").write_text(json.dumps([valid | {"backend": "local"}]))
            with mock.patch.object(producer, "SOURCE_RECORD", matrix), self.assertRaisesRegex(ValueError, "backend differs"):
                producer.main(["--ir-dir", str(ir_dir), "--out-dir", str(out), "--grid-dir", str(grid.parent)])
            self.assertFalse(out.exists())

            def refuse(change, pattern):
                env = json.loads(json.dumps(fleet_env))
                change(env, env["remote"])
                report["environment"] = env
                report_path.write_text(json.dumps(report))
                with self.assertRaisesRegex(ValueError, pattern):
                    experiment.reduce_report(grid, output, request, deck)

            worker = lambda r: r["worker_environment"]
            sim = lambda r: worker(r)["simulator"]
            for change, pattern in (
                    (lambda e, r: r.__setitem__("runner_models_lib_sha256", "5" * 64), "executed model library differs"),
                    (lambda e, r: r.__setitem__("runner_models_lib_sha256", None), "executed model library differs"),
                    (lambda e, r: r["models_lib_comparison"].__setitem__("status", "mismatch"), "executed runner identity"),
                    (lambda e, r: r.__setitem__("models_lib_comparison", None), "executed runner identity"),
                    (lambda e, r: worker(r)["pdk"].__setitem__("stamp_text", "open_pdks c6d73a35"),
                     "executed PDK differs from #307"),
                    (lambda e, r: worker(r)["pdk"].__setitem__("stamp_scope", "client"), "executed runner identity"),
                    (lambda e, r: worker(r).__setitem__("pdk_stamp_comparison", {"status": "mismatch"}),
                     "executed runner identity"),
                    (lambda e, r: r.__setitem__("state", "failed"), "executed runner identity"),
                    (lambda e, r: r.__setitem__("exit_code", "124"), "executed runner identity"),
                    (lambda e, r: r.__setitem__("runner_compatibility", "mismatch"), "executed runner identity"),
                    (lambda e, r: sim(r).__setitem__("binary_sha256", "another engine"), "executed runner identity"),
                    (lambda e, r: r.__setitem__("worker_environment", None), "executed runner identity"),
                    (lambda e, r: e.__setitem__("engine_host", "client"), "executed runner identity"),
                    (lambda e, r: e["backend"].__setitem__("resolved", "local"), "report backend is not batch"),
                    (lambda e, r: e.pop("remote"), "executed runner identity")):
                with self.subTest(pattern=pattern):
                    refuse(change, pattern)

            # A local report cannot borrow the fleet's identity, and a fleet
            # report cannot pass as a local execution of the client's library.
            local_request, local_deck = experiment.prepare(grid, 100)
            _, local_path, local_report, _ = completed_run(experiment, output, local_request, local_deck)
            experiment.reduce_report(grid, output, local_request, local_deck)
            local_report["environment"]["remote"] = fleet_env["remote"]
            local_report["environment"]["backend"] = {"resolved": "batch"}
            local_path.write_text(json.dumps(local_report))
            with self.assertRaisesRegex(ValueError, "report backend is not local"):
                experiment.reduce_report(grid, output, local_request, local_deck)
            with self.assertRaisesRegex(ValueError, "unsupported backend"):
                experiment.prepare(grid, 100, backend="ssh")
            with self.assertRaisesRegex(ValueError, "active-period request mismatch"):
                experiment.reduce_report(grid, output, request, deck)

    def test_record_checks_the_coupled_circuit_for_the_observed_corner(self):
        producer = _load("record-308")
        experiment = _load("active-period")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            unit, src, matrix = pinned_test_grid(root, producer)
            grid, name = unit.parent, unit.name
            original = (unit / "netlist.cir").read_bytes()
            plan = json.loads((unit / "plan.json").read_text())
            # Keep the genuine point's supplies, enables, reset and clock.
            # Replace the coupled DUT with a 20 kΩ resistor on each rail.
            control = ["* resistor control", *[line for line in original.decode().splitlines()
                       if line.startswith(("Vvdd", "Vvss ", "Ven", "Vrstn ", "Vclk "))]]
            control += [f"R{i} {rail} vss 20k" for i, rail in enumerate(R.SUPPLIES)]
            resistor = ("\n".join(control) + "\n").encode()

            def identity(deck):
                return {"regenerated_grid_deck_sha256": C.sha256_bytes(deck),
                        "active_deck_sha256": experiment.sha256_text(experiment.active_deck(deck))}

            point = {"source": name, "process": "ff", "temp_c": 125, "vdd_v": 1.98,
                     "clock_period_ns": 20000, "window_ns": [320, 20320],
                     "reset_released": True, "rings_on": True,
                     "delivered_cycle_a": dict.fromkeys(R.SUPPLIES, 1.98 / 20000),
                     "phase_power_uw": dict.fromkeys(("high", "low", "cycle"), 980.1)}
            unrelated = point | identity(resistor)
            verdict, detail, _ = producer.grade([unrelated], producer.TARGET_UW)
            self.assertEqual(verdict, "unmet")  # the numerical terms alone look sufficient
            self.assertIn("980.10", detail)
            ir_dir, out = root / "ir", root / "records"
            shutil.copytree(IR, ir_dir)
            (ir_dir / "active-period.json").write_text(json.dumps([unrelated]))
            with mock.patch.object(producer, "SOURCE_RECORD", matrix):
                with self.assertRaisesRegex(ValueError, "full-period circuit"):
                    producer.main(["--ir-dir", str(ir_dir), "--out-dir", str(out), "--grid-dir", str(grid)])
                self.assertFalse(out.exists())
            output = root / "period"

            def observe(directory):
                request, active = experiment.prepare(directory, 100)
                completed_run(experiment, output, request, active)
                return experiment.reduce_report(directory, output, request, active)

            valid = observe(grid / name)
            producer.verify_period_circuits([valid], src, grid)
            rounded = {k: math.nextafter(valid[k], math.inf) for k in ("w1_power_uw", "w1_power_uw_307")}
            producer.verify_period_circuits([valid | rounded], src, grid)
            with self.assertRaisesRegex(ValueError, "w1_power_uw differs"):
                producer.verify_period_circuits([valid | {"w1_power_uw": valid["w1_power_uw"] * 1.01}], src, grid)
            for field in ("measured_digital_leakage_uw", "measured_digital_switching_uw"):
                (ir_dir / "active-period.json").write_text(json.dumps([valid | {field: 0}]))
                with mock.patch.object(producer, "SOURCE_RECORD", matrix), self.assertRaisesRegex(ValueError, field):
                    producer.main(["--ir-dir", str(ir_dir), "--out-dir", str(out), "--grid-dir", str(grid)])
                self.assertFalse(out.exists())
            # Stale reductions from before completion evidence was required
            # cannot be published, even with the correct grid and rail values.
            with self.assertRaisesRegex(ValueError, "completed-run evidence"):
                producer.verify_period_circuits([{k: v for k, v in valid.items() if k != "run_evidence"}], src, grid)
            with self.assertRaisesRegex(ValueError, "delivered_cycle_a differs"):
                producer.verify_period_circuits([valid | {"delivered_cycle_a": point["delivered_cycle_a"]}], src, grid)
            for wrong in ({"source": "grid-ss-125C-1.98V"}, {"process": "tt"},
                          {"regenerated_grid_deck_sha256": unrelated["regenerated_grid_deck_sha256"]},
                          {"active_deck_sha256": unrelated["active_deck_sha256"]}):
                with self.subTest(wrong=wrong), self.assertRaisesRegex(ValueError, "coupled deck"):
                    producer.verify_period_circuits([valid | wrong], src, grid)

            # Accept the same circuit with the original host's path in the
            # Liberty comment. A self-consistent resistor grid still fails.
            foreign_grid = root / "foreign" / name
            shutil.copytree(grid / name, foreign_grid)
            foreign = original.replace(b"* Liberty deck: /", b"* Liberty deck: /another/host/", 1)
            self.assertNotEqual(foreign, original)
            (foreign_grid / "netlist.cir").write_bytes(foreign)
            (foreign_grid / "plan.json").write_text(json.dumps(plan | {"netlist_sha256": C.sha256_bytes(foreign)}))
            # Replay the original capture against the relocated installation,
            # then check that a new run there submits the same measurement deck.
            producer.verify_period_circuits([valid], src, foreign_grid.parent)
            relocated = observe(foreign_grid)
            self.assertEqual(relocated["regenerated_grid_deck_sha256"], valid["regenerated_grid_deck_sha256"])
            self.assertEqual(relocated["active_deck_sha256"], valid["active_deck_sha256"])
            producer.verify_period_circuits([relocated], src, grid)
            # A pre-normalization capture can still use its original grid.
            legacy_deck = experiment.active_deck(foreign)
            request, deck = experiment.prepare(foreign_grid, 100, measured_deck_sha=experiment.sha256_text(legacy_deck))
            self.assertEqual(deck, legacy_deck)
            completed_run(experiment, output, request, deck)
            legacy = experiment.reduce_report(foreign_grid, output, request, deck)
            self.assertEqual(legacy["regenerated_grid_deck_sha256"], C.sha256_bytes(foreign))
            producer.verify_period_circuits([legacy], src, foreign_grid.parent)
            (foreign_grid / "netlist.cir").write_bytes(resistor)
            (foreign_grid / "plan.json").write_text(json.dumps(plan | {"netlist_sha256": C.sha256_bytes(resistor)}))
            with self.assertRaisesRegex(ValueError, "grid differs from the coupled deck"):
                producer.verify_period_circuits([unrelated], src, foreign_grid.parent)

    def test_interrupted_full_period_retry_refuses_the_short_pilot(self):
        producer = _load("record-308")
        experiment = _load("active-period")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            unit, src, matrix = pinned_test_grid(root, producer)
            output, ir_dir, out = root / "period", root / "ir", root / "records"
            shutil.copytree(IR, ir_dir)
            old_request, active = experiment.prepare(unit, 100)
            completed_run(experiment, output, old_request, active)
            valid = experiment.reduce_report(unit, output, old_request, active)

            pilot = old_request | {"analysis": {"kind": "tran", "args": "100p 401n"}}
            pilot["measurements"] = [m | {"spice": re.sub(r"FROM=\d+n TO=\d+n", "FROM=340n TO=400n",
                                                          m["spice"].replace("AT=20320n", "AT=400n"))}
                                     for m in old_request["measurements"]]
            _, report, _, log = completed_run(experiment, output, pilot, active)
            request, active = experiment.prepare(unit, 100)
            self.assertNotEqual(experiment.attempt_id(request), experiment.attempt_id(old_request))
            (output / "request.json").write_text(json.dumps(request))
            # The runner writes the new corner deck, then dies before replacing
            # the previous attempt's log or report.
            cards = "\n".join([m["spice"] for m in request["measurements"]] + ["tran " + request["analysis"]["args"]])
            interrupted = subprocess.run([sys.executable, "-c",
                "import os, signal, sys; from pathlib import Path; Path(sys.argv[1]).write_text(sys.stdin.read()); "
                "os.kill(os.getpid(), signal.SIGTERM)", str(output / "run/ff/corner.cir")], input=cards, text=True)
            self.assertLess(interrupted.returncode, 0)
            with self.assertRaisesRegex(ValueError, "this attempt"):
                experiment.reduce_report(unit, output, request, active)
            stale = valid | {"attempt_id": experiment.attempt_id(request),
                             "run_evidence": {"request": json.dumps(request), "corner_deck": cards,
                                              "report": report.read_text(), "engine_log": log.read_text()}}
            (ir_dir / "active-period.json").write_text(json.dumps([stale]))
            with mock.patch.object(producer, "SOURCE_RECORD", matrix):
                with self.assertRaisesRegex(ValueError, "this attempt"):
                    producer.main(["--ir-dir", str(ir_dir), "--out-dir", str(out), "--grid-dir", str(unit.parent)])
            self.assertFalse(out.exists())
            # Even if both runs used the same completion name, the engine's
            # measured intervals must independently substantiate the report.
            evidence = valid["run_evidence"].copy()
            evidence["engine_log"] = evidence["engine_log"].replace("2.032000e-05", "4.0e-07")
            with self.assertRaisesRegex(ValueError, "ngspice measurement window"):
                producer.verify_period_circuits([valid | {"run_evidence": evidence}], src, unit.parent)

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

    def test_matrix_publication_requires_all_source_rows_and_recomputed_totals(self):
        producer = _load("record-308")
        table = json.loads(R.MEASURED.read_text())
        rows = table["points"]
        first, second = rows[:2]
        source = json.loads(producer.SOURCE_RECORD.read_text())
        producer.check_current_matrix(R, table | {"points": rows[::-1]}, source)
        altered = [
            ([first], "exactly once"),
            ([first, first, *rows[2:]], "exactly once"),
            ([first | {"source": "grid-other"}, *rows[1:]], "exactly once"),
        ]
        for field in ("process", "point", "temperature_c", "vdd_v", "report_sha256", "netlist_sha256", "remote_job_id"):
            value = next(r[field] for r in rows if r[field] != first[field])
            altered.append(([first | {field: value}, *rows[1:]], "corner or source"))
        for field in ("sum_w1_a", "sum_w2_a", "p_w1_w", "p_w2_w"):
            altered.append(([first | {field: 1.}, *rows[1:]], "rail measurements or totals"))
        for field in ("vdd_w1_a", "vddr1_w2_a", "vss_w2_return_a"):
            cur = first["currents"] | {field: second["currents"][field]}
            altered.append(([first | {"currents": cur}, *rows[1:]], "rail measurements|return or charge"))
        altered.append(([first | {"charge_w2_c": second["charge_w2_c"]}, *rows[1:]], "return or charge"))
        with tempfile.TemporaryDirectory() as tmp:
            ir_dir, out = Path(tmp) / "ir", Path(tmp) / "records"
            shutil.copytree(IR, ir_dir)
            for changed, message in altered:
                with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                    (ir_dir / R.MEASURED.name).write_text(json.dumps(table | {"points": changed}))
                    producer.main(["--ir-dir", str(ir_dir), "--out-dir", str(out)])
                self.assertFalse(out.exists())
        # Ranking itself uses the five rail measurements even if a caller
        # supplies a mistaken cached sum for an otherwise valid point.
        bad_sum = [first | {"sum_w1_a": 1.}, *rows[1:]]
        self.assertEqual(R.select_point({"points": bad_sum}, None, "w1")["point"], "ff/125C/1.98V")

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


class BridgeProbe(unittest.TestCase):
    def test_output_probe_distinguishes_open_and_loaded_ports(self):
        probe = _load("bridge-check")
        reference = json.loads((IR / "bridge-check.json").read_text())
        self.assertEqual(reference["dac_bridge_open_output_charge_c"], 0.0)
        self.assertAlmostEqual(reference["dac_bridge_loaded_output_charge_c"] * 1e12, 198, delta=1)

        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "bridge.json"
            results = [("0", "** ngspice-47 done"), ("0", ""), ("1.97881e-10", "")]
            with mock.patch.object(probe, "run", side_effect=results) as run, contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(probe.main(["--out", str(output)]), 0)
            open_port, loaded_port = (call.args[0] for call in run.call_args_list[1:])
            self.assertIn("A1 [d] [out] dac_b\n", open_port)
            self.assertIn("Vsense out port 0\n", open_port)
            self.assertIn("meas tran q_output INTEG i(Vsense) FROM=0 TO=300n\n", open_port)
            self.assertEqual(loaded_port, open_port.replace("Vsense out port 0\n", "Vsense out port 0\nRload port 0 1000"))
            self.assertEqual(json.loads(output.read_text()), reference)

            output.unlink()
            with mock.patch.object(probe, "run", return_value=("0", "")):
                with self.assertRaisesRegex(ValueError, "loaded control"):
                    probe.main(["--out", str(output)])
            self.assertFalse(output.exists())


class DigitalSwitchingEstimate(unittest.TestCase):
    """The Liberty activity estimate is labelled, bounded to its window and
    never a measurement; a supplied measured digital term is refused."""

    def test_vcd_counts_only_edges_inside_the_half_open_window(self):
        experiment = _load("digital-switching")
        # 1 ps timescale: clk rises at 320 ns, falls at 10279.9 ns and rises
        # again exactly at the 20320 ns boundary, which the analog window excludes.
        vcd = ("$timescale 1ps $end\n$scope module tb $end\n$scope module dut $end\n"
               "$var wire 1 % clk $end\n$var wire 2 # bus_addr [1:0] $end\n$upscope $end\n"
               "$scope module inner $end\n$var wire 1 & hidden $end\n$upscope $end\n$upscope $end\n"
               "$enddefinitions $end\n#0\n0%\nb00 #\n0&\n#320000\n1%\nb10 #\n1&\n"
               "#10279900\n0%\nb11 #\n#20320000\n1%\nb00 #\n")
        edges = {"clk": {"rise": 1, "fall": 1}, "bus_addr[0]": {"rise": 1}, "bus_addr[1]": {"rise": 1}}
        self.assertEqual(experiment.read_vcd(vcd, (320, 20320)), edges)
        self.assertEqual(experiment.read_vcd(vcd, (0, 320)), {})
        self.assertEqual(experiment.read_vcd(vcd, (320, 10280)), edges)
        for window in ((-1, 19999), (321, 20321), (20322, 40322)):
            with self.subTest(window=window), self.assertRaisesRegex(ValueError, "outside the simulated trace"):
                experiment.read_vcd(vcd, window)

    def test_clock_cycle_and_q_transition_charge_their_own_loads(self):
        experiment = _load("digital-switching")
        # First two load columns and four slew rows of the pinned tt_100C_1v80
        # dfrtp_1 Q/CLK rise table. CLK and Q have deliberately different loads.
        lib = experiment.parse_liberty("""
            library(test) {
                cell(flop) {
                    ff(IQ, IQ_N) {}
                    pin(CLK) { direction : input; capacitance : 0.25;
                        internal_power() {
                            rise_power(t) { index_1("0.01,0.02,0.05,0.12"); values("0,0,0,0.03"); }
                            fall_power(t) { index_1("0.01,0.02,0.05,0.12"); values("0,0,0,0.02"); }
                        }
                    }
                    pin(Q) { direction : output;
                        internal_power() { related_pin : CLK;
                            rise_power(t) {
                                index_1("0.010000,0.023051,0.053133,0.122475");
                                index_2("0.000500,0.001337404");
                                values("0.0184887,0.0200070", "0.0185389,0.0200505",
                                       "0.0186377,0.0201586", "0.0181722,0.0196628");
                            }
                        }
                    }
                }
                cell(sink) { pin(A) { direction : input; capacitance : 0.000500; } }
            }""")
        instances = [("flop", "ff", {"CLK": "clk", "Q": "q"}), ("sink", "load", {"A": "q"})]
        clock = {"clk": {"rise": 1, "fall": 1}}
        stable = experiment.estimate(instances, {}, clock, lib, 2.0)
        self.assertEqual(stable["by_kind_pj"]["flop_output"], 0)
        self.assertAlmostEqual(stable["by_kind_pj"]["pin_charging"], 1.0)  # 0.25 pF × (2 V)²
        self.assertAlmostEqual(stable["energy_pj"], 1.05)  # both CLK internal energies
        toggled = experiment.estimate(instances, {}, clock | {"q": {"rise": 1}}, lib, 2.0)
        self.assertAlmostEqual(toggled["by_kind_pj"]["flop_output"], 0.0181722)
        self.assertAlmostEqual(toggled["by_kind_pj"]["pin_charging"], 1.002)
        delayed = experiment.estimate(instances, {}, {"q": {"rise": 1}}, lib, 2.0)
        self.assertAlmostEqual(delayed["by_kind_pj"]["flop_output"], 0.0181722)

    def test_committed_estimate_is_labelled_and_binds_its_inputs(self):
        out = json.loads((IR / "digital-switching.json").read_text())
        self.assertTrue(out["level"].startswith("ESTIMATE"))
        self.assertEqual(out["netlist_sha256"], R.sha256_file(REPO / out["netlist"]))
        self.assertEqual(out["window_ns"], [320, 20320])
        self.assertEqual(out["period_ns"], 20000)
        self.assertEqual(out["activity"]["raw_valid_edges"], {"rise": 1})
        self.assertEqual(out["activity"]["total_net_toggles"], 153)
        self.assertEqual(out["activity"]["nets_toggling"], 77)
        self.assertEqual(out["testbench_sha256"], C.sha256_bytes(
            _load("digital-switching").TESTBENCH.replace("RAW_BIT_VALUE", "0").encode()))
        self.assertEqual(out["views"]["ff_100C_1v95"]["clock_toggles"], {"clk": 2})
        pins = {Path(deck).stem.split("__")[1]: digest for deck, digest in PVT.DECK_SHA256.items()}
        for view, r in out["views"].items():
            self.assertGreaterEqual(r["power_uw"], 0.0)
            self.assertEqual(r["liberty_sha256"], pins[view])
        record = json.loads((IR.parent / "records/20261228-002040-40de1917.json").read_text())["reduction"]
        self.assertFalse(record["sampler_vs_digital"]["digital_switching_power"]["measured"])
        self.assertIsNone(record["sampler_vs_digital"]["digital_switching_power"]["value_w"])
        self.assertEqual(record["active_power"]["verdict"], "not measured")


DEF_TEXT = """VERSION 5.8 ;
DESIGN trng_digital ;
UNITS DISTANCE MICRONS 1000 ;
DIEAREA ( 0 0 ) ( 245050 245050 ) ;
COMPONENTS 4 ;
    - ANTENNA_1 sky130_fd_sc_hd__diode_2 + PLACED ( 104880 125120 ) N ;
    - FILLER_0_0 sky130_fd_sc_hd__fill_2 + SOURCE DIST + PLACED ( 5060 5440 ) N ;
    - TAP_TAPCELL_ROW_0_0 sky130_fd_sc_hd__tapvpwrvgnd_1 + SOURCE DIST + FIXED ( 18860 5440 ) N ;
    - clkbuf_0__f_clk sky130_fd_sc_hd__buf_4 + SOURCE TIMING + PLACED ( 47380 38080 ) FS ;
END COMPONENTS
PINS 3 ;
    - clk + NET clk + DIRECTION INPUT + USE CLOCK
      + PORT
        + LAYER met3 ( -400 -150 ) ( 400 150 )
        + PLACED ( 400 122740 ) N ;
    - rst_n + NET rst_n + DIRECTION INPUT + USE SIGNAL
      + PORT
        + LAYER met3 ( -400 -150 ) ( 400 150 )
        + PLACED ( 400 155380 ) N ;
    - VGND + NET VGND + SPECIAL + DIRECTION INOUT + USE GROUND
      + PORT
        + LAYER met5 ( -117300 -800 ) ( 117300 800 )
        + FIXED ( 122360 223040 ) N ;
END PINS
"""

FLOORPLAN = {"macros": {"digital": {"cell_name": "trng_digital", "orientation": "mirror_x",
                                    "origin_um": {"x": 200.0, "y": 0.0}, "def": "../trng_digital/trng_digital.def",
                                    "gds": "../trng_digital/trng_digital.gds"}},
            "digital_supply_ports": {"VPWR": {"x_um": 237.5, "y_um": 223.04}, "VGND": {"x_um": 15.23, "y_um": 236.64}}}
IFACE_MIN = {"whole_block_nets": [
    {"whole_block_pin": "clk", "digital_pin": "clk", "digital_port_composed_um": {"x": 199.6, "y": 122.74}},
    {"whole_block_pin": "rst_n", "digital_pin": "rst_n", "digital_port_composed_um": {"x": 199.6, "y": 155.38}},
    {"whole_block_pin": "vdd", "digital_pin": "VPWR", "digital_port_composed_um": {"x": -37.5, "y": 223.04}},
    {"whole_block_pin": "vss", "digital_pin": "VGND", "digital_port_composed_um": {"x": 184.77, "y": 236.64}}],
    "supply_aliases": {"VPWR": "vdd", "VGND": "vss"}}


def _digital_doc(rows, point="ff/125C/1.98V"):
    bbox = {"x0": -45.05, "x1": 200.0, "y0": 0.0, "y1": 245.05}
    return {"point": point, "level": "ESTIMATE: test", "placement": {"bbox_whole_um": bbox},
            "loads": [{"supply_net": "vdd", "ground_net": "vss"} | r for r in rows]}


class DigitalLoads(unittest.TestCase):
    """``digital-loads.py``: every routed instance placed by name from the DEF
    in whole-block coordinates, the VPWR / VGND mapping applied once, and the
    per-instance currents refused rather than clamped."""

    def test_cli_checks_recomputed_currents_and_exact_source_hashes_before_writing(self):
        dl = _load("digital-loads")
        doc = {"totals_a": {"leakage": 1e-9}, "sha256": "a" * 64}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(dl, "build", return_value=doc):
            saved, out = Path(tmp) / "saved.json", Path(tmp) / "out.json"
            saved.write_text(json.dumps(doc | {"totals_a": {"leakage": math.nextafter(1e-9, math.inf)}}))
            args = ["--check", str(saved), "--out", str(out)]
            self.assertEqual(dl.main(args), 0)
            self.assertEqual(json.loads(out.read_text()), doc)
            out.unlink()
            for change in ({"sha256": "b" * 64}, {"totals_a": {"leakage": 1.01e-9}}):
                saved.write_text(json.dumps(doc | change))
                with self.assertRaisesRegex(SystemExit, "digital loads differ"):
                    dl.main(args)
                self.assertFalse(out.exists())

    def test_cli_accepts_a_repository_relative_gds_path(self):
        dl = _load("digital-loads")
        relative = os.path.relpath(dl.GDS)
        with mock.patch.object(dl, "build", side_effect=SystemExit("stop")) as build:
            with self.assertRaisesRegex(SystemExit, "stop"):
                dl.main(["--gds", relative])
        self.assertEqual(build.call_args.args[2], dl.GDS.resolve())

    def test_shell_launcher_uses_adjacent_python_with_klayout(self):
        dl = _load("digital-loads")
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = Path(tmp) / "bin"
            bin_dir.mkdir()
            launcher = bin_dir / "klt"
            launcher.write_text('#!/bin/sh\nexec "$(dirname "$0")/python" "$@"\n')
            python = bin_dir / "python"
            python.symlink_to(sys.executable)
            link = Path(tmp) / "klt"
            link.symlink_to(launcher)
            with mock.patch.object(dl.shutil, "which", return_value=str(link)), \
                    mock.patch.object(dl.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as run:
                self.assertEqual(dl.klt_python(), python)
                run.assert_called_once_with([str(python), "-c", "import klayout.db"], capture_output=True)
                run.side_effect = [subprocess.CompletedProcess([], 1), subprocess.CompletedProcess([], 0)]
                self.assertEqual(dl.klt_python(), Path(sys.executable))

    def test_def_components_and_pins_parse_and_unplaced_is_refused(self):
        dl = _load("digital-loads")
        doc = dl.parse_def(DEF_TEXT)
        self.assertEqual((doc["design"], doc["units_per_um"], doc["declared_components"]), ("trng_digital", 1000, 4))
        self.assertEqual(doc["components"]["clkbuf_0__f_clk"], {"cell": "sky130_fd_sc_hd__buf_4", "x_um": 47.38, "y_um": 38.08,
                                                               "orientation": "FS", "status": "PLACED"})
        self.assertEqual(doc["components"]["TAP_TAPCELL_ROW_0_0"]["status"], "FIXED")
        self.assertEqual(doc["die_um"], [0.0, 0.0, 245.05, 245.05])
        shifted_die = dl.parse_def(DEF_TEXT.replace("DIEAREA ( 0 0 )", "DIEAREA ( -1000 2000 )"))
        self.assertEqual(dl.composed_bbox(shifted_die, dl.composition(FLOORPLAN)),
                         {"x0": -45.05, "x1": 201.0, "y0": 2.0, "y1": 245.05})
        pins = dl.parse_def_pins(DEF_TEXT)
        self.assertEqual(pins["clk"], {"x_um": 0.4, "y_um": 122.74, "use": "CLOCK"})
        self.assertEqual(pins["VGND"], {"x_um": 122.36, "y_um": 223.04, "use": "GROUND"})
        unplaced = DEF_TEXT.replace("+ PLACED ( 47380 38080 ) FS", "+ UNPLACED")
        with self.assertRaisesRegex(ValueError, "without a placement"):
            dl.parse_def(unplaced)
        with self.assertRaisesRegex(ValueError, "declares 4 components, parsed 3"):
            dl.parse_def(DEF_TEXT.replace("    - ANTENNA_1 sky130_fd_sc_hd__diode_2 + PLACED ( 104880 125120 ) N ;\n", ""))
        with self.assertRaisesRegex(ValueError, "PINS declares 4 pins, parsed 3"):
            dl.parse_def_pins(DEF_TEXT.replace("    - clk + NET clk", "    - clk + NET clk").replace("PINS 3 ;", "PINS 4 ;"))

    def test_composition_reproduces_the_audited_ports_and_refuses_a_wrong_recipe(self):
        dl = _load("digital-loads")
        comp = dl.composition(FLOORPLAN)
        self.assertEqual(dl.to_whole(0.4, 122.74, comp), (199.6, 122.74))
        self.assertEqual(dl.to_whole(237.5, 223.04, comp), (-37.5, 223.04))
        pins = dl.parse_def_pins(DEF_TEXT)
        iface = json.loads((REPO / "layout/trng_whole/interface.json").read_text())
        with mock.patch.object(dl, "klt_python", return_value=None):
            verified = dl.verify_placement(comp, pins, iface, FLOORPLAN, REPO / "layout/trng_whole/trng_whole.gds")
        self.assertEqual(verified["max_interface_difference_um"], 0.0)
        self.assertEqual(verified["gds"]["status"], "skipped")
        wrong = json.loads(json.dumps(FLOORPLAN))
        wrong["macros"]["digital"]["orientation"] = "none"
        with self.subTest("no mirror"), self.assertRaisesRegex(ValueError, "misses interface.json"):
            dl.verify_placement(dl.composition(wrong), pins, iface, wrong, REPO / "x.gds")
        wrong["macros"]["digital"]["origin_um"]["x"] = 201.0
        with self.subTest("shifted origin"), self.assertRaisesRegex(ValueError, "misses interface.json"):
            dl.verify_placement(dl.composition(wrong), pins, iface, wrong, REPO / "x.gds")
        wrong["macros"]["digital"]["orientation"] = "mirror_y"
        with self.subTest("unknown orientation"), self.assertRaisesRegex(ValueError, "unsupported"):
            dl.composition(wrong)
        # The GDS probe composes the same points through KLayout and must agree.
        calls = []

        def fake_probe(gds, macro, points):
            calls.append((gds, macro, points))
            return {"top": "trng_whole", "cell": "dig__trng_digital", "disp_um": [200.0, 0.0], "mirror": True, "rot": 2,
                    "dbu_um": 0.001, "points": [[200.0 - x, y] for x, y in points]}

        with mock.patch.object(dl, "gds_transform", side_effect=fake_probe):
            verified = dl.verify_placement(comp, pins, iface, FLOORPLAN, REPO / "layout/trng_whole/trng_whole.gds")
        self.assertEqual(verified["gds"]["status"], "verified")
        self.assertEqual(verified["gds"]["max_difference_um"], 0.0)
        self.assertEqual(len(calls[0][2]), 5)
        with mock.patch.object(dl, "gds_transform", return_value={"top": "t", "cell": "c", "disp_um": [0, 0], "mirror": False,
                                                                  "rot": 0, "dbu_um": 0.001, "points": [[0.0, 0.0]] * 5}):
            with self.assertRaisesRegex(ValueError, "differs from the GDS instance transform"):
                dl.verify_placement(comp, pins, iface, FLOORPLAN, REPO / "layout/trng_whole/trng_whole.gds")

    def test_instances_match_by_name_and_any_disagreement_is_refused(self):
        dl = _load("digital-loads")
        doc = dl.parse_def(DEF_TEXT)
        logic = [("sky130_fd_sc_hd__diode_2", "ANTENNA_1", {}), ("sky130_fd_sc_hd__buf_4", "clkbuf_0__f_clk", {})]
        matched, report = dl.match_instances(doc["components"], logic)
        self.assertEqual(set(matched), {"ANTENNA_1", "clkbuf_0__f_clk"})
        self.assertEqual(report["matched"], 2)
        self.assertEqual(report["omitted_physical_cells"], {"sky130_fd_sc_hd__fill_2": 1, "sky130_fd_sc_hd__tapvpwrvgnd_1": 1})
        self.assertEqual((report["unmatched_netlist"], report["placed_logic_not_in_netlist"], report["type_mismatch"]), ([], [], []))
        for bad, message in ((logic + [("sky130_fd_sc_hd__inv_1", "ghost", {})], "unmatched_netlist': ['ghost']"),
                             ([("sky130_fd_sc_hd__inv_1", "ANTENNA_1", {}), logic[1]], "'ANTENNA_1'"),
                             ([logic[0]], "'clkbuf_0__f_clk'")):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, "disagree"):
                dl.match_instances(doc["components"], bad)

    def test_supply_mapping_is_applied_once_and_rows_are_refused_not_clamped(self):
        dl = _load("digital-loads")
        mapping = dl.supply_mapping(IFACE_MIN)
        self.assertEqual((mapping["VPWR"], mapping["VGND"]), ("vdd", "vss"))
        other = IFACE_MIN | {"supply_aliases": {"VPWR": "VPWR", "VGND": "vss"}}
        with self.assertRaisesRegex(ValueError, "do not map VPWR/VGND"):
            dl.supply_mapping(other)
        rows = [{"name": "u1", "x_um": 100.0, "y_um": 10.0, "leakage_a": 1e-9, "switching_a": 2e-9},
                {"name": "u2", "x_um": -40.0, "y_um": 240.0, "leakage_a": 3e-9, "switching_a": 0.0}]
        doc = _digital_doc(rows)
        leakage = dl.load_rows(doc, "leakage")
        self.assertEqual([r["current_a"] for r in leakage], [1e-9, 3e-9])
        self.assertEqual([r["current_a"] for r in dl.load_rows(doc, "leakage+switching")][1:], [3e-9])
        self.assertAlmostEqual(dl.load_rows(doc, "leakage+switching")[0]["current_a"], 3e-9)
        self.assertAlmostEqual(dl.digital_total(doc, "leakage+switching"), 6e-9)
        for mode in ("switching", None, "Leakage"):
            with self.subTest(mode=mode), self.assertRaisesRegex(ValueError, "unknown digital load mode"):
                dl.load_rows(doc, mode, {})
        bad_cases = [
            (_digital_doc([{"name": "u1", "x_um": 100.0, "y_um": 10.0, "leakage_a": -1e-9, "switching_a": 0.0}]), "non-negative"),
            (_digital_doc([rows[0] | {"switching_a": float("nan")}]), "non-negative"),
            (_digital_doc([rows[0] | {"switching_a": True}]), "non-negative"),
            (_digital_doc([rows[0] | {"x_um": float("inf")}]), "finite coordinate"),
            (_digital_doc([rows[0] | {"supply_net": "VPWR", "ground_net": "vss"}]), "not mapped to vdd/vss"),
            (_digital_doc([rows[0] | {"ground_net": "VGND"}]), "not mapped to vdd/vss"),
            (_digital_doc([rows[0] | {"x_um": 300.0, "y_um": 10.0}]), "outside the digital macro"),
            (_digital_doc([]), "no digital load rows"),
        ]
        for bad, message in bad_cases:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                dl.load_rows(bad, "leakage+switching", bad["placement"]["bbox_whole_um"])

    def test_per_instance_switching_prices_every_picojoule_once(self):
        experiment = _load("digital-switching")
        lib = experiment.parse_liberty("""
            library(test) {
                cell(flop) {
                    ff(IQ, IQ_N) {}
                    pin(CLK) { direction : input; capacitance : 0.25;
                        internal_power() {
                            rise_power(t) { index_1("0.01,0.02,0.05,0.12"); values("0,0,0,0.03"); }
                            fall_power(t) { index_1("0.01,0.02,0.05,0.12"); values("0,0,0,0.02"); }
                        }
                    }
                    pin(Q) { direction : output;
                        internal_power() { related_pin : CLK;
                            rise_power(t) {
                                index_1("0.010000,0.023051,0.053133,0.122475");
                                index_2("0.000500,0.001337404");
                                values("0.0184887,0.0200070", "0.0185389,0.0200505",
                                       "0.0186377,0.0201586", "0.0181722,0.0196628");
                            }
                        }
                    }
                }
                cell(sink) { pin(A) { direction : input; capacitance : 0.000500;
                    internal_power() { rise_power(t) { index_1("0.01,0.02,0.05,0.12"); values("0,0,0,0.01"); } } } }
            }""")
        instances = [("flop", "ff", {"CLK": "clk", "Q": "q"}), ("sink", "load", {"A": "q"})]
        activity = {"clk": {"rise": 1, "fall": 1}, "q": {"rise": 1}}
        total = experiment.estimate(instances, {}, activity, lib, 2.0)
        attributed = experiment.estimate(instances, {}, activity, lib, 2.0, per_instance=True)
        self.assertEqual({k: attributed[k] for k in total}, total)
        by_instance = attributed["by_instance_pj"]
        # clk has no routed driver: its pin charging is external, its input energy is the flop's.
        self.assertAlmostEqual(attributed["external_driver_pj"]["pin_charging"], 1.0)
        self.assertAlmostEqual(by_instance["ff"]["input"], 0.05)
        self.assertAlmostEqual(by_instance["ff"]["pin_charging"], 0.002)
        self.assertAlmostEqual(by_instance["ff"]["flop_output"], 0.0181722)
        self.assertAlmostEqual(by_instance["load"]["input"], 0.01)
        for kind in experiment.KINDS:
            self.assertAlmostEqual(sum(k[kind] for k in by_instance.values()) + attributed["external_driver_pj"][kind],
                                   total["by_kind_pj"][kind])
        self.assertEqual(set(by_instance), {"ff", "load"})

    def test_committed_loads_bind_to_the_estimates_and_the_placement(self):
        dl = _load("digital-loads")
        doc = json.loads((IR / "digital-loads.json").read_text())
        self.assertTrue(doc["level"].startswith("ESTIMATE"))
        self.assertEqual(doc["point"], "ff/125C/1.98V")
        self.assertEqual(doc["view"]["liberty_corner"], "ff_100C_1v95")
        self.assertEqual((doc["view"]["dT_K"], doc["view"]["dV_V"]), (-25.0, -0.03))
        self.assertIn("expected to underestimate leakage", doc["correspondence"]["leakage"])
        self.assertIn("no guaranteed minimum for reset-held W1", doc["correspondence"]["leakage"])
        inst = doc["instances"]
        self.assertEqual((inst["routed_netlist_instances"], inst["def_components"], inst["matched"]), (2321, 8605, 2321))
        self.assertEqual(sum(inst["omitted_physical_cells"].values()), 6284)
        self.assertEqual((inst["type_mismatch"], inst["unmatched_netlist"], inst["placed_logic_not_in_netlist"]), ([], [], []))
        for name in ("def", "routed_netlist", "interface", "floorplan", "gds"):
            self.assertEqual(doc["sources"][name]["sha256"], R.sha256_file(REPO / doc["sources"][name]["path"]), name)
        self.assertEqual(doc["sources"]["routed_netlist"]["sha256"], R.sha256_file(REPO / "layout/trng_digital/trng_digital.routed.v"))
        ver = doc["placement"]["verification"]
        self.assertEqual(ver["gds"]["status"], "verified")
        self.assertEqual(ver["max_interface_difference_um"], 0.0)
        self.assertEqual(ver["gds"]["max_difference_um"], 0.0)
        self.assertEqual({p["pin"] for p in ver["ports"]}, {"clk", "rst_n", "VPWR", "VGND"})
        self.assertEqual(doc["supply_mapping"]["VPWR"], "vdd")
        self.assertEqual(doc["supply_mapping"]["VGND"], "vss")
        # Every routed instance once, at its mirrored DEF position, inside the macro.
        names = [r["name"] for r in doc["loads"]]
        self.assertEqual(len(set(names)), 2321)
        routed = _load("digital-switching").parse_netlist((REPO / "layout/trng_digital/trng_digital.routed.v").read_text())[0]
        self.assertEqual(sorted(names), sorted(n for _, n, _ in routed))
        bbox = doc["placement"]["bbox_whole_um"]
        for r in doc["loads"]:
            self.assertAlmostEqual(r["x_um"], round(200.0 - r["x_local_um"], 3))
            self.assertEqual(r["y_um"], r["y_local_um"])
            self.assertTrue(bbox["x0"] <= r["x_um"] <= bbox["x1"] and bbox["y0"] <= r["y_um"] <= bbox["y1"], r["name"])
            self.assertEqual((r["supply_net"], r["ground_net"]), ("vdd", "vss"))
            self.assertGreaterEqual(r["switching_a"], 0.0)
        # The placed totals are the two committed estimates at the mapped view.
        record = json.loads((IR.parent / "records/20261228-050024-2017a231.json").read_text())["reduction"]
        lib = record["sampler_vs_digital"]["digital_leakage_liberty"]["views"]["ff_100C_1v95"]
        switching = record["sampler_vs_digital"]["digital_switching_power"]["estimate"]
        self.assertAlmostEqual(doc["totals_a"]["leakage"], lib["leakage_nw"] * 1e-9 / lib["vdd_v"])
        self.assertAlmostEqual(doc["leakage"]["views"]["ff_100C_1v95"]["leakage_nw"], lib["leakage_nw"])
        for component in ("leakage", "switching"):
            self.assertTrue(replay_equal(sum(r[component + "_a"] for r in doc["loads"]), doc["totals_a"][component]))
        sv = doc["switching"]["selected_view"]
        self.assertAlmostEqual(sv["power_uw"], switching["views"]["ff_100C_1v95"]["power_uw"])
        self.assertAlmostEqual(sv["power_uw"] * 1e-6 / lib["vdd_v"], doc["totals_a"]["switching"]
                               + sv["unattributed_external_driver_a"] - sv["held_at_zero_total_a"])
        self.assertEqual(doc["switching"]["testbench_sha256"], switching["testbench_sha256"])
        self.assertEqual(doc["switching"]["activity"], switching["activity"])
        self.assertLess(doc["totals_a"]["leakage"], 2e-5)
        self.assertLess(doc["totals_a"]["switching"], 1e-6)
        rows = dl.load_rows(doc, "leakage")
        self.assertEqual(len(rows), 2321)
        self.assertTrue(replay_equal(R.DIGITAL.digital_total(doc, "leakage"), doc["totals_a"]["leakage"]))
        with self.assertRaisesRegex(ValueError, "derived for 'ff/125C/1.98V'"):
            R.digital_load_rows(doc, "leakage", R.select_point(TABLE, "tt/27C/1.80V", "w1"))

    def test_nondefault_pvt_point_identity_and_signed_leakage_offsets(self):
        doc = json.loads((IR / "digital-loads.json").read_text())
        nominal = R.select_point(TABLE, "tt:27:1.80", "w1")
        point = PVT.parse_point("tt:27:1.8")
        self.assertEqual(PVT.format_point(*point), nominal["point"])
        view = PVT.deck_row(*point) | {"temperature_c": 25.0, "vdd_v": 1.8}
        genuine = _nominal_digital_doc(doc)
        self.assertEqual((genuine["view"]["temperature_c"], genuine["view"]["vdd_v"]), (25.0, 1.8))
        for label in (nominal["point"], "tt/27C/1.8V"):
            nominal_loads = genuine | {"point": label}
            rows = R.digital_load_rows(nominal_loads, "leakage", nominal)
            self.assertEqual(len(rows), 2321)
        self.assertAlmostEqual(sum(r["current_a"] for r in rows) * 1e9, 5.8011, places=4)
        # Nominal headers on the fast-corner rows are not nominal loads.
        relabelled = doc | {k: genuine[k] for k in ("point", "process", "temperature_c", "supply_v", "view")}
        with self.assertRaisesRegex(ValueError, "leakage rows do not sum"):
            R.digital_load_rows(relabelled, "leakage", nominal)
        with self.assertRaisesRegex(ValueError, "switching rows were priced at 'ff_100C_1v95'"):
            R.digital_load_rows(genuine | {"switching": doc["switching"]}, "leakage", nominal)
        prose = R.DIGITAL.load_correspondence(point, view, (0, 20000))
        self.assertIn("priced at the view's 1.8 V over", prose["switching"])
        with self.assertRaisesRegex(ValueError, "derived for"):
            R.digital_load_rows(nominal_loads | {"supply_v": 1.98}, "leakage", nominal)
        with self.assertRaisesRegex(ValueError, "mapped Liberty view"):
            R.digital_load_rows(nominal_loads | {"view": doc["view"]}, "leakage", nominal)
        for name, expected in (
                ("tt:-40:1.62", ("tt corner", "65 K warmer", "0.18 V higher", "overestimate leakage")),
                ("tt:27:1.80", ("tt corner", "2 K cooler", "same voltage", "underestimate leakage")),
                ("tt:-40:1.98", ("tt corner", "65 K warmer", "0.18 V lower", "opposing temperature and voltage")),
                ("ss:-40:1.62", ("ss corner", "same temperature", "0.02 V lower", "underestimate leakage"))):
            with self.subTest(point=name):
                case = PVT.parse_point(name)
                text = R.DIGITAL.leakage_correspondence(case, PVT.deck_row(*case))
                for phrase in expected:
                    self.assertIn(phrase, text)


def _nominal_digital_doc(committed):
    """The genuine tt:27:1.80 load file: the committed placement with that run's
    view headers, per-cell leakage and per-instance switching currents."""
    fx = json.loads((REPO / "sim/tests/fixtures/digital-loads.tt-27C-1.80V.json").read_text())
    loads = [r | {"leakage_a": fx["leakage_a_by_cell"][r["cell"]], "switching_a": fx["switching_a"].get(r["name"], 0.0)}
             for r in committed["loads"]]
    return committed | fx["header"] | {"loads": loads,
                                       "switching": committed["switching"] | {"selected_view": fx["selected_view"]}}


class DigitalLoadedScenario(unittest.TestCase):
    """``run-ir.py --digital-loads``: the rows reach the solver's current model
    beside the analog loads, the reconciliation carries the estimate apart from
    the measurement, and a placement or mapping error is refused."""

    def _solver(self, responses):
        def solve(spec_path, gds=None):
            raw = json.loads(gzip.decompress(responses[spec_path.name.removeprefix("spec.").removesuffix(".json")].read_bytes()))
            raw["provenance"]["spec"]["content_hash"] = R.sha256_file(spec_path, prefix=True)
            return raw
        return solve

    def test_rows_reach_the_spec_and_the_reconciliation_separates_the_estimate(self):
        doc = json.loads((IR / "digital-loads.json").read_text())
        responses = {"pads-only.measured": IR / "response.pads-only.measured.json.gz",
                     "measured-loads.digital-leakage": IR / "response.measured-loads.digital-leakage.json.gz"}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(R, "klt_power", side_effect=self._solver(responses)):
            out = Path(tmp)
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(R.main([str(out), "--no-em", "--no-response", "--digital-loads", str(IR / "digital-loads.json")]), 0)
            spec = json.loads((out / "spec.measured-loads.digital-leakage.json").read_text())
            summary = json.loads((out / "summary.measured-loads.digital-leakage.json").read_text())
            self.assertEqual(spec["max_ir_iterations"], 4000)
            inst = spec["current_model"]["instances"]
            self.assertEqual(len(inst), 20 + 2321)
            self.assertEqual([i["name"] for i in inst[20:]], [r["name"] for r in doc["loads"]])
            self.assertTrue(all(i["supply_net"] == "vdd" and i["ground_net"] == "vss" for i in inst[20:]))
            digital = summary["loads"]["digital"]
            self.assertTrue(digital["modelled"])
            self.assertFalse(digital["measured"])
            self.assertEqual(digital["mode"], "leakage")
            self.assertEqual(digital["instance_count"], 2321)
            self.assertEqual(digital["source"]["sha256"], R.sha256_file(IR / "digital-loads.json"))
            self.assertEqual(digital["source"]["path"], "sim/post-layout-whole-block/ir/digital-loads.json")
            self.assertAlmostEqual(digital["current_a"], doc["totals_a"]["leakage"])
            self.assertEqual(digital["switching_a"], 0.0)
            self.assertEqual(summary["reconciliation"]["rails"]["vdd"]["digital_estimate_a"], digital["current_a"])
            self.assertAlmostEqual(summary["reconciliation"]["rails"]["vdd"]["attached_minus_measured_a"],
                                   digital["current_a"], delta=1e-12)
            rails = summary["reconciliation"]["rails"]
            self.assertIsNone(rails["vss"]["attached_minus_measured_a"])
            self.assertEqual(rails["vss"]["expected_a"], summary["reconciliation"]["vss"]["expected_return_a"])
            for rail in rails.values():
                self.assertAlmostEqual(rail["attached_minus_expected_a"], 0.0, delta=1e-12)
            self.assertAlmostEqual(summary["reconciliation"]["vss"]["attached_a"], summary["reconciliation"]["vss"]["expected_return_a"], delta=1e-12)
            self.assertEqual(summary["unsolved_current_a"], 0.0)
            self.assertEqual(summary["load_case"]["status"], "measured analog loads + ESTIMATED digital loads")
            self.assertEqual(digital["snap_resolution"]["vdd"]["instances"], 2321)
            self.assertLess(digital["snap_resolution"]["vss"]["max_um"], 25.0)
            inj = summary["injection_check"]["nets"]["vss"]
            self.assertLess(inj["l1_fraction_of_instance_current"], 0.01)
            self.assertAlmostEqual(inj["instance_current_a"], inj["solver_injection_a"])
            for net in ("vdd", "vss"):
                self.assertLess(summary["independent_checks"][net]["kcl_max_residual_a"], 1e-9)
                self.assertLess(abs(summary["independent_checks"][net]["path"]["difference_v"]), 1e-6)
            self.assertIn(summary["em_verdict"]["status"], ("pass_partial", "not_checked"))
            self.assertIn("ESTIMATE", digital["level"])
            # The committed run of this scenario is the same solve.
            committed = json.loads((IR / "summary.measured-loads.digital-leakage.json").read_text())
            for key in ("worst_case_droop_mv", "node_count", "edge_count", "island_count"):
                self.assertEqual(summary[key], committed[key], key)
            self.assertEqual(summary["loads"]["digital"]["snap_resolution"], committed["loads"]["digital"]["snap_resolution"])

    def test_mapping_placement_and_point_errors_are_refused_before_solving(self):
        base = json.loads((IR / "digital-loads.json").read_text())
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(R, "klt_power") as solve:
            out = Path(tmp)
            bad = json.loads(json.dumps(base))
            bad["loads"][0]["supply_net"] = "VPWR"
            path = out / "vpwr.json"
            path.write_text(json.dumps(bad))
            with contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(ValueError, "not mapped to vdd/vss"):
                R.main([str(out / "a"), "--no-em", "--no-response", "--digital-loads", str(path)])
            wrong_point = out / "point.json"
            wrong_point.write_text(json.dumps(base | {"point": "ff/-40C/1.98V"}))
            with contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(ValueError, "derived for"):
                R.main([str(out / "b"), "--no-em", "--no-response", "--digital-loads", str(wrong_point)])
            # Dropping the mirror and widening the advertised box cannot shift
            # the DEF positions or enlarge the real composed macro.
            moved = json.loads(json.dumps(base))
            for r in moved["loads"]:
                r["x_um"] = r["x_local_um"]
            moved["placement"]["bbox_whole_um"]["x1"] = 245.05
            path = out / "moved.json"
            path.write_text(json.dumps(moved))
            with self.assertRaisesRegex(ValueError, "outside the digital macro"):
                R.main([str(out / "c"), "--no-em", "--no-response", "--digital-loads", str(path)])
            widened = base["placement"] | {"bbox_whole_um": moved["placement"]["bbox_whole_um"]}
            path.write_text(json.dumps(base | {"placement": widened}))
            with self.assertRaisesRegex(ValueError, "bounding box differs"):
                R.main([str(out / "c2"), "--no-em", "--digital-loads", str(path)])
            # A mirrored position can still be wrong inside the authentic box.
            inside = json.loads(json.dumps(base))
            inside["loads"][0]["x_um"] += 1.0
            path.write_text(json.dumps(inside))
            with self.assertRaisesRegex(ValueError, "differs from composed DEF position"):
                R.main([str(out / "c3"), "--no-em", "--digital-loads", str(path)])
            solve.assert_not_called()
            self.assertFalse(list(out.rglob("spec.*")))

    def test_switching_scenario_reconciles_against_its_own_currents(self):
        base = json.loads((IR / "digital-loads.json").read_text())
        responses = {"pads-only.measured": IR / "response.pads-only.measured.json.gz",
                     "measured-loads.digital-leakage": IR / "response.measured-loads.digital-leakage.json.gz",
                     "measured-loads.digital-leakage-switching": IR / "response.measured-loads.digital-leakage-switching.json.gz"}
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            # The switching scenario on its own solver output reconciles; on the
            # leakage-only output the missing switching current is visible in the
            # reconciliation, not hidden.
            for tag, maps in (("d", responses), ("d2", responses | {"measured-loads.digital-leakage-switching":
                                                                     responses["measured-loads.digital-leakage"]})):
                with mock.patch.object(R, "klt_power", side_effect=self._solver(maps)), contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(R.main([str(out / tag), "--no-em", "--no-response", "--digital-loads",
                                             str(IR / "digital-loads.json"), "--digital-mode", "leakage+switching"]), 0)
            summary = json.loads((out / "d/summary.measured-loads.digital-leakage-switching.json").read_text())
            self.assertEqual(summary["loads"]["digital"]["mode"], "leakage+switching")
            self.assertAlmostEqual(summary["loads"]["digital"]["switching_a"], base["totals_a"]["switching"])
            self.assertAlmostEqual(summary["reconciliation"]["rails"]["vdd"]["attached_minus_expected_a"], 0.0, delta=1e-12)
            short = json.loads((out / "d2/summary.measured-loads.digital-leakage-switching.json").read_text())
            self.assertAlmostEqual(short["reconciliation"]["rails"]["vdd"]["attached_minus_expected_a"],
                                   -base["totals_a"]["switching"], delta=1e-9)
            with contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(SystemExit, "W1 distributed case only"):
                R.main([str(out / "e"), "--no-em", "--no-response", "--digital-loads", str(IR / "digital-loads.json"),
                        "--sampler-placement", "port"])

    def test_em_finding_is_saved_before_exit_even_without_raw_response(self):
        case = "measured-loads.digital-leakage-switching"
        archived = self._solver({"pads-only.measured": IR / "response.pads-only.measured.json.gz",
                                 case: IR / f"response.{case}.json.gz"})

        def solver(args, **kwargs):
            raw = archived(Path(args[3]))
            if "pads-only" in args[3]:
                return subprocess.CompletedProcess(args, 0, stdout=json.dumps(raw))
            em = raw["em_verdict"]
            vss = next(n for n in em["nets"] if n["net"] == "vss")
            # More than the historical five-edge preview. Keep the entire finding.
            edges = [dict(vss["worst_case"], edge_id=f"e{i}", status="fail") for i in range(6)]
            vss.update(status="fail", fail_count=len(edges), failing_edges=edges)
            em.update(status="fail", fail_count=len(edges))
            raw["status"] = "fail"
            return subprocess.CompletedProcess(args, 3, stdout=json.dumps(raw))

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(R.subprocess, "run", side_effect=solver), \
                contextlib.redirect_stdout(io.StringIO()) as stdout:
            args = [tmp, "--no-em", "--no-response", "--digital-loads", str(IR / "digital-loads.json"),
                    "--digital-mode", "leakage+switching"]
            self.assertEqual(R.main(args), 3)
            result = json.loads(stdout.getvalue().splitlines()[-1])
            summary = json.loads((Path(tmp) / f"summary.{case}.json").read_text())
            self.assertEqual(result["em"], "fail")
            self.assertAlmostEqual(result["worst_case_droop_mv"], 28.025933368)
            self.assertEqual(summary["worst_case_droop_mv"], result["worst_case_droop_mv"])
            self.assertIsNone(summary["response_sha256"])
            self.assertEqual(summary["em_verdict"]["fail_count"], 6)
            self.assertEqual(len(_load("record-308").scenario_em(summary)["failing_edges"]), 6)

    def test_finding_exit_cannot_promote_a_passing_or_stale_report(self):
        with gzip.open(IR / "response.measured-loads.json.gz", "rt") as stream:
            raw = json.load(stream)
        result = subprocess.CompletedProcess([], 3, stdout=json.dumps(raw))
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(R.subprocess, "run", return_value=result):
            with self.assertRaisesRegex(ValueError, "disagrees with EM status"):
                R.run_case(Path(tmp), "bad", {})
            raw["status"] = raw["em_verdict"]["status"] = "fail"
            result.stdout = json.dumps(raw)
            with self.assertRaisesRegex(ValueError, "inconsistent EM failure count"):
                R.run_case(Path(tmp), "bad", {})
            raw["em_verdict"]["fail_count"] = 1
            raw["em_verdict"]["nets"][0].update(status="fail", fail_count=1, failing_edges=[{"edge_id": "e0"}])
            result.stdout = json.dumps(raw)
            with self.assertRaisesRegex(ValueError, "spec hash mismatch"):
                R.run_case(Path(tmp), "bad", {})
            self.assertFalse((Path(tmp) / "response.bad.json.gz").exists())

    def test_bounded_digital_run_keeps_load_injections_and_convergence_evidence(self):
        case = "measured-loads.digital-leakage"
        archived_solver = self._solver({"pads-only.measured": IR / "response.pads-only.measured.json.gz",
                                        case: IR / f"response.{case}.json.gz"})

        def solver(spec_path):
            raw = archived_solver(spec_path)
            if spec_path.name != f"spec.{case}.json":
                return raw
            ir_map = raw["ir_drop_map"]
            failed = [i for n in ir_map["nets"] if n["net"] in ("vdd", "vss")
                      for i in n["islands"] if i["current_a"]]
            for island in failed:
                island.update(solved=False, unsolved_reason="not_converged", iterations=1, residual=0.5,
                              worst_case_droop_mv=None, worst_case_node_id=None, pad_current_a=None)
                for node in island["nodes"]:
                    node.update(voltage_v=None, droop_mv=None)
            ir_map["unsolved_current_a"] = sum(i["current_a"] for i in failed)
            raw["warnings"].extend(f"{i['island_id']}: not solved (not_converged)" for i in failed)
            return raw

        with (tempfile.TemporaryDirectory() as tmp, mock.patch.object(R, "klt_power", side_effect=solver),
              contextlib.redirect_stdout(io.StringIO()) as stdout):
            self.assertEqual(R.main([tmp, "--no-em", "--no-response", "--max-ir-iterations", "1",
                                     "--digital-loads", str(IR / "digital-loads.json")]), 0)
            summary = json.loads((Path(tmp) / f"summary.{case}.json").read_text())
            result = json.loads(stdout.getvalue().splitlines()[-1])
            self.assertEqual(result["unsolved_loaded_islands"], {"vdd#0": "not_converged", "vss#0": "not_converged"})
            self.assertAlmostEqual(summary["unsolved_current_a"], 0.000602480878, delta=1e-12)
            self.assertNotIn("vdd", summary["independent_checks"])
            self.assertIn("vddr1", summary["independent_checks"])
            self.assertTrue(any("not_converged" in w for w in summary["warnings_unsolved"]))
            self.assertLess(summary["injection_check"]["nets"]["vdd"]["l1_fraction_of_instance_current"], 0.01)
            with self.assertRaisesRegex(ValueError, "not accounted for"):
                R.check_unsolved_current(summary["ir_drop_nets"], summary["unsolved_current_a"] + 1e-6)
            vdd = next(n for n in summary["ir_drop_nets"] if n["net"] == "vdd")
            vdd["islands"][0]["unsolved_reason"] = "no_pad"
            with self.assertRaisesRegex(ValueError, r"vdd#0 \(no_pad\)"):
                R.check_unsolved_current(summary["ir_drop_nets"], summary["unsolved_current_a"])

    def test_incomplete_inventory_and_stale_totals_are_rejected_before_solving(self):
        original = (IR / "digital-loads.json").read_text()
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(R, "klt_power") as solve:
            root = Path(tmp)
            path = root / "loads.json"
            for change, message in (
                    (lambda d: d.update(loads=d["loads"][:1]), "names or cell types"),
                    (lambda d: d["loads"].__setitem__(0, d["loads"][1]), "duplicate"),
                    (lambda d: d["loads"][0].update(name="unknown"), "names or cell types"),
                    (lambda d: d["loads"][0].update(cell="unknown"), "names or cell types"),
                    (lambda d: d["instances"].update(matched=1), "inventory"),
                    (lambda d: d["loads"][0].update(leakage_a=1.0), "current totals"),
                    (lambda d: d["totals_a"].update(switching=0.0), "current totals"),
                    (lambda d: d["totals_a"].update({"leakage+switching": 0.0}), "current totals")):
                doc = json.loads(original)
                change(doc)
                path.write_text(json.dumps(doc))
                with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                    R.main([str(root / "out"), "--digital-loads", str(path)])
            solve.assert_not_called()
            self.assertFalse(list((root / "out").glob("spec.*")))

    def test_nearest_node_grid_matches_a_brute_force_search(self):
        import random
        rng = random.Random(308)
        pts = [(rng.uniform(-45, 200), rng.uniform(0, 245), "vdd#0", f"n{k}") for k in range(400)]
        pts += [(99.0, 100.0, "vdd#1", "t0"), (101.0, 100.0, "vdd#0", "t1")]
        grid = R._Grid(pts)
        for _ in range(300):
            x, y = rng.uniform(-60, 215), rng.uniform(-10, 255)
            d, j = grid.nearest(x, y)
            bd, bj = min((math.hypot(x - p[0], y - p[1]), k) for k, p in enumerate(pts))
            self.assertEqual((d, j), (bd, bj))
        self.assertEqual(grid.nearest(100.0, 100.0), (1.0, 400))  # an exact tie: first in extraction order
        self.assertEqual(grid.nearest(100.6, 100.0), (0.4000000000000057, 401))


class CommittedEvidence(unittest.TestCase):
    def test_publication_rejects_changed_censuses_and_private_responses(self):
        producer = _load("record-308")
        with tempfile.TemporaryDirectory() as tmp:
            work, out = Path(tmp) / "ir", Path(tmp) / "record"
            shutil.copytree(IR, work)
            args = ["--ir-dir", str(work), "--out-dir", str(out)]
            bridge = work / "bridge-check.json"
            original_bridge = bridge.read_text()
            bridge.write_text(json.dumps(json.loads(original_bridge) | {"dac_bridge_loaded_output_charge_c": 0}))
            with self.assertRaisesRegex(ValueError, "loaded control"):
                producer.main(args)
            bridge.write_text(original_bridge)
            for name in ("summary.pads-only.measured.json", "summary.pads-only.full-stack.json"):
                path = work / name
                original = path.read_bytes()
                path.write_bytes(original + b"\n")
                with self.subTest(name=name), self.assertRaisesRegex(ValueError, "contact classification inputs"):
                    producer.main(args)
                path.write_bytes(original)
            response = work / "response.measured-loads.json.gz"
            data = json.loads(gzip.decompress(response.read_bytes()))
            data["file"] = "/foreign-client/private/layout.gds"
            response.write_bytes(gzip.compress(json.dumps(data).encode()))
            with self.assertRaisesRegex(ValueError, "client-local"):
                producer.main(args)
            self.assertFalse(out.exists())

    def test_em_markdown_uses_the_solved_edge_and_missing_role(self):
        producer = _load("record-308")
        doc = json.loads((IR.parent / "records/20261227-222208-99931183.json").read_text())
        reduction = doc["reduction"]
        reduction["sampler_vs_digital"]["bridge_check"] = json.loads((IR / "bridge-check.json").read_text())
        limits = reduction["em"]["limits"]
        del limits["limits"]["via"]
        limits["roles_without_limit"] = ["via"]
        em = reduction["ir"]["measured_loads_met1_5"]["em"]
        em.update(checked_edge_count=15443, unchecked_edge_count=4848,
                  unchecked_reasons={"missing_current_limit": 3756, "unavailable_branch_current": 1092},
                  worst_edge={"net": "vss", "kind": "metal", "edge_id": "e1524", "island_id": "vss#0",
                              "layer": "met1", "current_a": 2.361685e-6, "current_limit_a": 126e-6})
        for entry in em["utilization_by_net"].values():
            entry["via"] = None
        em["utilization_by_net"]["vdd"]["via"] = dict(layer="via2", current_a=223.1e-6,
                                                       current_limit_a=480e-6, utilization=223.1/480)
        md = producer.render_md(doc)
        self.assertIn("Roles without a limit in this stack: via.", md)
        self.assertIn("role `via2`: 223.1 uA of 480 uA (46.5%)", md)
        self.assertIn("vss metal edge `e1524`", md)
        self.assertIn("4848 unchecked (missing current limit: 3756, unavailable branch current: 1092)", md)
        self.assertNotIn("via 0.29", md)
        reduction["em"]["limits"] = None
        em["worst_edge"] = None
        self.assertIn("No edge had a checked current limit", producer.render_md(doc))

    def test_each_full_period_row_names_its_own_backend_and_transient(self):
        producer = _load("record-308")
        record = json.loads((IR.parent / "records/20261228-041434-f961791d.json").read_text())
        points = record["reduction"]["active_power"]["points"]
        points[0].update(backend="local", step_ps=50, transient={"kind": "tran", "args": "50p 20321n"})
        md = producer.render_md(record)
        for point in points:
            row = next(line for line in md.splitlines() if
                       line.startswith(f"| {point['process']} / {point['temp_c']:g} C / {point['vdd_v']:g} V |"))
            self.assertIn(f"{point['backend']} (tran {point['step_ps']}p 20321n)", row)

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

    def test_record_publishes_verified_inputs_and_preserves_them_on_collision(self):
        producer = _load("record-308")
        # Substitute only the PDK-dependent leakage and switching estimates.
        record = json.loads((IR.parent / "records/20261227-204656-5245fb35.json").read_text())
        leakage = record["reduction"]["sampler_vs_digital"]["digital_leakage_liberty"]
        run = subprocess.run
        switching = json.loads((IR / "digital-switching.json").read_text())

        loads = json.loads((IR / "digital-loads.json").read_text())

        def with_leakage(args, **kwargs):
            if args[:2] == [sys.executable, str(IR / "digital-leakage.py")]:
                return subprocess.CompletedProcess(args, 0, stdout=json.dumps(leakage))
            if args[:2] == [sys.executable, str(IR / "digital-switching.py")]:
                return subprocess.CompletedProcess(args, 0, stdout=json.dumps(switching))
            if args[:2] == [sys.executable, str(IR / "digital-loads.py")]:
                return subprocess.CompletedProcess(args, 0, stdout=json.dumps(loads))
            return run(args, **kwargs)

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(subprocess, "run", side_effect=with_leakage):
            ir_dir, out = Path(tmp) / "ir", Path(tmp) / "records"
            shutil.copytree(IR, ir_dir)
            # Same solve, different gzip bytes. One additional input exists
            # only in this run, alongside an unrelated file that must be ignored.
            response = ir_dir / "response.measured-loads.json.gz"
            response.write_bytes(gzip.compress(gzip.decompress(response.read_bytes()), mtime=1))
            summary_path = ir_dir / "summary.measured-loads.json"
            summary_path.write_text(json.dumps(json.loads(summary_path.read_text())
                                               | {"response_sha256": R.sha256_file(response)}))
            (ir_dir / "active-period.json").write_text("[]")
            (ir_dir / "unrelated.json").write_text("{}")
            # Replay the old W1 ground model on the current, hash-bound load file.
            old_bundle = IR.parent / "records/20261228-070702-9ebdb15c.inputs"
            archived = old_bundle / "summary.measured-loads.digital-leakage.json"
            current = ir_dir / archived.name
            summary = json.loads(current.read_text())
            summary["reconciliation"] = json.loads(archived.read_text())["reconciliation"]
            current.write_text(json.dumps(summary))
            for case, config in producer.SCENARIOS.items():
                if config.get("optional"):
                    (ir_dir / f"summary.{case}.json").unlink()
            rid = "fresh-inputs"
            args = ["--ir-dir", str(ir_dir), "--out-dir", str(out), "--record-id", rid,
                    "--timestamp", record["timestamp_utc"]]

            with self.assertRaisesRegex(ValueError, "contact classification inputs"):
                producer.main(args)
            self.assertFalse(out.exists())
            # Only the gzip header changed. Bind this fixture to those bytes.
            contact_path = ir_dir / "island-contacts.json"
            contacts = json.loads(contact_path.read_text())
            contacts["input_sha256"][response.name] = R.sha256_file(response)
            contact_path.write_text(json.dumps(contacts))

            # A bad copy must fail before either record file is published.
            copy = shutil.copy2

            def damaged_copy(src, dest):
                copy(src, dest)
                if src.name == response.name:
                    dest.write_bytes(b"damaged")

            with mock.patch.object(shutil, "copy2", side_effect=damaged_copy):
                with self.assertRaisesRegex(ValueError, "staged artifact hash mismatch"):
                    producer.main(args)
            self.assertEqual(list(out.iterdir()), [])

            self.assertEqual(producer.main(args), 0)
            rec = json.loads((out / f"{rid}.json").read_text())
            md = (out / f"{rid}.md").read_text()
            self.assertIn("met1-met5 (analog only 6/18 islands solved (no_pad)", rec["claim"])
            self.assertIn("li1+mcon (analog only not run, leakage not run, leakage+switching not run)", rec["claim"])
            self.assertIn("**Full stack with loads.** not run", md)
            self.assertNotIn("on both stacks", rec["claim"])
            reconciliation = rec["reduction"]["ir"]["digital_loaded_met1_5_leakage"]["reconciliation"]
            self.assertEqual(reconciliation["rails"]["vss"]["expected_a"], reconciliation["vss"]["expected_return_a"])
            self.assertAlmostEqual(reconciliation["rails"]["vdd"]["attached_minus_expected_a"], 0.0, delta=1e-12)
            self.assertIn("No complete full-period measurement", md)
            self.assertNotIn("Each full-period run", md)
            self.assertNotIn("20321n", md)
            self.assertNotIn("full-period analog currents", rec["level"])
            inventory = rec["artifact_sha256"]
            self.assertEqual(set(rec["artifacts"]), set(inventory))
            self.assertEqual({Path(k).name for k in inventory}, {p.name for p in producer.input_files(ir_dir)})
            self.assertIn(f"{rid}.inputs/active-period.json", inventory)
            self.assertNotIn(f"{rid}.inputs/unrelated.json", inventory)
            fresh_sha = R.sha256_file(response)
            self.assertNotEqual(fresh_sha, R.sha256_file(IR / response.name))
            self.assertEqual(rec["reduction"]["inputs"]["response_measured_loads_sha256"], fresh_sha)
            self.assertEqual(inventory[f"{rid}.inputs/{response.name}"], fresh_sha)
            for rel, digest in inventory.items():
                self.assertEqual(R.sha256_file(ir_dir / Path(rel).name), digest)
            for scenario in rec["reduction"]["ir"].values():
                if isinstance(scenario, dict) and "spec" in scenario:
                    spec = scenario["spec"]
                    self.assertEqual(inventory[spec["path"]], spec["sha256"])

            pair = [out / (rid + ext) for ext in (".md", ".json")]
            before = [R.sha256_file(p) for p in pair]
            (ir_dir / "active-period.json").write_text("[]\n")
            self.assertNotEqual(producer.main(args), 0)
            self.assertEqual([R.sha256_file(p) for p in pair], before)
            ir_dir.rename(Path(tmp) / "moved-solve")
            for rel, digest in inventory.items():
                self.assertEqual(R.sha256_file(out / rel), digest)

    def test_retry_without_response_cannot_mint_using_the_previous_load(self):
        producer = _load("record-308")
        # Replay the network fixture for both solves. The external solver
        # reports the spec it was given, just as klt power does.
        with gzip.open(IR / "response.measured-loads.json.gz", "rt") as f:
            raw = json.load(f)

        def solver(spec):
            raw["provenance"]["spec"]["content_hash"] = R.sha256_file(spec, prefix=True)
            return raw

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(R, "klt_power", side_effect=solver):
            ir_dir, out = Path(tmp) / "ir", Path(tmp) / "records"
            shutil.copytree(IR, ir_dir)
            args = [str(ir_dir), "--no-em"]
            response = ir_dir / "response.measured-loads.json.gz"
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(R.main([*args, "--point", "tt/-40C/1.62V"]), 0)
                previous = response.read_bytes()
                self.assertEqual(R.main([*args, "--no-response"]), 0)
            self.assertFalse(response.exists())
            self.assertFalse((ir_dir / "response.pads-only.measured.json.gz").exists())
            mint = ["--ir-dir", str(ir_dir), "--out-dir", str(out)]
            with self.assertRaisesRegex(FileNotFoundError, "response.measured-loads"):
                producer.main(mint)
            # Restoring the stale gzip alongside the new summary still fails.
            response.write_bytes(previous)
            with self.assertRaisesRegex(ValueError, "retained response"):
                producer.main(mint)
            summary_path = ir_dir / "summary.measured-loads.json"
            summary = json.loads(summary_path.read_text())
            del summary["response_sha256"]  # Legacy summaries omit this field.
            summary_path.write_text(json.dumps(summary))
            with self.assertRaisesRegex(ValueError, "solver response spec hash"):
                producer.main(mint)
            stale = json.loads(gzip.decompress(previous))
            stale["provenance"]["spec"]["content_hash"] = "sha256:" + summary["spec"]["sha256"]
            stale["provenance"]["input"]["content_hash"] = "sha256:" + "0" * 64
            response.write_bytes(gzip.compress(json.dumps(stale).encode()))
            with self.assertRaisesRegex(ValueError, "solver response input hash"):
                producer.main(mint)
            self.assertFalse(out.exists())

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
        for case, scenario in producer.SCENARIOS.items():
            path = IR / f"summary.{case}.json"
            if scenario.get("optional") and not path.exists():
                continue
            with self.subTest(case=case):
                summary = json.loads(path.read_text())
                producer.check_scenario(R, table, summary, IR, case, scenario["stack"], scenario["window"],
                                        scenario["placement"], scenario["digital"])
                self.assertEqual((summary["case"], summary["stack_scope"]), (case, scenario["stack"]))
                if scenario["window"]:
                    summary["loads"]["instances"][-1]["current_a"] *= 1.01
                    with self.assertRaisesRegex(ValueError, "expected the"):
                        producer.check_scenario(R, table, summary, IR, case, scenario["stack"], scenario["window"],
                                                scenario["placement"], scenario["digital"])
        self.assertEqual({c for c, s in producer.SCENARIOS.items() if s["digital"]}, {
            "measured-loads.digital-leakage", "measured-loads.digital-leakage-switching",
            "measured-loads.digital-leakage.full-stack", "measured-loads.digital-leakage-switching.full-stack"})

    def test_full_stack_coverage_reports_partial_convergence_and_missing_baseline(self):
        producer = _load("record-308")
        case = "measured-loads.digital-leakage.full-stack"
        summary = json.loads((IR / f"summary.{case}.json").read_text())
        net = summary["ir_drop_nets"][0]
        net.update(solved_island_count=0, unsolved_island_count=1, worst_case_node=None, worst_case_droop_mv=None)
        net["islands"][0].update(solved=False, unsolved_reason="not_converged")
        claim = producer.loaded_coverage({case: summary})
        self.assertIn("li1+mcon (analog only not run, leakage 5/6 islands solved (not_converged), leakage+switching not run)", claim)
        ir = {"digital_loaded_full_stack_leakage": producer.scenario(summary),
              "digital_comparison": {"full_stack": producer.compare(None, summary)}}
        em = {"full_stack_coverage": producer.full_stack_em_note(summary)}
        coverage, md = producer.render_full_stack({"reduction": {"ir": ir, "em": em}})
        self.assertIn("5/6 islands solved (not_converged)", coverage)
        self.assertIn("analog-only baseline was not run", md)
        self.assertIn(f"`{case}` reported", md)
        self.assertNotIn("full stack was not solved with loads", md)
        self.assertIn("| 0 / 1 | - |", md)

    def test_droop_delta_requires_comparable_loaded_islands_on_both_sides(self):
        producer = _load("record-308")
        base_path = IR / "summary.measured-loads.full-stack.json"
        case = "measured-loads.digital-leakage.full-stack"
        load_path = IR / f"summary.{case}.json"
        base, loaded = [json.loads(path.read_text()) for path in (base_path, load_path)]
        control = producer.compare(base, loaded)["scenarios"][case]
        self.assertAlmostEqual(control["delta_worst_mv"], 0.0074, delta=0.0001)
        for scenario in (base, loaded):
            with self.subTest(case=scenario["case"]):
                bounded = json.loads(json.dumps(scenario))
                net = next(n for n in bounded["ir_drop_nets"] if n["net"] == "vdd")
                # The solver can still report a numerical maximum over the
                # other islands. That is not a comparable vdd or block maximum.
                net["islands"][0].update(solved=False, unsolved_reason="not_converged", worst_case_droop_mv=None)
                bounded["worst_case_droop_mv"] = 1.834026146
                a, b = (bounded, loaded) if scenario is base else (base, bounded)
                comparison = producer.compare(a, b)["scenarios"][case]
                self.assertIsNone(comparison["delta_worst_mv"])
                vdd = comparison["per_rail"]["vdd"]
                self.assertIsNone(vdd["delta_mv"])
                self.assertEqual(vdd["incomparable_loaded_islands"], ["vdd#0"])
                self.assertEqual(comparison["per_rail"]["vss"], control["per_rail"]["vss"])

    def test_digital_delta_requires_the_baselines_analog_loads_stack_and_pads(self):
        record = _load("record-308")
        case = "measured-loads.digital-leakage"
        summaries = {"measured-loads": {}, case: {}}
        base = json.loads((IR / "spec.measured-loads.json").read_text())
        loaded = json.loads((IR / f"spec.{case}.json").read_text())

        def move_tap(spec):
            next(i for i in spec["current_model"]["instances"] if i["name"] == "sampler_w1_07")["x_um"] += 1.0

        def change_current(spec):
            spec["current_model"]["instances"][0]["current_a"] *= 1.01

        def move_pad(spec):
            spec["pads"][0]["x_um"] += 1.0

        def change_stack(spec):
            spec["stackup"][0]["sheet_resistance_ohm_per_sq"] *= 2

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / "spec.measured-loads.json").write_text(json.dumps(base))
            for mutate, field in ((move_tap, "current_model"), (change_current, "current_model"),
                                  (move_pad, "pads"), (change_stack, "stackup")):
                with self.subTest(mutation=mutate.__name__):
                    spec = copy.deepcopy(loaded)
                    mutate(spec)
                    (out / f"spec.{case}.json").write_text(json.dumps(spec))
                    with self.assertRaisesRegex(ValueError, f"{field} differ from the baseline"):
                        record.check_comparable_specs(summaries, out)
            # A solver budget is not part of the model being compared.
            (out / f"spec.{case}.json").write_text(json.dumps(loaded | {"max_ir_iterations": 1}))
            record.check_comparable_specs(summaries, out)
        record.check_comparable_specs(summaries, IR)

    def test_full_stack_em_coverage_uses_island_qualified_edge_ids(self):
        record = _load("record-308")
        summary = json.loads((IR / "summary.measured-loads.digital-leakage.full-stack.json").read_text())
        # e0 occurs on both islands. The limit is declared on mcon even when
        # an unsolved island prevents the solver from checking its current.
        raw = {"networks": [{"net": "vdd", "islands": [
            {"island_id": "vdd#0", "edges": [{"id": "e0", "layer": "mcon"}, {"id": "e1", "layer": "li1"}]},
            {"island_id": "vdd#1", "edges": [{"id": "e0", "layer": "mcon"}]}]}],
            "coverage": {"checked": ['em:["vdd","vdd#0","e0"]'], "skipped": [
                {"id": 'em:["vdd","vdd#0","e1"]', "reason": "missing_current_limit"},
                {"id": 'em:["vdd","vdd#1","e0"]', "reason": "unavailable_branch_current"}]},
            "em_verdict": {"status": "pass_partial", "checked_edge_count": 1, "unchecked_edge_count": 2,
                           "fail_count": 0}}
        summary["em_verdict"] = R.em_summary(raw)
        note = record.full_stack_em_note(summary)
        self.assertIn("li1 had 0 checked and 1 skipped (1 missing current limit)", note)
        self.assertIn("mcon had 1 checked and 1 skipped (1 unavailable branch current)", note)
        self.assertIn("0.36 mA per via limit at Tj = 90 C", note)
        raw["coverage"]["checked"][0] = 'em:["vdd","vdd#1","e0"]'
        with self.assertRaisesRegex(ValueError, "EM coverage"):
            R.em_summary(raw)

    def test_digital_scenarios_are_checked_against_the_load_file(self):
        producer = _load("record-308")
        table = json.loads((IR / "measured-currents.json").read_text())
        case = "measured-loads.digital-leakage"
        check = lambda ir: producer.check_scenario(  # noqa: E731
            R, table, json.loads((ir / f"summary.{case}.json").read_text()), ir, case, "met1-5", "w1", "distributed", "leakage")
        with tempfile.TemporaryDirectory() as tmp:
            ir = Path(tmp)
            shutil.copytree(IR, ir, dirs_exist_ok=True)
            check(ir)
            for target, mutate, message in (
                    ("spec", lambda d: d["current_model"]["instances"][-1].update(current_a=0.0), "digital load currents"),
                    ("spec", lambda d: d["current_model"]["instances"][-1].update(supply_net="VPWR"), "digital rows"),
                    ("spec", lambda d: d["current_model"]["instances"][-1].update(x_um=0.0), "digital rows"),
                    ("spec", lambda d: d["current_model"]["instances"].pop(), "digital instance count"),
                    ("spec", lambda d: d["current_model"]["instances"].pop(0), "digital instance count"),
                    ("summary", lambda d: d["loads"]["digital"].update(mode="leakage+switching"), "digital load mode"),
                    ("summary", lambda d: d["loads"]["digital"].update(measured=True), "digital level"),
                    ("summary", lambda d: d["loads"]["digital"]["correspondence"].update(leakage="stale"), "digital correspondence"),
                    ("summary", lambda d: d["em_verdict"]["coverage_by_layer"]["met1"].update(checked=0), "EM checked edges"),
                    ("summary", lambda d: d["loads"]["digital"]["source"].update(sha256="0" * 64), "source hash"),
                    ("summary", lambda d: d["loads"]["digital"].update(current_a=1.0), "digital total"),
                    ("summary", lambda d: d["loads"]["instances"].pop(), "spec load instances"),
                    ("summary", lambda d: d["loads"]["instances"][-1].update(current_a=0.0), "spec load instances")):
                paths = {"spec": ir / f"spec.{case}.json", "summary": ir / f"summary.{case}.json"}
                original = {k: v.read_bytes() for k, v in paths.items()}
                doc = json.loads(original[target])
                mutate(doc)
                paths[target].write_text(json.dumps(doc))
                with self.subTest(message=message), self.assertRaisesRegex(ValueError, "expected the"):
                    check(ir)
                for k, v in paths.items():
                    v.write_bytes(original[k])
            # The load file itself: a tampered row is refused before any scenario is.
            (ir / producer.DIGITAL_FILE).write_text(json.dumps(json.loads((ir / producer.DIGITAL_FILE).read_text())
                                                               | {"point": "ff/-40C/1.98V"}))
            with self.assertRaisesRegex(ValueError, "derived for"):
                check(ir)
        # A genuine summary under the wrong scenario name, and the no-digital
        # baseline offered as a digital scenario, are both refused.
        good = json.loads((IR / f"summary.{case}.json").read_text())
        with self.assertRaisesRegex(ValueError, "case differs"):
            producer.check_scenario(R, table, json.loads((IR / "summary.measured-loads.json").read_text()), IR, case,
                                     "met1-5", "w1", "distributed", "leakage")
        with self.assertRaisesRegex(ValueError, "case differs"):
            producer.check_scenario(R, table, good, IR, "measured-loads", "met1-5", "w1", "distributed", None)
        with self.assertRaisesRegex(ValueError, "digital load mode"):
            producer.check_scenario(R, table, good, IR, case, "met1-5", "w1", "distributed", "leakage+switching")
        # The summary lists the analog instances only; the spec carries every row.
        self.assertEqual(len(good["loads"]["instances"]), good["loads"]["analog_instance_count"])
        self.assertEqual(len(json.loads((IR / f"spec.{case}.json").read_text())["current_model"]["instances"]), 2341)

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
        full["islands"]["vdd"][0].update(node_count=0, bbox_um=None, unsolved_reason="decomposition")
        self.assertEqual(classifier.full_stack_connection(full, box), (None, None))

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
