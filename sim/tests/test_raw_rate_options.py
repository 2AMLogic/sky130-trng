#!/usr/bin/env python3
"""Unit tests for sim/raw-rate-row-options/ (issue #600).

No simulator and no PDK: synthetic measurements, the COMMITTED baseline
records, and this campaign's own committed corners bundle only.

    python3 sim/tests/test_raw_rate_options.py
"""
import gzip
import json
import math
import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
D = os.path.join(HERE, "..", "raw-rate-row-options")
sys.path.insert(0, os.path.join(HERE, "..", "bin"))
from loadmod import load_module  # noqa: E402

MR = load_module("rrro_mr", os.path.join(D, "make-requests.py"))
RD = load_module("rrro_rd", os.path.join(D, "reduce.py"))


def perfect_clock(t0, n=21, t_start=20e-9):
    return [t_start + i * t0 for i in range(n)]


class Estimator(unittest.TestCase):
    def test_perfect_clock_gives_zero_sigma_and_exact_tbar(self):
        est = RD.estimator(perfect_clock(2.4e-9))
        self.assertAlmostEqual(est["tbar"], 2.4e-9, 20)
        for n in (1, 2, 4, 8):
            # exactly zero to double-precision cancellation (~1e-24 s on 20 ns)
            self.assertLess(est[f"sigma_{n}"], 1e-22)

    def test_quadratic_drift_matches_closed_form(self):
        # tc[i] = i*T + c*i^2 (in seconds, i = 0..20 measured from 20 ns):
        # r_n[i] = c*(2*i*n + n^2 - 20n) exactly as in the committed .control
        T, c, t0 = 2.0e-9, 1.0e-18, 20e-9
        tc = [t0 + i * T + c * i * i for i in range(21)]
        est = RD.estimator(tc)
        for n in (1, 2, 4, 8):
            r = [c * (2 * i * n + n * n - 20 * n) for i in range(21 - n)]
            want = math.sqrt(sum(x * x for x in r) / len(r) / (1 - n / 20))
            self.assertAlmostEqual(est[f"sigma_{n}"], want,
                                   delta=abs(want) * 1e-7 + 1e-24)

    def test_non_monotone_crossings_fail_closed(self):
        with self.assertRaises(RD.ReductionError):
            RD.estimator(list(reversed(perfect_clock(2.4e-9))))

    def test_wrong_count_fails_closed(self):
        with self.assertRaises(RD.ReductionError):
            RD.estimator(perfect_clock(2.4e-9)[:-1])


class QuadCorrect(unittest.TestCase):
    def test_committed_ss_value_reproduces(self):
        # committed record 20260825-060208 ss row: raw 3.6062e-12 -> corrected 3.5479e-12
        self.assertAlmostEqual(RD.quad_correct(3.6062e-12), 3.5479e-12, delta=2e-16)

    def test_inside_floor_fails_closed(self):
        with self.assertRaises(RD.ReductionError):
            RD.quad_correct(0.1e-12)


class ScDerive(unittest.TestCase):
    def test_committed_example(self):
        # committed 20260825-085537 tt/-40C/1.98V row shape
        raw = {"tc3": 20e-9, "tc11": 20e-9 + 8 * 1.945e-9, "tc4": 21.9e-9,
               "tfall3": 20.9e-9,
               "vmax_ring": 1.65, "vmin_ring": 0.0, "vmax_buf": 2.0, "vmin_buf": 0.0,
               "iddr_run": -16.8e-6, "iddr_stop": -1e-9, "ibuf": -2.3e-6}
        d = RD.sc_derive(raw, 1.98)
        self.assertAlmostEqual(d["t0_loaded_s"], 1.945e-9, 20)
        self.assertAlmostEqual(d["swing_frac_ring"], 1.65 / 1.98, 12)
        self.assertAlmostEqual(d["i_ring_run_a"], 16.8e-6, 20)
        self.assertAlmostEqual(d["i_buf_a"], 2.3e-6, 20)

    def test_nonpositive_period_fails_closed(self):
        raw = {"tc3": 20e-9, "tc11": 20e-9, "tc4": 21e-9, "tfall3": 20.9e-9,
               "vmax_ring": 1.0, "vmin_ring": 0.0, "vmax_buf": 1.0, "vmin_buf": 0.0,
               "iddr_run": -1e-6, "iddr_stop": -1e-9, "ibuf": -1e-6}
        with self.assertRaises(RD.ReductionError):
            RD.sc_derive(raw, 1.8)


