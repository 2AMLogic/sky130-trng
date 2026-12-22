#!/usr/bin/env python3
"""Unit tests for .loom/docs-post-stage.sh (issue #947), the repo-provided
hook `loom-daemon guide create-docs-pr` runs after staging a Guide docs PR.
Stdlib only; every case stages a throwaway git worktree carrying the item-10
inputs, the committed attestation and the hook, and never touches the repo's
live tree.

Item 10 pins README.md by sha256, the tick stages README.md but none of the
attestation, and CI fails on a stale pin, so a Guide PR that edited README.md
landed red on its first head. The hook re-pins item 10 inside the tick. Pinned
here, under the verb's contract (cwd = the worktree, $DOCS_WT exported, each
stdout line staged by exact path): a staged member re-pins exactly the files
`attest.py --write 10` regenerates and the committed result passes
`--check 10`; a new workflow file and a staged deletion are member changes
too; no member staged prints nothing and writes nothing (read-only outputs
prove no write was attempted); a member whose worktree state is beyond the
index is refused instead of pinned for content the commit would not carry; an
attest.py failure propagates; and the hook is tracked as an executable
regular file.
"""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = ".loom/docs-post-stage.sh"
INVENTORY = "signoff/attest/10.inventory.json"
OUTPUTS = (INVENTORY, "signoff/attest/10.json", "signoff/block-manifest.json")
# What the hook needs beyond the members it re-pins: the producer and the one
# module it imports.
SUPPORT = ("signoff/attest.py", "layout/bin/_hashing.py", *OUTPUTS, SCRIPT)
README = "README.md"


def inventory_members():
    with open(REPO / INVENTORY) as f:
        return [m["path"] for m in json.load(f)["members"]]


def attest(root, *argv):
    return subprocess.run([sys.executable, "signoff/attest.py", *argv], cwd=root,
                          capture_output=True, text=True, check=False)


class HookFile(unittest.TestCase):
    def test_hook_is_tracked_as_an_executable_regular_file(self):
        # The verb refuses a hook that "exists but is not an executable
        # regular file", so both the committed mode and the checked-out one
        # are load-bearing.
        path = REPO / SCRIPT
        info = path.stat()
        self.assertTrue(stat.S_ISREG(info.st_mode))
        self.assertTrue(os.access(path, os.X_OK), oct(stat.S_IMODE(info.st_mode)))
        entry = subprocess.run(
            ["git", "-C", str(REPO), "ls-files", "-s", "--", SCRIPT],
            check=True, capture_output=True, text=True).stdout
        self.assertTrue(entry.startswith("100755 "), entry)


