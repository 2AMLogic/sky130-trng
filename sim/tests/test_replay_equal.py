#!/usr/bin/env python3
"""Unit test for the shared replay comparators (issues #519/#659, DR-0020).

    python3 sim/tests/test_replay_equal.py

``sim/bin/replay_equal.py`` is the one rule every ``sim/`` ``--check`` reducer
compares a committed record with its re-derivation through: floats to a
relative tolerance (``REPLAY_REL_TOL``, 1e-9), everything else bit-for-bit,
no absolute floor.  Until issue #830 it had no suite of its own: six domain
test files each carried a private ``ReplayTolerance`` copy of the same float
assertions, while three of the eight consumers and a repo-wide re-fork went
unguarded.  This suite pins the rule once and pins the consolidation itself:

* ``replay_equal`` -- the CPython <= 3.11 vs >= 3.12 builtin ``sum()`` split
  (naive ``+=`` vs compensated, ~1 ulp) is absorbed, a 1e-9 relative change
  is not, and zero versus any non-zero float -- down to the smallest
  subnormal -- is a difference (DR-0020, issue #547);
* ``replay_diff`` -- the same tree walk returning mismatch paths, plus the
  ``strict_types`` / ``nan_equal`` presets a wrapper may pass;
* all eight consumers bind the shared function object, and no ``sim/`` module
  outside ``sim/bin/replay_equal.py`` declares the tolerance, calls
  ``isclose``, or defines a private comparator -- with negative controls
  proving each detector fires and that prose is not code.

Standard library only.  No simulator, no PDK, no file written anywhere.
"""
from __future__ import annotations

import ast
import math
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "sim" / "bin"))
from loadmod import load_module  # noqa: E402
import replay_equal as RE  # noqa: E402

#: Operands on which the naive `+=` and the compensated `math.fsum` reductions
#: of the same list differ -- the two sides of the CPython 3.11 / 3.12 builtin
#: `sum()` split, whatever interpreter runs this test.
XS = [0.0001234567890123, -0.00009876543210987, 0.000045678901234, -0.000012345678901] * 7
NAN = float("nan")
TINY = (5e-324, 1e-20, -1e-300)


def sum_split():
    """The naive and the compensated sum of XS, asserted apart."""
    s_naive = 0.0
    for x in XS:
        s_naive += x
    s_fsum = math.fsum(XS)
    assert s_naive != s_fsum
    return s_naive, s_fsum


class ReplayEqual(unittest.TestCase):
    """Floats to `rel` relative, no absolute floor; every other leaf exact."""

    def test_cpython_sum_split_absorbed_and_real_changes_still_bite(self):
        s_naive, s_fsum = sum_split()
        self.assertTrue(RE.replay_equal(s_naive, s_fsum))
        self.assertTrue(RE.replay_equal(s_fsum, s_naive))
        self.assertFalse(RE.replay_equal(s_fsum, s_fsum * (1 + 1e-6)))
        self.assertTrue(RE.replay_equal(s_fsum, s_fsum * (1 + 1e-12)))
        self.assertTrue(RE.replay_equal(s_fsum, s_fsum * (1 + 1e-6), rel=1e-3))

    def test_relative_boundary_sits_at_the_dr0020_gate(self):
        self.assertEqual(RE.REPLAY_REL_TOL, 1e-9)
        v = 0.12345678901234568
        self.assertTrue(RE.replay_equal(v, v * (1 + 5e-10)))
        self.assertFalse(RE.replay_equal(v, v * (1 + 5e-9)))

    def test_zero_versus_tiny_is_a_difference_no_absolute_floor(self):
        for tiny in TINY:
            with self.subTest(tiny=tiny):
                self.assertFalse(RE.replay_equal(0.0, tiny))
                self.assertFalse(RE.replay_equal(tiny, 0.0))
        self.assertTrue(RE.replay_equal(0.0, -0.0))

    def test_int_and_float_pair_by_value_but_never_bool(self):
        self.assertTrue(RE.replay_equal(0.0, 0))
        self.assertTrue(RE.replay_equal(1, 1.0))
        self.assertFalse(RE.replay_equal(1.0, 2))
        self.assertFalse(RE.replay_equal(False, 0.0))
        self.assertFalse(RE.replay_equal(0.0, False))
        self.assertFalse(RE.replay_equal(0.0, None))
        self.assertFalse(RE.replay_equal(NAN, NAN))

    def test_walks_nested_dicts_and_lists(self):
        s_naive, s_fsum = sum_split()
        row = {"sigma": s_fsum, "n": 7}
        want = {"rows": [row, {"sigma": 0.0, "n": 8}], "ok": True}
        self.assertTrue(RE.replay_equal(want, {"rows": [{"sigma": s_naive, "n": 7}, {"sigma": 0, "n": 8}], "ok": True}))
        self.assertFalse(RE.replay_equal(want, {"rows": [row], "ok": True}))
        self.assertFalse(RE.replay_equal(want, {"rows": [row, {"sigma": 0.0, "n": 8}]}))
        self.assertFalse(RE.replay_equal(want, {"rows": [row, {"sigma": 0.0, "n": 8}], "ok": False}))


