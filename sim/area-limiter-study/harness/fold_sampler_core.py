#!/usr/bin/env python3
"""Estimate a two-row (folded) sampler_core arrangement from the committed
cell recipe's own geometry (issue #599, item 2).

This is a **placement dry run**: pure bbox arithmetic over the committed
compose geometry (``layout/sampler_core/cell.json``'s place/place_array
origins, ``layout/sampler_dff/compose.response.json``'s and
``layout/ro_array_core/compose.response.json``'s bboxes).  No GDS is
composed, no DRC/LVS run -- every figure is labelled an estimate in the
record.

Fold F1 (candidate for rail extraction): the six-sampler bank -- the width
driver at 55.66 um pitch -- is folded into two rows of three; the
ro_array_core ring row keeps its committed internal geometry byte-for-byte
(all four rings in one row at the 55.3 um pitch DR-0003 draws), so the
ring-to-ring arrangement the decision records describe survives by
construction.  Inter-row offsets reuse the recipe's own committed
inter-row separation (the array sits 23.635 um above the sampler row).

Fold F2 (secondary, risk-flagged): also fold the ring array into a 2x2
grid.  Recorded because it halves the analog width further, but the
vertical ring adjacency it introduces is new coupling geometry no record
measures; DR-0003 section 8's decorrelation caveat applies unchanged.
"""

from __future__ import annotations

import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]

SAMPLER_CORE = json.loads(
    (REPO_ROOT / "layout" / "sampler_core" / "cell.json").read_text())
SAMPLER_DFF_RESP = json.loads(
    (REPO_ROOT / "layout" / "sampler_dff" / "compose.response.json").read_text())
ARRAY_RESP = json.loads(
    (REPO_ROOT / "layout" / "ro_array_core" / "compose.response.json").read_text())
RING5_RESP = json.loads(
    (REPO_ROOT / "layout" / "ro_ring5" / "compose.response.json").read_text())
FLOORPLAN = json.loads(
    (REPO_ROOT / "layout" / "trng_whole" / "floorplan.json").read_text())

# Full met1/met2 landing width in vss_strap2/3.gds (also documented in
# layout/sampler_core/vss-strap-scan.py). It encloses the 0.17 um strap.
STRAP_LANDING_WIDTH_UM = 0.42
SAMPLER_ORIGINS = [0.0, 55.66, 111.32, 166.98, 222.64, 278.3]
ARRAY_OFFSET_Y_UM = 23.635        # cell.json 'place_array' stage

# met1 sheet resistance (ohm/square) from the `LAYER met1` sections of the
# SKY130A HD interconnect LEFs sky130_fd_sc_hd__{min,nom,max}.tlef in the
# study's open_pdks build (f6eeac7d).
MET1_SHEET_OHM = {"min": 0.105, "nom": 0.125, "max": 0.145}
EXT_WIDTH_UM = 0.17               # route_supplies.compose.request.json
# DR-0012: static margin exhaustion at the ring rails (SS, -40 C, 1.62 V).
DR0012_RAIL_BRACKET_MV = 3.93
# Committed whole-block measurement (post-layout-sampler-core, 3 corners).
BLOCK_CURRENT_RECORD = (REPO_ROOT / "sim" / "post-layout-sampler-core" /
                        "records" / "20260908-053634-ef0db50.json")
ROW_B_SAMPLERS, BLOCK_SAMPLERS = 3, 6


def _bbox(resp: dict) -> dict:
    b = resp["bbox_um"]
    return {"x0": b["x0"], "y0": b["y0"], "x1": b["x1"], "y1": b["y1"]}


def _span(b: dict) -> tuple[float, float]:
    return b["x1"] - b["x0"], b["y1"] - b["y0"]


