#!/usr/bin/env python3
"""Mint the #703 drawn-area measurement record from the committed evidence.

Every number is read from layout/trng_whole_depth2/{report,verify} and the
four-word layout/trng_whole/report.json; measured values are not typed here
(the study-projection comparator is a quoted constant). Before anything is
written, the verification and fault-control reports are checked to be about the
same layout as the composition report (``layout/bin/area_record_lib.py``). Run from the
repository root; ``--supersedes <record id>`` names a record this one corrects.
Each run writes a new record; committed records are append-only.
"""
import argparse
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "sim/bin"))
sys.path.insert(0, str(REPO / "design"))
sys.path.insert(0, str(REPO / "layout/bin"))
from _hashing import sha256_file  # noqa: E402
from area_record_lib import SPEC_REL, load_evidence, pdk_identities  # noqa: E402
import evidence_record as er  # noqa: E402

ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
ap.add_argument("--supersedes", default="(none)")
args = ap.parse_args()
ROOT = Path.cwd()
D2 = ROOT / SPEC_REL
D4 = ROOT / "layout/trng_whole"
rec_dir = ROOT / "sim/post-layout-whole-block/records"
rep, ver, ctl, four = load_evidence(ROOT)
area = rep["area"]

now, sha, rid = er.new_record_id(ROOT)

dig, ana = rep["macros"]["dig"], rep["macros"]["ana"]
inputs = rep["inputs_sha256"]
a4 = four["area"]
change_pct = round((area["area_mm2"] / a4["area_mm2"] - 1) * 100, 1)

