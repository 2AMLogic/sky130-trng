#!/usr/bin/env python3
"""Unit tests for ``analysis/first-x.py``'s census reduction (issue #836).

Standard library only -- no klt, no PDK, no ngspice::

    python3 sim/post-layout-whole-block/test_first_x_census.py

``census_from_measurements`` reduces the X probe's ``xq_<flop>_k<k>`` census
cards (the ``measurements`` of the one corner with artifacts) to the three
``census_*`` keys of the report. PR #835's first two heads shipped that
reduction with ``for k in census`` where ``for k in ks`` was meant, so
``census_first_cycle`` was a flop-name string and
``census_flops_x_at_first_cycle`` was unconditionally empty -- both valid
Python, both flowed into the JSON and the rendered report, and nothing raised
(the three probe runs behind ``records/20261130-141500-823-x-probe.md`` all
aborted at cycle 7 with an empty census, so the wrong path never met data).
``test_two_flops_first_x_at_a_known_cycle`` is the control for that form: it
fails on it.

The probe's dac_bridge levels are 0 V = 0, 1 V = 1 and 5 V = UNKNOWN, and a
card reads UNKNOWN at or above ``X_LEVEL_V`` (half of 5 V).

The last case runs ``analyse()`` over a synthetic probe directory and pins the
seam only: its three ``census_*`` keys are this function's output for the same
measurements. Nothing else about ``analyse()``, ``render()`` or the waveform
reduction is pinned here.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO / "sim" / "bin"))

from loadmod import load_module  # noqa: E402

FIRST_X_PATH = HERE / "analysis" / "first-x.py"
CENSUS_KEYS = ("census_first_cycle", "census_flops_x_at_first_cycle",
               "census_flops_ever_x")

#: the probe's levels (V): 0 and 1 are the resolved rails, 5 is UNKNOWN
ZERO_V, ONE_V, X_V = 0.0, 1.0, 5.0


def _census(flops: dict[str, set[int]], n_cycles: int) -> dict[str, float]:
    """``xq_<flop>_k<k>`` for every flop at every cycle: UNKNOWN at the
    flop's X cycles, 1 V elsewhere."""
    meas: dict[str, float] = {}
    for flop, x_at in flops.items():
        for k in range(n_cycles):
            meas[f"xq_{flop}_k{k}"] = X_V if k in x_at else ONE_V
    return meas


def _write_probe_dir(probe_dir: Path, meas: dict[str, object]) -> Path:
    """The smallest ``--set x-probe`` directory ``analyse()`` reads: a plan
    with three cycles and no waveform nets, and a report whose one corner
    carries ``meas`` and points at an empty waveform JSON."""
    probe_dir.mkdir()
    wf_path = probe_dir / "wave.json"
    wf_path.write_text(json.dumps({"variables": [], "points": []}))
    (probe_dir / "plan.json").write_text(json.dumps({
        "name": "synthetic-x-probe", "corners": {"supply_v": {"Vvdd": [1.8]}},
        "program": {"cycles": 3}, "x_probe": {"waveform_nets": []},
    }))
    (probe_dir / "report.json").write_text(json.dumps({"corners": [{
        "corner_id": "tt_27C", "status": "pass",
        "artifacts": {"waveform": str(wf_path)},
        "measurements": [{"name": n, "value": v} for n, v in meas.items()],
    }]}))
    return probe_dir


