#!/usr/bin/env python3
"""Reduce the issue #921 sampler_core sizing study into its tables and record.

    python3 sim/sampler-core-sizing-study/analysis/study.py            # print
    python3 sim/sampler-core-sizing-study/analysis/study.py --emit-record
    python3 sim/sampler-core-sizing-study/analysis/study.py --check sim/sampler-core-sizing-study/records/<id>.json

Inputs, all committed under sim/sampler-core-sizing-study/corners/:

* the PRE-LAYOUT probes (make-probe-requests.py; one ff / 1.98 V temperature
  each, Ts = 100 ns scale model of the 20 us deck): the instrumented rail
  split, the clock-gated and XOR-resized variants, the w_90 sweep of both
  XOR variants, and the ring period at DR-0003's entropy-binding corner.
  These RANK the candidates: their savings are projected, not extracted.
* the Ts = 20 us fleet reports (make-ts20u-requests.py): `base` (PR #628's
  deck, byte for byte), `gate` (candidate G on its own extracted circuit)
  and `gatex` (candidates G + X, a labelled PEX-annotated resize).

Arithmetic that would silently lie if it rotted:

* a leg's whole-core power is the signed sum of its five rail currents (the
  sources read negative when delivering) times 1.98 V, from the `.meas AVG`
  cards over W_ACT = 20.32-40.32 us -- never from the in-report helper alone;
  where a report carries the helper card, it must agree with that sum;
* the verdict grades the unrounded total against the strict < 500 uW bound;
* a candidate's saving is measured only against a baseline whose fleet
  runner, engine, model library and PDK revision all match its own;
* a job that ended in klt's verdict exit (3: a graded measurement missed its
  limit) is a COMPLETED run whose failure the tables must show -- refusing it
  would hide a failing candidate; any other non-done state refuses;
* the study's `base` control must reproduce PR #628's own committed reports;
* the simulated process, temperature and every supply rail must match the row;
* sampler-output interpretation uses the descriptor and LVS correspondence
  archived for the fleet library and deck hashes. The 35.3 us snapshot
  measures the output level and leaves the 20.32 us capture unverified;
* the entropy-binding recheck scales DR-0003's `Q_array` by the cube of the
  measured ring-1 period ratio at ss / -40 C / 1.62 V (sigma_1 is a property
  of the untouched starved stages) and, for a gated ring, by T_on / T_s;
* w_90 is the committed interpolation (sim/bin/ro_array_math.py), and the
  committed-gate control must reproduce the committed 121.99 ps within 5 %;
* every probe report's recorded deck hash must equal its regenerated
  netlist's, and `base` must hash to PR #628's recorded deck.

A missing or errored input refuses to emit anything (EvidenceError), never a
partial table. No klt, no PDK, no ngspice runs here.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SLUG_DIR = HERE.parent
REPO = SLUG_DIR.parents[1]
sys.path.insert(0, str(REPO / "sim" / "bin"))
sys.path.insert(0, str(SLUG_DIR))
sys.path.insert(0, str(REPO / "layout" / "bin"))
from _hashing import sha256_json  # noqa: E402
import ro_array_math as ram  # noqa: E402  (the committed sizing laws)
from evidence_record import fleet_job_ids, mint_record, new_record_id  # noqa: E402
from replay_equal import replay_diff, replay_equal  # noqa: E402  (DR-0020: the one replay rule)
from loadmod import load_module  # noqa: E402

gen = load_module("make_ts20u_requests", SLUG_DIR / "make-ts20u-requests.py")
pgen = load_module("make_probe_requests", SLUG_DIR / "make-probe-requests.py")

CORNERS = SLUG_DIR / "corners"
RECORDS = SLUG_DIR / "records"
OPERATING_POINT_RECORD = REPO / "sim" / "ro-array-operating-point" / "records" / "20260825-093740-53f1f7a.json"
BATTERY_RECORD = REPO / "sim" / "raw-bit-min-entropy" / "records" / "20261010-102516-3966094.json"
VOLUME_RECORD = REPO / "sim" / "raw-bit-volume-campaign" / "records" / "20261010-095913-3966094.json"
#: PR #628's own Ts = 20 us reports (the same deck this study re-measures as `base`)
PR628_REPORTS = REPO / "sim" / "post-layout-sampler-core" / "corners"
# Six output nets from the descriptor and LVS record at the original study revision.
FLEET_WIRING = HERE / "fleet-wiring.json"
FLEET_WIRING_SHA256 = "56a00104ecec6e6851f514d57543b01ae4c33d36c8d8f2ad2957421431686717"
ORIGINAL_RECORD = "20261206-235526-47c5c47d"
ORIGINAL_RAW_BITS_SHA256 = "07636c228074a93a15af97aa2d23319f52c8af753f22be7d1535d74c64154d44"
#: DR-0018's two-word standby record: the digital section's leakage at ff / 125 C / 1.98 V
IDLE_LEAKAGE_RECORD = REPO / "sim" / "ro-array-idle-leakage" / "records" / "20261203-170822-4eb71307.md"

CLAIM = ("sampler_core sizing study (issue #921): where the ff / 1.98 V active power goes, which "
         "candidates save what against their cost in jitter and entropy, and the measured Ts = 20 us "
         "whole-core power of the clock-gated finalist against its matched baseline")

VDD = gen.VDD
TARGET_UW = gen.TARGET_W * 1e6
COMMITTED_W90_FF_S = 121.98696509150575e-12   # xor-combining-bandwidth, ff / -40 C / 1.98 V
W90_CONTROL_TOL = 0.05

#: probe variants in report order: (clk, xor)
PROBE_VARIANTS = (("base", "std"), ("gate", "std"), ("hold", "std"),
                  ("base", "min"), ("gate", "min"))
GROUPS = (("rings", ("vddr1", "vddr2", "vddr3", "vddr4")),
          ("buffers", ("vddb",)),
          ("xor12", ("vddx12",)),
          ("xor3", ("vddx3",)),
          ("samplers", ("vddsb", "vddsr", "vddsv")))
RAILS_PROBE = ("vddr1", "vddr2", "vddr3", "vddr4", "vddb", "vddx12", "vddx3",
               "vddsb", "vddsr", "vddsv")
TS20U_VARIANTS = ("base", "gate", "gatex")
TEMPS = (("m40C", -40.0), ("125C", 125.0))
#: the six sampler outputs as the deck names them (raw_bit, raw_valid, ring_bit1..4)
SNAP_OUTS = ("bit", "valid", "bit1", "bit2", "bit3", "bit4")
#: logic-high limit the requests grade `raw_valid` against (make-ts20u-requests.py)
RAW_VALID_MIN_V = gen.RAW_VALID_MIN_V
OUTPUT_PORTS = ("raw_bit", "raw_valid", "ring_bit1", "ring_bit2", "ring_bit3", "ring_bit4")
#: `base` must reproduce PR #628's committed reports to here (uW per leg)
PR628_AGREEMENT_UW = 1e-6
_DIGITAL_RE = re.compile(
    r"The digital contribution is ([0-9.]+) .W using the ff / 100 .C / [0-9.]+ V\s+view and "
    r"([0-9.]+) .W with the survey's exponential temperature extrapolation")


class EvidenceError(RuntimeError):
    """A problem with the evidence; never produces a table or a record."""


# ------------------------------------------------------------------ loaders
def read_json(p: Path) -> dict:
    """A committed input, or EvidenceError naming it -- never a partial table."""
    try:
        return json.loads(p.read_text())
    except FileNotFoundError:
        raise EvidenceError(f"missing input {p}") from None
    except (OSError, ValueError) as exc:
        raise EvidenceError(f"unreadable input {p}: {exc}") from None


def corner_measurements(report: dict, name: str, process: str, temp_c: float,
                        supply_v: dict[str, float]) -> dict[str, float]:
    """name -> value for the report's one corner, refusing anything unusable."""
    if report.get("status") not in ("pass", "fail"):
        raise EvidenceError(f"{name}: report status {report.get('status')!r}")
    corners = report.get("corners") or []
    if len(corners) != 1:
        raise EvidenceError(f"{name}: {len(corners)} corners, expected 1")
    for field, expected in (("process", process), ("temperature_c", temp_c), ("supply_v", supply_v)):
        actual = corners[0].get(field)
        if actual != expected:
            raise EvidenceError(f"{name}: corner {field} is {actual!r}, expected {expected!r}")
    out: dict[str, float] = {}
    for m in corners[0].get("measurements") or []:
        if m.get("status") not in ("pass", "fail"):
            raise EvidenceError(f"{name}: measurement {m.get('name')} is {m.get('status')}")
        v = m.get("value")
        if not isinstance(v, (int, float)) or not math.isfinite(v):
            raise EvidenceError(f"{name}: measurement {m.get('name')} has no finite value")
        out[m["name"]] = float(v)
    return out


