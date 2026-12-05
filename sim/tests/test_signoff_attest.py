#!/usr/bin/env python3
"""Test for signoff/attest.py (issue #320): the artifact-anchored generic
envelopes cited for T1 items 1, 2, 9, 10, and the generated item-9 layout that
replaced the committed aggregate (issue #900). The artifact replay test uses
klt and jq. The other tests need only the Python standard library and git."""
import ast
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from functools import lru_cache
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, os.path.join(REPO, "sim", "bin"))
from loadmod import load_module  # noqa: E402
attest = load_module("attest", REPO / "signoff" / "attest.py")

TRACKED_FILES = tuple(f"signoff/attest/{key}{suffix}"
                      for key in attest.TRACKED_ROWS for suffix in (".json", ".inventory.json"))


@lru_cache(maxsize=None)
def pinned_paths(key):
    """The members an item's inventory names: the committed inventory for a
    tracked row, a fresh build for the generated one (it has no other form)."""
    if key == attest.GENERATED:
        text = attest.build(REPO, key)[attest.ITEM9_INVENTORY]
    else:
        text = (REPO / f"signoff/attest/{key}.inventory.json").read_text()
    return [m["path"] for m in json.loads(text)["members"]]


def run(root, *argv):
    err = io.StringIO()
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
        rc = attest.main(["--repo-root", str(root), *argv])
    return rc, err.getvalue()


def make_tree(dst):
    """Copy every inventoried file, the committed attest rows and the base
    manifest -- the tracked layout, which carries item 9 only as its inputs;
    create the records/ dirs check_9 enumerates."""
    paths = set(TRACKED_FILES) | {"signoff/block-manifest.json"}
    for key in attest.ROWS:
        paths.update(pinned_paths(key))
    paths.update(["design/sampler_core.spice", "layout/sampler_core/README.md"])
    for rel in paths:
        (dst / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / rel, dst / rel)
    for p in (REPO / "sim").glob("*/records"):
        (dst / p.relative_to(REPO)).mkdir(parents=True, exist_ok=True)


def imported_modules(path):
    names = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.split(".")[0])
    return names


HELPER_DIRS = ("layout/bin", "design")


def helper_candidates(root):
    """Importable .py modules under the helper dirs, keyed by stem, discovered
    from the repository tree -- never from a selector or an inventory -- so
    removing a selector and regenerating cannot shrink the closure the test
    asserts (issue #650)."""
    cands = {}
    for d in HELPER_DIRS:
        for p in (root / d).glob("*.py"):
            cands.setdefault(p.stem, []).append(p.relative_to(root).as_posix())
    return cands


def helper_closure(root, scripts):
    """The helper-dir modules `scripts` import, followed through those modules' own imports."""
    cands = helper_candidates(root)
    closure, queue = set(), list(scripts)
    while queue:
        for name in imported_modules(root / queue.pop()) & set(cands):
            for tgt in cands[name]:
                if tgt not in closure:
                    closure.add(tgt)
                    queue.append(tgt)
    return closure


class AttestTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        make_tree(self.tmp)

    def read_manifest(self):
        return json.loads((self.tmp / "signoff/block-manifest.json").read_text())

    def write_manifest(self, manifest):
        (self.tmp / "signoff/block-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")

    def render(self, out, base):
        """The fleet reader's call: the reviewed producer, run from outside the
        checkout against a tree that may carry its own (untrusted) attest.py.
        Returns the effective citation's digest once the whole rendered chain
        is checked against the base manifest."""
        proc = subprocess.run(
            [sys.executable, "-I", str(REPO / "signoff/attest.py"),
             "--repo-root", str(self.tmp), "--render", str(out)],
            cwd=out.parent, capture_output=True, text=True, check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        effective = json.loads((out / "signoff/block-manifest.json").read_text())
        entry = effective["evidence"].pop("9")
        self.assertEqual(effective, base)
        env_path = Path(entry["file"])
        self.assertEqual(env_path, out / "signoff/attest/9.json")
        env = json.loads(env_path.read_text())
        self.assertEqual(env["status"], "pass")
        prov = env["provenance"]["input"]
        inv_path = Path(prov["path"])
        self.assertEqual(inv_path, out / "signoff/attest/9.inventory.json")
        self.assertEqual(prov["content_hash"], attest.sha256_file(inv_path))
        self.assertEqual(entry["content_hash"], prov["content_hash"])
        return entry["content_hash"], json.loads(inv_path.read_text())["members"]

    def test_committed_tree_is_consistent(self):
        rc, err = run(REPO, "--check")
        self.assertEqual(rc, 0, err)
        self.assertEqual(run(REPO, "--write", "9")[0], 0)

    def test_committed_tree_tracks_no_generated_output(self):
        tracked = subprocess.run(["git", "-C", str(REPO), "ls-files", "--", *attest.GENERATED_FILES],
                                 capture_output=True, text=True, check=True).stdout.split()
        self.assertEqual(tracked, [])
        for rel in attest.GENERATED_FILES:
            self.assertFalse((REPO / rel).exists(), rel)

    def test_envelope_pins_inventory_and_manifest_pins_envelope(self):
        manifest = json.loads((REPO / "signoff/block-manifest.json").read_text())
        self.assertEqual(manifest["generated_evidence"], attest.GENERATED_DECLARATION)
        for key, (item, _, _) in attest.ROWS.items():
            if key == attest.GENERATED:
                self.assertNotIn(key, manifest["evidence"])
                continue
            env = json.loads((REPO / f"signoff/attest/{key}.json").read_text())
            self.assertEqual((env["kind"], env["t1_item"]), ("generic", item))
            inv_rel = env["provenance"]["input"]["path"]
            self.assertEqual(env["provenance"]["input"]["content_hash"], attest.sha256_file(REPO / inv_rel))
            self.assertEqual(manifest["evidence"][key], {"file": f"signoff/attest/{key}.json",
                                                          "content_hash": env["provenance"]["input"]["content_hash"]})
            inv = json.loads((REPO / inv_rel).read_text())
            for m in inv["members"]:
                self.assertEqual(attest.sha256_file(REPO / m["path"]), m["sha256"], m["path"])

    def test_fixture_tree_checks_clean(self):
        rc, err = run(self.tmp, "--check")
        self.assertEqual(rc, 0, err)

    def test_write_keeps_the_generated_layout_intact(self):
        before = (self.tmp / "signoff/block-manifest.json").read_bytes()
        for argv in (("--write",), ("--write", "9")):
            with self.subTest(argv=argv):
                rc, err = run(self.tmp, *argv)
                self.assertEqual(rc, 0, err)
                self.assertEqual((self.tmp / "signoff/block-manifest.json").read_bytes(), before)
                for rel in attest.GENERATED_FILES:
                    self.assertFalse((self.tmp / rel).exists(), rel)
        self.assertEqual(run(self.tmp, "--check")[0], 0)

    def test_check_rejects_a_committed_aggregate(self):
        base = self.read_manifest()
        base_bytes = (self.tmp / "signoff/block-manifest.json").read_bytes()
        for rel in (attest.ITEM9_ENVELOPE, attest.ITEM9_INVENTORY, "signoff/t1-report.json"):
            with self.subTest(stale_copy=rel):
                path = self.tmp / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("{}\n")
                rc, err = run(self.tmp, "--check")
                self.assertEqual(rc, 1)
                self.assertIn(f"{rel} is generated", err)
                path.unlink()

        def pinned(entry):
            return dict(base, evidence=dict(base["evidence"], **{"9": entry}))

        for label, manifest, needle in (
            ("pinned again", pinned({"file": attest.ITEM9_ENVELOPE, "content_hash": "sha256:" + "0" * 64}),
             "pins evidence['9']"),
            ("declaration missing", {k: v for k, v in base.items() if k != "generated_evidence"},
             "generated_evidence"),
            ("another producer", dict(base, generated_evidence={"9": {"producer": "unreviewed.py"}}),
             "generated_evidence"),
            ("another row", dict(base, generated_evidence={"10": {"producer": attest.PRODUCER}}),
             "generated_evidence"),
        ):
            with self.subTest(manifest=label):
                self.write_manifest(manifest)
                rc, err = run(self.tmp, "--check")
                self.assertEqual(rc, 1)
                self.assertIn(needle, err)
                # --write reports it too and never repairs the tree by itself
                rc, err = run(self.tmp, "--write")
                self.assertEqual(rc, 1)
                self.assertIn(needle, err)
                self.assertEqual(json.loads((self.tmp / "signoff/block-manifest.json").read_text()), manifest)
        (self.tmp / "signoff/block-manifest.json").write_bytes(base_bytes)
        self.assertEqual(run(self.tmp, "--check")[0], 0)

    def test_render_from_outside_checkout(self):
        base = self.read_manifest()
        # The checkout's own entry point is untrusted input: it must never run.
        (self.tmp / "signoff/attest.py").write_text("raise RuntimeError('checkout producer')\n")

        with tempfile.TemporaryDirectory() as scratch:
            clean_pin, clean_members = self.render(Path(scratch) / "clean", base)
            self.assertEqual([m["path"] for m in clean_members], pinned_paths("9"))

            edits = {
                "layout/bin/_hashing.py": "raise RuntimeError('checkout helper')\n",
                "sim/bin/item9_fixture.py": "# second independent input\n",
            }
            for rel, content in edits.items():
                (self.tmp / rel).write_text(content)
            edited_pin, members = self.render(Path(scratch) / "edited", base)
            self.assertNotEqual(edited_pin, clean_pin)
            for rel in edits:
                self.assertIn({"path": rel, "sha256": attest.sha256_file(self.tmp / rel)}, members)
            # An edited member is the ordinary case, not drift: nothing is stale.
            rc, err = run(self.tmp, "--check", "9")
            self.assertEqual(rc, 0, err)
        self.assertEqual(self.read_manifest(), base)
        for rel in attest.GENERATED_FILES:
            self.assertFalse((self.tmp / rel).exists(), rel)

    def test_two_independent_edits_merge_without_aggregate_edits(self):
        git = shutil.which("git")
        if not git:
            self.skipTest("git is not installed")

        def git_(*argv):
            subprocess.run([git, "-C", str(self.tmp), "-c", "user.name=t", "-c",
                            "user.email=t@example.invalid", *argv], check=True, capture_output=True)

        base = self.read_manifest()
        base_bytes = (self.tmp / "signoff/block-manifest.json").read_bytes()
        git_("-c", "init.defaultBranch=main", "init", "-q")
        git_("add", "-A")
        git_("commit", "-qm", "base")
        main = subprocess.run([git, "-C", str(self.tmp), "symbolic-ref", "--short", "HEAD"],
                              check=True, capture_output=True, text=True).stdout.strip()
        # Two members only item 9 inventories, so no tracked row goes stale.
        tracked = {p for key in attest.TRACKED_ROWS for p in pinned_paths(key)}
        candidates = [p for p in pinned_paths("9")
                      if p.startswith("sim/") and p.endswith(".py") and p not in tracked]
        a_rel = next(p for p in candidates if p.startswith("sim/bin/"))
        b_rel = next(p for p in candidates if "/harness/" in p)
        self.assertNotEqual(a_rel, b_rel)

        with tempfile.TemporaryDirectory() as scratch:
            pins = []
            for name, rel in (("pr-a", a_rel), ("pr-b", b_rel)):
                git_("switch", "-qc", name, main)
                path = self.tmp / rel
                path.write_bytes(path.read_bytes() + b"\n# independent edit\n")
                git_("add", "-A")
                git_("commit", "-qm", f"edit {rel}")
                pins.append(self.render(Path(scratch) / name, base)[0])
            git_("switch", "-q", "pr-a")
            git_("merge", "--no-edit", "-q", "pr-b")  # a conflict fails the test here

            changed = subprocess.run([git, "-C", str(self.tmp), "diff", "--name-only", main, "HEAD"],
                                     check=True, capture_output=True, text=True).stdout.split()
            self.assertEqual(sorted(changed), sorted([a_rel, b_rel]))
            self.assertEqual((self.tmp / "signoff/block-manifest.json").read_bytes(), base_bytes)
            for rel in attest.GENERATED_FILES:
                self.assertFalse((self.tmp / rel).exists(), rel)
            rc, err = run(self.tmp, "--check")
            self.assertEqual(rc, 0, err)
            pins.append(self.render(Path(scratch) / "merged", base)[0])
        self.assertEqual(len(set(pins)), 3)

    def test_check_report_requires_both_partitions_met_from_this_tree(self):
        pin = attest.manifest_entry(attest.build(self.tmp, "9"), "9")["content_hash"]

        def report(analog=("met", pin), digital=("met", pin)):
            rows = []
            for partition, row in (("analog", analog), ("digital", digital)):
                if row is None:
                    continue
                status, verified = row
                rows.append({"id": 9, "partition": partition, "status": status, "citation": {
                    "artifact_binding": {"content_hash": verified, "input_verified": verified is not None}}})
            return {"items": rows}

        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "t1-report.json"
            cases = (
                ("both met", report(), 0),
                ("digital unmet", report(digital=("unmet", None)), 1),
                ("digital unverified", report(digital=("unmet", "sha256:" + "1" * 64)), 1),
                ("analog missing", report(analog=None), 1),
                ("another tree's inventory", report(analog=("met", "sha256:" + "1" * 64)), 1),
                ("not a tier report", {"error": {"command": "signoff", "message": "unreadable"}}, 1),
                ("no report", None, 1),
            )
            for label, obj, want in cases:
                with self.subTest(case=label):
                    if obj is None:
                        path.unlink(missing_ok=True)
                    else:
                        path.write_text(json.dumps(obj))
                    rc, err = run(self.tmp, "--check-report", str(path))
                    self.assertEqual(rc, want, err)
            # The same report from a tree whose item 9 no longer builds is refused too.
            path.write_text(json.dumps(report()))
            pins = json.loads((self.tmp / "sim/pdk.json").read_text())
            (self.tmp / "sim/pdk.json").write_text(json.dumps(dict(pins, open_pdks_commit="0" * 40)))
            rc, err = run(self.tmp, "--check-report", str(path))
            self.assertEqual(rc, 1)
            self.assertIn("open_pdks_commit disagrees", err)

    def test_disagreeing_pdk_pins_fail_check_write_and_render(self):
        p = self.tmp / "sim/pdk.json"
        pins = json.loads(p.read_text())
        p.write_text(json.dumps(dict(pins, open_pdks_commit="0" * 40)))
        with tempfile.TemporaryDirectory() as scratch:
            for args in (("--check",), ("--write", "9"), ("--render", scratch)):
                with self.subTest(mode=args[0]):
                    rc, err = run(self.tmp, *args)
                    self.assertEqual(rc, 1, err)
                    self.assertIn("open_pdks_commit disagrees", err)
            self.assertFalse((Path(scratch) / "signoff/block-manifest.json").exists())
            for rel in attest.GENERATED_FILES:
                self.assertFalse((self.tmp / rel).exists(), rel)

    def test_empty_or_malformed_pdk_pins_fail_check_and_render(self):
        for bad in ("", "c6d73a3"):
            for rel in ("design/pdk.json", "sim/pdk.json", "layout/pdk.json"):
                p = self.tmp / rel
                pins = json.loads(p.read_text())
                p.write_text(json.dumps(dict(pins, open_pdks_commit=bad)))
            with self.subTest(pin=bad), tempfile.TemporaryDirectory() as scratch:
                for args in (("--check",), ("--write", "9"), ("--render", scratch)):
                    rc, err = run(self.tmp, *args)
                    self.assertEqual(rc, 1, err)
                    self.assertIn("not a full commit identifier", err)
                self.assertFalse((Path(scratch) / "signoff/block-manifest.json").exists())

    def test_unreadable_input_directory_fails_instead_of_shrinking(self):
        d = self.tmp / "sim/bin"
        self.assertTrue(d.is_dir())
        d.chmod(0)
        self.addCleanup(d.chmod, 0o755)
        if os.access(d, os.R_OK):
            self.skipTest("permissions are not enforced for this user")
        with tempfile.TemporaryDirectory() as scratch:
            for args in (("--check",), ("--render", scratch)):
                with self.subTest(mode=args[0]):
                    rc, err = run(self.tmp, *args)
                    self.assertEqual(rc, 1, err)
                    self.assertIn("cannot build", err)
            self.assertFalse((Path(scratch) / "signoff/block-manifest.json").exists())

    def test_unreadable_unselected_directories_allow_check_and_render(self):
        for rel in (".loom/logs/private", "layout/bin/private", "sim/tests/private"):
            d = self.tmp / rel
            d.mkdir(parents=True)
            d.chmod(0)
            self.addCleanup(d.chmod, 0o755)
            if os.access(d, os.R_OK):
                self.skipTest("permissions are not enforced for this user")
        with tempfile.TemporaryDirectory() as scratch:
            for args in (("--check",), ("--render", scratch)):
                with self.subTest(mode=args[0]):
                    rc, err = run(self.tmp, *args)
                    self.assertEqual(rc, 0, err)
            self.assertEqual((Path(scratch) / attest.ITEM9_INVENTORY).read_bytes(),
                             attest.build(self.tmp, "9")[attest.ITEM9_INVENTORY].encode("utf-8"))

    def test_item9_rejects_inconsistent_generated_chain(self):
        files = attest.build(self.tmp, "9")
        entry = attest.manifest_entry(files, "9")
        inv = json.loads(files[attest.ITEM9_INVENTORY])
        for field, value, message in (
            ("member_count", 0, "member_count"),
            ("members", [inv["members"][0]] * len(inv["members"]), "duplicate"),
            ("claim", "changed after binding", "envelope does not bind"),
        ):
            with self.subTest(field=field):
                changed = files.copy()
                changed[attest.ITEM9_INVENTORY] = attest.dump(dict(inv, **{field: value}))
                with self.assertRaisesRegex(ValueError, message):
                    attest.verify_item9(changed, entry)
        with self.assertRaisesRegex(ValueError, "manifest citation"):
            attest.verify_item9(files, dict(entry, file="wrong.json"))

    def test_saved_outputs_do_not_cover_record_bearing_family(self):
        family = self.tmp / "sim/post-layout-whole-block"
        for path in family.iterdir():
            if path.name not in {"records", "runs", "corners"}:
                if path.is_dir():
                    shutil.rmtree(path)
                else:
                    path.unlink()
        self.assertTrue(any((family / "runs").rglob("*.py")))
        for dirname in ("records", "corners"):
            (family / dirname).mkdir(exist_ok=True)
            (family / dirname / "saved.py").touch()
        needle = "sim/post-layout-whole-block has records but no committed testbench"

        rc, err = run(self.tmp, "--write", "9")
        self.assertEqual(rc, 1, err)
        self.assertIn(needle, err)
        self.assertFalse((self.tmp / attest.ITEM9_ENVELOPE).exists())
        with tempfile.TemporaryDirectory() as scratch:
            for args in (("--check", "9"), ("--render", scratch)):
                with self.subTest(mode=args[0]):
                    rc, err = run(self.tmp, *args)
                    self.assertEqual(rc, 1, err)
                    self.assertIn(needle, err)
            self.assertFalse((Path(scratch) / "signoff/block-manifest.json").exists())

            (family / "bench.py").symlink_to(next((family / "runs").rglob("*.py")))
            rc, err = run(self.tmp, "--render", scratch)
            self.assertEqual(rc, 1, err)
            self.assertIn(needle, err)
            self.assertFalse((Path(scratch) / "signoff/block-manifest.json").exists())

    def test_item9_inputs_must_resolve_inside_checkout(self):
        for rel in ("layout/bin/_hashing.py", "design/pdk.json", "REPRODUCE.md",
                    "sim/pex-sampler-core/testbench", "signoff/block-manifest.json",
                    "sim/tests/records"):
            with self.subTest(path=rel), tempfile.TemporaryDirectory() as scratch:
                path = self.tmp / rel
                if rel == "sim/tests/records":
                    # Only the records check visits this excluded inventory subtree.
                    path.mkdir(parents=True)
                target = Path(scratch) / "input"
                path.rename(target)
                try:
                    path.symlink_to(target)
                    out = Path(scratch) / "out"
                    for args in (("--check", "9"), ("--render", str(out))):
                        rc, err = run(self.tmp, *args)
                        self.assertEqual(rc, 1, err)
                        self.assertIn("outside the checkout", err)
                        self.assertIn(rel, err)
                    self.assertFalse((out / "signoff/block-manifest.json").exists())
                finally:
                    path.unlink()
                    target.rename(path)

    def test_item9_rejects_linked_testbench_directory(self):
        rel = "sim/pex-sampler-core/testbench"
        bench = self.tmp / rel
        shared = bench.rename(self.tmp / "shared-testbench")
        bench.symlink_to(shared, target_is_directory=True)
        self.assertTrue((bench / "tb_sampler_core_body.spice").is_file())

        with tempfile.TemporaryDirectory() as scratch:
            for args in (("--render", scratch), ("--check", "9")):
                with self.subTest(mode=args[0]):
                    rc, err = run(self.tmp, *args)
                    self.assertEqual(rc, 1, err)
                    self.assertIn(f"selected directory is a symlink: {rel}", err)
            self.assertFalse((Path(scratch) / "signoff/block-manifest.json").exists())

    def test_item9_accepts_file_link_to_checkout_data(self):
        path = self.tmp / "REPRODUCE.md"
        target = path.rename(self.tmp / "instructions.md")
        path.symlink_to(target.name)
        with tempfile.TemporaryDirectory() as scratch:
            rc, err = run(self.tmp, "--render", scratch)
            self.assertEqual(rc, 0, err)
            self.assertEqual((Path(scratch) / attest.ITEM9_INVENTORY).read_bytes(),
                             attest.build(self.tmp, "9")[attest.ITEM9_INVENTORY].encode("utf-8"))

    def test_each_inventory_pins_the_helper_import_closure_of_its_members(self):
        for key in attest.ROWS:
            with self.subTest(key=key):
                pinned = set(pinned_paths(key))
                closure = helper_closure(REPO, {p for p in pinned if p.endswith(".py")})
                self.assertEqual(closure - pinned, set(), key)

    def test_negative_control_edited_inventoried_file_is_stale(self):
        for rel, key in (("digital/rtl/trng_digital.v", "1.digital"),
                         ("layout/sampler_core/sampler_core.gds", "2.analog"),
                         ("layout/bin/_klt_common.py", "2.analog"),
                         ("layout/bin/compose_cell_lib.py", "2.analog"),
                         ("layout/bin/_hashing.py", "2.digital"),
                         ("layout/bin/_klt_common.py", "2.digital")):
            with self.subTest(rel=rel):
                p = self.tmp / rel
                orig = p.read_bytes()
                p.write_bytes(orig + b"\n")
                rc, err = run(self.tmp, "--check", key)
                p.write_bytes(orig)
                self.assertEqual(rc, 1)
                self.assertIn("STALE", err)

    def test_stale_rtl_flips_digital_envelope_to_fail_on_write(self):
        (self.tmp / "digital/rtl/trng_digital.v").write_bytes(
            (self.tmp / "digital/rtl/trng_digital.v").read_bytes() + b"\n")
        run(self.tmp, "--write", "1.digital")
        env = json.loads((self.tmp / "signoff/attest/1.digital.json").read_text())
        self.assertEqual(env["status"], "fail")
        rtl = attest.sha256_file(self.tmp / "digital/rtl/trng_digital.v")
        failures = [f for f in env["failures"] if f.startswith("P&R reference mapping ")]
        self.assertEqual(len(failures), 2)
        self.assertTrue(all(rtl in f for f in failures))

    def test_vanished_input_is_not_a_silent_shrink(self):
        (self.tmp / "digital/flow/place-and-route/tool-pins.json").unlink()
        files = attest.build(self.tmp, "1.digital")
        env = json.loads(files["signoff/attest/1.digital.json"])
        self.assertEqual(env["status"], "fail")
        self.assertTrue(any("matched no file" in f for f in env["failures"]))

    def test_digital_gds_missing_pin_and_mismatched_pin(self):
        manifest = self.read_manifest()
        manifest["evidence"].pop("3.digital", None)
        self.write_manifest(manifest)
        self.assertIn("manifest has no 3.digital GDS content_hash pin",
                      attest.check_2_digital(self.tmp, []))
        manifest["evidence"]["3.digital"] = {"content_hash": "sha256:" + "0" * 64}
        self.write_manifest(manifest)
        self.assertIn("GDS sha256 != the content_hash the manifest pins for 3.digital",
                      attest.check_2_digital(self.tmp, []))

    def test_manifest_pin_drift_is_stale(self):
        m = self.read_manifest()
        m["evidence"]["10"]["content_hash"] = "sha256:" + "0" * 64
        self.write_manifest(m)
        rc, err = run(self.tmp, "--check", "10")
        self.assertEqual(rc, 1)
        self.assertIn("block-manifest.json", err)

    def test_analog_item_1_is_not_self_attested(self):
        self.assertNotIn("1.analog", attest.ROWS)


@unittest.skipUnless(shutil.which("klt"), "artifact replay uses the klt grader installed by signoff-check")
class ArtifactReplay(unittest.TestCase):
    def test_regrade_after_download_uses_archived_inventory(self):
        with tempfile.TemporaryDirectory() as tmp:
            scratch = Path(tmp) / "runner"
            rc, err = run(REPO, "--render", str(scratch))
            self.assertEqual(rc, 0, err)
            rendered = scratch / "signoff"
            grade = subprocess.run(
                ["klt", "signoff", "--manifest", str(rendered / "block-manifest.json"),
                 "--tiers-doc", "signoff/design-evidence-tiers.md", "--format", "json"],
                cwd=REPO, capture_output=True, check=False,
            )
            self.assertIn(grade.returncode, (0, 3), grade.stderr)
            (rendered / "t1-report.json").write_bytes(grade.stdout)
            archived = json.loads(grade.stdout)

            # The CI artifact contains the contents of signoff/ at its root.
            bundle = rendered.rename(Path(tmp) / "downloaded artifact")
            scratch.rmdir()
            inventory = bundle / "attest/9.inventory.json"
            pin = attest.sha256_file(inventory)
            self.assertEqual(attest.verify_report_item9(archived, pin), [])

            def replay(out):
                return subprocess.run(
                    ["bash", "signoff/regrade-artifact.sh", str(bundle), str(out)],
                    cwd=REPO, capture_output=True, text=True, check=False,
                )

            out = Path(tmp) / "regraded report"
            result = replay(out)
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads((out / "t1-report.json").read_bytes())
            self.assertEqual(attest.verify_report_item9(report, pin), [])
            self.assertEqual(report["t1_met_count"], archived["t1_met_count"])
            self.assertEqual((bundle / "t1-report.json").read_bytes(), grade.stdout)

            # Changing only the archived bytes must invalidate both citations.
            inventory.write_bytes(inventory.read_bytes() + b"\n")
            result = replay(Path(tmp) / "damaged")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("report item 9 analog", result.stderr)
            self.assertIn("report item 9 digital", result.stderr)


class WorkflowWiring(unittest.TestCase):
    """ci.yml's signoff-check job grades the tree under review, item 9 included,
    and writes nothing: neither to the checkout nor to the repository."""

    @classmethod
    def setUpClass(cls):
        cls.text = (REPO / ".github/workflows/ci.yml").read_text()
        head, sep, rest = cls.text.partition("\n  signoff-check:\n")
        assert sep, "ci.yml has no signoff-check job"
        cls.job, _, _ = rest.partition("\n  characterization-report-check:\n")
        cls.triggers, sep, _ = head.partition("\njobs:\n")
        assert sep, "ci.yml has no jobs: block"

    def test_ci_runs_on_merge_queue_candidates_with_read_only_permissions(self):
        for event in ("pull_request:", "push:", "merge_group:"):
            self.assertIn(f"\n  {event}", self.triggers)
        self.assertIn("\npermissions:\n  contents: read\n", self.triggers)
        self.assertNotIn("contents: write", self.text)
        self.assertNotIn("permissions:", self.job)

    def test_job_generates_item9_and_gates_the_report_on_every_event(self):
        steps = (
            "run: python3 signoff/attest.py --check\n",
            'signoff/attest.py --render "$scratch"',
            'klt signoff --manifest "$scratch/signoff/block-manifest.json"',
            'signoff/attest.py --check-report "$scratch/signoff/t1-report.json"',
            "uses: actions/upload-artifact",
        )
        offsets = [self.job.index(needle) for needle in steps]
        self.assertEqual(offsets, sorted(offsets))
        self.assertIn("if-no-files-found: error", self.job)
        # Render goes to a scratch directory, never into the checkout, and the
        # job ends by proving nothing above wrote into it.
        self.assertIn('scratch="$(mktemp -d)"', self.job)
        self.assertLess(offsets[-1], self.job.index("git status --porcelain"))
        self.assertNotIn("if: github.event_name", self.job)

    def test_job_no_longer_diffs_a_committed_report_or_writes_to_main(self):
        for absent in ("cmp signoff/t1-report.json", "git push", "checkout --ours", "--sync-main",
                       "continue-on-error", "if: always()"):
            self.assertNotIn(absent, self.job)
        self.assertNotIn("attest-main", self.text)


if __name__ == "__main__":
    unittest.main()
