#!/usr/bin/env python3
"""Derive layout/sampler_core_f1/erc-supply-spec.json from the committed
layout/sampler_core/erc-supply-spec.json under the F1 fold (issue #609).

The fold is rigid: sr2/sr3/sr4 move by (-166.98, +23.635), the array by
(0, +23.635), and sb/sv/sr1 stay. Every well/substrate tie box in the
committed spec is therefore carried through the transform of the geometry it
asserts -- a row-1 sampler box (y < 8 in the committed frame, x east of
sr2's left edge) by the sampler translation, an array box (y > 19) by the
array translation, anything else unchanged.

Nothing is taken on trust: for each of the six ties the script measures, in
both streams, the tap (65/44) and nwell (64/20) area inside that tie's boxes
and refuses to write the spec unless the two agree. A box that no longer sat
over the same geometry would change one of those areas.

Needs the klayout Python module the pinned klt build depends on:

    uv run --no-project --with klayout==0.30.14 python -I \
        layout/sampler_core_f1/erc-fold-ties.py
"""
import json
import sys
from pathlib import Path

import klayout.db as db

HERE = Path(__file__).resolve().parent
BASE = HERE.parent / "sampler_core"
OLD_SPEC = BASE / "erc-supply-spec.json"
OLD_GDS = BASE / "sampler_core.gds"
NEW_GDS = HERE / "sampler_core_f1.gds"
OUT = HERE / "erc-supply-spec.json"

SAMPLER_SHIFT = (-166.98, 23.635)
ARRAY_SHIFT = (0.0, 23.635)
#: Committed-frame extents the two transforms are classified by: the one
#: sampler row is y -3.585..7.085 and sr2's left edge is 164.715; the array
#: is y 20.0..54.72. One substrate cluster (2 um proximity) spans the
#: committed sr1|sr2 gap; it is split into one box per instance.
SAMPLER_Y = (-3.6, 7.1)
SAMPLER_X0 = 164.7
ARRAY_Y0 = 19.0


def classify(box):
    x0, y0, x1, y1 = box
    if y0 >= ARRAY_Y0:
        return ARRAY_SHIFT
    if y0 >= SAMPLER_Y[0] and y1 <= SAMPLER_Y[1] and x0 >= SAMPLER_X0:
        return SAMPLER_SHIFT
    return (0.0, 0.0)


def shift(box, d):
    return [round(box[0] + d[0], 4), round(box[1] + d[1], 4),
            round(box[2] + d[0], 4), round(box[3] + d[1], 4)]


def regions(gds):
    ly = db.Layout()
    ly.read(str(gds))
    top = ly.top_cell()

    def merged(num, dt):
        r = db.Region(top.begin_shapes_rec(ly.layer(num, dt)))
        r.merge()
        return r

    return ly, merged(65, 44), merged(64, 20)


def boxes_region(ly, boxes):
    r = db.Region()
    for x0, y0, x1, y1 in boxes:
        r.insert(db.Box(round(x0 / ly.dbu), round(y0 / ly.dbu),
                        round(x1 / ly.dbu), round(y1 / ly.dbu)))
    return r


def um(ly, b):
    return (b.left * ly.dbu, b.bottom * ly.dbu, b.right * ly.dbu, b.top * ly.dbu)


def split_classes(ly, tap, box):
    """The set of transforms the tap polygons inside *box* belong to.

    A 2 um proximity cluster can span two instances. Inside one row that
    changes nothing, but the one cluster over the committed sr1|sr2 gap
    holds a tap of sr1 (which stays) and a tap of sr2 (which moves), so its
    box has to come apart. A box whose taps all share one transform is
    carried whole.
    """
    r = db.Region()
    x0, y0, x1, y1 = box
    r.insert(db.Box(round(x0 / ly.dbu), round(y0 / ly.dbu),
                    round(x1 / ly.dbu), round(y1 / ly.dbu)))
    classes = set()
    for poly in tap.interacting(r).each():
        classes.add(classify(um(ly, poly.bbox())))
    return classes


