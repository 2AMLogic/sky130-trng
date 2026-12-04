"""Check the area study against the committed strap and chain geometry."""
from pathlib import Path
import sys
import unittest

HARNESS = Path(__file__).resolve().parents[1] / "area-limiter-study" / "harness"
sys.path.insert(0, str(HARNESS))
import combine_options
import fold_sampler_core


class AreaGeometryTest(unittest.TestCase):
    def test_f1_includes_vss_landing(self):
        f1 = fold_sampler_core.fold_f1()
        # vss_strap3.gds has a 0.42 um landing centered at x = 218.
        self.assertAlmostEqual(f1["x1_um"], 218.21)
        self.assertAlmostEqual(f1["width_um"], 218.21 - (-2.19))

    def test_route_lengths_include_detours(self):
        rt = fold_sampler_core.f1_routing()
        for net in rt["nets"]:
            self.assertAlmostEqual(net["folded_um"] - net["unfolded_um"], net["delta_um"])
            self.assertAlmostEqual(
                net["folded_um"], net["folded_horizontal_um"] + net["folded_vertical_um"]
                + net["retained_detour_excess_um"] + net["assumed_detour_um"])
        self.assertAlmostEqual(rt["omitted_chain_legs_um"]["rst_n"], 55.66 + 2 * 2.8)
        self.assertAlmostEqual(rt["rail_and_control_chain_saving_um"], -4 * 55.66 - 5.6)
        self.assertAlmostEqual(rt["net_total_um"], -281.42)

    def test_same_fold_can_save_or_cost_area(self):
        study = combine_options.main(16129.2192)
        rows = {r["option"]: r for r in study["rows"]}
        for row in rows.values():
            if row["topology"] == "edge-aligned":
                fixed = rows[row["option"].removesuffix(", edge-aligned")]
                self.assertAlmostEqual(row["recovered_vs_fixed_um2"],
                                       fixed["area_um2"] - row["area_um2"])
        # In both cases F1 is wider than the digital square.
        for macro, delta in (("variant FIFO-2 digital (40% die est)", 2842.383),
                             ("rep65 digital", -658.921)):
            self.assertAlmostEqual(
                rows[f"{macro} + folded analog F1, edge-aligned"]["recovered_vs_fixed_um2"],
                delta)

    def test_f1_equality_boundaries(self):
        study = combine_options.main(16129.2192)
        for width, field in (
            (220.4, "digital_height_budget_to_reach_target_um"),
            (222.55, "edge_aligned_f1_digital_height_at_equality_um"),
        ):
            side = 50_000 / width - (20.005 + 81.94 + 10.14)
            self.assertEqual(round(side, 2), study[field])
            self.assertLess(side ** 2, study["variant_synth_cells_um2"])


if __name__ == "__main__":
    unittest.main()