class CommittedLaws(unittest.TestCase):
    def test_operating_point_replay(self):
        op = RD.load_op_record()
        k5, q = op["entropy"]["k"], op["entropy"]["q_required"]
        self.assertEqual(RD.entropy_n(k5, q, 1e6), 78)
        self.assertEqual(RD.entropy_n(k5, q, 5e4), 4)
        self.assertTrue(77.0e3 < RD.rate_ceiling_at_n(6, k5, q) < 78.5e3)

    def test_control_targets_hard_copies(self):
        t = RD.load_control_targets()
        self.assertAlmostEqual(t["ss"]["sigma_1_corrected"], 3.5479e-12, delta=2e-16)
        self.assertAlmostEqual(t["ss"]["tbar"], 4.822537e-9, delta=1e-18)

    def test_ring5_grid_is_27_points(self):
        self.assertEqual(len(RD.load_ring5_grid()), 27)

    def test_ring5_pvt_fit(self):
        fit = RD.sigma1_vs_t0_alpha(RD.load_ring5_grid())
        self.assertTrue(0.0 < fit["alpha"] < 1.0, fit)
        self.assertLess(fit["ceiling_exponent"], 0.0)


class Models(unittest.TestCase):
    def test_area_anchors(self):
        # DR-0003 Sec 7 raw density and the sampler_core macro density
        self.assertAlmostEqual(RD.ARRAY_RAW_UM2_N4 / RD.ARRAY_DEVICES_N4, 880 / 132)
        self.assertAlmostEqual(
            RD.SAMPLER_CORE_MACRO_UM2 / RD.SAMPLER_CORE_DEVICES, 19297 / 264)
        a = RD.area_estimate_um2(78, RD.DEVICES_RING5)
        self.assertEqual(a["devices"], 78 * (22 + 2 + 22))
        self.assertGreater(a["macro_density_um2"], RD.ROW_AREA_UM2)

    def test_idle_uses_microamps(self):
        # 78 stopped rings at 0.255 uA must contribute ~39 uW at 1.98 V,
        # not ~0.04 uW (guards the nA/uA regression)
        d = RD.idle_power_uw(78, 0.255, 0.0, 1.98, 0.0)
        self.assertAlmostEqual(d["analog_uw"], 78 * 0.255 * 1.98, places=6)

    def test_lock_proximity(self):
        locks = RD.lock_proximity(78, 1.1686, 2.74)
        self.assertGreater(locks["expected_pairs_within_2pct_unspaced"], 100)
        self.assertLess(locks["adjacent_spacing_in_span"], 1.02)
        # the characterized span admits ~8 rings spaced >= 2% apart
        n = 2
        while 1.02 ** (n - 1) <= 1.1686:
            n += 1
        self.assertEqual(n - 1, 8)

    def test_draw_sensitivity_shape(self):
        # The ring+buffer power cap stays below 1 Mbps at 1x and 1.5x sigma_1 and
        # crosses it at 2x (the upper end of DR-0002 Sec 6's 1.5-2x range).
        q = RD.load_op_record()["entropy"]["q_required"]
        k3 = 300.0
        rates = {s: RD.rate_ceiling_at_n(5, k3 * s * s, q) for s in (1.0, 1.5, 2.0)}
        self.assertLess(rates[1.5], 1e6)
        self.assertGreater(rates[2.0], rates[1.5])

    def test_swing_summaries_counted_from_points(self):
        pts = [dict(corner="tt", vdd_v=1.8, temp_c=-40.0, swing_frac_buf_det=0.99, swing_frac_ring_det=0.5),
               dict(corner="tt", vdd_v=1.8, temp_c=27.0, swing_frac_buf_det=0.947, swing_frac_ring_det=0.4),
               dict(corner="tt", vdd_v=1.8, temp_c=125.0, swing_frac_buf_det=0.6, swing_frac_ring_det=0.2)]
        cold = RD.swing_buf_cold_summary(pts)
        self.assertEqual((cold["n_points"], cold["n_at_or_above"]), (2, 1))
        hot = RD.swing_hot_summary(pts)
        self.assertEqual((hot["n_points"], hot["ring_min"]), (1, 0.2))