def load_probe(name: str, process: str, temp_c: float, vdd: float) -> dict[str, float]:
    d = CORNERS / name
    plan = read_json(d / "plan.json")
    report = read_json(d / "report.json")
    rec = report.get("environment", {}).get("netlist_sha256")
    if rec != plan["netlist_sha256"]:
        raise EvidenceError(f"{name}: report deck {rec} != planned deck {plan['netlist_sha256']}")
    m = corner_measurements(report, name, process, temp_c, {src: vdd for src, _ in pgen.RAILS})
    for rail in RAILS_PROBE:
        if f"i_{rail}_act" not in m:
            raise EvidenceError(f"{name}: no i_{rail}_act")
    return m


def load_w90(name: str, process: str, vdd: float) -> dict[str, float]:
    d = CORNERS / name
    plan = read_json(d / "plan.json")
    report = read_json(d / "report.json")
    rec = report.get("environment", {}).get("netlist_sha256")
    if rec != plan["netlist_sha256"]:
        raise EvidenceError(f"{name}: report deck {rec} != planned deck {plan['netlist_sha256']}")
    m = corner_measurements(report, name, process, -40.0, {"vdd": vdd})
    swings = {w: (m[f"vx{i}"] - m[f"vn{i}"]) / vdd
              for i, w in enumerate(pgen.W90_WIDTHS_PS, 1)}
    out = {ram.SWING_KEY[w]: s for w, s in swings.items()}
    out["tpd_lh_s"] = m["ty1"] - m["ta1"]
    return out


def job_outcome(report: dict, name: str) -> str:
    """How the fleet job ended, from the report alone.

    klt exits 3 when a graded measurement misses its limit: the engine still
    ran to completion and the report is usable evidence -- of a FAILURE the
    tables must show. Only that state and a clean exit are accepted; a crash,
    a ceiling kill or an errored corner refuses.
    """
    remote = report.get("environment", {}).get("remote") or {}
    corner = (report.get("corners") or [{}])[0]
    state, code, status = remote.get("state"), str(remote.get("exit_code")), report.get("status")
    engine_ran = (corner.get("engine_exit_code") == 0
                  and corner.get("engine_killed_by_signal") is None)
    if (state, code, status) == ("done", "0", "pass"):
        return "completed (klt exit 0)"
    if (state, code, status) == ("failed", "3", "fail") and engine_ran:
        return "completed; verdict fail (klt exit 3)"
    ids = fleet_job_ids(report)
    raise EvidenceError(f"{name}: job {ids[0] if len(ids) == 1 else ids} state {state} exit {code} "
                        f"(report {status}, engine exit {corner.get('engine_exit_code')})")


def failed_limits(report: dict) -> list[str]:
    """The graded measurements that missed their limit, in report order."""
    return [mm["name"] for mm in (report["corners"][0].get("measurements") or [])
            if mm.get("status") == "fail"]


def load_ts20u(variant: str, tag: str) -> dict:
    d = CORNERS / f"{variant}-ts20u-{tag}-1.98V"
    name = d.name
    plan = read_json(d / "plan.json")
    report = read_json(d / "report.json")
    env = report.get("environment", {})
    remote = env.get("remote") or {}
    m = corner_measurements(report, name, "ff", dict(TEMPS)[tag], dict.fromkeys(gen.SUPPLY_RAILS, VDD))
    # the generated deck itself is not committed; its hash is, twice (the
    # plan and the report), and make-ts20u-requests.py refuses to write a
    # `base` whose regenerated deck does not hash to PR #628's
    if env.get("netlist_sha256") != plan["netlist_sha256"]:
        raise EvidenceError(f"{name}: reported deck {env.get('netlist_sha256')} != planned "
                            f"deck {plan['netlist_sha256']}")
    outcome = job_outcome(report, name)
    ids = fleet_job_ids(report)
    job = ids[0] if len(ids) == 1 else ids
    legs = {}
    for p in ("x", "s"):
        rails = [m[f"{p}_ir{i}_act"] for i in (1, 2, 3, 4)]
        blk = m[f"{p}_ib_act"]
        leg = {
            "i_rings_a": -sum(rails), "i_block_a": -blk,
            "rings_uw": -sum(rails) * VDD * 1e6, "block_uw": -blk * VDD * 1e6,
            "rst_uw": -(sum(m[f"{p}_ir{i}_rst"] for i in (1, 2, 3, 4)) + m[f"{p}_ib_rst"]) * VDD * 1e6,
            "periods_ns": [(m[f"{p}_r{i}b"] - m[f"{p}_r{i}a"]) * 1e9 / 10 for i in (1, 2, 3, 4)],
            "xo_max_v": m[f"{p}_xo_max"], "xo_min_v": m[f"{p}_xo_min"], "xo_avg_v": m[f"{p}_xo_avg"],
            "snap_valid_v": m[f"{p}_snap_valid"], "snap_bit_v": m[f"{p}_snap_bit"],
            "snap_v": {out: m[f"{p}_snap_{out}"] for out in SNAP_OUTS},
        }
        leg["total_uw"] = leg["rings_uw"] + leg["block_uw"]
        if f"{p}_pwr_act" in m:
            leg["helper_uw"] = m[f"{p}_pwr_act"] * 1e6
            if abs(leg["helper_uw"] - leg["total_uw"]) > 1e-6 * max(leg["total_uw"], 1e-9):
                raise EvidenceError(f"{name}: {p} helper {leg['helper_uw']} uW disagrees with the "
                                    f"rail sum {leg['total_uw']} uW")
        if variant != "base":
            leg["gate_window_uw"] = -(m[f"{p}_ib_gate"]) * VDD * 1e6
            leg["pregate_uw"] = -(m[f"{p}_ib_pregate"]) * VDD * 1e6
        legs[p] = leg
    return {
        "name": name, "variant": variant, "tag": tag, "plan": plan, "legs": legs,
        "job_id": job, "runner_klt_version": remote.get("runner_klt_version"),
        "engine_version": env.get("engine_version"),
        "models_lib_sha256": env.get("models_lib_sha256"),
        "netlist_sha256": env.get("netlist_sha256"),
        "pdk_version": (report.get("provenance", {}).get("pdk") or {}).get("version"),
        "elapsed_s": remote.get("elapsed_seconds"),
        "report_status": report.get("status"),
        "job_outcome": outcome,
        "failed_limits": failed_limits(report),
        "snap_valid_status": {mm["name"]: mm["status"] for mm in
                              (report["corners"][0].get("measurements") or [])
                              if mm["name"].endswith("_snap_valid")},
    }


