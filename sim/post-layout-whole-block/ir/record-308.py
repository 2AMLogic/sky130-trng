#!/usr/bin/env python3
"""Mint the #308 record: whole-block measured currents, active power, static IR, EM.

Assembles the append-only record (JSON + Markdown companion under
``sim/post-layout-whole-block/records/``) from the committed pieces, each
re-hashed into the record:

* the 12-point coupled matrix's measured supply currents
  (``ir/measured-currents.json``, from record ``20261201-034131-ca14b027``'s
  fleet reports) and the Ts = 20 us active-power terms per point;
* the gate-model supply-current check (``ir/bridge-check.json``);
* the routed digital netlist's Liberty leakage (``ir/digital-leakage.py``);
* the ``klt power`` results: ``summary.measured-loads.json`` (met1-met5,
  distributed sampler), ``summary.measured-loads.port.json``,
  ``summary.pads-only.measured.json``, and the full-stack
  (li1 + mcon) ``summary.*.full-stack.json`` when present;
* the pad-less ``vdd`` island classification (``ir/island-classification.json``).

Usage: record-308.py [--out-dir DIR]   (writes nothing if a required input is missing)
"""
from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "layout" / "bin"))
from _hashing import sha256_file  # noqa: E402

BLOCK = REPO / "sim" / "post-layout-whole-block"
IR = BLOCK / "ir"
SOURCE_RECORD = BLOCK / "records" / "20261201-034131-ca14b027.json"
TARGET_UW = 500.0


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, IR / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def sha(p: Path) -> str:
    return sha256_file(p)


def short_git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True).stdout.strip()


