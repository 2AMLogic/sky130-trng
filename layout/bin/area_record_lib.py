"""Bind the #703 area record's evidence by digest before anything is published."""
from __future__ import annotations

import json
from pathlib import Path

from _hashing import sha256_file

SPEC_REL = "layout/trng_whole_depth2"
#: The fault controls ``verify-whole.py`` defines, each required exactly once.
CONTROL_IDS = (
    "swap-analog-ring-bits",
    "swap-digital-bus-bits",
    "swap-interface-reference",
    "disconnect-raw-bit",
    "short-ring-supply-to-logic-supply",
)


def pdk_identities(tool: dict) -> dict:
    """The PDK the digital macro was routed on and the one that composed it."""
    return {
        "open_pdks_digital_macro_route": tool["macro_open_pdks"]["trng_digital"],
        "open_pdks_composition": tool["composing_open_pdks"]["version"],
    }


def layout_netlist_matches(verify_dir: Path, verification: dict) -> bool:
    """Is the committed layout-side LVS netlist the file the recorded LVS run
    read? A stored file against its own run: a fresh extraction may number its
    anonymous nets differently, so this never compares across runs."""
    netlist = verify_dir / "trng_whole.layout.spice"
    return netlist.is_file() and sha256_file(netlist) == verification["lvs"]["layout_netlist_sha256"]


def load_evidence(root: Path) -> tuple[dict, dict, dict, dict]:
    """(composition, verification, controls, four-word) reports, bound by digest.

    Raises ``SystemExit`` unless the composition's outputs are the files on
    disk, the verification read exactly those files, the layout-side LVS
    netlist is the one that run compared, and the fault controls
    ran on that GDS and LVS reference and all detected their defect.
    """
    def load(path: str) -> dict:
        return json.loads((root / path).read_text())

    def need(ok: bool, what: str) -> None:
        if not ok:
            raise SystemExit(f"error: {what}; no record written")

    rep = load(f"{SPEC_REL}/report.json")
    ver = load(f"{SPEC_REL}/verify/verify.json")
    ctl = load(f"{SPEC_REL}/verify/controls/controls.json")
    four = load("layout/trng_whole/report.json")

    for name, output in rep["outputs"].items():
        need(sha256_file(root / SPEC_REL / name, prefix=True) == output["sha256"],
             f"{SPEC_REL}/{name} is not the file the composition report names")
    read = ver["inputs_sha256"]
    wanted = [f"{SPEC_REL}/{n}" for n in ("trng_whole.gds", "trng_whole.ref.spice", "report.json", "interface.json")]
    need(set(wanted) <= set(read), "verify.json does not name this composition's files")
    for path, digest in read.items():
        need(sha256_file(root / path) == digest, f"verify.json read a different {path}")
    gds = read[f"{SPEC_REL}/trng_whole.gds"]
    need(ver["drc"]["input_content_hash"] == f"sha256:{gds}", "the DRC run read a different GDS")
    need(ver["drc"]["status"] == "clean" and ver["lvs"]["status"] == "match" and ver["lvs"]["error_count"] == 0,
         "the verification did not pass")
    reference = sha256_file(root / SPEC_REL / "verify/lvs.ref.spice")
    need(ver["reference"]["sha256"] == reference == ver["lvs"]["reference_sha256"],
         "verify.json used a different LVS reference")
    need(layout_netlist_matches(root / SPEC_REL / "verify", ver),
         "the committed layout-side LVS netlist is not the one the recorded LVS run read")
    need(ctl["golden_gds_sha256"] == gds, "the fault controls ran on a different GDS")
    need(ctl["reference_sha256"] == reference, "the fault controls ran on a different LVS reference")
    need(sorted(c["id"] for c in ctl["controls"]) == sorted(CONTROL_IDS),
         "the fault-control report does not hold each expected control exactly once")
    for control in ctl["controls"]:
        need(control["detected"] is True and control["golden_unchanged"] is True,
             f"fault control {control['id']} did not pass")
    need(ctl["all_detected"] is True and ctl["golden_gds_unchanged"] is True
         and ctl["baseline_rerun_after_controls"]["status"] == "match", "the fault controls did not pass")
    need(rep["area"]["area_mm2"] == 0.10314 and rep["area"]["result"] == "Unmet",
         "the composed area differs from the one this record's claim states")
    return rep, ver, ctl, four
