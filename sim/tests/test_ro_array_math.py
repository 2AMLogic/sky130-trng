#!/usr/bin/env python3
"""Fast checks for sim/bin/ro_array_math.py -- the shared, stdlib-only library of
RO-array sizing laws, combining-bandwidth interpolation, the combining-array
derivation and their committed-record loaders -- and for the three campaign CLIs
that re-export it and the two reductions that import it (issue #849).

    python3 sim/tests/test_ro_array_math.py

No simulator and no PDK: hand-computed known answers on synthetic measurements
and the COMMITTED records only.
"""
from __future__ import annotations

import ast
import glob
import json
import math
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "sim" / "bin"))
from loadmod import load_module  # noqa: E402
import ro_array_math as ram  # noqa: E402

SIZING_CLI = "sim/ro-array-sizing/analysis/array-sizing.py"
OP_CLI = "sim/ro-array-operating-point/analysis/operating-point.py"
COMB_CLI = "sim/raw-bit-volume-campaign/derive-combining.py"
XOR_ALT = "sim/xor-combining-alternatives"
as_cli = load_module("t_array_sizing", REPO_ROOT / SIZING_CLI)
op_cli = load_module("t_operating_point", REPO_ROOT / OP_CLI)
dc_cli = load_module("t_derive_combining", REPO_ROOT / COMB_CLI)
rd = load_module("t_xor_alt_reduce", REPO_ROOT / XOR_ALT / "reduce.py")

COMBINING_RECORD = "sim/ro-array-core-combining/records/20260825-094718-53f1f7a.json"


def synth_raw(vdd=1.8):
    """Raw combining-deck measurements with hand-computable derived figures:
    periods 10/20/30/40 ns, 48 edges in 1 us on xo and on t1, ring current 4 uA,
    block current 2 uA."""
    r = {}
    for i, ns in enumerate((10.0, 20.0, 30.0, 40.0), 1):
        r[f"t{i}a"], r[f"t{i}b"] = 0.0, 10 * ns * 1e-9
    r.update({"vxo_max": 1.6, "vxo_min": 0.2, "vxo_avg": 0.9 * vdd / 1.8, "vt1_avg": 0.45,
              "txo_a": 0.0, "txo_b": 1e-6, "tt1a": 0.0, "tt1b": 1e-6,
              "i1": -1e-6, "i2": -1e-6, "i3": -1e-6, "i4": -1e-6, "ib": -2e-6})
    return r


def synth_alt_raw(vdd=1.8):
    """A complete xor-alternatives unit (every PW_NAMES + ARR_NAMES measurement):
    swing 1.0 down to 140 ps then 0.8, so w_90 = 120 ps; the combining figures of
    synth_raw; positive switched capacitances."""
    r = dict(synth_raw(vdd))
    for i, w in enumerate(ram.WIDTHS_DESC, 1):
        r[f"vx{i}"], r[f"vn{i}"] = (1.0 if w >= 140 else 0.8) * vdd, 0.0
    r.update(qa=-vdd * 3e-15, qb=-vdd * 4e-15, qs=-vdd * 5e-15)
    return r


