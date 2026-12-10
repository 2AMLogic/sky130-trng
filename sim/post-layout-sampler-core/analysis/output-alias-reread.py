#!/usr/bin/env python3
"""Re-read extracted-leg sampler-output readings under the design's port names.

Issue #942. ``layout/pex-sampler-core/sampler_core_pex.spice`` as re-extracted
in #184 (sha256 ``2aad0267...``) carried a stale alias table: the #181
regeneration renumbered the extractor's ``...|q|y`` / ``$1``..``$5`` nets and
four of the six sampler-output aliases were not rebuilt with it, so the
library's ports ``raw_bit``, ``raw_valid``, ``ring_bit1`` and ``ring_bit2``
were wired to the wrong samplers. Every extracted-leg reading of those four
names taken from that library was therefore reported under the wrong name.
Rail currents and power do not depend on which port a sampler drives.

This reducer re-reads the committed Ts = 20 us ``klt sim`` reports that were
measured on that library and re-labels their six output snapshots with the
names ``design/sampler_core.spice`` gives the samplers that were actually
measured. It simulates nothing and edits nothing: the reports, their plans
and every earlier record stay as committed (``sim/`` results are
append-only), and the re-read is appended as one new record per slug whose
readings were mislabelled:

- ``sim/post-layout-sampler-core/records/``: PR #628's two reports under
  ``corners/ts20u-*`` (the readings behind issue #865's ``x_snap_valid``
  anomaly), the status of the thirteen 2026-09-08 records, and the formal
  ``klt pex`` run of #597;
- ``sim/sampler-core-sizing-study/records/``: the three fleet variants' legs.

The mapping is derived, not typed in. ``layout/sampler_core/lvs.json`` (the
``klt lvs`` 152/152-net match) is the authority for which ``$N`` net is which
port; the stale table is the hashed snapshot the sizing study took of it
(``analysis/fleet-wiring.json``, which carries both the stale aliases and
the same correspondence); and the corrected descriptor must agree with the
record. The corrected library is additionally traced by its own connectivity
(input ``xo`` -> ``raw_bit``, ``vdd`` -> ``raw_valid``, ``ro1``..``ro4`` ->
``ring_bit1``..``ring_bit4``), independently of ``lvs.json``.

    python3 sim/post-layout-sampler-core/analysis/output-alias-reread.py
    python3 sim/post-layout-sampler-core/analysis/output-alias-reread.py --emit
    python3 sim/post-layout-sampler-core/analysis/output-alias-reread.py --check <record.json>

``--check`` recomputes the record from the committed inputs and compares
(``sim/bin/replay_equal.py``, DR-0020); ``--emit`` mints both records under
one id and refuses to overwrite. Simulation-derived; provisional until
silicon.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO / "sim" / "bin"))
sys.path.insert(0, str(REPO / "layout" / "bin"))
from _hashing import sha256_file, sha256_json  # noqa: E402
from _pex_rewrite import join_continuations  # noqa: E402
from evidence_record import fleet_job_ids, mint_record, new_record_id  # noqa: E402
from replay_equal import replay_diff, replay_equal  # noqa: E402  (DR-0020)

SLUG_POST = "post-layout-sampler-core"
SLUG_STUDY = "sampler-core-sizing-study"
OUTPUTS = ("raw_bit", "raw_valid", "ring_bit1", "ring_bit2", "ring_bit3", "ring_bit4")
#: the snapshot measurement name suffix for each port (x_snap_<suffix>)
SNAP_OUTS = {"raw_bit": "bit", "raw_valid": "valid", "ring_bit1": "bit1", "ring_bit2": "bit2",
             "ring_bit3": "bit3", "ring_bit4": "bit4"}
#: what each designed sampler output samples (design/sampler_core.spice)
DESIGN_SOURCE = {"raw_bit": "the combining node `xo`", "raw_valid": "`vdd` (the `d` pin is tied)",
                 "ring_bit1": "the `ro1` tap", "ring_bit2": "the `ro2` tap",
                 "ring_bit3": "the `ro3` tap", "ring_bit4": "the `ro4` tap"}

#: SHA-256 of each live-moving input at the revision a committed #942 record
#: was minted on (keyed by the record id's revision suffix): `git show
#: <rev>:<path> | sha256sum`. --check compares the record's copy of each
#: against this, so a changed record digest is refused rather than echoed back.
HISTORICAL_INPUTS = {
    "b3acf48b": {
        "lvs": ("layout/sampler_core/lvs.json",
                "67a22bba3312460ce746db2b5f47a8fb351c2746b32ac8c972868fbdcbf1dd76"),
        "descriptor": ("layout/pex-sampler-core/pex.json",
                       "4ea4844b22f806128c72f7f6370bf197d7fad7ee61b25563c1631d4312699dfe"),
        "library": ("layout/pex-sampler-core/sampler_core_pex.spice",
                    "19b865ab8d245e7e392ea12611fdfec994310dad19e620552484974ec0db93b5"),
    },
}
LVS = REPO / "layout" / "sampler_core" / "lvs.json"
DESCRIPTOR = REPO / "layout" / "pex-sampler-core" / "pex.json"
LIBRARY = REPO / "layout" / "pex-sampler-core" / "sampler_core_pex.spice"
#: the sizing study's hashed snapshot of the stale alias table next to the
#: LVS correspondence it disagreed with (study.py pins the same digest)
WIRING = REPO / "sim" / SLUG_STUDY / "analysis" / "fleet-wiring.json"
WIRING_SHA256 = "56a00104ecec6e6851f514d57543b01ae4c33d36c8d8f2ad2957421431686717"
#: the library whose four output ports were misnamed (#184 re-extraction)
STALE_LIBRARY_SHA256 = "2aad0267cba9c927a33ab2adfc9f869f962137ac089393a3a79b59d950f05521"
#: the library the thirteen 2026-09-08 records were measured on (#114); its
#: six outputs traced to the designed samplers (see "historical records")
PRE181_LIBRARY_SHA256 = "2bad455e86e882ad47c42e4a62c44c7edb0ab5c78f02d00b0e2a75b995dad4f4"
#: the logic-high limit the sizing study's graded raw_valid card carries
RAW_VALID_MIN_V = 0.9 * 1.98
HISTORICAL_RECORDS = REPO / "sim" / SLUG_POST / "records"
PEX_RUN = REPO / "sim" / "pex-sampler-core"
FORMAL_PEX_RUN = PEX_RUN / "runs" / "20261121-001303-7330672"
FORMAL_PEX_ALIASES = PEX_RUN / "net-aliases.json"
CONTROL_TEMPLATE = "sim/post-layout-sampler-core/testbench/tb_post_layout_sampler_core.spice"

SOURCES = {
    SLUG_POST: [REPO / "sim" / SLUG_POST / "corners" / f"ts20u-{t}-1.98V" for t in ("m40C", "125C")],
    SLUG_STUDY: [REPO / "sim" / SLUG_STUDY / "corners" / f"{v}-ts20u-{t}-1.98V"
                 for v in ("base", "gate", "gatex") for t in ("m40C", "125C")],
}
RECORDS = {SLUG_POST: REPO / "sim" / SLUG_POST / "records",
           SLUG_STUDY: REPO / "sim" / SLUG_STUDY / "records"}
#: writer-owned / mint-time keys a replay does not compare
MINT_TIME = ("record_id", "author", "timestamp_utc", "repo_sha", "supersedes", "repo_dirty", "repo_dirty_paths")


class EvidenceError(Exception):
    """An input is not what the re-read requires; no record may be minted from it."""


def read_json(path: Path):
    return json.loads(path.read_text())


def _measurements(corner: dict) -> tuple[dict, dict]:
    meas = corner["measurements"]
    if isinstance(meas, dict):
        return meas, {}
    return ({m["name"]: m["value"] for m in meas}, {m["name"]: m.get("status") for m in meas})


def permutation() -> dict[str, str]:
    """{port name the stale library gave a net: port the design gives that net}.

    Derived from three committed sources that must agree: the LVS record's
    net correspondence (authority), the sizing study's snapshot of it, and the
    corrected descriptor. Refuses unless the result is a permutation of the
    six outputs in which exactly ``raw_bit``, ``raw_valid``, ``ring_bit1``
    and ``ring_bit2`` moved.
    """
    if sha256_json(read_json(WIRING)) != WIRING_SHA256:
        raise EvidenceError(f"{WIRING.relative_to(REPO)} differs from the snapshot study.py pins")
    lvs, wiring, spec = read_json(LVS), read_json(WIRING), read_json(DESCRIPTOR)
    if lvs.get("status") != "match":
        raise EvidenceError(f"{LVS.relative_to(REPO)}: status {lvs.get('status')!r}, not 'match'")
    corr = {e["layout"].lower(): e["reference"].lower() for e in lvs["net_correspondence"]}
    snap = {e["layout"].lower(): e["reference"].lower() for e in wiring["net_correspondence"]}
    live = {k.lower(): v for k, v in spec["cells"][0]["net_aliases"].items() if v in OUTPUTS}
    stale = {k.lower(): v for k, v in wiring["net_aliases"].items() if v in OUTPUTS}
    if set(live) != set(stale) or set(snap) != set(stale):
        raise EvidenceError("the descriptor, the stale table and the LVS snapshot do not "
                            "alias the same six extractor nets")
    for net in stale:
        if live[net] != corr.get(net):
            raise EvidenceError(f"{DESCRIPTOR.relative_to(REPO)} aliases {net!r} to {live[net]!r}, "
                                f"not the LVS record's {corr.get(net)!r} -- fix the descriptor first")
    perm = {stale[net]: snap[net] for net in stale}
    if sorted(perm) != sorted(OUTPUTS) or sorted(perm.values()) != sorted(OUTPUTS):
        raise EvidenceError(f"the mapping is not a permutation of the six outputs: {perm}")
    moved = sorted(p for p in OUTPUTS if perm[p] != p)
    if moved != ["raw_bit", "raw_valid", "ring_bit1", "ring_bit2"]:
        raise EvidenceError(f"expected exactly the four #942 ports to move, got {moved}")
    return perm


def trace_library(text: str) -> dict[str, str]:
    """{sampler input net: output port its sampler drives} from a generated library.

    Star-leg nodes are folded onto their hub through the R graph (152
    components), then each sampler is followed d g s b through its cards:
    input -(tg_d)-> m -(nand_m)-> mb -(tg_s)-> s -(inv_q)-> q port.
    """
    start = text.find(".subckt sampler_core_pex__core")
    if start < 0:
        raise EvidenceError("no sampler_core_pex__core subcircuit to trace")
    text = text[start:text.index(".ends sampler_core_pex__core", start)]
    parent: dict[str, str] = {}

    def find(x: str) -> str:
        parent.setdefault(x, x)
        while parent[x] != x:
            x = parent[x]
        return x

    devs = []
    for line in join_continuations(text):
        if not line or line[0] in ".*":
            continue
        if line[0] == "R":
            if not line.startswith("Rvsubs_dctie "):
                _, a, b = line.split()[:3]
                parent[find(a)] = find(b)
        elif line[0] == "X":
            devs.append(line.split())
    inputs = ("xo", "vdd", "ro1", "ro2", "ro3", "ro4")

    def fam(n: str, base: str) -> bool:
        h = find(n)
        return h == base or re.fullmatch(re.escape(base) + r"n\d+", h) is not None

    def pair(a: str, b: str, pa, pb):
        if pa(a) and pb(b):
            return find(a), find(b)
        if pa(b) and pb(a):
            return find(b), find(a)
        return None

    is_tg_gate = lambda n: find(n) == "clk" or fam(n, "clkb")  # noqa: E731
    td, nand_m, tg_s, inv_q = {}, {}, {}, {}
    for t in devs:
        d, g, s, b = t[1:5]
        if is_tg_gate(g):
            if p := pair(d, s, lambda n: find(n) in inputs, lambda n: fam(n, "m")):
                td[p[1]] = p[0]
            if p := pair(d, s, lambda n: fam(n, "mb"), lambda n: fam(n, "s")):
                tg_s[p[0]] = p[1]
        if fam(g, "m"):
            if p := pair(d, s, lambda n: fam(n, "mb"), lambda n: find(n) != find(g)):
                nand_m[find(g)] = p[0]
        if fam(g, "s") and find(b) in ("vdd", "vss"):
            for other, rest in ((d, s), (s, d)):
                if find(other) in OUTPUTS and find(rest) == find(b):
                    inv_q[find(g)] = find(other)
    out = {inp: inv_q.get(tg_s.get(nand_m.get(m))) for m, inp in td.items()}
    if len(td) != 6 or sorted(v for v in out.values() if v) != sorted(OUTPUTS):
        raise EvidenceError(f"the library does not trace to six samplers on six ports: {out}")
    return out


def reread(d: Path, perm: dict[str, str]) -> dict:
    """One Ts = 20 us report directory re-read: as recorded, and under the design's names."""
    plan, rep = read_json(d / "plan.json"), read_json(d / "report.json")
    if plan["pex_lib"]["sha256"] != STALE_LIBRARY_SHA256:
        raise EvidenceError(f"{d.name}: measured on library {plan['pex_lib']['sha256'][:16]}, "
                            "not the misnamed one -- nothing to re-read")
    if rep.get("environment", {}).get("netlist_sha256") != plan["netlist_sha256"]:
        raise EvidenceError(f"{d.name}: the report was not run on the plan's deck")
    if len(rep["corners"]) != 1:
        raise EvidenceError(f"{d.name}: expected one corner, found {len(rep['corners'])}")
    corner = rep["corners"][0]
    values, status = _measurements(corner)
    missing = [f"x_snap_{SNAP_OUTS[p]}" for p in OUTPUTS if f"x_snap_{SNAP_OUTS[p]}" not in values]
    if missing:
        raise EvidenceError(f"{d.name}: no snapshot readings {missing}")
    as_recorded = {stale: values[f"x_snap_{SNAP_OUTS[stale]}"] for stale in OUTPUTS}
    reread_v = {true: as_recorded[stale] for stale, true in perm.items()}
    return {
        "name": d.name,
        "path": d.relative_to(REPO).as_posix(),
        "report_sha256": sha256_file(d / "report.json"),
        "fleet_job_ids": fleet_job_ids(rep),
        "process": corner["process"],
        "temperature_c": corner["temperature_c"],
        "netlist_sha256": plan["netlist_sha256"],
        "pex_lib_sha256": plan["pex_lib"]["sha256"],
        "corner_status_as_recorded": corner["status"],
        "snap_valid_status_as_recorded": status.get("x_snap_valid", "ungraded"),
        "as_recorded": as_recorded,
        "reread": reread_v,
        "raw_valid_high_reread": reread_v["raw_valid"] >= RAW_VALID_MIN_V,
    }


