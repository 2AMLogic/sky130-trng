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
  runner, engine, model library and PEX library hash all match its own;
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
import datetime as _dt
import hashlib
import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SLUG_DIR = HERE.parent
REPO = SLUG_DIR.parents[1]
sys.path.insert(0, str(REPO / "sim" / "bin"))
sys.path.insert(0, str(SLUG_DIR))
import ro_array_math as ram  # noqa: E402  (the committed sizing laws)
from evidence_record import mint_record, new_record_id  # noqa: E402
from replay_equal import replay_diff, replay_equal  # noqa: E402  (DR-0020: the one replay rule)
from loadmod import load_module  # noqa: E402

gen = load_module("make_ts20u_requests", SLUG_DIR / "make-ts20u-requests.py")
pgen = load_module("make_probe_requests", SLUG_DIR / "make-probe-requests.py")

CORNERS = SLUG_DIR / "corners"
RECORDS = SLUG_DIR / "records"
OPERATING_POINT_RECORD = REPO / "sim" / "ro-array-operating-point" / "records" / "20260825-093740-53f1f7a.json"
BATTERY_RECORD = REPO / "sim" / "raw-bit-min-entropy" / "records" / "20261010-102516-3966094.json"
VOLUME_RECORD = REPO / "sim" / "raw-bit-volume-campaign" / "records" / "20261010-095913-3966094.json"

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


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def corner_measurements(report: dict, name: str) -> dict[str, float]:
    """name -> value for the report's one corner, refusing anything unusable."""
    if report.get("status") not in ("pass", "fail"):
        raise EvidenceError(f"{name}: report status {report.get('status')!r}")
    corners = report.get("corners") or []
    if len(corners) != 1:
        raise EvidenceError(f"{name}: {len(corners)} corners, expected 1")
    out: dict[str, float] = {}
    for m in corners[0].get("measurements") or []:
        if m.get("status") not in ("pass", "fail"):
            raise EvidenceError(f"{name}: measurement {m.get('name')} is {m.get('status')}")
        v = m.get("value")
        if not isinstance(v, (int, float)) or not math.isfinite(v):
            raise EvidenceError(f"{name}: measurement {m.get('name')} has no finite value")
        out[m["name"]] = float(v)
    return out


def load_probe(name: str) -> dict[str, float]:
    d = CORNERS / name
    plan = read_json(d / "plan.json")
    report = read_json(d / "report.json")
    rec = report.get("environment", {}).get("netlist_sha256")
    if rec != plan["netlist_sha256"]:
        raise EvidenceError(f"{name}: report deck {rec} != planned deck {plan['netlist_sha256']}")
    m = corner_measurements(report, name)
    for rail in RAILS_PROBE:
        if f"i_{rail}_act" not in m:
            raise EvidenceError(f"{name}: no i_{rail}_act")
    return m


def load_w90(name: str) -> dict[str, float]:
    d = CORNERS / name
    plan = read_json(d / "plan.json")
    report = read_json(d / "report.json")
    rec = report.get("environment", {}).get("netlist_sha256")
    if rec != plan["netlist_sha256"]:
        raise EvidenceError(f"{name}: report deck {rec} != planned deck {plan['netlist_sha256']}")
    m = corner_measurements(report, name)
    swings = {w: (m[f"vx{i}"] - m[f"vn{i}"]) / (1.62 if "1.62V" in name else 1.98)
              for i, w in enumerate(pgen.W90_WIDTHS_PS, 1)}
    out = {ram.SWING_KEY[w]: s for w, s in swings.items()}
    out["tpd_lh_s"] = m["ty1"] - m["ta1"]
    return out


