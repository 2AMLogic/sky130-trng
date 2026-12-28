#!/usr/bin/env python3
"""Physical contacts of the whole-block VDD ties, using KLayout geometry."""
import importlib.util
import json
import shutil
import tempfile
import unittest
from pathlib import Path

import klayout.db as db


IR = Path(__file__).resolve().parents[1] / "post-layout-whole-block/ir"
spec = importlib.util.spec_from_file_location("island_classify", IR / "island-classify.py")
islands = importlib.util.module_from_spec(spec)
spec.loader.exec_module(islands)


class IslandContacts(unittest.TestCase):
    def test_only_distinct_contacts_joining_both_layers_count(self):
        layout = db.Layout()
        layout.dbu = 0.001
        top = layout.create_cell("TOP")
        # L-shaped VDD metal with an independent signal inside its bbox.
        met1 = top.shapes(layout.layer(68, 20))
        met1.insert(db.Box(0, 0, 100, 20))
        met1.insert(db.Box(0, 0, 20, 100))
        met1.insert(db.Box(40, 40, 100, 60))
        li = top.shapes(layout.layer(67, 20))
        li.insert(db.Box(0, 5, 50, 15))
        li.insert(db.Box(50, 40, 70, 60))
        cuts = top.shapes(layout.layer(67, 44))
        cuts.insert(db.Box(5, 5, 15, 15))
        cuts.insert(db.Box(5, 5, 15, 15))
        cuts.insert(db.Box(55, 45, 65, 55))  # on the signal
        cuts.insert(db.Box(75, 5, 85, 15))  # no li1 below
        vias = top.shapes(layout.layer(68, 44))
        vias.insert(db.Box(5, 75, 15, 85))
        vias.insert(db.Box(55, 45, 65, 55))
        top.shapes(layout.layer(69, 20)).insert(db.Box(0, 0, 100, 100))
        for layer in (67, 68):
            labels = top.shapes(layout.layer(layer, 5))
            labels.insert(db.Text("vdd", db.Trans(10, 10)))
            labels.insert(db.Text("y", db.Trans(60, 50)))
        contacts = islands.island_contacts(db, layout, top, [{"layer": "met1", "x_um": 0.01, "y_um": 0.01}],
                                          [0., 0., 0.1, 0.1])
        self.assertEqual(contacts["mcon_centers_um"], [[0.01, 0.01]])
        self.assertEqual(contacts["via_m1m2_centers_um"], [[0.01, 0.08]])
        self.assertEqual(contacts["met1_labels"], ["vdd"])
        self.assertEqual(contacts["li1_labels"], ["vdd"])

    def test_committed_census_replays_from_the_gds(self):
        census = islands.classify(IR)
        saved = json.loads((IR / "island-contacts.json").read_text())
        self.assertEqual(census["islands"], saved["islands"])
        self.assertEqual(census["input_sha256"], saved["input_sha256"])
        self.assertEqual(len(census["islands"]), 12)
        self.assertEqual(census["islands"][0]["mcon_centers_um"], [[5.87, 272.83], [7.83, 272.83], [8.45, 272.83]])
        for tie in census["islands"]:
            self.assertEqual((tie["mcon_count"], tie["via_m1m2_count"]), (3, 0))
            self.assertEqual(tie["classification"], "connected_via_li1_mcon")

    def test_incomplete_full_stack_extraction_leaves_ties_unresolved(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            for name in (islands.NODE_RESPONSE, islands.MET_CENSUS):
                shutil.copyfile(IR / name, work / name)
            full = json.loads((IR / islands.FULL_CENSUS).read_text())
            full["islands"]["vdd"][0].update(node_count=0, edge_count=0, bbox_um=None,
                                              unsolved_reason="decomposition cap exceeded")
            (work / islands.FULL_CENSUS).write_text(json.dumps(full))
            census = islands.classify(work)
            self.assertEqual(census["counts_by_classification"]["unresolved"], 12)
            for tie in census["islands"]:
                self.assertIsNone(tie["merged_into_padded_vdd_in_full_stack"])
                self.assertEqual(tie["mcon_count"], 3)
            metal = json.loads((work / islands.MET_CENSUS).read_text())
            islands.verify_saved(census, metal, full, census["input_sha256"])
            census["islands"][0]["classification"] = "connected_via_li1_mcon"
            with self.assertRaisesRegex(ValueError, "classification differs"):
                islands.verify_saved(census, metal, full, census["input_sha256"])


if __name__ == "__main__":
    unittest.main()