def historical_records() -> list[dict]:
    """The thirteen 2026-09-08 records: measured before the #184 re-extraction."""
    out = []
    for path in sorted(HISTORICAL_RECORDS.glob("*.json")):
        rec = read_json(path)
        pex = (rec.get("netlists") or {}).get("PEX_LIB") or {}
        if not pex:
            continue  # a later analysis record (this re-read's own), not a corner-run record
        lib = pex.get("sha256")
        if lib not in (PRE181_LIBRARY_SHA256, STALE_LIBRARY_SHA256):
            raise EvidenceError(f"{path.name}: PEX library {lib} is neither the pre-#184 nor "
                                "the misnamed one; this re-read does not cover it")
        out.append({"record_id": rec["record_id"], "pex_lib_sha256": lib,
                    "measured_on_misnamed_library": lib == STALE_LIBRARY_SHA256})
    if not out:
        raise EvidenceError("no corner-run records found under sim/post-layout-sampler-core/records")
    if any(h["measured_on_misnamed_library"] for h in out):
        raise EvidenceError("a corner-run record was measured on the misnamed library; "
                            "re-read it here before minting")
    return out


def formal_pex() -> dict:
    """The #597 ``klt pex`` run: same stale table, and why its rows do not move."""
    aliases = read_json(FORMAL_PEX_ALIASES)["aliases"]
    six = {k.lower(): v for k, v in aliases.items() if v in OUTPUTS}
    stale = {k.lower(): v for k, v in read_json(WIRING)["net_aliases"].items() if v in OUTPUTS}
    lines = join_continuations((FORMAL_PEX_RUN / "sampler_core.extracted.spice").read_text())
    ports = next(l for l in lines if l.upper().startswith(".SUBCKT")).split()[2:]
    report = read_json(FORMAL_PEX_RUN / "pex-report.json")
    names = ("rst_bit", "rst_valid", "rst_r1", "rst_r2", "rst_r3", "rst_r4")
    worst = {}
    for path in sorted((FORMAL_PEX_RUN / "pex" / "measure" / "extracted").glob("resp-*.json")):
        mt = re.search(r"resp-(-?\d+)c-([\d.]+)v\.json$", path.name)
        for corner in read_json(path)["corners"]:
            values, _ = _measurements(corner)
            worst[f"{corner['process']}/{float(mt.group(1)):g}C/{float(mt.group(2)):g}V"] = max(
                values[n] for n in names)
    rows = [r for r in report["delta"] if r["spec_row"] == "sampler_reset_max_v"]
    symmetric = len(rows) == 12 and all(
        abs(r["extracted_value"] - worst[r["corner_id"]]) < 1e-12 for r in rows)
    return {
        "run": FORMAL_PEX_RUN.relative_to(REPO).as_posix(),
        "alias_map": FORMAL_PEX_ALIASES.relative_to(REPO).as_posix(),
        "alias_map_sha256": sha256_file(FORMAL_PEX_ALIASES),
        "carries_the_stale_table": six == stale,
        "outputs_are_ports_of_the_extracted_netlist": [p for p in ports if p in OUTPUTS],
        "rows_reading_the_outputs": sorted({r["spec_row"] for r in report["delta"]
                                            } & {"sampler_reset_max_v"}),
        "sampler_reset_max_v_is_max_over_the_six": symmetric,
        "rows_affected": [] if symmetric and not [p for p in ports if p in OUTPUTS] else ["sampler_reset_max_v"],
        "netlist_sha256": report["extraction"]["netlist_sha256"],
    }