class T(unittest.TestCase):
    def setUp(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        self.wt = tmp / "docs-guide"
        for rel in sorted(set(SUPPORT) | set(inventory_members())):
            (self.wt / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / rel, self.wt / rel)
        os.chmod(self.wt / SCRIPT, 0o755)
        (self.wt / ".gitignore").write_text("__pycache__/\n")
        for rel in ("WORK_LOG.md", "WORK_PLAN.md"):
            (self.wt / rel).write_text(f"# {rel}\n\n- older\n")
        self.git("-c", "init.defaultBranch=main", "init", "-q")
        self.git("add", "-A")
        self.git("commit", "-qm", "base")

    def git(self, *argv):
        return subprocess.run(
            ["git", "-C", str(self.wt), "-c", "user.name=t", "-c",
             "user.email=t@example.invalid", *argv],
            check=True, capture_output=True, text=True).stdout

    def hook(self):
        """The verb's call: the hook by path, from the worktree, DOCS_WT set."""
        return subprocess.run(
            [str(self.wt / SCRIPT)], cwd=self.wt,
            env=dict(os.environ, DOCS_WT=str(self.wt)), stdin=subprocess.DEVNULL,
            capture_output=True, text=True, check=False)

    def append(self, rel, text):
        with open(self.wt / rel, "a") as f:
            f.write(text)

    def stage(self, *rels):
        self.git("add", "--", *rels)

    def outputs(self):
        return {rel: (self.wt / rel).read_bytes() for rel in OUTPUTS}

    def status_paths(self):
        return sorted(line[3:] for line in self.git("status", "--porcelain").splitlines())

    def commit(self, *rels):
        self.stage(*rels)
        self.git("commit", "-qm", "docs tick")
        return sorted(self.git("diff", "--name-only", "HEAD~1", "HEAD").split())

    def assert_repin(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "".join(rel + "\n" for rel in OUTPUTS))
        self.assertEqual(attest(self.wt, "--check", "10").returncode, 0,
                         "still stale after the hook ran")

    def test_staged_readme_repins_item_10(self):
        self.append(README, "\nA documentation update.\n")
        self.stage(README)
        # The pin the PR would have carried without the hook.
        stale = attest(self.wt, "--check", "10")
        self.assertEqual(stale.returncode, 1, stale.stderr)
        self.assertIn("STALE", stale.stderr)

        result = self.hook()
        self.assert_repin(result)
        # Nothing was modified without being printed, and the hook staged
        # nothing itself: the verb stages the printed paths.
        self.assertEqual(self.status_paths(), sorted([README, *OUTPUTS]))
        self.assertEqual(self.git("diff", "--cached", "--name-only").split(), [README])

        self.assertEqual(self.commit(*result.stdout.splitlines()), sorted([README, *OUTPUTS]))
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_a_clean_tick_prints_nothing(self):
        self.append("WORK_LOG.md", "- newer\n")
        self.append("WORK_PLAN.md", "- newer\n")
        self.stage("WORK_LOG.md", "WORK_PLAN.md")
        before = self.outputs()
        result = self.hook()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(self.outputs(), before)
        self.assertEqual(self.commit("WORK_LOG.md", "WORK_PLAN.md"),
                         ["WORK_LOG.md", "WORK_PLAN.md"])

    def test_no_member_staged_attempts_no_write(self):
        # Read-only outputs turn any write, even of identical bytes, into the
        # non-zero exit the verb treats as a hook failure.
        if os.geteuid() == 0:
            self.skipTest("chmod is not enforced for root")
        for rel in OUTPUTS:
            os.chmod(self.wt / rel, 0o444)
        self.append("WORK_LOG.md", "- newer\n")
        self.stage("WORK_LOG.md")
        result = self.hook()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")

    def test_a_member_edited_but_not_staged_is_not_this_commits_change(self):
        # The trigger is the index, not the worktree: an edit the tick does
        # not stage stays out of the commit, so the committed pin stays true.
        self.append(README, "\nnot staged\n")
        self.append("WORK_LOG.md", "- newer\n")
        self.stage("WORK_LOG.md")
        before = self.outputs()
        result = self.hook()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(self.outputs(), before)

    def test_new_workflow_file_and_staged_deletion_are_member_changes(self):
        added = ".github/workflows/new.yml"
        (self.wt / added).write_text("name: new\n")
        self.stage(added)
        self.assert_repin(self.hook())
        self.commit(*OUTPUTS)
        with open(self.wt / INVENTORY) as f:
            self.assertIn(added, [m["path"] for m in json.load(f)["members"]])

        self.git("rm", "-q", "--", "REPRODUCE.md")
        self.assert_repin(self.hook())
        self.commit(*OUTPUTS)
        # The hook moves the pin to what the tree says; it does not force a pass.
        with open(self.wt / OUTPUTS[1]) as f:
            envelope = json.load(f)
        self.assertEqual(envelope["status"], "fail")
        self.assertTrue(any("REPRODUCE.md" in failure for failure in envelope["failures"]),
                        envelope["failures"])

    def test_member_beyond_the_index_is_refused(self):
        # attest.py hashes the worktree, so a member differing from the index
        # would be pinned for content the commit does not carry.
        self.append(README, "\nstaged\n")
        self.stage(README)
        before = self.outputs()
        self.append(README, "not staged\n")
        result = self.hook()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertIn(README, result.stderr)
        self.assertEqual(self.outputs(), before)

        self.git("checkout", "--", README)
        draft = ".github/workflows/draft.yml"
        (self.wt / draft).write_text("name: draft\n")
        result = self.hook()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertIn(draft, result.stderr)
        self.assertEqual(self.outputs(), before)

        # The refusal is about that state only: the same staged edit re-pins
        # once the worktree and the index agree again.
        (self.wt / draft).unlink()
        self.assert_repin(self.hook())

    def test_attest_failure_propagates(self):
        self.append(README, "\nstaged\n")
        self.stage(README)
        (self.wt / "signoff/block-manifest.json").write_text("{\n")
        before = {rel: data for rel, data in self.outputs().items()
                  if rel != "signoff/block-manifest.json"}
        result = self.hook()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertIn("block-manifest.json", result.stderr)
        self.assertEqual({rel: (self.wt / rel).read_bytes() for rel in before}, before)


if __name__ == "__main__":
    unittest.main()