def build(record_id: str | None = None, ts: str | None = None) -> dict:
    R = _load("run-ir")
    table = json.loads((IR / "measured-currents.json").read_text())
    src = json.loads(SOURCE_RECORD.read_text())
    bridge = json.loads((IR / "bridge-check.json").read_text())
    islands = json.loads((IR / "island-classification.json").read_text())
    leak = json.loads(subprocess.run([sys.executable, str(IR / "digital-leakage.py")], capture_output=True, text=True, check=True).stdout)
    dist = json.loads((IR / "summary.measured-loads.json").read_text())
    port = json.loads((IR / "summary.measured-loads.port.json").read_text())
    pads = json.loads((IR / "summary.pads-only.measured.json").read_text())
    full_pads_p = IR / "summary.pads-only.full-stack.json"
    full_loads_p = IR / "summary.measured-loads.full-stack.json"
    w2_p = IR / "summary.measured-loads.w2.json"
    w2 = json.loads(w2_p.read_text()) if w2_p.exists() else None
    full_pads = json.loads(full_pads_p.read_text()) if full_pads_p.exists() else None
    full_loads = json.loads(full_loads_p.read_text()) if full_loads_p.exists() else None

    def nets(s):
        return [{k: v for k, v in n.items() if k != "islands"} | {
            "islands": [{kk: i.get(kk) for kk in ("island_id", "solved", "unsolved_reason", "current_a", "pad_current_a",
                                                  "worst_case_droop_mv", "worst_case_node_id")} for i in n["islands"]]}
                for n in s["ir_drop_nets"]]

    def em(s):
        return {"status": s["em_verdict"]["status"], "checked_edge_count": s["em_verdict"]["checked_edge_count"],
                "unchecked_edge_count": s["em_verdict"]["unchecked_edge_count"], "fail_count": s["em_verdict"]["fail_count"],
                "worst_edge": s["em_verdict"]["worst_case"], "utilization_by_net": s["em_utilization"]}

    points = []
    for row in table["points"]:
        cur = R.validate_load_row(row)
        t = R.ts20us_terms(row, cur, TARGET_UW * 1e-6)
        points.append({
            "point": row["point"], "source": row["source"], "process": row["process"],
            "temperature_c": row["temperature_c"], "temp_c": row["temperature_c"], "vdd_v": row["vdd_v"],
            "status": row["status"], "report_sha256": row["report_sha256"], "netlist_sha256": row["netlist_sha256"], "remote_job_id": row["remote_job_id"],
            "currents_a": {k: v for k, v in cur.items()},
            "sum_w1_a": row["sum_w1_a"], "sum_w2_a": row["sum_w2_a"],
            "return_minus_sum_w2_a": row["return_minus_sum_w2_a"],
            "p_w1_w": row["p_w1_w"], "p_w2_w": row["p_w2_w"],
            "ts20us": {"analog_and_digital_idle_uw": t["analog_and_digital_idle_w"] * 1e6,
                       "sampler_clock_term_bound_uw": t["sampler_clock_term_bound_w"] * 1e6,
                       "digital_leakage_liberty_uw": None, "digital_switching_uw": None,
                       "measured_total_uw": t["measured_total_w"] * 1e6, "verdict": t["verdict"]},
        })
    worst = max(points, key=lambda p: p["ts20us"]["measured_total_uw"])
    fails = [p["point"] for p in points if p["ts20us"]["verdict"] == "fail"]
    hot = {k: v for k, v in leak["views"].items()}
    for p in points:
        view = {"ff": "ff_100C_1v95", "tt": "tt_100C_1v80", "ss": "ss_100C_1v60"}[p["process"]] if p["temperature_c"] > 50 else \
               {"ff": "ff_n40C_1v95", "tt": "tt_025C_1v80", "ss": "ss_n40C_1v76"}[p["process"]]
        p["ts20us"]["digital_leakage_liberty_uw"] = hot[view]["leakage_nw"] * 1e-3
        p["ts20us"]["digital_leakage_liberty_view"] = view
        p["ts20us"]["digital_leakage_note"] = ("100 C view, a LOWER bound for 125 C" if "100C" in view else
                                               "25 C view for the -40 C point (Liberty has no -40 C tt view)" if view == "tt_025C_1v80" else None)
    now = dt.datetime.fromisoformat(ts) if ts else dt.datetime.now(dt.timezone.utc)
    rid = record_id or f"{now:%Y%m%d-%H%M%S}-{short_git('rev-parse', '--short=8', 'HEAD')}"
    rec = {
        "record_id": rid, "slug": "post-layout-whole-block",
        "level": ("mixed-level (analog transistor / digital gate-level), connectivity-only extract (no R/C) currents "
                  "reused from 20261201-034131-ca14b027 + klt power static IR / EM on the composed GDS (met1-met5, "
                  "and li1+mcon full stack for the census); no digital switching current exists"),
        "claim": ("whole-block (layout/trng_whole) active power at Ts = 20 us from the 12-point coupled matrix's "
                  "measured per-supply currents (rings + sampler; digital switching NOT in the deck), the digital "
                  "halves' separation from the sampler, and static IR / EM with those measured loads -- "
                  "analog term FAILS < 500 uW at ff/-40C, ff/125C and tt/125C on 1.98 V; O5d, O7, O8 stay UNMET"),
        "seeds": {},
        "supersedes": None,
        "supplements": "20261201-034131-ca14b027",
        "author": "loom-builder@sky130-trng",
        "timestamp_utc": now.isoformat(),
        "repo_sha": short_git("rev-parse", "--short=8", "HEAD"),
        "repo_dirty": bool(short_git("status", "--porcelain")),
        "repo_dirty_paths": short_git("status", "--porcelain").splitlines()[:20],
        "tools": {"klt": dist["klt_version"], "klayout": dist["klayout_version"], "ngspice_local": bridge["engine"],
                  "python": sys.version.split()[0],
                  "scripts": ["ir/collect-currents.py", "ir/run-ir.py", "ir/bridge-check.py", "ir/digital-leakage.py",
                              "ir/island-classify.py", "ir/record-308.py"]},
        "artifacts": [str(p.relative_to(REPO)) for p in sorted(IR.glob("*")) if p.is_file()],
        "artifact_manifest": src.get("artifact_manifest"),
        "reduction": {
            "source_record": {"record_id": src["record_id"], "path": str(SOURCE_RECORD.relative_to(REPO)),
                              "sha256": sha(SOURCE_RECORD), "status": "12 of 12 points MET",
                              "reused": "every rail current of every point (report sha256 re-verified by collect-currents.py)"},
            "inputs": {
                "trng_whole_gds_sha256": sha(REPO / "layout/trng_whole/trng_whole.gds"),
                "interface_json_sha256": sha(REPO / "layout/trng_whole/interface.json"),
                "trng_digital_routed_v_sha256": leak["netlist_sha256"],
                "flat_whole_netlist_sha256": src["reduction"]["sources"][0]["netlist_sha256"],
                "program_py_sha256": sha(BLOCK / "program.py"),
                "reduce_whole_block_py_sha256": sha(BLOCK / "analysis/reduce-whole-block.py"),
                "measured_currents_json_sha256": sha(IR / "measured-currents.json"),
                "summary_measured_loads_sha256": sha(IR / "summary.measured-loads.json"),
                "summary_measured_loads_port_sha256": sha(IR / "summary.measured-loads.port.json"),
                "summary_measured_loads_w2_sha256": sha(w2_p) if w2 else None,
                "summary_pads_only_measured_sha256": sha(IR / "summary.pads-only.measured.json"),
                "summary_pads_only_full_stack_sha256": sha(full_pads_p) if full_pads else None,
                "summary_measured_loads_full_stack_sha256": sha(full_loads_p) if full_loads else None,
                "island_classification_sha256": sha(IR / "island-classification.json"),
                "bridge_check_sha256": sha(IR / "bridge-check.json"),
                "spec_measured_loads_sha256": dist["spec"]["sha256"],
                "response_measured_loads_sha256": sha(IR / "response.measured-loads.json.gz"),
                "lef_sha256": dist["em_limits"]["sha256"],
            },
            "program": {
                "deck": "DR-0017 option (b) coupled deck: extracted analog partition (264 transistors, connectivity-only "
                        "extract, no R/C) driving the point's gate model (2 264 primitives, one delay each); analog "
                        "transistor / digital gate-level",
                "pvt": "3 process x 4 (T, Vdd): tt/ss/ff x (-40 C, 1.62 V), (27 C, 1.80 V), (-40 C, 1.98 V), (125 C, 1.98 V); "
                       "all five rails at the point's supply (klt sim corner alter)",
                "clock": "clk 1.8 V PULSE from T0 = 320 ns, period Ts = 100 ns (10 MHz), 49.8 ns wide; rst_n released at 300 ns",
                "stimulus": "the one directed bus program (75 cycles): ID/HT_STARTUP/STATUS reads, CTRL.EN write, 32 raw "
                            "samples, STATUS/RAW_DATA/DATA/ALARM reads, 32 samples with out_ready, final STATUS; digital "
                            "inputs 1.8 V PWL, 0.1 ns edges, 20 ns after each edge",
                "ring_enable": "en1..en4 1.8 V PULSE from 5 ns, 1 us high every 2 us: duty 100 % in W1, 48.07 % in W2",
                "windows": {"w1_ns": [50.0, 250.0], "w2_ns": [520.0, 7770.0],
                            "w1": "rings enabled, rst_n low, clk not started", "w2": "every program cycle at Ts = 100 ns"},
                "sign_convention": table["sign_convention"], "units": table["units"],
                "rail_voltages": "Vvdd = Vvddr1..4 = the point's supply (1.62 / 1.80 / 1.98 V); Vvss = 0",
                "tool_pdk": {"client_klt": src["reduction"]["sources"][0]["remote"]["client_klt_version"],
                             "runner_klt": src["reduction"]["sources"][0]["remote"]["runner_klt_version"],
                             "open_pdks": src["reduction"]["sources"][0]["remote"]["worker_environment"]["pdk"]["stamp_text"],
                             "ngspice": "ngspice-47 (runner binary sha256 "
                                        + src["reduction"]["sources"][0]["remote"]["worker_environment"]["simulator"]["binary_sha256"][:16] + ")",
                             "fifo_depth_and_rtl": {
                                 "composed_digital_macro": "the four-word route (FIFO_DEPTH = 4, pre-#701): routed netlist "
                                     "layout/trng_digital/trng_digital.routed.v sha256 " + leak["netlist_sha256"][:16]
                                     + ", the gate model's source (2 264 primitives) and the digital half of trng_whole",
                                 "macro_gds_sha256": "c65e15818ebb0bf3 (layout/trng_whole/report.json inputs_sha256)",
                                 "rtl_file_pinned_by_the_composition": "digital/rtl/trng_digital.v sha256 "
                                     + sha256_file(REPO / "digital/rtl/trng_digital.v")[:16]
                                     + " -- the post-#701 two-word source (FIFO_DEPTH = 2 in digital/model/params.py); the "
                                       "composition read only its port list (records/20261123-fifo-depth-rtl-repin.md)",
                                 "rtl_git_revision": short_git("log", "-1", "--format=%h", "--", "digital/rtl/trng_digital.v"),
                                 "route_git_revision": short_git("log", "-1", "--format=%h", "--", "layout/trng_digital/trng_digital.routed.v"),
                                 "flat_whole_netlist_sha256": src["reduction"]["sources"][0]["netlist_sha256"]}},
            },
            "points": points,
            "worst_current_point": {"w1": R.select_point(table, None, "w1")["point"], "w2": R.select_point(table, None, "w2")["point"]},
            "ground_return": {"measured": "i_vss_w2 = +i(Vvss) over W2 at every point",
                              "return_minus_rail_sum_w2_a_range": [min(p["return_minus_sum_w2_a"] for p in points),
                                                                   max(p["return_minus_sum_w2_a"] for p in points)],
                              "relative": "0.001 to 0.006 % of the W2 rail sum at every point (-2.0 to -3.1 nA); the W1 return was not measured"},
            "sampler_vs_digital": {
                "vdd_current_is": "the sampler's transistor-level current: the gate model has no supply terminal",
                "bridge_check": bridge,
                "digital_delta_i_a_is_not_switching": "I_vdd[W2] - I_vdd[W1] is negative at every point because the sampler "
                                                       "follows the ring duty (rings' W2/W1 = 0.4806..0.4858) and its "
                                                       "clocked DFFs run at 10 MHz only in W2",
                "digital_leakage_liberty": leak,
                "digital_switching_power": {"measured": False, "value_w": None,
                                            "reason": "no transistor-level digital transient exists (flat whole-block "
                                                      "probe timed out, records/20261106b-rate-probe-repinned-timeout.md); "
                                                      "the gate model draws no supply current; a Liberty activity "
                                                      "estimate would be gate-level evidence and is not made here"},
            },
            "active_power": {
                "target": "< 500 uW active at Ts = 20 us with rings enabled (README row 8; DR-0021 keeps the target)",
                "basis": "analog + digital-idle term = Vdd x sum of the five rails' W1 currents (rings enabled, clk stopped); "
                         "sampler clock term bounded from W2 at 50 kHz; digital leakage = Liberty sum (gate-level); digital "
                         "switching NOT included (unmeasured) -- the measured total is a LOWER bound on the true total",
                "worst_measured_uw": worst["ts20us"]["measured_total_uw"], "worst_point": worst["point"],
                "active_power_uw": worst["ts20us"]["measured_total_uw"],
                "verdict": "unmet" if fails else "not excluded (digital switching unmeasured)",
                "failing_points": fails,
                "missing_terms": ["digital switching power at 50 kHz (unmeasured)", "125 C digital leakage (100 C Liberty view, lower bound)",
                                  "sampler clock term at 50 kHz (bounded, not measured)", "W1 ground return (not measured)"],
                "program_kept_separate": "the W2 figures (Ts = 100 ns, 48.1 % ring duty) are the directed program's own and are not the operating point",
            },
            "ir": {
                "scope": "klt power on layout/trng_whole/trng_whole.gds (sha256 above), top trng_whole; PARTIAL: no via cut "
                         "counting, no device bodies, static loads; met1-met5 model omits li1/mcon",
                "load_case": dist["load_case"],
                "measured_loads_met1_5": {"spec": dist["spec"], "klt_version": dist["klt_version"], "klt_status": dist["klt_status"],
                                          "node_count": dist["node_count"], "edge_count": dist["edge_count"], "island_count": dist["island_count"],
                                          "worst_case_droop_mv": dist["worst_case_droop_mv"], "nets": nets(dist),
                                          "em": em(dist), "reconciliation": dist["reconciliation"], "independent_checks": dist["independent_checks"],
                                          "loads": dist["loads"], "unsolved": dist["warnings_unsolved"]},
                "measured_loads_port_placement": {"spec": port["spec"], "worst_case_droop_mv": port["worst_case_droop_mv"],
                                                  "nets": nets(port), "em": em(port)},
                "pads_only_met1_5": {"spec": pads["spec"], "islands": pads["islands"], "unsolved": pads["warnings_unsolved"]},
                "measured_loads_w2_program": ({"spec": w2["spec"], "load_case": w2["load_case"], "worst_case_droop_mv": w2["worst_case_droop_mv"],
                                               "nets": nets(w2), "em": em(w2), "reconciliation": w2["reconciliation"],
                                               "note": "the 100 ns program's own window (ring duty 48.07 %), kept separate from the Ts = 20 us case"}
                                              if w2 else None),
                "full_stack_pads_only": ({"spec": full_pads["spec"], "node_count": full_pads["node_count"], "edge_count": full_pads["edge_count"],
                                          "island_count": full_pads["island_count"], "islands": full_pads["islands"],
                                          "max_decomposition_cells": full_pads["max_decomposition_cells"], "klt_version": full_pads["klt_version"]}
                                         if full_pads else None),
                "full_stack_measured_loads": ({"spec": full_loads["spec"], "worst_case_droop_mv": full_loads["worst_case_droop_mv"],
                                               "nets": nets(full_loads), "em": em(full_loads), "reconciliation": full_loads["reconciliation"]}
                                              if full_loads else "not completed within the #308 budget: two attempts of the "
                                                                 "390k-node Jacobi-CG solve ran 23 and 32 min of CPU without finishing on the "
                                                                 "shared host and were stopped; reproduce with run-ir.py --stack full"),
                "digital_pin_mapping": "the digital macro's VPWR / VGND are labels on the SAME conductors the pads name vdd / vss "
                                       "(interface.json supply_aliases; klt power matches by any label carried, so the archived "
                                       "runs reported the identical island under both names); loads for a digital current go on "
                                       "vdd / vss at the macro's instance locations -- none placed, no measured current exists",
                "independent_check": "per net: KCL at every non-pad node (|sum| <= 1e-12 A) and the sum of I*R along the "
                                     "pad-to-worst-node path against the solved node voltages (|diff| < 1e-9 V)",
            },
            "island_classification": islands,
            "em": {"limits": dist["em_limits"], "verdict_met1_5": dist["em_verdict"]["status"],
                   "verdict_port": port["em_verdict"]["status"], "verdict_full_stack": full_loads["em_verdict"]["status"] if full_loads else None,
                   "applicability": dist["em_limits"]["applicability"],
                   "worst_edges": {"distributed": dist["em_utilization"], "port": port["em_utilization"]},
                   "caveats": ["one merged via polygon = one via's limit (klt power's per-shape model): an via array is "
                               "judged pessimistically", "met1-met5 model: the 12 pad-less tie pieces' 1 092 edges are unchecked"]},
            "obligations": [
                {"id": "O5a", "status": "MET", "reason": "ring currents transistor-level at 12 points (unchanged)"},
                {"id": "O5d", "status": "UNMET", "reason": "sampler's own vdd current is now transistor-level (bridge check) but the "
                                                           "digital switching current / power is not measured; the sampler's own vss "
                                                           "return is derived, not measured"},
                {"id": "O7", "status": "UNMET", "reason": "static IR with the measured ring + sampler loads is solved (28.0 mV worst, "
                                                          "met1-met5, partial) but with no digital load"},
                {"id": "O8", "status": "UNMET", "reason": "entropy statistics at the ratified Ts: unchanged"},
            ],
            "ac3_claimable": False,
        },
    }
    return rec