class TestCensusFromMeasurements(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.fx = load_module("first_x", FIRST_X_PATH)

    def test_two_flops_first_x_at_a_known_cycle(self) -> None:
        # both first read UNKNOWN at cycle 3 (a tie); each is X again later
        r = self.fx.census_from_measurements(
            _census({"zeta": {3, 5}, "alpha": {3, 4, 5, 6}}, 8))
        first = r["census_first_cycle"]
        self.assertIsInstance(first, int)
        self.assertNotIsInstance(first, str)
        self.assertEqual(first, 3)
        at_first = r["census_flops_x_at_first_cycle"]
        self.assertTrue(at_first)
        self.assertEqual(at_first, ["alpha", "zeta"])
        self.assertEqual(r["census_flops_ever_x"], ["alpha", "zeta"])

    def test_returns_exactly_the_three_census_keys(self) -> None:
        r = self.fx.census_from_measurements(_census({"alpha": {0}}, 1))
        self.assertEqual(tuple(sorted(r)), tuple(sorted(CENSUS_KEYS)))

    def test_empty_census_is_none_and_empty_lists(self) -> None:
        for meas in (_census({"alpha": set(), "zeta": set()}, 8), {}):
            with self.subTest(n_cards=len(meas)):
                r = self.fx.census_from_measurements(meas)
                self.assertIsNone(r["census_first_cycle"])
                self.assertEqual(r["census_flops_x_at_first_cycle"], [])
                self.assertEqual(r["census_flops_ever_x"], [])

    def test_flop_first_x_later_is_ever_x_but_not_at_the_first_cycle(self) -> None:
        r = self.fx.census_from_measurements(
            _census({"alpha": {3}, "zeta": {7, 9}}, 10))
        self.assertEqual(r["census_first_cycle"], 3)
        self.assertEqual(r["census_flops_x_at_first_cycle"], ["alpha"])
        self.assertEqual(r["census_flops_ever_x"], ["alpha", "zeta"])

    def test_one_flop_x_at_several_cycles_is_listed_once_at_its_earliest(self) -> None:
        r = self.fx.census_from_measurements(_census({"alpha": {4, 2, 7}}, 8))
        self.assertEqual(r["census_first_cycle"], 2)
        self.assertEqual(r["census_flops_x_at_first_cycle"], ["alpha"])
        self.assertEqual(r["census_flops_ever_x"], ["alpha"])

    def test_resolved_levels_and_missing_values_are_ignored(self) -> None:
        meas = _census({"alpha": {3}}, 4)
        meas["xq_alpha_k0"] = ZERO_V
        meas["xq_zeta_k3"] = None   # the card did not resolve
        meas["xq_eta_k3"] = ONE_V
        r = self.fx.census_from_measurements(meas)
        self.assertEqual(r["census_first_cycle"], 3)
        self.assertEqual(r["census_flops_x_at_first_cycle"], ["alpha"])
        self.assertEqual(r["census_flops_ever_x"], ["alpha"])

    def test_unknown_is_at_or_above_x_level(self) -> None:
        lv = self.fx.X_LEVEL_V
        r = self.fx.census_from_measurements(
            {"xq_alpha_k0": lv, "xq_zeta_k0": lv - 1e-9})
        self.assertEqual(r["census_first_cycle"], 0)
        self.assertEqual(r["census_flops_x_at_first_cycle"], ["alpha"])
        self.assertEqual(r["census_flops_ever_x"], ["alpha"])

    def test_only_census_cards_are_read(self) -> None:
        meas = _census({"alpha": {3}}, 4)
        meas.update({"t_x_dn_raw_bit": 1.0, "xp_dn_raw_bit": X_V,
                     "xq_alpha": X_V, "out_valid_k3": X_V})
        r = self.fx.census_from_measurements(meas)
        self.assertEqual(r["census_first_cycle"], 3)
        self.assertEqual(r["census_flops_x_at_first_cycle"], ["alpha"])
        self.assertEqual(r["census_flops_ever_x"], ["alpha"])

    def test_flop_name_may_itself_contain_k(self) -> None:
        # the cycle is the LAST ``_k``: rsplit, not split
        r = self.fx.census_from_measurements(
            {"xq_sync_k_reg_k7": X_V, "xq_sync_k_reg_k2": X_V})
        self.assertEqual(r["census_first_cycle"], 2)
        self.assertEqual(r["census_flops_x_at_first_cycle"], ["sync_k_reg"])
        self.assertEqual(r["census_flops_ever_x"], ["sync_k_reg"])

    def test_reads_no_file(self) -> None:
        why = "census_from_measurements must not touch the filesystem"
        with (
            mock.patch("builtins.open", side_effect=AssertionError(why)),
            mock.patch.object(Path, "open", side_effect=AssertionError(why)),
        ):
            r = self.fx.census_from_measurements(_census({"alpha": {1}}, 3))
        self.assertEqual(r["census_first_cycle"], 1)


class TestAnalyseSeam(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.fx = load_module("first_x_seam", FIRST_X_PATH)

    def test_analyse_census_keys_are_the_functions_output(self) -> None:
        meas = _census({"zeta": {1, 2}, "alpha": {1}, "eta": set()}, 3)
        with tempfile.TemporaryDirectory() as td:
            out = self.fx.analyse(_write_probe_dir(Path(td) / "probe", meas))
        self.assertEqual({k: out[k] for k in CENSUS_KEYS},
                         self.fx.census_from_measurements(meas))
        self.assertEqual(out["census_first_cycle"], 1)
        self.assertEqual(out["census_flops_x_at_first_cycle"], ["alpha", "zeta"])
        self.assertEqual(out["census_flops_ever_x"], ["alpha", "zeta"])

    def test_analyse_renders_an_empty_census_as_no_flop_list(self) -> None:
        meas = _census({"alpha": set()}, 3)
        with tempfile.TemporaryDirectory() as td:
            out = self.fx.analyse(_write_probe_dir(Path(td) / "probe", meas))
        self.assertIsNone(out["census_first_cycle"])
        self.assertEqual(out["census_flops_x_at_first_cycle"], [])
        self.assertNotIn("flop outputs X at cycle", self.fx.render(out))

    def test_analyse_without_a_waveform_is_the_census(self) -> None:
        # #843: a 42-cycle probe that saves its 456 census nodes writes a
        # 3 GB rawfile, over klt's waveform_max_bytes, and comes home with
        # artifacts.waveform None and every .meas value. The reduction is
        # then the census (and t_x_* by name) alone: no waveform-derived
        # claim is made, and nothing raises.
        meas = _census({"zeta": {2}, "alpha": set()}, 3)
        with tempfile.TemporaryDirectory() as td:
            probe = _write_probe_dir(Path(td) / "probe", meas)
            report = json.loads((probe / "report.json").read_text())
            report["corners"][0]["artifacts"]["waveform"] = None
            (probe / "report.json").write_text(json.dumps(report))
            out = self.fx.analyse(probe)
            text = self.fx.render(out)
        self.assertIs(out["waveform_available"], False)
        self.assertEqual(out["waveform_points"], 0)
        self.assertEqual(out["first_unknown_nets"], [])
        self.assertIsNone(out["first_unknown_net"])
        self.assertEqual(out["census_first_cycle"], 2)
        self.assertEqual(out["census_flops_x_at_first_cycle"], ["zeta"])
        self.assertEqual(out["census_flops_ever_x"], ["zeta"])
        self.assertEqual([e["k"] for e in out["edges"]], [0, 1, 2])
        self.assertIn("waveform not captured", text)
        self.assertNotIn("no saved net reads UNKNOWN", text)


if __name__ == "__main__":
    sys.exit(0 if unittest.main(exit=False).result.wasSuccessful() else 1)