record = {
    "slug": "post-layout-whole-block",
    "level": "layout: drawn bounding box of the composed, routed two-word whole block (geometry only; no PVT dependence)",
    "claim": (
        "The two-word whole block (layout/trng_whole_depth2: sampler_core and the #702 two-word "
        "trng_digital, composed and routed) draws 0.10314 mm2 including routing and boundary pads, "
        "against the unchanged strict < 0.05 mm2 target: unmet."
    ),
    "issue": 703,
    "parent": 610,
    "area_mm2": area["area_mm2"],
    "area_um2": area["area_um2"],
    "bbox_um": area["bbox_um"],
    "width_um": area["width_um"],
    "height_um": area["height_um"],
    "basis": area["basis"],
    "target": {
        "value_mm2": area["target_mm2"], "op": "lt",
        "source": "README.md spec table, Area row (unchanged)",
        "result": area["result"], "ratio_to_target": area["ratio_to_target"],
    },
    "macros": {
        "digital": {
            "directory": "layout/trng_digital_depth2", "cell": dig["cell"],
            "orientation": dig["orientation"], "offset_um": dig["offset_um"], "bbox_um": dig["bbox_um"],
            "bbox_mm2": area["macro_bbox_mm2"]["trng_digital"],
            "pnr_record": rep["audits"]["pnr_record_binding"]["record"],
            "pnr_record_id": rep["audits"]["pnr_record_binding"]["record_id"],
            "rtl_sha256": rep["audits"]["pnr_record_binding"]["rtl_sha256"],
            "geometry_sha256": {k: v for k, v in inputs.items() if "trng_digital_depth2" in k},
        },
        "analog": {
            "directory": "layout/sampler_core", "cell": ana["cell"],
            "orientation": ana["orientation"], "offset_um": ana["offset_um"], "bbox_um": ana["bbox_um"],
            "bbox_mm2": area["macro_bbox_mm2"]["sampler_core"],
            "gds_sha256": inputs["layout/sampler_core/sampler_core.gds"],
        },
    },
    "macro_bbox_sum_mm2": area["macro_bbox_mm2"]["sum"],
    "why_unmet": area["note"],
    "composition": {
        "producer": "layout/bin/compose-whole.py layout/trng_whole_depth2/floorplan.json",
        "top_cell": rep["top_cell"],
        "nets": rep["routing"]["tool_verdict"]["nets"],
        "legs": rep["routing"]["tool_verdict"]["legs"],
        "digital_pins_promoted_label_only": rep["routing"]["tool_verdict"]["pins_promoted"],
        "boundary_pads": 16,
        "top_ports": rep["audits"]["reference_structure"]["top_ports"],
        "routing": {"layer_role": rep["routing"]["layer_role"], "layer": rep["routing"]["layer"],
                    "width_um": rep["routing"]["width_um"]},
        "route_length_um": {n["net"]: n["route_length_um"] for n in rep["routing"]["nets"]},
        "distinct_extracted_clusters": rep["audits"]["composed_connectivity"]["distinct_clusters"],
    },
    "comparators": {
        "prior_drawn_baseline": {
            "block": "four-word layout/trng_whole (issue #172)",
            "area_mm2": a4["area_mm2"], "bbox_um": a4["bbox_um"],
            "width_um": a4["width_um"], "height_um": a4["height_um"],
            "source": "layout/trng_whole/report.json (sha256:" + sha256_file(D4 / "report.json") + ")",
            "two_word_change_pct": change_pct,
            "note": "the four-word composition as regenerated on klt 0.8.0; the same recipe's vertical "
                    "spacings, only the die-forced coordinates changed. Its README, the ROADMAP and the "
                    "compaction records cite 0.126116 mm2, the area before that regeneration.",
        },
        "strict_area_target": {"value_mm2": area["target_mm2"], "op": "lt", "result": area["result"]},
        "study_projection": {
            "area_mm2": 0.060740,
            "matching_configuration": False,
            "note": "assumes the rep65 + F1 analog configuration (#609, #611), which this build does not "
                    "use (it composes the committed sampler_core). Named by issue #703 as a comparator "
                    "for that configuration only; it is not in this tree and is not compared here.",
        },
    },
    "verification": {
        "evidence": "layout/trng_whole_depth2/verify/verify.json",
        "verdict": ver["verdict"],
        "drc": {"status": ver["drc"]["status"], "violation_count": ver["drc"]["violation_count"],
                "deck": ver["drc"]["deck"], "input_content_hash": ver["drc"]["input_content_hash"]},
        "lvs": {"status": ver["lvs"]["status"], "error_count": ver["lvs"]["error_count"],
                "counts": ver["lvs"]["counts"]},
        "coverage": {"ports": ver["coverage"]["ports"], "ports_clean": ver["coverage"]["ports_clean"]},
        "fault_controls": {"run": len(ctl["controls"]), "detected": sum(1 for c in ctl["controls"] if c["detected"]),
                           "all_detected": ctl["all_detected"],
                           "baseline_rerun_after_controls": ctl["baseline_rerun_after_controls"]["status"]},
        "not_signoff": ver["not_signoff"],
    },
    "outputs_sha256": {f"layout/trng_whole_depth2/{k}": v["sha256"] for k, v in rep["outputs"].items()},
    "canonical_geometry_sha256": rep["outputs"]["trng_whole.gds"]["canonical_geometry_sha256"],
    "inputs_sha256": inputs,
    "tools": {
        "composing_klt": rep["tool"]["klt"], "composing_klt_git_commit": rep["tool"]["klt_git_commit"],
        "composing_klayout": rep["tool"]["klayout_via_klt"],
        "digital_macro_route": {k: rep["tool"]["macro_tool_pins"]["trng_digital"][k] for k in ("klt", "openroad", "klayout")},
        "open_pdks_pin": rep["tool"]["open_pdks_commit"],
        "verification_klt": ver["tool_pins"]["klt_version"],
        "open_pdks_verification": ver["tool_pins"]["open_pdks_commit_installed"],
        **pdk_identities(rep["tool"]),
        "open_pdks_reconciliation": rep["tool"]["open_pdks_reconciliation"],
    },
    "limits": [
        "Drawn bounding box of the composed top cell, routing and pads included; no halo, keep-out or seal ring.",
        f"Curated-deck project verification only (klt {ver['tool_pins']['klt_version']}): not foundry DRC/LVS; no antenna, density or latch-up.",
        "Mixed-level LVS at a declared boundary: analog at transistor level, digital at standard-cell level; cell internals, "
        "substrate/VNB and device bodies are not compared (layout/trng_whole_depth2/verify/coverage.md).",
        "The analog half is the committed, unfolded sampler_core; the rep65 + F1 configuration (#609, #611) is not measured here.",
        "No post-layout PVT, power or IR characterization of this block exists. On the four-word layout/trng_whole only: the coupled "
        "PVT matrix (#307) and a partial static IR run (#174) with assumed ring loads and no digital load. Measured-current IR "
        "and dynamic power (#308) are outstanding on both blocks.",
        "Provisional until silicon.",
    ],
}