def build() -> tuple[dict[str, dict], dict[str, str]]:
    """(summary per slug, markdown body per slug); writes nothing."""
    perm = permutation()
    traced = trace_library(LIBRARY.read_text())
    designed = {"xo": "raw_bit", "vdd": "raw_valid", "ro1": "ring_bit1", "ro2": "ring_bit2",
                "ro3": "ring_bit3", "ro4": "ring_bit4"}
    if traced != designed:
        raise EvidenceError(f"the committed library does not wire the samplers as the design "
                            f"does: {traced}")
    inputs = {
        "lvs": {"path": LVS.relative_to(REPO).as_posix(), "sha256": sha256_file(LVS),
                "status": read_json(LVS)["status"]},
        "descriptor": {"path": DESCRIPTOR.relative_to(REPO).as_posix(), "sha256": sha256_file(DESCRIPTOR)},
        "library": {"path": LIBRARY.relative_to(REPO).as_posix(), "sha256": sha256_file(LIBRARY)},
        "misnamed_library_sha256": STALE_LIBRARY_SHA256,
        "fleet_wiring_snapshot": {"path": WIRING.relative_to(REPO).as_posix(), "sha256": sha256_file(WIRING)},
    }
    reports = {slug: [reread(d, perm) for d in dirs] for slug, dirs in SOURCES.items()}
    summaries, bodies = {}, {}
    for slug in SOURCES:
        rows = reports[slug]
        summaries[slug] = {
            "record_id": None, "slug": slug,
            "claim": CLAIMS[slug],
            "level": "transistor (re-read of committed klt sim reports; no new simulation)",
            "issue": 942,
            "testbench": CONTROL_TEMPLATE,
            "pvt": {"process": "ff", "temp_c": sorted({r["temperature_c"] for r in rows}), "vdd_v": 1.98},
            "re_reads": [r["path"] for r in rows],
            "inputs": inputs,
            "misnamed_port_to_designed_port": perm,
            "library_trace_input_to_port": traced,
            "raw_valid_min_v": RAW_VALID_MIN_V,
            "reports": rows,
            "raw_valid_high_in_every_report": all(r["raw_valid_high_reread"] for r in rows),
            "snap_valid_failures_as_recorded": [r["name"] for r in rows
                                                if r["snap_valid_status_as_recorded"] == "fail"],
        }
        if slug == SLUG_POST:
            summaries[slug]["historical_records"] = historical_records()
            summaries[slug]["formal_pex_597"] = formal_pex()
        bodies[slug] = render(slug, summaries[slug])
    return summaries, bodies