def leg_total_uw(m: dict[str, float], p: str) -> float:
    """A leg's whole-core power from its five `.meas AVG` rail cards."""
    return -(sum(m[f"{p}_ir{i}_act"] for i in (1, 2, 3, 4)) + m[f"{p}_ib_act"]) * VDD * 1e6


def check_pr628(fleet: dict) -> dict[str, float]:
    """`base` must reproduce PR #628's own committed reports (same deck, other fleet jobs).

    Returns the signed difference per leg in uW; refuses beyond PR628_AGREEMENT_UW.
    """
    out: dict[str, float] = {}
    for tag, temp in TEMPS:
        name = f"ts20u-{tag}-1.98V"
        rep = read_json(PR628_REPORTS / name / "report.json")
        if rep.get("environment", {}).get("netlist_sha256") != gen.PR628_NETLIST_SHA256:
            raise EvidenceError(f"PR #628 {name}: not the deck this study calls `base`")
        m = corner_measurements(rep, f"PR #628 {name}", "ff", temp, dict.fromkeys(gen.SUPPLY_RAILS, VDD))
        for p in ("x", "s"):
            delta = fleet["base"][tag]["legs"][p]["total_uw"] - leg_total_uw(m, p)
            if abs(delta) > PR628_AGREEMENT_UW:
                raise EvidenceError(f"{name} [{p}]: study base differs from PR #628's report by "
                                    f"{delta:+.6f} uW")
            # quantized: two sum() orders of the same cards differ by ~1e-13 uW, and
            # replay_equal reads 0.0 versus any non-zero float as a difference (DR-0020).
            # "+ 0.0" turns a rounded -0.0 into 0.0.
            out[f"{tag}-{p}_uw"] = round(delta, 9) + 0.0
    return out


def sampler_output_aliases(wiring: dict) -> dict[str, dict]:
    """Compare the six descriptor aliases with their contemporaneous LVS correspondence."""
    if wiring["lvs_status"] != "match":
        raise EvidenceError("the fleet wiring snapshot has no matching LVS record")
    ref = {e["layout"].lower(): e["reference"].lower() for e in wiring["net_correspondence"]}
    al = wiring["net_aliases"]
    out: dict[str, dict] = {}
    for key, value in al.items():
        if value in OUTPUT_PORTS:
            r = ref.get(key.lower())
            out[value] = {"lvs_reference": r, "agrees": r == value}
    if set(out) != set(OUTPUT_PORTS) or any(v["lvs_reference"] is None for v in out.values()):
        raise EvidenceError("pex.json does not alias all six sampler outputs to nets lvs.json names")
    return out


def digital_leakage_125c_uw() -> dict[str, float]:
    """DR-0018's digital standby figures at ff / 125 C / 1.98 V, from the cited record."""
    mt = _DIGITAL_RE.search(IDLE_LEAKAGE_RECORD.read_text())
    if not mt:
        raise EvidenceError(f"no digital-contribution sentence in {IDLE_LEAKAGE_RECORD.name}")
    return {"liberty_100c_view_uw": float(mt.group(1)), "extrapolated_125c_uw": float(mt.group(2))}


# ------------------------------------------------------------------ derived
def group_uw(m: dict[str, float]) -> dict[str, float]:
    g = {name: -sum(m[f"i_{r}_act"] for r in rails) * VDD * 1e6 for name, rails in GROUPS}
    g["shared"] = sum(g[k] for k in ("buffers", "xor12", "xor3", "samplers"))
    g["total"] = g["rings"] + g["shared"]
    return g


def verdict(total_uw: float) -> str:
    return "PASS" if total_uw < TARGET_UW else "FAIL"


def ring1_ns(m: dict[str, float]) -> float:
    return (m["r1b"] - m["r1a"]) * 1e9 / 10


def fastest_ns(m: dict[str, float]) -> float:
    return min((m[f"r{i}b"] - m[f"r{i}a"]) * 1e9 / 10 for i in (1, 2, 3, 4))


def n_max_combine(t0_s: float, w90_s: float) -> float:
    return t0_s / (2 * w90_s)


def w90_of(sw: dict[str, float]) -> float:
    w = ram.interpolate_w90(sw)
    if w is None:
        raise EvidenceError("w_90 never crosses 0.90 in the swept set")
    return w * 1e-12


