#!/usr/bin/env python3
"""Reduce the measured G+X increment of issue #921 into its tables and record.

    python3 sim/sampler-core-sizing-study/analysis/gx.py            # print
    python3 sim/sampler-core-sizing-study/analysis/gx.py --emit-record
    python3 sim/sampler-core-sizing-study/analysis/gx.py --check sim/sampler-core-sizing-study/records/<id>.json

The sizing study's ``gatex`` leg was a labelled projection. This reducer
replaces it with the candidate's own extracted circuit
(``layout/pex-sampler-core-min/sampler_core_min_pex.spice``, extracted from
the DRC-clean, LVS-matching ``layout/sampler_core_min/``) measured on the
batch fleet beside a matched ``gxbase`` control -- the committed circuit on
the committed extraction, same day, same runner -- plus the loaded-ring period
at DR-0003's entropy-binding corner read over the operating interval.

Inputs, all committed under sim/sampler-core-sizing-study/corners/ and all
regenerated from this tree (make-gx-requests.py) before they are read:

* ``gxbase-ts20u-<t>-1.98V`` / ``gx-ts20u-<t>-1.98V``: Ts = 20 us, ff / 1.98 V,
  -40 C and +125 C, both legs of the #604 control deck.
* ``gxbase-entropycorner-m40C-1.62V`` / ``gx-entropycorner-m40C-1.62V``:
  ss / -40 C / 1.62 V, with late crossing cards inside W_ACT.
* ``gx*-entropycorner-probe-m40C-1.62V``: the two local single-corner probes
  whose early crossings chose those rise counts.

Arithmetic that would silently lie if it rotted:

* a request directory must be exactly what this tree generates -- plan,
  request and deck -- and the fleet submission receipt and worker evidence
  must identify that request, deck, model library and PDK;
* a leg's whole-core power is the signed sum of its five rail currents times
  the supply over W_ACT, never the in-report helper alone; where the helper
  exists it must agree; the verdict grades the unrounded total, strict;
* the control is PR #628's deck outside the inlined library block, on the
  committed extraction; the candidate's libraries are the candidate files;
  candidate and control ran on one runner, engine, model library and PDK;
* a job that ended in klt's verdict exit (3) is a COMPLETED run whose failure
  the tables show; any other non-done state refuses;
* the late loaded-ring period is read only from two crossings that both lie
  inside W_ACT, and DR-0003's ``Q_array`` is rescaled by the cube of the
  candidate/control ring-1 period ratio (sigma_1 belongs to the starved
  stages no candidate touches);
* the raw-bit check is the committed estimator (``sim/bin/bitstream_stats.py``)
  run on the candidate's valid samples and nothing else: fewer samples than
  an estimator's minimum is INSUFFICIENT, which the record reports as an
  open result, never as a pass.

A missing, stale or errored input refuses to emit anything (EvidenceError).
No klt, no PDK, no ngspice runs here.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SLUG_DIR = HERE.parent
REPO = SLUG_DIR.parents[1]
sys.path.insert(0, str(REPO / "sim" / "bin"))
sys.path.insert(0, str(REPO / "layout" / "bin"))
sys.path.insert(0, str(SLUG_DIR))
from _hashing import sha256_file, sha256_text  # noqa: E402
from bitstream_stats import ESTIMATOR_MIN_N, entropy_estimates  # noqa: E402
from evidence_record import fleet_job_ids, mint_record, new_record_id  # noqa: E402
from replay_equal import replay_diff, replay_equal  # noqa: E402  (DR-0020: the one replay rule)
from loadmod import load_module  # noqa: E402
import ro_array_math as ram  # noqa: E402

gen = load_module("make_ts20u_requests", SLUG_DIR / "make-ts20u-requests.py")
gx = load_module("make_gx_requests", SLUG_DIR / "make-gx-requests.py")
study = load_module("study", HERE / "study.py")

EvidenceError = study.EvidenceError
read_json = study.read_json

CORNERS = SLUG_DIR / "corners"
RECORDS = SLUG_DIR / "records"
OPERATING_POINT_RECORD = study.OPERATING_POINT_RECORD
#: the study record whose `gatex` projection this increment measures
STUDY_RECORD = RECORDS / "20261207-021900-1e19af50.json"
#: the original measured record, whose numbers still replay after the provenance correction
ORIGINAL_RECORD = "20261219-222748-51c7e8ca"
#: the candidate cells whose committed verification evidence the record cites
CANDIDATE_CELLS = ("xor2_min", "ro_array_core_min", "sampler_core_min")
LAYOUT_DIR = REPO / "layout"

CLAIM = ("sampler_core G+X measured (issue #921): sampler clock gating plus the half-width XOR "
         "tree on the candidate's own extracted circuit, against a matched base control at "
         "ff / 1.98 V, -40 C and +125 C, Ts = 20 us; loaded-ring period at the entropy-binding "
         "corner over the operating interval; raw-bit check on the valid samples")

VDD = gen.VDD
TARGET_UW = gen.TARGET_W * 1e6
TEMPS = dict(study.TEMPS)
POWER_VARIANTS = ("gxbase", "gx")
EP = gx.ENTROPY                      # ss, -40 C, 1.62 V, m40C
SNAP_OUTS = study.SNAP_OUTS
LEG_LABEL = {"x": "extracted", "s": "schematic"}
TEMP_LABEL = {"m40C": "-40 C", "125C": "+125 C"}

_PROBE = re.compile(r"^(?P<v>gxbase|gx)-entropycorner-probe-m40C-1\.62V$")
_TS20U = re.compile(r"^(?P<v>gxbase|gx)-ts20u-(?P<tag>m40C|125C)-1\.98V$")
_ENTROPY = re.compile(r"^(?P<v>gxbase|gx)-entropycorner-m40C-1\.62V$")

_PROVENANCE_KEYS = ("name", "job_id", "runner_klt_version", "engine_version", "models_lib_sha256",
                    "netlist_sha256", "pdk_version", "elapsed_s", "report_status", "job_outcome",
                    "failed_limits")


# ------------------------------------------------------------------ loaders
def render(name: str) -> tuple[dict[str, str], dict]:
    """The files this tree generates for request directory *name*; writes nothing."""
    d = CORNERS / name
    if m := _TS20U.match(name):
        return gx.render_power(d, m["v"], TEMPS[m["tag"]])
    if m := _PROBE.match(name):
        return gx.render_probe(d, m["v"])
    if m := _ENTROPY.match(name):
        return gx.render_entropy(d, m["v"], gx.probe_report(CORNERS, m["v"]))
    raise EvidenceError(f"{name}: not a request directory of the G+X measurement")


def fleet_provenance(d: Path, request: dict, report: dict, deck_sha: str) -> dict:
    """Bind one batch report to its submission and the inputs verified on the worker."""
    receipt = read_json(d / "submit.json")
    # klt hashes the canonical request object, including the measurements and PVT.
    request_sha = sha256_text(json.dumps(request, sort_keys=True, separators=(",", ":")))
    if receipt.get("status") != "submitted" or receipt.get("request_sha256") != request_sha:
        raise EvidenceError(f"{d.name}: submission receipt does not match the request digest")
    env = report.get("environment") or {}
    remote = env.get("remote") or {}
    job = receipt.get("job_id")
    if not isinstance(job, str) or not job.strip() or remote.get("job_id") != job or fleet_job_ids(report) != [job]:
        raise EvidenceError(f"{d.name}: submission job ID does not match the report")

    closure = remote.get("runner_netlist_closure") or []
    if (remote.get("netlist_closure_verified_by") != "worker" or not isinstance(closure, list)
            or len(closure) != 1 or not isinstance(closure[0], dict) or closure[0].get("sha256") != deck_sha):
        raise EvidenceError(f"{d.name}: worker netlist closure does not match the planned deck")
    models = remote.get("runner_models_lib_sha256")
    if (not isinstance(models, str) or not re.fullmatch(r"[0-9a-f]{64}", models)
            or models != env.get("models_lib_sha256")
            or (remote.get("models_lib_comparison") or {}).get("status") != "match"):
        raise EvidenceError(f"{d.name}: worker model library digest does not match the client")

    worker = remote.get("worker_environment") or {}
    pdk = worker.get("pdk") or {}
    client_pdk = (report.get("provenance") or {}).get("pdk") or {}
    stamp = pdk.get("stamp_text")
    if (worker.get("capture") != "ok" or pdk.get("variant") != request["models"]["pdk"]
            or pdk.get("variant") != client_pdk.get("name") or pdk.get("stamp_scope") != "executed"
            or not isinstance(stamp, str) or not stamp or stamp != client_pdk.get("version")
            or pdk.get("stamp_sha256") != sha256_text(stamp)
            or (worker.get("pdk_stamp_comparison") or {}).get("status") != "match"):
        raise EvidenceError(f"{d.name}: worker PDK stamp does not match the client and request")

    return {"job_id": job, "runner_klt_version": remote.get("runner_klt_version"),
            "engine_version": env.get("engine_version"), "models_lib_sha256": models,
            "netlist_sha256": closure[0]["sha256"], "pdk_version": stamp,
            "elapsed_s": remote.get("elapsed_seconds")}


def load(name: str, process: str, temp_c: float, vdd: float) -> dict:
    """One request directory: regenerated, compared with what is committed, and reduced."""
    d = CORNERS / name
    files, plan = render(name)
    for fname in ("request.json", "plan.json"):
        committed = d / fname
        if not committed.is_file() or committed.read_text() != files[fname]:
            raise EvidenceError(f"{name}: committed {fname} is not what this tree generates")
    if sha256_text(files["netlist.cir"]) != plan["netlist_sha256"]:
        raise EvidenceError(f"{name}: generated deck does not hash to the plan's")
    report = read_json(d / "report.json")
    env = report.get("environment") or {}
    if env.get("netlist_sha256") != plan["netlist_sha256"]:
        raise EvidenceError(f"{name}: reported deck {env.get('netlist_sha256')} != planned "
                            f"deck {plan['netlist_sha256']}")
    m = study.corner_measurements(report, name, process, temp_c, dict.fromkeys(gen.SUPPLY_RAILS, vdd))
    request = json.loads(files["request.json"])
    fleet = fleet_provenance(d, request, report, plan["netlist_sha256"]) if request["backend"] == "batch" else {}
    return {"name": name, "plan": plan, "report": report, "m": m, "env": env, "deck": files["netlist.cir"],
            "fleet": fleet}


def rail_uw(m: dict[str, float], p: str, window: str, vdd: float) -> float:
    """A leg's whole-core power from its five `.meas AVG` rail cards over window `*_rst/act/lo/hi`."""
    return -(sum(m[f"{p}_ir{i}_{window}"] for i in (1, 2, 3, 4)) + m[f"{p}_ib_{window}"]) * vdd * 1e6


