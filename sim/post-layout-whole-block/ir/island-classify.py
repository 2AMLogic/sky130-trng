#!/usr/bin/env python3
"""Classify every pad-less ``vdd`` island of the met1-met5 extraction (#308).

For each ``vdd`` island the met1-met5 ``klt power`` census reports without a
pad (``sim/post-layout-whole-block/ir/summary.pads-only.measured.json``),
locate its met1 conductor in the GDS using its extracted nodes. Count the
distinct physical cuts joining that conductor to li1 or met2, and check
the full-stack (li1 + mcon) census:

* ``connected_via_li1_mcon`` -- the piece carries ``mcon`` cuts down to the
  cell-internal ``li1`` rail and no ``via`` (met1-met2) of its own, and the
  full-stack extraction merges it into the padded ``vdd`` island: the
  ``no_pad`` status is the met1-met5 stackup omitting li1/mcon, not a
  missing strap and not a floating piece;
* ``missing_strap`` -- it has no mcon and no via, or the full stack still
  reports it as its own pad-less island;
* ``unresolved`` -- anything else.

Needs the KLayout Python bindings and the GDS. Usage:
  island-classify.py [--ir-dir DIR] [--format json|text]
"""
from __future__ import annotations

import argparse
import gzip
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "layout/bin"))
from _hashing import sha256_file
from _klt_common import klayout_db

GDS = REPO / "layout" / "trng_whole" / "trng_whole.gds"


def island_contacts(db, layout, top, nodes, bbox):
    """Trace contacts across both landing layers in integer layout units."""
    if not nodes or any(n["layer"] != "met1" for n in nodes):
        raise ValueError("expected a metal-1 island")
    dbu = layout.dbu
    window = db.DBox(*bbox).to_itype(dbu).enlarged(round(0.3 / dbu))

    def shapes(layer, datatype):
        return top.begin_shapes_rec_touching(layout.layer(layer, datatype), window)

    def metal(layer):
        return db.Region(shapes(layer, 20)).merged()

    def labels(layer, region):
        names = set()
        for it in shapes(layer, 5):
            shape = it.shape()
            if shape.is_text():
                point = it.trans() * db.Point(shape.text.trans.disp)
                if any(poly.inside(point) for poly in region.each()):
                    names.add(shape.text_string)
        return sorted(names)

    # The census bbox is the extent of the solver nodes. It can contain
    # disconnected signal metal. Identify the merged polygon by membership.
    points = [db.DPoint(n["x_um"], n["y_um"]).to_itype(dbu) for n in nodes]
    conductors = [poly for poly in metal(68).each() if all(poly.inside(p) for p in points)]
    if len(conductors) != 1:
        raise ValueError("cannot identify a unique met1 conductor for the island nodes")
    tie = db.Region(conductors[0])
    li = metal(67)
    mcon = db.Region(shapes(67, 44)).merged().overlapping(tie).overlapping(li)
    via = db.Region(shapes(68, 44)).merged().overlapping(tie).overlapping(metal(69))

    def centers(region):
        points = [p.bbox().to_dtype(dbu).center() for p in region.each()]
        return sorted([round(p.x, 6), round(p.y, 6)] for p in points)

    return {"met1_labels": labels(68, tie), "li1_labels": labels(67, li.overlapping(mcon)),
            "mcon_centers_um": centers(mcon), "via_m1m2_centers_um": centers(via)}


def full_stack_connection(full, bbox):
    """Find the full-stack VDD component containing this metal-only piece.

    Components can acquire new IDs when lower layers join them. A unique
    enclosing component is necessary; overlapping candidates are ambiguous.
    """
    if not full:
        return None, None
    x0, y0, x1, y1 = bbox
    candidates = []
    for island in full["islands"]["vdd"]:
        left, bottom, right, top = island["bbox_um"]
        if left <= x0 and bottom <= y0 and x1 <= right and y1 <= top:
            candidates.append(island)
    if len(candidates) != 1:
        return None, None
    island = candidates[0]
    ident = island["island_id"]
    net = next(n for n in full["ir_drop_nets"] if n["net"] == "vdd")
    solved = next((i for i in net["islands"] if i["island_id"] == ident), {})
    pad = any(p["net"] == "vdd" and p["island_id"] == ident for p in full["pads"])
    if island["unsolved_reason"] == "no_pad" or solved.get("unsolved_reason") == "no_pad":
        return ident, False
    if (pad and net["pad_count"] > 0 and solved.get("solved") is True
            and not solved.get("unsolved_reason") and not island["unsolved_reason"]):
        return ident, True
    return ident, None