def build(*, probes_only: bool = False) -> tuple[dict, str]:
    """Reduce every committed input; `probes_only` prints the sections that need no fleet
    report and marks the rest pending (no record may be minted that way)."""
    op = read_json(OPERATING_POINT_RECORD)
    q_required = op["entropy"]["q_required"]
    q_array = op["chosen"]["q_array_chosen"]
    t_s_min = op["chosen"]["t_s_min_s"]

    probes = {(c, x, tag): load_probe(f"split-{c}-{x}-{tag}-1.98V", "ff", temp, VDD)
              for c, x in PROBE_VARIANTS for tag, temp in TEMPS}
    split = {k: group_uw(v) for k, v in probes.items()}
    ent = {(c, x): load_probe(f"entropycorner-{c}-{x}-m40C-1.62V", "ss", -40.0, 1.62)
           for c, x in (("base", "std"), ("gate", "std"), ("base", "min"), ("gate", "min"))}
    w90 = {(x, f"{vdd}V"): load_w90(f"w90-{x}-m40C-{vdd}V", process, vdd)
           for x in ("std", "min") for process, vdd in (("ff", VDD), ("ss", 1.62))}
    w90_s = {k: w90_of(v) for k, v in w90.items()}
    if abs(w90_s[("std", "1.98V")] - COMMITTED_W90_FF_S) / COMMITTED_W90_FF_S > W90_CONTROL_TOL:
        raise EvidenceError(f"committed-gate w_90 control {w90_s[('std', '1.98V')] * 1e12:.2f} ps "
                            f"is outside {W90_CONTROL_TOL:.0%} of the committed 121.99 ps")

    # ---- entropy-binding recheck (ss / -40 C / 1.62 V). DR-0003 sizes on one loaded
    # period (the wstv = 0.42 ring), so ring 1 carries the scaling; all four rings
    # are read to show the resized gate moves them together.
    t0_base = ring1_ns(ent[("base", "std")])
    base_periods = ring_periods_ns(ent[("base", "std")])
    margin = {key: entropy_margin(t0_base, ring1_ns(ent[key]), q_array, q_required, t_s_min)
              for key in ent}
    for key, v in ent.items():
        margin[key]["t0_all_rings_ns"] = ring_periods_ns(v)
        margin[key]["t0_shift_all_rings_pct"] = [
            (a / b - 1) * 100 for a, b in zip(ring_periods_ns(v), base_periods)]
        margin[key]["dr0003_t0_loaded_ns"] = op["entropy"]["t0_loaded_s"] * 1e9

    # ---- combining bound per XOR variant (ff / -40 C / 1.98 V)
    comb = {}
    for x in ("std", "min"):
        m = probes[("base", x, "m40C")]
        w = w90_s[(x, "1.98V")]
        comb[x] = {"w90_ps": w * 1e12, "tpd_ps": w90[(x, "1.98V")]["tpd_lh_s"] * 1e12,
                   "n_max_ring1": n_max_combine(ring1_ns(m) * 1e-9, w),
                   "n_max_fastest": n_max_combine(fastest_ns(m) * 1e-9, w)}

    # ---- candidates (projected, schematic)
    def save(a: tuple[str, str], b: tuple[str, str], tag: str) -> dict:
        ga, gb = split[(*a, tag)], split[(*b, tag)]
        return {"total_uw": ga["total"] - gb["total"],
                **{f"{k}_uw": ga[k] - gb[k] for k, _ in GROUPS},
                "pct": (ga["total"] - gb["total"]) / ga["total"] * 100}

    q_margin_ratio = q_array / q_required
    duty_floor = 1 / q_margin_ratio            # T_on / T_s that keeps Q_array = M*Q_H0
    t0_growth = q_margin_ratio ** (1 / 3) - 1  # ring-1 period growth that spends the margin
    cand = {
        "G": {tag: save(("base", "std"), ("gate", "std"), tag) for tag, _ in TEMPS},
        "X": {tag: save(("base", "std"), ("base", "min"), tag) for tag, _ in TEMPS},
        "GX": {tag: save(("base", "std"), ("gate", "min"), tag) for tag, _ in TEMPS},
    }
    refuted = {
        "duty_floor": duty_floor, "t0_growth_max_pct": t0_growth * 100,
        "ring_gate_max_save_uw": {tag: (1 - duty_floor) * split[("base", "std", tag)]["total"]
                                  for tag, _ in TEMPS},
        "bias_fixed_sigma_max_save_uw": {tag: t0_growth * split[("base", "std", tag)]["rings"]
                                         for tag, _ in TEMPS},
        "bias_proportional_sigma_max_save_uw": {tag: (1 - duty_floor) * split[("base", "std", tag)]["total"]
                                                for tag, _ in TEMPS},
    }

    fleet = None if probes_only else {v: {tag: load_ts20u(v, tag) for tag, _ in TEMPS}
                                      for v in TS20U_VARIANTS}
    pr628 = aliases = digital = None
    if fleet is not None:
        wiring = read_json(FLEET_WIRING)
        if sha256_json(wiring) != FLEET_WIRING_SHA256:
            raise EvidenceError("fleet wiring snapshot differs from the original six jobs")
        check_matched(fleet, wiring)
        pr628 = check_pr628(fleet)
        aliases = sampler_output_aliases(wiring)
        digital = digital_leakage_125c_uw()

    summary = {
        "record_id": None, "slug": "sampler-core-sizing-study", "claim": CLAIM,
        "level": "transistor (derived: pre-layout probes, extracted Ts = 20 us fleet reports, "
                 "one labelled PEX-annotated projection)",
        "analysis": "sim/sampler-core-sizing-study/analysis/study.py",
        "supersedes": ORIGINAL_RECORD,
        "baseline_raw_bits": baseline_raw_bits(),
        "gated_jitter_and_entropy": "open",
        "capture_at_20_32us": "unverified",
        "entropy_probe_window": {
            f"{c}-{x}": {"rise3_s": v["r1a"], "rise13_s": v["r1b"],
                         "snap4_ring_bit4_v": v["snap4_ring_bit4"]}
            for (c, x), v in ent.items()
        },
        "target_uw": TARGET_UW, "vdd_v": VDD,
        "dr0003_inputs": {"operating_point_record": OPERATING_POINT_RECORD.name,
                          "q_required": q_required, "q_array_chosen": q_array,
                          "t_s_min_s": t_s_min, "margin_ratio": q_margin_ratio,
                          "t0_loaded_s": op["entropy"]["t0_loaded_s"]},
        "probes": {
            f"split-{c}-{x}-{tag}": {
                "netlist_sha256": read_json(
                    CORNERS / f"split-{c}-{x}-{tag}-1.98V" / "plan.json")["netlist_sha256"],
                **split[(c, x, tag)]}
            for c, x in PROBE_VARIANTS for tag, _ in TEMPS},
        "probes_entropy_corner": {f"entropycorner-{c}-{x}-m40C-1.62V": {"t0_ring1_ns": ring1_ns(v)}
                                  for (c, x), v in ent.items()},
        "probes_w90_swings": {f"w90-{x}-m40C-{tag}": dict(w90[(x, tag)])
                              for x in ("std", "min") for tag in ("1.98V", "1.62V")},
        "candidates_projected_schematic_uw": cand,
        "combining_bound": comb,
        "entropy_corner": {f"{c}-{x}": v for (c, x), v in margin.items()},
        "refuted_by_dr0003": refuted,
    }
    if fleet is not None:
        summary["pr628_agreement_uw"] = pr628
        summary["pex_wiring"] = {k: wiring[k] for k in
                                 ("source_commit", "pex_lib_sha256", "descriptor_sha256", "lvs_sha256")}
        summary["sampler_output_aliases"] = aliases
        summary["digital_leakage_125c_uw"] = digital
        summary["ts20u"] = {
            v: {tag: {k: r[k] for k in ("name", "job_id", "runner_klt_version", "engine_version",
                                        "models_lib_sha256", "netlist_sha256", "pdk_version",
                                        "elapsed_s", "report_status", "job_outcome", "failed_limits",
                                        "snap_valid_status")}
                      | {"legs": r["legs"]} for tag, r in d.items()}
            for v, d in fleet.items()}
    return summary, render(summary, fleet, probes, split, ent, w90_s)


def ring_periods_ns(m: dict[str, float]) -> list[float]:
    """All four loaded-ring periods of a probe, the control deck's own estimator."""
    return [(m[f"r{i}b"] - m[f"r{i}a"]) * 1e9 / 10 for i in (1, 2, 3, 4)]


def entropy_margin(t0_base_ns: float, t0_ns: float, q_array: float, q_required: float,
                   t_s_min_s: float) -> dict:
    """DR-0003's Q_array rescaled by the ring-1 period ratio at the entropy corner.

    Q_ring = sigma_1^2 T_s / T_0^3 and sigma_1 belongs to the starved stages this
    study never touches, so Q scales with (T_0_base / T_0)^3. A faster ring
    (smaller T_0) raises Q and lowers the smallest T_s at which N = 4 clears.
    """
    ratio = (t0_base_ns / t0_ns) ** 3
    return {"t0_ns": t0_ns, "t0_shift_pct": (t0_ns / t0_base_ns - 1) * 100,
            "q_array": q_array * ratio, "q_ratio": q_array * ratio / q_required,
            "t_s_min_us": t_s_min_s / ratio * 1e6}


def check_matched(fleet: dict, wiring: dict) -> None:
    """A delta is only computed across identical runner / engine / model library /
    PEX library, and the baseline must be PR #628's deck."""
    ref = fleet["base"]["m40C"]
    for v in TS20U_VARIANTS:
        for tag, _ in TEMPS:
            r = fleet[v][tag]
            for k in ("runner_klt_version", "engine_version", "models_lib_sha256", "pdk_version"):
                if r[k] != ref[k]:
                    raise EvidenceError(f"{r['name']}: {k} {r[k]!r} != baseline {ref[k]!r}")
            if (r["plan"]["pex_lib"]["sha256"] != wiring["pex_lib_sha256"]
                    or r["netlist_sha256"] != wiring["deck_sha256"][v]):
                raise EvidenceError(f"{r['name']}: no matching PEX wiring evidence for this library and deck")
    if ref["netlist_sha256"] != gen.PR628_NETLIST_SHA256:
        raise EvidenceError("baseline deck is not PR #628's (sha256 mismatch)")