def snaps(m: dict[str, float], vdd: float) -> dict:
    """Both legs' six sampler outputs at the snapshot, with the valid-output logic level."""
    out = {}
    for p in ("x", "s"):
        v = {out_name: m[f"{p}_snap_{out_name}"] for out_name in SNAP_OUTS}
        out[p] = {"v": v, "raw_valid_high": v["valid"] >= 0.9 * vdd,
                  "raw_bit": 1 if v["bit"] >= 0.5 * vdd else 0}
    return out


def power_legs(m: dict[str, float], gated: bool) -> dict:
    """Both legs of a power deck: rail-sum power, the in-report helper where one exists, ring periods,
    the combining-node swing and the six sampler outputs -- and, for the candidate, the gated window."""
    legs = {}
    for p in ("x", "s"):
        rings = sum(m[f"{p}_ir{i}_act"] for i in (1, 2, 3, 4))
        leg = {
            "i_rings_a": -rings, "i_block_a": -m[f"{p}_ib_act"],
            "rings_uw": -rings * VDD * 1e6, "block_uw": -m[f"{p}_ib_act"] * VDD * 1e6,
            "total_uw": rail_uw(m, p, "act", VDD),
            "periods_ns": [(m[f"{p}_r{i}b"] - m[f"{p}_r{i}a"]) * 1e9 / 10 for i in (1, 2, 3, 4)],
            "xo_max_v": m[f"{p}_xo_max"], "xo_min_v": m[f"{p}_xo_min"], "xo_avg_v": m[f"{p}_xo_avg"],
            "snap_v": {out: m[f"{p}_snap_{out}"] for out in SNAP_OUTS},
        }
        if f"{p}_pwr_act" in m:
            leg["helper_uw"] = m[f"{p}_pwr_act"] * 1e6
            if abs(leg["helper_uw"] - leg["total_uw"]) > 1e-6 * max(leg["total_uw"], 1e-9):
                raise EvidenceError(f"{p} helper {leg['helper_uw']} uW disagrees with the rail sum "
                                    f"{leg['total_uw']} uW")
        if gated:
            leg["gate_window_uw"] = -m[f"{p}_ib_gate"] * VDD * 1e6
            leg["pregate_uw"] = -m[f"{p}_ib_pregate"] * VDD * 1e6
        legs[p] = leg
    return legs


def load_power(variant: str, tag: str) -> dict:
    """One power-point request directory (ff / 1.98 V, Ts = 20 us), both legs."""
    name = f"{variant}-ts20u-{tag}-1.98V"
    r = load(name, "ff", TEMPS[tag], VDD)
    report = r["report"]
    return {
        "name": name, "variant": variant, "tag": tag, "plan": r["plan"], "m": r["m"], "deck": r["deck"],
        "legs": power_legs(r["m"], gated=variant == "gx"),
        **r["fleet"],
        "report_status": report.get("status"), "job_outcome": study.job_outcome(report, name),
        "failed_limits": study.failed_limits(report),
        "snap_valid_status": {mm["name"]: mm["status"] for mm in report["corners"][0]["measurements"]
                              if mm["name"].endswith("_snap_valid")},
    }


