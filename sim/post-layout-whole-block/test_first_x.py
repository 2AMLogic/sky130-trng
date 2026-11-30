#!/usr/bin/env python3
"""Unit tests for ``analysis/first-x.py``'s saved-net naming (issue #837).

``first-x.py`` reduces one ``--set x-probe`` directory (``plan.json``,
``report.json``, the corner's waveform JSON) to every saved probe net's first
UNKNOWN in time order.  The probe saves each net as ``v(xp_<net>)``
(``plan["x_probe"]["waveform_node_prefix"]``) and the reduction must report
the saved node name with that prefix: ``name[3:-1]`` of ``v(xp_dn_raw_valid)``
dropped the ``x`` and reported ``p_dn_raw_valid`` in ``first_unknown_net``, in
every ``first_unknown_nets[].net`` and in ``render()``'s "first UNKNOWN per
saved net" list.

Run directly (standard library only; no pytest needed)::

    python3 sim/post-layout-whole-block/test_first_x.py

No klt, no PDK, no ngspice.  The hyphenated script is loaded with
``importlib`` (``spec_from_file_location``), as ``test_make_netlist.py`` does.
"""
from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIRST_X_PATH = HERE / "analysis" / "first-x.py"

spec = importlib.util.spec_from_file_location("first_x", FIRST_X_PATH)
fx = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fx)

#: the probe's saved-node prefix (gate_model_lib.X_PROBE_PREFIX)
PREFIX = fx.X_PROBE_PREFIX
#: the probe's levels (V): ``X_LEVEL_V`` is "at or above this is UNKNOWN",
#: twice it is the dac_bridge's ``out_undef`` (gate_model_lib.X_PROBE_UNDEF_V)
X_V = fx.X_LEVEL_V
UNDEF_V = 2.0 * X_V
SUPPLY_V = 1.98
CYCLES = 3


def _saved(net: str) -> str:
    """The waveform variable the probe saves ``net`` as."""
    return f"v({PREFIX}{net})"


def _probe_dir(td: Path, ts: list[float], columns: dict[str, list[float]]) -> Path:
    """A minimal ``--set x-probe`` directory: ``plan.json``, ``report.json``
    with one corner whose ``artifacts.waveform`` is a JSON of the time axis
    ``ts`` (s) and one ``v(...)`` column per ``columns`` entry (its values at
    each ``ts``)."""
    probe = td / "probe"
    probe.mkdir(parents=True)
    wf = probe / "waveform.json"
    names = list(columns)
    wf.write_text(json.dumps({
        "variables": [{"name": "time"}] + [{"name": n} for n in names],
        "points": [[t, *(columns[n][i] for n in names)] for i, t in enumerate(ts)],
    }))
    (probe / "plan.json").write_text(json.dumps({
        "name": "synthetic-x-probe",
        "corners": {"supply_v": {"Vvdd": [SUPPLY_V]}},
        "program": {"cycles": CYCLES},
        "x_probe": {"waveform_node_prefix": PREFIX,
                    "waveform_nets": [n[len("v(" + PREFIX):-1] for n in names
                                      if n.startswith("v(" + PREFIX)]},
    }))
    (probe / "report.json").write_text(json.dumps({"corners": [{
        "corner_id": "tt/-40 C/1.98 V", "status": "pass",
        "artifacts": {"waveform": str(wf)}, "measurements": [],
    }]}))
    return probe


def _after_edge(k: int, ns: float) -> float:
    """``ns`` nanoseconds after clock edge ``k``, in seconds."""
    return fx.P.t_edge_ns(k) * 1e-9 + ns * 1e-9


