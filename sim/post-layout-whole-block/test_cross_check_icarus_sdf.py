#!/usr/bin/env python3
"""Unit tests for the Icarus + SDF vs gate-model cross-check comparison (issue #812).

Standard library only -- no klt, no PDK, no ngspice, no Icarus::

    python3 sim/post-layout-whole-block/test_cross_check_icarus_sdf.py

Covers:
1. Synthetic matching trace across all 75 cycles (gate, Icarus, model agree;
   first ``out_valid`` at cycle 36 reports ``"match"``; exit code 0).
2. Injected one-cycle ``out_valid`` shift (both delayed to 37 and advanced to 35):
   must report ``first_out_valid.status == "mismatch"``, record disagreements,
   and fail with non-zero verdict.
3. Injected word-value disagreement (``bus_rdata`` bit flip on the RAW_DATA pop;
   ``out_data`` mismatch at cycle 36): must report exact cycle/signal/values and fail.
4. Injected unresolvable X/Z literal from Icarus: never coerced to 0; fails.
5. Short prefix ``N = 6`` (shorter than first ``out_valid`` at cycle 36):
   ``first_out_valid.status`` MUST be ``"not_reached"`` (never ``"match"``),
   and stimulus card hashes match ``test_standalone_waveform_bytes``.
6. Full ``N = 75`` stimulus card hashes match ``test_standalone_waveform_bytes``'s
   pinned SHA-256 digests.
7. Extraction from the committed ``20261114-gate-model-full`` report + plan
   decodes all 749 measurements with zero undecodable entries. The pre-fix
   capture disagrees with the corrected model at cycles 37 and 74.
8. Fail-closed guards: duplicate measurement names in the gate report and
   truncated Icarus traces refuse loudly.
9. (#826) The stimulus vectors are ``program.stimulus_vectors`` rendered by
   ``program.format_stimulus_text``, byte-identical to the pre-consolidation
   text (pinned digests); a gate report with an absent word bit or a
   too-short raw_bit pattern refuses through ``CrossCheckError``.
10. (#894) Library seam: ``cross_check_lib`` imports cleanly with
    ``loadmod``, ``_klt_common``, ``subprocess``, ``evidence_paths``, and
    ``gate_model_lib`` refused; importing ``cross-check-icarus-sdf.py`` does
    not eagerly execute ``load_module`` / ``make-gate-model.py`` /
    ``fv-sdf-cosim.py``; and the CLI binds the identical pure objects from
    ``cross_check_lib``.
"""
from __future__ import annotations

import copy
import importlib.util
import json
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ANALYSIS_DIR = HERE / "analysis"
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ANALYSIS_DIR))
sys.path.insert(0, str(REPO / "sim" / "bin"))
sys.path.insert(0, str(REPO / "design"))

import cross_check_lib as CCL  # noqa: E402
import program as P  # noqa: E402
from _test_check import import_with_refused, imports_of  # noqa: E402
from loadmod import load_module  # noqa: E402

CROSS_CHECK_PATH = ANALYSIS_DIR / "cross-check-icarus-sdf.py"
CROSS_CHECK_LIB_PATH = ANALYSIS_DIR / "cross_check_lib.py"
COMMITTED_REPORT = HERE / "runs" / "20261114-gate-model-full" / "report.json"
COMMITTED_PLAN = HERE / "corners" / "gate-model-full" / "plan.json"


def _load_cc():
    return load_module("cross_check_icarus_sdf", CROSS_CHECK_PATH)


def _model_rows_for_pattern(pattern: str) -> list[dict]:
    bits = [int(c) for c in pattern]
    full_bits = bits + [0] * (P.N_SAMPLES_REG + P.N_SAMPLES_STREAM - len(bits))
    return P.model_replay(full_bits)


def _synthetic_icarus_rows(model_rows: list[dict], n_cycles: int) -> list[dict]:
    rows = []
    for k in range(n_cycles):
        m = model_rows[k]["model"]
        rows.append({
            "cycle": k,
            "bus_rdata": int(m["bus_rdata"]),
            "out_valid": int(m["out_valid"]),
            "out_data": int(m["out_data"]),
            "alarm": int(m["alarm"]),
            "gated": int(m["gated"]),
            "startup_done": int(m["startup_done"]),
        })
    return rows


