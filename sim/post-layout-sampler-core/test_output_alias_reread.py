#!/usr/bin/env python3
"""klt-free unit test of the issue #942 re-read reducer (output-alias-reread.py).

The reducer re-labels the extracted-leg sampler-output snapshots of the
committed Ts = 20 us reports under the design's port names. Its value is the
mapping it derives, so this pins that the mapping is the LVS record's, that it
is derived from committed inputs and refused when any of them is not what the
re-read requires, that the committed records replay, and that the append-only
loader of sim/post-layout-sampler-core/records still skips the new record.

The mapping is derived from three committed inputs: layout/sampler_core/lvs.json's
net correspondence, the sizing study's hashed snapshot of the stale alias table
and the corrected descriptor, and the corrected library, traced by its own
connectivity. The refusal paths, each pinned: a descriptor that disagrees with
the LVS record, a non-matching LVS record, a stale snapshot digest, a library
that traces wrong, a report measured on another library, a deck the report was
not run on, a report without its snapshots. The re-read facts: raw_valid reads
high in every committed report under the design's names; every recorded
x_snap_valid failure is the xo sampler's raw_bit reading; the 2026-09-08
historical records were not measured on the misnamed library; and the #597
formal-PEX rows do not move. Both committed re-read records (one per slug)
replay through --check.
No klt, no PDK, no ngspice.
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader, path
    spec.loader.exec_module(mod)
    return mod


R = _load("output_alias_reread", HERE / "analysis" / "output-alias-reread.py")

#: what design/sampler_core.spice says each misnamed port actually measured
EXPECTED = {"raw_bit": "ring_bit2", "raw_valid": "raw_bit", "ring_bit1": "raw_valid",
            "ring_bit2": "ring_bit1", "ring_bit3": "ring_bit3", "ring_bit4": "ring_bit4"}


def _reread_records() -> dict[str, Path]:
    out = {}
    for slug, records in R.RECORDS.items():
        for path in sorted(records.glob("*.json")):
            if json.loads(path.read_text()).get("issue") == 942:
                out.setdefault(slug, []).append(path)
    return out


class Permutation(unittest.TestCase):
    def test_is_the_lvs_mapping(self) -> None:
        self.assertEqual(R.permutation(), EXPECTED)

    def test_snapshot_digest_is_the_one_study_pins(self) -> None:
        study = (REPO / "sim" / R.SLUG_STUDY / "analysis" / "study.py").read_text()
        pinned = re.search(r'FLEET_WIRING_SHA256 = "([0-9a-f]{64})"', study)
        self.assertIsNotNone(pinned, "study.py no longer pins the snapshot digest by that name")
        self.assertEqual(pinned.group(1), R.WIRING_SHA256)
        self.assertEqual(R.sha256_json(R.read_json(R.WIRING)), R.WIRING_SHA256)

    def test_live_library_traces_as_the_design(self) -> None:
        self.assertEqual(R.trace_library(R.LIBRARY.read_text()),
                         {"xo": "raw_bit", "vdd": "raw_valid", "ro1": "ring_bit1",
                          "ro2": "ring_bit2", "ro3": "ring_bit3", "ro4": "ring_bit4"})

    def test_trace_refuses_a_library_that_is_not_six_samplers_on_six_ports(self) -> None:
        text = R.LIBRARY.read_text()
        with self.assertRaisesRegex(R.EvidenceError, "no sampler_core_pex__core"):
            R.trace_library(text.replace(".subckt sampler_core_pex__core", ".subckt x", 1))
        # two sampler outputs merged onto one port name everywhere (the R graph
        # is what folds a leg onto its hub): five ports for six samplers
        merged = text.replace("ring_bit4", "ring_bit3")
        self.assertNotEqual(merged, text)
        with self.assertRaisesRegex(R.EvidenceError, "six samplers on six ports"):
            R.trace_library(merged)


class Refusals(unittest.TestCase):
    """Every way an input can be other than what the re-read requires."""

    def _descriptor(self, *_):
        spec = json.loads(R.DESCRIPTOR.read_text())
        spec["cells"][0]["net_aliases"] = {k: ("raw_bit" if v == "raw_valid" else v)
                                           for k, v in spec["cells"][0]["net_aliases"].items()}
        return spec

    def test_descriptor_disagreeing_with_lvs_refuses(self) -> None:
        real = R.read_json
        with patch.object(R, "read_json", side_effect=lambda p: self._descriptor() if Path(p) == R.DESCRIPTOR else real(p)):
            with self.assertRaisesRegex(R.EvidenceError, "not the LVS record's"):
                R.permutation()

    def test_non_matching_lvs_refuses(self) -> None:
        real = R.read_json
        with patch.object(R, "read_json", side_effect=lambda p: {**real(p), "status": "mismatch"} if Path(p) == R.LVS else real(p)):
            with self.assertRaisesRegex(R.EvidenceError, "not 'match'"):
                R.permutation()

    def test_snapshot_drift_refuses(self) -> None:
        with patch.object(R, "WIRING_SHA256", "0" * 64):
            with self.assertRaisesRegex(R.EvidenceError, "differs from the snapshot"):
                R.permutation()

    def test_library_that_traces_wrong_refuses_the_record(self) -> None:
        with patch.object(R, "trace_library", return_value={"xo": "raw_valid", "vdd": "raw_bit",
                                                            "ro1": "ring_bit1", "ro2": "ring_bit2",
                                                            "ro3": "ring_bit3", "ro4": "ring_bit4"}):
            with self.assertRaisesRegex(R.EvidenceError, "does not wire the samplers as the design"):
                R.build()

    def _report_dir(self, tmp: Path, *, mutate_plan=None, mutate_report=None) -> Path:
        src = R.SOURCES[R.SLUG_POST][1]
        dst = tmp / src.name
        shutil.copytree(src, dst)
        plan = json.loads((dst / "plan.json").read_text())
        report = json.loads((dst / "report.json").read_text())
        if mutate_plan:
            mutate_plan(plan)
        if mutate_report:
            mutate_report(report)
        (dst / "plan.json").write_text(json.dumps(plan))
        (dst / "report.json").write_text(json.dumps(report))
        return dst

    def test_report_on_another_library_refuses(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = self._report_dir(Path(td), mutate_plan=lambda p: p["pex_lib"].update(sha256="f" * 64))
            with self.assertRaisesRegex(R.EvidenceError, "not the misnamed one"):
                R.reread(d, EXPECTED)

    def test_report_not_run_on_the_planned_deck_refuses(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = self._report_dir(Path(td), mutate_report=lambda r: r["environment"].update(netlist_sha256="e" * 64))
            with self.assertRaisesRegex(R.EvidenceError, "not run on the plan's deck"):
                R.reread(d, EXPECTED)

    def test_report_without_the_snapshots_refuses(self) -> None:
        def drop(r):
            r["corners"][0]["measurements"] = [m for m in r["corners"][0]["measurements"]
                                               if m["name"] != "x_snap_bit3"]
        with tempfile.TemporaryDirectory() as td:
            d = self._report_dir(Path(td), mutate_report=drop)
            with self.assertRaisesRegex(R.EvidenceError, r"no snapshot readings \['x_snap_bit3'\]"):
                R.reread(d, EXPECTED)


class ReRead(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.summaries, cls.bodies = R.build()

    def test_every_committed_report_is_relabelled_not_recomputed(self) -> None:
        for slug, rows in ((s, self.summaries[s]["reports"]) for s in R.SOURCES):
            self.assertEqual([r["name"] for r in rows], [d.name for d in R.SOURCES[slug]])
            for r in rows:
                self.assertEqual(r["pex_lib_sha256"], R.STALE_LIBRARY_SHA256)
                for stale, true in EXPECTED.items():
                    self.assertEqual(r["reread"][true], r["as_recorded"][stale], f"{r['name']} {true}")

    def test_raw_valid_is_high_in_every_report_under_the_design_names(self) -> None:
        for slug, S in self.summaries.items():
            self.assertTrue(S["raw_valid_high_in_every_report"], slug)
            self.assertTrue(all(r["raw_valid_high_reread"] for r in S["reports"]), slug)

    def test_issue_865_reading_is_the_xo_sampler_bit(self) -> None:
        hot = next(r for r in self.summaries[R.SLUG_POST]["reports"] if r["name"].endswith("125C-1.98V"))
        self.assertAlmostEqual(hot["as_recorded"]["raw_valid"], 0.000397, places=5)
        self.assertAlmostEqual(hot["reread"]["raw_bit"], hot["as_recorded"]["raw_valid"])
        self.assertAlmostEqual(hot["reread"]["raw_valid"], 1.98, places=3)

    def test_recorded_valid_failures_in_the_study_are_raw_bit_readings(self) -> None:
        study = self.summaries[R.SLUG_STUDY]
        failed = study["snap_valid_failures_as_recorded"]
        self.assertEqual(sorted(failed), ["base-ts20u-125C-1.98V", "gate-ts20u-m40C-1.98V",
                                          "gatex-ts20u-m40C-1.98V"])
        rows = {r["name"]: r for r in study["reports"]}
        for name in failed:
            self.assertLess(rows[name]["reread"]["raw_bit"], R.RAW_VALID_MIN_V, name)
            self.assertEqual(rows[name]["reread"]["ring_bit3"], rows[name]["as_recorded"]["ring_bit3"])

    def test_historical_records_were_not_measured_on_the_misnamed_library(self) -> None:
        hist = self.summaries[R.SLUG_POST]["historical_records"]
        self.assertEqual(len(hist), 13)
        self.assertTrue(all(h["pex_lib_sha256"] == R.PRE181_LIBRARY_SHA256 for h in hist))
        self.assertTrue(all(not h["measured_on_misnamed_library"] for h in hist))

    def test_formal_pex_rows_do_not_move(self) -> None:
        f = self.summaries[R.SLUG_POST]["formal_pex_597"]
        self.assertTrue(f["carries_the_stale_table"])
        self.assertEqual(f["outputs_are_ports_of_the_extracted_netlist"], [])
        self.assertEqual(f["rows_reading_the_outputs"], ["sampler_reset_max_v"])
        self.assertTrue(f["sampler_reset_max_v_is_max_over_the_six"])
        self.assertEqual(f["rows_affected"], [])

    def test_bodies_state_the_mapping_and_the_limits(self) -> None:
        for slug, body in self.bodies.items():
            self.assertIn("| `raw_valid` | `raw_bit` |", body)
            self.assertIn("What this re-read does not establish", body)
            self.assertIn("Capture at the 20.32 us edge", body)
        self.assertIn("20260908-072741-084e7fa", self.bodies[R.SLUG_POST])
        self.assertIn("#597", self.bodies[R.SLUG_POST])


class CommittedRecords(unittest.TestCase):
    def test_exactly_one_reread_record_per_slug_and_both_replay(self) -> None:
        found = _reread_records()
        self.assertEqual(sorted(found), sorted(R.SOURCES))
        for slug, paths in found.items():
            self.assertEqual(len(paths), 1, f"{slug}: {paths}")
        ids = {json.loads(p[0].read_text())["record_id"] for p in found.values()}
        self.assertEqual(len(ids), 1, "both records share one id")
        for paths in found.values():
            err = io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                rc = R.main(["--check", str(paths[0])])
            self.assertEqual(rc, 0, err.getvalue())

    def test_a_tampered_record_fails_the_replay(self) -> None:
        paths = next(iter(_reread_records().values()))
        rec = json.loads(paths[0].read_text())
        rec["reports"][0]["reread"]["raw_valid"] = 0.0
        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "tampered.json"
            bad.write_text(json.dumps(rec))
            err = io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                rc = R.main(["--check", str(bad)])
            self.assertEqual(rc, 1)
            self.assertIn("check FAIL", err.getvalue())

    def test_changed_digest_or_extra_input_field_fails_historical_replay(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "bad.json"
            for slug, paths in _reread_records().items():
                for key in ("lvs", "descriptor", "library"):
                    for field, value in (("sha256", "0" * 64), ("unexpected", True)):
                        with self.subTest(slug=slug, key=key, field=field):
                            rec = json.loads(paths[0].read_text())
                            rec["inputs"][key][field] = value
                            bad.write_text(json.dumps(rec))
                            err = io.StringIO()
                            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                                rc = R.main(["--check", str(bad)])
                            self.assertEqual(rc, 1)
                            self.assertIn(f"inputs.{key}", err.getvalue())
                            self.assertIn(field, err.getvalue())

    def test_pinned_historical_digests_match_git_at_the_mint_revision(self) -> None:
        for rev, entries in R.HISTORICAL_INPUTS.items():
            if subprocess.run(["git", "-C", str(REPO), "cat-file", "-e", f"{rev}^{{commit}}"],
                              capture_output=True).returncode != 0:
                self.skipTest(f"revision {rev} not in this (shallow) clone")
            for key, (rel, sha) in entries.items():
                blob = subprocess.run(["git", "-C", str(REPO), "show", f"{rev}:{rel}"],
                                      capture_output=True, check=True).stdout
                import hashlib
                self.assertEqual(hashlib.sha256(blob).hexdigest(), sha, key)

    def test_check_refuses_a_record_that_is_not_a_reread(self) -> None:
        other = next(p for p in (REPO / "sim" / R.SLUG_STUDY / "records").glob("*.json")
                     if json.loads(p.read_text()).get("issue") != 942)
        with self.assertRaisesRegex(R.EvidenceError, "not an issue #942 re-read record"):
            R.check(other)
        with tempfile.TemporaryDirectory() as td:
            unknown = Path(td) / "x.json"
            unknown.write_text(json.dumps({"issue": 942, "slug": "elsewhere",
                                           "misnamed_port_to_designed_port": {}}))
            with self.assertRaisesRegex(R.EvidenceError, "not one this reducer writes"):
                R.check(unknown)

    def test_print_and_emit_flags(self) -> None:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = R.main([])
        self.assertEqual(rc, 0, err.getvalue())
        self.assertIn("=== sim/post-layout-sampler-core/records ===", out.getvalue())
        self.assertIn("=== sim/sampler-core-sizing-study/records ===", out.getvalue())
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            R.main(["--emit", "--check"])

    def test_records_loader_still_skips_the_new_record(self) -> None:
        """substrate-bracket.py globs every records/*.json and dereferences keys."""
        proc = subprocess.run([sys.executable, str(HERE / "analysis" / "substrate-bracket.py")],
                              capture_output=True, text=True, cwd=REPO)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Sampler_core-scope substrate bracket", proc.stdout)

    def test_wired_into_ci(self) -> None:
        runs = "\n".join(m.group(1) for m in re.finditer(
            r"^\s*(?:-\s+)?run:\s*(.*)$", (REPO / ".github" / "workflows" / "ci.yml").read_text(), re.M))
        rel = Path(__file__).resolve().relative_to(REPO).as_posix()
        self.assertRegex(runs, re.escape(rel) + r"(?![\w.])")


if __name__ == "__main__":
    unittest.main(verbosity=2)