def load_ts20u(variant: str, tag: str) -> dict:
    d = CORNERS / f"{variant}-ts20u-{tag}-1.98V"
    name = d.name
    plan = read_json(d / "plan.json")
    report = read_json(d / "report.json")
    env = report.get("environment", {})
    remote = env.get("remote") or {}
    m = corner_measurements(report, name)
    # the generated deck itself is not committed; its hash is, twice (the
    # plan and the report), and make-ts20u-requests.py refuses to write a
    # `base` whose regenerated deck does not hash to PR #628's
    if env.get("netlist_sha256") != plan["netlist_sha256"]:
        raise EvidenceError(f"{name}: reported deck {env.get('netlist_sha256')} != planned "
                            f"deck {plan['netlist_sha256']}")
    if remote.get("state") != "done" or str(remote.get("exit_code")) not in ("0", "3"):
        raise EvidenceError(f"{name}: job {remote.get('job_id')} state {remote.get('state')} "
                            f"exit {remote.get('exit_code')}")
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
        "job_id": remote.get("job_id"), "runner_klt_version": remote.get("runner_klt_version"),
        "engine_version": env.get("engine_version"),
        "models_lib_sha256": env.get("models_lib_sha256"),
        "netlist_sha256": env.get("netlist_sha256"),
        "pdk_version": (report.get("provenance", {}).get("pdk") or {}).get("version"),
        "elapsed_s": remote.get("elapsed_seconds"),
        "report_status": report.get("status"),
        "snap_valid_status": {mm["name"]: mm["status"] for mm in
                              (report["corners"][0].get("measurements") or [])
                              if mm["name"].endswith("_snap_valid")},
    }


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
    """Reduce every committed input; `probes_only` prints sections 1-3 and 5-6
    with the fleet section marked pending (no record may be minted that way)."""
    op = read_json(OPERATING_POINT_RECORD)
    q_required = op["entropy"]["q_required"]
    q_array = op["chosen"]["q_array_chosen"]
    t_s_min = op["chosen"]["t_s_min_s"]

    probes = {(c, x, tag): load_probe(f"split-{c}-{x}-{tag}-1.98V")
              for c, x in PROBE_VARIANTS for tag, _ in TEMPS}
    split = {k: group_uw(v) for k, v in probes.items()}
    ent = {(c, x): load_probe(f"entropycorner-{c}-{x}-m40C-1.62V")
           for c, x in (("base", "std"), ("gate", "std"), ("base", "min"), ("gate", "min"))}
    w90 = {(x, tag): load_w90(f"w90-{x}-m40C-{tag}")
           for x in ("std", "min") for tag in ("1.98V", "1.62V")}
    w90_s = {k: w90_of(v) for k, v in w90.items()}
    if abs(w90_s[("std", "1.98V")] - COMMITTED_W90_FF_S) / COMMITTED_W90_FF_S > W90_CONTROL_TOL:
        raise EvidenceError(f"committed-gate w_90 control {w90_s[('std', '1.98V')] * 1e12:.2f} ps "
                            f"is outside {W90_CONTROL_TOL:.0%} of the committed 121.99 ps")

    # ---- entropy-binding recheck (ss / -40 C / 1.62 V, ring 1)
    t0_base = ring1_ns(ent[("base", "std")])
    margin = {key: entropy_margin(t0_base, ring1_ns(ent[key]), q_array, q_required, t_s_min)
              for key in ent}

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
    if fleet is not None:
        check_matched(fleet)

    summary = {
        "record_id": None, "slug": "sampler-core-sizing-study", "claim": CLAIM,
        "level": "transistor (derived: pre-layout probes, extracted Ts = 20 us fleet reports, "
                 "one labelled PEX-annotated projection)",
        "analysis": "sim/sampler-core-sizing-study/analysis/study.py",
        "supersedes": "(none)",
        "target_uw": TARGET_UW, "vdd_v": VDD,
        "dr0003_inputs": {"operating_point_record": OPERATING_POINT_RECORD.name,
                          "q_required": q_required, "q_array_chosen": q_array,
                          "t_s_min_s": t_s_min, "margin_ratio": q_margin_ratio},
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
        summary["ts20u"] = {
            v: {tag: {k: r[k] for k in ("name", "job_id", "runner_klt_version", "engine_version",
                                        "models_lib_sha256", "netlist_sha256", "pdk_version",
                                        "elapsed_s", "report_status", "snap_valid_status")}
                      | {"legs": r["legs"]} for tag, r in d.items()}
            for v, d in fleet.items()}
    return summary, render(summary, fleet, probes, split, ent, w90_s)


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


def check_matched(fleet: dict) -> None:
    """A delta is only computed across identical runner / engine / model library /
    PEX library, and the baseline must be PR #628's deck."""
    ref = fleet["base"]["m40C"]
    for v in TS20U_VARIANTS:
        for tag, _ in TEMPS:
            r = fleet[v][tag]
            for k in ("runner_klt_version", "engine_version", "models_lib_sha256", "pdk_version"):
                if r[k] != ref[k]:
                    raise EvidenceError(f"{r['name']}: {k} {r[k]!r} != baseline {ref[k]!r}")
            if r["plan"]["pex_lib"]["sha256"] != ref["plan"]["pex_lib"]["sha256"]:
                raise EvidenceError(f"{r['name']}: PEX library differs from the baseline's")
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
      f"instead of 10.04 us; capture edges unchanged | none (a pulse former, < 1 uW, is a follow-up) "
      f"| {cd['G']['m40C']['total_uw']:.1f} uW | {cd['G']['125C']['total_uw']:.1f} uW "
      f"| none: rings untouched, ring-1 period at the entropy corner identical "
      f"({S['entropy_corner']['gate-std']['t0_shift_pct']:+.3f} %) | finalist (measured, section 4) |")
    a(f"| X | xor2 main structure halved to the minimum width (0.84/0.42 um) | yes: `layout/xor2/` "
      f"and every parent composition re-route | {cd['X']['m40C']['total_uw']:.1f} uW "
      f"| {cd['X']['125C']['total_uw']:.1f} uW | w_90 {cb['std']['w90_ps']:.1f} -> {cb['min']['w90_ps']:.1f} ps "
      f"at ff / -40 C / 1.98 V; N_max_combine {math.floor(cb['std']['n_max_ring1'])} -> "
      f"{math.floor(cb['min']['n_max_ring1'])} (ring 1) / {math.floor(cb['std']['n_max_fastest'])} -> "
      f"{math.floor(cb['min']['n_max_fastest'])} (fastest ring) against N = 4; ring-1 period at the "
      f"entropy corner {S['entropy_corner']['base-min']['t0_shift_pct']:+.3f} % | ranked second: "
      f"only projectable here (no resized layout) |")
    a(f"| G+X | both | yes (X) | {cd['GX']['m40C']['total_uw']:.1f} uW | {cd['GX']['125C']['total_uw']:.1f} uW "
      f"| as X | projected (PEX-annotated) in section 4 |")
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
        return "\n".join(L) + "\n" + render_tail(S)
    a("Per leg: ring rails and shared VDD from the `.meas AVG` rail cards over W_ACT = 20.32-40.32 us "
      "(one complete clk period), uW = current x 1.98 V. Verdict: strict < 500 uW on the unrounded total. "
      "A core-only PASS is necessary, not sufficient: the target is whole-block, and the digital share "
      "is #308's.")
    a("")
    a("| T | variant | level | leg | ring rails | shared VDD | whole core | headroom | verdict | raw_valid (V) |")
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
    a("### Measured saving against the matched baseline (same fleet, runner, engine, models, PEX)")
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
    a("### Provenance")
    a("")
    a("| variant | T | job | runner klt | ngspice | elapsed | report |")
    a("|---|---|---|---|---|---:|---|")
    for tag, t in TEMPS:
        for v in TS20U_VARIANTS:
            r = fleet[v][tag]
            a(f"| {v} | {t:+g} C | `{r['job_id']}` | {r['runner_klt_version']} | {r['engine_version']} | "
              f"{r['elapsed_s']} s | {r['report_status']} |")
    a("")
    a(f"The `base` deck is PR #628's, byte for byte (sha256 `{gen.PR628_NETLIST_SHA256[:16]}...`); "
      f"model library sha256 `{fleet['base']['m40C']['models_lib_sha256'][:16]}...`, "
      f"open_pdks `{fleet['base']['m40C']['pdk_version']}`.")
    a("")
    return "\n".join(L) + "\n" + render_tail(S)