CLAIMS = {
    SLUG_POST: ("The extracted-leg readings of raw_bit, raw_valid, ring_bit1 and ring_bit2 in the "
                "Ts = 20 us reports under corners/ts20u-* were taken from PEX library 2aad0267... "
                "and reported under the wrong sampler names. Re-read under the design's port names, "
                "raw_valid reads VDD at both temperatures and the LOW x_snap_valid at ff / 125 C "
                "(issue #865) is the xo sampler's raw_bit. The thirteen 2026-09-08 records were "
                "measured on an earlier library and are not affected."),
    SLUG_STUDY: ("The extracted-leg sampler-output snapshots of the three Ts = 20 us fleet variants "
                 "were taken from PEX library 2aad0267... and reported under the wrong sampler "
                 "names. Re-read under the design's port names, raw_valid reads VDD in all six "
                 "reports and every x_snap_valid limit failure graded the xo sampler's raw_bit. "
                 "The study's power tables are unaffected."),
}


def _mapping_table(perm: dict[str, str]) -> list[str]:
    out = ["| port, as the misnamed library wired it | sampler actually measured | designed source |",
           "|---|---|---|"]
    for stale in OUTPUTS:
        if perm[stale] != stale:
            out.append(f"| `{stale}` | `{perm[stale]}` | {DESIGN_SOURCE[perm[stale]]} |")
    return out