def render(S: dict, fleet: dict, probes, split, ent, w90_s) -> str:
    L: list[str] = []
    a = L.append
    op = S["dr0003_inputs"]
    a("# sampler_core sizing study (issue #921) -- generated by analysis/study.py")
    a("")
    a(f"Whole-block active-power target: **< {S['target_uw']:.0f} uW**. Failing corners: ff / "
      f"{S['vdd_v']:g} V at -40 C and +125 C. Ts = 20 us. Everything below is simulation-derived "
      f"and provisional until silicon.")
    a("")
    a("## 0. Levels of evidence")
    a("")
    a("| label | meaning |")
    a("|---|---|")
    a("| projected (schematic) | pre-layout probe on this host, Ts = 100 ns scale model |")
    a("| measured (extracted) | the committed `sampler_core_pex` library on the batch fleet at Ts = 20 us |")
    a("| projected (PEX-annotated) | extracted leg with 24 XOR main-structure device cards halved and every "
      "wire R/C kept; NOT an extraction |")
    a("")
    a("## 1. Where the ff / 1.98 V power goes (projected, schematic; instrumented rail split)")
    a("")
    a("The design's one shared `vdd` pin, split into its consumers. uW = rail current x 1.98 V "
      "over W_ACT (four complete 100 ns clk periods at the control's 49.8 % duty).")
    a("")
    a("| T | variant | rings | buffers | xor1+2 | xor3 | samplers | shared VDD | total |")
    a("|---|---|---:|---:|---:|---:|---:|---:|---:|")
    for tag, t in TEMPS:
        for c, x in PROBE_VARIANTS:
            g = split[(c, x, tag)]
            a(f"| {t:+g} C | clk={c} xor={x} | {g['rings']:.1f} | {g['buffers']:.1f} | {g['xor12']:.1f} | "
              f"{g['xor3']:.1f} | {g['samplers']:.1f} | {g['shared']:.1f} | {g['total']:.1f} |")
    a("")
    a("## 2. Candidate ranking (projected saving, schematic, against cost in jitter and entropy)")
    a("")
    a("| candidate | mechanism | geometry | saving at -40 C | saving at +125 C | entropy / bandwidth cost | verdict |")
    a("|---|---|---|---:|---:|---|---|")
    cd = S["candidates_projected_schematic_uw"]
    rf = S["refuted_by_dr0003"]
    cb = S["combining_bound"]
    a(f"| G | sampler clock gating: masters transparent {gen.GATE_LOW_S * 1e9:.0f} ns per 20 us "
      f"instead of 10.04 us; rising clock edges at the scheduled times | no analog devices; the 200 ns window needs a "
      f"one-shot per period that is not sized here "
      f"| {cd['G']['m40C']['total_uw']:.1f} uW | {cd['G']['125C']['total_uw']:.1f} uW "
      "| jitter and raw-bit entropy open. The four periods precede the first clock edge "
      "| finalist, power measured in section 4 |")
    a(f"| X | xor2 main structure halved to the minimum width (0.84/0.42 um) | yes: `layout/xor2/` "
      f"and every parent composition re-route | {cd['X']['m40C']['total_uw']:.1f} uW "
      f"| {cd['X']['125C']['total_uw']:.1f} uW | w_90 {cb['std']['w90_ps']:.1f} -> {cb['min']['w90_ps']:.1f} ps "
      f"at ff / -40 C / 1.98 V; N_max_combine {math.floor(cb['std']['n_max_ring1'])} -> "
      f"{math.floor(cb['min']['n_max_ring1'])} (ring 1) / {math.floor(cb['std']['n_max_fastest'])} -> "
      f"{math.floor(cb['min']['n_max_fastest'])} (fastest ring) against N = 4; ring-1 period at the "
      f"entropy corner {S['entropy_corner']['base-min']['t0_shift_pct']:+.3f} %; raw-bit entropy "
      f"result open | finalist, projected only: no resized layout exists |")
    a(f"| G+X | both | yes (X) | {cd['GX']['m40C']['total_uw']:.1f} uW | {cd['GX']['125C']['total_uw']:.1f} uW "
      "| same bandwidth projection as X. Gated jitter and raw-bit entropy open | projected (PEX-annotated) in section 4 |")
    a(f"| R2 | ring enable gating between samples | none | <= {rf['ring_gate_max_save_uw']['m40C']:.1f} uW "
      f"| <= {rf['ring_gate_max_save_uw']['125C']:.1f} uW | Q is linear in the oscillation time: "
      f"`en` resets the ring to a defined state, so T_on >= {op['t_s_min_s'] * 1e6:.2f} us of every "
      f"20 us just to keep Q_array at the requirement; the saving shown is that floor's ceiling, "
      f"before restart energy, and it costs the entire DR-0003 margin | refuted |")
    a(f"| R1 | starve bias (wstv) down | yes | <= {rf['bias_fixed_sigma_max_save_uw']['m40C']:.1f} uW "
      f"(sigma_1 fixed) / <= {rf['bias_proportional_sigma_max_save_uw']['m40C']:.1f} uW "
      f"(sigma_1 proportional) | <= {rf['bias_fixed_sigma_max_save_uw']['125C']:.1f} / "
      f"{rf['bias_proportional_sigma_max_save_uw']['125C']:.1f} uW | a slower ring spends the margin as "
      f"1/T_0^3: ring-1 period at ss / -40 C / 1.62 V may grow at most {rf['t0_growth_max_pct']:.2f} % "
      f"({(1 - rf['duty_floor']) * 100:.2f} % in wstv under the proportional scaling) | refuted |")
    a("")
    a("The ring rails (173 uW) are pinned by the entropy corner, not by power: every bias or "
      "gating lever that slows or shortens the ring is bounded by the 3.6 % DR-0003 margin. "
      "The periphery is where the excess is: the XOR tree and the buffers are "
      f"{(split[('base', 'std', 'm40C')]['xor12'] + split[('base', 'std', 'm40C')]['xor3']) / split[('base', 'std', 'm40C')]['total'] * 100:.0f} % "
      f"and {split[('base', 'std', 'm40C')]['buffers'] / split[('base', 'std', 'm40C')]['total'] * 100:.0f} % "
      "of the core at -40 C.")
    a("")
    a("### Candidate G's saving, by consumer (projected, schematic)")
    a("")
    a("| T | rings | buffers | xor1+2 | xor3 | samplers | total |")
    a("|---|---:|---:|---:|---:|---:|---:|")
    for tag, t in TEMPS:
        g = cd["G"][tag]
        a(f"| {t:+g} C | {g['rings_uw']:+.1f} | {g['buffers_uw']:+.1f} | {g['xor12_uw']:+.1f} | "
          f"{g['xor3_uw']:+.1f} | {g['samplers_uw']:+.1f} | {g['total_uw']:+.1f} ({g['pct']:.1f} %) |")
    a("")
    a("The samplers are only part of it: with the masters opaque, each `d` pin stops loading its "
      "ring tap through the transmission gate, so the buffers and the root gate shed load too.")
    a("")
    a("## 3. Combining bandwidth of the resized gate (projected, schematic)")
    a("")
    a("| xor2 | w_90 at ff / -40 C / 1.98 V | t_pd | N_max_combine, ring 1 | N_max_combine, fastest ring |")
    a("|---|---:|---:|---:|---:|")
    for x in ("std", "min"):
        c = cb[x]
        a(f"| {x} | {c['w90_ps']:.1f} ps | {c['tpd_ps']:.1f} ps | {c['n_max_ring1']:.2f} | "
          f"{c['n_max_fastest']:.2f} |")
    a("")
    a(f"Control: the committed gate reads {cb['std']['w90_ps']:.1f} ps against the committed "
      f"{COMMITTED_W90_FF_S * 1e12:.2f} ps (`sim/xor-combining-bandwidth/`). N = 4 clears both variants.")
    a("")
    a("## 4. Finalists at Ts = 20 us on the batch fleet (ff / 1.98 V)")
    a("")
    if fleet is None:
        a("**Pending**: the six Ts = 20 us fleet reports are not collected yet "
          "(run submit-ts20u.py collect).")
        a("")
        return "\n".join(L) + "\n" + render_tail(S, None)
    a("Per leg: ring rails and shared VDD from the `.meas AVG` rail cards over W_ACT = 20.32-40.32 us "
      "(one complete clk period), uW = current x 1.98 V. Verdict: strict < 500 uW on the unrounded "
      "core-only total. A core-only PASS is necessary, not sufficient: the target is whole-block, and "
      "the digital share is #308's.")
    a("")
    a("| T | variant | level | leg | ring rails | shared VDD | whole core | headroom | core-only verdict | "
      "raw_valid at 35.3 us (V) |")
    a("|---|---|---|---|---:|---:|---:|---:|---|---:|")
    for tag, t in TEMPS:
        for v in TS20U_VARIANTS:
            r = fleet[v][tag]
            level = r["plan"]["level"].split(" (")[0]
            for p, legname in (("x", "extracted"), ("s", "schematic")):
                g = r["legs"][p]
                a(f"| {t:+g} C | {v} | {level} | {legname} | {g['rings_uw']:.1f} | {g['block_uw']:.1f} | "
                  f"{g['total_uw']:.1f} | {TARGET_UW - g['total_uw']:+.1f} | {verdict(g['total_uw'])} | "
                  f"{g['snap_valid_v']:.4f} |")
    a("")
    a("### Measured saving against the matched baseline (same fleet, runner, engine, models, PDK)")
    a("")
    a("| T | candidate | level | leg | baseline | candidate | saving | candidate verdict |")
    a("|---|---|---|---|---:|---:|---:|---|")
    for tag, t in TEMPS:
        for v in ("gate", "gatex"):
            level = fleet[v][tag]["plan"]["level"].split(" (")[0]
            for p, legname in (("x", "extracted"), ("s", "schematic")):
                b = fleet["base"][tag]["legs"][p]["total_uw"]
                c = fleet[v][tag]["legs"][p]["total_uw"]
                a(f"| {t:+g} C | {v} | {level} | {legname} | {b:.1f} | {c:.1f} | {b - c:+.1f} "
                  f"({(b - c) / b * 100:.1f} %) | {verdict(c)} |")
    a("")
    a("### What each finalist establishes (extracted leg)")
    a("")
    a("| candidate | level | -40 C | +125 C | meets < 500 uW core-only at both? |")
    a("|---|---|---:|---:|---|")
    rows = {v: {tag: fleet[v][tag]["legs"]["x"]["total_uw"] for tag, _ in TEMPS} for v in ("gate", "gatex")}
    for v, label in (("gate", "G"), ("gatex", "G+X")):
        level = fleet[v]["m40C"]["plan"]["level"].split(" (")[0]
        over = [TARGET_UW - rows[v][tag] for tag, _ in TEMPS]
        if all(o < 0 for o in over):
            verdict_txt = (f"no: {-over[0]:.1f} / {-over[1]:.1f} uW over the bound")
        else:
            verdict_txt = f"projected only: {over[0]:.1f} / {over[1]:.1f} uW left for every other load"
        a(f"| {label} | {level} | {rows[v]['m40C']:.1f} uW ({verdict(rows[v]['m40C'])}) | "
          f"{rows[v]['125C']:.1f} uW ({verdict(rows[v]['125C'])}) | {verdict_txt} |")
    a("")
    a("Candidate G's saving is a measurement of the extracted circuit. Candidate X has no layout: the "
      "`gatex` extracted leg is the committed library with 24 device cards halved and every wire kept, "
      "so its saving is a projection and its extraction is not evidence about a real cell.")
    a("")
    a("### Budget left for the other loads")
    a("")
    dig = S["digital_leakage_125c_uw"]
    hot = TARGET_UW - rows["gatex"]["125C"]
    for tag, t in TEMPS:
        a(f"- {t:+g} C: G is {rows['gate'][tag] - TARGET_UW:.1f} uW over the 500 uW bound on the "
          f"extracted core alone; G+X (projected) leaves {TARGET_UW - rows['gatex'][tag]:.1f} uW of "
          f"the whole-block bound for the digital section and every other load.")
    a("")
    a(f"No digital switching power is measured (#308). For scale only, not as a measurement of the "
      f"whole block: on DR-0018's two-word standby survey the digital section's leakage alone at "
      f"ff / +125 C / 1.98 V is {dig['liberty_100c_view_uw']:.2f} uW on the hottest available Liberty "
      f"view (a lower bound) and {dig['extrapolated_125c_uw']:.2f} uW extrapolated to 125 C "
      f"(`{IDLE_LEAKAGE_RECORD.parent.name}/{IDLE_LEAKAGE_RECORD.name}`; pre-layout). Either figure "
      f"exceeds the {hot:.1f} uW G+X projects to leave at +125 C, before any switching.")
    a("")
    a("### Sampler bank inside the gated window (shared-VDD current)")
    a("")
    a("| T | variant | leg | 200 ns before the window | the 200 ns window | window's share of the period |")
    a("|---|---|---|---:|---:|---:|")
    for tag, t in TEMPS:
        for v in ("gate", "gatex"):
            for p, legname in (("x", "extracted"), ("s", "schematic")):
                g = fleet[v][tag]["legs"][p]
                share = (g["gate_window_uw"] - g["pregate_uw"]) * gen.GATE_LOW_S / gen.TS_S
                a(f"| {t:+g} C | {v} | {legname} | {g['pregate_uw']:.1f} uW | {g['gate_window_uw']:.1f} uW | "
                  f"{share:+.2f} uW |")
    a("")
    a("### Every sampler output at the snapshot (V, at 35.3 us)")
    a("")
    a("All three variants schedule a rising clock edge at 20.32 us. The schematic valid sampler's "
      "`d` pin is tied to VDD.")
    a("")
    a("| T | variant | leg | raw_bit | raw_valid | ring_bit1 | ring_bit2 | ring_bit3 | ring_bit4 |")
    a("|---|---|---|---:|---:|---:|---:|---:|---:|")
    for tag, t in TEMPS:
        for v in TS20U_VARIANTS:
            for p, legname in (("x", "extracted"), ("s", "schematic")):
                s = fleet[v][tag]["legs"][p]["snap_v"]
                a(f"| {t:+g} C | {v} | {legname} | " + " | ".join(f"{s[o]:.4f}" for o in SNAP_OUTS) + " |")
    a("")
    a("### Sample validity")
    a("")
    hi = RAW_VALID_MIN_V
    sch = [(v, tag) for v in TS20U_VARIANTS for tag, _ in TEMPS
           if fleet[v][tag]["legs"]["s"]["snap_valid_v"] < hi]
    if sch:
        a(f"On the schematic leg `raw_valid` reads below {hi:.2f} V at the snapshot in "
          f"{len(sch)} of {len(TS20U_VARIANTS) * 2} decks ({', '.join(f'{v} {tag}' for v, tag in sch)}).")
    else:
        a(f"On the schematic leg `raw_valid` reads high at 35.3 us in all "
          f"{len(TS20U_VARIANTS) * len(TEMPS)} decks.")
    a("Reset releases at 0.30 us. Either the 0.32 us or the 20.32 us rising edge could set the "
      "valid output high. The snapshot leaves capture at the expected 20.32 us edge unverified.")
    a("")
    ext = [(v, tag) for v in TS20U_VARIANTS for tag, _ in TEMPS
           if fleet[v][tag]["legs"]["x"]["snap_valid_v"] < hi]
    al = S["sampler_output_aliases"]
    bad = {p: e for p, e in al.items() if not e["agrees"]}
    x_r1_high = all(fleet[v][tag]["legs"]["x"]["snap_v"]["bit1"] >= hi
                    for v in TS20U_VARIANTS for tag, _ in TEMPS)
    if not bad:
        a(f"On the extracted leg it reads VDD in {len(TS20U_VARIANTS) * 2 - len(ext)} of "
          f"{len(TS20U_VARIANTS) * 2} decks, and the committed PEX library wires the six sampler "
          f"outputs as the design does (every `pex.json` output alias agrees with `lvs.json`).")
    else:
        a(f"On the extracted leg it reads logic LOW in {len(ext)} of {len(TS20U_VARIANTS) * 2} decks "
          f"({', '.join(f'{v} {tag}' for v, tag in ext)}). **None of the extracted-leg readings is a "
          f"sample-validity result.** For the fleet library `{S['pex_wiring']['pex_lib_sha256'][:16]}`, "
          f"the descriptor at `{S['pex_wiring']['source_commit'][:12]}` keys {len(bad)} of its six "
          f"sampler-output aliases to nets the matching LVS record assigns to other ports (see "
          f"`analysis/fleet-wiring.json` for the source hashes and correspondence).")
        a("")
        a("| port, as the extracted library wires it | carries the sampler whose designed output is | "
          "designed source of that sampler |")
        a("|---|---|---|")
        for p in OUTPUT_PORTS:
            if p in bad:
                a(f"| `{p}` | `{bad[p]['lvs_reference']}` | {DESIGN_SOURCE[bad[p]['lvs_reference']]} |")
        a("")
        a("Every netlist renamed with that descriptor, the fleet's "
          "`sampler_core_pex.spice` included, therefore wires those ports to "
          "different samplers than `design/sampler_core.spice` does. The graded `raw_valid` card on "
          "the extracted leg samples a combining node, which is why it reads high or low from deck "
          "to deck" + (", and `ring_bit1` reads VDD in every extracted deck above"
                        if x_r1_high else "") + ". The readings are "
          "reported as recorded. Sample validity on the extracted circuit is unverified for every "
          "variant in these jobs, including the baseline (#865). Rail currents "
          "do not depend on which port a sampler drives, so the power tables are unaffected.")
    a("")
    a("### Provenance")
    a("")
    a("| variant | T | job | how it ended | graded cards that missed their limit | elapsed |")
    a("|---|---|---|---|---|---:|")
    for tag, t in TEMPS:
        for v in TS20U_VARIANTS:
            r = fleet[v][tag]
            a(f"| {v} | {t:+g} C | `{r['job_id']}` | {r['job_outcome']} | "
              f"{', '.join(r['failed_limits']) or 'none'} | {r['elapsed_s']} s |")
    a("")
    agree = max(abs(x) for x in S["pr628_agreement_uw"].values())
    agree_txt = "identically" if agree == 0.0 else f"to within {agree:.1e} uW"
    a(f"All six jobs: runner klt {fleet['base']['m40C']['runner_klt_version']}, ngspice "
      f"{fleet['base']['m40C']['engine_version']}, model library sha256 "
      f"`{fleet['base']['m40C']['models_lib_sha256'][:16]}...`, open_pdks "
      f"`{fleet['base']['m40C']['pdk_version'].split()[-1]}`. The `base` deck is PR #628's, byte for "
      f"byte (sha256 `{gen.PR628_NETLIST_SHA256[:16]}...`), and reproduces PR #628's own committed "
      f"reports on other fleet jobs {agree_txt} on all four legs.")
    a("")
    return "\n".join(L) + "\n" + render_tail(S, fleet)


