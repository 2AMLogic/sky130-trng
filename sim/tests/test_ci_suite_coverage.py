#!/usr/bin/env python3
"""Guard: every test_*.py under SUITE_DIRS must be run by a `run:` line in ci.yml.

Covers sim/tests (issue #717) and the block-level sim/post-layout-whole-block
suites (issue #828; test_cross_check_icarus_sdf.py had no run: line at all).
Stdlib only.  A suite named only in a YAML comment or a step `name:` does not
count -- only a `run:` line that executes it.  Fails printing the missing paths.
"""
import re
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CI_YML = REPO_ROOT / ".github" / "workflows" / "ci.yml"
SUITE_DIRS = ("sim/tests", "sim/post-layout-whole-block")


def run_lines(workflow_text):
    """Return the text of every `run:` line (comments and `name:` excluded)."""
    out = []
    for line in workflow_text.splitlines():
        m = re.match(r"^\s*(?:-\s+)?run:\s*(.*)$", line)
        if m:
            out.append(m.group(1))
    return out


def uncovered(suites, workflow_text):
    """Suites (repo-relative paths) not named by any `run:` line."""
    runs = "\n".join(run_lines(workflow_text))
    return [s for s in suites if not re.search(re.escape(s) + r"(?![\w.])", runs)]


def repo_suites():
    """Repo-relative paths of every test_*.py under each SUITE_DIRS entry."""
    return sorted(
        f"{d}/{p.name}" for d in SUITE_DIRS for p in (REPO_ROOT / d).glob("test_*.py")
    )


class CiSuiteCoverage(unittest.TestCase):
    def test_every_suite_is_run_by_ci(self):
        missing = uncovered(repo_suites(), CI_YML.read_text())
        self.assertEqual(
            missing,
            [],
            "suites under %s not run by any ci.yml run: line: %s"
            % (", ".join(SUITE_DIRS), missing),
        )

    def test_every_suite_dir_exists_and_holds_a_suite(self):
        suites = repo_suites()
        for d in SUITE_DIRS:
            self.assertTrue((REPO_ROOT / d).is_dir(), "suite dir missing: %s" % d)
            self.assertTrue(
                any(s.startswith(d + "/") for s in suites), "no suites under %s" % d
            )

    def test_negative_control_reports_uncovered_file(self):
        wf = (
            "steps:\n"
            "  # python3 sim/tests/test_b.py  (comment only)\n"
            "  - name: sim/tests/test_b.py in a name only\n"
            "    run: python3 sim/tests/test_a.py\n"
        )
        suites = ["sim/tests/test_a.py", "sim/tests/test_b.py"]
        self.assertEqual(uncovered(suites, wf), ["sim/tests/test_b.py"])

    def test_prefix_name_does_not_cover_longer_suite(self):
        wf = "    run: python3 sim/tests/test_ab.py\n"
        self.assertEqual(
            uncovered(["sim/tests/test_a.py"], wf), ["sim/tests/test_a.py"]
        )

    def test_negative_control_reports_uncovered_block_level_file(self):
        wf = (
            "steps:\n"
            "  # python3 sim/post-layout-whole-block/test_x.py  (comment only)\n"
            "  - name: sim/post-layout-whole-block/test_x.py in a name only\n"
            "    run: python3 sim/post-layout-whole-block/test_make_requests.py\n"
        )
        suites = [
            "sim/post-layout-whole-block/test_make_requests.py",
            "sim/post-layout-whole-block/test_x.py",
        ]
        self.assertEqual(
            uncovered(suites, wf), ["sim/post-layout-whole-block/test_x.py"]
        )

    def test_prefix_name_does_not_cover_longer_block_level_suite(self):
        wf = "    run: python3 sim/post-layout-whole-block/test_ab.py\n"
        self.assertEqual(
            uncovered(["sim/post-layout-whole-block/test_a.py"], wf),
            ["sim/post-layout-whole-block/test_a.py"],
        )


if __name__ == "__main__":
    sys.exit(0 if unittest.main(exit=False).result.wasSuccessful() else 1)