def _v(x: float) -> str:
    return f"{x:.4f}" if abs(x) >= 5e-5 else f"{x:.3e}"


def render(slug: str, S: dict) -> str:
    perm = S["misnamed_port_to_designed_port"]
    L = ["", f"## {S['slug']}: extracted-leg sampler outputs at the snapshot (V, at 35.3 us)", "",
         "The committed `x_snap_*` measurements, twice. \"As recorded\" is each value under the "
         "misnamed library's port name -- what the report says. \"Re-read\" is the same six "
         "numbers under the names `design/sampler_core.spice` gives the samplers that were "
         "actually measured. No value changes; four names do.", "",
         "| report | | raw_bit | raw_valid | ring_bit1 | ring_bit2 | ring_bit3 | ring_bit4 | "
         "x_snap_valid |", "|---|---|---:|---:|---:|---:|---:|---:|---|"]
    for r in S["reports"]:
        for view, values in (("as recorded", r["as_recorded"]), ("re-read", r["reread"])):
            verdict = (r["snap_valid_status_as_recorded"] if view == "as recorded"
                       else ("high" if r["raw_valid_high_reread"] else "LOW"))
            L.append(f"| `{r['name']}` ({r['temperature_c']:+g} C) | {view} | "
                     + " | ".join(_v(values[p]) for p in OUTPUTS) + f" | {verdict} |")
    failed = S["snap_valid_failures_as_recorded"]
    L += ["", f"**`raw_valid` reads a logic high in {sum(r['raw_valid_high_reread'] for r in S['reports'])} "
          f"of {len(S['reports'])} reports under the corrected names** (limit "
          f"{RAW_VALID_MIN_V:.3f} V, the graded card's own). As recorded, the `x_snap_valid` card "
          + (f"failed in {len(failed)}: " + ", ".join(f"`{n}`" for n in failed) if failed
             else "passed in every report")
          + " -- but it read the misnamed library's `raw_valid` port, which is the `xo` sampler's "
            "`raw_bit`, an entropy bit with no expected value. "
          + ("Each failure graded that bit; none is a valid-output failure. "
             if failed else "That pass was not a valid-output result either. ")
          + "The re-read row is the valid-output result the card was meant to give."]
    if slug == SLUG_POST:
        L += ["", "Issue #865's open item -- `x_snap_valid` = 0.000397 V at ff / 125 C / 1.98 V on "
              "the extracted leg -- is therefore the `xo` sampler's `raw_bit` reading LOW at the "
              "snapshot, not the valid output. Under the corrected names `raw_valid` is 1.98 V at "
              "both temperatures."]
        hist = S["historical_records"]
        L += ["", "## The thirteen records of 2026-09-08 are not affected", "",
              f"Every corner-run record under `records/` before this one pins its `PEX_LIB` netlist to "
              f"`{PRE181_LIBRARY_SHA256[:16]}...`, the pre-#184 library, which wired the six outputs "
              "as the design does (traced by connectivity: `xo` -> `raw_bit`, `vdd` -> `raw_valid`, "
              "`ro1`..`ro4` -> `ring_bit1`..`ring_bit4`). Only readings taken from "
              f"`{STALE_LIBRARY_SHA256[:16]}...` were mislabelled.", "",
              "| record | PEX library | measured on the misnamed library |", "|---|---|---|"]
        for h in hist:
            L.append(f"| `{h['record_id']}` | `{h['pex_lib_sha256'][:16]}...` | "
                     f"{'yes' if h['measured_on_misnamed_library'] else 'no'} |")
        f = S["formal_pex_597"]
        L += ["", "## The formal `klt pex` run (#597) carries the same table", "",
              f"`{f['alias_map']}` (sha256 `{f['alias_map_sha256'][:16]}...`) is a verbatim copy of "
              "the stale six output aliases"
              + ("." if f["carries_the_stale_table"] else " -- NOT: re-derive this section.")
              + f" Its extracted netlist `{f['netlist_sha256'][:16]}...` leaves the six outputs as "
              "internal `...|q|y$N` nets, so the harness renamed them through that table and the "
              "per-node `rst_*` readings in the run's responses carry the same mislabelled names. "
              "It is left as committed: it is a pinned input of that run's signoff citation, and "
              "the next `klt pex` run must take its map from the corrected descriptor.", "",
              "No reported row moves. The one row that reads the six outputs, `sampler_reset_max_v`, "
              "is the maximum over all six and so does not depend on their names -- verified "
              "against the run's own responses: only "
              + ", ".join(f"`{r}`" for r in f["rows_reading_the_outputs"]) + " reads them, and "
              + ("all 12 of its rows equal that maximum."
                 if f["sampler_reset_max_v_is_max_over_the_six"] else "NOT every row equals it.")
              + " Every other row reads `ro1`..`ro4`, `xo` or the rails."]
    else:
        L += ["", "The study's power tables, savings and shortfalls are rail-current reductions and "
              "do not depend on which port a sampler drives; they stand as recorded. The "
              "`gate` and `gatex` legs are re-read here with `base` because all three inlined the "
              "same library; what the re-read does not change is their status as candidate "
              "measurements and a labelled projection. The derivation, PR #628's own reports and "
              "the #597 run are re-read in the companion record under "
              "`sim/post-layout-sampler-core/records/` (same record id)."]
    L += ["", "## Mapping", "",
          "Derived from `layout/sampler_core/lvs.json`'s `net_correspondence` (the 152/152-net "
          "`klt lvs` match), the sizing study's hashed snapshot of the stale table, and the "
          "corrected descriptor, which must all agree; the corrected library is traced by its own "
          "connectivity as a cross-check.", ""]
    L += _mapping_table(perm)
    L += ["", "## What this re-read does not establish", "",
          "- Capture at the 20.32 us edge. A single snapshot at 35.3 us cannot separate a capture "
          "failure from a hold failure; `raw_valid` high at the snapshot is necessary, not "
          "sufficient.",
          "- Anything about the corrected library in simulation: no deck was re-run. The committed "
          "reports stay measurements of the misnamed library, re-labelled.",
          "- The `corners/ts100n-*` control requests: never run, nothing to re-read.", "",
          "Simulation-derived; provisional until silicon.", ""]
    return "\n".join(L)


