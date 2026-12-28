#!/usr/bin/env python3
"""Unit tests for sim/bin/characterization_report.py (issue #291).

    python3 sim/tests/test_characterization_report.py

Standard library only; synthetic trees in temp dirs. The last case checks
the committed report is current (same as the CI staleness gate).
"""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "sim" / "bin"))
import characterization_report as cr  # noqa: E402

# The #1003-only mapping predates the #1002 trip-edge change.
PRE_1002_RTL_SHA256 = "sha256:a8d35a21691c8074705dad9c9def68a224771878eee638d944f601d31beb07f6"


def committed_rtl_sha256() -> str:
    return "sha256:" + hashlib.sha256(
        (REPO / "digital" / "rtl" / "trng_digital.v").read_bytes()).hexdigest()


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

    def test_word_transfers_require_the_entire_sequence(self):
        words = ["00000001", "00000002", "00000003"]
        for received in ([], words[:2], words[::-1], [words[0]] * 3, words):
            record = {"expected_words": words, "received_words": received}
            self.assertEqual(cr.compare([record], "word_transfers", 3)[0], received == words)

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
        self.assertEqual(area["verdict"], "not measured")
        self.assertTrue(all(e["record_id"] is None for e in area["evidence"]))
        self.assertIn("0.126116 mm2", area["evidence"][0]["check"])
        self.assertIn("#703", area["evidence"][0]["check"])
        # DR-0010 row 3 is open on #221: the failing tt mismatch record keeps it unmet
        self.assertEqual(verdicts(rep)["Raw min-entropy per bit"], "unmet")
        ent = {e["record_id"]: e["verdict"] for e in rep["rows"][2]["evidence"]}
        self.assertEqual(ent["20261009-111127-e57ad27"], "unmet")
        # health tests rest on both no-false-alarm and stuck-at detection
        health = next(r for r in rep["rows"] if r["parameter"] == "Health tests")
        self.assertEqual(len(health["evidence"]), 3)
        self.assertTrue(all("#221" in e["check"] for e in health["evidence"][:2]))

    def test_interface_row_grades_the_two_word_route_from_its_own_record(self):
        # The routed check rests on the committed route's replay against the
        # current oracle. The #909 receiver entries are met; the row stays
        # unmet on the route, which predates the corrected RTL.
        rep = cr.build_report(REPO)
        row = next(r for r in rep["rows"] if r["parameter"] == "Interface")
        self.assertEqual(row["verdict"], "unmet")
        receiver = [e for e in row["evidence"] if e["record_path"] == cr.STREAM_RECEIVER]
        self.assertEqual([e["verdict"] for e in receiver], ["met"] * 6)
        paths_measured = json.loads((REPO / cr.STREAM_RECEIVER).read_text())["paths"]
        for path in ("raw", "conditioned"):
            measured = paths_measured[path]
            self.assertEqual(len(measured["expected_words"]), 3)
            self.assertEqual(measured["transfer_count"], len(measured["received_words"]))
            self.assertEqual(measured["delivered_in_order"],
                             measured["received_words"] == measured["expected_words"])
            a, b = measured["expected_words"][:2]
            self.assertNotEqual(a, b)
            for n in (1, 2):
                collision = measured["register_pop"][str(n)]
                expected = [{"bus": a}] + ([{"stream": b}] if n == 2 else [])
                self.assertEqual(collision["expected_words"], expected)
                field = f"paths.{path}.register_pop.{n}"
                entry = next(e for e in cr.EVIDENCE["Interface"] if e["field"] == field)
                for received in (expected, [{"stream": a}] + expected, expected[:-1], [{"bus": b}]):
                    verdict, _ = cr.compare([{**collision, "received_words": received}],
                                            entry["op"], entry["value"])
                    self.assertEqual(verdict, received == expected)
        paths = [e["record_path"] for e in row["evidence"]]
        self.assertNotIn(
            "sim/digital-functional-verification/records/20261009-120511-d9f51a4.json", paths)
        self.assertNotIn(
            "sim/digital-functional-verification/records/20261224-050913-a73c991c.json", paths)
        unmet = [e for e in row["evidence"] if e["verdict"] == "unmet"]
        self.assertEqual([e["record_path"] for e in unmet], [cr.ROUTED_REPLAY])
        record = json.loads((REPO / cr.ROUTED_REPLAY).read_text())
        self.assertEqual(record["target"], "depth2")
        self.assertEqual(record["macro_dir"], "layout/trng_digital_depth2")
        routed_v = REPO / "layout/trng_digital_depth2/trng_digital.routed.v"
        self.assertEqual(record["routed_sha256"],
                         "sha256:" + hashlib.sha256(routed_v.read_bytes()).hexdigest())
        self.assertEqual(record["committed_rtl_sha256"], committed_rtl_sha256())
        self.assertTrue(record["length_ok"])
        self.assertEqual((record["mismatches"], record["cycles"]), (123, 12025))

    def test_historical_equivalence_and_both_mappings(self):
        entries = cr.EVIDENCE["Interface"]
        equiv = json.loads((REPO / entries[0]["record"]).read_text())
        self.assertEqual((equiv["cycles"], equiv["mismatches"]), (10657, 0))
        self.assertEqual(len(equiv["phases"]), 16)
        self.assertEqual(entries[2]["record"], cr.ROUTED_REPLAY)
        synthesis = json.loads((REPO / entries[1]["record"]).read_text())
        self.assertEqual({c["label"] for c in synthesis["configs"]},
                         {"unconstrained", "50khz-constrained"})
        for config in synthesis["configs"]:
            self.assertEqual(config["equivalence"]["status"], "equivalent")
            self.assertEqual(config["gate_cosim"]["cycles"], equiv["cycles"])
            self.assertEqual(config["gate_cosim"]["mismatches"], 0)
            self.assertEqual(config["netlist_content_hash_input"], PRE_1002_RTL_SHA256)
        # Keep the historical standby inventory tied to its own synthesis artifact.
        standby = REPO / "sim/ro-array-idle-leakage/records/20261227-195433-20240afe.json"
        digital = json.loads(standby.read_text())["digital"]
        self.assertEqual(digital["synthesis_record"], cr.SYNTHESIS)
        constrained = next(c for c in synthesis["configs"] if c["clock_period_ns"] == 20_000)
        self.assertEqual(f"sha256:{digital['rtl_sha256']}", constrained["netlist_content_hash_input"])
        self.assertEqual(digital["instance_count"], constrained["instance_count"])
        self.assertEqual(sum(digital["instance_counts_by_type"].values()), constrained["instance_count"])
        manifest = json.loads((REPO / synthesis["artifact_manifest"]).read_text())
        netlist = next(e for e in manifest["entries"]
                       if e["name"].endswith(f"/{constrained['label']}-trng_digital_synth.v"))
        self.assertEqual(digital["netlist_sha256"], netlist["sha256"])

    def test_interface_presents_pre_1002_mappings_as_historical(self):
        # the mappings' zero mismatches are valid for the RTL they were made
        # from only; the committed report must not read as current conformance
        self.assertNotEqual(committed_rtl_sha256(), PRE_1002_RTL_SHA256,
                            "the committed RTL is the mapped one again: drop the "
                            "historical qualification and this test")
        report = (REPO / "signoff/characterization-report.md").read_text()
        section = report.split("### Interface:")[1].split("\n### ")[0]
        self.assertIn("historical #1003 mappings", section)
        self.assertIn("pre-#1002 suite", section)
        self.assertIn("Publication of the expanded #1002 suite is pending", section)
        self.assertIn("current #1002 and #1003 model", section)
        summary = " ".join((REPO / "signoff/README.md").read_text().split())
        self.assertIn("publication of the expanded #1002 suite is pending", summary)

    def test_interface_requires_raw_access_and_conditioned_suppression(self):
        entries = [e for e in cr.EVIDENCE["Interface"] if e["field"].startswith("health_trip_reads.")]
        self.assertEqual(len(entries), 2)
        self.assertTrue(all(cr.evaluate(REPO, e)["verdict"] == "met" for e in entries))
        for raw_reads, data in [(0, [0]), (2, [0, 7]), (2, [])]:
            with self.subTest(raw_reads=raw_reads, data=data), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                record = root / entries[0]["record"]
                record.parent.mkdir(parents=True)
                record.write_text(json.dumps({"health_trip_reads": {
                    "raw_nonzero_responses": raw_reads, "conditioned_responses": data}}))
                grades = [cr.evaluate(root, e)["verdict"] for e in entries]
                self.assertEqual(grades.count("unmet"), 1)

    def test_power_row_traces_only_qualified_measurements(self):
        row = next(r for r in cr.build_report(REPO)["rows"] if r["parameter"] == "Power")
        idle, active = row["evidence"]
        self.assertEqual(idle["verdict"], "met")
        self.assertEqual(idle["record_id"], Path(idle["record_path"]).stem)
        self.assertEqual(len(idle["pvt"]), 27)
        self.assertIn("ff 125C 1.98V", idle["pvt"])
        self.assertEqual(active["record_id"], Path(active["record_path"]).stem)
        self.assertIn("#308", active["check"])
        rec = json.loads((REPO / active["record_path"]).read_text())
        a = rec["reduction"]["active_power"]
        self.assertEqual(active["verdict"], a["verdict"])
        self.assertEqual(row["verdict"], active["verdict"])
        self.assertEqual(len(active["pvt"]), len(a["points"]))
        # The directory also holds matrix runs. Only compare power records
        # supplementing the same matrix, in timestamped record-id order.
        records = (REPO / active["record_path"]).parent
        previous = None
        for path in sorted(records.glob("*.json")):
            candidate = json.loads(path.read_text())
            if (candidate.get("supplements") != rec["supplements"]
                    or "active_power" not in candidate["reduction"]):
                continue
            if previous is not None:
                self.assertEqual(candidate["supersedes"], previous, path.name)
            previous = path.stem
        self.assertEqual(active["record_id"], previous)
        estimate = json.loads((REPO / "sim/post-layout-whole-block/ir/digital-switching.json").read_text())
        self.assertEqual(rec["reduction"]["sampler_vs_digital"]["digital_switching_power"]["estimate"], estimate)
        # The measured five-rail sum reaches 500 uW at every fleet-run corner on
        # its own: a measured failure, with the digital terms kept as estimates.
        self.assertEqual(a["verdict"], "unmet")
        self.assertEqual(sorted(f"{p['process']} {p['temp_c']:g}C {p['vdd_v']:g}V" for p in a["points"]),
                         ["ff -40C 1.98V", "ff 125C 1.98V", "tt 125C 1.98V"])
        for point, digital in zip(a["points"], a["digital_terms"]):
            self.assertEqual(point["backend"], "batch")
            self.assertGreaterEqual(point["phase_power_uw"]["cycle"], 500.0)
            self.assertIsNone(point["measured_digital_switching_uw"])
            self.assertFalse(digital["measured"])
            self.assertFalse(digital["enters_measured_sum"])
            self.assertEqual(digital["switching_uw"], estimate["views"][digital["view"]]["power_uw"])
            self.assertTrue(digital["level"].startswith("ESTIMATE"))
        self.assertEqual(len(a["uncovered_corners"]), 9)
        self.assertEqual(row["verdict"], "unmet")

    def test_active_power_needs_full_period_all_corners_and_digital_terms(self):
        entry = cr.EVIDENCE["Power"][1]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / entry["record"]
            path.parent.mkdir(parents=True)
            def check(points, verdict):
                path.write_text(json.dumps({"reduction": {"active_power": {
                    "worst_measured_uw": 400, "points": points}}}))
                self.assertEqual(cr.evaluate(root, entry)["verdict"], verdict)
            points = []
            for process, temp, voltage in cr.active_power.matrix_points():
                points.append({"process": process, "temp_c": temp, "vdd_v": voltage,
                               "clock_period_ns": 20_000, "window_ns": [320, 20320],
                               "reset_released": True, "rings_on": True,
                               "delivered_cycle_a": dict.fromkeys(cr.active_power.SUPPLIES, 30e-6),
                               "measured_digital_leakage_uw": 5, "measured_digital_switching_uw": 10})
            check([], "not measured")
            check([points[0]], "not measured")
            check([points[0]] * 12, "not measured")
            check(points, "not measured")
            check([p | {"measured_digital_leakage_uw": 0, "measured_digital_switching_uw": 0}
                   for p in points], "not measured")
            check([p | {"measured_digital_switching_uw": None} for p in points], "not measured")
            high = points[0] | {"delivered_cycle_a": dict.fromkeys(cr.active_power.SUPPLIES, 100e-6),
                                "measured_digital_switching_uw": None}
            check([high], "unmet")
            for bad in ({"clock_period_ns": 100}, {"reset_released": False}, {"rings_on": False},
                        {"window_ns": [50, 250]}, {"delivered_cycle_a": {}}):
                check([high | bad], "not measured")
            # The old 499.9 uW W1 + 0.2985 uW clock estimate has no full cycle.
            check([{"ts20us": {"measured_total_uw": 500.1985}, "p_w1_w": 499.9e-6}], "not measured")
            at_limit = points[0] | {"delivered_cycle_a": dict.fromkeys(cr.active_power.SUPPLIES, 0.0),
                                    "measured_digital_leakage_uw": None, "measured_digital_switching_uw": 500}
            check([at_limit], "not measured")
            check([at_limit | {"measured_digital_switching_uw": 499.9}], "not measured")
            rail = 500 / (1e6 * at_limit["vdd_v"])
            analog_limit = dict.fromkeys(cr.active_power.SUPPLIES, 0.0) | {"vdd": rail}
            check([at_limit | {"delivered_cycle_a": analog_limit}], "unmet")

    def test_idle_power_uses_current_constrained_mapping(self):
        idle, _ = cr.EVIDENCE["Power"]
        standby = json.loads((REPO / idle["record"]).read_text())
        digital = standby["digital"]
        self.assertEqual(f"sha256:{digital['rtl_sha256']}", committed_rtl_sha256())
        self.assertEqual(digital["synthesis_request"],
                         "digital/flow/constrained-50khz/synthesize-trng-digital-50khz.json")
        self.assertEqual(digital["instance_count"], 1753)
        self.assertEqual(sum(digital["instance_counts_by_type"].values()), digital["instance_count"])
        self.assertEqual(digital["netlist_sha256"],
                         "d54c01857f997c57bb93f5a07ec4b7c1ea2edf72dadc2213ea039c835f003177")
        analog = (REPO / idle["record"]).with_name(standby["analog_record"] + ".json")
        self.assertEqual(hashlib.sha256(analog.read_bytes()).hexdigest(),
                         standby["analog_record_sha256"])
        self.assertEqual(len(digital["liberty_sha256"]), 16)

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
        idle, active = cr.EVIDENCE["Power"]
        self.assertEqual(idle["op"], "le")
        self.assertIn("<= 200 uW", idle["check"])
        self.assertEqual(active["op"], "lt")
        self.assertIn("active power < 500 uW", active["check"])


if __name__ == "__main__":
    unittest.main()