def render_tail(S: dict, fleet: dict | None) -> str:
    """Sections 5-7: the entropy-binding recheck, the raw-bit entropy status and the result."""
    L: list[str] = []
    a = L.append
    op = S["dr0003_inputs"]
    ec = S["entropy_corner"]
    a("## 5. Entropy-binding recheck (ss / -40 C / 1.62 V, projected schematic)")
    a("")
    a("DR-0003 sizes the array on one loaded ring period, the `wstv` = 0.42 ring's "
      f"({op['t0_loaded_s'] * 1e9:.4f} ns in `{OPERATING_POINT_RECORD.parent.parent.name}/`), with "
      "Q_ring = sigma_1^2 T_s / T_0^3 and sigma_1 a property of the starved stages no candidate here "
      "touches. Each deck's ring-1 period therefore rescales DR-0003's Q_array by the cube of its "
      "ratio to the control's. The probes read 5.4122 ns against DR-0003's 5.4686 ns: a different "
      "deck (the assembled core, not the array testbench), so only ratios between candidates are "
      "used. The table projects Q from the period measured before the first clock edge. DR-0003: Q_array = "
      f"{op['q_array_chosen']:.4g} against the requirement {op['q_required']:.4g} "
      f"({op['margin_ratio']:.3f}x).")
    a("")
    a("| variant | ring-1 period | shift vs control | all four rings' shift | Q_array | x requirement | "
      "smallest T_s for N = 4 |")
    a("|---|---:|---:|---|---:|---:|---:|")
    for key in (("base", "std"), ("gate", "std"), ("base", "min"), ("gate", "min")):
        e = ec[f"{key[0]}-{key[1]}"]
        shifts = "/".join(f"{x:+.3f}" for x in e["t0_shift_all_rings_pct"])
        a(f"| clk={key[0]} xor={key[1]} | {e['t0_ns']:.4f} ns | {e['t0_shift_pct']:+.3f} % | {shifts} % | "
          f"{e['q_array']:.4g} | {e['q_ratio']:.3f}x | {e['t_s_min_us']:.2f} us |")
    a("")
    window = S["entropy_probe_window"]
    base, gate = window["base-std"], window["gate-std"]
    a(f"For G, ring 1 crosses at {gate['rise3_s'] * 1e9:.3f} and {gate['rise13_s'] * 1e9:.3f} ns "
      f"(rises 3 and 13). The first clock edge is at {pgen.CLK_T0_S * 1e9:.0f} ns. The equal "
      f"pre-clock periods for G and the control describe identical stimuli. After gating begins, "
      f"the fourth ring-bit-4 snapshot reads {base['snap4_ring_bit4_v']:.4f} V for the control "
      f"and {gate['snap4_ring_bit4_v']:.4f} V for G. This single snapshot cannot quantify jitter "
      f"or entropy. G's loaded-ring jitter and DR-0003 margin over active gated cycles remain open.")
    a("")
    a("With the halved XOR, the pre-clock periods increase by 0.06–0.07%. Under the same "
      "DR-0003 scaling, the projected margin falls from 3.6% to 3.3%.")
    a("")
    a("## 6. Raw-bit entropy at Ts = 20 us")
    a("")
    raw = S["baseline_raw_bits"]
    counts = sorted({row["samples"] for row in raw["corners"]})
    a(f"The baseline behavioural battery `{raw['battery_record']}` uses streams from "
      f"`{raw['volume_record']}` at {len(raw['corners'])} corners "
      f"({'/'.join(str(n) for n in counts)} samples per corner). Its minimum is "
      f"**{raw['min_entropy_bits']:.4f} bit/sample** against the 0.5 bit/sample design target. "
      f"This simulation-derived result applies to the unconditioned baseline model.")
    a("")
    a("The study collected **0** transistor-level raw-bit samples for any candidate at Ts = 20 us. "
      "G changes the duration of the load on each ring tap and X changes the combining gate. "
      "Raw-bit entropy on valid samples remains open for G, X and G+X.")
    a("")
    a("## 7. Result")
    a("")
    if fleet is None:
        a("**Pending**: the fleet section above.")
        a("")
        return "\n".join(L)
    x = {v: {tag: fleet[v][tag]["legs"]["x"]["total_uw"] for tag, _ in TEMPS} for v in TS20U_VARIANTS}
    g_saving = {tag: x["base"][tag] - x["gate"][tag] for tag, _ in TEMPS}
    g_over = {tag: x["gate"][tag] - TARGET_UW for tag, _ in TEMPS}
    gx_left = {tag: TARGET_UW - x["gatex"][tag] for tag, _ in TEMPS}
    al_bad = [p for p, e in S["sampler_output_aliases"].items() if not e["agrees"]]
    a("Neither outcome the issue names as done is reached.")
    a("")
    a(f"1. **No candidate is shown to meet the target.** Candidate G, the only finalist measured on "
      f"its own extracted circuit, saves {g_saving['m40C']:.1f} uW at -40 C and {g_saving['125C']:.1f} uW "
      f"at +125 C and leaves the extracted core {g_over['m40C']:.1f} and {g_over['125C']:.1f} uW over "
      f"500 uW, before the digital section draws anything. It adds no analog device in this deck; the "
      "one-shot that generates its window is not sized here. Gated jitter, sizing margin and "
      "raw-bit entropy remain open.")
    a(f"2. **The fit is a projection, and core-only.** G+X projects {gx_left['m40C']:.1f} / "
      f"{gx_left['125C']:.1f} uW of headroom at -40 / +125 C. X has no layout, its entropy result is "
      f"open, and the projected headroom at +125 C is below the digital section's standby leakage "
      f"alone on DR-0018's survey. Whole-block < 500 uW is not demonstrated at +125 C by any "
      f"candidate in this study.")
    if al_bad:
        a(f"3. **Sample validity on the extracted circuit is unverified** for every variant, the "
          f"baseline included: the fleet PEX library mis-wires {len(al_bad)} of the six sampler "
          f"outputs (#865). Every extracted-leg `raw_valid` reading in this record is reported as a "
          f"measurement of that library.")
    a("")
    a("What goes back to the operator, with its evidence: the measured saving and shortfall of G "
      "(section 4), the projected headroom of G+X and the layout increment X needs (section 2), and "
      "the digital leakage that competes for that headroom (section 4). The power tables do not "
      "depend on the PEX library's port names. Assessing capture at 20.32 us requires a timing-sensitive "
      "measurement on the schematic and a correctly wired extracted circuit (#865).")
    a("")
    return "\n".join(L)