def late_period(m: dict[str, float], p: str, ring: int, rises: tuple[int, int]) -> dict:
    """One ring's period between its two late crossings, both required inside W_ACT."""
    n_c, n_d = rises
    t_c, t_d = m[f"{p}_r{ring}c"], m[f"{p}_r{ring}d"]
    for tag, t in (("c", t_c), ("d", t_d)):
        if not gen.W_ACT[0] <= t <= gen.W_ACT[1]:
            raise EvidenceError(f"{p}_r{ring}{tag} at {t * 1e6:.4f} us is outside W_ACT "
                                f"{[w * 1e6 for w in gen.W_ACT]} us")
    if n_d <= n_c or t_d <= t_c:
        raise EvidenceError(f"{p}_r{ring}: the late crossings are not an interval")
    return {"rise_c": n_c, "rise_d": n_d, "t_c_s": t_c, "t_d_s": t_d, "cycles": n_d - n_c,
            "period_ns": (t_d - t_c) / (n_d - n_c) * 1e9}


def load_entropy(variant: str) -> dict:
    """The entropy-binding-corner request of *variant*, both legs, and its local probe."""
    name = f"{variant}-entropycorner-{EP[3]}-{EP[2]:g}V"
    r = load(name, EP[0], EP[1], EP[2])
    report, m, plan = r["report"], r["m"], r["plan"]
    outcome = study.job_outcome(report, name)
    probe = load(gx.probe_dir(CORNERS, variant).name, EP[0], EP[1], EP[2])
    if probe["env"].get("netlist_sha256") != plan["late_crossings"]["probe_netlist_sha256"]:
        raise EvidenceError(f"{name}: its probe's deck is not the one plan.json names")
    legs = {}
    for p in ("x", "s"):
        legs[p] = {
            "early_ns": [(m[f"{p}_r{i}b"] - m[f"{p}_r{i}a"]) * 1e9 / 10 for i in (1, 2, 3, 4)],
            "total_uw": rail_uw(m, p, "act", EP[2]),
            "xo_max_v": m[f"{p}_xo_max"], "xo_min_v": m[f"{p}_xo_min"], "xo_avg_v": m[f"{p}_xo_avg"],
            "snap_v": {out: m[f"{p}_snap_{out}"] for out in SNAP_OUTS},
        }
    for p, rings in plan["late_crossings"]["rises"].items():
        legs[p]["late"] = {ring: late_period(m, p, int(ring), tuple(rises)) for ring, rises in rings.items()}
    return {
        "name": name, "variant": variant, "plan": plan, "legs": legs,
        **r["fleet"],
        "report_status": report.get("status"), "job_outcome": outcome,
        "failed_limits": study.failed_limits(report),
        "snap_valid_status": {mm["name"]: mm["status"] for mm in report["corners"][0]["measurements"]
                              if mm["name"].endswith("_snap_valid")},
        "probe": {"name": probe["name"], "netlist_sha256": probe["env"].get("netlist_sha256"),
                  "engine_version": probe["env"].get("engine_version"),
                  "models_lib_sha256": probe["env"].get("models_lib_sha256"),
                  "status": probe["report"].get("status"),
                  "early_ns": {p: [(probe["m"][f"{p}_r{i}b"] - probe["m"][f"{p}_r{i}a"]) * 1e9 / 10
                                   for i in (1, 2, 3, 4)] for p in ("x", "s")}},
    }


# ------------------------------------------------------------------ checks
def _same_environment(rows: dict, ref: dict, label: str) -> None:
    for key, r in rows.items():
        for k in ("runner_klt_version", "engine_version", "models_lib_sha256", "pdk_version"):
            if r[k] != ref[k]:
                raise EvidenceError(f"{label} {key}: {k} {r[k]!r} != control {ref[k]!r}")


def check_power(fleet: dict) -> None:
    """One runner / engine / model library / PDK; each deck ran its own libraries; the
    control is PR #628's deck outside the library block."""
    _same_environment({(v, t): r for v, d in fleet.items() for t, r in d.items()},
                      fleet["gxbase"]["m40C"], "power")
    for v in POWER_VARIANTS:
        for tag in TEMPS:
            r, body = fleet[v][tag], fleet[v][tag]["deck"]
            pex = gx.CANDIDATE_PEX if v == "gx" else gen.PEX_LIB
            design = gx.CANDIDATE_DESIGN if v == "gx" else gen.DESIGN_LIB
            if r["plan"]["pex_lib"]["sha256"] != sha256_file(pex):
                raise EvidenceError(f"{r['name']}: did not run the {v} extraction {pex.name}")
            if r["plan"]["design_lib"]["sha256"] != sha256_file(design):
                raise EvidenceError(f"{r['name']}: did not run the {v} schematic library")
            if v == "gxbase" and (problem := gen.baseline_problem(body)) is not None:
                raise EvidenceError(f"{r['name']}: the control is not PR #628's deck: {problem}")
            if v == "gx" and f"+ {gx.CANDIDATE_PEX_SUBCKT}" not in body:
                raise EvidenceError(f"{r['name']}: the extracted leg does not instantiate "
                                    f"{gx.CANDIDATE_PEX_SUBCKT}")


def check_entropy(ent: dict, power: dict) -> None:
    """The two entropy-corner jobs match each other, their probes and the power jobs."""
    _same_environment(ent, ent["gxbase"], "entropy corner")
    _same_environment({v: ent[v] for v in POWER_VARIANTS}, power["gxbase"]["m40C"], "entropy corner vs power")
    for v in POWER_VARIANTS:
        r = ent[v]
        pex = gx.CANDIDATE_PEX if v == "gx" else gen.PEX_LIB
        if r["plan"]["pex_lib"]["sha256"] != sha256_file(pex):
            raise EvidenceError(f"{r['name']}: did not run the {v} extraction")
        if r["probe"]["status"] not in ("pass", "fail"):
            raise EvidenceError(f"{r['name']}: its probe report is {r['probe']['status']!r}")
        if (r["probe"]["engine_version"], r["probe"]["models_lib_sha256"]) != (
                r["engine_version"], r["models_lib_sha256"]):
            raise EvidenceError(f"{r['name']}: its probe ran another engine or model library")


