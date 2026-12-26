#!/usr/bin/env python3
"""Unit tests for sim/raw-rate-row-options/ (issue #600).

No simulator and no PDK: synthetic measurements, the COMMITTED baseline
records, and this campaign's own committed corners bundle only.

    python3 sim/tests/test_raw_rate_options.py
"""
import gzip
import io
import json
import random
import math
import os
import re
import shutil
import sys
import tempfile
import unittest
from unittest import mock
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
D = os.path.join(HERE, "..", "raw-rate-row-options")
sys.path.insert(0, os.path.join(HERE, "..", "bin"))
from loadmod import load_module  # noqa: E402

MR = load_module("rrro_mr", os.path.join(D, "make-requests.py"))
RD = load_module("rrro_rd", os.path.join(D, "reduce.py"))
EE = load_module("rrro_ee", os.path.join(D, "make-ee-jitter-requests.py"))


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


class EEJitterRequests(unittest.TestCase):
    def test_prepares_binding_corner_draws_and_matched_noise_off_controls(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            self.assertEqual(EE.make_requests(out), 21)
            for config, process in EE.POINTS:
                slots = sorted(out.glob(f"{config}-{process}-*"))
                self.assertEqual(len(slots), 7)
                for slot in slots:
                    plan = json.loads((slot / "plan.json").read_text())
                    request = json.loads((slot / "request.json").read_text())
                    deck = (slot / "netlist.cir").read_text()
                    active_noise = [line for line in deck.splitlines() if line.startswith("Vn") and "trnoise(" in line]
                    self.assertEqual(bool(active_noise), plan["noise_on"])
                    self.assertEqual(request["backend"], "batch")
                    self.assertEqual(request["corners"], {"process": [process], "temperature_c": [-40.0]})
                    self.assertIn(f'.option seed={plan["seed_card"]}', deck)
                    stop = "25u" if "-long-" in slot.name else "160n"
                    self.assertEqual(plan["stop"], stop)
                    self.assertEqual(request["analysis"]["args"], f"20p {stop} 0 20p uic")
                    crossings = [m for m in request["measurements"] if "crossings" in m]
                    self.assertEqual(len(crossings), 1)
                    self.assertEqual(crossings[0]["crossings"], {
                        "signal": "v(ro)", "level": 0.81, "edge": "rise",
                        "from": "20n", "to": stop, "max": 20000,
                    })
                    self.assertEqual(request["options"]["save_vectors"], ["v(ro)"])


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

    def test_strict_power_cap_at_and_around_equality(self):
        for per_ring, expected in ((99.99, 5), (100.0, 4), (100.01, 4), (500.0, 0)):
            with self.subTest(per_ring=per_ring):
                self.assertEqual(RD.power_limited_count(per_ring), expected)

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


def assert_record_markdown(case, path):
    rec = json.loads(path.read_text())
    case.assertEqual(path.stem, rec["record_id"])
    if rec.get("record_type") in ("ee_local_probes", "ee_fleet_jitter"):
        # The EE replay includes both JSON and Markdown equality.
        case.assertEqual(RD.check_record(path), 0)
        return
    chunks, rows = RD.archived_rows(rec)
    stamp = RD.batch_provenance(chunks)["worker_pdk_stamp"]
    res = RD.study_results(rows, stamp, legacy=rec["record_id"] in RD.PRE_EE_REVIEW_RECORDS,
                           port_rename=rec["record_id"] not in RD.PRE_PORT_RENAME_RECORDS)
    body = RD.render_body(rows, res["reduction"], res["control_jitter"], res["control_sc"], res,
                          reuses_archive=rec.get("supersedes") not in (None, "(none)"))
    md = path.with_suffix(".md").read_text()
    header, rest = md.split("---\n", 1)
    saved_body, footer = rest.rsplit("\n---\n", 1)
    case.assertEqual(body, saved_body)
    parent = rec.get("supersedes")
    if parent == "(none)":
        parent = None
    case.assertIn(f"- Supersedes: {parent or '(none)'}", footer.splitlines())
    if parent is not None:
        case.assertTrue((path.parent / f"{parent}.json").is_file())
        case.assertIn(f"]({parent}.md)", header)
    case.assertIn("Post-layout `tcq` is 0.138-0.299 ns", body)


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

    def test_current_record_markdown_replays_from_each_cited_bundle(self):
        for path in self.record.parent.glob("*.json"):
            if path.stem not in RD.PRE_RAW_VALID_RECORDS:
                with self.subTest(record=path.stem):
                    assert_record_markdown(self, path)

    def test_known_answer(self):
        self.assertEqual(RD.known_answer(), 0)


class RecordPublication(unittest.TestCase):
    original = "20261121-115332-7b5b48ca"
    prior = "20261206-144929-ab31c663"
    low = "ring3--40C-1.62V"
    high = "ring3--40C-1.98V"

    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.study = self.tmp / "sim" / RD.SLUG
        self.reqdir = self.tmp / "requests"
        self.records = self.study / "records"
        self.records.mkdir(parents=True)
        for rid in (self.original, self.prior):
            for ext in ("json", "md"):
                shutil.copy(Path(D, "records", f"{rid}.{ext}"), self.records)
        self.archive = self.study / "corners" / self.original
        shutil.copytree(Path(D, "corners", self.original), self.archive)
        for name, plan, resp in RD.read_corner_bundle(self.archive):
            job = self.reqdir / name
            job.mkdir(parents=True)
            for stem in ("request.json", "netlist.cir"):
                shutil.copy(self.archive / f"{name}.{stem}", job / stem)
            (job / "plan.json").write_text(json.dumps(plan))
            (job / "resp.json").write_text(json.dumps(resp))
        now, sha, self.rid = RD.new_record_id(RD.REPO)
        self.enterContext(patch.object(RD, "new_record_id", return_value=(now, sha, self.rid)))
        self.enterContext(patch.object(RD, "REPO", self.tmp))
        self.enterContext(patch.object(RD, "HERE", self.study))

    def assert_rejected_on_emit_and_replay(self, message):
        chunks, missing = RD.load_request_dir(self.reqdir)
        self.assertFalse(missing)
        altered = self.tmp / "altered"
        RD.write_corner_bundle(altered, self.reqdir, chunks, records_dir=self.records, rid="scratch")
        with self.assertRaisesRegex(RD.ReductionError, message):
            RD.emit_record(self.reqdir)
        with self.assertRaisesRegex(RD.ReductionError, message):
            RD.check_record(self.records / f"{self.prior}.json", corners_dir=altered)
        self.assertFalse((self.study / "corners" / self.rid).exists())
        self.assertFalse((self.records / f"{self.rid}.json").exists())
        shutil.rmtree(altered)

    def test_swapped_voltage_plans(self):
        a, b = (self.reqdir / slot / "plan.json" for slot in (self.low, self.high))
        first, second = a.read_bytes(), b.read_bytes()
        a.write_bytes(second)
        b.write_bytes(first)
        self.assert_rejected_on_emit_and_replay("executed bench")

    def test_five_stage_measurement_in_three_stage_slot(self):
        for fname in ("resp.json", "netlist.cir", "request.json"):
            shutil.copy(self.reqdir / "ctrl5--40C-1.62V" / fname, self.reqdir / self.low / fname)
        self.assert_rejected_on_emit_and_replay("executed bench")

    def test_required_measurements_must_be_finite_numbers(self):
        families = (("sc3-125C-1.98V", "iddr_run"), (self.low, "vmax_ss"))
        for slot, meas in families:
            path = self.reqdir / slot / "resp.json"
            original = path.read_text()
            for bad in (False, True, "NaN", "1.0", float("nan"), float("inf")):
                with self.subTest(slot=slot, meas=meas, bad=repr(bad)):
                    resp = json.loads(original)
                    hit = 0
                    for unit in resp["corners"]:
                        for m in unit["measurements"]:
                            if m["name"] == meas:
                                m["value"] = bad
                                hit += 1
                    self.assertGreater(hit, 0)
                    path.write_text(json.dumps(resp))
                    self.assert_rejected_on_emit_and_replay("non-numeric or non-finite")
            path.write_text(original)

    def test_reject_unidentified_or_inconsistent_batch(self):
        path = self.reqdir / self.low / "resp.json"
        original = path.read_text()
        peer = json.loads((self.reqdir / self.high / "resp.json").read_text())["environment"]
        for case, message in (("local", "batch job ID"), ("missing", "batch job ID"),
                              ("duplicate", "batch job ID"), ("digest", "provenance differs"),
                              ("scope", "provenance differs"), ("worker", "provenance differs")):
            with self.subTest(case=case):
                resp = json.loads(original)
                env = resp["environment"]
                if case == "local":
                    env["backend"]["resolved"] = "local"
                    del env["remote"]
                elif case == "missing":
                    del env["remote"]["job_id"]
                elif case == "duplicate":
                    env["remote"]["job_id"] = peer["remote"]["job_id"]
                elif case == "digest":
                    env["models_lib_sha256"] = "0" * 64
                elif case == "scope":
                    env["models_lib_sha256_scope"] = "worker"
                else:
                    env["remote"]["worker_environment"]["pdk"]["stamp_text"] = "another installation"
                path.write_text(json.dumps(resp))
                self.assert_rejected_on_emit_and_replay(message)

    def test_fresh_record_provenance_replays(self):
        self.assertEqual(RD.emit_record(self.reqdir), 0)
        path = self.records / f"{self.rid}.json"
        saved = json.loads(path.read_text())
        prior = json.loads((self.records / f"{self.prior}.json").read_text())
        fields = ("jobs", "backend", "models_lib_sha256", "models_lib_sha256_scope",
                  "worker_pdk_stamp", "worker_model_inputs", "archived_netlist_source")
        for key in fields:
            self.assertEqual(saved["klt_sim"][key], prior["klt_sim"][key])
        worker = saved["klt_sim"]["worker_pdk"]
        self.assertEqual(worker["stamp_scope"], "executed")
        self.assertEqual(worker["stamp_text"], saved["klt_sim"]["worker_pdk_stamp"])
        self.assertEqual(RD.check_record(path), 0)
        saved["klt_sim"]["jobs"].pop()
        path.write_text(json.dumps(saved))
        with self.assertRaisesRegex(RD.ReductionError, "jobs"):
            RD.check_record(path)

    def test_fresh_draw_and_correction_replay_in_one_directory(self):
        # The correction cites the original bundle. The later fresh record owns a different draw.
        correction_id = "20261206-230000-abcd1234"
        now, sha, _ = RD.new_record_id(RD.REPO)
        with patch.object(RD, "new_record_id", return_value=(now, sha, correction_id)):
            self.assertEqual(RD.emit_superseding(self.prior), 0)
        response = self.reqdir / "ring3-27C-1.8V" / "resp.json"
        data = json.loads(response.read_text())
        tt = next(c for c in data["corners"] if c["process"] == "tt")
        next(m for m in tt["measurements"] if m["name"] == "tc10")["value"] += 3e-12
        response.write_text(json.dumps(data))
        self.assertEqual(RD.emit_record(self.reqdir), 0)

        correction = self.records / f"{correction_id}.json"
        fresh = self.records / f"{self.rid}.json"
        corrected = json.loads(correction.read_text())
        self.assertEqual(corrected["supersedes"], self.prior)
        correction_md = correction.with_suffix(".md").read_text()
        fresh_md = fresh.with_suffix(".md").read_text()
        self.assertIn(f"]({self.prior}.md)", correction_md)
        self.assertIn("This interpretation replays the same 39 archived units and adds no new simulation.", correction_md)
        self.assertNotIn("This record reports a newly submitted batch", correction_md)
        self.assertIn("This record reports a newly submitted batch of 39 units.", fresh_md)
        self.assertNotIn("adds no new simulation", fresh_md)
        self.assertIn("the ctrl5 runs are not repeated here.", correction_md)
        self.assertIn("one new draw per\nprocess is recorded in the new corner bundle", fresh_md)
        self.assertNotIn("the ctrl5 runs are not repeated here.", fresh_md)
        self.assertEqual(json.loads(fresh.read_text())["supersedes"], "(none)")
        self.assertNotEqual(corrected["reduction"], json.loads(fresh.read_text())["reduction"])
        for path in (correction, fresh):
            with self.subTest(record=path.stem):
                self.assertEqual(RD.check_record(path), 0)
                assert_record_markdown(self, path)

    def test_fresh_collision_releases_only_its_bundle(self):
        existing = self.records / f"{self.rid}.md"
        existing.write_text("existing record")
        with redirect_stdout(io.StringIO()) as output:
            self.assertNotEqual(RD.emit_record(self.reqdir), 0)
        self.assertNotIn("written", output.getvalue())
        self.assertEqual(existing.read_text(), "existing record")
        self.assertFalse((self.study / "corners" / self.rid).exists())
        self.assertFalse((self.records / f"{self.rid}.json").exists())

    def test_superseding_collision_preserves_first_parent(self):
        self.assertEqual(RD.emit_superseding(self.prior), 0)
        path = self.records / f"{self.rid}.json"
        first = path.read_bytes()
        with redirect_stdout(io.StringIO()) as output:
            self.assertNotEqual(RD.emit_superseding(self.original), 0)
        self.assertNotIn("written", output.getvalue())
        self.assertEqual(path.read_bytes(), first)
        self.assertEqual(json.loads(first)["supersedes"], self.prior)


class EEProbeReduction(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ee = load_module("test_raw_rate_ee", Path(D) / "reduce-ee-probes.py")

    def test_short_window_reuses_committed_estimator(self):
        times = [20e-9 + i * 4.8e-9 + (i % 3) * 2e-12 for i in range(21)]
        expected = RD.estimator(times)
        result = self.ee.accumulation(times, (1, 2, 4, 8))
        self.assertEqual(result["period_s"], expected["tbar"])
        for k in (1, 2, 4, 8):
            self.assertAlmostEqual(result["lags"][str(k)]["sigma_s"], expected[f"sigma_{k}"], places=22)

    def test_truncated_crossing_series_is_refused(self):
        with self.assertRaisesRegex(self.ee.RD.ReductionError, "truncated"):
            self.ee.crossings({"value": 3, "crossings": {
                "times": [2e-8, 3e-8], "edges": ["rise", "rise"], "truncated": True,
            }})

    def test_changed_local_probe_reduction_fails_replay(self):
        record = next(p for p in Path(D, "records").glob("*.json")
                      if json.loads(p.read_text()).get("record_type") == self.ee.TYPE)
        data = json.loads(record.read_text())
        data["ee_probes"]["jitter"]["lag20"] += 1
        with tempfile.TemporaryDirectory() as tmp:
            altered = Path(tmp) / record.name
            altered.write_text(json.dumps(data))
            with self.assertRaisesRegex(RD.ReductionError, "lag20"):
                RD.check_record(altered)

    RID = "20261221-055902-16d5a0f9"

    def _reduce_with_alias(self, alias):
        """Reduce the archived bundle, serving each slot's files from alias.get(slot, slot)."""
        cdir = Path(D, "corners", self.RID)
        chunks = {n: (p, r) for n, p, r in RD.read_corner_bundle(cdir)}
        swapped = [(n, *chunks[alias.get(n, n)]) for n in sorted(chunks)]
        src = lambda n: alias.get(n, n)
        return self.ee.reduce(swapped, lambda n: cdir / f"{src(n)}.netlist.cir",
                              lambda n: cdir / f"{src(n)}.request.json")

    def test_archived_inputs_reduce_unaliased(self):
        self.assertEqual(self._reduce_with_alias({})["jitter"]["lag20"],
                         json.loads(next(Path(D, "records").glob(f"{self.RID}.json")).read_text())["ee_probes"]["jitter"]["lag20"])

    def test_short_request_in_long_slot_fails_emit_and_replay(self):
        archive = Path(D, "corners", self.RID)
        original = Path(D, "records", f"{self.RID}.json")
        with tempfile.TemporaryDirectory(dir=self.ee.REPO) as tmp:
            bundle = Path(tmp, "bundle")
            shutil.copytree(archive, bundle)
            shutil.copyfile(bundle / "jitter-short-1.request.json", bundle / "jitter-long-1.request.json")
            # A record published from the swapped request would cite its actual hash.
            summary = json.loads(original.read_text())
            inputs = summary["ee_probes"]["inputs"]
            inputs["jitter-long-1"]["request_sha256"] = inputs["jitter-short-1"]["request_sha256"]
            record = Path(tmp, original.name)
            record.write_text(json.dumps(summary))
            shutil.copyfile(original.with_suffix(".md"), record.with_suffix(".md"))
            with self.subTest(entry="replay"), self.assertRaisesRegex(
                    self.ee.RD.ReductionError, "jitter-long-1: request analysis"):
                self.ee.check_record(record, corners_dir=bundle)

            requests = Path(tmp, "requests")
            for name, plan, response in RD.read_corner_bundle(bundle):
                slot = requests / name
                slot.mkdir(parents=True)
                (slot / "plan.json").write_text(json.dumps(plan))
                (slot / "resp.json").write_text(json.dumps(response))
                for filename in ("netlist.cir", "request.json"):
                    shutil.copyfile(bundle / f"{name}.{filename}", slot / filename)
            with patch.object(self.ee, "HERE", Path(tmp, "study")), self.assertRaisesRegex(
                    self.ee.RD.ReductionError, "jitter-long-1: request analysis"):
                self.ee.emit(requests)
            self.assertFalse(Path(tmp, "study").exists())

    def test_short_crossing_window_in_long_analysis_is_refused(self):
        archive = Path(D, "corners", self.RID)
        name = "jitter-long-1"
        plan = json.loads((archive / f"{name}.plan.json").read_text())
        with gzip.open(archive / f"{name}.klt-sim.json.gz", "rt") as fh:
            response = json.load(fh)
        request = json.loads((archive / f"{name}.request.json").read_text())
        crossing = next(m["crossings"] for m in request["measurements"] if m["name"] == "ro_rises")
        crossing["to"] = "160n"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "request.json")
            path.write_text(json.dumps(request))
            with self.assertRaisesRegex(self.ee.RD.ReductionError, "jitter-long-1: request measurements"):
                self.ee.verified_measurements(name, plan, response, archive / f"{name}.netlist.cir", path)

    def test_exchanged_buffer_geometry_is_refused(self):
        alias = {"buffer-ring3-p1-n1-cld0.5f": "buffer-ring5-p1-n1-cld0.5f",
                 "buffer-ring5-p1-n1-cld0.5f": "buffer-ring3-p1-n1-cld0.5f"}
        with self.assertRaisesRegex(self.ee.RD.ReductionError, "plan does not match the named geometry"):
            self._reduce_with_alias(alias)

    def test_buffer_deck_must_match_named_geometry(self):
        cdir = Path(D, "corners", self.RID)
        name = "buffer-ring3-p1-n1-cld0.5f"
        plan = json.loads((cdir / f"{name}.plan.json").read_text())
        deck = (cdir / f"{name}.netlist.cir").read_text()
        self.ee.check_slot_geometry(name, plan, deck)
        with self.assertRaisesRegex(self.ee.RD.ReductionError, "executed ring stages"):
            self.ee.check_slot_geometry(name, plan, deck.replace("x1A ", "x1A_ ", 1).replace("x1A_", "z1A", 1))
        other = (cdir / "buffer-ring3-p2-n1-cld0.5f.netlist.cir").read_text()
        with self.assertRaisesRegex(self.ee.RD.ReductionError, "buffer devices"):
            self.ee.check_slot_geometry(name, plan, other)

    def test_duplicated_jitter_draw_is_refused(self):
        alias = {f"jitter-short-{i}": "jitter-short-1" for i in (2, 3, 4)}
        with self.assertRaisesRegex(self.ee.RD.ReductionError, "jitter seed does not match"):
            self._reduce_with_alias(alias)

    def test_fresh_report_carries_only_supplied_execution_note(self):
        result = self._reduce_with_alias({})
        self.assertNotIn("AWS", self.ee.render(result))
        self.assertIn("ran on the fleet", self.ee.render(result, "ran on the fleet"))
        self.assertIn("AWS CLI", self.ee.render(result, self.ee.LEGACY_NOTE))

    def test_local_probe_generator_prepares_both_controls_and_clocked_dff(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "local-probes"
            self.assertEqual(self.ee.prepare_local(out), 0)
            self.assertEqual({p.name for p in out.iterdir()}, self.ee.SLOTS)
            request = json.loads((out / "buffer-ring3-p1-n1-cld0.5f" / "request.json").read_text())
            self.assertIn("roA_rises", {m["name"] for m in request["measurements"]})
            self.assertIn("q_9_max", {m["name"] for m in request["measurements"]})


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
        cls.stamp = RD.batch_provenance(chunks)["worker_pdk_stamp"]
        cls.res = RD.study_results(cls.rows, cls.stamp)

    def red(self):
        return json.loads(json.dumps(self.res["reduction"]))

    def body(self, red):
        extra = {**self.res, "verdicts": RD.derive_verdicts(red)}
        return RD.render_body(self.rows, red, self.res["control_jitter"], self.res["control_sc"], extra, reuses_archive=True)

    def test_archived_draw_is_negative_and_2x_crosses(self):
        v = self.res["verdicts"]
        self.assertEqual(self.res["conclusion"], "negative_result")
        self.assertTrue(v["scales"]["sigma_x2"]["crosses_1mbps_at_power_cap"])
        self.assertFalse(v["scales"]["sigma_x1.5"]["crosses_1mbps_at_power_cap"])
        text = self.body(self.red())
        self.assertIn("1040 kbps for a 2x `sigma_1` (5 rings needed; crosses 1 Mbps)", text)
        self.assertIn("260 / 585 / 1,040 kbps bounds", text)

    def test_ee_review_stresses_clock_and_withholds_usable_rate(self):
        review = self.res["ee_review_evidence"]
        ss = review["clock_sensitivity"]["historical_ss"]
        tt = review["clock_sensitivity"]["matched_min"]
        self.assertAlmostEqual(ss["sigma8_variance_ratio"], 0.6401, places=4)
        self.assertAlmostEqual(tt["sigma8_variance_ratio"], 0.5325, places=4)
        self.assertLess(ss["q_if_ratio_persisted"], review["model_q_h0"])
        self.assertAlmostEqual(tt["model_clock_hz"] / 1e3, 51.34, places=2)
        self.assertAlmostEqual(review["historical_ring5_accumulation"]["min_ratio"], 0.220, places=3)
        self.assertAlmostEqual(review["historical_ring5_accumulation"]["max_ratio"], 3.222, places=3)
        self.assertAlmostEqual(review["hot_buffer"]["buffer3_to_ring_current"], 1.50, places=2)
        self.assertIsNone(review["usable_rate_ceiling_hz"])
        self.assertEqual(review["ring3_buffer_loaded_logic_levels"], "unmeasured")
        self.assertEqual(review["sigma_sensitivity"]["sigma_x0.5"]["n_1mbps"], 77)
        self.assertEqual(review["sigma_sensitivity"]["sigma_x0.7"]["n_1mbps"], 40)
        factors = review["same_batch_gain_factors"]
        self.assertAlmostEqual(factors["sigma_ratio_squared"] * factors["period_ratio_cubed"],
                               self.res["baseline_comparison"]["gain_vs_batch_ring5"])
        text = self.body(self.red())
        self.assertIn("The >1 Mbps target remains unmet", text)
        self.assertIn("A permissible hardware sample clock remains unestablished", text)
        self.assertIn("Hold its N and rate as diagnostic arithmetic only", text)
        self.assertNotIn("50 kbps is proposed", text)

    def test_mismatch_examples_and_adjacent_gaps(self):
        corners = self.res["mismatch_corners"]
        self.assertEqual({c: d["n_at_2pct"] for c, d in corners.items()}, {"ff": 8, "ss": 6, "tt": 9})
        red = self.red()
        for n, expected in ((8, 0), (9, 8)):
            red["ring3"]["n_min_entropy_1mbps"] = n
            red["lock"]["S_ring3_hypothetical_from_ring5_ff"] = RD.lock_proximity(n, 1.1686, 2.74)
            text = self.body(red)
            row = next(line for line in text.splitlines() if line.startswith("| S+J (ring3) |"))
            self.assertIn(f"{expected} adjacent under equal log spacing", row)
        self.assertIn("0.3633–0.3709 and maximum modeled bias 3.19e-07", text)
        self.assertIn("0.5377–0.5442", text)

    def test_proximity_fields_distinguish_draws_models_and_physical_locking(self):
        lock = self.res["reduction"]["lock"]
        self.assertNotIn("n_lock_free_max", lock)
        self.assertEqual(lock["ring5_ff_nominal_2pct_packing_limit"], 8)
        self.assertEqual(lock["physical_injection_locking"], "undetermined")
        ff = self.res["mismatch_corners"]["ff"]
        self.assertEqual((ff["draws_with_gap_below_2pct"], ff["valid_four_ring_draws"]), (14, 30))
        transfer = lock["S_ring3_hypothetical_from_ring5_ff"]
        self.assertAlmostEqual(transfer["expected_pairs_within_2pct_unspaced"], 74.23, places=2)
        self.assertAlmostEqual((transfer["adjacent_spacing_in_span"] - 1) * 100, 0.8234, places=4)
        row = next(line for line in self.body(self.red()).splitlines() if line.startswith("| S+J (ring3) |"))
        for term in ("unmeasured", "hypothetical", "ring5 ff", "~74", "19 adjacent"):
            self.assertIn(term, row)

    def test_five_stage_rate_uses_matched_grid_minimum(self):
        red = self.res["reduction"]
        self.assertAlmostEqual(red["ring_power_bound"]["rate_kbps_ring5"], 89.8399133, places=6)
        ring5 = red["ring5"]
        self.assertEqual(ring5["matched_points"], 12)
        self.assertEqual(ring5["binding_corner"], [-40.0, 1.62, "tt"])
        self.assertAlmostEqual(ring5["k"], 76.3136831, places=6)
        self.assertEqual(ring5["n_min_entropy_1mbps"], 78)
        self.assertAlmostEqual(red["committed"]["ceiling_kbps"], 77.66, places=2)
        self.assertIn("89.84 kbps at N = 7", self.body(red))

    def test_option_s_sizing_follows_a_change_in_the_limiting_corner(self):
        loaded = RD.load_ring5_loaded()
        point = (125.0, 1.98, "tt")
        loaded[point]["t0_loaded_s"] *= 4
        with patch.object(RD, "load_ring5_loaded", return_value=loaded):
            red = RD.full_reduction([r.copy() for r in self.rows], self.res["mismatch_corners"])
        sigma = next(row["sigma_1"] for row in RD.load_ring5_grid()
                     if (row["temp_c"], row["vdd_v"], row["corner"]) == point)
        k = sigma ** 2 / loaded[point]["t0_loaded_s"] ** 3
        n = math.ceil(1e6 * red["q_required"] / k)
        self.assertEqual(red["ring5"]["binding_corner"], list(point))
        self.assertEqual(red["ring5"]["n_min_entropy_1mbps"], n)
        self.assertAlmostEqual(red["ring_power_bound"]["rate_kbps_ring5"], 7 * k / red["q_required"] / 1e3)
        self.assertIn(f"giving {4 * k / red['q_required'] / 1e3:.2f} kbps at N = 4", self.body(red))
        self.assertAlmostEqual(red["power"]["S_uw"], n * red["power"]["ring5_peak_power"]["per_ring_uw"])
        self.assertIn(f"| S only (ring5) | requires N = {n} |", self.body(red))
        self.assertEqual(red["committed"], self.res["reduction"]["committed"])

    def test_each_topology_selects_peak_watts_across_voltages(self):
        rows = [r.copy() for r in self.rows]
        # At 1.80 V both currents exceed the hot currents, yet both powers are lower.
        for r in rows:
            if (r["temp_c"], r["corner"]) == (27, "ff") and r["config"] in ("sc3", "sc5"):
                current_ua = {"sc3": 43, "sc5": 35}[r["config"]]
                r["i_ring_run_a"] = current_ua * 1e-6 - r["i_buf_a"]
        reduced = RD.full_reduction(rows, self.res["mismatch_corners"])
        for family, peak_uw, cap in (("ring3", 84.360078, 5), ("ring5", 66.306636, 7)):
            power = reduced["power"]
            self.assertEqual(power["n_power_row_" + family], cap)
            self.assertEqual(power[family + "_peak_power"]["point"], [125.0, 1.98, "ff"])
            self.assertAlmostEqual(power[family + "_peak_power"]["per_ring_uw"], peak_uw)
        self.assertAlmostEqual(reduced["ring_power_bound"]["rate_kbps_ring3"], 260.02, places=2)

    def test_budget_equality_fails_and_conclusion_follows_peak_corner(self):
        rows = [r.copy() for r in self.rows]
        r = next(r for r in rows if (r["config"], r["temp_c"], r["corner"]) == ("sc3", 27, "ff"))
        r["i_ring_run_a"] = 100 / r["vdd_v"] / 1e6 - r["i_buf_a"]
        result = RD.study_results(rows, self.stamp)
        power = result["reduction"]["power"]
        self.assertEqual(power["ring3_peak_power"]["per_ring_uw"], 100.0)
        self.assertEqual(power["n_power_row_ring3"], 4)
        self.assertEqual(result["verdicts"]["ring3_power_cap_ring_buffer_uw"], 400.0)
        doubled = result["verdicts"]["scales"]["sigma_x2"]
        self.assertEqual(doubled["ring_buffer_uw_at_n_1mbps"], 500.0)
        self.assertFalse(doubled["ring_buffer_meets_power_row_at_n_1mbps"])
        self.assertFalse(doubled["crosses_1mbps_at_power_cap"])
        self.assertIn("ring3 at ff / 27 C / 1.8 V", result["limiting_quantity"])
        body = RD.render_body(rows, result["reduction"], result["control_jitter"], result["control_sc"], result,
                              reuses_archive=True)
        self.assertIn("At ff / 27 C / 1.8 V their rings and buffers alone draw 2.00 mW", body)
        self.assertIn("even at the 2x endpoint the rings-and-buffers model stays below 1 Mbps", body)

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

    def test_gain_baselines_and_sampler_core_power(self):
        comparison = self.res["baseline_comparison"]
        self.assertTrue(comparison["historical_ring5_pdk"].startswith("c6d73a35"))
        self.assertIn("f6eeac7d", comparison["study_pdk"])
        self.assertAlmostEqual(comparison["batch_ring5_k"], 67.272, places=3)
        self.assertAlmostEqual(comparison["gain_vs_batch_ring5"], 4.60, places=2)
        body = self.body(self.red())
        self.assertIn("**4.02x**", body)
        self.assertIn("**4.60x**", body)
        row = next(line for line in body.splitlines() if line.startswith("| committed (ring5, analog XOR)"))
        for term in ("**FAIL**", "519.1/577.2", "569.1/599.6", "20 µs", "schematic/extracted",
                     "`raw_valid` read 0.397 mV", "D is `xo`", "`ring_bit1`, which read 1.980 V",
                     "4 of 4 legs exceed 500 µW"):
            self.assertIn(term, row)
        self.assertNotIn("D input tied high", body)

    def test_historical_and_matched_grid_estimates_are_identified(self):
        body = self.body(self.red())
        for term in ("H(Q) = 0.5415", "= 0.415", "known-phase", "sampled XOR",
                     "51.78 kbps at N = 4", "51.34 kbps at N = 4", "20× below 1 Mbps",
                     "**77.66 kbps**", "**104.0 kbps**", "how pulse loss affects sampled"):
            self.assertIn(term, body)
        row = next(line for line in body.splitlines() if line.startswith("| committed (ring5, analog XOR)"))
        self.assertIn("At N = 4, the matched-grid estimate is 51.34 kbps", row)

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
                              self.res["control_sc"], self.res, reuses_archive=True)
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
        current = max(p for p in Path(D, "records").glob("*.json")
                      if "klt_sim" in json.loads(p.read_text()))
        for key in RD.LATE_KEYS:
            with self.subTest(key=key):
                path = self._record_copy(current.stem, drop=(key,))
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
            RD.render_body(self.rows, red["reduction"], red["control_jitter"], red["control_sc"], red,
                           reuses_archive=True)


class FleetJitterReduction(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fj = load_module("test_raw_rate_fleet", Path(D) / "reduce-fleet-jitter.py")

    def test_campaign_has_21_requests_plus_the_control(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self.fj.JITTER.make_requests(Path(tmp) / "req"), 21)
            self.fj.prepare_baseline(Path(tmp) / "req")
            self.assertEqual(sorted(p.name for p in (Path(tmp) / "req").iterdir()), sorted(self.fj.SLOTS))

    def synthetic_campaign(self, req, control_scale=1.0):
        """Fabricated fleet responses (not simulator output) over the real generated requests."""
        fj = self.fj
        fj.JITTER.make_requests(req)
        fj.prepare_baseline(req)
        target = RD.load_control_targets()["ss"]
        chunks = []
        for name in sorted(fj.SLOTS):
            request = json.loads((req / name / "request.json").read_text())
            plan = json.loads((req / name / "plan.json").read_text())
            rng = random.Random(name)
            if name == fj.BASELINE:
                # Alternate periods so that sigma_1 equals the committed value.
                t = [1e-9]
                for i in range(20):
                    t.append(t[-1] + target["tbar"] * control_scale
                             + (-1) ** i * target["sigma_1_raw"] * (19 / 20) ** 0.5)
                values = {n: {"value": v} for n, v in zip(RD.TC_NAMES, t)}
                values.update({m["name"]: {"value": 0.0} for m in request["measurements"]
                               if m["name"] not in values})
                noise = 5
            else:
                n = 5001 if "-long-" in name else 24
                times = [2e-8]
                for _ in range(n - 1):
                    times.append(times[-1] + 5e-9 + rng.gauss(0, 3e-12 if plan["noise_on"] else 1e-13))
                values = {"ro_rises": {"value": n, "crossings": {
                    "times": times, "edges": ["rise"] * n, "truncated": False}},
                    "vmin_ss": {"value": 0.0}, "vmax_ss": {"value": 1.6}}
                noise = fj.STAGES[plan["config"]] if plan["noise_on"] else 0
            chunks.append((name, plan, {
                "status": "pass",
                "environment": {
                    "netlist_sha256": fj.sha256_file(req / name / "netlist.cir"),
                    "backend": {"resolved": "batch"},
                    "remote": {
                        "job_id": f"synthetic-{name}", "runner_klt_version": "synthetic-runner",
                        "worker_environment": {"pdk": {"stamp_scope": "executed", "stamp_text": "synthetic"}},
                        "runner_models_lib_sha256": "0" * 64,
                    },
                    "transient_noise": {"sources": [{"kind": "trnoise"}] * noise},
                    "models_lib_sha256": "1" * 64, "models_lib_sha256_scope": "client",
                    "engine_version": "synthetic"},
                "provenance": {"pdk": {"version": "synthetic-client"}, "klt_version": "synthetic"},
                "corners": [{"status": "pass", "process": plan["process"], "temperature_c": -40.0,
                             "measurements": [{"name": k, "status": "pass", **v} for k, v in values.items()]}]}))
        return chunks

    def reduce_synthetic(self, mutate=lambda chunks: chunks, **kw):
        with tempfile.TemporaryDirectory() as tmp:
            req = Path(tmp)
            chunks = mutate(self.synthetic_campaign(req / "r", **kw))
            return self.fj.reduce(chunks, lambda n: req / "r" / n / "netlist.cir",
                                  lambda n: req / "r" / n / "request.json")

    def test_complete_campaign_reduces_and_renders(self):
        result = self.reduce_synthetic()
        self.assertTrue(result["control"]["pass"])
        for row in result["vehicles"].values():
            self.assertEqual((row["short_spread"]["draws"], row["independent_long_noise_draws"]), (4, 1))
        body = self.fj.render(result)
        self.assertIn("21 of 21", body)
        self.assertIn("cannot fix a raw-rate ceiling", body)

    def test_missing_draw_is_listed_and_drifted_control_gates(self):
        def refuse(chunks):
            return [(n, p, {"error": {"code": "batch_no_capacity", "message": "full"}}
                     if n == "ctrl5-tt-long-1" else r) for n, p, r in chunks]
        body = self.fj.render(self.reduce_synthetic(refuse))
        self.assertIn("| ctrl5-tt-long-1 | batch_no_capacity: full |", body)
        self.assertIn("Long pair incomplete", body)
        drifted = self.reduce_synthetic(control_scale=1.02)
        self.assertIsNone(drifted["vehicles"])

    def test_refusals_and_failed_units_are_listed_not_reduced(self):
        self.assertIn("no response", self.fj.response_error(None))
        self.assertIn("batch_no_capacity", self.fj.response_error(
            {"error": {"code": "batch_no_capacity", "message": "full"}}))
        self.assertIn("ro_rises=fail", self.fj.response_error(
            {"status": "fail", "corners": [{"status": "fail", "measurements": [
                {"name": "ro_rises", "status": "fail"}]}]}))

    def test_failed_control_withholds_the_conclusion(self):
        body = self.fj.render({"provenance": None, "missing": {}, "vehicles": None, "control": None})
        self.assertIn("No conclusion is drawn", body)
        self.assertNotIn("## Conclusion", body)

    def lay_out_batch_sets(self, req, chunks, refused=(), stderr_failed=()):
        """Write `chunks` where the README's two --batch-set commands leave them.

        A member of `stderr_failed` stands for a failed single request: no
        report, an empty `resp.json`, and klt's error envelope at the end of
        `resp.stderr`."""
        sets = {"set-baseline": [], "set-campaign": []}
        for name, _, resp in chunks:
            if name in stderr_failed:
                (req / name / "resp.json").write_text("")
                (req / name / "resp.stderr").write_text(
                    "klt: batch job klt-sim-synthetic submitting to s3://<bucket>/jobs/klt-sim-synthetic\n"
                    "klt sim: waiting for capacity: job klt-sim-synthetic: launch refused\n"
                    + json.dumps({"schema_version": 1, "error": {
                        "code": "batch_no_capacity", "message": "capacity wait budget exhausted"}}, indent=2) + "\n")
                continue
            sets["set-baseline" if name == self.fj.BASELINE else "set-campaign"].append((name, resp))
        for outdir, members in sets.items():
            entries = []
            for i, (name, resp) in enumerate(members):
                entry = {"request": f"{name}/request.json", "report": None, "error": None}
                if name in refused:
                    entry["error"] = {"code": "batch_no_capacity", "message": "full"}
                else:
                    entry["report"] = f"{outdir}/{f'request-{i}' if i else 'request'}/report.json"
                    (req / entry["report"]).parent.mkdir(parents=True)
                    (req / entry["report"]).write_text(json.dumps(resp))
                entries.append(entry)
            (req / f"{outdir}.json").write_text(json.dumps({"requests": entries}))

    def emit_batch_sets(self, refused=(), drop=(), stderr_failed=()):
        # The record directory must sit inside the repository for mint_record.
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory(dir=self.fj.REPO) as out:
            req, study = Path(tmp) / "req", Path(out)
            self.lay_out_batch_sets(req, self.synthetic_campaign(req), refused, stderr_failed)
            for name in drop:
                (req / name).unlink()
            with mock.patch.object(self.fj, "HERE", study):
                try:
                    self.assertEqual(self.fj.emit(req), 0)
                except self.fj.RD.ReductionError as exc:
                    self.assertEqual(list(study.glob("*/*")), [])
                    return str(exc)
                (record,) = (study / "records").glob("*.json")
                self.assertEqual(self.fj.check_record(record), 0)
                return record.with_suffix(".md").read_text()

    def test_batch_set_layout_is_found_minted_and_replayed(self):
        self.assertIn("21 of 21", self.emit_batch_sets())
        body = self.emit_batch_sets(refused=("ctrl5-tt-long-1",))
        self.assertIn("20 of 21", body)
        self.assertIn("| ctrl5-tt-long-1 | batch_no_capacity: full |", body)

    def test_no_record_for_untraced_slots_or_an_empty_campaign(self):
        self.assertIn("ring3-ss-long-off", self.emit_batch_sets(drop=("set-campaign.json",)))
        self.assertIn("no slot has a usable response", self.emit_batch_sets(refused=self.fj.SLOTS))

    def test_failed_single_run_is_traced_through_its_stderr_envelope(self):
        body = self.emit_batch_sets(refused=("ctrl5-tt-long-1",), stderr_failed=("ctrl5-ss-short-2",))
        self.assertIn("19 of 21", body)
        self.assertIn("| ctrl5-ss-short-2 | batch_no_capacity: capacity wait budget exhausted |", body)
        self.assertIsNone(self.fj.stderr_envelope(Path(D) / "records" / "absent.stderr"))

    def test_single_run_ignores_stderr_diagnostics(self):
        slot = "ctrl5-tt-short-1"
        passed = {"status": "pass", "corners": [{"status": "pass"}]}
        with tempfile.TemporaryDirectory() as tmp:
            req = Path(tmp)
            (req / slot).mkdir()
            (req / slot / "resp.json").write_text(json.dumps(passed))
            stderr = req / slot / "resp.stderr"
            for diagnostic in (
                "2026-12-26T05:34:27Z collected result\n",
                "[]", '"done"', "null", '{"status":"progress"}',
                '{"error":"progress"}', '{"error":{}}', '{"error":{"count":3}}',
                '{"error":{"message":"full"}}\nmore progress\n',
            ):
                with self.subTest(diagnostic=diagnostic):
                    stderr.write_text(diagnostic)
                    self.assertEqual(self.fj.load_responses(req)[slot], passed)
                    self.assertIsNone(self.fj.stderr_envelope(stderr))

    def test_final_batch_error_supersedes_earlier_refusal(self):
        slot = "ctrl5-ss-long-off"
        with tempfile.TemporaryDirectory() as tmp:
            req = Path(tmp)
            initial = {"request": f"{slot}/request.json", "error": {"code": "not_launched", "message": "skipped"}}
            retry = {"request": initial["request"], "error": {"code": "batch_no_capacity", "message": "full"}}
            (req / "set-campaign.json").write_text(json.dumps({"requests": [initial]}))
            (req / "set-retry.json").write_text(json.dumps({"requests": [retry]}))
            self.assertEqual(self.fj.load_responses(req)[slot], {"error": retry["error"]})

    def test_single_retry_error_supersedes_failed_batch_report(self):
        slot = "ctrl5-ss-long-off"
        with tempfile.TemporaryDirectory() as tmp:
            req = Path(tmp)
            (req / slot).mkdir()
            failed = {"status": "fail", "corners": [{"measurements": [{"name": "ro_rises", "status": "fail"}]}]}
            self.lay_out_batch_sets(req, [(slot, {}, failed)])
            (req / slot / "resp.json").write_text("")
            error = {"error": {"code": "batch_no_capacity", "message": "full"}}
            (req / slot / "resp.stderr").write_text(json.dumps(error))
            self.assertEqual(self.fj.load_responses(req)[slot], error)

    def test_usable_batch_report_survives_retry_error(self):
        slot = "ctrl5-ss-long-off"
        with tempfile.TemporaryDirectory() as tmp:
            req = Path(tmp)
            (req / slot).mkdir()
            passed = {"status": "pass", "corners": [{"status": "pass"}]}
            self.lay_out_batch_sets(req, [(slot, {}, passed)])
            (req / slot / "resp.stderr").write_text(json.dumps({"error": {"code": "batch_no_capacity"}}))
            self.assertEqual(self.fj.load_responses(req)[slot], passed)

    def test_client_reprovision_is_not_mixed_execution_but_a_runner_change_is(self):
        def versions(runner):
            def mutate(chunks):
                out = []
                for i, (name, plan, resp) in enumerate(chunks):
                    resp = json.loads(json.dumps(resp))
                    resp["provenance"]["klt_version"] = f"client-{i % 2}"
                    resp["environment"]["remote"]["runner_klt_version"] = runner(i)
                    out.append((name, plan, resp))
                return out
            return mutate
        result = self.reduce_synthetic(versions(lambda i: "runner-a"))
        self.assertEqual((result["client_klt"], result["provenance"]["klt"]), (["client-0", "client-1"], "runner-a"))
        self.assertEqual(result["provenance"]["pdk"], "synthetic")
        self.assertEqual(result["provenance"]["models_lib_sha256"], "0" * 64)
        self.assertIn("fleet runner klt runner-a / ngspice synthetic on synthetic", self.fj.render(result))
        self.assertIn("collected by klt client(s) client-0, client-1.", self.fj.render(result))
        with self.assertRaisesRegex(self.fj.RD.ReductionError, "mixed executed provenance"):
            self.reduce_synthetic(versions(lambda i: f"runner-{i % 2}"))

    RECORD = Path(D, "records", "20261226-055737-328f5f33.json")

    def test_committed_fleet_record_replays(self):
        rec = json.loads(self.RECORD.read_text())
        result = rec["fleet_jitter"]
        self.assertTrue(result["control"]["pass"])
        self.assertEqual(result["provenance"]["klt"], "0.10.0")
        self.assertEqual((len(result["missing"]), result["client_klt"]), (13, [
            "0.10.11.dev1015+g2b2b58a2ad81", "0.10.13.dev69+g313afe9c48c3"]))
        at20 = {v: row["long"] and row["long"]["lags"][str(row["long"]["lag20"])]["floor_subtracted_ratio"]
                for v, row in result["vehicles"].items()}
        self.assertEqual([round(at20["ctrl5-tt"], 3), round(at20["ring3-ss"], 3)], [0.336, 0.619])
        self.assertIsNone(at20["ctrl5-ss"])
        self.assertEqual(self.fj.check_record(self.RECORD), 0)
        altered = json.loads(self.RECORD.read_text())
        altered["fleet_jitter"]["vehicles"]["ctrl5-tt"]["long"]["lags"]["5357"]["floor_subtracted_ratio"] = 1.0
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(self.fj.RD.ReductionError):
            path = Path(tmp) / "altered.json"
            path.write_text(json.dumps(altered))
            self.fj.check_record(path)

    def test_replay_rejects_mixed_or_unverified_worker_inputs(self):
        source = Path(D, "corners", self.RECORD.stem)
        slot = "ctrl5-tt-long-off"
        filename = f"{slot}.klt-sim.json.gz"
        original = gzip.decompress((source / filename).read_bytes())
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp) / "corners"
            shutil.copytree(source, bundle)
            for field, value, error in (
                ("stamp_text", "open_pdks different-revision", "mixed executed provenance"),
                ("runner_models_lib_sha256", "9" * 64, "mixed executed provenance"),
                ("stamp_scope", "client", "missing executed worker PDK stamp"),
                ("runner_models_lib_sha256", None, "missing or invalid runner model library digest"),
            ):
                with self.subTest(field=field, value=value):
                    report = json.loads(original)
                    remote = report["environment"]["remote"]
                    fields = remote["worker_environment"]["pdk"] if field.startswith("stamp_") else remote
                    fields[field] = value
                    (bundle / filename).write_bytes(gzip.compress(json.dumps(report).encode()))
                    with self.assertRaisesRegex(self.fj.RD.ReductionError, f"{slot}: {error}"):
                        self.fj.check_record(self.RECORD, corners_dir=bundle)

    def test_independent_jitter_has_unit_floor_subtracted_ratio(self):
        rng = random.Random(1)
        times = [0.0]
        for _ in range(6000):
            times.append(times[-1] + 5e-9 + rng.gauss(0, 3e-12))
        flat = [i * 5e-9 for i in range(6001)]
        rows = self.fj.long_pair(times, flat)["lags"]
        self.assertAlmostEqual(rows["1"]["floor_subtracted_ratio"], 1.0, places=9)
        self.assertAlmostEqual(rows["8"]["floor_subtracted_ratio"], 1.0, delta=0.15)

    def test_conclusion_says_where_each_20us_ratio_sits(self):
        result = self.reduce_synthetic()
        flat = [i * 4e-9 for i in range(6001)]
        rng = random.Random(7)
        alternating = [i * 4e-9 + 2e-12 * (-1) ** i + rng.gauss(0, 1e-13) for i in range(6001)]
        drifting = [i * 4e-9 + 1e-19 * i * i for i in range(6001)]
        result["vehicles"]["ctrl5-ss"]["long"] = self.fj.long_pair(alternating, flat)
        result["vehicles"]["ctrl5-tt"]["long"] = self.fj.long_pair(drifting, flat)
        result["vehicles"]["ring3-ss"]["long"] = None
        body = self.fj.render(result)
        self.assertRegex(body, r"ctrl5-ss 0\.00\d; ctrl5-tt \d{3}\.\d{3}; ring3-ss not measured\. "
                              r"It is below 1 in 1 of the 2 measured vehicles; below 1 means")
        for row in result["vehicles"].values():
            row["long"] = None
        body = self.fj.render(result)
        self.assertIn("ring3-ss not measured. Each value comes", body)

    def test_conclusion_excludes_unresolved_20us_ratios(self):
        result = self.reduce_synthetic()
        flat = [i * 4e-9 for i in range(6001)]
        alternating = [t + 2e-12 * (-1) ** i for i, t in enumerate(flat)]
        unresolved = self.fj.long_pair(alternating, alternating)
        vehicles = result["vehicles"]
        vehicles["ctrl5-ss"]["long"] = None
        vehicles["ctrl5-tt"]["long"] = unresolved
        vehicles["ring3-ss"]["long"] = self.fj.long_pair(alternating, flat)
        body = self.fj.render(result)
        self.assertIn("ctrl5-tt unresolved", body)
        self.assertIn("The one resolved ratio is below 1", body)

        vehicles["ring3-ss"]["long"] = unresolved
        body = self.fj.render(result)
        self.assertIn("ctrl5-tt unresolved; ring3-ss unresolved", body)
        self.assertNotIn("below 1", body)


if __name__ == "__main__":
    unittest.main(verbosity=2)