MD = """# {rid} -- post-layout-whole-block

**Claim**: {claim}

**Level**: {level}
**Seeds**: N/A (deterministic reduction of measured currents; no stochastic input)
**Supersedes**: (none -- supplements `{supplements}` for #308; its twelve rows stand)

---

# Whole-block active power and static IR from measured per-supply currents (issue #308)

{body}

## Provenance

- Author: {author}
- Timestamp (UTC): {ts}
- Repo commit: `{sha}`; working tree: {dirty}
- Tools: {tools}
- Inputs (sha256): {inputs}

**Level: {level}**. Simulation-derived, provisional until measured on silicon; not foundry sign-off.
"""


def render_md(rec: dict) -> str:
    r = rec["reduction"]
    worst = max(r["points"], key=lambda q: q["ts20us"]["measured_total_uw"])
    d = r["ir"]["measured_loads_met1_5"]
    p = r["ir"]["measured_loads_port_placement"]
    rows = []
    for q in r["points"]:
        c = q["currents_a"]
        t = q["ts20us"]
        rows.append(f"| {q['point']} | {c['vddr1_w1_a']*1e6:.4f} | {c['vddr2_w1_a']*1e6:.4f} | {c['vddr3_w1_a']*1e6:.4f} | {c['vddr4_w1_a']*1e6:.4f} | "
                    f"{c['vdd_w1_a']*1e6:.3f} | {q['sum_w1_a']*1e6:.4f} | {q['sum_w2_a']*1e6:.4f} | {c['vss_w2_return_a']*1e6:.4f} | "
                    f"{t['analog_and_digital_idle_uw']:.2f} | {t['sampler_clock_term_bound_uw']:.3f} | {t['digital_leakage_liberty_uw']:.3f} | **{t['verdict']}** |")
    nets = "\n".join(f"| {n['net']} | {n['instance_count']} | {n['current_a']*1e6:.3f} | {n['pad_count']} | {n['solved_island_count']} / {n['unsolved_island_count']} | "
                     f"{(n['worst_case_droop_mv'] or 0):.4f} | {n['worst_case_node']['node_id'] if n.get('worst_case_node') else '-'} |"
                     for n in d["nets"])
    em = d["em"]
    util = em["utilization_by_net"]
    emrows = "\n".join(f"| {net} | " + " | ".join(
        (f"{u['utilization']*100:.1f} % ({u['layer']}, {u['current_a']*1e6:.1f} uA / {u['current_limit_a']*1e6:.0f} uA)" if u else "unchecked")
        for u in (util[net]["metal"], util[net]["via"])) + " |" for net in util)
    isl = "\n".join(f"| {i['island_id']} | {i['bbox_um']} | {i['mcon_cuts_in_window']} / {i['via_m1m2_in_window']} | "
                    f"{', '.join(i['met1_labels'])} | {', '.join(i['li1_labels'])} | {i['merged_into_padded_vdd_in_full_stack']} | **{i['classification']}** |"
                    for i in r["island_classification"]["islands"])
    fs = r["ir"]["full_stack_pads_only"]
    fsl = r["ir"]["full_stack_measured_loads"]
    body = f"""**Verdict.** The whole-block analog + digital-idle term at Ts = 20 us with rings enabled,
recomputed from the 12-point coupled matrix's measured per-supply currents, **FAILS
the `< 500 uW` target at {len(r['active_power']['failing_points'])} of the 12 points**: {', '.join(r['active_power']['failing_points'])}.
Worst: **{r['active_power']['worst_measured_uw']:.2f} uW** at {r['active_power']['worst_point']}
({worst['ts20us']['analog_and_digital_idle_uw']:.2f} analog + digital-idle + {worst['ts20us']['sampler_clock_term_bound_uw']:.2f} sampler clock bound). The
digital switching power is **not measured** (no transistor-level digital transient exists; the coupled
deck's gate model has no supply connection) and is NOT in these totals, which are therefore lower
bounds: the failure stands whatever it is. **O5d, O7 and O8 stay UNMET; #18 AC3 is not claimed.**
Power row of the characterization report moves from `not measured` to `unmet` on this record.

**What is measured, and what it is.** Every current below is `delivered = -i(V<rail>)` in A over the
point's own supply, from the fleet reports of record `{r['source_record']['record_id']}` (12 of 12 MET,
report sha256 re-verified by `collect-currents.py`). **W1 = 50-250 ns**: rings enabled, `rst_n` low,
clock not started -- the only whole-block term the coupled deck measures at the 20 us cadence.
**W2 = 520-7770 ns**: the directed 100 ns program, ring duty 48.07 %, kept separate. The ground return
`+i(Vvss)` over W2 is within {r['ground_return']['relative']}.

**Sampler vs digital.** The deck's digital half is an XSPICE gate model: `d_genlut`/`d_dff` have no
analog terminals, the `adc_bridge` input current is **{r['sampler_vs_digital']['bridge_check']['adc_bridge_input_current_a']} A**
and the `dac_bridge` driver charge **{r['sampler_vs_digital']['bridge_check']['dac_bridge_driver_charge_c']} C** on the deck's own cards
(`ir/bridge-check.py`, {rec['tools']['ngspice_local']}). So `i_vdd` (W1 and W2) **is the sampler's
transistor-level current**, and `I_vdd[W2] - I_vdd[W1]` (negative everywhere) is the sampler's own
dependence on ring duty and clock, not a digital current. Digital **leakage** is a Liberty sum over the
routed netlist's {r['sampler_vs_digital']['digital_leakage_liberty']['instance_count']} instances (gate-level, state-independent):
{r['sampler_vs_digital']['digital_leakage_liberty']['views']['ff_100C_1v95']['leakage_nw']*1e-3:.2f} uW at ff_100C_1v95 (a lower bound for 125 C),
{r['sampler_vs_digital']['digital_leakage_liberty']['views']['ff_n40C_1v95']['leakage_nw']*1e-3:.3f} uW at ff_n40C_1v95. Digital
**switching** power: none measured; no Liberty activity estimate is made (it would be gate-level evidence).

| point | vddr1 W1 | vddr2 W1 | vddr3 W1 | vddr4 W1 | vdd W1 | sum W1 (uA) | sum W2 (uA) | vss return W2 | Ts=20us analog+digital-idle (uW) | sampler clock bound (uW) | digital leakage, Liberty (uW) | verdict vs 500 uW |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
{chr(10).join(rows)}

Allocation assumptions: the Ts = 20 us figure is the W1 sum at the point's supply (rings on
continuously, sampler following, digital idle with the clock stopped); the sampler's clocked-DFF
current at 10 MHz is `I_vdd[W2] - 0.4807 x I_vdd[W1]` (the ring rails' own W2/W1), re-scaled to 50 kHz
and reported only as a bound; the digital leakage is the Liberty sum at the nearest view. Against the
PEX-based `sampler_core` controls of DR-0021 (566.5 / 590.7 uW at ff / 1.98 V) these whole-block figures
(603.4 / 666.0 uW, rings + sampler, connectivity-only extract) are a different deck, not a re-measurement.

**Static IR with the measured loads** (`klt power` {d['klt_version']}, KLayout {rec['tools']['klayout']}, GDS
`{r['inputs']['trng_whole_gds_sha256'][:16]}`, top `trng_whole`, pads at {r['ir']['load_case']['supply_v']} V; **partial**:
no via cut counting, no device bodies, static loads). Load case: the worst-current point
**{r['ir']['load_case']['point']}**, W1 -- four ring loads at their rail islands' node centroids
({r['ir']['measured_loads_met1_5']['loads']['ring_total_a']*1e6:.3f} uA), the sampler's {r['ir']['measured_loads_met1_5']['loads']['sampler_vdd_a']*1e6:.3f} uA over 16 equal taps on the padded `vdd`
island inside the analog macro, every instance returning to `vss`; **no digital load**. Per rail the
attached current equals the measured one exactly; the `vss` return attached is
{d['reconciliation']['vss']['attached_a']*1e6:.4f} uA.

| net | instances | attached (uA) | pads | islands solved / unsolved | worst droop (mV) | worst node |
|---|---:|---:|---:|---:|---:|---|
{nets}

Independent checks (per net): KCL at every non-pad node, max |residual| <= 1e-12 A; the sum of I x R along
the pad-to-worst-node path against the solved voltages, e.g. `vss`: {d['independent_checks']['vss']['path']['edges']} edges,
{d['independent_checks']['vss']['path']['sum_ir_v']*1e3:.6f} mV vs {d['independent_checks']['vss']['path']['delta_v']*1e3:.6f} mV
(difference {d['independent_checks']['vss']['path']['difference_v']*1e9:.2f} nV). With the sampler load concentrated at the
macro's `vdd` port instead (`summary.measured-loads.port.json`) the `vdd` droop is {p['nets'][0]['worst_case_droop_mv']:.4f} mV and the worst
droop {p['worst_case_droop_mv']:.4f} mV: the two placements bracket where in the stack the sampler draws.
The 100 ns program's own window (W2, ff / 125 C / 1.98 V, `summary.measured-loads.w2.json`) solves
separately: worst droop {r['ir']['measured_loads_w2_program']['worst_case_droop_mv']:.2f} mV, `vss` attached
{r['ir']['measured_loads_w2_program']['reconciliation']['vss']['attached_a']*1e6:.4f} uA against the measured return
{r['ir']['measured_loads_w2_program']['reconciliation']['vss']['measured_return_w2_a']*1e6:.4f} uA, worst via utilization
{max(u['via']['utilization'] for u in r['ir']['measured_loads_w2_program']['em']['utilization_by_net'].values() if u['via'])*100:.0f} % -- kept apart from the Ts = 20 us case.
In the distributed case 223.1 uA (15 of the 16 taps) runs through a chain of single-cut met1-met2
`via` hops in series (three, at x = 115-116 um, y = 293-298 um, each a 0.15 x 0.15 um cut) on the analog
macro's `vdd` path, which uses the met1 rail as a conductor between met2 jumps: the grid finding of
this issue, and the EM worst case below.

**Pad-less `vdd` islands -- 12, all `connected_via_li1_mcon`, 0 missing strap.** In the met1-met5 model
`vdd` is 1 padded island + 12 pieces of 83 nodes / 91 edges, met1 only, 3.0 x 1.1 um at y = 272.6-273.7
(one or two per ring position). Each is the met1 `vdd` tie (labels `vdd`, `y`, `nwell_vdd`) over the `mpa`/`mpb`
pmos sources of a `sampler_nand2` in a sampler-core slice, joined DOWN by 7 mcon to the slice's li1 rail
and owning no met1-met2 via. With li1 + mcon declared and `max_decomposition_cells` raised, the
full-stack extraction (klt {fs['klt_version'] if fs else 'n/a'} at {fs['max_decomposition_cells'] if fs else 'n/a'}) solves the decomposition
klayout-tools#3124 left unsolved: **{fs['island_count'] if fs else '-'} islands, 0 unsolved, {fs['node_count'] if fs else '-'} nodes** -- all twelve merge into
the padded `vdd` island. The count against the tested layout is unchanged (12), the `no_pad` status is
the omitted layers, and nothing floats. Follow-up for layout: the supply to these ties is li1-carried
(12.8 ohm/sq). The full-stack solve WITH loads did not complete in this issue's budget (two
attempts, 23 and 32 min of CPU, stopped); `run-ir.py --stack full` reproduces it; the
census above is the pads-only run.

| island | bbox (um) | mcon / via | met1 labels | li1 labels | merged in full stack | classification |
|---|---|---|---|---|---|---|
{isl}

**EM.** Limits declared per role from the installed `sky130_fd_sc_hd__nom.tlef` (open_pdks
`{r['em']['limits']['open_pdks_pin'][:12]}`, sha256 `{r['em']['limits']['sha256'][:16]}`): `DCCURRENTDENSITY AVERAGE`
met1/met2 2.8 mA/um, met3/met4 6.8, met5 10.17, mcon 0.36 mA per via, via 0.29, via2/via3 0.48, via4
2.49 -- converted x 1e-3 to A/um and A; li1 publishes none. **Applicability: Iavg_max at Tj = 90 C** --
conservative at -40 C and 27 C, NOT a pass at 125 C (no 125 C limit is published in the installed PDK).
Verdict (distributed, met1-met5): **{em['status']}** -- {em['checked_edge_count']} edges checked, {em['fail_count']} fail,
{em['unchecked_edge_count']} unchecked (the 12 tie pieces). Worst edge: a single-cut `vdd` met1-met2 `via` at
{util['vdd']['via']['current_a']*1e6:.1f} uA = {util['vdd']['via']['utilization']*100:.0f} % of the 90 C per-cut limit, and that at the 125 C point: **open at 125 C**. One merged via polygon is judged against one via's limit (pessimistic for arrays).

| net | worst metal edge | worst via edge |
|---|---|---|
{emrows}

## Reproduce

```bash
klt artifact get --all --prefix sim/post-layout-whole-block/runs/20261201-034131-ca14b027/grid- \
    manifests/artifacts/post-layout-whole-block-20261201-034131-ca14b027.manifest.json -o <art>   # 12 reports, sha256-verified
python3 sim/post-layout-whole-block/ir/collect-currents.py sim/post-layout-whole-block/records/20261201-034131-ca14b027.json <art>/sim/post-layout-whole-block/runs/20261201-034131-ca14b027 /tmp/measured-currents.json
python3 sim/post-layout-whole-block/ir/bridge-check.py --out /tmp/bridge-check.json        # local ngspice
python3 sim/post-layout-whole-block/ir/run-ir.py /tmp/wb-ir-308                             # ~50 s, klt {rec['tools']['klt']}
python3 sim/post-layout-whole-block/ir/run-ir.py /tmp/wb-ir-308-port --sampler-placement port
python3 sim/post-layout-whole-block/ir/run-ir.py /tmp/wb-ir-308-full --stack full --no-response   # li1+mcon
python3 sim/post-layout-whole-block/ir/island-classify.py --out /tmp/island-classification.json
python3 sim/tests/test_whole_block_ir.py
```

## Obligations (DR-0017)

| id | obligation | status | reason |
|---|---|---|---|
{chr(10).join(f"| {o['id']} | {o['obligation'] if 'obligation' in o else ''} | {o['status']} | {o['reason']} |" for o in r['obligations'])}
"""
    return MD.format(rid=rec["record_id"], claim=rec["claim"], level=rec["level"], supplements=rec["supplements"],
                     author=rec["author"], ts=rec["timestamp_utc"], sha=rec["repo_sha"],
                     dirty="dirty" if rec["repo_dirty"] else "clean", tools=json.dumps(rec["tools"]),
                     inputs=json.dumps(r["inputs"], indent=1), body=body)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out-dir", type=Path, default=BLOCK / "records")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--record-id", help="pin the record id (otherwise now-<git sha8>)")
    ap.add_argument("--timestamp", help="ISO-8601 timestamp to record with --record-id")
    a = ap.parse_args(argv)
    if (a.record_id is None) != (a.timestamp is None):
        ap.error("--record-id and --timestamp go together")
    rec = build(a.record_id, a.timestamp)
    for o in rec["reduction"]["obligations"]:
        o.setdefault("obligation", {"O5a": "ring-supply currents vddr1-vddr4 (transistor-level)",
                                    "O5d": "digital supply current / dynamic power; sampler's own vdd/vss current",
                                    "O7": "static IR with a digital load", "O8": "entropy statistics at the ratified Ts"}[o["id"]])
    md = render_md(rec)
    if a.dry_run:
        print(md[:4000])
        return 0
    (a.out_dir / f"{rec['record_id']}.json").write_text(json.dumps(rec, indent=1) + "\n")
    (a.out_dir / f"{rec['record_id']}.md").write_text(md)
    print(rec["record_id"])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