class Requests(unittest.TestCase):
    def test_matrix_shape(self):
        with tempfile.TemporaryDirectory() as tmp:
            MR.main([tmp])
            names = sorted(os.listdir(tmp))
            self.assertEqual(len(names), RD.EXPECTED_REQUESTS)
            jobs = 0
            for n in names:
                with open(os.path.join(tmp, n, "request.json")) as fh:
                    r = json.load(fh)
                with open(os.path.join(tmp, n, "plan.json")) as fh:
                    plan = json.load(fh)
                self.assertEqual(r["netlist_source"], "schematic")
                jobs += len(r["corners"]["process"])
                self.assertEqual(r["corners"]["temperature_c"], [plan["pvt"]["temp"]])
                self.assertIn("uic", r["analysis"]["args"])
            self.assertEqual(jobs, RD.EXPECTED_JOBS)

    def test_ring3_deck_has_two_stages_and_ctrl5_has_four(self):
        with tempfile.TemporaryDirectory() as tmp:
            MR.main([tmp])
            with open(os.path.join(tmp, "ctrl5--40C-1.62V", "netlist.cir")) as fh:
                c5 = fh.read()
            with open(os.path.join(tmp, "ring3--40C-1.62V", "netlist.cir")) as fh:
                r3 = fh.read()
            # circuit-body instances only: lines starting with x and ending
            # exactly in ro_stage (the inlined .subckt bodies pass parameters,
            # so they do not match)
            stages = lambda deck: sum(
                1 for ln in deck.splitlines()
                if ln.startswith("x") and ln.rstrip().endswith("ro_stage"))
            self.assertEqual(stages(c5), 4)
            self.assertEqual(stages(r3), 2)
            for deck in (c5, r3):
                self.assertIn(".option seed=1", deck)
                # no .control/.temp CARDS (comments may mention them)
                self.assertFalse([ln for ln in deck.splitlines()
                                  if ln.lstrip().startswith((".control", ".temp"))])
                self.assertIn("trnoise(2.0e-3 2e-10 0 0)", deck)

    def test_sc_decks_carry_both_rings_and_the_buffer(self):
        with tempfile.TemporaryDirectory() as tmp:
            MR.main([tmp])
            for cfg in ("sc5", "sc3"):
                with open(os.path.join(tmp, f"{cfg}--40C-1.62V", "netlist.cir")) as fh:
                    deck = fh.read()
                self.assertIn("xbA roA robA vdd 0 ro_buf", deck)
                self.assertIn("VenB enB 0 dc 0", deck)  # stopped ring
                self.assertNotIn("trnoise", deck)       # deterministic

    def test_docstring_matches_request_matrix_and_client_pin(self):
        self.assertIn('klayout-tools==0.9.1', MR.__doc__)
        self.assertIn("39-unit matrix", MR.__doc__)
        self.assertIn("13 `klt sim`", MR.__doc__)