#: what each designed sampler output samples (design/sampler_core.spice, `.subckt sampler_core`)
DESIGN_SOURCE = {"raw_bit": "the combining node `xo`", "raw_valid": "VDD (the `d` pin is tied)",
                 "ring_bit1": "the `ro1` tap", "ring_bit2": "the `ro2` tap",
                 "ring_bit3": "the `ro3` tap", "ring_bit4": "the `ro4` tap"}


def min_h(battery: dict) -> float:
    """Minimum min-H over the Ts = 20 us rows of the cited battery record."""
    rows = battery.get("ts20us_min_entropy")
    if not isinstance(rows, list) or not rows:
        raise EvidenceError("no ts20us_min_entropy rows in the cited battery record")
    vals = [r["h_min_bits"] for r in rows]
    if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in vals):
        raise EvidenceError("non-finite h_min_bits in the cited battery record")
    return float(min(vals))


def baseline_raw_bits() -> dict:
    """Join the behavioural battery to its Ts = 20 us streams before reporting sample counts."""
    battery = read_json(BATTERY_RECORD)
    volume = read_json(VOLUME_RECORD)
    if battery["source_record"] != volume["record_id"]:
        raise EvidenceError("raw-bit battery and volume record IDs disagree")
    minimum = min_h(battery)
    streams = [s for s in volume["streams"] if s["ts_name"] == "Ts20us"]

    def key(row):
        return row["corner"], row["temp_c"], row["vdd_v"], row["seed"]

    counts = {key(s): s["n"] for s in streams}
    rows = battery["ts20us_min_entropy"]
    if len(counts) != len(streams) or len(rows) != len(counts) or {key(r) for r in rows} != counts.keys():
        raise EvidenceError("raw-bit battery corners and seeds differ from the Ts = 20 us streams")
    if any(type(n) is not int or n <= 0 for n in counts.values()):
        raise EvidenceError("invalid Ts = 20 us sample count")
    return {"battery_record": battery["record_id"], "volume_record": volume["record_id"],
            "corners": [{k: row[k] for k in ("corner", "temp_c", "vdd_v", "seed")}
                        | {"samples": counts[key(row)]} for row in rows],
            "min_entropy_bits": minimum}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--emit-record", action="store_true",
                    help="mint the append-only reduction record under records/")
    ap.add_argument("--probes-only", action="store_true",
                    help="print without the fleet reports (the Ts = 20 us section is marked pending); "
                         "never mints a record")
    ap.add_argument("--check", type=Path, default=None,
                    help="replay a committed record: recompute, compare results and inputs, write nothing")
    ap.add_argument("--author", default="loom-builder@sky130-trng")
    args = ap.parse_args(argv)
    if args.probes_only and (args.emit_record or args.check):
        ap.error("--probes-only only prints")
    summary, body = build(probes_only=args.probes_only)
    if args.check:
        rec = read_json(args.check)
        mine = {k: v for k, v in summary.items() if k != "record_id"}
        theirs = {k: v for k, v in rec.items() if k not in (
            "record_id", "author", "timestamp_utc", "repo_sha", "repo_dirty", "repo_dirty_paths")}
        if rec.get("record_id") == ORIGINAL_RECORD:
            # The original JSON omitted section 6. Pin the reduction of its two
            # cited source records so historical numerical replay also detects drift.
            if sha256_json(mine.pop("baseline_raw_bits")) != ORIGINAL_RAW_BITS_SHA256:
                print("check FAIL: historical raw-bit evidence differs", file=sys.stderr)
                return 1
            for field in ("pex_wiring", "entropy_probe_window", "gated_jitter_and_entropy", "capture_at_20_32us"):
                del mine[field]
            mine["supersedes"] = "(none)"
        # replay_equal, not ==: builtin float sum() is compensated on CPython >= 3.12
        # (DR-0020, sim/bin/replay_equal.py)
        diffs = replay_diff(json.loads(json.dumps(theirs, default=str)), json.loads(json.dumps(mine, default=str)))
        if diffs:
            for d in diffs[:40]:
                print(f"check FAIL: {d}", file=sys.stderr)
            return 1
        if not replay_equal(theirs, mine):
            print("check FAIL: record differs", file=sys.stderr)
            return 1
        qualifier = " (historical numbers; interpretation superseded)" if rec.get("record_id") == ORIGINAL_RECORD else ""
        print(f"check ok: {args.check}{qualifier}")
        return 0
    if not args.emit_record:
        print(body)
        return 0
    now, sha, rid = new_record_id(REPO)
    # `summary` carries record_id = None from build(): the real id must come last
    summary = {**summary, "record_id": rid, "author": args.author,
               "timestamp_utc": now.isoformat(), "repo_sha": sha}
    header = [f"# {rid} -- sampler-core-sizing-study (issue #921 sizing-study reduction)", "",
              f"**Claim**: {CLAIM}", "",
              f"**Level**: {summary['level']}",
              "**Seed**: N/A (deterministic reduction over the cited klt sim reports)", "",
              "**Analysis**: `sim/sampler-core-sizing-study/analysis/study.py`", "",
              "## Replay", "",
              "- `python3 sim/sampler-core-sizing-study/analysis/study.py --check "
              f"sim/sampler-core-sizing-study/records/{rid}.json`", "",
              "---", ""]
    out = mint_record(RECORDS, REPO, rid, header, body, summary, author=args.author, now=now, sha=sha,
                      supersedes=summary["supersedes"])
    return 0 if out else 1


if __name__ == "__main__":
    raise SystemExit(main())