def layout_evidence() -> dict:
    """The candidate cells' committed DRC / LVS verdicts and the two extractions' parasitics."""
    cells = {}
    for cell in CANDIDATE_CELLS:
        d = LAYOUT_DIR / cell
        drc, lvs, extract = read_json(d / "drc.json"), read_json(d / "lvs.json"), read_json(d / "extract.json")
        if not (drc["status"] == "clean" and drc["violation_count"] == 0 and lvs["status"] == "match"
                and lvs["error_count"] == 0 and extract["status"] == "extracted"):
            raise EvidenceError(f"layout/{cell}: DRC {drc['status']}/{drc['violation_count']}, "
                                f"LVS {lvs['status']}/{lvs['error_count']}")
        cells[cell] = {
            "gds_sha256": sha256_file(d / f"{cell}.gds"),
            "drc": f"{drc['status']}, {drc['violation_count']} violations",
            "drc_deck": drc["provenance"]["deck"]["content_hash"],
            "devices": extract["device_count"], "nets": extract["net_count"],
            "lvs": lvs["status"], "lvs_devices_matched": lvs["counts"]["devices"]["matched"],
            "lvs_nets_matched": lvs["counts"]["nets"]["matched"], "lvs_errors": lvs["error_count"],
            "lvs_reference": lvs["reference"],
            "klt_version": drc["provenance"]["klt_version"],
            "klayout_version": drc["provenance"]["klayout_version"],
        }
    ctl = read_json(LAYOUT_DIR / "xor2_min" / "lvs-negative-control.json")
    if not (ctl["all_controls_detected"] and ctl["positive_control_reproduces_baseline"]):
        raise EvidenceError("layout/xor2_min: the LVS negative controls did not both fire")
    pex = {}
    for label, d, lib in (("base", "pex-sampler-core", gen.PEX_LIB),
                          ("gx", "pex-sampler-core-min", gx.CANDIDATE_PEX)):
        rep = read_json(LAYOUT_DIR / d / "reports" / f"{lib.stem}.extract.json")
        par = rep["parasitics"]
        pex[label] = {"library": lib.relative_to(REPO).as_posix(), "sha256": sha256_file(lib),
                      "devices": rep["device_count"], "nets": rep["net_count"],
                      "r_count": par["r_count"], "c_count": par["c_count"], "cc_count": par["cc_count"],
                      "total_resistance_ohm": par["total_resistance_ohm"],
                      "total_capacitance_ff": par["total_capacitance_ff"],
                      "total_coupling_capacitance_ff": par["total_coupling_capacitance_ff"],
                      "klt_version": rep["provenance"]["klt_version"],
                      "pdk_version": rep["provenance"]["pdk"]["version"],
                      "source_gds_sha256": rep["provenance"]["input"]["content_hash"]}
    return {
        "cells": cells,
        "lvs_negative_controls": {k: {"status": c["status"], "detected": c["detected"],
                                      "devices_matched": c["counts"]["devices"]["matched"]}
                                  for k, c in ctl["controls"].items()},
        "lvs_positive_control_reproduces_baseline": ctl["positive_control_reproduces_baseline"],
        "extractions": pex,
    }


def study_anchor(fleet: dict, study_rec: dict) -> dict:
    """Today's control against the study's own `base` reports, and the measurement against the
    study's `gatex` projection. The study ran on an earlier committed extraction, so the
    control's move is reported, not graded."""
    out = {}
    for tag in TEMPS:
        name = f"base-ts20u-{tag}-1.98V"
        rep = read_json(CORNERS / name / "report.json")
        plan = read_json(CORNERS / name / "plan.json")
        if rep["environment"]["netlist_sha256"] != plan["netlist_sha256"]:
            raise EvidenceError(f"study {name}: the report's deck is not its plan's")
        m = study.corner_measurements(rep, f"study {name}", "ff", TEMPS[tag],
                                      dict.fromkeys(gen.SUPPLY_RAILS, VDD))
        now, measured = fleet["gxbase"][tag]["legs"], fleet["gx"][tag]["legs"]
        proj = study_rec["ts20u"]["gatex"][tag]["legs"]
        out[tag] = {
            "study_base_pex_lib_sha256": plan["pex_lib"]["sha256"],
            "today_base_pex_lib_sha256": fleet["gxbase"][tag]["plan"]["pex_lib"]["sha256"],
            "study_base_uw": {p: study.leg_total_uw(m, p) for p in ("x", "s")},
            "control_moved_uw": {p: round(now[p]["total_uw"] - study.leg_total_uw(m, p), 9) + 0.0
                                 for p in ("x", "s")},
            "study_gatex_projected_uw": {p: proj[p]["total_uw"] for p in ("x", "s")},
            "measured_minus_projected_uw": {p: measured[p]["total_uw"] - proj[p]["total_uw"]
                                            for p in ("x", "s")},
        }
    return out


def raw_bit_check(samples: list[dict]) -> dict:
    """The committed estimators over the valid samples; INSUFFICIENT is reported as such."""
    bits = [s["bit"] for s in samples if s["valid"]]
    est = entropy_estimates(bits)
    result = ("inconclusive" if est["verdict"] != "ESTIMATE"
              else "below target" if est["h_min_bits"] < ram.H0_TARGET else "meets target")
    return {"valid_samples": len(bits), "bits": bits, "samples": samples,
            "estimator_verdict": est["verdict"], "h_min_bits": est["h_min_bits"],
            "binding_estimator": est["binding_estimator"],
            "insufficient_estimators": est["insufficient"], "estimator_min_n": dict(ESTIMATOR_MIN_N),
            "target_bits_per_sample": ram.H0_TARGET, "result": result, "caveat": est["caveat"]}


def _periods(leg: dict, which: str) -> list[float]:
    return leg["early_ns"] if which == "early" else [leg["late"][str(i)]["period_ns"] for i in (1, 2, 3, 4)]


def entropy_margin(base: dict, cand: dict, op: dict) -> dict:
    """DR-0003's margin rescaled by the measured ring-1 period ratio, per window."""
    out = {"dr0003_inputs": {"operating_point_record": OPERATING_POINT_RECORD.name,
                             "q_required": op["entropy"]["q_required"],
                             "q_array_chosen": op["chosen"]["q_array_chosen"],
                             "t_s_min_s": op["chosen"]["t_s_min_s"],
                             "sigma_1_s": op["entropy"]["sigma_1_s"],
                             "t0_loaded_ns": op["entropy"]["t0_loaded_s"] * 1e9}}
    for which in ("late", "early"):
        b_all, c_all = _periods(base["x"], which), _periods(cand["x"], which)
        row = study.entropy_margin(b_all[0], c_all[0], op["chosen"]["q_array_chosen"],
                                   op["entropy"]["q_required"], op["chosen"]["t_s_min_s"])
        row["window"] = ("the operating interval (late crossings inside W_ACT)" if which == "late"
                         else "before the first clock edge (rise 3 to 13)")
        row["ring_oscillation_interval_s"] = gen.TS_S
        row["base_t0_all_rings_ns"], row["cand_t0_all_rings_ns"] = b_all, c_all
        row["shift_all_rings_pct"] = [(y / x - 1) * 100 for x, y in zip(b_all, c_all)]
        row["schematic_base_t0_all_rings_ns"] = base["s"]["early_ns"]
        row["schematic_cand_t0_all_rings_ns"] = cand["s"]["early_ns"]
        # the same scaling from DR-0003's own loaded period to the extracted one, for
        # control and candidate alike -- a property of the committed circuit's post-layout
        # slowdown, not of G+X, and not a result while sigma_1 is unmeasured post-layout
        t0 = out["dr0003_inputs"]["t0_loaded_ns"]
        row["q_array_at_dr0003_t0_if_extracted"] = {
            v: op["chosen"]["q_array_chosen"] * (t0 / t) ** 3 for v, t in (("gxbase", b_all[0]), ("gx", c_all[0]))}
        out[which] = row
    return out