class ControlGates(unittest.TestCase):
    def make_row(self, corner, sigma, tbar):
        return {"config": "ctrl5", "temp_c": -40.0, "vdd_v": 1.62, "corner": corner,
                "tbar": tbar, "sigma_1": sigma, "sigma_1_corrected": RD.quad_correct(sigma)}

    def test_jitter_gate_passes_near_committed(self):
        targets = RD.load_control_targets()
        rows = [self.make_row(c, t["sigma_1_raw"] * (1.02 if c == "ss" else 1.05),
                              t["tbar"] * 1.001)
                for c, t in targets.items()]
        out = RD.control_gate_jitter(rows, targets)
        self.assertEqual(set(out), {"tt", "ss", "ff"})

    def test_jitter_gate_fails_on_tbar_drift(self):
        targets = RD.load_control_targets()
        rows = [self.make_row(c, t["sigma_1_raw"], t["tbar"] * 1.02)
                for c, t in targets.items()]
        with self.assertRaises(RD.ReductionError):
            RD.control_gate_jitter(rows, targets)

    def test_jitter_gate_fails_on_binding_sigma_drift(self):
        targets = RD.load_control_targets()
        rows = [self.make_row(c, t["sigma_1_raw"] * (0.5 if c == "ss" else 1.05),
                              t["tbar"])
                for c, t in targets.items()]
        with self.assertRaises(RD.ReductionError):
            RD.control_gate_jitter(rows, targets)


