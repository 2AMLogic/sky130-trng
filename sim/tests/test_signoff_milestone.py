#!/usr/bin/env python3
"""Tests for the item-7 milestone signoff gate (2AMLogic/2am#9146 pilot).

Covers the two halves of the gate:

  * sim/bin/check_signoff_sim_freshness.py --require -- a required row whose
    citation is gone FAILS and is named, instead of exiting 0 as "nothing to
    revalidate" (the documented recovery path, kept for the routine check);
  * signoff/milestone.py -- mints the item-7 signoff record for one candidate
    SHA only after both required rows verify against that exact tree, and
    writes nothing otherwise.

Fixture trees carry BOTH item-7 citations: the real cited 7.digital record
(copied by the freshness test's make_tree) plus the synthetic 7.analog PEX
record (its make_pex_tree), merged into one manifest, under a throwaway git
repository so the candidate-SHA check has a HEAD to compare.  Stdlib only.

Every case reads a fixture, never the live manifest: this suite runs on
the PR path, where withdrawing a citation with a reason is legitimate, and
in the milestone job before its strict step, which is the candidate's own
check.  The first dispatched negative control failed here instead of at
that step for reading the live manifest.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, os.path.join(REPO, "sim", "bin"))
from loadmod import load_module  # noqa: E402

chk = load_module("chk", REPO / "sim" / "bin" / "check_signoff_sim_freshness.py")
milestone = load_module("milestone", REPO / "signoff" / "milestone.py")
fx = load_module("fresh_fixtures", REPO / "sim" / "tests" / "test_check_signoff_sim_freshness.py")

DIGITAL, ANALOG = "7.digital", "7.analog"
RUN_URL = "https://github.com/2AMLogic/sky130-trng/actions/runs/1234567890"
MANIFEST = "signoff/block-manifest.json"
# This retained run includes the raw control requests and reports.
CONTROL_RUN = Path(fx.SLUG) / "runs/20261009-172301-8cbd26a"


def archive_manifest(rid):
    return Path("manifests/artifacts") / f"digital-sdf-timed-verification-{rid}.manifest.json"


def make_digital_fixture(dst, rid=fx.RID):
    fx.make_tree(dst, rid=rid)
    manifest = archive_manifest(rid)
    if (REPO / manifest).is_file():
        (dst / manifest).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO / manifest, dst / manifest)
    # Older records list their run-local request alongside their report.
    run = Path(fx.SLUG) / "runs" / rid
    request = run / "timed-declared.request.json"
    if (REPO / request).is_file():
        shutil.copy(REPO / request, dst / request)


def fixture_request(root):
    run = Path(fx.SLUG) / "runs" / fx.RID
    record = json.loads((root / fx.SLUG / "records" / f"{fx.RID}.json").read_text())
    if record.get("artifact_manifest"):
        return root / chk.DECLARED_REQUEST
    return root / run / "timed-declared.request.json"


def make_fixture(dst):
    """Build a tree citing both item-7 rows, each self-consistent and passing."""
    analog = Path(tempfile.mkdtemp())
    try:
        make_digital_fixture(dst)
        fx.make_pex_tree(analog, harness_digest=None)
        # Keep the historical measurements and verdict, but bind the report
        # to this fixture's layout so no live manifest or replay is needed.
        pex = json.loads((REPO / fx.PEX_EXEMPT_REPORT).read_text())
        pex["provenance"]["input"]["content_hash"] = chk.sha((analog / chk.PEX_LAYOUT).read_bytes())
        # Bind the three repo-local netlists to this fixture's files, as the PEX
        # producer's own digests do for a real run (the extraction digest is bare).
        for path_field, digest_field in chk.PEX_NETLIST_BINDINGS:
            node = pex
            for part in path_field.split("."):
                node = node[part]
            digest = chk.sha((analog / node).read_bytes())
            *parents, leaf = digest_field.split(".")
            holder = pex
            for part in parents:
                holder = holder[part]
            holder[leaf] = digest.removeprefix("sha256:") if parents == ["extraction"] else digest
        (analog / fx.PEX_EXEMPT_REPORT).write_text(json.dumps(pex))
        for p in sorted(analog.rglob("*")):
            rel = p.relative_to(analog).as_posix()
            if p.is_file() and rel != MANIFEST:
                (dst / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(p, dst / rel)
        m = json.loads((dst / MANIFEST).read_text())
        m["evidence"][fx.PEX_ITEM] = json.loads((analog / MANIFEST).read_text())["evidence"][fx.PEX_ITEM]
        m["block"], m["kind"] = "fixture-block", "mixed-signal"
        (dst / MANIFEST).write_text(json.dumps(m))
    finally:
        shutil.rmtree(analog)


def git(*args):
    env = dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null")
    r = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                        "-c", "commit.gpgsign=false", *args],
                       capture_output=True, text=True, env=env)
    if r.returncode:
        raise RuntimeError(r.stderr)
    return r.stdout.strip()


def commit_all(root, msg):
    git("-C", str(root), "add", "-A")
    git("-C", str(root), "commit", "-q", "-m", msg)
    return git("-C", str(root), "rev-parse", "HEAD")


def drop_row(manifest, item):
    m = json.loads(manifest.read_text())
    row = m["evidence"].pop(item)
    manifest.write_text(json.dumps(m))
    return row


def restore_row(manifest, item, row):
    m = json.loads(manifest.read_text())
    m["evidence"][item] = row
    manifest.write_text(json.dumps(m))


def repin_pex(root, run):
    """Bind the historical PEX report to the fixture's copies of its live inputs
    (GDS, reference schematic) the way the PEX producer's own digests do, so a
    live drift -- advisory between milestones -- leaves this fixture consistent."""
    fx.repin(root, run)
    pex_path = Path(run) / "pex-report.json"
    pex = json.loads((root / pex_path).read_text())
    pex["provenance"]["input"]["content_hash"] = chk.sha((root / chk.PEX_LAYOUT).read_bytes())
    pex["reference_netlist_sha256"] = chk.sha((root / chk.PEX_SCHEMATIC).read_bytes())
    (root / pex_path).write_text(json.dumps(pex))
    manifest = json.loads((root / MANIFEST).read_text())
    manifest["evidence"][ANALOG]["content_hash"] = pex["provenance"]["input"]["content_hash"]
    (root / MANIFEST).write_text(json.dumps(manifest))


class ArchivedDigitalRequest(unittest.TestCase):
    rid = "20261203-173259-cf660393"

    def test_changed_public_request_fails_both_modes_and_keeps_its_recorded_pin(self):
        rid = self.rid
        run = Path(fx.SLUG) / "runs" / rid
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_digital_fixture(root, rid=rid)
            request = root / chk.DECLARED_REQUEST
            pins_path = root / run / "input-hashes.json"
            recorded = json.loads(pins_path.read_text())[chk.DECLARED_REQUEST]
            args = [sys.executable, chk.__file__, "--repo-root", tmp, "--item", DIGITAL]
            for mode in ("--advisory", "--require"):
                result = subprocess.run([*args, mode], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

            request.write_bytes(request.read_bytes() + b"\n")
            for mode in ("--advisory", "--require"):
                with self.subTest(mode=mode):
                    result = subprocess.run([*args, mode], capture_output=True, text=True)
                    self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                    self.assertIn(f"retained artifact mismatch: {chk.DECLARED_REQUEST}", result.stderr)

            fx.repin(root, run)
            record = json.loads((root / fx.SLUG / "records" / f"{rid}.json").read_text())
            self.assertEqual(json.loads(pins_path.read_text())[chk.DECLARED_REQUEST], recorded)
            self.assertEqual(record["input_hashes"][chk.DECLARED_REQUEST], recorded)

    def test_missing_request_pin_fails_both_modes_even_with_live_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_digital_fixture(root, rid=self.rid)
            run = Path(fx.SLUG) / "runs" / self.rid
            inventory = root / run / "input-hashes.json"
            pins = json.loads(inventory.read_text())
            del pins[chk.DECLARED_REQUEST]
            inventory.write_text(json.dumps(pins))
            fx.repin(root, run)  # Sync the same omission into the fixture record.

            params = Path("digital/model/params.py")
            for drift in (False, True):
                if drift:
                    with (root / params).open("ab") as source:
                        source.write(b"\n")
                for mode in ("--advisory", "--require"):
                    with self.subTest(drift=drift, mode=mode):
                        result = subprocess.run([sys.executable, chk.__file__, "--repo-root", tmp, mode],
                                                capture_output=True, text=True)
                        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                        self.assertIn(f"mandatory pin missing: {chk.DECLARED_REQUEST}", result.stderr)
                        if drift and mode == "--advisory":
                            self.assertIn(f"warning: record {self.rid}: DRIFT {params}", result.stdout)


class RequireFlag(unittest.TestCase):
    """The checker's --require: a required row with no citation fails."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        make_digital_fixture(self.root)
        self.manifest = self.root / MANIFEST

    def remove_citation(self):
        m = json.loads(self.manifest.read_text())
        del m["evidence"][chk.DEFAULT_ITEM]
        self.manifest.write_text(json.dumps(m))

    def test_cited_row_passes_required(self):
        problems, notes = chk.check(self.root, self.manifest, required=True)
        self.assertEqual(problems, [])
        self.assertFalse(any("no active evidence" in n for n in notes), notes)

    def test_removed_citation_fails_required_and_names_the_row(self):
        self.remove_citation()
        problems, notes = chk.check(self.root, self.manifest, required=True)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn(chk.DEFAULT_ITEM, problems[0])
        self.assertFalse(any("no active evidence" in n for n in notes), notes)
        # only the citation is gone; the cited artifact is still on disk
        report = self.root / fx.SLUG / "runs" / fx.RID / "timed-declared.report.json"
        self.assertTrue(report.is_file())

    def test_removed_citation_is_exit_0_without_require_and_1_with_it(self):
        """The routine path is unchanged; strictness is opt-in."""
        self.remove_citation()
        self.assertEqual(chk.main(["--repo-root", str(self.root)]), 0)
        r = subprocess.run([sys.executable, chk.__file__, "--repo-root", str(self.root), "--require"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(f"FAIL: {chk.DEFAULT_ITEM}", r.stderr)

    def test_malformed_present_citation_still_rejected_when_required(self):
        for bad in [None, 5, [], ["a", "b"], {"file": 3}]:
            with self.subTest(bad=bad):
                self.manifest.write_text(json.dumps({"evidence": {chk.DEFAULT_ITEM: bad}}))
                with self.assertRaises(chk.Usage):
                    chk.check(self.root, self.manifest, required=True)


class MilestoneRecord(unittest.TestCase):
    """signoff/milestone.py: the record exists only for a fully verified candidate."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.root = base / "tree"
        self.root.mkdir()
        make_fixture(self.root)
        git("-C", str(self.root), "init", "-q")
        self.manifest = self.root / MANIFEST
        self.sha = commit_all(self.root, "fixture")
        self.out = base / "record.json"

    def mint(self, sha=None, *extra, expect=0):
        r = subprocess.run(
            [sys.executable, milestone.__file__, "--repo-root", str(self.root),
             "--sha", sha or self.sha, "--run-url", RUN_URL, "--out", str(self.out), *extra],
            capture_output=True, text=True)
        self.assertEqual(r.returncode, expect, r.stdout + r.stderr)
        return r

    def assert_blocked(self, *needles):
        r = self.mint(expect=1)
        for n in needles:
            self.assertIn(n, r.stderr)
        self.assertFalse(self.out.exists(), "a blocked candidate must produce no record")
        return r

    def read_manifest(self):
        return json.loads(self.manifest.read_text())

    def test_matching_tree_mints_a_record_naming_sha_run_and_both_rows(self):
        r = self.mint()
        rec = json.loads(self.out.read_text())
        self.assertEqual(rec["schema"], milestone.SCHEMA)
        self.assertEqual(rec["candidate_sha"], self.sha)
        self.assertEqual(rec["run_url"], RUN_URL)
        self.assertEqual(rec["block"], "fixture-block")
        self.assertEqual(rec["gate"], milestone.GATE)
        self.assertEqual(sorted(rec["items"]), sorted([DIGITAL, ANALOG]))
        evidence = self.read_manifest()["evidence"]
        for item, row in rec["items"].items():
            with self.subTest(item=item):
                self.assertEqual(row["status"], "pass")
                self.assertEqual(row["citation"], evidence[item]["file"])
                self.assertEqual(row["record_id"], Path(evidence[item]["file"]).parts[3])
        self.assertIn("content_hash", rec["items"][ANALOG])
        self.assertNotIn("content_hash", rec["items"][DIGITAL])
        self.assertIn(rec["items"][DIGITAL]["record_id"], r.stdout)
        self.assertIn("generated_at", rec)

    def test_removed_digital_citation_is_blocked_named_and_leaves_no_record(self):
        """The issue's end-to-end case: the row is deleted, its artifact stays on disk."""
        drop_row(self.manifest, DIGITAL)
        report = next((self.root / fx.SLUG / "runs" / fx.RID).glob("timed-declared.report.json"))
        self.sha = commit_all(self.root, "remove the digital citation")
        self.assertTrue(report.is_file())
        self.assert_blocked(DIGITAL, "required")

    def test_removed_analog_citation_is_blocked_named_and_leaves_no_record(self):
        drop_row(self.manifest, ANALOG)
        self.sha = commit_all(self.root, "remove the analog citation")
        self.assert_blocked(ANALOG, "required")

    def test_required_rows_do_not_come_from_the_manifest(self):
        """With both rows gone the gate still demands exactly item 7."""
        m = self.read_manifest()
        m["evidence"] = {}
        self.manifest.write_text(json.dumps(m))
        self.sha = commit_all(self.root, "empty evidence")
        self.assert_blocked(DIGITAL, ANALOG)
        self.assertEqual(milestone.MILESTONE_ITEMS, (DIGITAL, ANALOG))

    def test_mismatched_cited_input_is_blocked(self):
        p = self.root / "layout/trng_digital/sta.json"
        p.write_bytes(p.read_bytes() + b"\n// substituted input\n")
        self.sha = commit_all(self.root, "change cited input")
        self.assert_blocked("DRIFT layout/trng_digital/sta.json")

    def test_missing_cited_artifact_is_blocked(self):
        (self.root / fx.SLUG / "runs" / fx.RID / "timed-declared.report.json").unlink()
        self.sha = commit_all(self.root, "delete cited report")
        self.assert_blocked(DIGITAL)

    def test_corrupt_or_wrong_kind_of_digital_report_is_blocked(self):
        report = self.root / self.read_manifest()["evidence"][DIGITAL]["file"]
        original = json.loads(report.read_text())
        for label, contents in [
            ("truncated", '{"tests":'),
            ("other kind", '{"status":"pass","layout":{}}'),
            ("unannotated", json.dumps(dict(original, environment={"sdf": None}))),
            ("wrong count", json.dumps(dict(original, test_count=0))),
        ]:
            with self.subTest(label=label):
                report.write_text(contents)
                self.sha = commit_all(self.root, label)
                self.assert_blocked(DIGITAL, report.name)

    def test_passing_delay_shift_control_cannot_stand_in_for_the_baseline(self):
        manifest = self.read_manifest()
        baseline = Path(manifest["evidence"][DIGITAL]["file"])
        control = baseline.with_name("ctl-delay-shift.report.json")
        shutil.copy(REPO / CONTROL_RUN / control.name, self.root / control)
        manifest["evidence"][DIGITAL]["file"] = control.as_posix()
        self.manifest.write_text(json.dumps(manifest))
        self.sha = commit_all(self.root, "cite the passing delay-shift control")
        self.assert_blocked(DIGITAL, "baseline")

    def test_baseline_report_must_name_the_recorded_run_and_sdf(self):
        report = self.root / self.read_manifest()["evidence"][DIGITAL]["file"]
        original = json.loads(report.read_text())
        control = json.loads((REPO / CONTROL_RUN /
                              "ctl-delay-shift.report.json").read_text())
        for field in ("sdf", "results_xml"):
            with self.subTest(field=field):
                data = dict(original, environment=dict(original["environment"]))
                data["environment"][field] = control["environment"][field]
                report.write_text(json.dumps(data))
                self.sha = commit_all(self.root, f"substitute the control's {field}")
                self.assert_blocked(DIGITAL, "baseline")

        report.write_text(json.dumps(original))
        record = self.root / fx.SLUG / "records" / f"{report.parent.name}.json"
        data = json.loads(record.read_text())
        data["timed_runs"]["timed-declared"]["sdf"]["corner"] = "max"
        record.write_text(json.dumps(data))
        self.sha = commit_all(self.root, "record a different baseline SDF corner")
        self.assert_blocked(DIGITAL, "baseline")

    def test_digital_report_and_request_must_identify_the_baseline_design_and_testbench(self):
        report = self.root / self.read_manifest()["evidence"][DIGITAL]["file"]
        request = fixture_request(self.root)
        original_report, original_request = report.read_bytes(), request.read_bytes()
        for field, other in (("hdl_toplevel", "sampler_core"), ("testbench", "test_sampler_core")):
            for change in ("report", "request", "both"):
                with self.subTest(field=field, change=change):
                    result, inputs = json.loads(original_report), json.loads(original_request)
                    if change in ("report", "both"):
                        result[field] = other
                    if change in ("request", "both"):
                        if field == "testbench":
                            inputs[field]["module"] = other
                        else:
                            inputs[field] = other
                    report.write_text(json.dumps(result))
                    request.write_text(json.dumps(inputs))
                    self.sha = commit_all(self.root, f"substitute the {field} in the {change}")
                    self.assert_blocked(DIGITAL, field)

    def test_digital_baseline_request_must_be_recorded_and_readable(self):
        report = self.root / self.read_manifest()["evidence"][DIGITAL]["file"]
        request = fixture_request(self.root)
        record = self.root / fx.SLUG / "records" / f"{report.parent.name}.json"
        original = record.read_bytes()
        data = json.loads(original)
        if data.get("artifact_manifest"):
            del data["input_hashes"][chk.DECLARED_REQUEST]
        else:
            data["artifacts"].remove(request.relative_to(self.root).as_posix())
        record.write_text(json.dumps(data))
        self.sha = commit_all(self.root, "omit the request from the recorded artifacts")
        self.assert_blocked(DIGITAL, request.name)

        record.write_bytes(original)
        request.unlink()
        self.sha = commit_all(self.root, "drop the baseline request")
        self.assert_blocked(DIGITAL, request.name)

    def test_archived_request_requires_its_measured_digest(self):
        request = fixture_request(self.root)
        record = self.root / fx.SLUG / "records" / f"{fx.RID}.json"
        data = json.loads(record.read_text())
        if not data.get("artifact_manifest"):
            self.skipTest("the fixture uses run-local requests")
        # Semantics still match. The archived bytes (including whitespace) must match too.
        request.write_bytes(request.read_bytes() + b"\n")
        self.sha = commit_all(self.root, "change only the public request encoding")
        self.assert_blocked(f"record {fx.RID}: retained artifact mismatch: {chk.DECLARED_REQUEST}")

    def test_archived_request_requires_the_cited_runs_manifest_and_archive(self):
        record = self.root / fx.SLUG / "records" / f"{fx.RID}.json"
        data = json.loads(record.read_text())
        if not data.get("artifact_manifest"):
            self.skipTest("the fixture uses run-local requests")
        manifest_path = archive_manifest(fx.RID)
        manifest = self.root / manifest_path
        manifests = (REPO / manifest_path.parent).glob("digital-sdf-timed-verification-*.manifest.json")
        other = next(p for p in manifests if p.name != manifest.name)
        original = manifest.read_bytes()
        malformed = json.loads(original)
        del malformed["entries"][0]["sha256"]
        archive = f"{fx.SLUG}/runs/{fx.RID}/private-evidence.tar.gz"

        for label, contents, diagnostic in (
            ("omit the private manifest", None, manifest.name),
            ("substitute another run's manifest", other.read_bytes(), archive),
            ("omit the archive digest", json.dumps(malformed).encode(), "sha256"),
        ):
            with self.subTest(label=label):
                if contents is None:
                    manifest.unlink()
                else:
                    manifest.write_bytes(contents)
                self.sha = commit_all(self.root, label)
                self.assert_blocked(DIGITAL, manifest.name, diagnostic)

        # Even a valid entry at another path cannot establish the record's manifest.
        manifest.write_bytes(original)
        alternate = manifest.with_name("other.manifest.json")
        alternate.write_bytes(original)
        data["artifact_manifest"] = alternate.relative_to(self.root).as_posix()
        record.write_text(json.dumps(data))
        self.sha = commit_all(self.root, "cite the correct archive under another manifest path")
        self.assert_blocked(DIGITAL, manifest.name)

    def test_legacy_run_requires_its_own_listed_request(self):
        report = self.root / self.read_manifest()["evidence"][DIGITAL]["file"]
        record = self.root / fx.SLUG / "records" / f"{fx.RID}.json"
        data = json.loads(record.read_text())
        local = report.with_name("timed-declared.request.json")
        local.write_bytes(fixture_request(self.root).read_bytes())
        data.pop("artifact_manifest", None)
        hashes = data["input_hashes"]
        hashes.pop(chk.DECLARED_REQUEST, None)
        report.with_name("input-hashes.json").write_text(json.dumps(hashes))
        path = local.relative_to(self.root).as_posix()
        if path not in data["artifacts"]:
            data["artifacts"].append(path)
        record.write_text(json.dumps(data))
        self.sha = commit_all(self.root, "legacy run-local request")
        self.mint()
        self.out.unlink()
        local.unlink()
        self.sha = commit_all(self.root, "omit the legacy request")
        self.assert_blocked(DIGITAL, local.name)

    def test_digital_request_must_select_the_baseline_sdf_and_corner(self):
        request = fixture_request(self.root)
        original = request.read_bytes()
        for control in ("ctl-sdf-removed", "ctl-delay-shift"):
            with self.subTest(control=control):
                shutil.copy(REPO / CONTROL_RUN / f"{control}.request.json",
                            request)
                self.sha = commit_all(self.root, control)
                self.assert_blocked(DIGITAL, "SDF", request.name)

        for field, value in (("corner", "max"), ("entries", "interconnect")):
            with self.subTest(field=field):
                inputs = json.loads(original)
                inputs["options"]["sdf"][field] = value
                request.write_text(json.dumps(inputs))
                self.sha = commit_all(self.root, f"request different SDF {field}")
                self.assert_blocked(DIGITAL, "SDF", request.name)

    def test_digital_request_must_use_the_pinned_sources_and_testbench_directory(self):
        request = fixture_request(self.root)
        original = json.loads(request.read_text())
        models = original["sources"][:2]
        routed = original["sources"][2]
        for sources in (models + ["./digital/rtl/trng_digital.v"], [routed],
                        [models[0], models[0], routed], original["sources"] + ["other.v"]):
            with self.subTest(sources=sources):
                request.write_text(json.dumps(dict(original, sources=sources)))
                self.sha = commit_all(self.root, "substitute the baseline Verilog sources")
                self.assert_blocked(DIGITAL, "sources", request.name)

        original["testbench"]["search_path"] = "./other"
        request.write_text(json.dumps(original))
        self.sha = commit_all(self.root, "load the named testbench from another directory")
        self.assert_blocked(DIGITAL, "testbench", request.name)

    def test_digital_unverifiable_content_hash_pin_is_blocked(self):
        # The supported unpinned citation still mints cleanly.
        self.mint()
        self.assertNotIn("content_hash", json.loads(self.out.read_text())["items"][DIGITAL])
        self.out.unlink()

        original = self.read_manifest()
        for label, pin in [
            ("all-zero sha256", "sha256:" + "0" * 64),
            ("null pin", None),
            ("malformed pin", "not-a-digest"),
        ]:
            with self.subTest(label=label):
                edited = json.loads(json.dumps(original))
                edited["evidence"][DIGITAL]["content_hash"] = pin
                self.manifest.write_text(json.dumps(edited))
                self.sha = commit_all(self.root, f"pin 7.digital with {label}")
                self.assert_blocked(DIGITAL, "content_hash")
                strict = subprocess.run(
                    [sys.executable, chk.__file__, "--repo-root", str(self.root),
                     "--item", DIGITAL, "--require"],
                    capture_output=True, text=True)
                self.assertEqual(strict.returncode, 1, strict.stdout + strict.stderr)
                self.assertIn(DIGITAL, strict.stderr)
                self.assertIn("content_hash", strict.stderr)

    def test_pex_summary_must_disclose_the_measured_failures(self):
        report = self.root / self.read_manifest()["evidence"][ANALOG]["file"]
        original = json.loads(report.read_text())
        failed = [row["spec_row"] for row in original["delta"] if row["status"] == "fail"]
        self.assertEqual(failed, ["active_power_uw", "active_power_uw"])
        self.assertEqual((original["passed"], original["failed"]), (130, 2))
        self.mint()
        self.out.unlink()
        for change in (dict(passed=132, failed=0, status="pass"), dict(status="pass"),
                       dict(errored=False), dict(schematic_failed=0), dict(corner_count=132),
                       dict(coverage=dict(original["coverage"], delta_rows=130))):
            with self.subTest(change=change):
                report.write_text(json.dumps(dict(original, **change)))
                self.sha = commit_all(self.root, f"alter PEX summary {change}")
                self.assert_blocked(ANALOG, "delta")

        # Even a self-consistent tally must agree with the replayed leg statuses.
        for row in original["delta"]:
            row["status"] = "pass"
        original.update(passed=132, failed=0, status="pass")
        report.write_text(json.dumps(original))
        self.sha = commit_all(self.root, "hide extracted failures in row verdicts too")
        self.assert_blocked(ANALOG, "delta")

    def test_pex_netlists_must_match_the_digests_the_report_recorded(self):
        report = self.root / self.read_manifest()["evidence"][ANALOG]["file"]
        original = json.loads(report.read_text())
        self.mint()
        self.out.unlink()
        for path_field, digest_field in chk.PEX_NETLIST_BINDINGS:
            with self.subTest(digest_field=digest_field):
                changed = json.loads(json.dumps(original))
                *parents, leaf = digest_field.split(".")
                holder = changed
                for part in parents:
                    holder = holder[part]
                holder[leaf] = ("" if parents == ["extraction"] else "sha256:") + "0" * 64
                report.write_text(json.dumps(changed))
                self.sha = commit_all(self.root, f"mismatch {digest_field}")
                self.assert_blocked(ANALOG, digest_field)

    def test_pex_reference_must_be_the_sampler_schematic_even_with_a_matching_digest(self):
        report = self.root / self.read_manifest()["evidence"][ANALOG]["file"]
        data = json.loads(report.read_text())
        other = Path("design/ro_ring5.spice")
        shutil.copy(REPO / other, self.root / other)
        data["reference_netlist"]["path"] = other.as_posix()
        data["reference_netlist_sha256"] = chk.sha((self.root / other).read_bytes())
        report.write_text(json.dumps(data))
        self.sha = commit_all(self.root, "substitute a different reference schematic and its digest")
        self.assert_blocked(ANALOG, "reference_netlist", "design/sampler_core.spice")

    def test_each_pex_side_must_measure_its_verified_repo_netlist(self):
        report = self.root / self.read_manifest()["evidence"][ANALOG]["file"]
        original = report.read_bytes()
        for side, other in (("schematic", "extracted"), ("extracted", "schematic")):
            for change in ("path", "scope", "missing"):
                with self.subTest(side=side, change=change):
                    data = json.loads(original)
                    sides = data["measurement"]["sides"]
                    if change == "missing":
                        del sides[side]["netlist"]
                    elif change == "scope":
                        sides[side]["netlist"]["scope"] = "run"
                    else:
                        sides[side]["netlist"]["path"] = sides[other]["netlist"]["path"]
                    report.write_text(json.dumps(data))
                    self.sha = commit_all(self.root, f"substitute the {side} measurement netlist ({change})")
                    self.assert_blocked(ANALOG, f"measurement.sides.{side}.netlist")

    def test_pex_netlist_reference_must_be_present_and_repo_local(self):
        report = self.root / self.read_manifest()["evidence"][ANALOG]["file"]
        original = json.loads(report.read_text())
        for label, edit in (
            ("no reference path", lambda d: d["reference_netlist"].pop("path")),
            ("escaping path", lambda d: d["netlist"].update(path="../outside.spice")),
            ("not repo scope", lambda d: d["schematic_flatten"]["netlist"].update(scope="run")),
            ("no digest", lambda d: d["extraction"].pop("netlist_sha256")),
        ):
            with self.subTest(label=label):
                changed = json.loads(json.dumps(original))
                edit(changed)
                report.write_text(json.dumps(changed))
                self.sha = commit_all(self.root, label)
                self.assert_blocked(ANALOG)

    def test_pex_delta_pct_must_match_measured_values(self):
        report = self.root / self.read_manifest()["evidence"][ANALOG]["file"]
        original = json.loads(report.read_text())
        self.assertEqual((original["passed"], original["failed"]), (130, 2))
        [ring1_idx] = [
            i for i, row in enumerate(original["delta"])
            if row["corner_id"] == "tt/27C/1.8V" and row["spec_row"] == "ring1_period_ns"
        ]
        self.assertEqual(original["delta"][ring1_idx]["delta_pct"], 131.095)
        # Authentic report with its two disclosed power failures still mints.
        self.mint()
        self.out.unlink()

        for label, bad_pct in [
            ("zeroed", 0),
            ("misrounded", 131.1),
            ("null", None),
            ("bool", False),
            ("missing", "DELETE"),
        ]:
            with self.subTest(label=label):
                mutated = json.loads(json.dumps(original))
                if bad_pct == "DELETE":
                    del mutated["delta"][ring1_idx]["delta_pct"]
                else:
                    mutated["delta"][ring1_idx]["delta_pct"] = bad_pct
                report.write_text(json.dumps(mutated))
                self.sha = commit_all(self.root, f"alter ring1_period_ns delta_pct ({label})")
                self.assert_blocked(ANALOG, "delta_pct")

    def test_pex_delta_pct_zero_reference_sign_and_device_only_conventions(self):
        def make_report(row, *, status="pass", passed=1, failed=0, errored=0, schematic_failed=0):
            return {
                "status": status,
                "passed": passed,
                "failed": failed,
                "errored": errored,
                "schematic_failed": schematic_failed,
                "corner_count": 1,
                "delta": [row],
            }

        base = {
            "corner_id": "tt/27C/1.8V",
            "spec_row": "metric",
            "schematic_status": "pass",
            "extracted_status": "pass",
            "status": "pass",
        }
        # Zero schematic reference -> delta_pct must be null, never 0.
        zero_ok = dict(base, schematic_value=0.0, extracted_value=1.5, delta_pct=None)
        self.assertEqual(chk.check_pex_results(make_report(zero_ok), ANALOG), [])
        zero_bad = dict(base, schematic_value=0.0, extracted_value=1.5, delta_pct=0.0)
        self.assertTrue(any("delta_pct" in p for p in chk.check_pex_results(make_report(zero_bad), ANALOG)))

        # Negative schematic reference uses abs(schematic_value) in the denominator.
        neg_ok = dict(base, schematic_value=-2.0, extracted_value=-1.0, delta_pct=50.0)
        self.assertEqual(chk.check_pex_results(make_report(neg_ok), ANALOG), [])
        neg_bad = dict(base, schematic_value=-2.0, extracted_value=-1.0, delta_pct=-50.0)
        self.assertTrue(any("delta_pct" in p for p in chk.check_pex_results(make_report(neg_bad), ANALOG)))

        # Zero delta accepts numeric 0/0.0 but rejects booleans.
        eq_ok = dict(base, schematic_value=2.0, extracted_value=2.0, delta_pct=0.0)
        self.assertEqual(chk.check_pex_results(make_report(eq_ok), ANALOG), [])
        eq_bool = dict(base, schematic_value=2.0, extracted_value=2.0, delta_pct=False)
        self.assertTrue(any("delta_pct" in p for p in chk.check_pex_results(make_report(eq_bool), ANALOG)))

        # Null values are only valid on error/absent legs.
        null_pass = dict(base, schematic_value=None, extracted_value=1.0, delta_pct=None)
        self.assertTrue(chk.check_pex_results(make_report(null_pass), ANALOG))
        null_err = dict(base, schematic_status="error", status="error",
                        schematic_value=None, extracted_value=1.0, delta_pct=None)
        self.assertEqual(chk.check_pex_results(
            make_report(null_err, status="error", passed=0, errored=1), ANALOG), [])

        # Optional device-only decomposition percentages are verified by the same rule.
        dev_ok = dict(base, schematic_value=2.0, device_only_value=2.5, extracted_value=5.0,
                      delta_pct=150.0, device_only_status="pass",
                      representation_delta_pct=25.0, parasitic_delta_pct=100.0)
        self.assertEqual(chk.check_pex_results(make_report(dev_ok), ANALOG), [])
        for field in ("representation_delta_pct", "parasitic_delta_pct"):
            dev_bad = dict(dev_ok, **{field: 0.0})
            self.assertTrue(any(field in p for p in chk.check_pex_results(make_report(dev_bad), ANALOG)))

    def test_historical_analog_pin_requires_a_successful_replay(self):
        hashes = self.root / Path(fx.PEX_EXEMPT_REPORT).parent / "input-hashes.json"
        pins = json.loads(hashes.read_text())
        pins[fx.HARNESS_PIN] = fx.HARNESS_EXEMPT_DIGEST
        hashes.write_text(json.dumps(pins))
        # The fixture has valid pins but no replay measurements or harness
        # capable of reproducing them. The real replay must block the record.
        for path in (chk.PEX_REPLAY_SCRIPT, "sim/bin/loadmod.py", "layout/bin/_hashing.py",
                     "layout/bin/_klt_common.py", "layout/bin/_pex_rewrite.py",
                     "sim/bin/evidence_record.py", "sim/bin/artifact_store.py",
                     "sim/bin/check_artifact_manifests.py"):
            (self.root / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(REPO / path, self.root / path)
        self.sha = commit_all(self.root, "cite the historical harness without replay data")
        self.assert_blocked(ANALOG, "replay", "resp-27c-1.8v.json")

    def test_historical_replay_verifies_the_netlist_for_each_native_response(self):
        run = Path(fx.PEX_EXEMPT_REPORT).parent
        shutil.copytree(REPO / run, self.root / run, dirs_exist_ok=True)
        for rel in (*chk.PEX_REQUIRED_FILES, chk.PEX_REPLAY_SCRIPT, "sim/bin/loadmod.py",
                    "layout/bin/_hashing.py", "layout/bin/_klt_common.py", "layout/bin/_pex_rewrite.py",
                    # pex-measure.py reads fleet job ids via evidence_record (issue #930),
                    # which imports artifact_store -> check_artifact_manifests.
                    "sim/bin/evidence_record.py", "sim/bin/artifact_store.py",
                    "sim/bin/check_artifact_manifests.py"):
            (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(REPO / rel, self.root / rel)
        repin_pex(self.root, run)
        self.sha = commit_all(self.root, "use the eight native responses and their committed inputs")
        self.mint()
        self.out.unlink()

        legs = self.root / run / "pex/measure"
        tb = "tb-27c-1.8v.spice"
        schematic = legs / "schematic"
        extracted = legs / "extracted"
        request = schematic / "req-27c-1.8v.json"
        response = extracted / "resp-27c-1.8v.json"
        wrong_request = json.loads(request.read_text())
        wrong_request["netlist"] = "tb-125c-1.98v.spice"
        wrong_path = json.loads(response.read_text())
        wrong_path["netlist"]["path"] = (schematic / tb).relative_to(self.root).as_posix()
        wrong_hash = json.loads(response.read_text())
        wrong_hash["provenance"]["input"]["content_hash"] = "sha256:" + "0" * 64
        cases = [
            ("missing extracted testbench", extracted / tb, None),
            ("wrong schematic testbench", schematic / tb, (schematic / "tb-125c-1.98v.spice").read_bytes()),
            ("wrong request netlist", request, json.dumps(wrong_request).encode()),
            ("wrong response path", response, json.dumps(wrong_path).encode()),
            ("wrong response digest", response, json.dumps(wrong_hash).encode()),
            ("substituted included DUT", extracted / "dut.spice", (schematic / "dut.spice").read_bytes()),
        ]
        for label, path, replacement in cases:
            with self.subTest(label=label):
                original = path.read_bytes()
                if replacement is None:
                    path.unlink()
                else:
                    path.write_bytes(replacement)
                try:
                    self.sha = commit_all(self.root, label)
                    self.assert_blocked(ANALOG, "replay", path.parent.name)
                finally:
                    path.write_bytes(original)
                    self.out.unlink(missing_ok=True)

    def test_record_names_the_restored_commit_and_cannot_authorize_the_first(self):
        """Commit A drops the citation; commit B restores it.  Only B gets a record."""
        row = drop_row(self.manifest, DIGITAL)
        sha_a = commit_all(self.root, "A: remove the digital citation")
        self.sha = sha_a
        self.assert_blocked(DIGITAL)
        restore_row(self.manifest, DIGITAL, row)
        sha_b = commit_all(self.root, "B: restore the digital citation")
        self.assertNotEqual(sha_a, sha_b)
        self.sha = sha_b
        self.mint()
        rec = json.loads(self.out.read_text())
        self.assertEqual(rec["candidate_sha"], sha_b)
        self.assertNotEqual(rec["candidate_sha"], sha_a)
        # and the same tree presented under A's sha is still refused
        self.out.unlink()
        r = self.mint(sha=sha_a, expect=1)
        self.assertIn(sha_a, r.stderr)
        self.assertFalse(self.out.exists())

    def test_head_mismatch_refuses_even_when_every_row_passes(self):
        r = self.mint(sha="0" * 40, expect=1)
        self.assertIn("0" * 40, r.stderr)
        self.assertFalse(self.out.exists())

    def test_working_or_alternate_manifest_cannot_restore_a_committed_omission(self):
        good = self.manifest.read_bytes()
        drop_row(self.manifest, DIGITAL)
        alternate = self.root / "restored.json"
        alternate.write_bytes(good)
        self.sha = commit_all(self.root, "omit digital from the candidate manifest")
        self.manifest.write_bytes(good)
        self.assert_blocked(DIGITAL)
        r = self.mint(None, "--manifest", str(alternate), expect=1)
        self.assertIn("manifest", r.stderr)
        self.assertFalse(self.out.exists())

    def test_untracked_copy_cannot_supply_a_report_missing_from_the_commit(self):
        report = self.root / self.read_manifest()["evidence"][DIGITAL]["file"]
        good = report.read_bytes()
        report.unlink()
        self.sha = commit_all(self.root, "omit digital report")
        report.write_bytes(good)
        self.assert_blocked(DIGITAL, report.name)

    def test_tree_that_is_not_a_git_checkout_refuses(self):
        shutil.rmtree(self.root / ".git")
        r = self.mint(expect=1)
        self.assertIn("git", r.stderr.lower())
        self.assertFalse(self.out.exists())

    def test_bad_arguments_are_usage_errors_and_write_nothing(self):
        for args in (["--sha", "not-a-sha"], ["--sha", self.sha, "--out", str(self.out)],
                     ["--run-url", RUN_URL, "--out", str(self.out)]):
            with self.subTest(args=args):
                r = subprocess.run([sys.executable, milestone.__file__, "--repo-root", str(self.root), *args],
                                   capture_output=True, text=True)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertFalse(self.out.exists())

    def test_rerun_over_an_existing_record_replaces_only_on_success(self):
        self.mint()
        first = self.out.read_text()
        verified = self.sha
        drop_row(self.manifest, DIGITAL)
        self.sha = commit_all(self.root, "remove the digital citation")
        r = self.mint(expect=1)
        self.assertIn(DIGITAL, r.stderr)
        self.assertEqual(self.out.read_text(), first, "a blocked rerun must not touch the old record")
        # the surviving record still names only the commit it verified
        self.assertEqual(json.loads(first)["candidate_sha"], verified)
        self.assertNotEqual(verified, self.sha)


class WorkflowWiring(unittest.TestCase):
    """The dispatch-only job in ci.yml is the entry point the handoff consumes."""

    @classmethod
    def setUpClass(cls):
        text = (REPO / ".github" / "workflows" / "ci.yml").read_text()
        _, sep, rest = text.partition("\n  signoff-check:\n")
        assert sep, "ci.yml has no signoff-check job"
        cls.routine, _, rest = rest.partition("\n  characterization-report-check:\n")
        _, sep, rest = rest.partition("\n  signoff-milestone:\n")
        assert sep, "ci.yml has no signoff-milestone job"
        cls.job, _, _ = rest.partition("\n  ci-result:\n")

    def test_job_is_dispatch_only_and_checks_out_the_immutable_sha(self):
        self.assertIn("if: github.event_name == 'workflow_dispatch'", self.job)
        self.assertIn("ref: ${{ github.sha }}", self.job)

    def test_routine_freshness_steps_are_advisory_only_because_the_gate_is_strict(self):
        """2am#9146 rollout order, pinned: signoff-check warns on item-7 drift
        while signoff-milestone exists, requires both rows and blocks on it."""

        def invocations(job):
            found = set()
            for line in job.splitlines():
                line = line.strip()
                if line.startswith("#") or "sim/bin/check_signoff_sim_freshness.py" not in line:
                    continue
                found.add(line.removeprefix("run: "))
            return found

        self.assertEqual(invocations(self.routine), {
            "python3 sim/bin/check_signoff_sim_freshness.py --advisory",
            "python3 sim/bin/check_signoff_sim_freshness.py --item 7.analog --advisory"})
        self.assertEqual(invocations(self.job), {
            "python3 sim/bin/check_signoff_sim_freshness.py --item 7.digital --require",
            "python3 sim/bin/check_signoff_sim_freshness.py --item 7.analog --require"})
        # never continue-on-error: that would hide invalid evidence with the drift
        self.assertNotIn("continue-on-error", self.routine)

    def test_strict_checks_precede_the_record_and_the_record_precedes_the_upload(self):
        i_require_d = self.job.index(f"--item {DIGITAL} --require")
        i_require_a = self.job.index(f"--item {ANALOG} --require")
        i_mint = self.job.index("signoff/milestone.py")
        i_upload = self.job.index("actions/upload-artifact")
        self.assertLess(max(i_require_d, i_require_a), i_mint)
        self.assertLess(i_mint, i_upload)
        self.assertNotIn("continue-on-error", self.job)
        self.assertNotIn("if: always()", self.job)

    def test_record_carries_the_run_sha_and_url_and_upload_requires_the_file(self):
        self.assertIn('--sha "$GITHUB_SHA"', self.job)
        self.assertIn("/actions/runs/$GITHUB_RUN_ID", self.job)
        self.assertIn("if-no-files-found: error", self.job)
        self.assertIn("sim/tests/test_signoff_milestone.py", self.job)

    def test_negative_control_a_permitted_job_would_be_caught(self):
        self.assertNotIn("if: github.event_name == 'workflow_dispatch'", "    runs-on: ubuntu-latest\n")


if __name__ == "__main__":
    unittest.main()