def class_bound(ly, tap, box, d):
    """The part of *box*'s cluster bound covered by taps of transform *d*."""
    r = db.Region()
    x0, y0, x1, y1 = box
    whole = db.Box(round(x0 / ly.dbu), round(y0 / ly.dbu),
                   round(x1 / ly.dbu), round(y1 / ly.dbu))
    r.insert(whole)
    bound = db.Box()
    for poly in tap.interacting(r).each():
        b = poly.bbox()
        if classify(um(ly, b)) == d:
            bound += b & whole
    return list(um(ly, bound))


def main():
    spec = json.loads(OLD_SPEC.read_text())
    ly0, tap0, nw0 = regions(OLD_GDS)
    ly1, tap1, nw1 = regions(NEW_GDS)
    moved = {"sampler": 0, "array": 0, "unchanged": 0}
    split = 0
    for tie in spec["ties"]:
        new_boxes = []
        for box in tie["well_boxes"]:
            classes = split_classes(ly0, tap0, box)
            if len(classes) > 1:
                split += len(classes)
                for d in sorted(classes):
                    new_boxes.append(shift(class_bound(ly0, tap0, box, d), d))
                continue
            d = classify(box)
            moved["sampler" if d == SAMPLER_SHIFT else "array" if d == ARRAY_SHIFT else "unchanged"] += 1
            new_boxes.append(shift(box, d))
        old_a = (tap0 & boxes_region(ly0, tie["well_boxes"])).area() * ly0.dbu ** 2
        new_a = (tap1 & boxes_region(ly1, new_boxes)).area() * ly1.dbu ** 2
        old_n = (nw0 & boxes_region(ly0, tie["well_boxes"])).area() * ly0.dbu ** 2
        new_n = (nw1 & boxes_region(ly1, new_boxes)).area() * ly1.dbu ** 2
        print(f"{tie['name']:14s} tap {old_a:9.4f} -> {new_a:9.4f}  nwell {old_n:9.4f} -> {new_n:9.4f}")
        if abs(old_a - new_a) > 1e-6 or abs(old_n - new_n) > 1e-6:
            sys.exit(f"{tie['name']}: the transformed boxes do not sit on the same geometry")
        tie["well_boxes"] = new_boxes
    print("boxes moved:", moved, "boxes from split clusters:", split)
    spec["_comment"] = [
        "klt erc supply spec for the sampler_core_f1 composed GDS (issue",
        "#609, the F1 fold): the committed layout/sampler_core/",
        "erc-supply-spec.json with every ties[].well_boxes coordinate",
        "carried through the fold's rigid transforms by",
        "layout/sampler_core_f1/erc-fold-ties.py -- sr2/sr3/sr4 by",
        "(-166.98, +23.635), the array by (0, +23.635), sb/sv/sr1 unchanged.",
        "That script refuses to write this file unless the tap (65/44) and",
        "nwell (64/20) area inside each tie's boxes is identical in the two",
        "streams, and it splits the one substrate cluster that spanned the",
        "committed sr1|sr2 gap into its two instances' boxes (65 substrate",
        "boxes, where the one-row spec has 64). stackup, vias and nets are",
        "the committed spec's, verbatim;",
        "see the committed spec's own _comment for what each piece asserts.",
        "",
        "Run it against the composed, DRC- and LVS-clean cell from the repo",
        "root, on the layout/pdk.json pin (klt 0.8.0):",
        "",
        "    klt erc layout/sampler_core_f1/sampler_core_f1.gds \\",
        "      layout/sampler_core_f1/erc-supply-spec.json --format json",
        "      > layout/sampler_core_f1/erc.json",
    ]
    OUT.write_text(json.dumps(spec, indent=2) + "\n")
    print("wrote", OUT)


if __name__ == "__main__":
    main()