# ------------------------------------------------------------------ build
def build() -> tuple[dict, str]:
    op = read_json(OPERATING_POINT_RECORD)
    study_rec = read_json(STUDY_RECORD)

    fleet = {v: {tag: load_power(v, tag) for tag in TEMPS} for v in POWER_VARIANTS}
    check_power(fleet)
    ent = {v: load_entropy(v) for v in POWER_VARIANTS}
    check_entropy(ent, fleet)
    decks_entropy = {v: load(ent[v]["name"], EP[0], EP[1], EP[2]) for v in POWER_VARIANTS}
    anchor = study_anchor(fleet, study_rec)
    layout = layout_evidence()
    digital = study.digital_leakage_125c_uw()
    baseline_bits = study.baseline_raw_bits()

    power, halves, window = {}, {}, {}
    for tag in TEMPS:
        power[tag] = {"temp_c": TEMPS[tag]}
        halves[tag], window[tag] = {}, {}
        for p in ("x", "s"):
            b, c = fleet["gxbase"][tag]["legs"][p], fleet["gx"][tag]["legs"][p]
            power[tag][p] = {
                "base_uw": b["total_uw"], "gx_uw": c["total_uw"],
                "saving_uw": b["total_uw"] - c["total_uw"],
                "saving_pct": (b["total_uw"] - c["total_uw"]) / b["total_uw"] * 100,
                "base_verdict": study.verdict(b["total_uw"]), "gx_verdict": study.verdict(c["total_uw"]),
                "headroom_uw": TARGET_UW - c["total_uw"],
                "base_rings_uw": b["rings_uw"], "base_block_uw": b["block_uw"],
                "gx_rings_uw": c["rings_uw"], "gx_block_uw": c["block_uw"],
            }
            halves[tag][p] = {v: {w: rail_uw(fleet[v][tag]["m"], p, w, VDD) for w in ("lo", "hi")}
                              for v in POWER_VARIANTS}
            window[tag][p] = {"pregate_uw": c["pregate_uw"], "gate_window_uw": c["gate_window_uw"],
                              "period_uw": c["total_uw"]}

    samples = []
    for tag in TEMPS:
        s = snaps(fleet["gx"][tag]["m"], VDD)["x"]
        samples.append({"deck": fleet["gx"][tag]["name"], "process": "ff", "temp_c": TEMPS[tag],
                        "vdd_v": VDD, "bit": s["raw_bit"], "bit_v": s["v"]["bit"],
                        "valid": s["raw_valid_high"], "valid_v": s["v"]["valid"]})
    s = snaps(decks_entropy["gx"]["m"], EP[2])["x"]
    samples.append({"deck": ent["gx"]["name"], "process": EP[0], "temp_c": EP[1], "vdd_v": EP[2],
                    "bit": s["raw_bit"], "bit_v": s["v"]["bit"], "valid": s["raw_valid_high"],
                    "valid_v": s["v"]["valid"]})
    raw_bits = raw_bit_check(samples)
    outputs = {fleet[v][tag]["name"]: snaps(fleet[v][tag]["m"], VDD)
               for v in POWER_VARIANTS for tag in TEMPS}
    outputs.update({ent[v]["name"]: snaps(decks_entropy[v]["m"], EP[2]) for v in POWER_VARIANTS})

    def prov(r: dict) -> dict:
        return {k: r[k] for k in _PROVENANCE_KEYS}

    summary = {
        "record_id": None, "slug": "sampler-core-sizing-study", "claim": CLAIM,
        "level": "transistor (derived: extracted Ts = 20 us fleet reports of the candidate's own "
                 "extraction and a matched control, plus two local single-corner probes)",
        "analysis": "sim/sampler-core-sizing-study/analysis/gx.py",
        "supersedes": ORIGINAL_RECORD,
        "target_uw": TARGET_UW, "vdd_v": VDD,
        "layout_evidence": layout,
        "libraries": {
            "base_pex": {"path": gen.PEX_LIB.relative_to(REPO).as_posix(), "sha256": sha256_file(gen.PEX_LIB)},
            "gx_pex": {"path": gx.CANDIDATE_PEX.relative_to(REPO).as_posix(),
                       "sha256": sha256_file(gx.CANDIDATE_PEX), "subckt": gx.CANDIDATE_PEX_SUBCKT},
            "base_design": {"path": gen.DESIGN_LIB.relative_to(REPO).as_posix(),
                            "sha256": sha256_file(gen.DESIGN_LIB)},
            "gx_design": {"path": gx.CANDIDATE_DESIGN.relative_to(REPO).as_posix(),
                          "sha256": sha256_file(gx.CANDIDATE_DESIGN)},
        },
        "power": power,
        "power_halves_uw": halves,
        "gated_window_uw": window,
        "study_anchor": anchor,
        "sampler_outputs": outputs,
        "raw_valid_status": {r["name"]: r["snap_valid_status"] for v in POWER_VARIANTS
                             for r in [*fleet[v].values(), ent[v]]},
        "raw_bit_check": raw_bits,
        "baseline_raw_bits": baseline_bits,
        "digital_leakage_125c_uw": digital,
        "entropy_corner": {"point": {"process": EP[0], "temp_c": EP[1], "vdd_v": EP[2]},
                           "study_schematic_ring1_ns": {k: study_rec["entropy_corner"][k]["t0_ns"]
                                                        for k in ("base-std", "gate-min")},
                           "late_crossings": {v: ent[v]["plan"]["late_crossings"]["rises"]
                                              for v in POWER_VARIANTS},
                           "late_crossing_times_s": {v: {ring: [ent[v]["legs"]["x"]["late"][ring]["t_c_s"],
                                                                 ent[v]["legs"]["x"]["late"][ring]["t_d_s"]]
                                                         for ring in ent[v]["legs"]["x"]["late"]}
                                                     for v in POWER_VARIANTS},
                           "power_uw": {v: {p: ent[v]["legs"][p]["total_uw"] for p in ("x", "s")}
                                        for v in POWER_VARIANTS},
                           **entropy_margin(ent["gxbase"]["legs"], ent["gx"]["legs"], op)},
        "provenance": {"power": {v: {tag: prov(r) for tag, r in d.items()} for v, d in fleet.items()},
                       "entropy": {v: prov(ent[v]) | {"probe": ent[v]["probe"]} for v in POWER_VARIANTS}},
    }
    return summary, render_markdown(summary)


# ------------------------------------------------------------------ render
def budget_text(left_125c_uw: float, digital: dict) -> str:
    """What the +125 C headroom means against DR-0018's standby bracket for the digital section."""
    lo, hi = digital["liberty_100c_view_uw"], digital["extrapolated_125c_uw"]
    if left_125c_uw <= lo:
        return (f"At +125 C the {left_125c_uw:.1f} uW left is at or below the {lo:.2f} uW Liberty lower "
                f"bound alone. Before any switching, the total reaches or exceeds 500 uW, so the "
                f"strict whole-block target is **not met** at +125 C on the evidence committed.")
    if left_125c_uw <= hi:
        extrapolated = ("the block reaches or exceeds 500 uW on the extrapolated figure, missing the strict "
                        "target")
    else:
        extrapolated = (f"the extrapolated figure leaves {left_125c_uw - hi:.4f} uW for digital switching "
                        f"and every other load")
    return (f"At +125 C the {left_125c_uw:.1f} uW left has to cover the digital section and every other "
            f"load. DR-0018's survey brackets the digital section's standby alone at {lo:.2f}-{hi:.2f} uW "
            f"there. On the Liberty lower bound {left_125c_uw - lo:.4f} uW would remain for digital switching "
            f"and every other load, and {extrapolated}. The whole-block verdict at +125 C remains open "
            f"until the remaining loads are measured or conservatively bounded (#308).")