class SizingLawTests(unittest.TestCase):
    def test_spec_constants_are_the_moved_values(self):
        self.assertEqual(ram.T_S_TARGET, 1.0e-6)
        self.assertEqual(ram.H0_TARGET, 0.5)
        self.assertEqual(ram.MARGIN_M, 1.5)
        self.assertEqual(ram.BAUDET_A, 4.0 / (math.pi**2 * math.log(2.0)))
        self.assertEqual(ram.BAUDET_B, 4.0 * math.pi**2)

    def test_baudet_bound_inverts_and_saturates(self):
        for q in (0.001, 0.003, 0.01, 0.03, 0.05):
            self.assertAlmostEqual(ram.q_for_h(ram.h_from_q(q)) / q, 1.0, places=12)
        # the shape the sizing report quotes: H -> 1 - 4/(pi^2 ln 2) as Q -> 0, so a badly
        # undersized array does not read as H = 0; and H is monotone in Q up to 1
        self.assertEqual(ram.h_from_q(0.0), 1.0 - ram.BAUDET_A)
        self.assertLess(ram.h_from_q(0.0), 0.5)
        self.assertEqual(ram.h_from_q(1.0), 1.0)
        hs = [ram.h_from_q(q) for q in (0.0, 0.01, 0.02, 0.03, 0.05)]
        self.assertEqual(hs, sorted(hs))
        self.assertAlmostEqual(ram.h_from_q(ram.q_for_h(0.5)), 0.5, places=12)

    def test_q_h0_is_the_committed_sizing_record_figure(self):
        rec = ram.load_sizing()
        self.assertIsNotNone(rec)
        self.assertAlmostEqual(ram.q_for_h(ram.H0_TARGET) / rec["q_h0"], 1.0, places=12)
        self.assertAlmostEqual(ram.MARGIN_M * ram.q_for_h(ram.H0_TARGET) / rec["q_required"], 1.0, places=12)

    def test_q_ring_scaling_laws(self):
        q = ram.q_ring(3e-12, 2.4e-9, 1e-6)
        self.assertAlmostEqual(q / (9e-24 * 1e-6 / (2.4e-9) ** 3), 1.0, places=12)
        self.assertEqual(ram.q_ring(3e-12, 2.4e-9, 2e-6), 2 * q)            # linear in T_s
        self.assertEqual(ram.q_ring(6e-12, 2.4e-9, 1e-6), 4 * q)            # sigma_1^2
        self.assertEqual(ram.q_ring(3e-12, 4.8e-9, 1e-6), q / 8)            # T_0^-3

    def test_deflate_is_quadrature_with_a_zero_clamp(self):
        self.assertEqual(ram.deflate(5e-12, None), 5e-12)
        self.assertEqual(ram.deflate(5e-12, 0.0), 5e-12)
        self.assertAlmostEqual(ram.deflate(5e-12, 3e-12) / 4e-12, 1.0, places=12)   # sqrt(25 - 16)
        self.assertEqual(ram.deflate(2e-12, 3e-12), 0.0)                    # floor above the estimate: clamp, never negative

    def test_sized_n_rescales_q_to_the_asked_t_s(self):
        q = 0.01
        q_h0 = ram.q_for_h(0.5)
        n1 = ram.sized_n(q, ram.T_S_TARGET, 0.5, 1.5)
        self.assertEqual(n1, math.ceil(1.5 * q_h0 / q))
        # Q is linear in T_s: twice the sample period halves the Q per ring, and so the requirement
        n2 = ram.sized_n(q, 2 * ram.T_S_TARGET, 0.5, 1.5)
        self.assertEqual(n2, math.ceil(1.5 * q_h0 / (2 * q)))
        self.assertEqual(n2, math.ceil(n1 / 2))
        self.assertEqual(ram.sized_n(q, ram.T_S_TARGET, 0.5, 1.0), math.ceil(q_h0 / q))   # the bare-H0 size
        self.assertEqual(ram.sized_n(1e3, ram.T_S_TARGET, 0.5, 1.5), 1)    # never zero rings


