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

        def with_leakage(args, **kwargs):
            if args[:2] == [sys.executable, str(IR / "digital-leakage.py")]:
                return subprocess.CompletedProcess(args, 0, stdout=json.dumps(leakage))
            if args[:2] == [sys.executable, str(IR / "digital-switching.py")]:
                return subprocess.CompletedProcess(args, 0, stdout=json.dumps(switching))
            return run(args, **kwargs)

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(subprocess, "run", side_effect=with_leakage):
            ir_dir, out = Path(tmp) / "ir", Path(tmp) / "records"
            shutil.copytree(IR, ir_dir)
            # Same solve, different gzip bytes. One additional input exists
            # only in this run, alongside an unrelated file that must be ignored.
            response = ir_dir / "response.measured-loads.json.gz"
            response.write_bytes(gzip.compress(gzip.decompress(response.read_bytes()), mtime=1))
            (ir_dir / "active-period.json").write_text("[]")
            (ir_dir / "unrelated.json").write_text("{}")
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