def render_markdown(S: dict) -> str:
    L: list[str] = []
    a = L.append
    a("# sampler_core G+X, measured (issue #921) -- generated by analysis/gx.py")
    a("")
    a("Whole-block active-power target: **< 500 uW**. ff / 1.98 V, Ts = 20 us. The candidate is sampler "
      "clock gating (G: clk HIGH 19.8 us / LOW 200 ns) plus the half-width XOR tree (X), on its **own "
      "extraction**: `layout/sampler_core_min/`, DRC-clean and LVS-matching, extracted as "
      "`sampler_core_min_pex`. `gxbase` is the committed circuit on the committed extraction, PR #628's "
      "deck and clock, on the same fleet the same day. Everything below is simulation-derived and "
      "provisional until silicon.")
    a("")
    # 0
    a("## 0. The circuit that was measured")
    a("")
    a("| cell | `klt drc` | `klt lvs` | devices / nets | GDS sha256 |")
    a("|---|---|---|---|---|")
    for cell, e in S["layout_evidence"]["cells"].items():
        a(f"| `layout/{cell}` | {e['drc']} | {e['lvs']}: {e['lvs_devices_matched']} devices, "
          f"{e['lvs_nets_matched']} nets, {e['lvs_errors']} errors | {e['devices']} / {e['nets']} | "
          f"`{e['gds_sha256'][:16]}...` |")
    ctl = S["layout_evidence"]["lvs_negative_controls"]
    cell0 = S["layout_evidence"]["cells"]["xor2_min"]
    x, g = S["layout_evidence"]["extractions"]["base"], S["layout_evidence"]["extractions"]["gx"]
    a("")
    a(f"The leaf match is not vacuous: the same `xor2_min` layout netlist mismatches the committed "
      f"unhalved library ({ctl['width']['devices_matched']}/12 devices match) and a gate-swapped "
      f"reference. klt {cell0['klt_version']}, KLayout {cell0['klayout_version']}, "
      f"{x['pdk_version']}, curated deck `{cell0['drc_deck'][:21]}...`.")
    a("")
    a("| extraction | devices / nets | R / C / Cc | series R (ohm) | C to substrate (fF) | coupling (fF) |")
    a("|---|---|---|---:|---:|---:|")
    for label, e in (("committed `sampler_core_pex`", x), ("candidate `sampler_core_min_pex`", g)):
        a(f"| {label} | {e['devices']} / {e['nets']} | {e['r_count']} / {e['c_count']} / {e['cc_count']} | "
          f"{e['total_resistance_ohm']:.2f} | {e['total_capacitance_ff']:.2f} | "
          f"{e['total_coupling_capacitance_ff']:.5f} |")
    a("")
    a("The two extractions differ in exactly 24 device cards -- the XOR main structure at half width -- "
      "and in the wire values the smaller diffusion allows. Against the study's projection the measured "
      "circuit carries one device difference: a series pair's interior node sheds one width of perimeter, "
      "not two (`layout/pex-sampler-core-min/README.md`).")
    a("")
    # 1
    a("## 1. Extracted core power at Ts = 20 us (ff / 1.98 V)")
    a("")
    a("Per leg: ring rails and shared VDD from the `.meas AVG` rail cards over W_ACT = 20.32-40.32 us -- one "
      "complete period, with the falling edge that opens the sampler masters and the capture edge's energy "
      "both inside it. The rings are enabled throughout the run, so there is no ring restart to average. "
      "uW = current x 1.98 V. Verdict: strict < 500 uW on the unrounded core-only total; a core-only PASS "
      "is necessary, not sufficient, because the target is whole-block.")
    a("")
    a("G is a stimulus in these decks: the clock waveform itself. The one-shot that would generate its "
      "200 ns window in hardware is neither designed nor sized and draws nothing here; a built G adds "
      "its own power to these totals.")
    a("")
    a("| T | leg | `gxbase` (control) | `gx` (G+X) | saving | headroom to 500 uW | core-only verdict |")
    a("|---|---|---:|---:|---:|---:|---|")
    for tag in TEMPS:
        for p in ("x", "s"):
            e = S["power"][tag][p]
            a(f"| {TEMP_LABEL[tag]} | {LEG_LABEL[p]} | {e['base_uw']:.1f} | {e['gx_uw']:.1f} | "
              f"{e['saving_uw']:+.1f} ({e['saving_pct']:.1f} %) | {e['headroom_uw']:+.1f} | {e['gx_verdict']} |")
    a("")
    a("| T | deck | W_ACT first half (uW) | W_ACT second half (uW) | "
      "200 ns before the window, shared VDD (uW) | 200 ns window, shared VDD (uW) |")
    a("|---|---|---:|---:|---:|---:|")
    for tag in TEMPS:
        for v in POWER_VARIANTS:
            h = S["power_halves_uw"][tag]["x"][v]
            extra = ""
            if v == "gx":
                w = S["gated_window_uw"][tag]["x"]
                extra = f" | {w['pregate_uw']:.1f} | {w['gate_window_uw']:.1f}"
            else:
                extra = " | -- | --"
            a(f"| {TEMP_LABEL[tag]} | `{v}` | {h['lo']:.1f} | {h['hi']:.1f}{extra} |")
    a("")
    a("### The study's projection against this measurement")
    a("")
    a("| T | study `base` (its extraction) | `gxbase` today | control moved by | G+X *projected* | G+X **measured** | measured - projected |")
    a("|---|---:|---:|---:|---:|---:|---:|")
    for tag in TEMPS:
        k = S["study_anchor"][tag]
        a(f"| {TEMP_LABEL[tag]} | {k['study_base_uw']['x']:.1f} | {S['power'][tag]['x']['base_uw']:.1f} | "
          f"{k['control_moved_uw']['x']:+.1f} | {k['study_gatex_projected_uw']['x']:.1f} | "
          f"{S['power'][tag]['x']['gx_uw']:.1f} | {k['measured_minus_projected_uw']['x']:+.1f} |")
    a("")
    a("The control moved between the study and today because the committed extraction was regenerated "
      "after the study ran (study library "
      f"`{S['study_anchor']['m40C']['study_base_pex_lib_sha256'][:12]}...`, today's "
      f"`{S['study_anchor']['m40C']['today_base_pex_lib_sha256'][:12]}...`); that is why it was re-run rather "
      "than quoted. The saving is read against `gxbase`, never against the study's base.")
    a("")
    # 2
    a("## 2. What is left of the whole-block budget")
    a("")
    d = S["digital_leakage_125c_uw"]
    for tag in TEMPS:
        e = S["power"][tag]["x"]
        a(f"- {TEMP_LABEL[tag]}: the extracted core draws **{e['gx_uw']:.1f} uW**, leaving "
          f"**{e['headroom_uw']:.1f} uW** of the 500 uW whole-block bound for the digital section and every "
          f"other load.")
    a("")
    a(f"No digital switching power is measured (#308). For scale, not as a measurement of the whole block: "
      f"on DR-0018's standby survey the digital section's leakage alone at ff / +125 C / 1.98 V is "
      f"{d['liberty_100c_view_uw']:.2f} uW on the hottest available Liberty view (a lower bound) and "
      f"{d['extrapolated_125c_uw']:.2f} uW extrapolated to 125 C.")
    left = S["power"]["125C"]["x"]["headroom_uw"]
    a("")
    a(budget_text(left, d))
    a("")
    # 3
    a("## 3. Sample validity and the raw-bit check")
    a("")
    a("All six sampler outputs at 35.3 us (V), read under the design's port names: both libraries here "
      "carry the corrected alias table, so `raw_valid` is the valid sampler's own output.")
    a("")
    a("| deck | leg | raw_bit | raw_valid | ring_bit1 | ring_bit2 | ring_bit3 | ring_bit4 | `raw_valid` |")
    a("|---|---|---:|---:|---:|---:|---:|---:|---|")
    for name, legs in S["sampler_outputs"].items():
        for p in ("x", "s"):
            v = {k: x + 0.0 for k, x in legs[p]["v"].items()}
            a(f"| `{name}` | {LEG_LABEL[p]} | {v['bit']:.4f} | {v['valid']:.4f} | {v['bit1']:.4f} | "
              f"{v['bit2']:.4f} | {v['bit3']:.4f} | {v['bit4']:.4f} | "
              f"{'high' if legs[p]['raw_valid_high'] else 'LOW'} |")
    a("")
    valid = {name: legs["x"]["raw_valid_high"] for name, legs in S["sampler_outputs"].items()}
    gx_valid = [name for name in S["sampler_outputs"] if name.startswith("gx-") and valid[name]]
    if len(gx_valid) == 3:
        a("`raw_valid` reads a logic high on the extracted leg in every candidate deck, the two power points "
          "and the entropy corner included. A single snapshot at 35.3 us cannot separate a capture at "
          "20.32 us from a hold of the 0.32 us capture; that timing question stays with #865.")
    else:
        low = [name for name in S["sampler_outputs"] if name.startswith("gx-") and not valid[name]]
        a("`raw_valid` reads LOW on the extracted leg in " + ", ".join(f"`{n}`" for n in low)
          + ": sample validity is **not** established for the candidate there (#865).")
    a("")
    # 4
    a("## 4. Entropy-binding recheck (ss / -40 C / 1.62 V)")
    a("")
    a("The rings are enabled throughout, so the oscillation interval over which jitter accumulates is the "
      "whole 20 us sample period. The loaded-ring period is read between two late crossings inside W_ACT -- "
      "the operating interval, after clocking has started -- and, for comparison with the study's pre-clock "
      "estimator, between rises 3 and 13.")
    a("")
    ml, me = S["entropy_corner"]["late"], S["entropy_corner"]["early"]
    a("| ring | `gxbase` late (ns) | `gx` late (ns) | shift | `gxbase` early (ns) | `gx` early (ns) |")
    a("|---|---:|---:|---:|---:|---:|")
    for i in range(4):
        a(f"| {i + 1} | {ml['base_t0_all_rings_ns'][i]:.4f} | {ml['cand_t0_all_rings_ns'][i]:.4f} | "
          f"{ml['shift_all_rings_pct'][i]:+.4f} % | {me['base_t0_all_rings_ns'][i]:.4f} | "
          f"{me['cand_t0_all_rings_ns'][i]:.4f} |")
    a("")
    di = S["entropy_corner"]["dr0003_inputs"]
    sp = S["entropy_corner"]["study_schematic_ring1_ns"]
    sb, sc = ml["schematic_base_t0_all_rings_ns"][0], ml["schematic_cand_t0_all_rings_ns"][0]
    a("| schematic legs (rise 3 to 13) | ring 1 (ns) | the study's pre-layout probe (ns) | difference |")
    a("|---|---:|---:|---:|")
    a(f"| `gxbase` | {sb:.4f} | {sp['base-std']:.4f} | {(sb / sp['base-std'] - 1) * 100:+.3f} % |")
    a(f"| `gx` | {sc:.4f} | {sp['gate-min']:.4f} | {(sc / sp['gate-min'] - 1) * 100:+.3f} % |")
    a("")
    a("The schematic legs are the committed and the candidate netlists, so they meet the study's pre-layout "
      "probes at this corner; the extracted legs above are what the layout makes of them.")
    a("")
    a("DR-0003 sizes on the wstv = 0.42 ring (ring 1), with Q_array proportional to 1/T_0^3 and sigma_1 a "
      "property of the starved stages no candidate touches. Each row rescales DR-0003's Q_array by the "
      f"cube of the ring-1 period ratio; DR-0003: Q_array = {di['q_array_chosen']:.6f} against the "
      f"requirement {di['q_required']:.6f} ({di['q_array_chosen'] / di['q_required']:.3f}x).")
    a("")
    a("| window | ring-1 `gxbase` (ns) | ring-1 `gx` (ns) | shift | Q_array | x requirement | smallest T_s for N = 4 |")
    a("|---|---:|---:|---:|---:|---:|---:|")
    for which in ("late", "early"):
        e = S["entropy_corner"][which]
        a(f"| {e['window']} | {e['base_t0_ns'] if 'base_t0_ns' in e else e['base_t0_all_rings_ns'][0]:.4f} | "
          f"{e['t0_ns']:.4f} | {e['t0_shift_pct']:+.4f} % | {e['q_array']:.6f} | {e['q_ratio']:.3f}x | "
          f"{e['t_s_min_us']:.2f} us |")
    a("")
    ab = ml["q_array_at_dr0003_t0_if_extracted"]
    a(f"**The margin above is a ratio against the control; the control's own absolute margin is a separate, "
      f"older open item.** DR-0003's loaded T_0 is {di['t0_loaded_ns']:.4f} ns; the extracted ring 1 at this "
      f"corner is {ml['base_t0_all_rings_ns'][0]:.4f} ns (`gxbase`) / {ml['cand_t0_all_rings_ns'][0]:.4f} ns "
      f"(`gx`), about {ml['base_t0_all_rings_ns'][0] / di['t0_loaded_ns']:.1f}x slower. If sigma_1 were "
      f"unchanged post-layout, Q_array at Ts = 20 us would be {ab['gxbase']:.6f} (`gxbase`) / {ab['gx']:.6f} "
      f"(`gx`), about {ab['gx'] / di['q_required']:.2f}x the requirement -- for the committed circuit as much "
      f"as for the candidate. It is not a result of this increment and not caused by G+X: sigma_1 has not "
      f"been re-measured post-layout (DR-0005), and that is the input that would settle it.")
    a("")
    # 5
    a("## 5. Provenance")
    a("")
    a("| deck | corner | job | how it ended | graded cards that missed | elapsed |")
    a("|---|---|---|---|---|---:|")
    for v in POWER_VARIANTS:
        for tag in TEMPS:
            r = S["provenance"]["power"][v][tag]
            a(f"| `{r['name']}` | ff / {TEMPS[tag]:+g} C / 1.98 V | `{r['job_id']}` | {r['job_outcome']} | "
              f"{', '.join(r['failed_limits']) or 'none'} | {r['elapsed_s']} s |")
    for v in POWER_VARIANTS:
        r = S["provenance"]["entropy"][v]
        a(f"| `{r['name']}` | ss / -40 C / 1.62 V | `{r['job_id']}` | {r['job_outcome']} | "
          f"{', '.join(r['failed_limits']) or 'none'} | {r['elapsed_s']} s |")
    ref = S["provenance"]["power"]["gxbase"]["m40C"]
    probe = S["provenance"]["entropy"]["gx"]["probe"]
    a("")
    a(f"All six jobs: runner klt {ref['runner_klt_version']}, ngspice {ref['engine_version']}, model library "
      f"sha256 `{ref['models_lib_sha256'][:16]}...`, {ref['pdk_version']}. The two probes that chose the "
      f"late rise counts ran locally, one corner each (ngspice {probe['engine_version']}, the same model "
      f"library).")
    a("Each fleet row is checked using the canonical request digest and job ID in `submit.json`, the worker's "
      "netlist closure confirming the generated deck, and the executed model library and PDK stamp "
      "matching the client evidence.")
    a("")
    # 6
    a("## 6. Result")
    a("")
    xm = {tag: S["power"][tag]["x"] for tag in TEMPS}
    passing = [t for t in TEMPS if xm[t]["gx_verdict"] == "PASS"]
    failing = [t for t in TEMPS if xm[t]["gx_verdict"] != "PASS"]
    a(f"1. **G+X is now a measurement.** On its own extraction the candidate draws {xm['m40C']['gx_uw']:.1f} "
      f"uW at -40 C and {xm['125C']['gx_uw']:.1f} uW at +125 C, against `gxbase`'s {xm['m40C']['base_uw']:.1f} "
      f"/ {xm['125C']['base_uw']:.1f} uW: a measured saving of {xm['m40C']['saving_uw']:.1f} / "
      f"{xm['125C']['saving_uw']:.1f} uW. The extracted core alone is "
      + ("under 500 uW at both temperatures." if not failing else
         "at or above 500 uW at " + " and ".join(TEMP_LABEL[t] for t in failing)
         + (" and under it at " + " and ".join(TEMP_LABEL[t] for t in passing) if passing else "") + "."))
    left125 = xm["125C"]["headroom_uw"]
    a(f"2. **The whole-block target is not demonstrated.** The core leaves {xm['m40C']['headroom_uw']:.1f} / "
      f"{left125:.1f} uW at -40 / +125 C for the digital section and every other load, and no digital "
      f"switching power is measured (#308). " + budget_text(left125, d))
    a(f"3. **The loaded-ring period at the entropy corner is the control's to "
      f"{abs(ml['t0_shift_pct']):.4f} %** (ring 1, operating interval): on DR-0003's scaling the candidate "
      f"leaves Q_array at {ml['q_ratio']:.3f}x the requirement against the control's "
      f"{di['q_array_chosen'] / di['q_required']:.3f}x. The absolute post-layout margin is not this "
      f"increment's to close (section 4).")
    rb = S["raw_bit_check"]
    bb = S["baseline_raw_bits"]
    a(f"4. **Raw-bit entropy stays open.** `raw_valid` reads high on the candidate's extracted leg in "
      f"{len(gx_valid)} of 3 decks ({', '.join(f'`{n}`' for n in gx_valid) or 'none'}); the "
      f"{rb['valid_samples']} valid transistor-level samples at Ts = 20 us return "
      f"{rb['estimator_verdict']} from the committed estimators (minimum "
      f"{min(rb['estimator_min_n'].values())}-{max(rb['estimator_min_n'].values())} samples each): the "
      f"check is **{rb['result']}** against the {rb['target_bits_per_sample']} bit/sample design target. "
      f"The baseline's behavioural battery ({bb['min_entropy_bits']:.4f} bit/sample minimum over "
      f"{len(bb['corners'])} corners) models the unconditioned baseline, not this gate.")
    a("")
    a("### What goes back to the operator")
    a("")
    a("Neither outcome the issue names as done is reached by this record alone. The options as the "
      "measurement sees them:")
    a("")
    a("1. **Adopt G+X and finish the power disposition on it.** The core is measured; what is missing "
      "for a whole-block verdict is the digital section's switching power (#308), measured or bounded "
      "conservatively. Adopting the candidate is a design change (`design/xschem/xor2.sch` and the "
      "committed cells) and needs its own decision record.")
    a("2. **Adopt G+X and revisit the target with the measured limit in hand** -- the disposition "
      "DR-0021 kept open: an analog allocation or a corner exception sized from these measurements "
      "instead of from the projection.")
    a("3. **Decline G+X** and look for the remaining power elsewhere (a periphery redesign outside this "
      "candidate set), with the matched control re-measured here as the baseline.")
    a("")
    a("Simulation-derived; provisional until silicon.")
    a("")
    return "\n".join(L)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--emit-record", action="store_true",
                    help="mint the append-only reduction record under records/")
    ap.add_argument("--check", type=Path, default=None,
                    help="replay a committed record: recompute, compare results and inputs, write nothing")
    ap.add_argument("--author", default="loom-builder@sky130-trng")
    args = ap.parse_args(argv)
    summary, body = build()
    if args.check:
        rec = read_json(args.check)
        mine = {k: v for k, v in summary.items() if k != "record_id"}
        theirs = {k: v for k, v in rec.items() if k not in (
            "record_id", "author", "timestamp_utc", "repo_sha", "repo_dirty", "repo_dirty_paths")}
        if rec.get("record_id") == ORIGINAL_RECORD:
            mine["supersedes"] = "(none) -- measures the gatex projection of 20261207-021900-1e19af50"
        diffs = replay_diff(json.loads(json.dumps(theirs, default=str)),
                            json.loads(json.dumps(mine, default=str)))
        if diffs:
            for d in diffs[:40]:
                print(f"check FAIL: {d}", file=sys.stderr)
            return 1
        if not replay_equal(theirs, mine):
            print("check FAIL: record differs", file=sys.stderr)
            return 1
        qualifier = " (historical numbers; reporting superseded)" if rec.get("record_id") == ORIGINAL_RECORD else ""
        print(f"check ok: {args.check}{qualifier}")
        return 0
    if not args.emit_record:
        print(body)
        return 0
    now, sha, rid = new_record_id(REPO)
    supersedes = summary.pop("supersedes")
    summary.pop("record_id")
    header = [f"# {rid} -- sampler-core-sizing-study (issue #921 G+X measured on its own extraction)", "",
              f"**Claim**: {CLAIM}", "",
              f"**Level**: {summary['level']}", "",
              "**Seed**: N/A (deterministic reduction over the cited klt sim reports)", "",
              "**Analysis**: `sim/sampler-core-sizing-study/analysis/gx.py`", "",
              "## Replay", "",
              "- `python3 sim/sampler-core-sizing-study/analysis/gx.py --check "
              f"sim/sampler-core-sizing-study/records/{rid}.json`", "",
              "---", ""]
    out = mint_record(RECORDS, REPO, rid, header, body, summary, author=args.author, now=now, sha=sha,
                      supersedes=supersedes)
    return 0 if out else 1


if __name__ == "__main__":
    raise SystemExit(main())