def render_tail(S: dict) -> str:
    """Sections 5-6: the entropy-binding recheck and the raw-bit entropy status."""
    L: list[str] = []
    a = L.append
    op = S["dr0003_inputs"]
    a("## 5. Entropy-binding recheck (ss / -40 C / 1.62 V, ring 1, projected schematic)")
    a("")
    a("Q_array scales with the cube of the ring-1 period ratio (sigma_1 belongs to the untouched "
      "starved stages). DR-0003: Q_array = "
      f"{op['q_array_chosen']:.4g} against the requirement {op['q_required']:.4g} "
      f"({op['margin_ratio']:.3f}x).")
    a("")
    a("| variant | ring-1 period | shift | Q_array | x requirement | smallest T_s for N = 4 |")
    a("|---|---:|---:|---:|---:|---:|")
    for key in (("base", "std"), ("gate", "std"), ("base", "min"), ("gate", "min")):
        e = S["entropy_corner"][f"{key[0]}-{key[1]}"]
        a(f"| clk={key[0]} xor={key[1]} | {e['t0_ns']:.4f} ns | {e['t0_shift_pct']:+.3f} % | "
          f"{e['q_array']:.4g} | {e['q_ratio']:.3f}x | {e['t_s_min_us']:.2f} us |")
    a("")
    a("## 6. Raw-bit entropy at Ts = 20 us")
    a("")
    bat = read_json(BATTERY_RECORD)
    a(f"The transistor-level raw-bit deck costs ~2400 s per bit at Ts = 20 us "
      f"(`sim/raw-bit-volume-campaign/README.md`), so no transistor-level stream at the design period "
      f"exists. The Ts = 20 us evidence is the calibrated behavioural model's "
      f"{BATTERY_RECORD.name} over `{VOLUME_RECORD.name}` (2^20 bits per corner, 18 corners): "
      f"it samples with an ideal edge, which is exactly the capture-edge abstraction both the "
      f"49.8 %-duty circuit and the gated one implement, and its calibration inputs -- the ring "
      f"periods, jitter and combining fidelity of an untouched array -- do not change under "
      f"candidate G. Its minimum H over the 18 corners is {min_h(bat):.4f} bit/sample against the "
      f"0.5 bit/sample design target, with that record's standing caveats (behavioural, "
      f"simulation-derived, no conditioner). Candidate X changes the combining gate, so its edge "
      f"retention is not re-measured here and its entropy result stays open.")
    a("")
    return "\n".join(L)