def current_arrangement() -> dict:
    dff = _bbox(SAMPLER_DFF_RESP)
    arr = _bbox(ARRAY_RESP)
    core_w = SAMPLER_ORIGINS[-1] + dff["x1"] - dff["x0"] - 0 + abs(dff["x0"])
    # committed sampler_core bbox (compose.response.json of sampler_core):
    core_resp = json.loads((REPO_ROOT / "layout" / "sampler_core" /
                            "compose.response.json").read_text())
    core = _bbox(core_resp)
    return {
        "sampler_dff_bbox": dff,
        "ro_array_core_bbox": arr,
        "sampler_core_bbox": core,
        "width_um": round(core["x1"] - core["x0"], 3),
        "height_um": round(core["y1"] - core["y0"], 3),
        "area_um2": round((core["x1"] - core["x0"]) * (core["y1"] - core["y0"]), 3),
    }


def _port_map() -> dict:
    """Every named port in the committed recipe -> (x, y) in the composed
    cell's own frame (later stages' declarations win; coordinates agree)."""
    ports = {}
    for stage in SAMPLER_CORE["stages"]:
        for blk in stage["blocks"]:
            for p in blk["cell"].get("ports", []):
                ports[p["name"]] = (p["x_um"], p["y_um"])
    return ports


def _polyline_len(pts: list) -> float:
    return sum(abs(b[0] - a[0]) + abs(b[1] - a[1])
               for a, b in zip(pts, pts[1:]))


def _manhattan(a: tuple, b: tuple) -> float:
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


# F1 placement: row A = sb, sv, sr1 (origins unchanged, y = 0); row B =
# sr2, sr3, sr4 moved to the row-A x origins 0 / 55.66 / 111.32 at y = one
# committed row offset; the ring array moves up by one more row offset.
F1_SAMPLER_MOVE = {          # instance -> (dx, dy) applied to its own ports
    "sr2": (0.0 - 166.98, ARRAY_OFFSET_Y_UM),
    "sr3": (55.66 - 222.64, ARRAY_OFFSET_Y_UM),
    "sr4": (111.32 - 278.3, ARRAY_OFFSET_Y_UM),
}
F1_ARRAY_MOVE = (0.0, ARRAY_OFFSET_Y_UM)

# data hauls: (net, array-side port, sampler-side port, sampler instance;
# None = row A / unmoved), taken from the route_data / route_data2 stages.
DATA_NETS = (
    ("ro1", "ro1_esc_m1", "sr1_d_m1", None),
    ("ro2", "ro2_esc_m1", "sr2_d_m1", "sr2"),
    ("ro3", "ro3_esc_m1", "sr3_d_m1", "sr3"),
    ("ro4", "ro4_esc_m1", "sr4_d_m1", "sr4"),
    ("xo", "xo_dip_w", "sb_d_m1", None),
)


def folded_q_access(fold: str) -> list[dict]:
    """Candidate local met5 columns. Row B fans out on met4 before rising."""
    ports = FLOORPLAN["analog_ports"]
    lanes = []
    # F2's narrower envelope needs the easternmost jog to turn inward.
    offsets = (-8, -8, 8 if fold == "F1" else -8)
    for q_a, q_b, offset in zip(("raw_bit", "raw_valid", "ring_bit1"),
                                ("ring_bit2", "ring_bit3", "ring_bit4"), offsets, strict=True):
        tap = ports[q_b]
        x = round(tap["x_um"] + F1_SAMPLER_MOVE[tap["sampler"]][0], 3)
        assert x == ports[q_a]["x_um"]
        lanes.append({"row_a": q_a, "row_b": q_b, "common_tap_x_um": x,
                      "row_b_lane_x_um": round(x + offset, 3)})
    return lanes