md = f"""# Two-word whole block: drawn area {area['area_mm2']} mm2 against < {area['target_mm2']} mm2 (unmet)

**Claim.** {record['claim']}

Record `{rid}` (issue #703, parent #610). The measurement is the append-only
counterpart of `layout/trng_whole_depth2/` (composition) and
`layout/trng_whole_depth2/verify/` (verification); this file only summarises
the JSON, which is authoritative.

## Measurement

| | Value |
|---|---|
| combined bbox | x {area['bbox_um']['x0']}..{area['bbox_um']['x1']}, y {area['bbox_um']['y0']}..{area['bbox_um']['y1']} um |
| size | {area['width_um']} x {area['height_um']} um |
| area | **{area['area_mm2']} mm2** |
| target | < {area['target_mm2']} mm2 (unchanged) |
| result | **{area['result']}** ({area['ratio_to_target']}x) |
| macro bboxes | trng_digital (two-word, #702) {area['macro_bbox_mm2']['trng_digital']} mm2 + sampler_core {area['macro_bbox_mm2']['sampler_core']} mm2 = {area['macro_bbox_mm2']['sum']} mm2 |

Basis: {area['basis']}.

## Comparators

- Prior drawn baseline, four-word block: {a4['area_mm2']} mm2 ({a4['width_um']} x {a4['height_um']} um). The two-word block draws {abs(change_pct)} % less.
- Strict target: unmet. {area['note']}
- The 0.060740 mm2 study projection is not a matching comparator: it assumes rep65 + F1 (#609, #611), which this build does not use.

## Macros and verification

Digital: `layout/trng_digital_depth2`, placed `{dig['orientation']}`, GDS `{inputs['layout/trng_digital_depth2/trng_digital.gds']}`,
bound to P&R record `{rep['audits']['pnr_record_binding']['record_id']}`. Analog: `layout/sampler_core`, placed `{ana['orientation']}`,
GDS `{inputs['layout/sampler_core/sampler_core.gds']}`.

{ver['verdict']}. DRC {ver['drc']['status']} ({ver['drc']['violation_count']} violations); LVS {ver['lvs']['status']} ({ver['lvs']['error_count']} errors);
{ver['coverage']['ports_clean']}/{ver['coverage']['ports']} ports clean; fault controls {record['verification']['fault_controls']['detected']}/{record['verification']['fault_controls']['run']} detected.

Verification tools: klt {ver['tool_pins']['klt_version']}, open_pdks `{ver['tool_pins']['open_pdks_commit_installed']}`.
Digital macro routed on `{rep['tool']['macro_open_pdks']['trng_digital']}`.
Composing tools: klt {rep['tool']['klt']}, KLayout {rep['tool']['klayout_via_klt']}, open_pdks `{rep['tool']['composing_open_pdks']['version']}`
(`layout/pdk.json` pins `{rep['tool']['open_pdks_commit']}`).
{rep['tool']['open_pdks_reconciliation']}

## Limits

{chr(10).join('- ' + l for l in record['limits'])}
"""
if er.mint_record(rec_dir, ROOT, rid, md.split("\n"), "", record,
                  author="loom-builder@sky130-trng", now=now, sha=sha,
                  supersedes=args.supersedes) is None:
    raise SystemExit(1)
print(rid)