class FirstXSavedNetNames(unittest.TestCase):
    def test_first_unknown_net_keeps_saved_node_prefix(self) -> None:
        t_x = _after_edge(1, 1.5)
        with tempfile.TemporaryDirectory() as td:
            probe = _probe_dir(Path(td), [0.0, t_x, t_x + 0.1e-9],
                               {_saved("dn_raw_valid"): [0.0, UNDEF_V, 0.0]})
            r = fx.analyse(probe)
        self.assertEqual(r["first_unknown_net"], "xp_dn_raw_valid")
        self.assertEqual(r["first_unknown_nets"][0]["net"], "xp_dn_raw_valid")
        self.assertEqual([e["net"] for e in r["first_unknown_nets"]], ["xp_dn_raw_valid"])
        self.assertAlmostEqual(r["first_unknown_ns"], t_x * 1e9, places=6)
        self.assertEqual(r["first_unknown_nets"][0]["edge_k"], 1)
        self.assertAlmostEqual(r["first_unknown_nets"][0]["after_edge_ns"], 1.5, places=6)

    def test_first_unknown_nets_are_in_time_order_and_name_saved_variables(self) -> None:
        t_clk, t_data = _after_edge(0, 50.97), _after_edge(1, 1.5)
        columns = {_saved("dn_clk"): [0.0, UNDEF_V, 0.0, 0.0, 0.0],
                   _saved("dn_raw_valid"): [0.0, 0.0, 0.0, UNDEF_V, 0.0]}
        ts = [0.0, t_clk, t_clk + 0.1e-9, t_data, t_data + 0.1e-9]
        with tempfile.TemporaryDirectory() as td:
            r = fx.analyse(_probe_dir(Path(td), ts, columns))
        nets = r["first_unknown_nets"]
        self.assertEqual(r["first_unknown_net"], "xp_dn_clk")
        self.assertEqual([e["net"] for e in nets], ["xp_dn_clk", "xp_dn_raw_valid"])
        self.assertEqual([e["edge_k"] for e in nets], [0, 1])
        self.assertAlmostEqual(nets[0]["t_ns"], t_clk * 1e9, places=6)
        self.assertAlmostEqual(nets[1]["t_ns"], t_data * 1e9, places=6)
        # every reported name wraps back to a saved waveform variable
        for e in nets:
            self.assertIn(f"v({e['net']})", columns, e["net"])

    def test_net_never_unknown_is_absent(self) -> None:
        t_x = _after_edge(1, 1.5)
        ts = [0.0, t_x, t_x + 0.1e-9]
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            none_x = fx.analyse(_probe_dir(root / "a", ts, {_saved("dn_rst_n"): [1.0] * 3}))
            one_x = fx.analyse(_probe_dir(root / "b", ts, {
                _saved("dn_rst_n"): [1.0] * 3,
                _saved("dn_raw_valid"): [0.0, UNDEF_V, 0.0]}))
        self.assertEqual(none_x["first_unknown_nets"], [])
        self.assertIsNone(none_x["first_unknown_net"])
        self.assertIsNone(none_x["first_unknown_ns"])
        self.assertIn("no saved net reads UNKNOWN", fx.render(none_x))
        self.assertEqual([e["net"] for e in one_x["first_unknown_nets"]], ["xp_dn_raw_valid"])
        self.assertNotIn("dn_rst_n", fx.render(one_x))

    def test_render_names_the_saved_node(self) -> None:
        t_x = _after_edge(1, 1.5)
        with tempfile.TemporaryDirectory() as td:
            r = fx.analyse(_probe_dir(Path(td), [0.0, t_x, t_x + 0.1e-9],
                                      {_saved("dn_raw_valid"): [0.0, UNDEF_V, 0.0]}))
        text = fx.render(r)
        lines = text.splitlines()
        self.assertIn(f"first UNKNOWN on any saved net: xp_dn_raw_valid at {t_x * 1e9} ns", lines)
        i = lines.index("first UNKNOWN per saved net (time order):")
        self.assertTrue(lines[i + 1].endswith(" xp_dn_raw_valid"), lines[i + 1])
        # the one-character-short name appears nowhere (``xp_`` is not ``p_``)
        self.assertNotRegex(text, r"(?<!x)p_dn_raw_valid")


if __name__ == "__main__":
    unittest.main()