def f1_routing() -> dict:
    """Recompute F1's added routing from the folded net endpoints.

    Each haul's length is modelled as the Manhattan distance between its
    (moved) endpoints plus the detour excess the committed polyline already
    carried over its own endpoint Manhattan distance (only ``xo`` has one).
    """
    ports = _port_map()
    waypoints = {}
    omitted_legs = {}
    for stage in SAMPLER_CORE["stages"]:
        for net in stage["connectivity"]:
            if "waypoints_um" in net and net["net"] in {n[0] for n in DATA_NETS}:
                waypoints[net["net"]] = net["waypoints_um"]
            # The break between rows removes the sr1 -> sr2 polyline on
            # each chain. Count each recipe polyline once, including the
            # reset leg's rise and fall. The row risers are priced below.
            if stage["name"] in ("route_supplies", "route_ctrl"):
                name = net["net"]
                endpoints = [p["port"] for p in net["pins"]]
                if endpoints == [f"sr1_{name}", f"sr2_{name}"]:
                    omitted_legs[name] = round(_polyline_len(net["waypoints_um"]), 3)
    assert set(omitted_legs) == {"vdd", "vss", "clk", "rst_n"}
    # Descend directly above row B on met3, then return through via2 to
    # the original met2 haul. XO keeps its x=-1.5 met2 descent. Neither
    # the sampler nor the ring array has any committed met3 drawing.
    x, y = ports["ro1_esc_m1"]
    bridge = [[x + F1_ARRAY_MOVE[0], round(y + F1_ARRAY_MOVE[1], 3)], [x, y]]
    nets = []
    for name, arr_port, smp_port, inst in DATA_NETS:
        a0, s0 = ports[arr_port], ports[smp_port]
        a1 = (a0[0] + F1_ARRAY_MOVE[0], a0[1] + F1_ARRAY_MOVE[1])
        dx, dy = F1_SAMPLER_MOVE.get(inst, (0.0, 0.0))
        s1 = (s0[0] + dx, s0[1] + dy)
        orig = _polyline_len(waypoints[name])
        excess = orig - _manhattan(a0, s0)
        folded = _manhattan(a1, s1) + excess
        row = {
            "net": name,
            "unfolded_um": round(orig, 3),
            "unfolded_vertical_um": round(abs(a0[1] - s0[1]), 3),
            "unfolded_horizontal_um": round(abs(a0[0] - s0[0]), 3),
            "folded_vertical_um": round(abs(a1[1] - s1[1]), 3),
            "folded_horizontal_um": round(abs(a1[0] - s1[0]), 3),
            "retained_detour_excess_um": round(excess, 3),
        }
        if name == "ro1":
            folded = _polyline_len(bridge) + orig
            row["met3_bridge_waypoints_um"] = bridge
            row["met2_waypoints_um"] = waypoints[name]
        row["assumed_detour_um"] = round(folded - _manhattan(a1, s1) - excess, 3)
        row["folded_um"] = round(folded, 3)
        row["delta_um"] = round(folded - orig, 3)
        nets.append(row)
    data_delta = round(sum(n["delta_um"] for n in nets), 3)

    # supplies / control. Row-B rails and clk/rst_n runs each need a riser to
    # row A (one row offset per net: vdd, vss, clk, rst_n); the committed
    # array supply straps land on the sampler rails at x = 213.7 / 218.0,
    # east of the folded rows' met1 rails, so
    # they re-tap row B's rails (same vertical span as before, because the
    # array and row B move together) and gain the horizontal run to that end.
    # The 0.17 um met1 routes extend half a wire width beyond their
    # easternmost waypoint. These edges also match the flattened GDS slices
    # at local y=7 (VDD) and -3.5 (VSS) cited in sampler_core/cell.json.
    supplies = json.loads((REPO_ROOT / "layout/sampler_dff" /
                           "route_supplies.compose.request.json").read_text())
    extensions = {}
    for name in ("vdd", "vss"):
        last_x = max(x for net in supplies["connectivity"] if net["net"] == name
                     for x, _ in net["waypoints_um"])
        end = round(SAMPLER_ORIGINS[2] + last_x + supplies["routing"]["width_um"] / 2, 3)
        tap_x = ports[f"{name}_rail_tap"][0]
        extensions[name] = {"rail_end_x_um": end, "strap_x_um": tap_x,
                            "length_um": round(tap_x - end, 3)}
    strap_east = round(sum(e["length_um"] for e in extensions.values()), 3)
    risers = round(4 * ARRAY_OFFSET_Y_UM, 3)
    chain_saved = round(-sum(omitted_legs.values()), 3)
    gross_added = round(
        sum(n["delta_um"] for n in nets if n["delta_um"] > 0)
        + strap_east + risers, 3)
    net_total = round(data_delta + strap_east + risers + chain_saved, 3)
    return {
        "model": "per-net Manhattan length between the folded endpoints "
                 "(committed port coordinates; sampler row B moved to the "
                 "row-A x origins one row offset up, array one more row "
                 "offset up), the committed polyline's own detour excess, and "
                 "an RO1 met3 bridge to the original met2 haul. Chain lengths count each "
                 "recipe polyline independently, including shared segments.",
        "nets": nets,
        "data_nets_net_delta_um": data_delta,
        "supply_extensions": extensions,
        "supply_strap_horizontal_extension_um": strap_east,
        "row_risers_um": risers,
        "omitted_chain_legs_um": omitted_legs,
        "rail_and_control_chain_saving_um": chain_saved,
        "gross_added_um": gross_added,
        "net_total_um": net_total,
        "assumed_detours": [
            "RO1 rises from its met1 escape through met2 to met3 at "
            f"({bridge[0][0]}, {bridge[0][1]}) um and drops to met2 at "
            f"({bridge[1][0]}, {bridge[1][1]}) um. Both via2 landings are "
            "east of XO's met2 descent at x = -1.5 um. The vertical bridge "
            "adds no in-plane detour and requires two extra via2 transitions",
            "row B's met1 rails extend east to the retained supply straps",
        ],
        "not_modelled": "via enclosure and parasitics, the separate whole-block "
                        "Q-pin escapes in the internal length total, track congestion "
                        "in the new row-A/row-B gap, and timing/coupling "
                        "effects of the shorter or longer data hauls",
    }