def _synthetic_gate_obs(model_rows: list[dict], n_cycles: int, pattern: str) -> dict:
    cycles, _ = P.build_program(limit=n_cycles)
    inputs = P.cycle_inputs(cycles)
    rdata = {}
    for k, inp in enumerate(inputs[:-1]):
        if inp["re"]:
            rdata[k] = int(model_rows[k + 1]["model"]["bus_rdata"])
    odata = {}
    for k in P.streaming_word_cycles(n_cycles):
        odata[k] = int(model_rows[k]["model"]["out_data"])
    scalars = {}
    for k in range(n_cycles):
        m = model_rows[k]["model"]
        scalars[k] = {
            "out_valid": int(m["out_valid"]),
            "alarm": int(m["alarm"]),
            "gated": int(m["gated"]),
            "startup_done": int(m["startup_done"]),
        }
    return {
        "n_cycles": n_cycles,
        "corner_id": "tt_27C",
        "corner_status": "pass",
        "supply_v": 1.8,
        "ngspice_version": "ngspice-47",
        "liberty_deck": "sky130_fd_sc_hd__tt_025C_1v80.lib",
        "liberty_sha256": "8e78e14442062dba34d414fca6490b2f6b96038d4510d1438ca44fee31487135",
        "routed_netlist_sha256": "9f3956848e6e75223f75bd154df905fecbb4e988593e78d1a92e347969fbf37f",
        "raw_bit_pattern": pattern,
        "rdata": rdata,
        "odata": odata,
        "scalars": scalars,
        "undecodable": [],
    }


