#!/usr/bin/env python3
"""Signoff LVS of the two-word digital macro (issue #979): re-run ``klt lvs``
on the committed abstract-cell extraction with the substrate-only ``VNB`` pin
removed from every standard-cell stub, so klt's ``power_connectivity`` check
reads the supply rails (``VPWR``, ``VGND``, ``VPB``) instead of the
box-centre probe artefact of klayout-tools#4571.

Why a second LVS: the P&R harness (``sim/digital-pnr/harness/
pnr-and-verify.py``) records klt's report unedited, and under its 0.8.0 pin
that report reads ``power_connectivity.status: mismatch`` on ``VNB`` alone --
the pin is bound to whatever conductor sits at the centre of its LEF box, so
one cell type's substrate pin lands on unrelated nets. Re-extracting on a
tagged build that carries the upstream fix does not clear it (measured on
0.9.1 and 0.10.9: the logic cells then bind to the deck substrate net, but
the fill cells and the antenna diode still resolve by probe, so ``VNB``
still reaches three nets; klayout-tools#10972). This is the path the
whole-block verifier already takes (``strip_substrate_pins`` in
``layout/bin/verify_whole_lib.py``): the pin is removed from the layout-side
stubs before the compare, the removal is counted here, and substrate
continuity is declared unchecked rather than inferred.

    python3 layout/bin/lvs-digital-macro.py            # klt on $PATH must be the pinned build
    python3 layout/bin/lvs-digital-macro.py --klt /path/to/pinned/klt

Writes, under layout/trng_digital_depth2/:

  trng_digital.layout.lvs.spice  the native extraction (trng_digital.layout.abstract.spice,
                                 as the P&R harness committed it) with ``VNB`` stripped
  lvs.request.json               the request compared (relative to that directory)
  lvs.json                       klt's report, unedited apart from path sanitising
  lvs-run.json                   inputs, the strip count, the verdict and the controls

Exits 2 before writing anything when the klt on offer is not the P&R
target's pinned build or the committed native netlist is not the committed
extraction's output. Exits 1 unless the report reads ``status: match`` with
zero errors and ``power_connectivity.status: match`` over exactly the three
rail pins, and both controls detect.  The native extraction, ``extract.json``
and the P&R record are read, never written.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from functools import partial
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "layout" / "bin"))
sys.path.insert(0, str(ROOT / "sim" / "bin"))
from _hashing import sha256_file  # noqa: E402
from _klt_common import BuildError, klt_version, pdk_find, pdk_root_of, run_klt_rc, write_json  # noqa: E402
from evidence_paths import sanitize_paths  # noqa: E402
from verify_whole_lib import parse_subckts, strip_substrate_pins  # noqa: E402

MACRO = ROOT / "layout" / "trng_digital_depth2"
#: The P&R target's pins: its klt pin is the build this producer must run.
PINS = ROOT / "digital" / "flow" / "place-and-route" / "depth2" / "tool-pins.json"
PDK = "sky130A"
TOP = "trng_digital"
NATIVE = "trng_digital.layout.abstract.spice"
LVS_NETLIST = "trng_digital.layout.lvs.spice"
REFERENCE = "trng_digital.routed.v"
REQUEST, REPORT, RUN = "lvs.request.json", "lvs.json", "lvs-run.json"
GDS = "trng_digital.gds"
RAILS = ("VPWR", "VGND", "VPB")
HEADER = ("* VNB removed from every standard-cell stub and instance by "
          "layout/bin/lvs-digital-macro.py (issue #979; klayout-tools#4571); "
          "see lvs-run.json")

sha256 = partial(sha256_file, prefix=True)


def request(layout_netlist: str, reference: str) -> dict:
    """The compare the P&R harness runs, on the given layout-side netlist."""
    return {"layout": {"netlist": layout_netlist, "top": TOP},
            "reference": {"netlist": reference, "form": "gate-level-verilog",
                          "library": "sky130_fd_sc_hd", "top": TOP, "deck": "sky130"}}


def run_lvs(klt: str, req: dict, path: Path, cwd: Path, env: dict) -> tuple[int, dict]:
    path.write_text(json.dumps(req, indent=2) + "\n")
    rc, report = run_klt_rc(["lvs", str(path)], env=env, cwd=cwd, klt=klt)
    if rc not in (0, 3):
        raise BuildError(f"klt lvs exited {rc}: {json.dumps(report)[:600]}")
    return rc, report


def swap_nets(text: str, a: str, b: str) -> tuple[str, str]:
    """Swap the nets on ports *a* and *b* of the first instance, in file
    order, of a pin-only stub that declares both and whose two nets differ.
    Returns the rewritten text and what was swapped."""
    stubs = {k: v["ports"] for k, v in parse_subckts(text).items() if not v["cards"]}
    out = text.split("\n")
    for n, line in enumerate(out):
        tok = line.split()
        if not (tok and tok[0][0] in "Xx" and tok[-1] in stubs):
            continue
        ports = stubs[tok[-1]]
        if a not in ports or b not in ports or len(tok) != len(ports) + 2:
            continue
        ia, ib = ports.index(a), ports.index(b)
        if tok[1 + ia] != tok[1 + ib]:
            nets = (tok[1 + ia], tok[1 + ib])
            tok[1 + ia], tok[1 + ib] = tok[1 + ib], tok[1 + ia]
            out[n] = " ".join(tok)
            return "\n".join(out), f"{tok[0]} ({tok[-1]}): {a} was {nets[0]}, {b} was {nets[1]}"
    raise BuildError(f"no instance of a pin-only stub with distinct {a}/{b} nets to swap")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--klt", default="klt", help="klt binary to run (default: the one on $PATH)")
    ap.add_argument("--allow-tool-drift", action="store_true",
                    help="run with a klt other than the pinned build and record the version that ran")
    args = ap.parse_args(argv)

    klt_version_pin = json.loads(PINS.read_text())["klt_version"]
    version = klt_version(klt=args.klt)
    if version != klt_version_pin and not args.allow_tool_drift:
        print(f"error: klt {version} != pinned {klt_version_pin} (--allow-tool-drift to proceed)",
              file=sys.stderr)
        return 2

    native = MACRO / NATIVE
    native_text = native.read_text()
    extract = json.loads((MACRO / "extract.json").read_text())
    native_sha = sha256(native)
    if extract["netlist_sha256"] != native_sha.removeprefix("sha256:"):
        print(f"error: {NATIVE} does not hash to extract.json netlist_sha256 "
              "(the committed netlist is not the committed extraction's output)", file=sys.stderr)
        return 2

    # Same PDK resolution as the P&R harness: pin the variant into $PDK and,
    # when the caller named no root, the install klt finds into $PDK_ROOT.
    env = {**os.environ, "PDK": PDK}
    if not env.get("PDK_ROOT"):
        env["PDK_ROOT"] = pdk_root_of(pdk_find(PDK, env=env, klt=args.klt, cwd=ROOT),
                                      pdk=PDK, klt=args.klt)

    stripped, facts = strip_substrate_pins(native_text, TOP)
    first, rest = stripped.split("\n", 1)
    (MACRO / LVS_NETLIST).write_text(first + "\n" + HEADER + "\n" + rest)
    rc, report = run_lvs(args.klt, request(LVS_NETLIST, REFERENCE), MACRO / REQUEST, MACRO, env)
    report = sanitize_paths(report)
    write_json(MACRO / REPORT, report)

    pc = report["power_connectivity"]
    verdict = {
        "status": report["status"], "error_count": report["error_count"],
        "mismatch_count": report["mismatch_count"], "category_counts": report["category_counts"],
        "power_connectivity_status": pc["status"], "power_pins": pc["power_pins"],
        "power_connectivity_instance_count": pc["instance_count"],
        "power_connectivity_finding_count": pc["finding_count"],
        "body_verification_status": report["body_verification"]["status"],
        "klt_exit": rc,
    }
    checks = {
        "status is match": report["status"] == "match",
        "zero errors": report["error_count"] == 0,
        "power_connectivity is match": pc["status"] == "match",
        "power_connectivity ran over exactly the rail pins": sorted(pc["power_pins"]) == sorted(RAILS),
        "no power_connectivity finding": pc["finding_count"] == 0,
        "report pins the compared layout netlist":
            report["provenance"]["input"]["content_hash"] == sha256(MACRO / LVS_NETLIST),
    }

    controls = {}
    with tempfile.TemporaryDirectory(prefix="digital-macro-lvs-") as t:
        tmp = Path(t)
        cases = (
            ("C1-rail-swap", "layout netlist: swap VPWR and VGND on one standard-cell instance",
             swap_nets(stripped, "VPWR", "VGND"),
             lambda r: r["power_connectivity"]["status"] == "mismatch"
             and bool(r["power_connectivity"]["findings"])),
            ("C2-signal-swap", "layout netlist: swap the A_N and B nets on one instance of a cell "
             "with an inverting input (a real rewiring, unlike two symmetric inputs)",
             swap_nets(stripped, "A_N", "B"),
             lambda r: r["status"] != "match" and r["error_count"] > 0),
        )
        for cid, desc, (mutated, what), detected in cases:
            (tmp / f"{cid}.spice").write_text(mutated)
            crc, rep = run_lvs(args.klt, request(f"{cid}.spice", str(MACRO / REFERENCE)),
                               tmp / f"{cid}.json", tmp, env)
            rep = sanitize_paths(rep)
            controls[cid] = {
                "mutation": f"{desc}: {what}", "detected": detected(rep), "klt_exit": crc,
                "status": rep["status"], "error_count": rep["error_count"],
                "power_connectivity_status": rep["power_connectivity"]["status"],
                "power_connectivity_rules": sorted({f["rule"] for f in rep["power_connectivity"]["findings"]}),
                "power_connectivity_pins": sorted({f["pin"] for f in rep["power_connectivity"]["findings"]}),
                "error_sample": [m["description"][:300] for m in rep["mismatches"]
                                 if m["severity"] == "error"][:3],
            }
            checks[f"{cid} detects"] = controls[cid]["detected"]
            print(cid, "OK" if controls[cid]["detected"] else "FAIL", what)

    all_ok = all(checks.values())
    write_json(MACRO / RUN, {
        "schema": "sky130-trng.digital-macro-lvs/1", "issue": 979, "top": TOP,
        "klt_version": version, "klt_version_pin": klt_version_pin,
        "klayout_version": report["provenance"]["klayout_version"],
        "request": REQUEST, "report": REPORT,
        "inputs": {name: sha256(MACRO / name) for name in (NATIVE, REFERENCE, GDS)},
        "outputs": {LVS_NETLIST: sha256(MACRO / LVS_NETLIST)},
        "substrate_pin_strip": {
            "removed_pins": ["VNB"], "reason": "klayout-tools#4571",
            "native_extraction_sha256": native_sha,
            "native_extraction_klt_version": extract["provenance"]["klt_version"],
            **facts},
        "verdict": verdict, "checks": checks, "controls": controls, "all_ok": all_ok,
    })
    for name, ok in checks.items():
        print(f"{'OK  ' if ok else 'FAIL'} {name}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except BuildError as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1)
