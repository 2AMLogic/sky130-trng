#!/usr/bin/env python3
"""Evidence-contract tests for ``layout/sampler_core_f1`` (issue #609, the
F1 fold of the six-sampler bank into two rows of three).

Standalone script, following ``layout/test_compose_cell.py``'s "run it
directly" convention (no pytest suite in this repository):

    python3 layout/test_sampler_core_f1.py

The first three groups are stdlib-only and read nothing but committed text
(``cell.json`` and the JSON/GDS bytes under ``layout/``). The geometry group
needs python ``klayout`` and reports ``skip`` where it is not importable,
the same seam ``layout/test_compose_whole.py`` uses.

Why this exists. The fold is a *re-placement* of committed children, and
every way it can go wrong leaves a parseable, plausible artifact behind:

- a child re-pointed at a different stream, or placed twice, still composes
  and still reports a bbox; the descriptor and ``place_array``'s own
  response are the only place the array's identity and transform are stated;
- a route that leaves the child-bbox envelope changes the area claim without
  changing any verdict (DRC/LVS stay clean);
- the 18 analog access points issue #611 consumes are not pins -- they are
  coordinates on existing conductor, and sr2/sr3/sr4 now share x positions
  with sb/sv/sr1, so a y that is off by one inter-row offset still lands on
  *a* q pad, just the wrong sampler's;
- the ``klt erc`` tie boxes are absolute coordinates; a stale one is clean
  where the old geometry was and silent about the new.

Not wired into ``.github/workflows/ci.yml``: that file is pinned by
``signoff/block-manifest.json`` item 10 and every edit to it needs a
re-attest, so adding a step there is a curator decision, not this cell's.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_REPO_ROOT = _HERE.parent
sys.path.insert(0, str(_REPO_ROOT / "design"))
sys.path.insert(0, str(_HERE / "bin"))
from _gds_geometry import flat_extract, net_labels, probe  # noqa: E402
from _test_check import Checker  # noqa: E402

_checker = Checker()
_check = _checker.check

DIR = _HERE / "sampler_core_f1"
BASE = _HERE / "sampler_core"
GDS = DIR / "sampler_core_f1.gds"

PITCH = 55.66
ROW2_Y = 23.635
ARRAY_Y = 47.27
#: The fold: sb/sv/sr1 stay, sr2/sr3/sr4 move by (-3 pitches, +ROW2_Y).
ORIGINS = {
    "sb": (0.0, 0.0), "sv": (PITCH, 0.0), "sr1": (2 * PITCH, 0.0),
    "sr2": (0.0, ROW2_Y), "sr3": (PITCH, ROW2_Y), "sr4": (2 * PITCH, ROW2_Y),
}
ARRAY_ORIGIN = (0.0, ARRAY_Y)
ARRAY_GDS = _HERE / "ro_array_core" / "ro_array_core.gds"
DFF_GDS = _HERE / "sampler_dff" / "sampler_dff.gds"
#: The issue's baseline table (verified at e04eda6b on the committed children).
ARRAY_SHA = "4d285a2ca755a357fcec0d1bce8a5ba87cf473cd6c0bc1898797e4f682ad56fe"
DFF_SHA = "b86a56bc1bff6929826f99171a817f5475bee05f510aa1448f95938271492a7e"
#: Child-bbox arithmetic for the fold, um (== integer dbu below).
ENVELOPE_UM = (-2.265, -3.585, 216.485, 78.355)
ENVELOPE_DBU = (-2265, -3585, 216485, 78355)

SUPPLIES = ["vddr1", "vddr2", "vddr3", "vddr4", "vdd", "vss"]
#: The 18 analog access points ``layout/trng_whole/floorplan.json``
#: ``analog_ports`` documents for the one-row cell, in the folded frame:
#: the array's twelve move with the array (+ROW2_Y), the row-1 sampler taps
#: stay, sr2/sr3/sr4's q pads move with their instances.  (name, x, y,
#: layer key, expected label or the sampler whose q pad it is).
Q_X = 44.9  # sampler_dff's q pad, local x
Q_Y = 2.71  # sampler_dff's q pad, local y
ACCESS_POINTS = [
    ("en1", 5.74, 25.835 + ROW2_Y, "li", "en1"),
    ("en2", 61.04, 25.835 + ROW2_Y, "li", "en2"),
    ("en3", 116.34, 25.835 + ROW2_Y, "li", "en3"),
    ("en4", 171.64, 25.835 + ROW2_Y, "li", "en4"),
    ("vddr1", 15.0, 29.635 + ROW2_Y, "m2", "vddr1"),
    ("vddr2", 70.0, 29.635 + ROW2_Y, "m2", "vddr2"),
    ("vddr3", 132.0, 29.635 + ROW2_Y, "m2", "vddr3"),
    ("vddr4", 180.0, 29.635 + ROW2_Y, "m2", "vddr4"),
    ("vdd", 190.0, 31.135 + ROW2_Y, "m2", "vdd"),
    ("vss", 144.0, 34.435 + ROW2_Y, "m2", "vss"),
    ("clk", 108.0, -1.7, "m2", "clk"),
    ("rst_n", 124.0, 5.0, "m2", "rst_n"),
    ("raw_bit", Q_X, Q_Y, "m2", "sb"),
    ("raw_valid", PITCH + Q_X, Q_Y, "m2", "sv"),
    ("ring_bit1", 2 * PITCH + Q_X, Q_Y, "m2", "sr1"),
    ("ring_bit2", Q_X, Q_Y + ROW2_Y, "m2", "sr2"),
    ("ring_bit3", PITCH + Q_X, Q_Y + ROW2_Y, "m2", "sr3"),
    ("ring_bit4", 2 * PITCH + Q_X, Q_Y + ROW2_Y, "m2", "sr4"),
]
#: Layers a parent route adds inside a child's footprint, unchecked.  Every
#: other layer a child draws must appear in the composed cell exactly once,
#: exactly where the child's own stream has it; li1 (67/20) is checked
#: separately because a parent stub adds a landing pad on one existing pad.
ROUTING_LAYERS = {(67, 20), (67, 44), (68, 20), (68, 44), (69, 20)}
LABEL_DATATYPES = {5}
#: sampler_dff's promoted ``d`` pad, local um, and what the li1->met1
#: via-drop adds to it: two 0.125 x 0.42 um shoulders.
D_PAD = (6.665, 1.2)
LI1_SHOULDERS_UM2 = 2 * 0.125 * 0.42
DFF_BBOX_UM = (-2.265, -3.585, 50.47, 7.085)
ARRAY_BBOX_UM = (-0.585, -3.635, 216.485, 31.085)


def _load(path: Path):
    return json.loads(path.read_text())


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _close(a: float, b: float) -> bool:
    return abs(a - b) < 5e-4


# --------------------------------------------------------------------------
# the descriptor states the fold, and only the fold
# --------------------------------------------------------------------------


def check_descriptor() -> None:
    spec = _load(DIR / "cell.json")
    _check("the cell is named for its directory", spec["cell"] == "sampler_core_f1")
    stages = spec["stages"]
    names = [s["name"] for s in stages]
    _check("fifteen stages, the committed chain plus four riser stages",
           len(stages) == 15 and names[:3] == ["place", "route_supplies", "route_ctrl"]
           and names[3:7] == ["riser_m1a", "riser_m2a", "riser_m1b", "riser_m2b"]
           and names[7] == "place_array" and names[-1] == "vdd_strap3", names)
    for prev, cur in zip(stages, stages[1:]):
        core = cur["blocks"][0]
        _check(f"{cur['name']} is composed over {prev['name']}",
               core["id"] == "core" and core["cell"]["from_stage"] == prev["name"],
               core["cell"].get("from_stage"))
    place = stages[0]
    got = {k: (v["x"], v["y"]) for k, v in place["placement"]["origins_um"].items()}
    _check("six sampler_dff instances at the fold's origins (two rows, 55.66 um pitch)",
           got == ORIGINS and place["placement"]["order"] == list(ORIGINS), got)
    _check("every placed child is the committed sampler_dff stream",
           all(b["cell"]["gds_path"] == "../sampler_dff/sampler_dff.gds"
               and b["cell"]["cell_name"] == "sampler_dff" for b in place["blocks"]))
    arrays = [(s["name"], b) for s in stages for b in s["blocks"]
              if "cell" in b and b["cell"].get("cell_name") == "ro_array_core"]
    _check("exactly one stage places ro_array_core, and it is place_array",
           len(arrays) == 1 and arrays[0][0] == "place_array", [a[0] for a in arrays])
    block = arrays[0][1]
    _check("the array is the committed child stream, unrotated",
           block["cell"]["gds_path"] == "../ro_array_core/ro_array_core.gds"
           and block.get("orientation", "none") == "none", block)
    origin = stages[7]["placement"]["origins_um"]["array"]
    _check("the array sits at (0, 47.270): the committed offset plus one inter-row offset",
           _close(origin["x"], 0.0) and _close(origin["y"], ARRAY_Y), origin)
    lvs = spec["lvs"]
    _check("LVS compares against the design's own sampler_core subckt",
           lvs["reference"] == "design/sampler_core.spice" and lvs["subckt"] == "sampler_core")
    committed = _load(BASE / "cell.json")
    row = committed["stages"][0]["placement"]["origins_um"]
    _check("the committed descriptor still has its one row and its (0, 23.635) array",
           all(_close(v["y"], 0.0) for v in row.values())
           and _close(committed["stages"][3]["placement"]["origins_um"]["array"]["y"], ROW2_Y))


def check_children_are_the_committed_streams() -> None:
    _check("ro_array_core.gds is the issue's baseline stream", _sha256(ARRAY_GDS) == ARRAY_SHA)
    _check("sampler_dff.gds is the issue's baseline stream", _sha256(DFF_GDS) == DFF_SHA)

    def array_block(folder: Path) -> dict:
        resp = _load(folder / "place_array.compose.response.json")
        return next(b for b in resp["blocks"] if b["id"] == "array")

    mine, base = array_block(DIR), array_block(BASE)
    _check("place_array reads the same array bytes the committed cell did",
           mine["source_digest"] == base["source_digest"] and mine["source_digest"].startswith("sha256:"),
           (mine["source_digest"], base["source_digest"]))
    _check("gen-compose placed that array once, at (0, 47.270), orientation none",
           mine["offset_um"] == {"x": 0.0, "y": ARRAY_Y} and mine["orientation"] == "none"
           and _close(mine["bbox_um"]["y0"], ARRAY_Y - 3.635)
           and _close(mine["bbox_um"]["y1"], ARRAY_Y + 31.085), mine)


# --------------------------------------------------------------------------
# the committed verdicts
# --------------------------------------------------------------------------


def check_committed_verdicts() -> None:
    drc = _load(DIR / "drc.json")
    _check("klt drc: clean, 0 violations",
           drc["status"] == "clean" and drc["violation_count"] == 0, (drc["status"], drc["violation_count"]))
    ext = _load(DIR / "extract.json")
    _check("klt extract: 264 devices, 152 nets",
           ext["status"] == "extracted" and ext["device_count"] == 264 and ext["net_count"] == 152,
           (ext["status"], ext["device_count"], ext["net_count"]))
    lvs = _load(DIR / "lvs.json")
    counts = lvs["counts"]
    _check("klt lvs: match, 264/264 devices, 152/152 nets, 0 errors",
           lvs["status"] == "match" and lvs["error_count"] == 0
           and counts["devices"]["matched"] == counts["devices"]["reference"] == 264
           and counts["nets"]["matched"] == counts["nets"]["reference"] == 152, (lvs["status"], counts))
    _check("the one recorded mismatch is the documented topology.flattened notice",
           lvs["mismatch_count"] == 1 and lvs["mismatches"][0]["category"] == "topology.flattened",
           [m["category"] for m in lvs["mismatches"]])
    bbox = _load(DIR / "compose.response.json")["bbox_um"]
    _check("composed bbox is the F1 child-bbox envelope (no route protrudes)",
           tuple(round(bbox[k], 3) for k in ("x0", "y0", "x1", "y1")) == ENVELOPE_UM, bbox)
    w, h = ENVELOPE_UM[2] - ENVELOPE_UM[0], ENVELOPE_UM[3] - ENVELOPE_UM[1]
    _check("envelope is 218.750 x 81.940 um = 17,924.375 um2 (the issue's 17,924.4)",
           _close(w, 218.75) and _close(h, 81.94) and _close(w * h, 17924.375), (w, h, w * h))


def check_erc_report() -> None:
    erc = _load(DIR / "erc.json")
    _check("klt erc: clean, 0 findings, over this cell's GDS and spec",
           erc["erc_status"] == "clean" and erc["erc_finding_count"] == 0
           and erc["file"]["path"] == "layout/sampler_core_f1/sampler_core_f1.gds"
           and erc["spec"] == "layout/sampler_core_f1/erc-supply-spec.json",
           (erc["erc_status"], erc["erc_finding_count"]))
    _check("the report is pinned to the committed GDS bytes",
           erc["provenance"]["input"]["content_hash"] == "sha256:" + _sha256(GDS))
    _check("the report is pinned to the committed spec bytes",
           erc["provenance"]["spec"]["content_hash"] == "sha256:" + _sha256(DIR / "erc-supply-spec.json"))
    nets = {n["name"]: n for n in erc["nets"]}
    _check("vddr1-vddr4, vdd and vss each resolve to exactly one island",
           sorted(nets) == sorted(SUPPLIES)
           and all(nets[n]["matched_islands"] == nets[n]["expected_islands"] == 1 for n in SUPPLIES),
           {n: (nets[n]["matched_islands"], nets[n]["expected_islands"]) for n in nets})
    cov = erc["erc_coverage"]
    ties = sorted(f'erc.missing_tie:["{t}"]' for t in
                  ("nwell_vdd", "nwell_vddr1", "nwell_vddr2", "nwell_vddr3", "nwell_vddr4", "substrate_vss"))
    _check("all six tie declarations are checked (by well assertion), none skipped",
           sorted(cov["checked_by_well_assertion"]) == ties and cov["skipped"] == [],
           (cov["checked_by_well_assertion"], cov["skipped"]))
    spec = _load(DIR / "erc-supply-spec.json")
    boxes = {t["name"]: len(t["well_boxes"]) for t in spec["ties"]}
    _check("tie boxes: the committed counts, plus one for the split sr1|sr2 substrate cluster",
           boxes == {"nwell_vdd": 70, "nwell_vddr1": 5, "nwell_vddr2": 5, "nwell_vddr3": 5,
                     "nwell_vddr4": 5, "substrate_vss": 65}, boxes)
    base = {t["name"]: t for t in _load(BASE / "erc-supply-spec.json")["ties"]}
    moved = spec["ties"]
    _check("stackup, vias and nets are the committed spec's, verbatim",
           all({k: v for k, v in t.items() if k != "well_boxes"}
               == {k: v for k, v in base[t["name"]].items() if k != "well_boxes"} for t in moved)
           and spec["stackup"] == _load(BASE / "erc-supply-spec.json")["stackup"]
           and spec["vias"] == _load(BASE / "erc-supply-spec.json")["vias"]
           and spec["nets"] == _load(BASE / "erc-supply-spec.json")["nets"])
    sb = base["substrate_vss"]["well_boxes"]
    _check("the committed sr1|sr2 cluster was one box spanning both instances",
           any(_close(b[0], 159.43) and _close(b[2], 166.68) for b in sb), sb)
    fold = spec["ties"][-1]["well_boxes"]
    _check("it is now sr1's tap box in place and sr2's tap box one fold away",
           any(_close(b[0], 159.43) and _close(b[1], -2.49) and _close(b[2], 161.27) for b in fold)
           and any(_close(b[0], 164.84 - 3 * PITCH) and _close(b[1], -0.71 + ROW2_Y) for b in fold), fold)


# --------------------------------------------------------------------------
# geometry (needs python klayout; skipped where it is absent)
# --------------------------------------------------------------------------


def _flat(layout, cell, layer_index):
    import klayout.db as db  # noqa: PLC0415

    region = db.Region(cell.begin_shapes_rec(layer_index))
    region.merge()
    return region


def check_geometry() -> None:
    try:
        import klayout.db as db  # noqa: F401, PLC0415
    except ImportError:
        print("skip   geometry audits (python klayout not importable)")
        return
    layout = db.Layout()
    layout.read(str(GDS))
    top = layout.top_cell()
    _check("the stream's top cell is sampler_core_f1", top.name == "sampler_core_f1")
    bb = top.bbox()
    got = (bb.left, bb.bottom, bb.right, bb.top)
    _check("top-cell bbox at database-unit precision is the envelope computed from the child bboxes",
           got == ENVELOPE_DBU, got)

    def child_boxes(path: Path, origins: dict) -> None:
        child = db.Layout()
        child.read(str(path))
        ctop = child.top_cell()
        cbb = ctop.bbox()
        for name, (ox, oy) in origins.items():
            placed = db.Box(cbb.left + round(ox / layout.dbu), cbb.bottom + round(oy / layout.dbu),
                            cbb.right + round(ox / layout.dbu), cbb.top + round(oy / layout.dbu))
            for li in child.layer_indexes():
                info = child.get_info(li)
                if (info.layer, info.datatype) in ROUTING_LAYERS or info.datatype in LABEL_DATATYPES:
                    continue
                mine = _flat(layout, top, layout.layer(info.layer, info.datatype)) & db.Region(placed)
                want = _flat(child, ctop, li).moved(placed.p1 - cbb.p1)
                same = (mine ^ want).is_empty()
                if not same and (info.layer, info.datatype) == (67, 20) and ctop.name == "sampler_dff":
                    added = mine - want
                    pad = db.Point(round((ox + D_PAD[0]) / layout.dbu), round((oy + D_PAD[1]) / layout.dbu))
                    same = ((want - mine).is_empty()
                            and abs(added.area() * layout.dbu ** 2 - LI1_SHOULDERS_UM2) < 1e-6
                            and all(db.EuclidianDistance(pad, q) <= 300 for q in (added.bbox().p1, added.bbox().p2)))
                _check(f"{ctop.name} {name} layer {info.layer}/{info.datatype}: the child's geometry, once, "
                       f"at its stated origin", same)
                if not same:
                    return

    child_boxes(DFF_GDS, ORIGINS)
    child_boxes(ARRAY_GDS, {"array": ARRAY_ORIGIN})
    # Negative control (#617's convention): the same comparison at an origin
    # nobody declared must differ, or the equality above proves nothing.
    child = db.Layout()
    child.read(str(DFF_GDS))
    cbb = child.top_cell().bbox()
    stray = db.Box(cbb.left + 500, cbb.bottom, cbb.right + 500, cbb.top)
    diff_layer = child.layer(65, 20)
    stray_mine = _flat(layout, top, layout.layer(65, 20)) & db.Region(stray)
    stray_want = _flat(child, child.top_cell(), diff_layer).moved(db.Vector(500, 0))
    _check("a sampler_dff half a micron off its declared origin would be caught",
           not (stray_mine ^ stray_want).is_empty())

    dbm, l2n, regions = flat_extract(GDS)
    seen = {}
    for name, x, y, key, want in ACCESS_POINTS:
        net = probe(dbm, l2n, regions, key, x, y)
        labels = net_labels(net) if net else set()
        if want in ORIGINS:
            ok = net is not None and "q" in labels
            seen[want] = net.cluster_id if net else None
            _check(f"{name}: ({x}, {y}) met2 is {want}'s own q pad", ok, sorted(labels))
        else:
            _check(f"{name}: ({x}, {y}) lands on conductor labelled {want}",
                   net is not None and want in labels, sorted(labels))
    _check("the six q pads are six distinct nets", len(set(seen.values())) == 6, seen)
    qnets = {}
    for name, x, y, key, want in ACCESS_POINTS:
        if want in ORIGINS:
            qnets[want] = (probe(dbm, l2n, regions, key, x, y), name)
    for inst, (net, name) in qnets.items():
        ox, oy = ORIGINS[inst]
        box = db.Box(round((ox + DFF_BBOX_UM[0]) / layout.dbu), round((oy + DFF_BBOX_UM[1]) / layout.dbu),
                     round((ox + DFF_BBOX_UM[2]) / layout.dbu), round((oy + DFF_BBOX_UM[3]) / layout.dbu))
        spread = None
        for layer in regions.values():
            shapes = l2n.shapes_of_net(net, layer, False)
            if not shapes.is_empty():
                b = shapes.bbox()
                spread = b if spread is None else spread + b
        _check(f"{name}: {inst}'s q net stays inside {inst}'s footprint (so the pad at that x belongs to that instance)",
               spread is not None and box.left <= spread.left and spread.right <= box.right
               and box.bottom <= spread.bottom and spread.top <= box.top, str(spread))
    for inst, (ox, oy) in ORIGINS.items():
        net = probe(dbm, l2n, regions, "li", ox + 6.665, oy + 1.2)
        _check(f"{inst}'s d input is on the net the design gives it",
               net is not None and {"sb": "xo", "sv": "vdd", "sr1": "ro1", "sr2": "ro2",
                                    "sr3": "ro3", "sr4": "ro4"}[inst] in net_labels(net))


def main() -> int:
    check_descriptor()
    check_children_are_the_committed_streams()
    check_committed_verdicts()
    check_erc_report()
    check_geometry()
    return _checker.summary("layout/test_sampler_core_f1.py")


if __name__ == "__main__":
    raise SystemExit(main())