def supply_estimate(extensions: dict) -> dict:
    """Series resistance and drop of F1's row-B met1 rail extensions.

    R = sheet resistance x length / width, summed over the VDD and VSS
    extensions (the row-B return path).  Current anchors: the DC average
    ``i_block_act`` the committed post-layout record measures per corner
    (whole ``sampler_core``), apportioned to row B as 3/6 of the block --
    a proxy, not a measurement of row B.  The edge-coincident peak that
    DR-0012's bracket must be bounded against is NOT measured here.
    """
    length = sum(e["length_um"] for e in extensions.values())
    loop = {k: round(v * length / EXT_WIDTH_UM, 3)
            for k, v in MET1_SHEET_OHM.items()}
    per_rail = {name: round(MET1_SHEET_OHM["nom"] * e["length_um"] / EXT_WIDTH_UM, 3)
                for name, e in extensions.items()}
    rec = json.loads(BLOCK_CURRENT_RECORD.read_text())
    block = {c["corner"]: c["measurements"]["i_block_act"] for c in rec["corners"]}
    worst_corner = max(block, key=block.get)
    row_b_share = ROW_B_SAMPLERS / BLOCK_SAMPLERS
    row_b_ua = {k: round(v * row_b_share * 1e6, 2) for k, v in block.items()}
    bracket_v = DR0012_RAIL_BRACKET_MV * 1e-3
    drop_mv = lambda r, ua: round(r * ua * 1e-6 * 1e3, 2)  # noqa: E731
    return {
        "model": "R = sheet_resistance x length / width, VDD + VSS extensions "
                 "in series; drop = R x I_rowB",
        "width_um": EXT_WIDTH_UM,
        "sheet_ohm_per_sq": MET1_SHEET_OHM,
        "extension_ohm_nom": per_rail,
        "loop_ohm": loop,
        "block_i_act_a_by_corner": block,
        "block_current_source": str(BLOCK_CURRENT_RECORD.relative_to(REPO_ROOT)),
        "row_b_share_of_block": row_b_share,
        "row_b_current_ua_by_corner": row_b_ua,
        "worst_corner": worst_corner,
        "drop_mv_at_worst_corner_nom_r": drop_mv(loop["nom"], row_b_ua[worst_corner]),
        "drop_mv_at_worst_corner_max_r": drop_mv(loop["max"], row_b_ua[worst_corner]),
        "drop_mv_at_50ua_nom_r": drop_mv(loop["nom"], 50.0),
        "dr0012_bracket_mv": DR0012_RAIL_BRACKET_MV,
        "equivalent_current_ua_at_bracket": {
            k: round(bracket_v / r * 1e6, 1) for k, r in loop.items()},
        "worst_corner_exceeds_bracket": (
            loop["nom"] * row_b_ua[worst_corner] * 1e-6 > bracket_v),
        "confidence": "low: DC-average proxy for row-B current; edge-coincident "
                      "peak and transfer through the shared VSS return to the "
                      "ring rails need extraction (#609)",
    }


