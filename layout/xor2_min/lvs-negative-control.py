#!/usr/bin/env python3
"""Prove ``xor2_min``'s ``klt lvs`` match is against the halved gate, not vacuous.

``lvs.json``'s ``status: match`` compares ``xor2_min.gds`` with
``design/candidates/xor2-min/ro_array_core.spice``'s ``.subckt xor2``. That
verdict is worth as much as the comparison discriminates, and for *this* cell
one risk is specific: the candidate differs from the committed ``xor2`` only
in eight device widths, so if ``klt lvs`` did not compare ``W`` for these
devices the same layout would "match" either library and the match would say
nothing about which gate was built.

So this script re-runs the same comparison (the committed ``xor2_min.spice``
layout netlist, byte for byte) against two deliberately-wrong references and
requires both to come back ``mismatch``:

``width``
    the committed ``design/ro_array_core.spice`` ``.subckt xor2`` -- the
    unhalved gate. A match here would mean device widths are not compared.
``topology``
    the candidate library with ``Mp1`` and ``Mp3``'s gates exchanged (``a`` and
    ``an``), every width untouched. A match here would mean the gate netlist is
    not compared.

Both perturbations are on the reference side. Usage, from this directory,
after ``compose-cell.py cell.json``::

    python3 lvs-negative-control.py    # -> lvs-negative-control.json

Exits non-zero if either control matches, or if the unperturbed candidate
reference does not reproduce ``lvs.json``'s match.
"""

from __future__ import annotations

import json
import os
import pathlib
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / "bin"))
from _klt_common import run_klt, write_json  # noqa: E402
from compose_cell_lib import build_reference, extract_subckt  # noqa: E402

LAYOUT_NETLIST = HERE / "xor2_min.spice"
CANDIDATE = REPO / "design" / "candidates" / "xor2-min" / "ro_array_core.spice"
COMMITTED = REPO / "design" / "ro_array_core.spice"
BASELINE = HERE / "lvs.json"
OUT = HERE / "lvs-negative-control.json"
DECK = "sky130"


def perturb_topology(text: str) -> str:
    """Exchange the gates of ``Mp1`` (``a``) and ``Mp3`` (``an``)."""
    swapped = text.replace("XMp1 mid a vdd vdd ", "XMp1 mid an vdd vdd ").replace(
        "XMp3 y an mid vdd ", "XMp3 y a mid vdd ")
    if swapped.count("XMp1 mid an vdd vdd ") != 1 or swapped.count("XMp3 y a mid vdd ") != 1:
        raise SystemExit("topology control: the XMp1/XMp3 cards were not found")
    return swapped


def reference_lines(path: pathlib.Path, perturb=None) -> list[str]:
    lines = extract_subckt(path, "xor2")
    if perturb:
        lines = perturb("\n".join(lines) + "\n").splitlines()
    return build_reference(lines, params=None, drop_prefixes=(), drop_kwargs=())


def lvs(reference: list[str], tag: str) -> dict:
    """Run ``klt lvs`` on the committed layout netlist against *reference*."""
    with tempfile.TemporaryDirectory(prefix="xor2-min-lvs-") as tmp:
        tmp = pathlib.Path(tmp)
        (tmp / "layout.spice").write_text(LAYOUT_NETLIST.read_text())
        (tmp / "reference.spice").write_text("\n".join(reference) + "\n")
        (tmp / "request.json").write_text(json.dumps({
            "layout": {"netlist": "layout.spice"},
            "reference": {"netlist": "reference.spice", "form": "subckt-call", "deck": DECK},
        }, indent=2) + "\n")
        report = run_klt(["lvs", "request.json"],
                         env={**os.environ, "PDK": "sky130A"}, cwd=tmp)
    report["control"] = tag
    return report


def main() -> int:
    baseline = json.loads(BASELINE.read_text())
    controls = {
        "width": ("the committed, unhalved design/ro_array_core.spice .subckt xor2",
                  reference_lines(COMMITTED)),
        "topology": ("the candidate .subckt xor2 with Mp1/Mp3's gates exchanged (a <-> an)",
                     reference_lines(CANDIDATE, perturb_topology)),
    }
    positive = lvs(reference_lines(CANDIDATE), "candidate reference, unperturbed")
    reports = {name: lvs(ref, name) for name, (_, ref) in controls.items()}
    out = {
        "layout_netlist": LAYOUT_NETLIST.name,
        "candidate_reference": CANDIDATE.relative_to(REPO).as_posix(),
        "committed_reference": COMMITTED.relative_to(REPO).as_posix(),
        "baseline_status": baseline["status"],
        "baseline_counts": baseline["counts"],
        "positive_control_status": positive["status"],
        "positive_control_reproduces_baseline": (
            positive["status"] == baseline["status"]
            and positive["counts"] == baseline["counts"]),
        "all_controls_detected": all(
            reports[name]["status"] == "mismatch" for name in controls),
        "controls": {
            name: {
                "description": description,
                "status": reports[name]["status"],
                "detected": reports[name]["status"] == "mismatch",
                "counts": reports[name]["counts"],
                "mismatch_categories": sorted(
                    {m.get("category", "") for m in reports[name].get("mismatches", [])}),
            }
            for name, (description, _) in controls.items()
        },
        "provenance": {name: reports[name]["provenance"] for name in reports},
    }
    write_json(OUT, out)
    for name, control in out["controls"].items():
        print(f"{name:<10} {control['status']:<9} detected={control['detected']}  "
              f"{control['description']}")
    print(f"positive   {out['positive_control_status']:<9} "
          f"reproduces lvs.json={out['positive_control_reproduces_baseline']}")
    print(f"wrote {OUT.name}")
    return 0 if out["all_controls_detected"] and out["positive_control_reproduces_baseline"] else 1


if __name__ == "__main__":
    sys.exit(main())