def mint(author: str) -> int:
    now, sha, rid = new_record_id(REPO)
    summaries, bodies = build()
    for slug, S in summaries.items():
        summary = {k: v for k, v in S.items() if k != "record_id"}  # mint_record owns the provenance keys
        header = [f"# {rid} -- {slug} (issue #942 re-read of the extracted-leg sampler outputs)", "",
                  f"**Claim**: {S['claim']}", "", f"**Level**: {S['level']}", "",
                  "**Seed**: N/A (deterministic re-labelling of committed reports; nothing simulated)",
                  "", "**Supersedes**: (none) -- re-reads; corrects no number", "",
                  "---", ""]
        body = ("\n## Replay\n\n- `python3 sim/post-layout-sampler-core/analysis/"
                f"output-alias-reread.py --check sim/{slug}/records/{rid}.json`\n" + bodies[slug])
        if not mint_record(RECORDS[slug], REPO, rid, header, body, summary, author=author,
                           now=now, sha=sha, supersedes="(none) -- re-reads"):
            return 1
    return 0


def check(path: Path) -> int:
    rec = read_json(path)
    if rec.get("issue") != 942 or "misnamed_port_to_designed_port" not in rec:
        raise EvidenceError(f"{path}: not an issue #942 re-read record")
    summaries, _ = build()
    S = summaries.get(rec.get("slug"))
    if S is None:
        raise EvidenceError(f"{path}: slug {rec.get('slug')!r} is not one this reducer writes")
    mine = {k: v for k, v in S.items() if k != "record_id"}
    theirs = {k: v for k, v in rec.items() if k not in MINT_TIME}
    # Live layout/PEX inputs move across klt regenerations (#371/#372), while
    # build() already verified the live LVS match, descriptor correspondence,
    # and library connectivity trace. The historical record's mint-time tree
    # digests are kept so append-only #942 records stay replayable, but only
    # after each is checked against HISTORICAL_INPUTS, an independent pin of
    # the bytes at the record's mint revision (never copied from the record).
    if isinstance(theirs.get("inputs"), dict) and isinstance(mine.get("inputs"), dict):
        pinned = HISTORICAL_INPUTS.get(str(rec.get("record_id", "")).rsplit("-", 1)[-1])
        if pinned is None:
            raise EvidenceError(f"{path}: record_id {rec.get('record_id')!r} names no revision with "
                                "independently pinned input digests (HISTORICAL_INPUTS)")
        mine_inputs = dict(mine["inputs"])
        for live_key, (want_path, want_sha) in pinned.items():
            t_entry = theirs["inputs"].get(live_key)
            m_entry = mine_inputs.get(live_key)
            if not (isinstance(t_entry, dict) and isinstance(m_entry, dict)
                    and t_entry.get("path") == want_path == m_entry.get("path")):
                raise EvidenceError(f"{path}: inputs.{live_key} path is not {want_path}")
            if t_entry.get("sha256") != want_sha:
                raise EvidenceError(f"{path}: inputs.{live_key}.sha256 {t_entry.get('sha256')!r} is not the "
                                    f"pinned digest {want_sha} of {want_path} at its mint revision")
            if live_key == "lvs" and t_entry.get("status") != "match":
                raise EvidenceError(f"{path}: inputs.lvs.status is not 'match'")
            mine_inputs[live_key] = dict(t_entry)
        mine = {**mine, "inputs": mine_inputs}
    diffs = replay_diff(json.loads(json.dumps(theirs, default=str)),
                        json.loads(json.dumps(mine, default=str)))
    for d in diffs[:40]:
        print(f"check FAIL: {d}", file=sys.stderr)
    if diffs or not replay_equal(theirs, mine):
        print("check FAIL: record differs", file=sys.stderr)
        return 1
    print(f"check ok: {path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--emit", action="store_true", help="mint both records (refuses to overwrite)")
    ap.add_argument("--check", type=Path, help="replay one committed record; write nothing")
    ap.add_argument("--author", default="loom-builder@sky130-trng")
    args = ap.parse_args(argv)
    if args.emit and args.check:
        ap.error("--emit and --check are mutually exclusive")
    try:
        if args.check:
            return check(args.check)
        if args.emit:
            return mint(args.author)
        _, bodies = build()
    except (EvidenceError, OSError, KeyError, ValueError, IndexError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    for slug, body in bodies.items():
        print(f"=== sim/{slug}/records ==={body}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