class InterpolationTests(unittest.TestCase):
    def test_widths_keys_and_bar(self):
        self.assertEqual(ram.WIDTHS_DESC, sorted(ram.WIDTHS_DESC, reverse=True))
        self.assertEqual(ram.SWING_KEY, {500: "swing_w500", 300: "swing_w300", 200: "swing_w200", 140: "swing_w140",
                                          100: "swing_w100", 70: "swing_w070", 50: "swing_w050", 35: "swing_w035",
                                          25: "swing_w025"})
        self.assertEqual(ram.W90_BAR, 0.90)
        # the keys are the combining deck's own `let` names, over its vx/vn pairs in swept order
        deck = (REPO_ROOT / "sim/xor-combining-bandwidth/testbench/tb_xor2_pulse_width.spice").read_text()
        lets = re.findall(r"(?m)^let (swing_w\d+) = \(vx(\d+) - vn\d+\) / @@VDD@@", deck)
        self.assertEqual([(name, int(i)) for name, i in lets],
                         [(ram.SWING_KEY[w], i) for i, w in enumerate(ram.WIDTHS_DESC, 1)])

    def test_w90_interpolation_matches_committed_rule(self):
        m = {ram.SWING_KEY[w]: s for w, s in zip(ram.WIDTHS_DESC, [1.06, 1.05, 0.94, 0.68, 0.48, 0.38, 0.13, 0.13, 0.1])}
        # between 200 ps (0.94) and 140 ps (0.68): 0.90 is (0.94-0.90)/(0.94-0.68) of the way down
        want = 200 + (0.94 - 0.90) / (0.94 - 0.68) * (140 - 200)
        self.assertAlmostEqual(ram.interpolate_w90(m), want, 9)
        # the same rule on a curve crossing one step earlier
        m2 = {ram.SWING_KEY[w]: s for w, s in zip(ram.WIDTHS_DESC, [1.0, 0.95, 0.92, 0.6, 0.4, 0.3, 0.2, 0.1, 0.05])}
        self.assertAlmostEqual(ram.interpolate_w90(m2), 200 + (0.92 - 0.90) / (0.92 - 0.6) * (140 - 200), 9)

    def test_crossing_exactly_on_a_swept_width_returns_that_width(self):
        s = [1.0, 1.0, 1.0, 0.90, 0.5, 0.3, 0.2, 0.1, 0.05]
        self.assertEqual(ram.interpolate_w90({ram.SWING_KEY[w]: v for w, v in zip(ram.WIDTHS_DESC, s)}), 140)
        s = [1.0, 1.0, 1.0, 0.90, 0.90, 0.3, 0.2, 0.1, 0.05]
        self.assertEqual(ram.interpolate_w90({ram.SWING_KEY[w]: v for w, v in zip(ram.WIDTHS_DESC, s)}), 100)   # the last width still at the bar

    def test_never_crossing_is_none(self):
        for s in (1.0, 0.5, 0.9):
            self.assertIsNone(ram.interpolate_w90({ram.SWING_KEY[w]: s for w in ram.WIDTHS_DESC}), s)


class CombiningDerivationTests(unittest.TestCase):
    def test_derive_known_values(self):
        m = synth_raw()
        before = dict(m)
        d = ram.derive_combining(m, 1.8)
        self.assertEqual(m, before)                                       # the raw dict is not mutated
        for got, want in zip([d[f"tr{i}"] for i in (1, 2, 3, 4)], (1e-8, 2e-8, 3e-8, 4e-8)):
            self.assertAlmostEqual(got / want, 1.0, places=12)
        self.assertAlmostEqual(d["f_ideal"] / (1e8 + 5e7 + 1e8 / 3 + 2.5e7), 1.0, places=12)
        self.assertAlmostEqual(d["f_ideal2"] / 1.5e8, 1.0, places=12)
        self.assertEqual(d["f_xo"], 4.8e7)
        self.assertEqual(d["f_t1"], 4.8e7)
        self.assertEqual(d["edge_retention"], d["f_xo"] / d["f_ideal"])
        self.assertEqual(d["retention_n4"], d["edge_retention"])
        self.assertAlmostEqual(d["retention_n2"] / 0.32, 1.0, places=12)
        self.assertAlmostEqual(d["skew_span"] / 0.25, 1.0, places=12)
        self.assertAlmostEqual(d["swing_frac_xo"] / (1.4 / 1.8), 1.0, places=12)
        self.assertEqual(d["bias_xo"], 0.5)
        self.assertEqual(d["bias_t1"], 0.25)
        self.assertAlmostEqual(d["i_rings"] / 4e-6, 1.0, places=12)
        self.assertAlmostEqual(d["i_block"] / 2e-6, 1.0, places=12)
        self.assertEqual(d["i_array_total"], d["i_rings"] + d["i_block"])
        self.assertEqual(d["p_array_total"], d["i_array_total"] * 1.8)
        # every raw measurement is carried through
        for k, v in before.items():
            self.assertEqual(d[k], v, k)

    def test_derive_reproduces_committed_record_figures(self):
        rec = json.loads((REPO_ROOT / COMBINING_RECORD).read_text())
        for c in rec["corners"]:
            raw = {k: v for k, v in c["measurements"].items() if k[:2] in ("t1", "t2", "t3", "t4", "tx", "tt") and k[-1] in "ab"}
            raw.update(vxo_max=0, vxo_min=0, vxo_avg=0, vt1_avg=0, i1=0, i2=0, i3=0, i4=0, ib=0)
            d = ram.derive_combining(raw, rec["pvt"]["vdd_v"])
            for k in ("tr1", "tr4", "edge_retention", "retention_n2", "skew_span", "f_ideal"):
                self.assertAlmostEqual(d[k] / c["measurements"][k], 1.0, places=5, msg=k)

    def test_derive_fails_loudly_on_a_missing_measurement(self):
        with self.assertRaises(KeyError):
            ram.derive_combining({"t1a": 1.0}, 1.8)
        m = synth_raw()
        del m["ib"]
        with self.assertRaises(KeyError):
            ram.derive_combining(m, 1.8)

    def test_derive_does_not_guard_a_zero_period_itself(self):
        """A zero span is a ZeroDivisionError here, not a diagnosed failure: a consumer with a
        fail-closed contract must check the periods before dividing, which is exactly the
        pre-division guard xor-combining-alternatives/reduce.py keeps."""
        m = synth_raw()
        m["t2b"] = m["t2a"]
        with self.assertRaises(ZeroDivisionError):
            ram.derive_combining(m, 1.8)