class CommittedRecordReplay(unittest.TestCase):
    """The committed record must replay from its corners bundle (no simulator)."""

    record = Path(D, "records", "20261121-115332-7b5b48ca.json")

    def test_check_replays(self):
        records = sorted(self.record.parent.glob("*.json"))
        self.assertIn(self.record, records)
        for record in records:
            with self.subTest(record=record.name):
                self.assertEqual(RD.check_record(record), 0)

    def test_saved_sensitivity_and_swing_counts(self):
        red = json.loads(self.record.read_text())["reduction"]
        self.assertEqual([round(v["ring_power_bound_kbps"]) for v in red["draw_sensitivity"].values()],
                         [127, 260, 585, 1040])
        self.assertEqual([v["n_1mbps"] for k, v in red["draw_sensitivity"].items()
                          if k in ("sigma_x1", "sigma_x1.5", "sigma_x2")], [20, 9, 5])
        cold = red["ring3"]["swing_buf_cold"]
        self.assertEqual((cold["n_at_or_above"], cold["n_points"]), (8, 9))
        self.assertEqual(cold["below"][0]["vdd_v"], 1.8)

    def test_altered_rate_fails_replay(self):
        rec = json.loads(self.record.read_text())
        rec["reduction"]["ring_power_bound"]["rate_kbps_ring3"] = 1001.0
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "altered.json")
            path.write_text(json.dumps(rec))
            with self.assertRaisesRegex(RD.ReductionError, r"ring_power_bound\.rate_kbps_ring3"):
                RD.check_record(path)

    def test_missing_control_or_reduction_field_fails_replay(self):
        for section, field in (("control_sc", None), ("control_jitter", "ss"),
                               ("reduction", "draw_sensitivity")):
            with self.subTest(section=section), tempfile.TemporaryDirectory() as tmp:
                rec = json.loads(self.record.read_text())
                if field is None:
                    del rec[section]
                else:
                    del rec[section][field]
                path = Path(tmp, "incomplete.json")
                path.write_text(json.dumps(rec))
                with self.assertRaisesRegex(RD.ReductionError, field or section):
                    RD.check_record(path)

    def test_cold_response_in_hot_slot_fails_emit_and_replay(self):
        rec = json.loads(self.record.read_text())
        src_cdir = Path(D, "corners", rec["record_id"])
        with tempfile.TemporaryDirectory() as tmp:
            reqdir = Path(tmp, "reqdir")
            cdir = Path(tmp, "corners")
            shutil.copytree(src_cdir, cdir)
            for gz in sorted(src_cdir.glob("*.klt-sim.json.gz")):
                nm = gz.name[: -len(".klt-sim.json.gz")]
                sub = reqdir / nm
                sub.mkdir(parents=True)
                shutil.copyfile(src_cdir / f"{nm}.netlist.cir", sub / "netlist.cir")
                shutil.copyfile(src_cdir / f"{nm}.request.json", sub / "request.json")
                shutil.copyfile(src_cdir / f"{nm}.plan.json", sub / "plan.json")
                with gzip.open(gz, "rt") as fh:
                    (sub / "resp.json").write_text(fh.read())
            _, clean_rows = RD.load_reqdir(reqdir)
            self.assertEqual(len(clean_rows), RD.EXPECTED_JOBS)

            shutil.copyfile(reqdir / "sc3--40C-1.98V" / "resp.json",
                            reqdir / "sc3-125C-1.98V" / "resp.json")
            with self.assertRaisesRegex(RD.ReductionError, r"sc3-125C-1\.98V.*process/temperature"):
                RD.load_reqdir(reqdir)

            shutil.copyfile(cdir / "sc3--40C-1.98V.klt-sim.json.gz",
                            cdir / "sc3-125C-1.98V.klt-sim.json.gz")
            with self.assertRaisesRegex(RD.ReductionError, r"sc3-125C-1\.98V.*process/temperature"):
                RD.check_record(self.record, corners_dir=cdir)

            bad_resp = json.loads((reqdir / "sc3--40C-1.98V" / "resp.json").read_text())
            bad_resp["corners"][0]["process"] = "sf"
            with gzip.open(cdir / "sc3--40C-1.98V.klt-sim.json.gz", "wt") as fh:
                json.dump(bad_resp, fh)
            shutil.copyfile(src_cdir / "sc3-125C-1.98V.klt-sim.json.gz",
                            cdir / "sc3-125C-1.98V.klt-sim.json.gz")
            with self.assertRaisesRegex(RD.ReductionError, r"sc3--40C-1\.98V.*process/temperature"):
                RD.check_record(self.record, corners_dir=cdir)

    def test_appended_later_baseline_runs_still_replay_original_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            jdir = Path(tmp, "jitter")
            scdir = Path(tmp, "sc")
            shutil.copytree(RD.JITTER_RECORDS, jdir)
            shutil.copytree(RD.RING5_SC_RECORDS, scdir)

            extra_j = json.loads((jdir / "20260825-060208-54f5715.json").read_text())
            extra_j["record_id"] = "20261201-000000-deadbeef"
            for c in extra_j["corners"]:
                c["measurements"]["sigma_1"] *= 2.0
            (jdir / "20261201-000000-deadbeef.json").write_text(json.dumps(extra_j))

            extra_sc = json.loads((scdir / "20260825-085449-53f1f7a.json").read_text())
            extra_sc["record_id"] = "20261201-000001-deadbeef"
            for c in extra_sc["corners"]:
                c["measurements"]["i_ring_run"] *= 2.0
                c["measurements"]["tbar"] *= 1.5
            (scdir / "20261201-000001-deadbeef.json").write_text(json.dumps(extra_sc))

            with patch.object(RD, "JITTER_RECORDS", jdir), patch.object(RD, "RING5_SC_RECORDS", scdir):
                self.assertEqual(len(RD.load_ring5_grid()), 27)
                self.assertEqual(len(RD.load_ring5_loaded()), 12)
                self.assertEqual(RD.check_record(self.record), 0)
                self.assertEqual(RD.known_answer(), 0)

    def test_markdown_body_matches_committed_record_including_tcq_range(self):
        rec = json.loads(self.record.read_text())
        cdir = Path(D, "corners", rec["record_id"])
        chunks = RD.read_corner_bundle(cdir)
        rows = RD.load_verified_rows(
            chunks,
            netlist_path=lambda n: cdir / f"{n}.netlist.cir",
            request_path=lambda n: cdir / f"{n}.request.json",
        )
        res = RD.study_results(rows)
        body = RD.render_body(rows, res["reduction"], res["control_jitter"], res["control_sc"], res)
        self.assertIn("Post-layout `tcq` is 0.138-0.299 ns", body)
        # The latest record reinterprets the same archived run.
        md_text = (self.record.parent / "20261206-144929-ab31c663.md").read_text()
        md_body = md_text.split("---\n", 1)[1].rsplit("\n---\n", 1)[0]
        self.assertEqual(body, md_body)

    def test_known_answer(self):
        self.assertEqual(RD.known_answer(), 0)