class ReplayDiff(unittest.TestCase):
    """The same tree walk, returning the mismatch paths (empty == reproduces)."""

    def test_cpython_sum_split_absorbed_and_real_changes_still_bite(self):
        s_naive, s_fsum = sum_split()
        self.assertEqual(RE.replay_diff({"p": s_fsum, "xs": [1.0, 2.5]},
                                        {"p": s_naive, "xs": [1.0, 2.5]}), [])
        self.assertNotEqual(RE.replay_diff({"p": s_fsum}, {"p": s_fsum * (1 + 1e-6)}), [])
        self.assertEqual(RE.replay_diff({"p": s_fsum}, {"p": s_fsum * (1 + 1e-12)}), [])
        self.assertEqual(RE.replay_diff({"p": s_fsum}, {"p": s_fsum * (1 + 1e-6)}, rel=1e-3), [])

    def test_each_mismatch_is_named_by_its_path(self):
        self.assertEqual(RE.replay_diff({"a": {"b": [1.0, 2.0]}, "c": "PASS"},
                                        {"a": {"b": [1.0, 2.5]}, "c": "FAIL"}),
                         ["$.a.b[1]: 2.0 != 2.5", "$.c: 'PASS' != 'FAIL'"])
        self.assertEqual(RE.replay_diff([1, 2], [1, 2, 3]), ["$: length 2 != 3"])
        self.assertEqual(RE.replay_diff({"a": 1}, {"b": 1}), ["$: keys differ ['a', 'b']"])

    def test_non_float_leaves_are_exact(self):
        self.assertNotEqual(RE.replay_diff({"n": 16384}, {"n": 16385}), [])
        self.assertNotEqual(RE.replay_diff({"h": None}, {"h": 0.5}), [])
        self.assertEqual(RE.replay_diff({"n": 16384, "v": "PASS", "h": None},
                                        {"n": 16384, "v": "PASS", "h": None}), [])

    def test_zero_versus_tiny_is_a_difference_no_absolute_floor(self):
        for tiny in TINY:
            with self.subTest(tiny=tiny):
                self.assertNotEqual(RE.replay_diff({"z": 0.0}, {"z": tiny}), [])
                self.assertNotEqual(RE.replay_diff({"z": tiny}, {"z": 0.0}), [])
        self.assertEqual(RE.replay_diff({"z": 0.0}, {"z": -0.0}), [])

    def test_plain_mode_accepts_an_int_float_pair_and_no_nan(self):
        self.assertEqual(RE.replay_diff({"n": 1}, {"n": 1.0}), [])
        self.assertNotEqual(RE.replay_diff({"p": NAN}, {"p": NAN}), [])

    def test_strict_types_rejects_cross_type_pairs_everywhere(self):
        self.assertEqual(RE.replay_diff({"n": 1}, {"n": 1.0}, strict_types=True),
                         ["$.n: type int != float"])
        self.assertEqual(RE.replay_diff({"xs": [1, True]}, {"xs": [1.0, 1]}, strict_types=True),
                         ["$.xs[0]: type int != float", "$.xs[1]: type bool != int"])
        self.assertEqual(RE.replay_diff({"n": 1, "xs": [2.0]}, {"n": 1, "xs": [2.0]},
                                        strict_types=True), [])

    def test_nan_equal_accepts_a_nan_pair_and_nothing_else(self):
        self.assertEqual(RE.replay_diff({"p": NAN, "xs": [NAN]}, {"p": NAN, "xs": [NAN]},
                                        nan_equal=True), [])
        self.assertNotEqual(RE.replay_diff({"p": NAN}, {"p": 0.0}, nan_equal=True), [])
        self.assertNotEqual(RE.replay_diff({"p": NAN}, {"p": 1}, nan_equal=True), [])