def fold_f1() -> dict:
    """Samplers in two rows of three; ring array row unchanged on top."""
    dff = _bbox(SAMPLER_DFF_RESP)
    arr = _bbox(ARRAY_RESP)
    offset = ARRAY_OFFSET_Y_UM
    # row A: sb, sv, sr1 at origins 0 / 55.66 / 111.32
    row_a_x1 = SAMPLER_ORIGINS[2] + dff["x1"]
    x0 = min(dff["x0"], arr["x0"], 0.0)
    # F1 translates the two supply straps vertically with row B. Their
    # retained landings extend half a pad width beyond the strap centres.
    ports = _port_map()
    strap_center = max(ports[name][0] for name in ("vdd_rail_tap", "vss_rail_tap"))
    strap_x1 = strap_center + STRAP_LANDING_WIDTH_UM / 2
    x1 = max(row_a_x1, arr["x1"], strap_x1)
    width = x1 - x0
    # rows: A at y=0, B at y=offset, array at y=2*offset (the recipe's own
    # committed inter-row separation, reused verbatim)
    y0 = min(dff["y0"], arr["y0"], 0.0)
    array_top = 2 * offset + arr["y1"]
    height = array_top - y0
    return {
        "description": "six samplers folded into two rows of three; "
                       "ro_array_core ring row geometry unchanged (all four "
                       "rings in one committed row, 55.3 um pitch)",
        "width_um": round(width, 3),
        "height_um": round(height, 3),
        "area_um2": round(width * height, 3),
        "row_a_x1": round(row_a_x1, 3),
        "x0_um": x0,
        "x1_um": x1,
        "strap_landing_x1_um": strap_x1,
        "array_offset_y_um": 2 * ARRAY_OFFSET_Y_UM,
        "routing": (routing := f1_routing()),
        "supply_estimate": supply_estimate(routing["supply_extensions"]),
        "q_access": folded_q_access("F1"),
        "ring_row_unchanged": True,
        "symmetry_verdict": "survives by construction: the four rings keep "
                            "their committed single-row arrangement, pitch and "
                            "per-ring vddr1..vddr4 rails byte-for-byte",
        "supply_verdict": "vddr1..vddr4 per-ring rails unchanged; the shared "
                          "vdd/vss straps and the clk/rst_n lanes need one "
                          "riser per net between sampler rows, with the two "
                          "supply rails extended to the retained strap columns",
        "added_routing_estimate": "see routing (recomputed from the folded "
                                  "endpoints)",
    }