class DerivedNarrative(unittest.TestCase):
    """Verdict text follows the computed inequalities (both sides of each threshold)."""

    rid = "20261121-115332-7b5b48ca"

    @classmethod
    def setUpClass(cls):
        cdir = Path(D, "corners", cls.rid)
        chunks = RD.read_corner_bundle(cdir)
        cls.rows = RD.load_verified_rows(
            chunks, netlist_path=lambda n: cdir / f"{n}.netlist.cir",
            request_path=lambda n: cdir / f"{n}.request.json")
        cls.res = RD.study_results(cls.rows)

    def red(self):
        return json.loads(json.dumps(self.res["reduction"]))

    def body(self, red):
        extra = {**self.res, "verdicts": RD.derive_verdicts(red)}
        return RD.render_body(self.rows, red, self.res["control_jitter"], self.res["control_sc"], extra)

    def test_archived_draw_is_negative_and_2x_crosses(self):
        v = self.res["verdicts"]
        self.assertEqual(self.res["conclusion"], "negative_result")
        self.assertTrue(v["scales"]["sigma_x2"]["crosses_1mbps_at_power_cap"])
        self.assertFalse(v["scales"]["sigma_x1.5"]["crosses_1mbps_at_power_cap"])
        text = self.body(self.red())
        self.assertIn("1040 kbps for a 2x `sigma_1` (5 rings needed; crosses 1 Mbps)", text)
        self.assertIn("260 / 585 / 1,040 kbps bounds", text)

    def test_2x_below_threshold_is_not_reported_as_crossing(self):
        red = self.red()
        red["draw_sensitivity"]["sigma_x2"].update(n_1mbps=red["power"]["n_power_row_ring3"] + 1,
                                                   ring_power_bound_kbps=933.05)
        text = self.body(red)
        self.assertIn("(6 rings needed; stays below 1 Mbps)", text)
        self.assertIn("even at the 2x endpoint the rings-and-buffers model stays below 1 Mbps", text)
        self.assertNotIn("crosses 1 Mbps", text)
        # the active-power paragraph must agree with the sensitivity values, not a literal
        self.assertIn("260 / 585 / 933 kbps bounds", text)
        self.assertNotIn("1,040 kbps", text)

    def test_power_within_budget_stops_generation(self):
        red = self.red()
        red["power"]["SJ_uw"] = 421.8
        with self.assertRaisesRegex(RD.ReductionError, "needs a new interpretation|no longer a negative"):
            RD.derive_verdicts(red)
        red = self.red()
        red["ring_power_bound"]["rate_kbps_ring3"] = 1000.0
        with self.assertRaises(RD.ReductionError):
            RD.derive_verdicts(red)

    def test_idle_wording_follows_limit(self):
        red = self.red()
        for s_xt, sj_xt, phrase in ((264.0, 147.0, "only S exceeds"), (264.0, 250.0, "both S and S+J exceed"),
                                    (190.0, 147.0, "neither S nor S+J exceed")):
            red["idle"]["S_ring5_total_xt_uw"], red["idle"]["S_ring3_total_xt_uw"] = s_xt, sj_xt
            self.assertIn(phrase, self.body(red))

    def test_new_fields_match_reviewed_figures(self):
        ws, sm, i2 = (self.res[k] for k in ("ring3_window_sensitivity", "swing_matched", "idle_two_word"))
        self.assertAlmostEqual(ws["sample_sd_all_s"] * 1e12, 2.499, places=3)
        self.assertAlmostEqual(ws["sample_sd_drop3_s"] * 1e12, 1.496, places=3)
        self.assertAlmostEqual(sm["sc3_ring_loaded"], 0.164832, places=6)
        self.assertAlmostEqual(sm["sc5_ring_loaded"], 0.782288, places=6)
        self.assertAlmostEqual(i2["S_ring3"]["two_word_xt_total_uw"], 117.08, places=2)
        self.assertAlmostEqual(i2["S_ring5"]["two_word_xt_total_uw"], 233.83, places=2)

    def test_latest_record_carries_new_fields(self):
        rec = json.loads(Path(D, "records", "20261206-144929-ab31c663.json").read_text())
        for key in RD.LATE_KEYS:
            self.assertIn(key, rec)
        self.assertEqual(rec["supersedes"], "20261206-121126-e04005cb")

    def test_earlier_record_still_replays_without_bench_conditions(self):
        rec = Path(D, "records", "20261206-100557-837fb99c.json")
        self.assertNotIn("bench_conditions", json.loads(rec.read_text()))
        self.assertEqual(RD.check_record(rec), 0)

    def test_review_findings_are_derived_from_archived_crossings(self):
        ac, si, fr = (self.res["ring3_accumulation_check"], self.res["sampler_inventory"],
                      self.res["sampling_frequency_range"])
        self.assertAlmostEqual(ac["span_s"] * 1e9, 46.71, places=2)
        self.assertAlmostEqual(ac["sigma_1_raw_s"] * 1e12, 2.817, places=3)
        self.assertAlmostEqual(ac["sigma_8_raw_s"] * 1e12, 4.969, places=3)
        self.assertAlmostEqual(ac["sqrt8_sigma_1_s"] * 1e12, 7.967, places=3)
        self.assertAlmostEqual(ac["idealized_rel_1sd"], 0.162, places=3)
        self.assertAlmostEqual(si["extra_dff_standby_uw"], 3.016, places=3)
        self.assertAlmostEqual(si["extra_dff_area_um2"] / 1e6, 0.003216, places=6)
        self.assertEqual((si["area_row_dffs"], si["standby_row_dffs"]), ("N", "N+2"))
        for cfg, lo, hi in (("sc3", 0.345, 2.331), ("sc5", 0.183, 0.619)):
            self.assertAlmostEqual(fr[cfg]["min_hz"] / 1e9, lo, places=3)
            self.assertAlmostEqual(fr[cfg]["max_hz"] / 1e9, hi, places=3)

    def test_prose_states_loaded_values_unknown_and_no_direction(self):
        body = RD.render_body(self.rows, self.res["reduction"], self.res["control_jitter"],
                              self.res["control_sc"], self.res)
        self.assertNotIn("optimistic", body)
        self.assertNotIn("raises the buffer", body)
        self.assertIn("are **unknown**", body)
        self.assertIn("0.345-2.331 GHz (ring3) / 0.183-0.619 GHz (ring5)", body)
        self.assertNotIn("0.4-2.6", body)
        self.assertIn("idealized", body)

    def test_bench_conditions_match_reviewed_figures(self):
        bc = self.res["bench_conditions"]
        self.assertTrue(bc["buffer_output_open"])
        self.assertEqual(bc["buffer_output_decks_checked"], 24)
        self.assertFalse(bc["period_crossings_windowed"])
        self.assertAlmostEqual(bc["settle_from_s"], 20e-9)
        self.assertEqual((bc["sc3_points"], bc["sc3_points_period_ends_before_settle"]), (12, 10))
        self.assertAlmostEqual(bc["hot_point"]["tc3_s"] * 1e9, 2.0012, places=4)
        self.assertAlmostEqual(bc["hot_point"]["tc11_s"] * 1e9, 5.4326, places=4)
        self.assertAlmostEqual(bc["sc3_earliest_tc3"]["tc3_s"] * 1e9, 1.921, places=3)
        self.assertAlmostEqual(bc["sc3_latest_tc11"]["tc11_s"] * 1e9, 30.023, places=3)
        self.assertAlmostEqual(bc["n_max_combine_binding_point"]["tc11_s"] * 1e9, 7.072, places=3)

    def test_loaded_buffer_output_is_detected(self):
        """A deck that hangs a load on the buffer output must not read as open."""
        cdir = Path(D, "corners", self.rid)
        chunks = RD.read_corner_bundle(cdir)
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            for f in cdir.iterdir():
                (tmp / f.name).write_bytes(f.read_bytes())
            sc3 = [n for n, plan, _ in chunks if plan["config"] == "sc3"][0]
            deck = tmp / f"{sc3}.netlist.cir"
            deck.write_text(deck.read_text() + "\nCload robA 0 5f\n")
            ann = RD.bench_annotations(
                chunks, lambda n: tmp / f"{n}.netlist.cir", lambda n: tmp / f"{n}.request.json")
        self.assertEqual(sorted({a["buf_out_other_elements"] for a in ann.values()}), [0, 1])

    def _record_copy(self, rid, drop=()):
        src = Path(D, "records", f"{rid}.json")
        rec = json.loads(src.read_text())
        for k in drop:
            rec.pop(k, None)
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        out = tmp / f"{rid}.json"
        out.write_text(json.dumps(rec))
        return out

    def test_current_record_missing_any_late_key_fails_replay(self):
        for key in RD.LATE_KEYS:
            with self.subTest(key=key):
                path = self._record_copy("20261206-144929-ab31c663", drop=(key,))
                with self.assertRaisesRegex(RD.ReductionError, key):
                    RD.check_record(path)

    def test_legacy_exemptions_are_per_format(self):
        # the third record predates only bench_conditions; dropping another key still fails
        path = self._record_copy("20261206-100557-837fb99c", drop=("verdicts",))
        with self.assertRaisesRegex(RD.ReductionError, "verdicts"):
            RD.check_record(path)
        # an unlisted record id gets no exemption
        rec = json.loads(Path(D, "records", "20261206-100557-837fb99c.json").read_text())
        rec["record_id"] = "20261299-000000-feedface"
        tmp = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "r.json").write_text(json.dumps(rec))
        with self.assertRaises(RD.ReductionError):
            RD.check_record(tmp / "r.json")

    def test_intact_records_still_replay(self):
        for rid in RD.LEGACY_MISSING_KEYS:
            self.assertEqual(RD.check_record(Path(D, "records", f"{rid}.json")), 0)
        self.assertEqual(RD.check_record(Path(D, "records", "20261206-121126-e04005cb.json")), 0)
        self.assertEqual(RD.check_record(Path(D, "records", "20261206-144929-ab31c663.json")), 0)

    def _annotate(self, edit_deck=None, edit_request=None):
        cdir = Path(D, "corners", self.rid)
        chunks = RD.read_corner_bundle(cdir)
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            for f in cdir.iterdir():
                (tmp / f.name).write_bytes(f.read_bytes())
            sc3 = [n for n, plan, _ in chunks if plan["config"] == "sc3"][0]
            if edit_deck:
                deck = tmp / f"{sc3}.netlist.cir"
                deck.write_text(edit_deck(deck.read_text()))
            if edit_request:
                req = tmp / f"{sc3}.request.json"
                data = json.loads(req.read_text())
                for m in data["measurements"]:
                    if m["name"] in ("tc3", "tc11"):
                        m["spice"] = edit_request(m["spice"])
                req.write_text(json.dumps(data))
            return RD.bench_annotations(
                chunks, lambda n: tmp / f"{n}.netlist.cir", lambda n: tmp / f"{n}.request.json")

    def test_loaded_buffer_output_node_case_is_ignored(self):
        for spelling in ("robA", "ROBA", "RoBa"):
            with self.subTest(spelling=spelling):
                ann = self._annotate(lambda t: t + f"\nCsample {spelling} 0 5f\n")
                self.assertEqual(sorted({a["buf_out_other_elements"] for a in ann.values()}), [0, 1])

    def test_delayed_or_windowed_crossings_fail_closed(self):
        for suffix in (" td=20n", " from=20n", " cross=1"):
            with self.subTest(suffix=suffix):
                with self.assertRaisesRegex(RD.ReductionError, "unsupported period-crossing"):
                    self._annotate(edit_request=lambda sp: sp + suffix)

    def test_narrative_refuses_if_bench_conditions_change(self):
        red = json.loads(json.dumps(self.res))
        red["bench_conditions"]["buffer_output_open"] = False
        with self.assertRaises(RD.ReductionError):
            RD.render_body(self.rows, red["reduction"], red["control_jitter"], red["control_sc"], red)


if __name__ == "__main__":
    unittest.main(verbosity=2)
