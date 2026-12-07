"""Check the area study against the committed geometry and mapping inputs."""
import json
from pathlib import Path
import sys
import unittest

HARNESS = Path(__file__).resolve().parents[1] / "area-limiter-study" / "harness"
sys.path.insert(0, str(HARNESS))
sys.path.insert(0, str(HARNESS.parents[2] / "layout" / "bin"))
from _hashing import sha256_file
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
                + net["retained_detour_excess_um"])
        self.assertAlmostEqual(rt["omitted_chain_legs_um"]["rst_n"], 55.66 + 2 * 2.8)
        self.assertAlmostEqual(rt["rail_and_control_chain_saving_um"], -4 * 55.66 - 5.6)
        self.assertAlmostEqual(rt["gross_added_um"], 280.49)
        self.assertAlmostEqual(rt["net_total_um"], -281.71)

    def test_rail_extensions_start_on_metal(self):
        rt = fold_sampler_core.f1_routing()
        for rail, extension in (("vdd", 53.265), ("vss", 57.565)):
            entry = rt["supply_extensions"][rail]
            self.assertAlmostEqual(entry["rail_end_x_um"], 111.320 + 49.115)
            self.assertAlmostEqual(entry["length_um"], extension)
        self.assertAlmostEqual(rt["supply_strap_horizontal_extension_um"], 110.830)

    def test_supply_estimate_resistance_and_drop(self):
        se = fold_sampler_core.fold_f1()["supply_estimate"]
        self.assertAlmostEqual(se["extension_ohm_nom"]["vdd"], 39.2, places=1)
        self.assertAlmostEqual(se["extension_ohm_nom"]["vss"], 42.3, places=1)
        self.assertAlmostEqual(se["loop_ohm"]["nom"], 81.493, places=3)
        self.assertAlmostEqual(se["loop_ohm"]["min"], 68.454, places=3)
        self.assertAlmostEqual(se["loop_ohm"]["max"], 94.531, places=3)
        self.assertAlmostEqual(se["drop_mv_at_50ua_nom_r"], 4.07, places=2)
        self.assertAlmostEqual(se["equivalent_current_ua_at_bracket"]["nom"], 48.2, places=1)
        self.assertAlmostEqual(se["equivalent_current_ua_at_bracket"]["max"], 41.6, places=1)

    def test_supply_estimate_uses_measured_block_current(self):
        se = fold_sampler_core.fold_f1()["supply_estimate"]
        self.assertEqual(se["worst_corner"], "ff")
        self.assertAlmostEqual(se["block_i_act_a_by_corner"]["ff"], 1.983216e-4)
        self.assertAlmostEqual(se["row_b_current_ua_by_corner"]["ff"], 99.16, places=2)
        self.assertAlmostEqual(se["drop_mv_at_worst_corner_nom_r"], 8.08, places=2)
        self.assertTrue(se["worst_corner_exceeds_bracket"])
        self.assertTrue(se["confidence"].startswith("low"))

    def test_ro1_changes_layer_above_row_b(self):
        nets = fold_sampler_core.f1_routing()["nets"]
        ro1 = next(net for net in nets if net["net"] == "ro1")
        self.assertEqual(ro1["met3_bridge_waypoints_um"], [[-0.5, 40.635], [-0.5, 17.0]])
        self.assertEqual(ro1["met2_waypoints_um"],
                         [[-0.5, 17.0], [117.985, 17.0], [117.985, 6.0]])
        self.assertAlmostEqual(ro1["folded_um"], 23.635 + 129.485)

    def test_folded_output_lanes(self):
        ports = fold_sampler_core.FLOORPLAN["analog_ports"]
        for fold in ("F1", "F2"):
            all_x = {name: port["x_um"] for name, port in ports.items()}
            lanes = fold_sampler_core.folded_q_access(fold)
            self.assertEqual([p["common_tap_x_um"] for p in lanes], [44.9, 100.56, 156.22])
            for pair in lanes:
                x = pair["row_b_lane_x_um"]
                self.assertAlmostEqual(abs(x - pair["common_tap_x_um"]), 8)
                all_x[pair["row_b"]] = x
            # F1 retains the other columns. F2's ring-grid pin placement is open.
            xs = sorted(all_x.values()) if fold == "F1" else sorted(
                all_x[p[side]] for p in lanes for side in ("row_a", "row_b"))
            self.assertGreaterEqual(min(b - a for a, b in zip(xs, xs[1:])), 7)

    def test_hardcoded_geometry_matches_committed_recipe(self):
        import re
        root = fold_sampler_core.REPO_ROOT
        stages = {s["name"]: s for s in fold_sampler_core.SAMPLER_CORE["stages"]}
        origins = stages["place"]["placement"]["origins_um"]
        order = stages["place"]["placement"]["order"]
        self.assertEqual(fold_sampler_core.SAMPLER_ORIGINS, [origins[i]["x"] for i in order])
        self.assertEqual(
            fold_sampler_core.ARRAY_OFFSET_Y_UM,
            stages["place_array"]["placement"]["origins_um"]["array"]["y"])
        scan = (root / "layout" / "sampler_core" / "vss-strap-scan.py").read_text()
        pad = float(re.search(r"^VIA_PAD_UM\s*=\s*([0-9.]+)", scan, re.M).group(1))
        self.assertEqual(fold_sampler_core.STRAP_LANDING_WIDTH_UM, pad)
        ports = {p["name"]: p for p in stages["vss_strap3"]["blocks"][0]["cell"]["ports"]}
        self.assertEqual(ports["vss_pre_vdd"]["x_um"], 218.0)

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

    def test_square_die_scale_uses_unconstrained_baseline(self):
        sim = HARNESS.parents[1]
        synth = sim / "digital-synthesis/runs/20260910-001436-a4c3194"
        compaction = sim / "digital-repaired-compaction"
        request = json.loads((compaction / "requests/rep65-slew0531.json").read_text())
        pnr = json.loads((compaction / "runs/20261010-092825-main/rep65-slew0531"
                          / "pnr-output.json").read_text())
        route_input = (compaction / "requests" / request["netlist"]).resolve()
        self.assertEqual(route_input, synth / "50khz-constrained-trng_digital_synth.v")
        self.assertEqual(sha256_file(route_input, prefix=True),
                         pnr["provenance"]["input"]["content_hash"])
        self.assertEqual(request["floorplan"]["aspect_ratio"], 1.0)

        synth_area = json.loads((synth / "unconstrained-synthesize-output.json")
                                .read_text())["area_um2"]
        variant_area = 16129.2192
        expected_side = (pnr["die_area_um2"] * variant_area / synth_area) ** 0.5
        self.assertEqual(combine_options.main(variant_area)["variant_die_side_um"],
                         round(expected_side, 3))

    def test_f1_equality_boundaries(self):
        study = combine_options.main(16129.2192)
        for width, field in (
            (220.4, "digital_height_budget_to_reach_target_um"),
            (222.55, "edge_aligned_f1_digital_height_at_equality_um"),
        ):
            side = 50_000 / width - (20.005 + 81.94 + 10.14)
            self.assertEqual(round(side, 2), study[field])
            self.assertLess(side ** 2, study["variant_synth_cells_um2"])

    def test_folded_fixed_pin_edge_rows_disclose_packing_bound(self):
        study = combine_options.main(16129.2192)
        folded = [r for r in study["rows"]
                  if r["topology"] == "fixed pin edge"
                  and ("F1" in r["option"] or "F2" in r["option"])]
        self.assertGreaterEqual(len(folded), 8)
        self.assertTrue(any("F1" in r["option"] for r in folded))
        self.assertTrue(any("F2" in r["option"] for r in folded))
        for row in folded:
            self.assertIn("bbox packing bounds", row["risk"], row["option"])
            self.assertIn("corridor", row["risk"], row["option"])
        self.assertIn("bbox packing bound", study["verdict_text"])

    def test_f2_span_basis_and_non_recommendation(self):
        import importlib.util
        f2 = fold_sampler_core.fold_f2()
        self.assertEqual(f2["ring_master_bbox_um"], {"width_um": 41.0, "height_um": 5.52})
        self.assertEqual(f2["reused_array_span_um"], {"width_um": 48.395, "height_um": 34.595})
        self.assertAlmostEqual(f2["bare_ring_height_um"], 108.165)
        self.assertNotIn("fit beside", f2["placement_assumption"])
        self.assertIn("48.395 x 34.595", f2["placement_assumption"])
        self.assertIn("41.000 x 5.520", f2["placement_assumption"])
        self.assertIn("108.165", f2["placement_assumption"])

        study = combine_options.main(16129.2192)
        self.assertAlmostEqual(study["f2_bare_ring_edge_aligned"]["area_mm2"], 0.051018)
        self.assertGreater(study["f2_bare_ring_edge_aligned"]["area_mm2"], study["target_mm2"])
        self.assertIn("recorded, not recommended", study["verdict_text"])
        self.assertIn("0.051018", study["verdict_text"])

        spec = importlib.util.spec_from_file_location("run_study", HARNESS / "run-study.py")
        run_study = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(run_study)
        body = run_study.build_geometry_body(run_study.geometry_summary(16129.2192))
        self.assertIn("recorded, not recommended", body)
        self.assertNotIn("fit beside", body)


if __name__ == "__main__":
    unittest.main()