class LoaderTests(unittest.TestCase):
    def test_default_record_dirs_are_the_committed_ones(self):
        self.assertEqual(ram.REPO_ROOT, REPO_ROOT)
        for d in (ram.CONV_RECORDS, ram.XOR_RECORDS, ram.RING5_RECORDS, ram.SIZING_RECORDS):
            self.assertTrue(d.is_dir(), d)
            self.assertEqual(d.relative_to(REPO_ROOT).parts[0], "sim")

    def test_load_convergence_reads_the_committed_sweep(self):
        rows, floors = ram.load_convergence()
        self.assertTrue(rows and floors)
        for r in rows:
            self.assertTrue({"record_id", "tmax", "noise_amp", "t_0", "sigma_1", "sigma_2", "sigma_4", "sigma_8",
                             "swing_frac", "is_floor"} <= set(r))
        # every floor row's tmax has a floor entry, and the floor IS that row's sigma_1
        for r in rows:
            if r["is_floor"]:
                self.assertEqual(floors[r["tmax"]], r["sigma_1"])
        self.assertEqual(set(floors), {r["tmax"] for r in rows if r["is_floor"]})
        # sorted: measured rows before the floor rows, each by numeric timestep
        keys = [(r["is_floor"], float(r["tmax"].rstrip("p"))) for r in rows]
        self.assertEqual(keys, sorted(keys))
        self.assertGreater(min(r["sigma_1"] for r in rows if not r["is_floor"]), 0)

    def test_committed_points_cover_the_grid_both_testbenches_share(self):
        xo, r5, sizing = ram.load_xor_points(), ram.load_ring5_points(), ram.load_sizing()
        self.assertEqual(len(xo), 9)
        self.assertEqual(set(xo), set(r5) & set(xo))
        self.assertTrue(set(xo) & set(r5))
        for k, v in xo.items():
            self.assertEqual(len(k), 3)
            self.assertTrue(v["record_id"])
            self.assertTrue(v["w90_s"] is None or v["w90_s"] > 0)
        for k, v in r5.items():
            self.assertGreater(v["t0_loaded_s"], 0)
            self.assertTrue(v["record_id"])
        latest = sorted(Path(p).stem for p in glob.glob(str(ram.SIZING_RECORDS / "*.json")))[-1]
        self.assertEqual(sizing["record_id"], latest)

    def test_loaders_take_an_explicit_records_dir(self):
        with tempfile.TemporaryDirectory() as td:
            empty = Path(td)
            self.assertEqual(ram.load_convergence(records_dir=empty), ([], {}))
            self.assertEqual(ram.load_xor_points(records_dir=empty), {})
            self.assertEqual(ram.load_ring5_points(records_dir=empty), {})
            self.assertIsNone(ram.load_sizing(records_dir=empty))
            missing = empty / "nope"
            self.assertEqual(ram.load_convergence(records_dir=missing), ([], {}))
            self.assertEqual(ram.load_xor_points(records_dir=str(missing)), {})
            self.assertEqual(ram.load_ring5_points(records_dir=missing), {})
            self.assertIsNone(ram.load_sizing(records_dir=missing))
        # an explicit dir with a sizing record returns that record, not the committed latest one
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "20990101-000000-synth.json").write_text(json.dumps({"record_id": "20990101-000000-synth"}))
            self.assertEqual(ram.load_sizing(records_dir=td)["record_id"], "20990101-000000-synth")