def classify(ir_dir: Path) -> dict:
    met = json.loads((ir_dir / "summary.pads-only.measured.json").read_text())
    full_path = ir_dir / "summary.pads-only.full-stack.json"
    full = json.loads(full_path.read_text()) if full_path.exists() else None
    if met["gds_sha256"] != sha256_file(GDS):
        raise ValueError("metal census does not describe the inspected GDS")
    if full and full["gds_sha256"] != met["gds_sha256"]:
        raise ValueError("censuses describe different GDS inputs")
    with gzip.open(ir_dir / "response.measured-loads.json.gz", "rt") as f:
        response = json.load(f)
    if response["provenance"]["input"]["content_hash"] != "sha256:" + met["gds_sha256"]:
        raise ValueError("island nodes and metal census describe different GDS inputs")
    network, = (n for n in response["networks"] if n["net"] == "vdd")
    nodes = {i["island_id"]: i["nodes"] for i in network["islands"]}
    db = klayout_db()
    layout = db.Layout()
    layout.read(str(GDS))
    top = layout.cell("trng_whole")
    padded = {p["island_id"] for p in met["pads"] if p["net"] == "vdd"}
    rows = []
    for isl in met["islands"]["vdd"]:
        if isl["island_id"] in padded:
            continue
        contacts = island_contacts(db, layout, top, nodes[isl["island_id"]], isl["bbox_um"])
        n_mcon = len(contacts["mcon_centers_um"])
        n_via = len(contacts["via_m1m2_centers_um"])
        full_id, merged = full_stack_connection(full, isl["bbox_um"])
        if n_mcon > 0 and n_via == 0 and merged:
            cls = "connected_via_li1_mcon"
        elif (n_mcon == 0 and n_via == 0) or merged is False:
            cls = "missing_strap"
        else:
            cls = "unresolved"
        rows.append({"island_id": isl["island_id"], "node_count": isl["node_count"], "edge_count": isl["edge_count"],
                     "bbox_um": [round(v, 3) for v in isl["bbox_um"]], "layers": "met1 only",
                     **contacts, "mcon_count": n_mcon, "via_m1m2_count": n_via,
                     "merged_into_padded_vdd_in_full_stack": merged,
                     "classification": cls, "full_stack_island": full_id,
                     "evidence": (f"met1 vdd tie with {n_mcon} distinct mcon(s) to li1 and {n_via} via(s) to met2; "
                                  + (f"connected to the pad on {full_id}" if merged else
                                     "still pad-less in the full stack" if merged is False else
                                     "full-stack pad connection unresolved"))})
    return {"gds": str(GDS.relative_to(REPO)), "gds_sha256": met["gds_sha256"],
            "klayout_version": db.__version__,
            "met1_5_census": "summary.pads-only.measured.json",
            "full_stack_census": full_path.name if full else None,
            "pad_less_vdd_island_count": len(rows),
            "counts_by_classification": {c: sum(1 for r in rows if r["classification"] == c)
                                         for c in ("connected_via_li1_mcon", "missing_strap", "unresolved")},
            "islands": rows}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ir-dir", type=Path, default=Path(__file__).resolve().parent)
    ap.add_argument("--out", type=Path, help="also write the census here")
    ap.add_argument("--format", choices=("json", "text"), default="text")
    a = ap.parse_args(argv)
    res = classify(a.ir_dir)
    if a.out:
        a.out.write_text(json.dumps(res, indent=2) + "\n")
    if a.format == "json":
        print(json.dumps(res, indent=2))
    else:
        print(json.dumps(res["counts_by_classification"]))
        for r in res["islands"]:
            print(f"{r['island_id']:7} {r['bbox_um']}  mcon={r['mcon_count']} via={r['via_m1m2_count']} "
                  f"merged={r['merged_into_padded_vdd_in_full_stack']}  {r['classification']}  {r['met1_labels']} {r['li1_labels']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
