#!/usr/bin/env python3
"""Collect the 12-point coupled matrix's measured supply currents for #308.

Reads every grid unit's ``report.json`` (restored from the artifact store with
``klt artifact get --all --prefix .../grid- <manifest> -o DIR``), re-hashes it
against the record's ``reduction.sources[].report_sha256`` and writes the
per-point delivered currents -- the five supply rails in W1 and W2, the
``vss`` return in W2 and the W2 charge integrals -- to one JSON table that
``run-ir.py`` consumes as its measured loads.

Sign convention (``analysis/reduce-whole-block.py``): ``i(V<rail>)`` is
negative when the source delivers current, so a delivered current is
``-i(V<rail>)``; ``i(Vvss)`` is positive (the return flows into the source).

Usage: collect-currents.py RECORD.json GRID_DIR OUT.json
"""
from __future__ import annotations

import json
import tarfile
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "sim" / "bin"))
sys.path.insert(0, str(REPO / "layout" / "bin"))
from _hashing import sha256_bytes
from evidence_record import fleet_job_ids  # noqa: E402

RAILS = ("vdd", "vddr1", "vddr2", "vddr3", "vddr4")
UNITS = {"a": "A", "c": "C"}


def report_bytes(grid_dir: Path, unit: str) -> bytes:
    """Read the report from an unpacked run or directly from its restored bundle."""
    report = grid_dir / unit / "report.json"
    if report.is_file():
        return report.read_bytes()
    with tarfile.open(grid_dir / f"{unit}.tar.gz", "r:gz") as bundle:
        matches = [m for m in bundle if m.isfile() and Path(m.name).name == "report.json"]
        if len(matches) != 1:
            raise ValueError(f"{unit}: expected one report.json in restored bundle, found {len(matches)}")
        return bundle.extractfile(matches[0]).read()


def collect(record_path: Path, grid_dir: Path) -> dict:
    rec = json.loads(record_path.read_text())
    red = rec["reduction"]
    by_dir = {s["dir"]: s for s in red["sources"]}
    rows = []
    for p in red["points"]:
        src = by_dir[p["source"]]
        raw = report_bytes(grid_dir, p["source"])
        digest = sha256_bytes(raw)
        if digest != src["report_sha256"]:
            raise SystemExit(f"{p['source']}: report sha256 {digest} != record {src['report_sha256']}")
        rep = json.loads(raw)
        m = {e["name"]: e["worst_case"]["value"] for e in rep["measurements"]}
        if len(rep["measurements"]) != 917:
            raise SystemExit(f"{p['source']}: {len(rep['measurements'])} measurements, expected 917")
        row = {
            "point": p["point"], "source": p["source"], "process": p["process"],
            "temperature_c": p["temperature_c"], "vdd_v": p["vdd_v"],
            "status": p["status"], "report_sha256": digest,
            "netlist_sha256": src["netlist_sha256"],
            "remote_job_id": fleet_job_ids(rep),
            "currents": {},
            "charge_w2_c": {},
        }
        for r in RAILS:
            for w in ("w1", "w2"):
                v = -m[f"i_{r}_{w}"]
                if not (v == v and abs(v) != float("inf")):
                    raise SystemExit(f"{p['source']}: i_{r}_{w} non-finite")
                row["currents"][f"{r}_{w}_a"] = v
            row["charge_w2_c"][r] = -m[f"q_{r}_w2"]
        row["currents"]["vss_w2_return_a"] = m["i_vss_w2"]
        row["sum_w1_a"] = sum(row["currents"][f"{r}_w1_a"] for r in RAILS)
        row["sum_w2_a"] = sum(row["currents"][f"{r}_w2_a"] for r in RAILS)
        row["return_minus_sum_w2_a"] = m["i_vss_w2"] - row["sum_w2_a"]
        row["p_w1_w"] = p["vdd_v"] * row["sum_w1_a"]
        row["p_w2_w"] = p["vdd_v"] * row["sum_w2_a"]
        if abs(row["p_w2_w"] - p["power"]["p_active_w"]) > 1e-12:
            raise SystemExit(f"{p['source']}: p_w2 {row['p_w2_w']} != record {p['power']['p_active_w']}")
        rows.append(row)
    return {
        "schema": "whole-block-measured-currents/1",
        "record": str(record_path.name), "record_id": rec["record_id"],
        "record_repo_sha": rec["repo_sha"],
        "level": red["level"], "provenance": red["provenance"],
        "program": {"ts_ns": 100.0, "t0_ns": 320.0, "rst_n_release_ns": 300.0,
                    "w1_ns": [50.0, 250.0], "w2_ns": [520.0, 7770.0],
                    "ring_enable": {"delay_ns": 5.0, "width_ns": 1000.0, "period_ns": 2000.0,
                                    "duty_w1": 1.0, "duty_w2": 0.4807}},
        "sign_convention": "delivered current = -i(V<rail>) in A; vss return = +i(Vvss) in A; "
                           "power = supply_v * delivered current per rail, summed over the five rails",
        "units": {"current": "A", "charge": "C", "power": "W"},
        "windows": {"w1": "rings enabled, rst_n low, clk not started (50-250 ns)",
                    "w2": "every program cycle at Ts = 100 ns, ring enable duty 48.07 % (520-7770 ns)"},
        "points": rows,
    }


def main(argv: list[str]) -> int:
    if len(argv) != 4:
        print(__doc__)
        return 2
    out = collect(Path(argv[1]).resolve(), Path(argv[2]).resolve())
    Path(argv[3]).write_text(json.dumps(out, indent=2) + "\n")
    for r in out["points"]:
        print(f"{r['point']:>18}  W1 {r['sum_w1_a']*1e6:9.4f} uA  W2 {r['sum_w2_a']*1e6:9.4f} uA  "
              f"ret-sum {r['return_minus_sum_w2_a']*1e9:+.3f} nA  P_W1 {r['p_w1_w']*1e6:8.3f} uW  P_W2 {r['p_w2_w']*1e6:8.3f} uW")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
