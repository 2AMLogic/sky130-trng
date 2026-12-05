#!/usr/bin/env python3
"""Unit tests for sim/bin/characterization_report.py (issue #291).

    python3 sim/tests/test_characterization_report.py

Standard library only; synthetic trees in temp dirs. The last case checks
the committed report is current (same as the CI staleness gate).
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "sim" / "bin"))
import characterization_report as cr  # noqa: E402
from _hashing import sha256_file  # noqa: E402

SPEC = """# x

## Target specification (DRAFT)

| Parameter | Target | Stretch |
|---|---|---|
| Alpha | a is ok | — |
| Beta | b >= 1 | — |
| Gamma | nothing recorded | — |

after
"""


def make_root(tmp: Path, alpha_ok=True, beta=2.0, write_beta=True) -> Path:
    (tmp / "README.md").write_text(SPEC)
    d = tmp / "sim" / "s" / "records"
    d.mkdir(parents=True)
    (d / "a.json").write_text(json.dumps({"record_id": "a", "level": "L", "ok": alpha_ok}))
    if write_beta:
        (d / "b.json").write_text(json.dumps(
            {"record_id": "b", "rows": [{"corner": "tt", "temp_c": 27.0, "vdd_v": 1.8, "x": beta},
                                        {"corner": "ss", "temp_c": -40.0, "vdd_v": 1.62, "x": 3.0}]}))
    return tmp


EV = {
    "Alpha": [{"record": "sim/s/records/a.json", "check": "ok", "field": "ok", "op": "eq", "value": True, "pvt": None}],
    "Beta": [{"record": "sim/s/records/b.json", "check": "x>=1", "field": "rows[].x", "op": "ge", "value": 1.0,
              "pvt": "rows[]"}],
}


def verdicts(rep):
    return {r["parameter"]: r["verdict"] for r in rep["rows"]}


class Report(unittest.TestCase):
    def build(self, **kw):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        root = make_root(Path(t.name), **kw)
        return root, cr.build_report(root, EV)

    def test_met_and_unrecorded_row(self):
        _, rep = self.build()
        self.assertEqual(verdicts(rep), {"Alpha": "met", "Beta": "met", "Gamma": "not measured"})
        self.assertEqual(rep["overall"], "incomplete")
        beta = rep["rows"][1]
        self.assertEqual(beta["pvt_coverage"], ["ss -40C 1.62V", "tt 27C 1.8V"])
        self.assertEqual(beta["evidence"][0]["record_id"], "b")
        self.assertEqual(len(beta["evidence"][0]["sha256"]), 64)

    def test_negative_failing_record_is_unmet(self):
        _, rep = self.build(alpha_ok=False)
        self.assertEqual(verdicts(rep)["Alpha"], "unmet")
        self.assertEqual(rep["overall"], "fail")

    def test_negative_worst_case_row_fails_the_target(self):
        _, rep = self.build(beta=0.5)  # one corner below threshold, other above
        self.assertEqual(verdicts(rep)["Beta"], "unmet")

    def test_negative_missing_record_is_not_measured(self):
        _, rep = self.build(write_beta=False)
        self.assertEqual(verdicts(rep)["Beta"], "not measured")
        self.assertIsNone(rep["rows"][1]["evidence"][0]["sha256"])

    def test_unmet_beats_not_measured_but_never_met_beats_unmet(self):
        self.assertEqual(cr.aggregate(["met", "unmet", "not measured"]), "unmet")
        self.assertEqual(cr.aggregate(["met", "not measured"]), "not measured")
        self.assertEqual(cr.aggregate([]), "not measured")

    def test_absent_field_is_unmet_not_met(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        root = make_root(Path(t.name))
        ev = {"Alpha": [dict(EV["Alpha"][0], field="nope")]}
        self.assertEqual(verdicts(cr.build_report(root, ev))["Alpha"], "unmet")

    def test_negative_fanned_element_missing_field_is_unmet(self):
        # one corner lacks "x"; the other passes. Skipping it would give met.
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        root = make_root(Path(t.name))
        p = root / "sim/s/records/b.json"
        rec = json.loads(p.read_text())
        del rec["rows"][0]["x"]
        p.write_text(json.dumps(rec))
        rep = cr.build_report(root, EV)
        self.assertEqual(verdicts(rep)["Beta"], "unmet")
        self.assertIn("absent from 1", rep["rows"][1]["evidence"][0]["detail"])

    def test_negative_fan_over_non_list_is_unmet(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        root = make_root(Path(t.name))
        ev = {"Alpha": [dict(EV["Alpha"][0], field="ok[]")]}
        self.assertEqual(verdicts(cr.build_report(root, ev))["Alpha"], "unmet")

    def test_selector_and_all_detected(self):
        rec = {"inj": [{"name": "s0", "t": {"detected": 5, "runs": 5}},
                       {"name": "s1", "t": {"detected": 4, "runs": 5}},
                       {"name": "tog", "t": {"detected": 0, "runs": 5}}]}
        v, miss = cr.extract_strict(rec, "inj[name=s0].t")
        self.assertEqual((len(v), miss), (1, 0))
        self.assertTrue(cr.compare(v, "all_detected", None, miss)[0])
        # one partially-detected scenario fails the check
        v, miss = cr.extract_strict(rec, "inj[name=s0|s1].t")
        self.assertFalse(cr.compare(v, "all_detected", None, miss)[0])
        # a selected scenario that does not exist is missing, hence unmet
        v, miss = cr.extract_strict(rec, "inj[name=s0|nope].t")
        self.assertEqual(miss, 1)
        self.assertFalse(cr.compare(v, "all_detected", None, miss)[0])
        # zero runs is never "all detected"
        self.assertFalse(cr.compare([{"detected": 0, "runs": 0}], "all_detected", None)[0])

    def test_pvt_label_formats_normalised(self):
        rec = {"s": ["ss -40 C 1.62 V"], "d": {"proc": "ss", "temp": -40.0, "vnom": 1.62},
               "p": {"process": "ff", "temp_c": 125.0, "vdd_v": 1.98}}
        self.assertEqual(cr.pvt_labels(rec, "s[]"), ["ss -40C 1.62V"])
        self.assertEqual(cr.pvt_labels(rec, "d"), ["ss -40C 1.62V"])
        # the idle-leakage records name the process key `process`, not `proc`
        self.assertEqual(cr.pvt_labels(rec, "p"), ["ff 125C 1.98V"])

    def test_stray_mapping_key_rejected(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        root = make_root(Path(t.name))
        with self.assertRaises(SystemExit):
            cr.build_report(root, {"Nonexistent": []})

    def test_all_met_is_the_only_pass(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        root = make_root(Path(t.name))
        rep = cr.build_report(root, {k: v for k, v in EV.items()} | {"Gamma": [EV["Alpha"][0]]})
        self.assertEqual(rep["overall"], "pass")

    def test_deterministic_bytes(self):
        root, rep = self.build()
        again = cr.build_report(root, EV)
        self.assertEqual(cr.render_json(rep), cr.render_json(again))
        self.assertEqual(cr.render_md(rep), cr.render_md(again))
        self.assertIn("**not measured**", cr.render_md(rep))

    @mock.patch.object(cr, "EVIDENCE", EV)
    def test_envelope_status_never_pass_unless_overall_pass(self):
        _, rep = self.build()
        for overall in ("fail", "incomplete"):
            env = json.loads(cr.render_envelope({**rep, "overall": overall}))
            self.assertEqual((env["kind"], env["status"]), ("generic", "fail"))
            self.assertEqual(env["metrics"]["overall"], overall)
        env = json.loads(cr.render_envelope({**rep, "overall": "pass"}))
        self.assertEqual(env["status"], "pass")

    @mock.patch.object(cr, "EVIDENCE", EV)
    def test_check_mode_detects_staleness(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        root = make_root(Path(t.name))
        self.assertEqual(cr.main(["--root", str(root), "--check"]), 1)  # nothing written yet
        (root / "signoff").mkdir()
        self.assertEqual(cr.main(["--root", str(root)]), 0)
        self.assertEqual(cr.main(["--root", str(root), "--check"]), 0)
        (root / cr.OUT_JSON).write_text("{}\n")
        self.assertEqual(cr.main(["--root", str(root), "--check"]), 1)


class Compare(unittest.TestCase):
    """Strict-inequality ops (issue #538): the boundary value itself fails."""

    def test_lt_gt_boundary_cases(self):
        self.assertTrue(cr.compare([499.9], "lt", 500)[0])
        self.assertFalse(cr.compare([500.0], "lt", 500)[0])  # the boundary this issue is about
        self.assertFalse(cr.compare([500.1], "lt", 500)[0])
        self.assertTrue(cr.compare([501.0], "gt", 500)[0])
        self.assertFalse(cr.compare([500.0], "gt", 500)[0])
        self.assertFalse(cr.compare([499.9], "gt", 500)[0])

    def test_lt_gt_worst_value_across_list(self):
        # lt reduces with max(values) (mirroring le), gt with min(values):
        # one violating element must fail the whole check
        self.assertFalse(cr.compare([400.0, 500.1], "lt", 500)[0])
        self.assertTrue(cr.compare([400.0, 499.9], "lt", 500)[0])
        self.assertFalse(cr.compare([600.0, 499.9], "gt", 500)[0])
        self.assertTrue(cr.compare([600.0, 501.0], "gt", 500)[0])

    def test_lt_gt_empty_and_missing_stay_failing(self):
        self.assertFalse(cr.compare([], "lt", 500)[0])
        self.assertFalse(cr.compare([1.0], "lt", 500, missing=1)[0])

    def test_unknown_op_still_raises(self):
        with self.assertRaises(SystemExit):
            cr.compare([1.0], "lte", 0.5)


class Committed(unittest.TestCase):
    def test_every_spec_row_listed_and_committed_report_current(self):
        rep = cr.build_report(REPO)
        spec = [r["parameter"] for r in cr.parse_spec_table((REPO / "README.md").read_text())]
        self.assertEqual([r["parameter"] for r in rep["rows"]], spec)
        self.assertEqual(cr.main(["--check"]), 0)
        area = next(r for r in rep["rows"] if r["parameter"] == "Area")
        # The stale-route measured miss stays unmet (precedence unmet > not measured);
        # the corrected route is still pending.
        self.assertEqual(area["verdict"], "unmet")
        self.assertEqual([e["verdict"] for e in area["evidence"]],
                         ["unmet", "not measured"])
        self.assertIn("STALE ROUTE", area["evidence"][0]["check"])
        self.assertIn("0.126116 mm2", area["evidence"][-1]["check"])
        interface = next(r for r in rep["rows"] if r["parameter"] == "Interface")
        self.assertEqual([e["verdict"] for e in interface["evidence"]],
                         ["met", "met", "not measured", "met", "met"])
        # DR-0010 row 3 is open on #221: the failing tt mismatch record keeps it unmet
        self.assertEqual(verdicts(rep)["Raw min-entropy per bit"], "unmet")
        ent = {e["record_id"]: e["verdict"] for e in rep["rows"][2]["evidence"]}
        self.assertEqual(ent["20261009-111127-e57ad27"], "unmet")
        # health tests rest on both no-false-alarm and stuck-at detection
        health = next(r for r in rep["rows"] if r["parameter"] == "Health tests")
        self.assertEqual(len(health["evidence"]), 3)
        self.assertTrue(all("#221" in e["check"] for e in health["evidence"][:2]))

    def test_power_row_preserves_measured_scope(self):
        power = next(r for r in cr.build_report(REPO)["rows"] if r["parameter"] == "Power")
        self.assertEqual(power["verdict"], "unmet")
        historical, idle, sampler, whole = power["evidence"]
        self.assertEqual(historical["verdict"], "met")
        self.assertEqual(len(historical["pvt"]), 27)
        self.assertIn("ff 125C 1.98V", historical["pvt"])
        self.assertEqual(sampler["verdict"], "unmet")
        self.assertEqual(sampler["record_id"], "klt-sim-a84860581d91")
        self.assertEqual(sampler["pvt"], ["ff -40C 1.98V"])
        self.assertEqual(sampler["sha256"], "44e0935bd1e6351d9b3c7b75444c10e59d798f5683c8679a4799c2bcda0a0db7")
        self.assertAlmostEqual(float(sampler["detail"].removeprefix("observed ")), 577.16, places=2)
        self.assertIn("50 kHz whole-block active power", whole["check"])
        self.assertIn("10 MHz", whole["check"])
        self.assertIn("20261121-041842-fa7dd286", whole["check"])
        for pending in (idle, whole):
            self.assertEqual(pending["verdict"], "not measured")
            self.assertFalse((REPO / pending["record_path"]).exists())

    def test_sampler_lower_bound_requires_extracted_rails_and_valid_output(self):
        report = json.loads((REPO / cr.SAMPLER_COLD_REPORT).read_bytes())
        measures = {m["name"]: m for m in report["corners"][0]["measurements"]}
        # Remove just the extracted shared-VDD load. The remaining four rails draw 148 uW.
        measures["x_ib_act"]["value"] = 0
        self.assertAlmostEqual(cr.sampler_power_record(REPO, report)["active_power_uw"], 148, places=0)
        measures["x_snap_valid"]["value"] = 0.000397  # invalid hot-leg observation in #865
        with self.assertRaisesRegex(ValueError, "raw_valid"):
            cr.sampler_power_record(REPO, report)

    def test_cold_sampler_plan_matches_current_design_and_extraction(self):
        path = (REPO / cr.SAMPLER_COLD_REPORT).with_name("plan.json")
        self.assertEqual(sha256_file(path), "f25f27a27ae4f5c3956b156e480f0bdb87e640a3148259625801d2172c5a7b98")
        plan = json.loads(path.read_bytes())
        for lib in (plan["design_lib"], plan["pex_lib"]):
            with self.subTest(path=lib["path"]):
                self.assertEqual(sha256_file(REPO / lib["path"]), lib["sha256"])

    def test_gate_cosim_needs_both_complete_traces(self):
        entry = next(e for e in cr.EVIDENCE["Interface"] if e["op"] == "complete_cosim")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / entry["record"]
            path.parent.mkdir(parents=True)
            record = json.loads((REPO / entry["record"]).read_bytes())
            configs = record["configs"]
            for bad in ([configs[0]], [configs[1]],
                        [configs[0], dict(configs[1], gate_cosim=dict(configs[1]["gate_cosim"], actual_len=1))]):
                path.write_text(json.dumps(dict(record, configs=bad)))
                self.assertEqual(cr.evaluate(root, entry)["verdict"], "unmet")

    def test_strict_targets_graded_strictly(self):
        # issue #538: a strict README target must not be graded with an
        # inclusive op, and the Raw rate check text must quote the spec
        # strictly (`>= 1 Mbps` under a `> 1 Mbps` target was shipped once,
        # contradicting itself inside the committed artifact)
        readme = (REPO / "README.md").read_text()
        raw_rate = next(l for l in readme.splitlines() if l.startswith("| Raw rate |"))
        self.assertIn("> 1 Mbps", raw_rate)
        entry = cr.EVIDENCE["Raw rate"][0]
        self.assertEqual(entry["op"], "lt")
        self.assertIn("t_s < 1e-6", entry["check"])
        self.assertIn("(> 1 Mbps)", entry["check"])
        self.assertNotIn(">= 1 Mbps", entry["check"])
        self.assertNotIn("t_s <=", entry["check"])
        # Power: active is strict (`< 500 uW`), idle is inclusive (`<= 200 uW`)
        _, idle, sampler, active = cr.EVIDENCE["Power"]
        self.assertEqual(idle["op"], "le")
        self.assertIn("<= 200 uW", idle["check"])
        self.assertEqual(active["op"], "lt")
        self.assertEqual((sampler["op"], sampler["value"]), ("lt", 500))
        self.assertIn("active power < 500 uW", active["check"])


if __name__ == "__main__":
    unittest.main()
