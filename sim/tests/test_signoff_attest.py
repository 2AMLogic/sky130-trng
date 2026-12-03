#!/usr/bin/env python3
"""Test for signoff/attest.py (issue #320): the artifact-anchored generic
envelopes cited for T1 items 1, 2, 9, 10.  Stdlib only.  Fixture trees hold
only the inventoried files, so no simulator, PDK or klt is needed."""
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
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, os.path.join(REPO, "sim", "bin"))
from loadmod import load_module  # noqa: E402
attest = load_module("attest", REPO / "signoff" / "attest.py")


def run(root, *argv):
    err = io.StringIO()
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
        rc = attest.main(["--repo-root", str(root), *argv])
    return rc, err.getvalue()


def make_tree(dst):
    """Copy every inventoried file + the manifest + the committed attest dir;
    create the records/ dirs check_9 enumerates."""
    paths = {"signoff/block-manifest.json"}
    for key in attest.ROWS:
        inv = json.loads((REPO / f"signoff/attest/{key}.inventory.json").read_text())
        paths.update(m["path"] for m in inv["members"])
        paths.update([f"signoff/attest/{key}.json", f"signoff/attest/{key}.inventory.json"])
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

    def test_committed_tree_is_consistent(self):
        rc, err = run(REPO, "--check")
        self.assertEqual(rc, 0, err)

    def test_envelope_pins_inventory_and_manifest_pins_envelope(self):
        manifest = json.loads((REPO / "signoff/block-manifest.json").read_text())["evidence"]
        for key, (item, _, _) in attest.ROWS.items():
            env = json.loads((REPO / f"signoff/attest/{key}.json").read_text())
            self.assertEqual((env["kind"], env["t1_item"]), ("generic", item))
            inv_rel = env["provenance"]["input"]["path"]
            self.assertEqual(env["provenance"]["input"]["content_hash"], attest.sha256_file(REPO / inv_rel))
            self.assertEqual(manifest[key], {"file": f"signoff/attest/{key}.json",
                                             "content_hash": env["provenance"]["input"]["content_hash"]})
            inv = json.loads((REPO / inv_rel).read_text())
            for m in inv["members"]:
                self.assertEqual(attest.sha256_file(REPO / m["path"]), m["sha256"], m["path"])

    def test_fixture_tree_checks_clean(self):
        rc, err = run(self.tmp, "--check")
        self.assertEqual(rc, 0, err)

    def test_render_from_outside_checkout(self):
        # The fleet installs the producer and its helper separately. Exercise its
        # CLI against a checkout with only the new base manifest and source data.
        base_path = self.tmp / "signoff/block-manifest.json"
        base = json.loads(base_path.read_text())
        pin = base["evidence"].pop("9")["content_hash"]
        base["generated_evidence"] = {"9": {"producer": "signoff/attest.py"}}
        base_path.write_text(json.dumps(base))
        for name in ("9.json", "9.inventory.json"):
            (self.tmp / "signoff/attest" / name).unlink()
        (self.tmp / "signoff/attest.py").write_text("raise RuntimeError('checkout producer')\n")

        with tempfile.TemporaryDirectory() as scratch:

            def render(name):
                out = Path(scratch) / name
                proc = subprocess.run(
                    [
                        sys.executable,
                        "-I",
                        str(REPO / "signoff/attest.py"),
                        "--repo-root",
                        str(self.tmp),
                        "--render",
                        str(out),
                    ],
                    cwd=scratch,
                    capture_output=True,
                    text=True,
                    check=False,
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

            clean_pin, _ = render("clean")
            self.assertEqual(clean_pin, pin)
            edits = {
                "layout/bin/_hashing.py": "raise RuntimeError('checkout helper')\n",
                "sim/bin/item9_fixture.py": "# second independent input\n",
            }
            for rel, content in edits.items():
                (self.tmp / rel).write_text(content)
            edited_pin, members = render("edited")
            self.assertNotEqual(edited_pin, clean_pin)
            for rel in edits:
                self.assertIn({"path": rel, "sha256": attest.sha256_file(self.tmp / rel)}, members)
        self.assertEqual(json.loads(base_path.read_text()), base)
        self.assertFalse((self.tmp / "signoff/attest/9.json").exists())

    def test_disagreeing_pdk_pins_fail_even_after_refreshing_the_evidence(self):
        p = self.tmp / "sim/pdk.json"
        pins = json.loads(p.read_text())
        pins["open_pdks_commit"] = "0" * 40
        p.write_text(json.dumps(pins))
        self.assertEqual(run(self.tmp, "--write", "9")[0], 0)
        with tempfile.TemporaryDirectory() as scratch:
            for args in (("--check",), ("--render", scratch)):
                with self.subTest(mode=args[0]):
                    rc, err = run(self.tmp, *args)
                    self.assertEqual(rc, 1, err)
                    self.assertIn("open_pdks_commit disagrees", err)
            self.assertFalse((Path(scratch) / "signoff/block-manifest.json").exists())

    def test_empty_or_malformed_pdk_pins_fail_check_and_render(self):
        for bad in ("", "c6d73a3"):
            for rel in ("design/pdk.json", "sim/pdk.json", "layout/pdk.json"):
                p = self.tmp / rel
                pins = json.loads(p.read_text())
                pins["open_pdks_commit"] = bad
                p.write_text(json.dumps(pins))
            with self.subTest(pin=bad), tempfile.TemporaryDirectory() as scratch:
                self.assertEqual(run(self.tmp, "--write", "9")[0], 0)
                for args in (("--check",), ("--render", scratch)):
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
                             (self.tmp / attest.ITEM9_INVENTORY).read_bytes())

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

        self.assertEqual(run(self.tmp, "--write", "9")[0], 0)
        with tempfile.TemporaryDirectory() as scratch:
            for args in (("--check", "9"), ("--render", scratch)):
                with self.subTest(mode=args[0]):
                    rc, err = run(self.tmp, *args)
                    self.assertEqual(rc, 1, err)
                    self.assertIn("sim/post-layout-whole-block has records but no committed testbench", err)
            self.assertFalse((Path(scratch) / "signoff/block-manifest.json").exists())

            (family / "bench.py").symlink_to(next((family / "runs").rglob("*.py")))
            rc, err = run(self.tmp, "--render", scratch)
            self.assertEqual(rc, 1, err)
            self.assertIn("sim/post-layout-whole-block has records but no committed testbench", err)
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
                             (self.tmp / attest.ITEM9_INVENTORY).read_bytes())

    def test_each_inventory_pins_the_helper_import_closure_of_its_members(self):
        for key in attest.ROWS:
            with self.subTest(key=key):
                inv = json.loads((REPO / f"signoff/attest/{key}.inventory.json").read_text())
                pinned = {m["path"] for m in inv["members"]}
                closure = helper_closure(REPO, {p for p in pinned if p.endswith(".py")})
                self.assertEqual(closure - pinned, set(), key)

    def test_negative_control_edited_inventoried_file_is_stale(self):
        for rel, key in (("digital/rtl/trng_digital.v", "1.digital"),
                         ("layout/sampler_core/sampler_core.gds", "2.analog"),
                         ("layout/bin/_hashing.py", "9"),
                         ("layout/bin/_klt_common.py", "9"),
                         ("layout/bin/_pex_rewrite.py", "9"),
                         ("design/_pdk_search.py", "9"),
                         ("design/_test_check.py", "9"),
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
        self.assertTrue(any("synthesis stale" in f for f in env["failures"]))

    def test_vanished_input_is_not_a_silent_shrink(self):
        (self.tmp / "digital/flow/place-and-route/tool-pins.json").unlink()
        files = attest.build(self.tmp, "1.digital")
        env = json.loads(files["signoff/attest/1.digital.json"])
        self.assertEqual(env["status"], "fail")
        self.assertTrue(any("matched no file" in f for f in env["failures"]))

    def test_manifest_pin_drift_is_stale(self):
        mp = self.tmp / "signoff/block-manifest.json"
        m = json.loads(mp.read_text())
        m["evidence"]["10"]["content_hash"] = "sha256:" + "0" * 64
        mp.write_text(json.dumps(m, indent=2) + "\n")
        rc, err = run(self.tmp, "--check", "10")
        self.assertEqual(rc, 1)
        self.assertIn("block-manifest.json", err)

    def test_analog_item_1_is_not_self_attested(self):
        self.assertNotIn("1.analog", attest.ROWS)


if __name__ == "__main__":
    unittest.main()