class TestCrossCheckComparison(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.plan = json.loads(COMMITTED_PLAN.read_text())
        cls.pattern = cls.plan["raw_bit_pattern"]
        cls.model_rows = _model_rows_for_pattern(cls.pattern)

    def test_synthetic_matching_trace_passes(self) -> None:
        n = 75
        gate = _synthetic_gate_obs(self.model_rows, n, self.pattern)
        icarus = _synthetic_icarus_rows(self.model_rows, n)
        res = CCL.compare_traces(gate, icarus, self.model_rows, n)
        self.assertEqual(res["verdict"], "pass")
        self.assertEqual(res["disagreements"], [])
        self.assertEqual(res["first_out_valid"], {
            "gate": 36, "icarus": 36, "model": 36, "status": "match",
        })
        # RAW_DATA owns the word at 37. All three traces have out_valid low.
        self.assertEqual([w["cycle"] for w in res["word_checks"] if w.get("not_compared")],
                         [37, 72, 73])
        self.assertEqual(res["counts"]["words_compared"], 11)
        self.assertEqual(res["counts"]["words_matched"], 11)
        self.assertEqual(res["counts"]["words_not_compared"], 3)
        self.assertEqual(res["counts"]["scalars_compared"], 300)
        self.assertEqual(res["counts"]["scalars_matched"], 300)
        self.assertEqual(res["counts"]["gate_vs_icarus_total"], 311)
        self.assertEqual(res["counts"]["gate_vs_icarus_matched"], 311)

    def test_injected_one_cycle_out_valid_shift_delayed_fails(self) -> None:
        n = 75
        gate = _synthetic_gate_obs(self.model_rows, n, self.pattern)
        icarus = _synthetic_icarus_rows(self.model_rows, n)
        # Move the Icarus pulse one cycle later.
        icarus[36]["out_valid"] = 0
        icarus[37]["out_valid"] = 1
        res = CCL.compare_traces(gate, icarus, self.model_rows, n)
        self.assertEqual(res["verdict"], "fail")
        self.assertEqual(res["first_out_valid"]["status"], "mismatch")
        self.assertEqual(res["first_out_valid"]["gate"], 36)
        self.assertEqual(res["first_out_valid"]["icarus"], 37)
        self.assertEqual(res["first_out_valid"]["model"], 36)
        kinds = {d["kind"] for d in res["disagreements"]}
        self.assertIn("first_out_valid", kinds)
        self.assertIn("scalar", kinds)
        ov_cycles = {
            d["cycle"] for d in res["disagreements"]
            if d["kind"] == "scalar" and d["signal"] == "out_valid"
        }
        self.assertEqual(ov_cycles, {36, 37})

    def test_injected_one_cycle_out_valid_shift_early_fails(self) -> None:
        n = 75
        gate = _synthetic_gate_obs(self.model_rows, n, self.pattern)
        icarus = _synthetic_icarus_rows(self.model_rows, n)
        icarus[35]["out_valid"] = 1
        res = CCL.compare_traces(gate, icarus, self.model_rows, n)
        self.assertEqual(res["verdict"], "fail")
        self.assertEqual(res["first_out_valid"]["status"], "mismatch")
        self.assertEqual(res["first_out_valid"]["icarus"], 35)

    def test_injected_bus_rdata_and_out_data_mismatch_fails(self) -> None:
        n = 75
        gate = _synthetic_gate_obs(self.model_rows, n, self.pattern)
        icarus = _synthetic_icarus_rows(self.model_rows, n)
        # Flip LSB of RAW_DATA pop (read cycle 37 -> observed in cycle 38)
        icarus[38]["bus_rdata"] ^= 1
        # Flip MSB of streaming word at cycle 36
        icarus[36]["out_data"] ^= 0x80000000
        res = CCL.compare_traces(gate, icarus, self.model_rows, n)
        self.assertEqual(res["verdict"], "fail")
        word_dis = [d for d in res["disagreements"] if d["kind"] == "word"]
        self.assertEqual({(d["signal"], d["cycle"]) for d in word_dis},
                         {("bus_rdata", 38), ("out_data", 36)})

    def test_unresolvable_xz_in_icarus_fails_never_coerced(self) -> None:
        n = 75
        gate = _synthetic_gate_obs(self.model_rows, n, self.pattern)
        icarus = _synthetic_icarus_rows(self.model_rows, n)
        icarus[40]["bus_rdata"] = "0000000x"  # model expects 0; must NOT coerce to 0
        icarus[10]["alarm"] = "x"             # model expects 0; must NOT coerce to 0
        res = CCL.compare_traces(gate, icarus, self.model_rows, n)
        self.assertEqual(res["verdict"], "fail")
        self.assertTrue(any(d["cycle"] == 40 and d["signal"] == "bus_rdata"
                            for d in res["disagreements"]))
        self.assertTrue(any(d["cycle"] == 10 and d["signal"] == "alarm"
                            for d in res["disagreements"]))

    def test_short_prefix_reports_not_reached_not_match(self) -> None:
        n = 6
        gate = _synthetic_gate_obs(self.model_rows, n, self.pattern[:2])
        icarus = _synthetic_icarus_rows(self.model_rows, n)
        res = CCL.compare_traces(gate, icarus, self.model_rows, n)
        self.assertEqual(res["verdict"], "pass")
        self.assertEqual(res["first_out_valid"], {
            "gate": None, "icarus": None, "model": None, "status": "not_reached",
        })
        self.assertNotEqual(res["first_out_valid"]["status"], "match")

    def test_pre_fix_gate_model_disagrees_with_corrected_trace_at_cycles_37_and_74(self) -> None:
        report = json.loads(COMMITTED_REPORT.read_text())
        gate = CCL.extract_gate_model_trace(report, self.plan, 75)
        self.assertEqual(gate["undecodable"], [])
        self.assertEqual(gate["rdata"][37], 0x5C6A78E9)
        self.assertEqual(gate["odata"][36], 0x5C6A78E9)
        icarus = _synthetic_icarus_rows(self.model_rows, 75)
        res = CCL.compare_traces(gate, icarus, self.model_rows, 75)
        self.assertEqual(res["verdict"], "fail")
        self.assertEqual([(d["measurement"], d["gate"], d["model"]) for d in res["disagreements"]],
                         [("odata_k74_b*", "0x00000000", "0xc2f6274b"),
                          ("out_valid_k37", "1", "0"),
                          ("out_valid_k74", "0", "1")])
        self.assertEqual(res["first_out_valid"]["status"], "match")
        self.assertEqual(res["first_out_valid"]["gate"], 36)

    def test_duplicate_gate_measurement_refused(self) -> None:
        report = json.loads(COMMITTED_REPORT.read_text())
        bad = copy.deepcopy(report)
        bad["corners"][0]["measurements"][-1]["name"] = bad["corners"][0]["measurements"][0]["name"]
        with self.assertRaises(CCL.CrossCheckError):
            CCL.extract_gate_model_trace(bad, self.plan, 75)

    def test_truncated_icarus_trace_fails_closed(self) -> None:
        gate = _synthetic_gate_obs(self.model_rows, 75, self.pattern)
        icarus = _synthetic_icarus_rows(self.model_rows, 40)  # truncated
        with self.assertRaises(CCL.CrossCheckError):
            CCL.compare_traces(gate, icarus, self.model_rows, 75)

    def test_absent_word_bit_in_gate_report_refused(self) -> None:
        # a word with one bit measurement missing must not decode that bit
        # as 0: program.decode_word's ValueError surfaces as CrossCheckError
        report = json.loads(COMMITTED_REPORT.read_text())
        bad = copy.deepcopy(report)
        meas = bad["corners"][0]["measurements"]
        meas[next(i for i, m in enumerate(meas) if m["name"] == "rdata_k37_b0")]["name"] = "unrouted_k37_b0"
        with self.assertRaisesRegex(CCL.CrossCheckError,
                                    r"rdata_k37: bit measurements absent for \[0\]"):
            CCL.extract_gate_model_trace(bad, self.plan, 75)


class TestCrossCheckCli(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.cc = _load_cc()
        cls.plan = json.loads(COMMITTED_PLAN.read_text())
        cls.pattern = cls.plan["raw_bit_pattern"]
        cls.model_rows = _model_rows_for_pattern(cls.pattern)

    def test_stimulus_hashes_match_pinned_standalone_waveform_bytes(self) -> None:
        # Pinned in test_make_requests.py::test_standalone_waveform_bytes
        for count, req_sha, gate_sha in (
            (6, "d9d8ae12bab9f3d0898a2c95f6409ff65e329961bf97dbec3e0a6aa022f1f276",
             "656f1a1faf32cea1dd71d27c4dd9f4764e19304170eaa4d31b347307f8893a3f"),
            (75, "6fe44c0b0bab82a0b81f6eb83a052c3042d4b16d2145e7f81d2da07bf2a9333d",
             "d16a420004f83722abf1e03af3e11e7509e8bf1a3a47add9c86eed2a36a0b0c9"),
        ):
            stim = self.cc.build_stimulus_vectors(count)
            self.assertEqual(stim["shared_input_cards_sha256"], req_sha)
            self.assertEqual(stim["gate_stimulus_cards_sha256"], gate_sha)
            self.assertEqual(len(stim["vectors"]), count)

    def test_stimulus_vectors_are_programs_and_byte_identical(self) -> None:
        # #826: one schedule (program.stimulus_vectors) and one formatter
        # (program.format_stimulus_text) feed the gate model, this cross-check
        # and the cocotb bench. The text the bench writes and the run is
        # hashed against is pinned to its #812 bytes.
        for n, sha in ((6, "e872512d77e42a2ac1068290c9da50efa2f31501db5f242ccb669cc27abbe762"),
                       (75, "f5fdbeafb96ad62221bcb1adb4adb0075bec17224c4f76a190288ab4080b0a6b")):
            with self.subTest(cycles=n):
                cycles, _ = P.build_program(limit=n)
                stim = self.cc.build_stimulus_vectors(n)
                vectors = P.stimulus_vectors(cycles, P.RAW_BIT_PATTERN)
                self.assertEqual(stim["vectors"], vectors)
                self.assertEqual(stim["raw_bit_pattern"], P.RAW_BIT_PATTERN[:sum(
                    1 for v in vectors if v["raw_valid"])])
                self.assertEqual(stim["stimulus_text"], P.format_stimulus_text(vectors))
                self.assertEqual(stim["stimulus_text_sha256"], sha)

    def test_short_raw_bit_pattern_refused(self) -> None:
        with self.assertRaisesRegex(self.cc.CrossCheckError,
                                    r"raw_bit_pattern has 4 bits, need 64"):
            self.cc.build_stimulus_vectors(75, raw_bit_pattern="1001")

    def test_cli_exits_nonzero_for_pre_fix_gate_capture(self) -> None:
        stim = self.cc.build_stimulus_vectors(75, raw_bit_pattern=self.pattern)
        fake_icarus = {
            "observations": _synthetic_icarus_rows(self.model_rows, 75),
            "observations_txt": "",
            "stimulus_txt": stim["stimulus_text"],
            "stimulus_txt_sha256": stim["stimulus_text_sha256"],
            "observations_txt_sha256": "0" * 64,
            "clk_ns": 100,
            "klt_version": "0.8.0",
            "engine_version": "13.0",
            "cocotb_version": "2.0.1",
            "iverilog_banner": "Icarus Verilog version 13.0 (stable) (v13_0)",
            "sdf_env": {"annotated": True, "corner": "typ", "partial": True},
            "sdf_gz_sha256": "0" * 64,
            "sdf_plain_sha256": "0" * 64,
            "sdf_clean_sha256": "0" * 64,
            "sdf_dropped_count": 39,
            "sdf_census": {},
            "routed_netlist_sha256": self.plan["routed_netlist_sha256"],
            "primitives_v_sha256": "0" * 64,
            "cells_v_sha256": "0" * 64,
            "tb_sha256": "0" * 64,
            "probe_stats": {},
            "fv_report_status": "pass",
            "fv_test_count": 1,
            "fv_passed_count": 1,
        }
        with (
            mock.patch.object(self.cc.shutil, "which", return_value="/usr/bin/fake"),
            mock.patch.object(self.cc, "_run_icarus_sdf", return_value=fake_icarus),
            mock.patch.object(self.cc, "_load_fv_sdf",
                              side_effect=AssertionError("main must not load fv-sdf-cosim")),
        ):
            rc = self.cc.main(["--klt", "fake-klt", "--cycles", "75"])
        self.assertEqual(rc, 1)


class TestCrossCheckLibrarySeam(unittest.TestCase):
    """Issue #894: pin the seam between ``cross_check_lib.py`` and
    ``cross-check-icarus-sdf.py`` and verify lazy sibling-CLI loading."""

    _REFUSED_FOR_LIB = (
        "loadmod",
        "_klt_common",
        "subprocess",
        "evidence_paths",
        "gate_model_lib",
    )

    def test_library_imports_only_pure_stdlib_and_program(self) -> None:
        roots, taken = imports_of(CROSS_CHECK_LIB_PATH)
        self.assertEqual(
            roots,
            {"__future__", "measurement_names", "pathlib", "program", "sys"},
        )
        self.assertEqual(
            taken.get("measurement_names"),
            {"duplicate_measurement_names"},
        )

    def test_library_imports_with_cli_dependencies_refused(self) -> None:
        proc = import_with_refused(ANALYSIS_DIR, "cross_check_lib", self._REFUSED_FOR_LIB)
        self.assertEqual(proc.returncode, 0, proc.stderr.strip()[-400:])
        # Control: the refusal mechanism is live on the CLI entry point
        ctl = import_with_refused(
            ANALYSIS_DIR,
            str(CROSS_CHECK_PATH),
            ("loadmod", "_klt_common", "subprocess", "evidence_paths"),
        )
        self.assertNotEqual(ctl.returncode, 0)
        self.assertIn("refused for the seam test:", ctl.stderr)

    def test_cli_import_does_not_eagerly_load_sibling_clis(self) -> None:
        # Neither make-gate-model.py (gate_model_lib, pvt_deck_map) nor
        # fv-sdf-cosim.py (evidence_record) may execute at CLI import time.
        proc = import_with_refused(
            ANALYSIS_DIR,
            str(CROSS_CHECK_PATH),
            ("gate_model_lib", "pvt_deck_map", "evidence_record"),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr.strip()[-400:])

        # Directly assert load_module is never called while importing the CLI.
        with mock.patch("loadmod.load_module",
                        side_effect=AssertionError("load_module called eagerly at import")):
            spec = importlib.util.spec_from_file_location(
                "cross_check_icarus_sdf_lazy_probe", CROSS_CHECK_PATH)
            assert spec and spec.loader
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
        self.assertIs(mod.compare_traces, CCL.compare_traces)

    def test_cli_binds_identical_pure_objects_from_library(self) -> None:
        cc = _load_cc()
        for name in (
            "SCALAR_SIGNALS",
            "CrossCheckError",
            "extract_gate_model_trace",
            "compare_traces",
            "_fmt_val",
        ):
            self.assertIs(getattr(cc, name), getattr(CCL, name), name)
        cli_text = CROSS_CHECK_PATH.read_text()
        self.assertIsNone(
            re.search(
                r"(?m)^(?:def (?:extract_gate_model_trace|_is_resolved_int|"
                r"_first_out_valid|_fmt_val|_three_way_check|compare_traces)\("
                r"|class CrossCheckError\b|SCALAR_SIGNALS\s*=)",
                cli_text,
            ),
            "moved pure definitions must live only in cross_check_lib.py",
        )


if __name__ == "__main__":
    unittest.main()