class Consolidation(unittest.TestCase):
    """Every `--check` consumer uses the shared comparators; none re-forks them."""

    #: slug -> (module under sim/ that replays a committed record, the
    #: attribute it compares through, the shared function it must be).
    CONSUMERS = {
        "local-mismatch-monte-carlo": ("local-mismatch-monte-carlo/reduce.py", "_replay_equal", RE.replay_equal),
        "raw-bit-min-entropy": ("raw-bit-min-entropy/analysis/raw-bit-battery.py", "replay_equal", RE.replay_equal),
        "ro-array-idle-leakage": ("ro-array-idle-leakage/analysis/idle_leakage.py", "replay_equal", RE.replay_equal),
        "ro-array-supply-perturbation": ("ro-array-supply-perturbation/ripple.py", "_replay_equal", RE.replay_equal),
        "ro-vth-drift-sensitivity": ("ro-vth-drift-sensitivity/analysis/sensitivity.py", "_replay_equal", RE.replay_equal),
        "wake-up-transient": ("wake-up-transient/wakeup.py", "_replay_equal", RE.replay_equal),
        "xor-combining-alternatives": ("xor-combining-alternatives/reduce.py", "_replay_equal", RE.replay_equal),
        "digital-conditioned-output": ("digital-conditioned-output/analysis/conditioned-output.py", "_replay_diff", RE.replay_diff),
    }
    SHARED = "sim/bin/replay_equal.py"
    #: the one definition the scan tolerates outside the shared module: the
    #: thin `replay_diff(want, got, path)` wrapper conditioned-output.py puts
    #: its two presets through (its contract: sim/tests/test_conditioned_output.py).
    WRAPPER = "sim/digital-conditioned-output/analysis/conditioned-output.py"
    #: names only the shared module may bind, with a `def` or an assignment.
    FORKED = ("REPLAY_REL_TOL", "replay_equal", "_replay_equal", "replay_diff", "_replay_diff")

    @classmethod
    def forks(cls, source):
        """Every comparator fork `source` (Python text) declares, as sorted
        `(kind, name)` pairs: a `def` or an assignment binding a FORKED name,
        or any reference to `isclose` -- the stdlib call the shared rule is
        built on and a private re-implementation would need.  Docstrings,
        comments and string literals are not code and never match."""
        out = set()
        for n in ast.walk(ast.parse(source)):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in cls.FORKED:
                out.add(("def", n.name))
            elif isinstance(n, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                targets = n.targets if isinstance(n, ast.Assign) else [n.target]
                out |= {("assign", x.id) for t in targets for x in ast.walk(t)
                        if isinstance(x, ast.Name) and x.id in cls.FORKED}
            elif isinstance(n, (ast.Import, ast.ImportFrom)):
                out |= {("isclose", "import") for a in n.names if a.name == "isclose"}
            elif isinstance(n, ast.Attribute) and n.attr == "isclose":
                out.add(("isclose", "attribute"))
            elif isinstance(n, ast.Name) and n.id == "isclose":
                out.add(("isclose", "name"))
        return sorted(out)

    @classmethod
    def forks_outside_shared_module(cls):
        """repo-relative path -> forks, for every sim/**/*.py outside the
        shared module that declares any."""
        out = {}
        for p in sorted((REPO / "sim").rglob("*.py")):
            rel = p.relative_to(REPO).as_posix()
            if rel != cls.SHARED:
                hits = cls.forks(p.read_text(encoding="utf-8"))
                if hits:
                    out[rel] = hits
        return out

    def test_each_consumer_binds_the_shared_function(self):
        for slug, (rel, attr, shared) in self.CONSUMERS.items():
            with self.subTest(consumer=slug):
                mod = load_module(f"replay_consumer_{slug.replace('-', '_')}", REPO / "sim" / rel)
                self.assertIs(getattr(mod, attr), shared,
                              f"{rel}.{attr} is not {self.SHARED}'s {shared.__name__}")

    def test_no_sim_module_forks_the_comparators(self):
        self.assertEqual(self.forks_outside_shared_module(),
                         {self.WRAPPER: [("def", "replay_diff")]},
                         "a sim/ module declared REPLAY_REL_TOL, called isclose, or defined "
                         f"a private replay comparator; the rule lives in {self.SHARED} (DR-0020)")

    def test_the_one_allowed_definition_delegates_with_its_two_presets(self):
        rel, attr, _ = self.CONSUMERS["digital-conditioned-output"]
        mod = load_module("replay_consumer_wrapper", REPO / "sim" / rel)
        self.assertIs(mod._replay_diff, RE.replay_diff)
        self.assertIsNot(mod.replay_diff, RE.replay_diff)
        for want, got in ({"n": 1}, {"n": 1.0}), ({"p": NAN}, {"p": NAN}), ({"p": NAN}, {"p": 0.0}), \
                         ({"xs": [0.5]}, {"xs": [0.5 * (1 + 1e-6)]}):
            with self.subTest(want=want, got=got):
                self.assertEqual(mod.replay_diff(want, got),
                                 RE.replay_diff(want, got, strict_types=True, nan_equal=True))

    def test_the_shared_module_is_where_the_rule_is_declared(self):
        self.assertEqual(self.forks((REPO / self.SHARED).read_text(encoding="utf-8")),
                         [("assign", "REPLAY_REL_TOL"), ("def", "replay_diff"),
                          ("def", "replay_equal"), ("isclose", "attribute")])

    def test_each_detector_fires_on_a_fork(self):
        """Negative control: every fork shape the scan refuses must be seen."""
        for src, hit in (
            ("REPLAY_REL_TOL = 1e-9\n", ("assign", "REPLAY_REL_TOL")),
            ("REPLAY_REL_TOL: float = 1e-9\n", ("assign", "REPLAY_REL_TOL")),
            ("REPLAY_REL_TOL, X = 1e-9, 1\n", ("assign", "REPLAY_REL_TOL")),
            ("import math\nmath.isclose(a, b)\n", ("isclose", "attribute")),
            ("from math import isclose as near\n", ("isclose", "import")),
            ("from math import isclose\nisclose(a, b)\n", ("isclose", "name")),
            ("def replay_equal(a, b):\n    return a == b\n", ("def", "replay_equal")),
            ("def _replay_equal(a, b):\n    return True\n", ("def", "_replay_equal")),
            ("def _replay_diff(w, g):\n    return []\n", ("def", "_replay_diff")),
            ("class R:\n    def replay_diff(self, w, g):\n        return []\n", ("def", "replay_diff")),
            ("replay_equal = lambda a, b: True\n", ("assign", "replay_equal")),
        ):
            with self.subTest(source=src.strip().splitlines()[0]):
                self.assertIn(hit, self.forks(src))

    def test_prose_naming_the_rule_is_not_a_fork(self):
        """Docstrings, comments and string literals may still name the rule --
        and the domain suites and the negative controls above do."""
        self.assertEqual(self.forks(
            '"""The gate is math.isclose(a, b, rel_tol=REPLAY_REL_TOL); see S._replay_equal."""\n'
            "# def _replay_equal(a, b): would be a fork, as would REPLAY_REL_TOL = 1e-9\n"
            "PROBE = 'REPLAY_REL_TOL = 1e-9\\n'\n"
            "assert S._replay_equal(0.0, 0) and m.replay_diff(w, g)   # uses, never defines\n"), [])


if __name__ == "__main__":
    unittest.main()