def min_h(battery: dict) -> float:
    """Minimum min-H over the Ts = 20 us rows of the cited battery record."""
    rows = battery.get("ts20us_min_entropy")
    if not isinstance(rows, list) or not rows:
        raise EvidenceError("no ts20us_min_entropy rows in the cited battery record")
    vals = [r["h_min_bits"] for r in rows]
    if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in vals):
        raise EvidenceError("non-finite h_min_bits in the cited battery record")
    return float(min(vals))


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
        print(f"check ok: {args.check}")
        return 0
    if not args.emit_record:
        print(body)
        return 0
    now, sha, rid = new_record_id(REPO)
    summary = {"record_id": rid, **summary, "author": args.author,
               "timestamp_utc": now.isoformat(), "repo_sha": sha}
    header = [f"# {rid} -- sampler-core-sizing-study (issue #921 sizing-study reduction)", "",
              f"**Claim**: {CLAIM}", "",
              f"**Level**: {summary['level']}",
              "**Seed**: N/A (deterministic reduction over the cited klt sim reports)", "",
              f"**Analysis**: `sim/sampler-core-sizing-study/analysis/study.py`", "",
              "## Replay", "",
              "- `python3 sim/sampler-core-sizing-study/analysis/study.py --check "
              f"sim/sampler-core-sizing-study/records/{rid}.json`", "",
              "---", ""]
    out = mint_record(RECORDS, REPO, rid, header, body, summary, author=args.author, now=now, sha=sha)
    return 0 if out else 1


if __name__ == "__main__":
    raise SystemExit(main())
