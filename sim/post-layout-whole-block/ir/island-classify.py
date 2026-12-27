#!/usr/bin/env python3
"""Classify every pad-less ``vdd`` island of the met1-met5 extraction (#308).

For each ``vdd`` island the met1-met5 ``klt power`` census reports without a
pad (``sim/post-layout-whole-block/ir/summary.pads-only.measured.json``),
read the flattened records of the tested GDS around its bounding box with
``klt inspect`` and classify it against the full-stack (li1 + mcon) census:

* ``connected_via_li1_mcon`` -- the piece carries ``mcon`` cuts down to the
  cell-internal ``li1`` rail and no ``via`` (met1-met2) of its own, and the
  full-stack extraction merges it into the padded ``vdd`` island: the
  ``no_pad`` status is the met1-met5 stackup omitting li1/mcon, not a
  missing strap and not a floating piece;
* ``missing_strap`` -- it has no mcon and no via, or the full stack still
  reports it as its own pad-less island;
* ``unresolved`` -- anything else.

Needs klt and the GDS (not run in CI). Usage:
  island-classify.py [--ir-dir DIR] [--format json|text]
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "layout/bin"))
from _hashing import sha256_file

GDS = REPO / "layout" / "trng_whole" / "trng_whole.gds"


def inspect(window: str, *flags: str) -> dict:
    out = subprocess.run(["klt", "inspect", str(GDS), "--top", "trng_whole", "--flattened", "--window", window,
                          *flags, "--format", "json"], capture_output=True, text=True)
    if out.returncode != 0:
        raise SystemExit(f"klt inspect failed rc={out.returncode}: {out.stderr[-300:]}")
    return json.loads(out.stdout)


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
    padded = {p["island_id"] for p in met["pads"] if p["net"] == "vdd"}
    rows = []
    for isl in met["islands"]["vdd"]:
        if isl["island_id"] in padded:
            continue
        x0, y0, x1, y1 = isl["bbox_um"]
        w = f"{x0 - 0.3:.3f},{y0 - 0.3:.3f},{x1 + 0.3:.3f},{y1 + 0.3:.3f}"
        lab = inspect(w, "--labels")["labels"]
        cuts = inspect(w, "--shapes", "--layer", "67/44", "--layer", "68/44")["shapes"]
        li1_labels = sorted({l["text"] for l in lab if l["layer"] == 67})
        m1_labels = sorted({l["text"] for l in lab if l["layer"] == 68})
        n_mcon = sum(1 for c in cuts if c["layer"] == 67)
        n_via = sum(1 for c in cuts if c["layer"] == 68)
        full_id, merged = full_stack_connection(full, isl["bbox_um"])
        if n_mcon > 0 and n_via == 0 and merged:
            cls = "connected_via_li1_mcon"
        elif (n_mcon == 0 and n_via == 0) or merged is False:
            cls = "missing_strap"
        else:
            cls = "unresolved"
        rows.append({"island_id": isl["island_id"], "node_count": isl["node_count"], "edge_count": isl["edge_count"],
                     "bbox_um": [round(v, 3) for v in isl["bbox_um"]], "layers": "met1 only",
                     "met1_labels": m1_labels, "li1_labels": li1_labels,
                     "mcon_cuts_in_window": n_mcon, "via_m1m2_in_window": n_via,
                     "merged_into_padded_vdd_in_full_stack": merged,
                     "classification": cls, "full_stack_island": full_id,
                     "evidence": (f"met1 vdd tie carrying {', '.join(m1_labels)} over the {', '.join(li1_labels)} "
                                  f"pmos sources of a sampler-core slice; {n_mcon} mcon(s) to li1, {n_via} met1-met2 via; "
                                  + (f"connected to the pad on {full_id}" if merged else
                                     "still pad-less in the full stack" if merged is False else
                                     "full-stack pad connection unresolved"))})
    return {"gds": str(GDS.relative_to(REPO)), "gds_sha256": met["gds_sha256"],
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
            print(f"{r['island_id']:7} {r['bbox_um']}  mcon={r['mcon_cuts_in_window']} via={r['via_m1m2_in_window']} "
                  f"merged={r['merged_into_padded_vdd_in_full_stack']}  {r['classification']}  {r['met1_labels']} {r['li1_labels']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
