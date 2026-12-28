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
from _hashing import sha256_bytes, sha256_file
from _klt_common import klayout_db

GDS = REPO / "layout" / "trng_whole" / "trng_whole.gds"
MET_CENSUS = "summary.pads-only.measured.json"
FULL_CENSUS = "summary.pads-only.full-stack.json"
NODE_RESPONSE = "response.measured-loads.json.gz"


def island_contacts(db, layout, top, nodes, bbox):
    """Trace contacts across both landing layers in integer layout units."""
    if not bbox or not nodes or any(n["layer"] != "met1" for n in nodes):
        return None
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
        return None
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
    if not full or not bbox:
        return None, None
    x0, y0, x1, y1 = bbox
    candidates = []
    for island in full["islands"].get("vdd", []):
        # An undecomposed component has no extent. It could contain this
        # piece, even if a different component also encloses the piece.
        if not island["node_count"] or not island["bbox_um"]:
            return None, None
        left, bottom, right, top = island["bbox_um"]
        if left <= x0 and bottom <= y0 and x1 <= right and y1 <= top:
            candidates.append(island)
    if len(candidates) != 1:
        return None, None
    island = candidates[0]
    ident = island["island_id"]
    net = next((n for n in full["ir_drop_nets"] if n["net"] == "vdd"), None)
    if net is None:
        return ident, None
    solved = next((i for i in net["islands"] if i["island_id"] == ident), {})
    pad = any(p["net"] == "vdd" and p["island_id"] == ident for p in full["pads"])
    if island["unsolved_reason"] == "no_pad" or solved.get("unsolved_reason") == "no_pad":
        return ident, False
    if (pad and net["pad_count"] > 0 and solved.get("solved") is True
            and not solved.get("unsolved_reason") and not island["unsolved_reason"]):
        return ident, True
    return ident, None


def connection_class(n_mcon, n_via, merged):
    if n_mcon is None or n_via is None or merged is None:
        return "unresolved"
    if (n_mcon == 0 and n_via == 0) or merged is False:
        return "missing_strap"
    if n_mcon > 0 and n_via == 0:
        return "connected_via_li1_mcon"
    return "unresolved"


def verify_saved(saved, met, full, digests):
    """Bind the saved contact geometry and replay the pad-membership verdicts."""
    inputs = {name: digests[name] for name in (MET_CENSUS, FULL_CENSUS, NODE_RESPONSE)}
    if saved["gds_sha256"] != met["gds_sha256"] or saved.get("input_sha256") != inputs:
        raise ValueError("contact classification inputs differ from this census or response; rerun island-classify.py")
    pads = {p["island_id"] for p in met["pads"] if p["net"] == "vdd"}
    ties = [i for i in met["islands"]["vdd"] if i["island_id"] not in pads]
    rows = saved["islands"]
    if len(ties) != len(rows) or len(rows) != saved["pad_less_vdd_island_count"]:
        raise ValueError("contact classification does not cover the pad-less VDD islands")
    counts = dict.fromkeys(("connected_via_li1_mcon", "missing_strap", "unresolved"), 0)
    for island, row in zip(ties, rows):
        cuts, vias = row["mcon_centers_um"], row["via_m1m2_centers_um"]
        n_mcon = len(cuts) if cuts is not None else None
        n_via = len(vias) if vias is not None else None
        full_id, merged = (full_stack_connection(full, island["bbox_um"])
                           if cuts is not None and vias is not None else (None, None))
        verdict = connection_class(n_mcon, n_via, merged)
        if (row["island_id"] != island["island_id"] or row["full_stack_island"] != full_id
                or row["merged_into_padded_vdd_in_full_stack"] is not merged or row["classification"] != verdict
                or row["mcon_count"] != n_mcon or row["via_m1m2_count"] != n_via):
            raise ValueError(f"{island['island_id']}: contact classification differs from census and cut evidence")
        counts[verdict] += 1
    if saved["counts_by_classification"] != counts:
        raise ValueError("contact classification totals differ from the island verdicts")


def classify(ir_dir: Path) -> dict:
    # Identify the bytes actually classified, even during a concurrent retry.
    met_bytes = (ir_dir / MET_CENSUS).read_bytes()
    met = json.loads(met_bytes)
    full_path = ir_dir / FULL_CENSUS
    full_bytes = full_path.read_bytes() if full_path.exists() else None
    full = json.loads(full_bytes) if full_bytes is not None else None
    if met["gds_sha256"] != sha256_file(GDS):
        raise ValueError("metal census does not describe the inspected GDS")
    if full and full["gds_sha256"] != met["gds_sha256"]:
        raise ValueError("censuses describe different GDS inputs")
    compressed = (ir_dir / NODE_RESPONSE).read_bytes()
    response = json.loads(gzip.decompress(compressed))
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
        bbox = isl["bbox_um"]
        row = {key: isl[key] for key in ("island_id", "node_count", "edge_count")}
        row["bbox_um"] = [round(v, 3) for v in bbox] if bbox else None
        contacts = island_contacts(db, layout, top, nodes.get(isl["island_id"]), bbox)
        if contacts is None:
            rows.append(row | {"layers": None, "met1_labels": [], "li1_labels": [], "mcon_centers_um": None,
                               "via_m1m2_centers_um": None, "mcon_count": None, "via_m1m2_count": None,
                               "merged_into_padded_vdd_in_full_stack": None, "full_stack_island": None,
                               "classification": "unresolved", "evidence": "cannot identify the met1 conductor"})
            continue
        n_mcon = len(contacts["mcon_centers_um"])
        n_via = len(contacts["via_m1m2_centers_um"])
        full_id, merged = full_stack_connection(full, isl["bbox_um"])
        cls = connection_class(n_mcon, n_via, merged)
        rows.append({**row, "layers": "met1 only",
                     **contacts, "mcon_count": n_mcon, "via_m1m2_count": n_via,
                     "merged_into_padded_vdd_in_full_stack": merged,
                     "classification": cls, "full_stack_island": full_id,
                     "evidence": (f"met1 vdd tie with {n_mcon} distinct mcon(s) to li1 and {n_via} via(s) to met2; "
                                  + (f"connected to the pad on {full_id}" if merged else
                                     "still pad-less in the full stack" if merged is False else
                                     "full-stack pad connection unresolved"))})
    return {"gds": str(GDS.relative_to(REPO)), "gds_sha256": met["gds_sha256"],
            "klayout_version": db.__version__,
            "input_sha256": {MET_CENSUS: sha256_bytes(met_bytes),
                             FULL_CENSUS: sha256_bytes(full_bytes) if full_bytes is not None else None,
                             NODE_RESPONSE: sha256_bytes(compressed)},
            "met1_5_census": MET_CENSUS,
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