def fold_f2() -> dict:
    """Also fold the ring array into a 2x2 grid (risk-flagged secondary, not recommended).

    The grid uses the committed horizontal ring pitch (55.3 um) in both axes.
    Rather than the bare 41.000 x 5.520 um ro_ring5 master bbox, it reuses
    ro_array_core's 48.395 x 34.595 um ring4-to-east-edge and full vertical
    array spans as an unverified routing and support-cell allowance for the
    four output buffers and three XOR cells, and reports the bare-ring height.
    """
    dff = _bbox(SAMPLER_DFF_RESP)
    arr = _bbox(ARRAY_RESP)
    ring5 = _bbox(RING5_RESP)
    offset = ARRAY_OFFSET_Y_UM
    ring_pitch = 55.3
    ring5_w = round(ring5["x1"] - ring5["x0"], 3)
    ring5_h = round(ring5["y1"] - ring5["y0"], 3)
    ring_span_w = arr["x1"] - 168.09          # ring4-to-east-edge span (includes buf4 + east bus)
    ring_span_h = arr["y1"] - arr["y0"]       # full vertical ro_array_core span (ring + XOR row + buses)
    grid_w = ring_pitch + ring_span_w
    samplers_w = SAMPLER_ORIGINS[2] + dff["x1"] - min(dff["x0"], 0.0)
    width = max(grid_w, samplers_w)
    # samplers (two rows) then the ring grid above the same committed gap
    row_b_top = offset + dff["y1"]
    committed_gap = offset + arr["y0"] - dff["y1"]   # 13.04 um
    grid_bottom = row_b_top + committed_gap
    grid_top = grid_bottom + ring_pitch + ring_span_h
    y0 = min(dff["y0"], 0.0)
    height = grid_top - y0
    bare_ring_height = grid_bottom + ring_pitch + ring5_h - y0
    return {
        "description": "samplers 3+3 AND the four rings in a 2x2 grid (equal "
                       "55.3 um pitch both axes)",
        "ring_master_bbox_um": {"width_um": ring5_w, "height_um": ring5_h},
        "reused_array_span_um": {
            "width_um": round(ring_span_w, 3),
            "height_um": round(ring_span_h, 3),
        },
        "bare_ring_height_um": round(bare_ring_height, 3),
        "placement_assumption": (
            f"Reuses ro_array_core's {ring_span_w:.3f} x {ring_span_h:.3f} um "
            f"ring4-to-east-edge and full vertical array spans (rather than "
            f"the {ring5_w:.3f} x {ring5_h:.3f} um ro_ring5 master alone) as "
            "an unverified routing and support-cell allowance for the four "
            "output buffers and three XOR cells; bare ro_ring5 height at "
            f"55.3 um pitch gives {bare_ring_height:.3f} um. Support-cell "
            "placement and routing remain unverified."
        ),
        "width_um": round(width, 3),
        "height_um": round(height, 3),
        "area_um2": round(width * height, 3),
        "ring_row_unchanged": False,
        "q_access": folded_q_access("F2"),
        "symmetry_verdict": "does NOT survive verbatim: every ring gains a "
                            "vertical neighbour no committed record measures; "
                            "DR-0003 section 8's decorrelation caveat applies "
                            "to the new adjacency",
        "supply_verdict": "vddr rails per ring unchanged, but the rail routing "
                          "and the well/strap pattern between grid rows are "
                          "new geometry",
        "added_routing_estimate": "strap/lane doubling as F1 plus re-plumbed "
                                  "ring-to-xor routes; not derived further -- "
                                  "recorded as the wider/lower-confidence "
                                  "alternative",
    }


def main() -> dict:
    cur = current_arrangement()
    f1 = fold_f1()
    f2 = fold_f2()
    for fold in (f1, f2):
        fold["delta_area_um2"] = round(
            fold["area_um2"] - cur["area_um2"], 3)
        fold["delta_width_um"] = round(
            fold["width_um"] - cur["width_um"], 3)
        fold["delta_height_um"] = round(
            fold["height_um"] - cur["height_um"], 3)
        fold["area_mm2"] = round(fold["area_um2"] / 1e6, 6)
    return {
        "committed_sampler_core": cur,
        "fold_f1": f1,
        "fold_f2": f2,
        "basis": "placement dry run: bbox arithmetic over the committed "
                 "compose geometry (cell.json origins, compose.response.json "
                 "bboxes); no GDS composed, no DRC/LVS run",
    }


if __name__ == "__main__":
    print(json.dumps(main(), indent=2))