class SharedLibrarySeam(unittest.TestCase):
    """Issue #849: the sizing laws, the w_90 rule, the combining-array formulas and
    their loaders live in `sim/bin/ro_array_math.py`; the three CLIs re-export
    them and no campaign executes those CLIs by path for them."""

    LIBRARY = "sim/bin/ro_array_math.py"
    #: every library symbol array-sizing.py binds for its own use; the other
    #: moved symbols are not re-exported, since nothing reads them through the CLI (#884)
    SIZING_MOVED = ("T_S_TARGET", "H0_TARGET", "MARGIN_M",
                    "h_from_q", "q_for_h", "q_ring", "deflate", "sized_n", "load_convergence")
    #: every library symbol operating-point.py binds for its own use; the other
    #: moved symbols are not re-exported, since nothing reads them through the CLI (#884)
    OP_MOVED = ("load_xor_points", "load_ring5_points", "load_sizing")
    #: the reductions that used to execute the CLIs by path for these symbols
    CALLERS = (
        "sim/ro-vth-drift-sensitivity/analysis/sensitivity.py",
        "sim/xor-combining-alternatives/reduce.py",
    )
    BY_PATH = re.compile(r"load_module\(\s*['\"](?:array_sizing|operating_point|derive_combining)['\"]")
    #: each formula as a regex -> (the script(s) it used to be stated in, the other
    #: non-test scripts that still state it).  The supply-perturbation reduction
    #: computes the same 48-edge xo frequency as its `edge_retention_proxy`; it is
    #: outside #849's three combining consumers and is not touched here.
    RIPPLE = "sim/ro-array-supply-perturbation/ripple.py"
    FORMULAS = {
        re.escape("math.exp(-BAUDET_B"): ((SIZING_CLI,), ()),            # the Baudet bound
        re.escape("prev_s >= W90_BAR"): ((OP_CLI,), ()),                 # the w_90 crossing rule
        # the combining deck's 48-edge xo frequency: derive-combining.py spelled it on `m`,
        # xor-combining-alternatives/reduce.py inline on `raw`
        r'48 / \((?:raw|m)\["txo_b"\] - (?:raw|m)\["txo_a"\]\)': ((COMB_CLI, CALLERS[1]), (RIPPLE,)),
    }

    def test_sizing_cli_reexports_the_library(self):
        for name in self.SIZING_MOVED:
            self.assertIs(getattr(as_cli, name), getattr(ram, name), name)

    def test_operating_point_cli_reexports_the_library(self):
        for name in self.OP_MOVED:
            self.assertIs(getattr(op_cli, name), getattr(ram, name), name)

    def test_derive_combining_cli_reexports_derive(self):
        self.assertIs(dc_cli.derive, ram.derive_combining)

    @staticmethod
    def _carriers(scripts: dict, pattern: str) -> list[str]:
        return sorted(rel for rel, src in scripts.items() if re.search(pattern, src))

    def test_each_formula_is_stated_once_in_the_library(self):
        scripts = {p.relative_to(REPO_ROOT).as_posix(): p.read_text()
                   for p in sorted((REPO_ROOT / "sim").rglob("*.py"))
                   if not p.relative_to(REPO_ROOT).as_posix().startswith("sim/tests/")}
        for pattern, (former_homes, still_elsewhere) in self.FORMULAS.items():
            with self.subTest(formula=pattern, used_to_live_in=former_homes):
                self.assertEqual(self._carriers(scripts, pattern), sorted([self.LIBRARY, *still_elsewhere]))
                self.assertIn(self.LIBRARY, self._carriers(scripts, pattern))
                for was in former_homes:
                    self.assertIsNone(re.search(pattern, scripts[was]), was)

    def test_the_formula_scan_would_catch_a_re_fork(self):
        """The pre-#849 copy dropped back into a script it used to live in is a carrier
        the scan reports."""
        lib = (REPO_ROOT / self.LIBRARY).read_text()
        for pattern, (former_homes, _still_elsewhere) in self.FORMULAS.items():
            stated = "\n".join(m.group(0) for m in re.finditer(pattern, lib)) + "\n"
            self.assertTrue(stated.strip(), pattern)
            for was in former_homes:
                self.assertEqual(self._carriers({self.LIBRARY: lib, was: stated}, pattern),
                                 sorted([self.LIBRARY, was]), was)
        # the 48-edge xo frequency, in both verbatim pre-#849 spellings, is caught; the t1
        # pair (a different measurement pair) is not, so the pattern is specific
        edge_xo = next(p for p in self.FORMULAS if "txo_b" in p)
        for line in ('    d["f_xo"] = 48 / (m["txo_b"] - m["txo_a"])\n',
                     '    f_xo = 48 / (raw["txo_b"] - raw["txo_a"])\n'):
            self.assertIsNotNone(re.search(edge_xo, line), line)
        self.assertIsNone(re.search(edge_xo, '    f_t1 = 48 / (raw["tt1b"] - raw["tt1a"])\n'))

    def test_every_migrated_caller_imports_the_library(self):
        for rel in self.CALLERS:
            with self.subTest(caller=rel):
                self.assertRegex((REPO_ROOT / rel).read_text(), r"(?m)^from ro_array_math import ")

    def test_sensitivity_no_longer_touches_loadmod_at_all(self):
        src = (REPO_ROOT / self.CALLERS[0]).read_text()
        self.assertNotIn("loadmod", src)
        self.assertNotIn("load_module", src)
        probe = load_module("sensitivity_probe", REPO_ROOT / self.CALLERS[0])
        for gone in ("AS", "DC", "load_module"):
            self.assertFalse(hasattr(probe, gone), gone)

    def test_reduce_keeps_exactly_its_own_make_requests_load(self):
        src = (REPO_ROOT / self.CALLERS[1]).read_text()
        self.assertEqual(re.findall(r"load_module\(\s*['\"](\w+)['\"]", src), ["xor_alt_make_requests"])
        self.assertIn('"make-requests.py"', src)

    def test_derive_job_delegates_to_the_shared_derivation_and_guards_first(self):
        tree = ast.parse((REPO_ROOT / self.CALLERS[1]).read_text())
        fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "derive_job")
        called = {n.func.id for n in ast.walk(fn) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        self.assertIn("derive_combining", called)
        self.assertIn("interpolate_w90", called)
        # the w_90 rule and the pre-division period guard are kept: a zero or negative period is the
        # reducer's own fail-closed error, raised before derive_combining divides
        raw = synth_alt_raw()
        self.assertEqual(rd.derive_job(raw, 1.8, 5.67, "t")["w90_ps"], 120.0)
        for bad in ({"t2b": 0.0}, {"t3b": -1e-8}):
            r = dict(raw)
            r.update(bad)
            with self.assertRaises(rd.ReductionError) as cm:
                rd.derive_job(r, 1.8, 5.67, "ident")
            self.assertIn("ident: non-positive ring period", str(cm.exception))

    def test_derive_job_combining_fields_equal_the_shared_derivation_exactly(self):
        """Not within a tolerance: `derive_job`'s combining fields are the very floats
        `derive_combining` returns (scaled to this study's units), on every committed
        unit and on the synthetic fixture."""
        def check(raw, vdd, area):
            j = rd.derive_job(raw, vdd, area, "x")
            d = ram.derive_combining(raw, vdd)
            self.assertEqual(j["swing_frac_xo"], d["swing_frac_xo"])
            self.assertEqual(j["edge_retention_n4"], d["edge_retention"])
            self.assertEqual(j["edge_retention_n2"], d["retention_n2"])
            self.assertEqual(j["bias_xo"], d["bias_xo"])
            self.assertEqual(j["bias_t1"], d["bias_t1"])
            self.assertEqual(j["ring_periods_ns"], [d[f"tr{i}"] * 1e9 for i in (1, 2, 3, 4)])
            self.assertEqual(j["t0_loaded_ns"], d["tr1"] * 1e9)
            self.assertEqual(j["i_rings_ua"], d["i_rings"] * 1e6)
            self.assertEqual(j["i_xor_buf_ua"], d["i_block"] * 1e6)
            self.assertEqual(j["i_total_ua"], d["i_array_total"] * 1e6)
            self.assertEqual(j["p_total_uw"], d["p_array_total"] * 1e6)

        n = 0
        for rec in sorted(glob.glob(str(REPO_ROOT / XOR_ALT / "records" / "*.json"))):
            rid = json.load(open(rec))["record_id"]
            for _name, plan, resp in rd.read_corner_bundle(REPO_ROOT / XOR_ALT / "corners" / rid):
                for c in resp["corners"]:
                    check(rd.corner_raw(c), plan["vdd_v"], plan["xor_area_proxy_um2"])
                    n += 1
        self.assertEqual(n, rd.EXPECTED_JOBS)
        check(synth_alt_raw(), 1.8, 5.67)

    def test_library_imports_only_stdlib(self):
        tree = ast.parse((REPO_ROOT / self.LIBRARY).read_text())
        modules = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                modules.add(node.module)
        self.assertEqual(modules, {"__future__", "json", "math", "pathlib"})

    def test_library_executes_nothing_by_path(self):
        """Static complement to the import-set check above: no dynamic loading, no
        sys.path wiring, no record/evidence module by any spelling."""
        src = (REPO_ROOT / self.LIBRARY).read_text()
        for needle in ("load_module", "loadmod", "evidence_record", "importlib", "sys.path", "__import__"):
            self.assertNotIn(needle, src, needle)

    def test_library_import_scans_no_records(self):
        fresh = self._import_with_file_access_poisoned(REPO_ROOT / self.LIBRARY)
        self.assertEqual(fresh.REPO_ROOT, ram.REPO_ROOT)
        self.assertEqual(fresh.WIDTHS_DESC, ram.WIDTHS_DESC)
        self.assertEqual(fresh.derive_combining(synth_raw(), 1.8), ram.derive_combining(synth_raw(), 1.8))
        self.assertEqual(fresh.q_for_h(0.5), ram.q_for_h(0.5))

    def test_the_import_probe_would_catch_a_record_scan(self):
        with tempfile.TemporaryDirectory() as td:
            scanning = Path(td) / "scanning.py"
            scanning.write_text("from pathlib import Path\nlist(Path('records').glob('*.json'))\n")
            with self.assertRaises(AssertionError):
                self._import_with_file_access_poisoned(scanning)

    @staticmethod
    def _import_with_file_access_poisoned(path: Path):
        """A fresh import of `path` with glob / read_text / open poisoned to fail loudly."""
        why = f"import-time file access in {path.name}"
        with mock.patch.object(Path, "glob", side_effect=AssertionError(why)), \
                mock.patch.object(Path, "read_text", side_effect=AssertionError(why)), \
                mock.patch("builtins.open", side_effect=AssertionError(why)):
            return load_module(path.stem + "_import_probe", path)

    def test_no_campaign_executes_the_three_clis_by_path(self):
        for path in sorted((REPO_ROOT / "sim").rglob("*.py")):
            rel = path.relative_to(REPO_ROOT).as_posix()
            if rel.startswith("sim/tests/"):
                continue
            with self.subTest(script=rel):
                self.assertIsNone(self.BY_PATH.search(path.read_text()), rel)

    def test_the_by_path_scan_would_catch_a_re_fork(self):
        for src in ('AS = load_module("array_sizing", REPO / "sim/ro-array-sizing/analysis/array-sizing.py")\n',
                    "DC = load_module('derive_combining', REPO / 'x.py')\n",
                    'OP = load_module(\n    "operating_point", _OP)\n'):
            self.assertIsNotNone(self.BY_PATH.search(src), src)
        for src in ('MR = load_module("xor_alt_make_requests", HERE / "make-requests.py")\n',
                    "load_module('behavioral_raw_bit', REPO / 'x.py')\n"):
            self.assertIsNone(self.BY_PATH.search(src), src)


if __name__ == "__main__":
    unittest.main()
