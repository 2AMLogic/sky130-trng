#!/usr/bin/env python3
"""Reduction for the raw-rate-row options study (issue #600).

    reduce.py --emit-record REQDIR   # REQDIR/<name>/{resp.json,plan.json,request.json,netlist.cir}
    reduce.py --check RECORD.json    # replay a record from its committed raw responses
    reduce.py --known-answer         # committed-evidence replay, no new responses

Pure arithmetic over `klt sim` responses plus committed evidence; it runs no
simulator. It FAILS CLOSED: a missing point, a missing or non-finite
measurement, a failed unit, a netlist-sha mismatch, or a baseline control
outside tolerance raises `ReductionError` and no record is emitted.

What it reduces
---------------
Two levers against the README's `> 1 Mbps` raw-rate row, on top of the
committed operating point (DR-0003, `sim/ro-array-operating-point/`):

  S   sample-before-combine: one sampler_dff per ring (the `ring_bit` taps
      `sampler_core.spice` already instantiates), XOR taken digitally, so
      `N_max_combine` no longer applies. `N` at 1 Mbps is then set by the
      entropy law alone.
  J   a higher-Q ring: the committed 5-stage starved ring replaced by the
      3-inversion ring (ro_nand2 + 2 ro_stage), the fastest odd-stage-count
      ring this cell set supports. Measured here BOTH as a transient-noise
      jitter vehicle (`ring3`, 4 (T,V) x {tt,ss,ff}) AND through the
      deterministic swing/current method of
      `sim/ro-ring5-swing-and-current/` (`sc3`, same 4 (T,V) grid), which
      supplies its own LOADED period (no ratio estimate), its own per-ring
      supply current for the power row, and the buffered-output swing that
      answers DR-0002 Sec 2's below-five-stages question.

Two baseline controls, both re-runs of committed configurations:

  ctrl5  the committed 5-stage jitter vehicle at ss/tt/ff, -40 C, 1.62 V,
         against committed record 20260825-060208-54f5715. Two-tier: `tbar`
         gated +-(1/2)% (deterministic anchor), `sigma_1` gated statistically
         (see CONTROL_PROBE_PS: ngspice-47 trnoise is not same-seed
         replayable, so single-draw cross-build sigma comparison is
         statistical, not bitwise).
  sc5    the committed deterministic swing/current deck re-run on its own
         4 x 3 grid, against records 20260825-085{315,402,449,537}-53f1f7a:
         loaded tbar +-(2%), swing fractions +-(2%), supply currents +-(5%),
         all deterministic.

For every option (committed, J, S, S+J) the README rows are reported together
against their unchanged targets: raw rate (`> 1 Mbps`), active power
(`< 500 uW`), area (`< 0.05 mm2`), idle (`<= 200 uW`, DR-0018 provisional),
plus the structural failure modes sample-before-combine introduces.

Committed inputs (every figure in the record cites one of these):

  sim/ro-array-operating-point/records/20260825-093740-53f1f7a.json
  sim/ro-ring-jitter-accumulation/records/20260825-060208-54f5715.json
  sim/ro-ring-jitter-accumulation/records/20260825-{053659,053703,054855,060203,060208,060646,061114,061916,062221}-54f5715.json
  sim/ro-ring5-swing-and-current/records/20260825-085{315,402,449,537}-53f1f7a.json
  sim/ro-array-sizing/records/20260825-071619-54f5715.json
  sim/ro-array-core-combining/records/20261008-135357-847b454.json
  sim/local-mismatch-monte-carlo/records/20261009-{111125,111126,111127}-e57ad27.json
  sim/ro-array-idle-leakage/records/20261106-185750-8deaf42.json
  sim/post-layout-sampler-dff/records/20260907-120320-e82623e.json
"""
from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
SLUG = "raw-rate-row-options"
sys.path.insert(0, str(REPO / "layout" / "bin"))
from _hashing import sha256_file  # noqa: E402
sys.path.insert(0, str(REPO / "sim" / "bin"))
from loadmod import load_module  # noqa: E402
from replay_equal import replay_diff  # noqa: E402
from ro_array_math import MARGIN_M, h_from_q  # noqa: E402

MR = load_module("rrro_make_requests", HERE / "make-requests.py")
CORE_POWER = load_module("rrro_core_power", REPO / "sim/post-layout-sampler-core/analysis/reduce-active-power-budget.py")
from evidence_record import (  # noqa: E402
    fleet_job_ids, mint_record, new_record_id, read_corner_bundle, write_corner_bundle,
)
from request_dir import load_request_dir  # noqa: E402

# ---------------------------------------------------------------------------
# committed-evidence anchors
# ---------------------------------------------------------------------------
OP_RECORD = REPO / "sim" / "ro-array-operating-point" / "records" / "20260825-093740-53f1f7a.json"
CTRL_RECORD = REPO / "sim" / "ro-ring-jitter-accumulation" / "records" / "20260825-060208-54f5715.json"
JITTER_RECORDS = REPO / "sim" / "ro-ring-jitter-accumulation" / "records"
JITTER_RING5_RECORD_IDS = (
    "20260825-053659-54f5715",
    "20260825-053703-54f5715",
    "20260825-054855-54f5715",
    "20260825-060203-54f5715",
    "20260825-060208-54f5715",
    "20260825-060646-54f5715",
    "20260825-061114-54f5715",
    "20260825-061916-54f5715",
    "20260825-062221-54f5715",
)
RING5_SC_RECORDS = REPO / "sim" / "ro-ring5-swing-and-current" / "records"
RING5_SC_RECORD_IDS = (
    "20260825-085315-53f1f7a",
    "20260825-085402-53f1f7a",
    "20260825-085449-53f1f7a",
    "20260825-085537-53f1f7a",
)
SIZING_RECORD = REPO / "sim" / "ro-array-sizing" / "records" / "20260825-071619-54f5715.json"
ARRAY125_RECORD = REPO / "sim" / "ro-array-core-combining" / "records" / "20261008-135357-847b454.json"
MISMATCH_RECORDS = REPO / "sim" / "local-mismatch-monte-carlo" / "records"
MISMATCH_IDS = ("20261009-111125-e57ad27", "20261009-111126-e57ad27", "20261009-111127-e57ad27")
IDLE_RECORD = REPO / "sim" / "ro-array-idle-leakage" / "records" / "20261106-185750-8deaf42.json"
SAMPSFF_RECORD = REPO / "sim" / "post-layout-sampler-dff" / "records" / "20260907-120320-e82623e.json"

TOL_TBAR_JITTER = 0.005     # ctrl5 vs committed tbar (deterministic anchor)
TOL_SIGMA_BINDING = 0.35    # ctrl5 sigma_1 at ss: the committed campaign's own
                            # measured run-to-run scatter is ~31%
TOL_SIGMA_COARSE = 0.60     # coarse ctrl5 sanity bound at tt and ff
TOL_TBAR_SC = 0.02          # sc5 vs committed loaded tbar (deterministic)
TOL_SWING_SC = 0.02         # sc5 vs committed swing fractions (deterministic)
TOL_CURRENT_SC = 0.05       # sc5 vs committed supply currents (deterministic)
SIGMA_FLOOR_20P = 0.646e-12  # numerical floor at TMAX 20p (ro-array-sizing record)
EXPECTED_REQUESTS = 13
EXPECTED_JOBS = 39
RATE_1MBPS = 1.0e6

# README target-table rows (unchanged by this study)
ROW_ACTIVE_UW = 500.0        # "< 500 uW active"
ROW_AREA_UM2 = 0.05 * 1e6    # "< 0.05 mm2" in um2
ROW_IDLE_UW = 200.0          # DR-0018 provisional idle envelope
SWING_BUF_RAIL = 0.95        # buffered-output swing counted as rail-to-rail (x Vdd); a reporting threshold, not a spec criterion
COLD_TEMPS_C = (-40.0, 27.0)
HOT_TEMP_C = 125.0

# area anchors
DEVICES_RING5 = 22           # ro_nand2 (6) + 4 x ro_stage (4)  -- DR-0003 Sec 7
DEVICES_RING3 = 14           # ro_nand2 (6) + 2 x ro_stage (4)
DEVICES_BUF = 2              # ro_buf, an inverter
DEVICES_DFF = 22             # sampler_dff (layout/sampler_dff/README.md)
ARRAY_DEVICES_N4 = 132       # DR-0003 Sec 7: 4x22 + 4x2 + 3x12
ARRAY_RAW_UM2_N4 = 880.0     # DR-0003 Sec 7 raw transistor area
AREA_OVERHEAD = (3.0, 10.0)  # DR-0003 Sec 7 rough interconnect/isolation range
SAMPLER_CORE_MACRO_UM2 = 19297.0   # DR-0010 row 7: 0.019297 mm2
SAMPLER_CORE_DEVICES = 264    # 132 (array) + 6 x 22 (sampler_dff instances)
# layout/trng_whole/report.json at the study commit 7b5b48ca
DIGITAL_MACRO_MM2 = 0.06005
COMMITTED_WHOLE_MM2 = 0.126116

# Same-build (ngspice-47), same-deck extra draws at the ctrl5 point
# (-40 C / 1.62 V), local single-corner debug probes, sigma_1 raw in ps. The
# tt seed-2 deck was run three times byte-identical: 2.7063 / 2.8331 /
# 2.9630 ps -- trnoise streams do not replay on this build, so every run is a
# fresh draw. (~16 % is the idealized 1-sigma error for 20 independent Gaussian
# period errors; the real noise statistics are not established by these draws.)
# Reproduce from corners/<rid>/ctrl5--40C-1.62V.netlist.cir, `.option seed=n`.
CONTROL_PROBE_PS = {
    "tt": {"committed_46_seed1": 2.5543, "draws": [2.7063, 2.8331, 2.9630, 2.5169, 3.6596]},
    "ss": {"committed_46_seed1": 3.6062, "draws": [3.6271, 3.0903, 3.2642]},
    "ff": {"committed_46_seed1": 3.2697, "draws": [2.7230, 3.3918, 2.9949]},
}

CLAIM = ("Evidence study for the README's > 1 Mbps raw-rate row: sample-before-combine "
         "(lever S) and a 3-inversion higher-Q ring (lever J), each and combined, "
         "against the unchanged rate, power, area and idle rows. Two baseline "
         "controls re-run committed configurations (transient-noise jitter vehicle "
         "+ deterministic swing/current deck); no target is amended.")


class ReductionError(Exception):
    """A fail-closed condition: the reduction refuses to produce a result."""


def key_of(t, v, c):
    return (round(float(t), 6), round(float(v), 6), c)


# ---------------------------------------------------------------------------
# the committed estimators, re-expressed over .meas outputs
# ---------------------------------------------------------------------------
def estimator(tc: list[float]) -> dict:
    """tbar / sigma_1..8 from the 21 rising-crossing times tc2..tc22.

    Replicates the committed `.control` loop of
    sim/ro-ring-jitter-accumulation/testbench/tb_ro_ring5_jitter.spice
    verbatim: tbar = (tc[20]-tc[0])/20, r_N = (tc[N,20] - tc[0,20-N]) - N*tbar,
    sigma_N = sqrt(mean(r_N^2) / (1 - N/20)).
    """
    if len(tc) != 21:
        raise ReductionError(f"estimator: need 21 crossing times, got {len(tc)}")
    if any(b - a <= 0 for a, b in zip(tc, tc[1:])):
        raise ReductionError("estimator: non-monotone crossing times")
    tbar = (tc[20] - tc[0]) / 20.0
    out = {"tbar": tbar}
    for n in (1, 2, 4, 8):
        r = [(tc[i + n] - tc[i]) - n * tbar for i in range(0, 21 - n)]
        out[f"sigma_{n}"] = math.sqrt(sum(x * x for x in r) / len(r) / (1.0 - n / 20.0))
    return out


def sc_derive(raw: dict, vdd: float) -> dict:
    """The committed swing/current deck's derived figures from .meas outputs:
    tbar = (tc11-tc3)/8, swing fractions, duty, sign-flipped currents."""
    tbar = (raw["tc11"] - raw["tc3"]) / 8.0
    if tbar <= 0:
        raise ReductionError("sc: non-positive loaded period")
    return {
        "t0_loaded_s": tbar,
        "swing_frac_ring": (raw["vmax_ring"] - raw["vmin_ring"]) / vdd,
        "swing_frac_buf": (raw["vmax_buf"] - raw["vmin_buf"]) / vdd,
        "duty_ring": (raw["tfall3"] - raw["tc3"]) / (raw["tc4"] - raw["tc3"]),
        "i_ring_run_a": -raw["iddr_run"],
        "i_ring_stop_a": -raw["iddr_stop"],
        "i_buf_a": -raw["ibuf"],
    }


def quad_correct(sigma_raw: float, floor: float = SIGMA_FLOOR_20P) -> float:
    val = sigma_raw * sigma_raw - floor * floor
    if val <= 0:
        raise ReductionError(f"sigma_1 raw {sigma_raw:.4g}s inside the {floor:.4g}s numerical floor")
    return math.sqrt(val)


# ---------------------------------------------------------------------------
# committed-evidence loaders
# ---------------------------------------------------------------------------
def load_op_record() -> dict:
    d = json.loads(OP_RECORD.read_text())
    ent = d["entropy"]
    assert abs(ent["sigma_1_s"] - 3.5478536508679384e-12) < 1e-24, ent["sigma_1_s"]
    assert abs(ent["t0_loaded_s"] - 5.468648e-09) < 1e-18, ent["t0_loaded_s"]
    assert abs(ent["q_required"] - 0.005946085230582815) < 1e-15, ent["q_required"]
    assert d["combining"]["n_max_combine"] == 6
    assert d["chosen"]["n"] == 4 and abs(d["chosen"]["t_s_chosen_s"] - 20e-6) < 1e-12
    return d


def load_control_targets() -> dict:
    d = json.loads(CTRL_RECORD.read_text())
    assert d["pvt"] == {"temp_c": -40.0, "vdd_v": 1.62}, d["pvt"]
    out = {}
    for c in d["corners"]:
        m = c["measurements"]
        out[c["corner"]] = {
            "sigma_1_raw": m["sigma_1"], "tbar": m["tbar"], "swing_frac": m["swing_frac"],
            "sigma_1_corrected": quad_correct(m["sigma_1"]),
        }
    assert set(out) == {"tt", "ss", "ff"}
    assert abs(out["ss"]["sigma_1_corrected"] - 3.5479e-12) < 2e-16, out["ss"]
    assert abs(out["ss"]["tbar"] - 4.822537e-09) < 1e-18, out["ss"]
    return out


def load_ring5_grid() -> list[dict]:
    rows = []
    seen = set()
    for rid in JITTER_RING5_RECORD_IDS:
        path = Path(JITTER_RECORDS) / f"{rid}.json"
        if not path.is_file():
            raise ReductionError(f"missing pinned ring5 jitter record {path}")
        d = json.loads(path.read_text())
        if d.get("record_id") != rid or "ro_ring5" not in d.get("testbench", ""):
            raise ReductionError(f"unexpected ring5 jitter record metadata in {path}")
        t, v = d["pvt"]["temp_c"], d["pvt"]["vdd_v"]
        for c in d.get("corners", []):
            key = key_of(t, v, c["corner"])
            if key in seen:
                raise ReductionError(f"duplicate ring5 jitter grid point {key} in {rid}")
            seen.add(key)
            m = c["measurements"]
            rows.append({
                "temp_c": t, "vdd_v": v,
                "corner": c["corner"], "tbar": m["tbar"],
                "sigma_1": quad_correct(m["sigma_1"]),
                "sigma_1_raw": m["sigma_1"], "sigma_8_raw": m["sigma_8"],
                "swing_frac": m["swing_frac"], "record_id": d["record_id"],
            })
    if len(rows) != 27:
        raise ReductionError(f"expected the committed 27-point ring5 grid, got {len(rows)}")
    return rows


def load_ring5_loaded() -> dict:
    """Committed loaded ring5 period + per-ring currents per (T, V, corner)."""
    out = {}
    for rid in RING5_SC_RECORD_IDS:
        path = Path(RING5_SC_RECORDS) / f"{rid}.json"
        if not path.is_file():
            raise ReductionError(f"missing pinned ring5 swing/current record {path}")
        d = json.loads(path.read_text())
        if d.get("record_id") != rid:
            raise ReductionError(f"unexpected ring5 swing/current record_id in {path}")
        t, v = d["pvt"]["temp_c"], d["pvt"]["vdd_v"]
        for c in d["corners"]:
            key = key_of(t, v, c["corner"])
            if key in out:
                raise ReductionError(f"duplicate ring5 swing/current point {key} in {rid}")
            m = c["measurements"]
            out[key] = {
                "t0_loaded_s": m["tbar"], "i_ring_run_a": m.get("i_ring_run"),
                "i_buf_a": m.get("i_buf"), "swing_frac_ring": m.get("swing_frac_ring"),
                "swing_frac_buf": m.get("swing_frac_buf"), "record_id": d["record_id"],
            }
    if len(out) != 12:
        raise ReductionError(f"expected the committed 12-point loaded grid, got {len(out)}")
    return out


def load_misc_anchors() -> dict:
    arr125 = json.loads(ARRAY125_RECORD.read_text())
    i125 = None
    for c in arr125.get("corners", []):
        if c.get("corner") == "ff":
            i125 = c.get("measurements", {}).get("i_array_total")
    if i125 is None or abs(i125 - 2.3936e-4) / 2.3936e-4 > 0.02:
        raise ReductionError(f"array 125 C anchor drifted: {i125}")
    sff = json.loads(SAMPSFF_RECORD.read_text())
    tcqs = [m for c in sff.get("corners", [])
            for k in ("tcq_rise_pex", "tcq_fall_pex")
            if (m := c.get("measurements", {}).get(k)) is not None]
    return {"i_array_total_125ff": i125, "tcq_pex_range_s": [min(tcqs), max(tcqs)]}


# ---------------------------------------------------------------------------
# option models
# ---------------------------------------------------------------------------
def entropy_n(k: float, q_req: float, rate: float) -> int:
    return max(1, math.ceil(q_req / (k / rate)))


def rate_ceiling_at_n(n: int, k: float, q_req: float) -> float:
    return n * k / q_req


def devices(n_rings: int, per_ring_devices: int) -> int:
    return n_rings * (per_ring_devices + DEVICES_BUF + DEVICES_DFF)


def area_estimate_um2(n_rings: int, per_ring_devices: int) -> dict:
    dev = devices(n_rings, per_ring_devices)
    per_dev_raw = ARRAY_RAW_UM2_N4 / ARRAY_DEVICES_N4
    per_dev_macro = SAMPLER_CORE_MACRO_UM2 / SAMPLER_CORE_DEVICES
    raw = dev * per_dev_raw
    return {
        "devices": dev, "raw_um2": raw,
        "raw_x3_um2": raw * AREA_OVERHEAD[0], "raw_x10_um2": raw * AREA_OVERHEAD[1],
        "macro_density_um2": dev * per_dev_macro,
    }


def idle_power_uw(n_rings: int, per_ring_ua: float, per_dff_ua: float,
                  vdd: float, digital_uw: float) -> dict:
    analog = (n_rings * per_ring_ua + (n_rings + 2) * per_dff_ua) * vdd
    return {"analog_uw": analog, "digital_uw": digital_uw, "total_uw": analog + digital_uw}


def lock_proximity(n_rings: int, span: float, sigma_pct: float) -> dict:
    """Spacing arithmetic + committed independent-Gaussian model, per the
    mismatch record: with N rings inside a nominal period span `span`, mean
    adjacent spacing is span^(1/(N-1)); keeping every adjacent pair >= 2%
    apart (the DR-0005 rationals / 1:1 lock-proximity scale) needs
    span >= 1.02^(N-1)."""
    need = 1.02 ** (n_rings - 1)
    got = span ** (1.0 / (n_rings - 1)) if n_rings > 1 else None
    pairs = n_rings * (n_rings - 1) // 2
    from statistics import NormalDist
    z = math.log(1.02) / (math.sqrt(2.0) * sigma_pct / 100.0)
    p_pair = 2.0 * NormalDist().cdf(z) - 1.0
    return {
        "span_needed_for_2pct": need,
        "adjacent_spacing_in_span": got,
        "adjacent_gaps_below_2pct": n_rings - 1 if got is not None and got < 1.02 else 0,
        "pairs_total": pairs,
        "expected_pairs_within_2pct_unspaced": pairs * p_pair,
        "per_pair_p_within_2pct": p_pair,
    }


def sigma1_vs_t0_alpha(grid: list[dict]) -> dict:
    xs = [math.log(r["tbar"]) for r in grid]
    ys = [math.log(r["sigma_1"]) for r in grid]
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    alpha = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    ss_tot = sum((y - my) ** 2 for y in ys)
    ss_res = sum((y - (my + alpha * (x - mx))) ** 2 for x, y in zip(xs, ys))
    return {"alpha": alpha, "r2": 1.0 - ss_res / ss_tot, "points": n,
            "ceiling_exponent": 2 * alpha - 2.0, "q_exponent": 2 * alpha - 3.0}


# ---------------------------------------------------------------------------
# response parsing
# ---------------------------------------------------------------------------
TC_NAMES = [f"tc{k}" for k in range(2, 23)]
JITTER_MEAS = TC_NAMES + ["vmax_ss", "vmin_ss"]
SC_MEAS = ["vmax_ring", "vmin_ring", "vmax_buf", "vmin_buf", "tc3", "tc11",
           "tfall3", "tc4", "iddr_run", "iddr_stop", "ibuf"]


def _raw_measurements(c0, name, proc):
    meas_list = c0.get("measurements")
    raw = {}
    if isinstance(meas_list, list):
        bad = []
        for m in meas_list:
            if m.get("value") is None or str(m.get("status", "")).lower() not in ("", "pass", "ok"):
                bad.append((m.get("name"), m.get("status")))
            raw[m.get("name")] = m.get("value")
        if bad:
            raise ReductionError(f"{name}/{proc}: failed measurement(s) {bad}")
    else:
        raw = dict(meas_list or {})
    return raw


def _finite_number(val) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def jobs_from_responses(chunks) -> list[dict]:
    rows = []
    for name, plan, resp in chunks:
        cfg = plan["config"]
        t, v = float(plan["pvt"]["temp"]), float(plan["pvt"]["vnom"])
        corners = resp.get("corners") or []
        if not corners:
            raise ReductionError(f"{name}: response carries no corner units")
        env = resp.get("environment", {})
        seen_procs = set()
        for c0 in corners:
            if str(c0.get("status", "")).lower() != "pass":
                diag = c0.get("diagnostics") or []
                msg = "; ".join(str(d.get("message", d.get("code", ""))) for d in diag)[:300]
                raise ReductionError(f"{name}: unit status {c0.get('status')!r}: {msg}")
            proc = c0.get("process")
            if not isinstance(proc, str) or not proc:
                raise ReductionError(f"{name}: response unit missing process ({proc!r})")
            if proc in seen_procs:
                raise ReductionError(f"{name}: duplicate process corner {proc!r}")
            seen_procs.add(proc)
            ct = c0.get("temperature_c")
            if not _finite_number(ct) or round(float(ct), 6) != round(t, 6):
                raise ReductionError(
                    f"{name}/{proc}: response temperature_c {ct!r} != planned {t:g}")
            temp_c = float(ct)
            raw = _raw_measurements(c0, name, proc)
            if cfg in ("ctrl5", "ring3"):
                need = JITTER_MEAS
            else:
                need = SC_MEAS
            missing = [n for n in need if raw.get(n) is None]
            if missing:
                raise ReductionError(f"{name}/{proc}: missing measurement(s) {missing}")
            invalid = [(n, raw[n]) for n in need if not _finite_number(raw[n])]
            if invalid:
                raise ReductionError(
                    f"{name}/{proc}: non-numeric or non-finite measurement(s) {invalid}")
            ids = fleet_job_ids(resp)
            base = {
                "config": cfg, "temp_c": temp_c, "vdd_v": v, "corner": proc,
                "models_lib_sha256": env.get("models_lib_sha256"),
                "netlist_sha256": env.get("netlist_sha256"),
                "job_id": ids[0] if len(ids) == 1 else (ids or None),
            }
            if cfg in ("ctrl5", "ring3"):
                est = estimator([float(raw[n]) for n in TC_NAMES])
                swing = (float(raw["vmax_ss"]) - float(raw["vmin_ss"])) / v
                rows.append({**base, **est, "swing_frac_noise": swing,
                             "tc_s": [float(raw[n]) for n in TC_NAMES],
                             "sigma_1_corrected": quad_correct(est["sigma_1"])})
            else:
                nums = {n: float(raw[n]) for n in SC_MEAS}
                rows.append({**base, **sc_derive(nums, v),
                             "tc3_s": nums["tc3"], "tc11_s": nums["tc11"]})
    return rows


def bench_cards(deck):
    """Top-level SPICE cards, independent of comments and embedded device definitions."""
    depth = 0
    cards = []
    for line in deck.splitlines():
        tokens = line.lower().split()
        if not tokens or tokens[0].startswith("*"):
            continue
        if tokens[0] == ".subckt":
            depth += 1
        elif tokens[0] == ".ends":
            depth -= 1
        elif depth == 0:
            cards.append(tokens)
    return cards


def verify_decks(chunks, netlist_path):
    families = {**MR.JITTER_POINTS, "sc3": MR.SC_POINTS, "sc5": MR.SC_POINTS}
    remaining = {(cfg, t, v) for cfg, points in families.items() for t, v in points}
    for name, plan, resp in chunks:
        cfg, temp, vdd = plan["config"], plan["pvt"]["temp"], plan["pvt"]["vnom"]
        point = (cfg, temp, vdd)
        if point not in remaining:
            raise ReductionError(f"{name}: unexpected or duplicate plan {point}")
        remaining.remove(point)
        recorded = (resp.get("environment", {}) or {}).get("netlist_sha256")
        path = netlist_path(name)
        if recorded is None or not path.is_file():
            raise ReductionError(f"{name}: cannot verify netlist sha ({recorded}, {path})")
        actual = sha256_file(path, prefix=True)
        if recorded != actual and recorded.removeprefix("sha256:") != actual.removeprefix("sha256:"):
            raise ReductionError(f"{name}: response netlist sha {recorded} != deck {path} ({actual})")
        if bench_cards(path.read_text()) != bench_cards(MR.build_deck(cfg, vdd)):
            raise ReductionError(f"{name}: executed bench does not match planned {cfg} at {vdd:g} V")


def batch_provenance(chunks):
    """A single provenance summary may describe only jobs with matching inputs."""
    jobs = set()
    common = None
    for name, _plan, resp in chunks:
        env = resp.get("environment") or {}
        backend = (env.get("backend") or {}).get("resolved")
        remote = env.get("remote") or {}
        ids = fleet_job_ids(resp)
        if (backend != "batch" or not ids or len(set(ids)) != len(ids)
                or any(not isinstance(j, str) or not j.strip() or j in jobs for j in ids)):
            raise ReductionError(f"{name}: expected a distinct batch job ID, got {backend!r}, {ids!r}")
        jobs.update(ids)
        worker = remote.get("worker_environment") or {}
        pdk = worker.get("pdk") or {}
        digest = env.get("models_lib_sha256")
        source = env.get("netlist_source")
        if (not re.fullmatch(r"[0-9a-f]{64}", digest or "") or not env.get("models_lib_sha256_scope")
                or pdk.get("stamp_scope") != "executed" or not pdk.get("stamp_text")):
            raise ReductionError(f"{name}: missing scoped model digest or executed worker PDK stamp")
        if source not in ("extracted", "schematic"):
            raise ReductionError(f"{name}: missing or unknown archived netlist source {source!r}")
        provenance = {
            "backend": backend, "netlist_source": "schematic",
            "archived_netlist_source": source,
            "models_lib_sha256": digest, "models_lib_sha256_scope": env["models_lib_sha256_scope"],
            "worker_pdk_stamp": pdk["stamp_text"], "worker_model_inputs": worker.get("model_inputs"),
            "worker_pdk": {k: v for k, v in pdk.items() if k != "root"},
        }
        if common is not None and provenance != common:
            raise ReductionError(f"{name}: model or worker provenance differs between batch jobs")
        common = provenance
    return {"jobs": sorted(jobs), **common}


def verify_request_corners(chunks, request_path):
    for name, plan, resp in chunks:
        path = request_path(name)
        if not path.is_file():
            raise ReductionError(f"{name}: missing request file {path}")
        try:
            req = json.loads(path.read_text())
        except ValueError as exc:
            raise ReductionError(f"{name}: unreadable request file {path}: {exc}") from exc
        if not isinstance(req, dict):
            raise ReductionError(f"{name}: request file {path} is not a JSON object")
        rc = req.get("corners")
        if not isinstance(rc, dict):
            raise ReductionError(f"{name}: request {path} missing corners object")
        req_procs = rc.get("process")
        req_temps = rc.get("temperature_c")
        if (not isinstance(req_procs, list) or not req_procs
                or any(not isinstance(p, str) or not p for p in req_procs)
                or len(set(req_procs)) != len(req_procs)):
            raise ReductionError(f"{name}: invalid requested process list {req_procs!r}")
        if (not isinstance(req_temps, list) or len(req_temps) != 1
                or not _finite_number(req_temps[0])):
            raise ReductionError(f"{name}: invalid requested temperature_c list {req_temps!r}")
        req_temp = round(float(req_temps[0]), 6)
        plan_temp = round(float(plan["pvt"]["temp"]), 6)
        if req_temp != plan_temp or plan.get("n") != len(req_procs):
            raise ReductionError(
                f"{name}: plan (temp={plan_temp:g}, n={plan.get('n')!r}) != "
                f"request (temperature_c={req_temps!r}, process={req_procs!r})")
        if set(req_procs) != set(MR.PROCESSES):
            raise ReductionError(f"{name}: unexpected requested process corners {req_procs}")
        planned, _ = MR.request_for(plan["config"], plan_temp, plan["pvt"]["vnom"])
        if req.get("analysis") != planned["analysis"] or req.get("measurements") != planned["measurements"]:
            raise ReductionError(f"{name}: request analysis or measurements differ from planned bench")
        if req.get("netlist_source") != resp["environment"].get("netlist_source"):
            raise ReductionError(f"{name}: request and response netlist sources differ")
        expected = {(p, req_temp) for p in req_procs}
        corners = resp.get("corners") or []
        actual = set()
        for c0 in corners:
            proc = c0.get("process")
            ct = c0.get("temperature_c")
            if not isinstance(proc, str) or not proc or not _finite_number(ct):
                raise ReductionError(
                    f"{name}: response unit missing valid process/temperature_c "
                    f"(process={proc!r}, temperature_c={ct!r})")
            pt = (proc, round(float(ct), 6))
            if pt in actual:
                raise ReductionError(f"{name}: duplicate response corner unit {pt}")
            actual.add(pt)
        if len(corners) != len(expected) or actual != expected:
            raise ReductionError(
                f"{name}: response process/temperature set {sorted(actual)} != "
                f"requested {sorted(expected)}")


_SPICE_SUFFIX = {"": 1.0, "f": 1e-15, "p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3}


def _from_window_s(spice: str):
    """The `from=` bound of a .meas card in seconds, or None when it has none."""
    m = re.search(r"\bfrom=([0-9.]+)([a-z]*)\b", spice)
    return None if m is None else float(m[1]) * _SPICE_SUFFIX[m[2]]


_CROSSING_CARD = re.compile(r"\.meas\s+tran\s+\w+\s+when\s+v\(\w+\)=[0-9.]+\s+rise=[0-9]+", re.I)


def _require_unwindowed_crossing(name: str, spice: str) -> None:
    """Accept only `.meas tran <n> when v(<node>)=<lvl> rise=<k>` (no from/td/cross options);
    any other card fails closed rather than being classified."""
    if _CROSSING_CARD.fullmatch(spice.strip()) is None:
        raise ReductionError(
            f"{name}: unsupported period-crossing card {spice!r}; the bench parser only "
            "certifies an undelayed, unwindowed `when v(node)=level rise=k` crossing")


def bench_annotations(chunks, netlist_path, request_path) -> dict:
    """Bench conditions of the swing/current decks, read from the verified deck and request card.

    Keyed by (config, temp_c, vdd_v): how many other elements load the buffer's
    output node, the settling bound the swing/current averages use, and whether
    the two period crossings carry any window at all.
    """
    out = {}
    for name, plan, _resp in chunks:
        if plan["config"] not in ("sc3", "sc5"):
            continue
        deck = netlist_path(name).read_text().splitlines()
        buf = [ln.split() for ln in deck if re.match(r"xbA\s", ln, re.I)]
        if len(buf) != 1 or len(buf[0]) < 3:
            raise ReductionError(f"{name}: expected exactly one buffer instance `xbA`")
        node = buf[0][2]
        others = [ln for ln in deck
                  if ln.strip() and ln.strip()[0] not in "*.+" and not re.match(r"xbA\s", ln, re.I)
                  and node.lower() in (t.lower() for t in ln.split()[1:])]
        meas = {m["name"]: m["spice"] for m in json.loads(request_path(name).read_text())["measurements"]}
        _require_unwindowed_crossing(f"{name} tc3", meas["tc3"])
        _require_unwindowed_crossing(f"{name} tc11", meas["tc11"])
        out[(plan["config"], float(plan["pvt"]["temp"]), float(plan["pvt"]["vnom"]))] = {
            "buf_out_node": node,
            "buf_out_other_elements": len(others),
            "settle_from_s": _from_window_s(meas["vmax_ring"]),
            "period_crossings_windowed": False,  # guaranteed by the fail-closed checks above
        }
    return out


def load_verified_rows(chunks, *, netlist_path, request_path) -> list[dict]:
    if len(chunks) != EXPECTED_REQUESTS:
        raise ReductionError(f"expected {EXPECTED_REQUESTS} request responses, got {len(chunks)}")
    verify_decks(chunks, netlist_path)
    verify_request_corners(chunks, request_path)
    rows = jobs_from_responses(chunks)
    if len(rows) != EXPECTED_JOBS:
        raise ReductionError(f"expected {EXPECTED_JOBS} units, got {len(rows)}")
    ann = bench_annotations(chunks, netlist_path, request_path)
    for r in rows:
        if r["config"] in ("sc3", "sc5"):
            r["bench"] = ann[(r["config"], r["temp_c"], r["vdd_v"])]
    return rows


# ---------------------------------------------------------------------------
# controls
# ---------------------------------------------------------------------------
def control_gate_jitter(ctrl_rows, targets) -> dict:
    out = {}
    for r in ctrl_rows:
        if r["config"] != "ctrl5":
            continue
        tgt = targets.get(r["corner"])
        if tgt is None:
            raise ReductionError(f"control: no committed target at {r['corner']}")
        ds = r["sigma_1"] / tgt["sigma_1_raw"] - 1.0
        dt = r["tbar"] / tgt["tbar"] - 1.0
        if abs(dt) > TOL_TBAR_JITTER:
            raise ReductionError(
                f"control tbar {r['corner']}: {r['tbar']:.4g} vs committed {tgt['tbar']:.4g} "
                f"({dt:+.2%}) -- the deterministic anchor failed")
        gate = TOL_SIGMA_BINDING if r["corner"] == "ss" else TOL_SIGMA_COARSE
        if abs(ds) > gate:
            raise ReductionError(
                f"control sigma_1 {r['corner']}: {ds:+.2%}, gate +-{gate:.0%}; "
                "see CONTROL_PROBE_PS -- single-draw sigma comparison across "
                "ngspice builds is statistical, not bitwise")
        probe = CONTROL_PROBE_PS[r["corner"]]
        lo = min(probe["draws"] + [r["sigma_1"] * 1e12]) * 0.9
        hi = max(probe["draws"] + [r["sigma_1"] * 1e12]) * 1.1
        if not (lo <= tgt["sigma_1_raw"] * 1e12 <= hi):
            raise ReductionError(
                f"control sigma_1 {r['corner']}: committed {tgt['sigma_1_raw']*1e12:.4f} ps "
                f"outside the same-build draw envelope [{lo:.3f}, {hi:.3f}] ps")
        out[r["corner"]] = {"dev_sigma_1": ds, "dev_tbar": dt,
                            "this_run_sigma_1_raw": r["sigma_1"],
                            "this_run_tbar": r["tbar"],
                            "committed_sigma_1_raw": tgt["sigma_1_raw"],
                            "committed_tbar": tgt["tbar"]}
    if set(out) != {"tt", "ss", "ff"}:
        raise ReductionError(f"control: need tt/ss/ff at -40 C / 1.62 V, got {sorted(out)}")
    return out


def control_gate_sc(sc_rows, committed_loaded) -> dict:
    """sc5 vs the committed swing/current records, deterministic gates."""
    out = {}
    for r in sc_rows:
        if r["config"] != "sc5":
            continue
        key = key_of(r["temp_c"], r["vdd_v"], r["corner"])
        tgt = committed_loaded.get(key)
        if tgt is None:
            raise ReductionError(f"sc5 control: no committed point at {key}")
        checks = {
            "t0_loaded_s": (r["t0_loaded_s"] / tgt["t0_loaded_s"] - 1.0, TOL_TBAR_SC),
            "swing_frac_ring": (r["swing_frac_ring"] / tgt["swing_frac_ring"] - 1.0, TOL_SWING_SC),
            "swing_frac_buf": (r["swing_frac_buf"] / tgt["swing_frac_buf"] - 1.0, TOL_SWING_SC),
            "i_ring_run_a": (r["i_ring_run_a"] / tgt["i_ring_run_a"] - 1.0, TOL_CURRENT_SC),
            "i_buf_a": (r["i_buf_a"] / tgt["i_buf_a"] - 1.0, TOL_CURRENT_SC),
        }
        bad = {k: (dev, tol) for k, (dev, tol) in checks.items() if abs(dev) > tol}
        if bad:
            raise ReductionError(f"sc5 control drift at {key}: "
                                 + ", ".join(f"{k} {d:+.2%} (gate +-{t:.0%})" for k, (d, t) in bad.items()))
        out[json.dumps(key)] = {k: dev for k, (dev, _t) in checks.items()}
    if len(out) != 12:
        raise ReductionError(f"sc5 control: expected 12 points, got {len(out)}")
    return out


# ---------------------------------------------------------------------------
# the full reduction
# ---------------------------------------------------------------------------
def swing_buf_cold_summary(points):
    """Buffered-output swing at the -40 C / 27 C points, counted from the points."""
    cold = [r for r in points if r["temp_c"] in COLD_TEMPS_C]
    below = [r for r in cold if r["swing_frac_buf_det"] < SWING_BUF_RAIL]
    return {
        "threshold": SWING_BUF_RAIL, "n_points": len(cold),
        "n_at_or_above": len(cold) - len(below),
        "min": min(r["swing_frac_buf_det"] for r in cold),
        "below": [dict(corner=r["corner"], temp_c=r["temp_c"], vdd_v=r["vdd_v"],
                       swing_buf=r["swing_frac_buf_det"]) for r in below],
    }


def swing_hot_summary(points):
    """Ring-node and buffered swing ranges at the 125 C points."""
    hot = [r for r in points if r["temp_c"] == HOT_TEMP_C]
    return {
        "n_points": len(hot),
        "ring_min": min(r["swing_frac_ring_det"] for r in hot),
        "ring_max": max(r["swing_frac_ring_det"] for r in hot),
        "buf_min": min(r["swing_frac_buf_det"] for r in hot),
        "buf_max": max(r["swing_frac_buf_det"] for r in hot),
    }


def load_mismatch_corners():
    corners = {}
    for rid in MISMATCH_IDS:
        record = json.loads((MISMATCH_RECORDS / f"{rid}.json").read_text())
        point, summary = record["pvt"], record["summary"]
        span = summary["nominal"]["span"]
        duty = summary["raw_bit"]["p1_sampler_only"]
        draws = [sorted(r["T_ns"]) for r in record["rows"] if r["ok"] and r.get("T_ns")]
        if not draws or any(len(periods) != 4 for periods in draws):
            raise ReductionError(f"{rid}: expected valid four-ring mismatch draws")
        corners[point["proc"]] = {
            "valid_four_ring_draws": len(draws),
            "draws_with_gap_below_2pct": sum(any(b / a < 1.02 for a, b in zip(periods, periods[1:]))
                                              for periods in draws),
            "record": rid, "temp_c": point["temp"], "vdd_v": point["vnom"],
            "span": span, "n_at_2pct": 1 + math.floor(math.log(span) / math.log(1.02)),
            "pooled_sigma_pct": summary["array"]["sigma_T_pct_pooled"],
            "offset_mv": summary["sampler"]["offset_mv"],
            "duty_range": [duty["min"], duty["max"]],
        }
    return corners


def peak_ring_power(rows):
    """Select the largest ring-plus-buffer power at its own supply voltage."""
    points = []
    for r in rows:
        current_ua = (r["i_ring_run_a"] + r["i_buf_a"]) * 1e6
        points.append({"point": [r["temp_c"], r["vdd_v"], r["corner"]],
                       "per_ring_ua": current_ua, "per_ring_uw": current_ua * r["vdd_v"]})
    return max(points, key=lambda p: p["per_ring_uw"])


def power_limited_count(per_ring_uw):
    """Largest integer count whose total is strictly below the active-power row."""
    count = math.floor(ROW_ACTIVE_UW / per_ring_uw)
    return count if count * per_ring_uw < ROW_ACTIVE_UW else count - 1


def format_point(point):
    temp, voltage, process = point
    return f"{process} / {temp:g} C / {voltage:g} V"


def full_reduction(rows: list[dict], mismatch: dict) -> dict:
    op = load_op_record()
    targets = load_control_targets()
    loaded5 = load_ring5_loaded()
    grid5 = load_ring5_grid()
    anchors = load_misc_anchors()
    q_req = op["entropy"]["q_required"]
    replay_k5 = op["entropy"]["k"]

    # committed operating-point replay (arithmetic control, no sim)
    replay_n = entropy_n(replay_k5, q_req, RATE_1MBPS)
    committed_ceiling = rate_ceiling_at_n(op["combining"]["n_max_combine"], replay_k5, q_req)
    if replay_n != 78 or not (77.0e3 < committed_ceiling < 78.5e3):
        raise ReductionError(
            f"committed replay failed: N@1Mbps={replay_n}, ceiling={committed_ceiling}")

    # --- ring3, jitter + swing/current ------------------------------------
    r3 = [r for r in rows if r["config"] == "ring3"]
    sc3 = [r for r in rows if r["config"] == "sc3"]
    need = {key_of(t, v, c) for (t, v) in MR.JITTER_POINTS["ring3"] for c in MR.PROCESSES}
    got = {key_of(r["temp_c"], r["vdd_v"], r["corner"]) for r in r3}
    if got != need:
        raise ReductionError(f"ring3: missing grid points {sorted(need - got)}")
    sc3_by = {key_of(r["temp_c"], r["vdd_v"], r["corner"]): r for r in sc3}
    if set(sc3_by) != need:
        raise ReductionError(f"sc3: missing grid points {sorted(need - set(sc3_by))}")

    # Compare each committed five-stage jitter draw with its own loaded period.
    sigma5 = {key_of(g["temp_c"], g["vdd_v"], g["corner"]): g["sigma_1"] for g in grid5}
    if loaded5.keys() != need or not need.issubset(sigma5):
        raise ReductionError("ring5: expected matched jitter and loaded periods at all 12 study points")
    k5_by_point = {point: sigma5[point] ** 2 / sc["t0_loaded_s"] ** 3 for point, sc in loaded5.items()}
    binding5 = min(k5_by_point, key=k5_by_point.get)
    k5 = k5_by_point[binding5]
    n_1mbs_ring5 = entropy_n(k5, q_req, RATE_1MBPS)

    for r in r3:
        key = key_of(r["temp_c"], r["vdd_v"], r["corner"])
        s = sc3_by[key]
        r["t0_loaded_meas_s"] = s["t0_loaded_s"]
        r["q_ring_1us"] = r["sigma_1_corrected"] ** 2 * 1e-6 / s["t0_loaded_s"] ** 3
        r["swing_frac_ring_det"] = s["swing_frac_ring"]
        r["swing_frac_buf_det"] = s["swing_frac_buf"]
        r["i_ring_run_a"] = s["i_ring_run_a"]
        r["i_buf_a"] = s["i_buf_a"]
        # committed ring5 reference Q at the same point
        r["ring5_q_ring_1us"] = k5_by_point[key] * 1e-6
        r["q_gain_vs_ring5"] = r["q_ring_1us"] / r["ring5_q_ring_1us"]

    binding3 = next(r for r in r3
                    if key_of(r["temp_c"], r["vdd_v"], r["corner"]) == (-40.0, 1.62, "ss"))
    k3 = binding3["sigma_1_corrected"] ** 2 / binding3["t0_loaded_meas_s"] ** 3
    n_1mbs_ring3 = entropy_n(k3, q_req, RATE_1MBPS)
    # the binding corner must actually be this configuration's own grid minimum
    if any(r["q_ring_1us"] < binding3["q_ring_1us"] for r in r3):
        raise ReductionError("ring3: ss / -40 C / 1.62 V is not the grid Q minimum; "
                             "the binding corner moved and the reduction must be re-derived")

    w90 = {(row["temp_c"], row["vdd_v"], row["corner"]): row["w90_s"]
           for row in op["combining"]["rows"]}
    nmax3_rows = []
    for r in r3:
        key = (r["temp_c"], r["vdd_v"], r["corner"])
        if key not in w90:
            continue
        nmax = r["t0_loaded_meas_s"] / (2.0 * w90[key])
        nmax3_rows.append({"temp_c": key[0], "vdd_v": key[1], "corner": key[2],
                           "t0_loaded_s": r["t0_loaded_meas_s"],
                           "w90_s": w90[key], "n_max_combine": nmax,
                           "floor": math.floor(nmax)})
    overlap = need.intersection(w90)
    if overlap != {key for key in need if key[0] in COLD_TEMPS_C}:
        raise ReductionError("ring3: expected nine matched XOR widths at -40 C and 27 C")
    nmax3 = min(r["floor"] for r in nmax3_rows)
    worst3 = min(nmax3_rows, key=lambda r: r["n_max_combine"])
    ceiling3 = rate_ceiling_at_n(nmax3, k3, q_req)

    # --- power / area / idle / lock models ---------------------------------
    peak3 = peak_ring_power(sc3)
    peak5 = peak_ring_power(r for r in rows if r["config"] == "sc5")
    array125_uw = anchors["i_array_total_125ff"] * 1.98e6
    n_power_5 = power_limited_count(peak5["per_ring_uw"])
    n_power_3 = power_limited_count(peak3["per_ring_uw"])

    per_dev_macro = SAMPLER_CORE_MACRO_UM2 / SAMPLER_CORE_DEVICES
    n_area_ring5 = math.floor(ROW_AREA_UM2 / ((DEVICES_RING5 + DEVICES_BUF + DEVICES_DFF) * per_dev_macro))
    n_area_ring3 = math.floor(ROW_AREA_UM2 / ((DEVICES_RING3 + DEVICES_BUF + DEVICES_DFF) * per_dev_macro))
    areas = {"S_ring5": area_estimate_um2(n_1mbs_ring5, DEVICES_RING5),
             "S_ring3": area_estimate_um2(n_1mbs_ring3, DEVICES_RING3)}

    per_ring_ua125 = 0.255              # ring5 standby survey, also used as a conservative ring3 allocation
    idle_analog_na = 5.59e3             # ro-array-idle-leakage worst analog row (nA)
    per_dff_ua = (idle_analog_na - 4 * per_ring_ua125 * 1e3) / 6.0 / 1e3
    digital_uw, digital_xt_uw = 26.98, 103.8
    idles = {k: idle_power_uw(n, per_ring_ua125, per_dff_ua, 1.98, digital_uw)
             for k, n in (("S_ring5", n_1mbs_ring5), ("S_ring3", n_1mbs_ring3))}
    for v in idles.values():
        v["total_xt_uw"] = v["analog_uw"] + digital_xt_uw

    # The published unspaced-pair model uses the ff record at its reported precision.
    span = round(mismatch["ff"]["span"], 4)
    sigma_pct = round(mismatch["ff"]["pooled_sigma_pct"], 2)
    locks = {name: lock_proximity(n, span, sigma_pct)
             for name, n in (("committed_N4", 4), ("S_ring5", n_1mbs_ring5),
                             ("S_ring3_hypothetical_from_ring5_ff", n_1mbs_ring3))}

    fit = sigma1_vs_t0_alpha(grid5)

    s_power_uw = n_1mbs_ring5 * peak5["per_ring_uw"]
    sj_power_uw = n_1mbs_ring3 * peak3["per_ring_uw"]
    # draw sensitivity: sigma_1 is one draw (idealized ~16 % 1-sigma error); show
    # the rate bound at the same ring+buffer power cap for each draw
    draw_sens = {}
    for scale in (0.7, 1.0, 1.5, 2.0):
        k3s = k3 * scale * scale
        draw_sens[f"sigma_x{scale:g}"] = {
            "n_1mbps": entropy_n(k3s, q_req, RATE_1MBPS),
            "ring_power_bound_kbps": rate_ceiling_at_n(n_power_3, k3s, q_req) / 1e3,
        }

    return {
        "op_record": op["record_id"],
        "control_targets_record": json.loads(CTRL_RECORD.read_text())["record_id"],
        "q_required": q_req, "k5": replay_k5, "k3": k3,
        "committed": {
            "n": 4, "rate_kbps": 50.0, "n_max_combine": 6,
            "ceiling_kbps": committed_ceiling / 1e3,
            "n_min_entropy_1mbps_ring5": replay_n,
            "array_active_worst_uw": array125_uw,
        },
        "ring5": {
            "binding_corner": list(binding5), "matched_points": len(k5_by_point),
            "sigma_1_corrected_s": sigma5[binding5], "t0_loaded_s": loaded5[binding5]["t0_loaded_s"],
            "k": k5, "n_min_entropy_1mbps": n_1mbs_ring5,
        },
        "ring3": {
            "binding_corner": [-40.0, 1.62, "ss"],
            "q_ring_1us": binding3["q_ring_1us"],
            "q_gain_vs_ring5_binding": binding3["q_gain_vs_ring5"],
            "law_gain": (5 / 3) ** 2,
            "swing_ring_min": min(r["swing_frac_ring_det"] for r in r3),
            "swing_ring_min_at": min(r3, key=lambda r: r["swing_frac_ring_det"])[
                "temp_c"], "swing_ring_min_vdd": min(r3, key=lambda r: r["swing_frac_ring_det"])["vdd_v"],
            "swing_ring_min_corner": min(r3, key=lambda r: r["swing_frac_ring_det"])["corner"],
            "swing_buf_min": min(r["swing_frac_buf_det"] for r in r3),
            "swing_buf_cold": swing_buf_cold_summary(r3),
            "swing_hot": swing_hot_summary(r3),
            "points": [dict(temp_c=r["temp_c"], vdd_v=r["vdd_v"], corner=r["corner"],
                            tbar_unloaded_s=r["tbar"], t0_loaded_s=r["t0_loaded_meas_s"],
                            sigma_1_raw_s=r["sigma_1"], sigma_1_corrected_s=r["sigma_1_corrected"],
                            swing_ring_det=r["swing_frac_ring_det"], swing_buf_det=r["swing_frac_buf_det"],
                            i_ring_run_a=r["i_ring_run_a"], i_buf_a=r["i_buf_a"],
                            q_ring_1us=r["q_ring_1us"], q_gain_vs_ring5=r["q_gain_vs_ring5"])
                       for r in r3],
            "n_min_entropy_1mbps": n_1mbs_ring3,
            "n_max_combine": nmax3, "n_max_combine_worst": worst3,
            "ceiling_kbps": ceiling3 / 1e3,
        },
        "power": {
            "ring5_peak_power": peak5, "ring3_peak_power": peak3,
            "array125_anchor_uw": array125_uw,
            "n_power_row_ring5": n_power_5, "n_power_row_ring3": n_power_3,
            "S_uw": s_power_uw, "S_over_row": s_power_uw / ROW_ACTIVE_UW,
            "SJ_uw": sj_power_uw, "SJ_over_row": sj_power_uw / ROW_ACTIVE_UW,
        },
        "area": {
            **areas, "n_analog_only_ring5": n_area_ring5, "n_analog_only_ring3": n_area_ring3,
            "ring3_analog_um2_at_power_cap": area_estimate_um2(n_power_3, DEVICES_RING3)["macro_density_um2"],
            "committed_digital_macro_mm2": DIGITAL_MACRO_MM2,
            "committed_whole_block_mm2": COMMITTED_WHOLE_MM2,
            "macro_um2_per_device": per_dev_macro,
            "raw_um2_per_device": ARRAY_RAW_UM2_N4 / ARRAY_DEVICES_N4,
        },
        "idle": {
            "per_ring_ua_125c": per_ring_ua125, "per_dff_ua_125c": per_dff_ua,
            "digital_standby_uw": digital_uw, "digital_standby_xt_uw": digital_xt_uw,
            **{f"{k}_total_uw": v["total_uw"] for k, v in idles.items()},
            **{f"{k}_total_xt_uw": v["total_xt_uw"] for k, v in idles.items()},
        },
        "lock": {
            "ring5_ff_nominal_span": span, "ring5_ff_pooled_sigma_pct": sigma_pct,
            "ring5_ff_nominal_2pct_packing_limit": mismatch["ff"]["n_at_2pct"],
            "physical_injection_locking": "undetermined",
            **locks,
        },
        "ring5_pvt_fit": fit,
        "draw_sensitivity": draw_sens,
        "ring_power_bound": {
            "rate_kbps_ring5": rate_ceiling_at_n(n_power_5, k5, q_req) / 1e3,
            "rate_kbps_ring3": rate_ceiling_at_n(n_power_3, k3, q_req) / 1e3,
            "basis": "entropy model with the full active-power budget allocated to rings and buffers",
            "whole_block_feasibility": "unestablished",
        },
        "anchors": anchors,
    }


# ---------------------------------------------------------------------------
# derived interpretation: every verdict is computed from the numbers
# ---------------------------------------------------------------------------
IDLE2_RECORD = REPO / "sim" / "ro-array-idle-leakage" / "records" / "20261203-170822-4eb71307.json"
IDLE2_DIGITAL_XT_UW = 73.8013        # two-word digital standby, extrapolated to 125 C (same record, line 17)
IDLE2_DIGITAL_MEAS_UW = 19.3287      # two-word digital standby, ff / 100 C / 1.95 V Liberty view
HOT_KEY = (125.0, 1.98, "ff")


LATE_KEYS = ("verdicts", "ring3_window_sensitivity", "swing_matched",
             "control_envelope", "idle_two_word", "bench_conditions",
             "ring3_accumulation_check", "sampler_inventory", "sampling_frequency_range", "mismatch_corners")
_NEWEST_KEYS = frozenset({"ring3_accumulation_check", "sampler_inventory", "sampling_frequency_range"})
# Fields a historical record format legitimately lacks. Any record not listed
# here is a current-format record and must carry every LATE_KEY.
LEGACY_MISSING_KEYS = {
    "20261121-115332-7b5b48ca": frozenset(LATE_KEYS),
    "20261204-041032-571019df": frozenset(LATE_KEYS),
    "20261206-100557-837fb99c": frozenset({"bench_conditions", "mismatch_corners"}) | _NEWEST_KEYS,
    "20261206-121126-e04005cb": _NEWEST_KEYS | {"mismatch_corners"},
    "20261206-144929-ab31c663": {"mismatch_corners"},
}


# These published formats predate the explicit power and gain baselines.
PRE_COMPARISON_RECORDS = set(LEGACY_MISSING_KEYS) | {
    "20261206-151231-aeffcf4e", "20261206-160812-be7616d7",
    "20261206-170338-12774016", "20261206-174846-d0dbaaec",
}
PRE_RAW_VALID_RECORDS = PRE_COMPARISON_RECORDS | {"20261207-001235-915fbb5f"}
PRE_EE_REVIEW_RECORDS = PRE_RAW_VALID_RECORDS | {"20261207-035302-4edc145d"}
# These read the extracted `raw_valid` port as the vdd-tied sampler (DR-0021, #865).
PRE_PORT_RENAME_RECORDS = PRE_EE_REVIEW_RECORDS | {"20261221-053028-f83fecc8"}


def derive_verdicts(red: dict) -> dict:
    """Inequalities the narrative states, evaluated on this run's numbers."""
    power, ds, bound = red["power"], red["draw_sensitivity"], red["ring_power_bound"]
    budget = ROW_ACTIVE_UW
    n_power3 = power["n_power_row_ring3"]
    scales = {}
    for name, d in ds.items():
        scales[name] = {
            "n_1mbps": d["n_1mbps"],
            "bound_kbps": d["ring_power_bound_kbps"],
            "crosses_1mbps_at_power_cap": d["n_1mbps"] <= n_power3,
            "ring_buffer_uw_at_n_1mbps": d["n_1mbps"] * power["ring3_peak_power"]["per_ring_uw"],
        }
        scales[name]["ring_buffer_meets_power_row_at_n_1mbps"] = scales[name]["ring_buffer_uw_at_n_1mbps"] < budget
    idle_xt_s = red["idle"]["S_ring5_total_xt_uw"]
    idle_xt_sj = red["idle"]["S_ring3_total_xt_uw"]
    v = {
        "budget_uw": budget,
        "S_meets_power_row": power["S_uw"] < budget,
        "SJ_meets_power_row": power["SJ_uw"] < budget,
        "ring3_power_cap_bound_below_1mbps": bound["rate_kbps_ring3"] < 1000.0,
        "ring3_power_cap_ring_buffer_uw": n_power3 * power["ring3_peak_power"]["per_ring_uw"],
        "scales": scales,
        "idle_limit_uw": ROW_IDLE_UW,
        "idle_xt_S_over_limit": idle_xt_s > ROW_IDLE_UW,
        "idle_xt_SJ_over_limit": idle_xt_sj > ROW_IDLE_UW,
    }
    # The archived study is a negative result only while the base draw says so;
    # any other outcome needs a new interpretation, never recycled text.
    v["conclusion"] = ("negative_result"
                       if not v["SJ_meets_power_row"] and not v["S_meets_power_row"]
                       and v["ring3_power_cap_bound_below_1mbps"] else "needs_new_interpretation")
    if v["conclusion"] != "negative_result":
        raise ReductionError(
            "verdicts: the base draw is no longer a negative result "
            f"(S {power['S_uw']:.0f} uW, S+J {power['SJ_uw']:.0f} uW vs {budget:g} uW; "
            f"bound {bound['rate_kbps_ring3']:.0f} kbps); the narrative needs a new interpretation")
    return v


def window_sensitivity(rows: list[dict]) -> dict:
    """Period-window sensitivity of the ring3 jitter draw at the hot ff point."""
    r = next(r for r in rows if r["config"] == "ring3"
             and (r["temp_c"], r["vdd_v"], r["corner"]) == HOT_KEY)
    tc = r["tc_s"]
    per = [b - a for a, b in zip(tc, tc[1:])]

    def sd(x):
        m = sum(x) / len(x)
        return math.sqrt(sum((y - m) ** 2 for y in x) / (len(x) - 1))
    return {
        "point": list(HOT_KEY), "n_periods": len(per),
        "first_period_s": per[0], "mean_period_s": sum(per) / len(per),
        "sample_sd_all_s": sd(per), "sample_sd_drop3_s": sd(per[3:]),
        "estimator_sigma_1_raw_s": r["sigma_1"],
    }


def swing_matched(rows: list[dict]) -> dict:
    """Loaded ring swings at the hot ff point from the matched sc3 / sc5 decks."""
    def at(cfg):
        r = next(r for r in rows if r["config"] == cfg and (r["temp_c"], r["vdd_v"], r["corner"]) == HOT_KEY)
        return r["swing_frac_ring"]
    return {"point": list(HOT_KEY), "sc3_ring_loaded": at("sc3"), "sc5_ring_loaded": at("sc5"),
            "dr0002_unloaded_ring5": 0.809}


def bench_conditions(rows: list[dict], red: dict) -> dict:
    """Conditions of the swing/current decks that sit under the power and loaded-period figures."""
    sc3 = [r for r in rows if r["config"] == "sc3"]
    sc = sc3 + [r for r in rows if r["config"] == "sc5"]
    settle = {r["bench"]["settle_from_s"] for r in sc}
    if len(settle) != 1 or None in settle:
        raise ReductionError(f"bench_conditions: swing/current decks disagree on the settling bound {settle}")
    settle_s = settle.pop()
    hot = next(r for r in sc3 if (r["temp_c"], r["vdd_v"], r["corner"]) == HOT_KEY)
    bind = red["ring3"]["n_max_combine_worst"]
    bind_r = next(r for r in sc3 if (r["temp_c"], r["vdd_v"], r["corner"])
                  == (bind["temp_c"], bind["vdd_v"], bind["corner"]))
    early = [r for r in sc3 if r["tc11_s"] < settle_s]

    def win(r):
        return {"point": [r["temp_c"], r["vdd_v"], r["corner"]], "tc3_s": r["tc3_s"], "tc11_s": r["tc11_s"],
                "loaded_period_s": r["t0_loaded_s"]}
    return {
        "buffer_output_open": all(r["bench"]["buf_out_other_elements"] == 0 for r in sc),
        "buffer_output_other_elements_max": max(r["bench"]["buf_out_other_elements"] for r in sc),
        "buffer_output_decks_checked": len(sc),
        "settle_from_s": settle_s,
        "period_crossings_windowed": any(r["bench"]["period_crossings_windowed"] for r in sc),
        "sc3_points": len(sc3),
        "sc3_points_period_ends_before_settle": len(early),
        "sc3_earliest_tc3": win(min(sc3, key=lambda r: r["tc3_s"])),
        "sc3_latest_tc11": win(max(sc3, key=lambda r: r["tc11_s"])),
        "hot_point": win(hot),
        "n_max_combine_binding_point": win(bind_r),
    }


def control_envelope(ctrl_j: dict) -> dict:
    out = {}
    for c, r in ctrl_j.items():
        probe = CONTROL_PROBE_PS[c]
        draws = list(probe["draws"]) + [r["this_run_sigma_1_raw"] * 1e12]
        out[c] = {"typed_probe_draws_ps": list(probe["draws"]), "archived_draw_ps": draws[-1],
                  "raw_min_ps": min(draws), "raw_max_ps": max(draws),
                  "lo_ps": min(draws) * 0.9, "hi_ps": max(draws) * 1.1,
                  "committed_ps": r["committed_sigma_1_raw"] * 1e12}
    return out


def ring3_accumulation_check(rows: list[dict]) -> dict:
    """What the one archived ring3 draw at the binding corner can and cannot support."""
    r = next(r for r in rows if r["config"] == "ring3"
             and (r["temp_c"], r["vdd_v"], r["corner"]) == (-40.0, 1.62, "ss"))
    tc = r["tc_s"]
    n = len(tc) - 1
    return {
        "point": [-40.0, 1.62, "ss"], "n_periods": n, "span_s": tc[-1] - tc[0],
        "sigma_1_raw_s": r["sigma_1"], "sigma_8_raw_s": r["sigma_8"],
        "sqrt8_sigma_1_s": math.sqrt(8.0) * r["sigma_1"],
        # relative 1-sigma error of a standard deviation from n independent Gaussian errors
        "idealized_rel_1sd": 1.0 / math.sqrt(2.0 * (n - 1)),
    }


def sampler_inventory(red: dict) -> dict:
    """The two DFF counts the area and standby rows use, and the cost of their difference."""
    extra = 2
    per_dff_ua, vdd = red["idle"]["per_dff_ua_125c"], 1.98
    per_dev = red["area"]["macro_um2_per_device"]
    return {
        "area_row_dffs": "N", "standby_row_dffs": "N+2", "extra_dffs": extra,
        "extra_dff_standby_uw": extra * per_dff_ua * vdd,
        "extra_dff_area_um2": extra * DEVICES_DFF * per_dev,
    }


def sampling_frequency_range(rows: list[dict]) -> dict:
    """1/T_0 over the 12 archived points per ring, from the tc3 / tc11 crossings (early window)."""
    out = {}
    for cfg in ("sc3", "sc5"):
        pts = [(8.0 / (r["tc11_s"] - r["tc3_s"]), r) for r in rows if r["config"] == cfg]
        lo, hi = min(pts, key=lambda p: p[0]), max(pts, key=lambda p: p[0])
        out[cfg] = {"n_points": len(pts), "min_hz": lo[0], "max_hz": hi[0],
                    "min_point": [lo[1]["temp_c"], lo[1]["vdd_v"], lo[1]["corner"]],
                    "max_point": [hi[1]["temp_c"], hi[1]["vdd_v"], hi[1]["corner"]]}
    return out


def idle_two_word(red: dict) -> dict:
    """Comparable two-word digital totals next to the four-word estimates."""
    out = {}
    for k in ("S_ring5", "S_ring3"):
        analog = red["idle"][f"{k}_total_xt_uw"] - red["idle"]["digital_standby_xt_uw"]
        out[k] = {"analog_uw": analog,
                  "four_word_xt_total_uw": red["idle"][f"{k}_total_xt_uw"],
                  "two_word_xt_total_uw": analog + IDLE2_DIGITAL_XT_UW,
                  "two_word_measured_view_total_uw": analog + IDLE2_DIGITAL_MEAS_UW}
    out["source_record"] = "20261203-170822-4eb71307"
    return out


# ---------------------------------------------------------------------------
# rendering
# ---------------------------------------------------------------------------
def render_body(rows, red, ctrl_j, ctrl_sc, extra, *, reuses_archive: bool) -> str:
    e = red
    V, WS, SM = extra["verdicts"], extra["ring3_window_sensitivity"], extra["swing_matched"]
    CE, I2 = extra["control_envelope"], extra["idle_two_word"]
    mismatch = extra["mismatch_corners"]
    BC = extra["bench_conditions"]
    AC, SI, FR = extra["ring3_accumulation_check"], extra["sampler_inventory"], extra["sampling_frequency_range"]
    if not BC["buffer_output_open"] or BC["period_crossings_windowed"] \
            or not BC["sc3_points_period_ends_before_settle"]:
        # the prose below states these three bench conditions as facts
        raise ReductionError("bench_conditions changed: the stated open-output / early-window text needs a new interpretation")
    def ns(x):
        return f"{x*1e9:.3f} ns"
    def pt(w):
        return format_point(w["point"])
    L: list[str] = []
    A = L.append
    pct = lambda x: f"{x:+.2%}"

    current = "ee_review_evidence" in extra
    if current:
        review = extra["ee_review_evidence"]
        A("## EE review — disposition and limits of the evidence")
        A("")
        origin = ("This interpretation replays the same 39 archived units and adds no new simulation."
                  if reuses_archive else f"This record reports a newly submitted batch of {len(rows)} units.")
        A("The operator rejected the 50 kbps rate amendment on 2026-12-20 "
          "([PR #620 ruling](https://github.com/2AMLogic/sky130-trng/pull/620#issuecomment-7902480091)). "
          "The >1 Mbps target remains unmet. The 20 µs interval is a historical operating "
          f"point. {origin} The following model calculations diagnose the study's assumptions. "
          "No validated entropy, usable three-stage rate, or physical clock ceiling follows from them.")
        A("")
        A("### Jitter accumulation and model clock")
        A("")
        A("For independent period errors the raw variance ratio σ₈²/(8σ₁²) should be near one "
          "under the committed estimator. Across the historical 27-point five-stage grid it ranges "
          f"from {review['historical_ring5_accumulation']['min_ratio']:.3f} "
          f"({format_point(review['historical_ring5_accumulation']['min_point'])}) to "
          f"{review['historical_ring5_accumulation']['max_ratio']:.3f} "
          f"({format_point(review['historical_ring5_accumulation']['max_point'])}). "
          "The same estimator gives the following two scenarios at N = 4. The scaled column "
          "is a sensitivity calculation assuming the eight-period variance ratio persists "
          "to the sample interval. That assumption has no long-window testbench result.")
        A("")
        A("| Five-stage input | raw variance ratio | Q at 20 µs | Q if ratio persisted | Model max clock (M·Q_H0) | Model clock if ratio persisted |")
        A("|---|---:|---:|---:|---:|---:|")
        for value in review["clock_sensitivity"].values():
            A(f"| {format_point(value['point'])} | {value['sigma8_variance_ratio']:.3f} | "
              f"{value['q_at_operating_point']:.6f} | {value['q_if_ratio_persisted']:.6f} | "
              f"{value['model_clock_hz']/1e3:.2f} kHz | "
              f"{value['model_clock_hz_if_ratio_persisted']/1e3:.2f} kHz |")
        A("")
        A(f"The model's un-margined Q_H0 is {review['model_q_h0']:.6f}. At the historical "
          "ss point the scaled Q falls below even that threshold. The four-ring model clock "
          "even without scaling is stricter than the nine-point XOR mean-edge-spacing estimate. "
          "The model has a non-physical finite H(0) and no demonstrated validity at these Q values. "
          "A permissible hardware sample clock remains unestablished. DR-0002's historical ss "
          "design input is retained: tt is the minimum of the 12 matched loaded-period points only, "
          "and the unmatched voltages and temperatures could change it. Replacing the input needs "
          "a full covered PVT grid and a decision record. Actual raw min-entropy awaits silicon.")
        A("")
        A("### Three-stage electrical feasibility")
        A("")
        hot = review["hot_buffer"]
        factors = review["same_batch_gain_factors"]
        A(f"At {format_point(hot['point'])} the ring3 node swings only "
          f"{hot['ring3_swing_fraction']:.3f} × Vdd and its open buffer swings "
          f"{hot['buffer3_swing_fraction']:.3f} × Vdd. The buffer currents are "
          f"{hot['buffer3_current_ua']:.2f} µA (ring3) and {hot['buffer5_current_ua']:.2f} µA (ring5), "
          f"or {hot['buffer3_to_ring_current']:.2f} and {hot['buffer5_to_ring_current']:.2f} "
          "times the respective ring currents. The reduced ring swing is consistent with "
          "substantial simultaneous conduction in the buffer. Its output has no demonstrated "
          "usable DFF logic levels. The ideal identical-stage gain requirement 1/cos(π/n) is "
          "2.0 for three stages and 1.236 for five. DR-0002 measures the isolated `ro_stage` "
          "gain at three headline corners. The enabled NAND, actual loaded feedback loop and "
          "margin to loss of oscillation need measurement for the three-stage circuit. "
          "The swing alone does not quantify loop gain.")
        A("")
        A(f"The same-batch ss coefficient ratio factors into a corrected jitter ratio of "
          f"{factors['sigma_ratio']:.3f} squared ({factors['sigma_ratio_squared']:.3f}) and a "
          f"loaded period ratio of {factors['period_ratio']:.3f} cubed ({factors['period_ratio_cubed']:.3f}). "
          f"For equal per-stage delay and independent stage jitter the expected jitter ratio is "
          f"{math.sqrt(3/5):.3f}. The measured three-stage per-stage period is "
          f"{factors['ring3_to_ring5_period_per_stage']:.3f} of the five-stage value. "
          "The extra apparent gain comes from the faster per-stage operating point as well as "
          "the single-draw jitter ratio. The result cannot establish a transferable stage-count "
          "gain when the hot-corner output swing and loaded jitter remain unresolved.")
        A("")
        A("Two-sided sensitivity of the historical S+J arithmetic with the entire 500 µW "
          "budget assigned to the archived, open-output ring and buffer geometry:")
        A("")
        A("| σ₁ multiplier | Model N at 1 Mbps | Model rate at the power cap (kbps) |")
        A("|---|---:|---:|")
        for name, values in review["sigma_sensitivity"].items():
            A(f"| {name.removeprefix('sigma_x')} | {values['n_1mbps']} | "
              f"{values['ring_buffer_model_kbps']:.1f} |")
        A("")
        A("The ring3 power cap comes from a circuit with collapsed swing. Hold its N and rate "
          "as diagnostic arithmetic only. A resized buffer must first demonstrate valid sampled "
          "levels with a clocked DFF at the hot corner and across the covered grid, then its "
          "settled loaded period, jitter and power must be measured together. Independent noise "
          "draws, a noise-off control and a settled long-window draw at both candidate binding "
          "corners must resolve accumulation. Those measurements remain open.")
        A("")

    A("## Baseline control 1: the committed jitter vehicle re-run (statistical sigma, deterministic tbar)")
    A("")
    A(f"Re-run of the committed 5-stage jitter vehicle (`ctrl5`) at -40 C / 1.62 V,")
    A("same deck body (stages, `trnoise` calibration, `tstop`, `.ic`, seed card),")
    A(f"against committed record `{e['control_targets_record']}`. The control is")
    A("two-tier, because ngspice-47's `trnoise` is **not same-seed replayable**:")
    A("three byte-identical decks at `seed=2` (tt) measured 2.7063 / 2.8331 /")
    A("2.9630 ps, i.e. every run is a fresh draw (the idealized one-sigma error of a")
    A("20-sample estimate of independent Gaussian errors is ~16 %; the committed campaign's own re-run")
    A("scatter was ~31 %). So **`tbar` is the deterministic anchor** -- gate")
    A(f"+-{TOL_TBAR_JITTER:.1%} at every corner -- and `sigma_1` is gated statistically:")
    A(f"+-{TOL_SIGMA_BINDING:.0%} at `ss`, the historical operating point’s entropy-binding")
    A(f"corner, and +-{TOL_SIGMA_COARSE:.0%} at the other processes, plus an envelope")
    A("check that the committed value sits inside this build's draw spread.")
    A("")
    A("| corner | `tbar` this run (ns) | committed | dev | `sigma_1` this run (fs) | committed (fs) | dev |")
    A("|---|---|---|---|---|---|---|")
    for c in ("tt", "ss", "ff"):
        r = ctrl_j[c]
        A(f"| `{c}` | {r['this_run_tbar']*1e9:.4f} | {r['committed_tbar']*1e9:.4f} | "
          f"{pct(r['dev_tbar'])} | {r['this_run_sigma_1_raw']*1e15:.1f} | "
          f"{r['committed_sigma_1_raw']*1e15:.1f} | {pct(r['dev_sigma_1'])} |")
    A("")
    inside = [c for c in ("tt", "ss", "ff") if CE[c]["lo_ps"] <= CE[c]["committed_ps"] <= CE[c]["hi_ps"]]
    if reuses_archive:
        A("`tbar` reproduces at the 1e-3 level. For `sigma_1`, **one archived draw per")
        A("process replays from the corner bundle**; the ctrl5 runs are not repeated here.")
    else:
        A("`tbar` reproduces within the deterministic gate. For `sigma_1`, **one new draw per")
        A("process is recorded in the new corner bundle**.")
    A("The envelope check additionally uses the hard-coded `CONTROL_PROBE_PS` values,")
    A("typed from earlier manual runs whose draws are not archived in the bundle and")
    A("do not replay. The check takes the minimum and maximum of those typed draws and")
    A("the archived draw, then pads the minimum by 0.9 and the maximum by 1.1. That 10 %")
    A("padding is a judgement margin, not a derived confidence interval. Envelopes (ps): "
      + "; ".join(f"`{c}` [{CE[c]['lo_ps']:.3f}, {CE[c]['hi_ps']:.3f}] vs committed {CE[c]['committed_ps']:.3f}"
                  for c in ("tt", "ss", "ff")) + f". The committed value falls inside the padded envelope at {len(inside)} of 3 corners. "
      "The control therefore supports replay of the archived draw within a padded gate, "
      "not an independent multi-draw confirmation. Every")
    A("`sigma_1` in this record is a single draw. The idealized estimate for 20")
    A("independent Gaussian period errors is a ~16 % (1 sigma) statistical error;")
    A("one draw cannot calibrate that uncertainty. DR-0002 Sec 6's ~1.5-2x")
    A("injected-level systematic is separate.")
    A("")

    A("## Baseline control 2: the committed swing/current deck re-run (deterministic)")
    A("")
    A("`sc5` re-runs `sim/ro-ring5-swing-and-current/`'s own deck on its own")
    A("4 x 3 grid -- deterministic, no injected sources -- against the four")
    A(f"committed records. Gates: loaded `tbar` and both swing fractions within "
      f"+-{TOL_TBAR_SC:.0%}, supply currents within +-{TOL_CURRENT_SC:.0%}; the "
      "reduction fails closed outside any of them.")
    A("")
    A("| T (C) | Vdd (V) | corner | loaded `tbar` dev | swing_ring dev | swing_buf dev | `i_ring_run` dev | `i_buf` dev |")
    A("|---|---|---|---|---|---|---|---|")
    for key in sorted(ctrl_sc, key=lambda k: json.loads(k)):
        d = ctrl_sc[key]
        t, v, c = json.loads(key)
        A(f"| {t:g} | {v:g} | `{c}` | {pct(d['t0_loaded_s'])} | {pct(d['swing_frac_ring'])} | "
          f"{pct(d['swing_frac_buf'])} | {pct(d['i_ring_run_a'])} | {pct(d['i_buf_a'])} |")
    A("")
    A("The jitter and swing/current decks are schematic-level transistor simulations.")
    A("The archived responses report the scope of each model-library digest in")
    A("`environment.models_lib_sha256_scope` and the executed PDK stamp in")
    A("`environment.remote.worker_environment.pdk`. The controls compare circuit outputs.")
    A("")

    A("## Committed operating point replay (arithmetic control)")
    A("")
    committed = e["committed"]
    chosen_n = committed["n"]
    q_chosen = chosen_n * e["k5"] / (committed["rate_kbps"] * 1e3)
    ss_rate = rate_ceiling_at_n(chosen_n, e["k5"], e["q_required"]) / 1e3
    ring5 = e["ring5"]
    matched_rate = rate_ceiling_at_n(chosen_n, ring5["k"], e["q_required"]) / 1e3
    A(f"The historical five-stage ss / −40 °C / 1.62 V input from `{e['op_record']}` "
      f"gives k = {e['k5']:.5f} s⁻¹. At {chosen_n} rings and 20 µs, Q = {q_chosen:.6g} "
      f"and H(Q) = {h_from_q(q_chosen):.4f} bit/sample. At zero jitter the same function "
      f"gives H(0) = 1 − 4/(π² ln 2) = {h_from_q(0):.3f}, although a known-phase "
      "oscillator sampled deterministically has zero entropy. Its validity at this Q "
      "and for sampled XOR has yet to be established. H and every rate or ring count "
      "derived from it in this study are sizing estimates.")
    A("")
    A(f"At the sizing threshold M·Q_H0 = {e['q_required']:.6g}, the historical ss "
      f"coefficient gives {ss_rate:.2f} kbps at N = {chosen_n}. Across {ring5['matched_points']} "
      f"matched points, the lowest coefficient is {ring5['k']:.5f} s⁻¹ at "
      f"{format_point(ring5['binding_corner'])}, giving {matched_rate:.2f} kbps "
      f"at N = {chosen_n}. The {'historical operating point of' if current else 'proposed'} {committed['rate_kbps']:g} kbps is "
      f"{RATE_1MBPS / (committed['rate_kbps'] * 1e3):g}× below 1 Mbps.")
    A("")
    A(f"The historical arithmetic gives {committed['n_min_entropy_1mbps_ring5']} "
      f"rings at 1 Mbps and **{committed['ceiling_kbps']:.2f} kbps** at "
      f"N = {committed['n_max_combine']}. Both this estimate and the three-stage "
      f"**{e['ring3']['ceiling_kbps']:.1f} kbps** estimate use mean edge spacing "
      "and nine matched points from an isolated rail-to-rail XOR pulse test with "
      "8 ps edges. Asynchronous edges can be closer than the mean. Establishing "
      "a physical rate ceiling requires measuring how pulse loss affects sampled "
      "entropy with the actual buffered waveforms.")
    A("")

    A("## Lever J: the 3-inversion ring, measured two ways")
    A("")
    A("`ring3` = `ro_nand2` + 2 `ro_stage`: the fastest odd-stage-count ring this")
    A("cell set supports (2 inversions cannot oscillate). Jitter/swing from the")
    A("noise vehicle; **loaded period, per-ring supply current and buffered swing")
    A("from the deterministic `sc3` deck** (the committed swing/current method,")
    A("buffer-load included). All ring3 Q estimates, ring counts and rates use one")
    A("20-period bare-ring jitter draw per corner. They assume that adding the buffer")
    A("preserves period jitter despite the change in edge slew, and that ring5's")
    A("noise-off floor (0.646 ps at tt / 27 C / 1.80 V) applies to ring3 at each")
    A("corner. Loaded ring3 jitter and its noise-off floor are unmeasured.")
    A("")
    comparison = extra["baseline_comparison"]
    historical_pdk = comparison["historical_ring5_pdk"][:8]
    A(f"All 12 gain ratios divide three-stage Q from this batch (`{comparison['study_pdk']}`) "
      f"by five-stage Q from the historical jitter and loaded-period records (open_pdks `{historical_pdk}`) "
      "at the same process, voltage and temperature.")
    A("")
    A("| T (C) | Vdd (V) | corner | `tbar` unloaded (ns) | `T_0` loaded (ns) | `sigma_1` corr (ps) | swing ring (det) | swing buf | `i_ring`+`i_buf` (uA) | `Q_ring` | vs historical ring5 |")
    A("|---|---|---|---|---|---|---|---|---|---|---|")
    for p in e["ring3"]["points"]:
        A(f"| {p['temp_c']:g} | {p['vdd_v']:g} | `{p['corner']}` | {p['tbar_unloaded_s']*1e9:.4f} | "
          f"{p['t0_loaded_s']*1e9:.4f} | {p['sigma_1_corrected_s']*1e12:.4f} | "
          f"{p['swing_ring_det']:.3f} | {p['swing_buf_det']:.3f} | "
          f"{(p['i_ring_run_a']+p['i_buf_a'])*1e6:.2f} | {p['q_ring_1us']:.3e} | "
          f"{p['q_gain_vs_ring5']:.2f}x |")
    A("")
    A(f"- At ss / -40 C / 1.62 V, the model estimates "
      f"**{e['ring3']['q_gain_vs_ring5_binding']:.2f}x** the five-stage ring's "
      f"historical per-ring `Q` at the lowest modeled Q among the 12 ring3 points. "
      f"Using the same-batch five-stage jitter (`ctrl5`) and loaded period (`sc5`) instead, "
      f"the three- and five-stage coefficients σ₁²/T₀³ are {e['k3']:.3f} and "
      f"{comparison['batch_ring5_k']:.3f} s⁻¹, a ratio of **{comparison['gain_vs_batch_ring5']:.2f}x**. "
      "With one draw per ring and baseline, these ratios cannot separate stage count, draw variation "
      "and differences between PDK revisions. The stage-count law predicts "
      f"{e['ring3']['law_gain']:.2f}x. The single draw leaves the size of the "
      "gain uncertain. Under the entropy model, `N_min_entropy(1 Mbps)` drops from "
      f"{e['ring5']['n_min_entropy_1mbps']} to "
      f"**{e['ring3']['n_min_entropy_1mbps']}**.")
    hot_q = next(p for p in e["ring3"]["points"]
                 if (p["temp_c"], p["vdd_v"], p["corner"]) == tuple(WS["point"]))
    A(f"- **Window sensitivity of the hot-corner ratio.** The {hot_q['q_gain_vs_ring5']:.2f}x ring3/ring5 "
      f"`Q` ratio at ff / 125 C / 1.98 V rests on one 20-period draw. The first counted period is "
      f"{WS['first_period_s']*1e12:.2f} ps against a {WS['mean_period_s']*1e12:.2f} ps mean. The sample "
      f"standard deviation of the {WS['n_periods']} periods is {WS['sample_sd_all_s']*1e12:.3f} ps, and "
      f"{WS['sample_sd_drop3_s']*1e12:.3f} ps after dropping the first three. That ratio is not settled and "
      "was not re-drawn after settling. It does not set the binding corner (ss / -40 C / 1.62 V).")
    A(f"- **Early-window loaded period.** The `sc3` swing and current averages start at "
      f"{ns(BC['settle_from_s'])}, but the two period crossings (`tc3`, `tc11`) carry no window, so "
      f"`T_0` loaded is the mean of eight periods taken from the first crossings after the forced initial "
      f"condition. At {pt(BC['hot_point'])} they fall at {ns(BC['hot_point']['tc3_s'])} and "
      f"{ns(BC['hot_point']['tc11_s'])} ({BC['hot_point']['loaded_period_s']*1e12:.2f} ps). "
      f"{BC['sc3_points_period_ends_before_settle']} of {BC['sc3_points']} `sc3` points complete the period "
      f"measurement before that bound and the rest end within the first {ns(BC['sc3_latest_tc11']['tc11_s'])}; the earliest `tc3` is "
      f"{ns(BC['sc3_earliest_tc3']['tc3_s'])} ({pt(BC['sc3_earliest_tc3'])}) and the latest `tc11` is "
      f"{ns(BC['sc3_latest_tc11']['tc11_s'])} ({pt(BC['sc3_latest_tc11'])}). The `N_max_combine` binding point "
      f"({pt(BC['n_max_combine_binding_point'])}) is measured between {ns(BC['n_max_combine_binding_point']['tc3_s'])} "
      f"and {ns(BC['n_max_combine_binding_point']['tc11_s'])}. Every loaded `T_0`, and so the Q ratios, "
      "`N_min_entropy(1 Mbps)` and `N_max_combine` that use it, is an **early-window estimate**, not "
      "re-measured after settling. The window is the committed swing/current method's own convention "
      "(`sim/ro-ring5-swing-and-current/`); the `sc5` control reproduces that record's loaded period, so it is "
      "inherited, not introduced here.")
    sw = e["ring3"]
    cold, hot = sw["swing_buf_cold"], sw["swing_hot"]
    cold_txt = (f"{cold['n_at_or_above']} of {cold['n_points']} -40 C / 27 C points have a "
                f"buffered output at or above {cold['threshold']:.2f} x Vdd")
    if cold["below"]:
        cold_txt += " (exception: " + "; ".join(
            f"{b['corner']} / {b['temp_c']:g} C / {b['vdd_v']:g} V at {b['swing_buf']:.6f} x Vdd"
            for b in cold["below"]) + ")"
    A(f"- **Swing is the cost**: the minimum measured deterministic ring-node swing "
      f"is **{sw['swing_ring_min']:.3f} x Vdd** at {sw['swing_ring_min_corner']} / "
      f"{sw['swing_ring_min_at']:g} C / {sw['swing_ring_min_vdd']:g} V "
      f"((vmax_ring - vmin_ring) / Vdd of the buffer-loaded `sc3` deck). The like-for-like "
      f"comparison at that point is the matched buffer-loaded `sc5` ring5 deck, "
      f"**{SM['sc5_ring_loaded']:.3f} x Vdd**; DR-0002 Sec 2's {SM['dr0002_unloaded_ring5']:.3f} x Vdd is the "
      "unloaded five-stage jitter vehicle and is not matched. DR-0002 asks for the swing to be "
      "re-measured at a new stage count and sets no pass/fail bar, so none is applied. "
      f"The buffered output's minimum is {sw['swing_buf_min']:.2f} x Vdd. "
      f"Counted from the saved points, {cold_txt}. At the {hot['n_points']} 125 C points ring-node "
      f"swing is {hot['ring_min']:.3f}-{hot['ring_max']:.3f} x Vdd and the buffered "
      f"output {hot['buf_min']:.2f}-{hot['buf_max']:.2f} x Vdd. The deck forces an initial "
      "condition (`.ic`) and runs no sweep toward loss of sustained oscillation, so these "
      "numbers show reduced swing only: **the margin to non-oscillation is unswept and open**. "
      "They are at nominal devices; mismatch and supply noise are not applied. "
      "Whether the swing suffices is not decided here.")
    A(f"- **Mean edge spacing with J alone.** `N_max_combine(ring3)` = "
      f"{e['ring3']['n_max_combine']} (worst {e['ring3']['n_max_combine_worst']['corner']} / "
      f"{e['ring3']['n_max_combine_worst']['temp_c']:g} C / "
      f"{e['ring3']['n_max_combine_worst']['vdd_v']:g} V: loaded `T_0` "
      f"{e['ring3']['n_max_combine_worst']['t0_loaded_s']*1e9:.3f} ns vs `w_90` "
      f"{e['ring3']['n_max_combine_worst']['w90_s']*1e12:.1f} ps, giving "
      f"T₀/(2 w₉₀) = {e['ring3']['n_max_combine_worst']['n_max_combine']:.2f} before rounding down). "
      "Asynchronous edges can arrive closer together than their mean spacing. "
      f"The **{e['ring3']['ceiling_kbps']:.1f} kbps** model estimate covers the nine "
      "matched width points. The XOR bench drives rail-to-rail pulses with 8 ps edges. "
      "All three 125 C points lack width data for the actual buffered waveform. Sustained raw throughput "
      "would require buffered-waveform and sampled-entropy measurements.")
    A("")
    A(f"The {e['ring5_pvt_fit']['points']}-point fit varies process, voltage and "
      "temperature on one five-stage geometry. The log-log slope of corrected "
      f"`sigma_1` against unloaded period is {e['ring5_pvt_fit']['alpha']:.3f} "
      f"(R² = {e['ring5_pvt_fit']['r2']:.3f}). Both stage-count decks fix device "
      "width and length. The direction and size of a width or length change on "
      "jitter, per-ring Q and combining bandwidth remain unknown.")
    A("")
    A("The decks use ideal DC supplies. Applying the stage-count result on "
      "hardware requires evidence at the ring pins for DC error, slow droop and "
      "RF ripple near the new ring frequencies. Proposed DR-0012 calls for "
      "margin below the five-stage ss droop exhaustion point (3.93 mV) and "
      "separate RF lock, bias and Q checks. These runs establish neither a "
      "ring3 supply tolerance nor a regulator or filter that meets it.")
    A("")

    A("## Lever S: sample-before-combine, and S+J")
    A("")
    A("One `sampler_dff` per ring (the `ring_bit` taps `sampler_core.spice` already")
    A("instantiate), XOR taken digitally after sampling: `N_max_combine` no longer")
    A("applies and `N` is set by the entropy law alone. The rows that bind become")
    power = e["power"]
    A("power, area, idle and lock proximity. Peak per-ring power is the maximum of "
      "Vdd × (ring current + buffer current) across the measured corners for each topology. "
      "Array estimates multiply one geometry’s power and jitter coefficient σ₁²/T₀³ by N. "
      "The committed array staggers starvation widths from 0.42 to 0.48 µm for period spacing "
      "(`design/sampler_core.spice`). Applying the estimates to a detuned array assumes equal "
      "coefficients across widths. Per-width power and jitter remain unmeasured.")
    A("")
    A(f"Across {ring5['matched_points']} matched five-stage points, option S has its lowest "
      f"`k = sigma_1^2/T_0_loaded^3` at {format_point(ring5['binding_corner'])}. "
      f"Corrected jitter of {ring5['sigma_1_corrected_s']*1e12:.5f} ps and a loaded period of "
      f"{ring5['t0_loaded_s']*1e9:.6f} ns give {ring5['k']:.5f} 1/s. "
      "This coefficient sets the five-stage ring count and modeled rate below.")
    A("")
    for family in ("ring5", "ring3"):
        peak = power[f"{family}_peak_power"]
        A(f"- {family} draws {peak['per_ring_uw']:.2f} uW per ring and buffer "
          f"({peak['per_ring_ua']:.2f} uA) at {pt(peak)}.")
    A("")
    A("| option | N @ 1 Mbps | modeled raw rate | ring + buffer active power | analog area estimate | idle estimate (four-word digital) | modeled period gaps < 2% (ring5 ff inputs) |")
    A("|---|---|---|---|---|---|---|")
    for label, n, area_key, pow_uw, model_key in (
        ("S (ring5)", ring5['n_min_entropy_1mbps'], "S_ring5", power['S_uw'], "S_ring5"),
        ("S+J (ring3)", e['ring3']['n_min_entropy_1mbps'], "S_ring3", power['SJ_uw'],
         "S_ring3_hypothetical_from_ring5_ff"),
    ):
        area = e['area'][area_key]
        idle_uw = e['idle'][f"{area_key}_total_uw"]
        idle_xt = e['idle'][f"{area_key}_total_xt_uw"]
        model = e["lock"][model_key]
        scope = "unmeasured for ring3. A hypothetical transfer from ring5 ff gives " if area_key == "S_ring3" else ""
        pairs = model["expected_pairs_within_2pct_unspaced"]
        adjacent = model["adjacent_gaps_below_2pct"]
        spacing = model["adjacent_spacing_in_span"]
        gap = f" ({spacing - 1:.4%} gap)" if spacing is not None else ""
        A(f"| {label} | {n} | 1 Mbps | {pow_uw/1e3:.2f} mW ({pow_uw/ROW_ACTIVE_UW:.1f}x row) | "
          f"{area['macro_density_um2']/1e6:.3f} mm2 ({area['macro_density_um2']/ROW_AREA_UM2:.2f}x row) | "
          f"{idle_uw:.0f} uW ({idle_xt:.0f} uW x-T; two-word {I2[area_key]['two_word_xt_total_uw']:.0f} uW x-T) | {scope}~{pairs:.0f} expected pairs (unspaced), {adjacent} adjacent under equal log spacing{gap} |")
    A("")
    RATE_TRIPLET = " / ".join(f"{k:,.0f}" for k in (
        e["ring_power_bound"]["rate_kbps_ring3"],
        e["draw_sensitivity"]["sigma_x1.5"]["ring_power_bound_kbps"],
        e["draw_sensitivity"]["sigma_x2"]["ring_power_bound_kbps"]))
    A(f"- **Active power.** Allocating the full budget to rings and buffers permits "
      f"`N_power` = {e['power']['n_power_row_ring5']} rings (ring5) / "
      f"{e['power']['n_power_row_ring3']} (ring3) under the 500 uW row "
      f"(array-level anchor at N = 4, ff / 125 C / 1.98 V: "
      f"{e['power']['array125_anchor_uw']:.1f} uW, DR-0010 note R3). The "
      "bound excludes sampler, clock, digital XOR and other block power. "
      "Residual array overhead after removing the analog XOR is unmeasured. "
      f"**Open buffer output.** In all {BC['buffer_output_decks_checked']} `sc3`/`sc5` decks the buffer "
      "output node drives no other element (no load capacitance, no sampler), so `i_buf` "
      "and the buffered swing are those of an unloaded buffer. The proposed topology puts a `sampler_dff` "
      "input on that node through clocked transistors. The archive measures only the open-output case, so the "
      "loaded currents, swing and rate, and the direction of their error, are **unknown**: "
      f"the ring+buffer currents and every figure derived from them (`N_power`, the {RATE_TRIPLET} kbps bounds, "
      "the S and S+J power totals) and the buffered-swing counts hold for an open buffer output only. "
      "Applying any of these numbers to the proposed circuit needs a matched measurement with the clocked DFF.")
    A(f"- **Sampler inventory.** The area rows below count N sampler DFFs; the standby rows count "
      f"N+2, because the committed core has two further DFFs that sample the analog XOR and generate "
      f"`raw_valid` (`design/sampler_core.spice:26-27`). These are distinct scenarios: which of the two "
      f"functions survive digital combining is not decided here. The difference is "
      f"{SI['extra_dff_standby_uw']:.3f} µW of standby or {SI['extra_dff_area_um2']/1e6:.6f} mm² of "
      "estimated area under this study's coefficients.")
    A(f"- **Area.** The estimates count a ring, buffer and sampler DFF per ring "
      f"at the sampler-core density of {e['area']['macro_um2_per_device']:.1f} "
      "um2/device. Giving these devices the entire area target would allow "
      f"{e['area']['n_analog_only_ring5']} ring5 or {e['area']['n_analog_only_ring3']} "
      "ring3 instances. At the ring3 power cap, the analog estimate is "
      f"{e['area']['ring3_analog_um2_at_power_cap']/1e6:.6f} mm². The "
      f"four-word digital macro alone occupies {DIGITAL_MACRO_MM2:.5f} mm² against the "
      "0.05 mm² whole-block target (`layout/trng_whole/report.json` at "
      "`7b5b48ca`); the drawn two-word footprint has not been measured. Additional digital parity, clock and supply routing, and "
      "pad area have no floorplan for either S option.")
    ring3_idle_ua = next(r["i_ring_stop_a"] * 1e6 for r in rows if r["config"] == "sc3"
                      and (r["corner"], r["temp_c"], r["vdd_v"]) == ("ff", 125, 1.98))
    idle = e["idle"]
    n_1mbps_ring3 = e["ring3"]["n_min_entropy_1mbps"]
    delta_uw = n_1mbps_ring3 * 1.98 * (idle["per_ring_ua_125c"] - ring3_idle_ua)
    A(f"- **Idle power.** At ff / 125 C / 1.98 V the model uses ring5's "
      f"{idle['per_ring_ua_125c']:.3f} µA per stopped ring for both topologies. "
      f"The sc3 deck gives {ring3_idle_ua:.3f} µA. The substitution adds {delta_uw:.1f} µW "
      f"at {n_1mbps_ring3} rings. The {idle['per_dff_ua_125c']:.3f} µA per DFF "
      "allocates the survey's remaining array leakage, including buffer and XOR leakage. "
      f"The table uses {idle['digital_standby_uw']:.1f} µW for the digital measured view "
      f"and {idle['digital_standby_xt_uw']:.1f} µW for its 125 C extrapolation. "
      f"With the four-word digital estimate, {'only S' if V['idle_xt_S_over_limit'] and not V['idle_xt_SJ_over_limit'] else ('both S and S+J' if V['idle_xt_S_over_limit'] else ('only S+J' if V['idle_xt_SJ_over_limit'] else 'neither S nor S+J'))} "
      f"exceed{'s' if (V['idle_xt_S_over_limit'] != V['idle_xt_SJ_over_limit']) else ''} 200 µW at the extrapolated corner. "
      f"The comparable two-word totals (digital {IDLE2_DIGITAL_XT_UW:.4f} µW extrapolated, "
      f"{IDLE2_DIGITAL_MEAS_UW:.4f} µW measured view; `sim/ro-array-idle-leakage/records/{I2['source_record']}`, "
      f"same analog assumptions) are **{I2['S_ring3']['two_word_xt_total_uw']:.2f} µW for S+J** and "
      f"**{I2['S_ring5']['two_word_xt_total_uw']:.2f} µW for S** extrapolated "
      f"({I2['S_ring3']['two_word_measured_view_total_uw']:.1f} and {I2['S_ring5']['two_word_measured_view_total_uw']:.1f} µW "
      "in the measured view). Whole-block idle compliance is open.")
    A(f"- **Lock proximity.** The table uses the nominal five-stage span "
      f"({mismatch['ff']['span']:.4f}×) and pooled period spread ({mismatch['ff']['pooled_sigma_pct']:.2f}%) "
      "at ff / −40 °C / 1.98 V. With a minimum 2% gap, the five-stage packing limits are "
      + ", ".join(f"{mismatch[c]['n_at_2pct']} at {c} / {mismatch[c]['temp_c']:g} °C / "
                  f"{mismatch[c]['vdd_v']:.2f} V" for c in ("ff", "ss", "tt"))
      + f". In {mismatch['ff']['draws_with_gap_below_2pct']} of {mismatch['ff']['valid_four_ring_draws']} "
      "valid four-ring mismatch draws at ff, at least one adjacent period ratio fell below 1.02. "
      "Physical injection locking remains undetermined. Both the ring3 tuning span and mismatch spread are unmeasured.")
    A("")
    A("### New failure modes of sample-before-combine (stated per acceptance criterion)")
    A("")
    tcq_lo, tcq_hi = e["anchors"]["tcq_pex_range_s"]
    A("- **Per-sampler metastability**: each ring is sampled asynchronously at "
      "1 MHz against a 1/T_0 of "
      f"{FR['sc3']['min_hz']/1e9:.3f}-{FR['sc3']['max_hz']/1e9:.3f} GHz (ring3) / "
      f"{FR['sc5']['min_hz']/1e9:.3f}-{FR['sc5']['max_hz']/1e9:.3f} GHz (ring5), "
      f"each over {FR['sc3']['n_points']} archived points as 8/(tc11 - tc3), an early-window measurement "
      f"of the ring node. Post-layout `tcq` is {tcq_lo*1e9:.3f}-{tcq_hi*1e9:.3f} ns (`sim/post-layout-sampler-dff/`); "
      "no committed record measures the metastability resolution time constant "
      "or MTBF -- **unmeasured**. The mechanism is not new (today's single raw "
      "tap is already an async sample of `xo`); its multiplicity scales xN.")
    A("- **Per-sampler offset.** The five-stage mismatch records vary the sampler threshold and "
      "measure duty at the analog XOR output. For 11 independent bits with the same duty p, "
      "the absolute parity bias is |1−2p|¹¹/2. The following examples use the displayed duty endpoints.")
    for c in ("ff", "ss"):
        corner = mismatch[c]
        low, high = (round(p, 4) for p in corner["duty_range"])
        bias = max(abs(1 - 2 * p) ** 11 / 2 for p in (low, high))
        A(f"  - {c} / {corner['temp_c']:g} °C / {corner['vdd_v']:.2f} V "
          f"(`{corner['record']}`) gives offset σ {corner['offset_mv']['sigma']:.1f} mV "
          f"(range {corner['offset_mv']['min']:.1f} to {corner['offset_mv']['max']:.1f} mV), "
          f"sampler-only duty {low:.4f}–{high:.4f} and maximum modeled bias {bias:.2e}.")
    A("  The ff example falls below 10⁻⁷. Both examples use post-XOR duty. "
      "The proposed per-ring DFF input biases and their correlations remain unmeasured. "
      "The sc3/sc5 responses contain ring-node duty measurements for #221.")
    A("- **Correlated sampling instants**: one shared `clk` means sample-instant "
      "jitter enters every ring's sampled phase as a common-mode term "
      "(+/- sigma_clk/T_0,i of a period per ring); the entropy law credits each "
      "ring only its own accumulated jitter. The derate is **unmeasured** -- no "
      "committed record characterizes the sample clock's jitter (it is an "
      "off-block input).")
    tightest = min(mismatch, key=lambda c: mismatch[c]["n_at_2pct"])
    A(f"- **Ring-to-ring lock proximity.** The tightest nominal five-stage limit is "
      f"{mismatch[tightest]['n_at_2pct']} rings at {tightest}. Larger arrays must have at least one "
      "gap below 2% at that corner. Applying this test to ring3 requires its own tuning span (#221).")
    A("")

    A("## The three rows together, and the conclusion")
    A("")
    bound = e['ring_power_bound']
    area = e['area']
    A("| option | entropy sizing model at 1 Mbps | active power (< 500 uW) | whole-block area (< 0.05 mm²) | raw-rate sizing estimate |")
    A("|---|---|---|---|---|")
    core_rows = comparison["sampler_core_20us"]
    core_power = ", ".join(
        f"{row['schematic_uw']:.1f}/{row['extracted_uw']:.1f} µW at {row['temp_c']:+d} °C"
        for row in core_rows)
    failed = any(row[leg] >= ROW_ACTIVE_UW for row in core_rows for leg in ("schematic_uw", "extracted_uw"))
    reading = extra.get("sampler_port_reading")
    if reading:
        legs = [row[leg] for row in core_rows for leg in ("schematic_uw", "extracted_uw")]
        sampler_text = (
            f"In the hot extracted run the port named `raw_valid` read "
            f"{1e3 * reading['raw_valid_port']['v']:.3f} mV: the committed PEX library puts that name "
            f"on the sampler whose D is `{reading['raw_valid_port']['d_net']}` (a captured LOW), and the "
            f"`vdd`-tied sampler drives `{reading['vdd_tied_sampler_port']['port']}`, which read "
            f"{reading['vdd_tied_sampler_port']['v']:.3f} V (DR-0021, #865). "
            f"{sum(v > ROW_ACTIVE_UW for v in legs)} of {len(legs)} legs exceed {ROW_ACTIVE_UW:g} µW "
            "and count as failures. ")
    else:
        hot = next(row for row in core_rows if row["temp_c"] == HOT_TEMP_C)
        other_exceedances = sum(
            row[leg] > ROW_ACTIVE_UW
            for row in core_rows for leg in ("schematic_uw", "extracted_uw")
            if (row["temp_c"], leg) != (HOT_TEMP_C, "extracted_uw")
        )
        sampler_text = (
            f"During the hot extracted run, raw_valid measured {1e3 * hot['extracted_raw_valid_v']:.3f} mV "
            f"after capture with the D input tied high. Of the other three legs, "
            f"{other_exceedances} independently exceed {ROW_ACTIVE_UW:g} µW. ")
    A(f"| committed (ring5, analog XOR) | combining prevents 1 Mbps in the model | "
      f"**{'FAIL' if failed else 'within budget for core alone'}** at N = 4, Tₛ = 20 µs. "
      f"Sampler core, schematic/extracted at ff / 1.98 V: {core_power}. "
      f"{sampler_text}"
      f"The separate {power['array125_anchor_uw']:.0f} µW hot array figure counts rings already in these totals. | unmet "
      f"(four-word block, {COMMITTED_WHOLE_MM2:.6f} mm² placed; two-word footprint unmeasured) | {e['committed']['ceiling_kbps']:.1f} kbps "
      f"using historical ss jitter and the nine-point mean-spacing model (N = 6). "
      f"At N = {chosen_n}, the matched-grid estimate is {matched_rate:.2f} kbps and "
      + ("50 kbps remains a historical operating point. |" if current else "50 kbps is proposed. |"))
    A(f"| J only (ring3, analog XOR) | mean-spacing model falls below 1 Mbps | whole-block power "
      f"unmeasured | four-word digital macro exceeds target; two-word footprint unmeasured | {e['ring3']['ceiling_kbps']:.0f} "
      f"kbps estimated from mean edge spacing over nine matched width points (N = {e['ring3']['n_max_combine']}) |")
    for label, n, active_uw, analog, rate, n_power in (
        ("S only (ring5)", ring5['n_min_entropy_1mbps'], power['S_uw'],
         area['S_ring5'], bound['rate_kbps_ring5'], power['n_power_row_ring5']),
        ("S+J (ring3)", e['ring3']['n_min_entropy_1mbps'], power['SJ_uw'],
         area['S_ring3'], bound['rate_kbps_ring3'], power['n_power_row_ring3']),
    ):
        A(f"| {label} | requires N = {n} | rings and buffers alone draw "
          f"{active_uw/1e3:.2f} mW at N = {n} | {analog['macro_density_um2']/1e6:.3f} "
          f"mm² analog estimate at N = {n}, plus digital and routing | "
          f"{rate:.2f} kbps at N = {n_power} (ring + buffer power limit) |")
    A("")
    A("The committed sampler-core totals include the four ring rails and shared VDD "
      "(buffers, XOR and samplers). DR-0021 retains the strict whole-block power target. "
      "The 20 µs simulation reports are "
      + " and ".join(f"[{r['temp_c']:+d} °C](../../../{r['report']}) (`{r['pdk']}`)" for r in core_rows) + ".")
    A("")
    ds = e["draw_sensitivity"]
    sc = V["scales"]
    def cross_txt(name):
        return ("crosses 1 Mbps" if sc[name]["crosses_1mbps_at_power_cap"] else "stays below 1 Mbps")
    A(("**Negative result for the tested geometry (diagnostic arithmetic).** " if current else "**Negative result.** ")
      + f"At 1 Mbps the S+J entropy model requires "
      f"{e['ring3']['n_min_entropy_1mbps']} rings. At {pt(power['ring3_peak_power'])} their "
      f"rings and buffers alone draw {power['SJ_uw']/1e3:.2f} mW, "
      f"which fails the < {ROW_ACTIVE_UW:g} uW block target. Allocating that entire budget to the measured "
      f"peak power per ring and buffer permits {power['n_power_row_ring3']} rings "
      f"({V['ring3_power_cap_ring_buffer_uw']:.1f} uW for rings and buffers). At that count "
      f"the {'historical model result' if current else 'conditional upper bound'} is **{bound['rate_kbps_ring3']:.0f} kbps** for "
      f"this jitter draw, {ds['sigma_x1.5']['ring_power_bound_kbps']:.0f} kbps for a "
      f"1.5x `sigma_1` ({ds['sigma_x1.5']['n_1mbps']} rings needed at 1 Mbps; {cross_txt('sigma_x1.5')}) and "
      f"{ds['sigma_x2']['ring_power_bound_kbps']:.0f} kbps for a 2x `sigma_1` "
      f"({ds['sigma_x2']['n_1mbps']} rings needed; {cross_txt('sigma_x2')}), the upper end of DR-0002 Sec 6's "
      "1.5-2x uncertainty. The power shortfall assumes the bare-ring jitter and ring5 floor transfer; "
      + ("at the 2x endpoint the rings-and-buffers model reaches 1 Mbps"
         if sc['sigma_x2']['crosses_1mbps_at_power_cap'] else
         "even at the 2x endpoint the rings-and-buffers model stays below 1 Mbps")
      + ", while whole-block power, swing and usable rate still need evidence. "
      "Whole-block rate feasibility remains "
      "unestablished. There is no S+J floorplan. Measured ring3 swing is "
      f"{sw['swing_ring_min']:.3f} x Vdd at minimum (ring node, buffer-loaded; the matched ring5 deck gives "
      f"{SM['sc5_ring_loaded']:.3f} x Vdd at the same point) and "
      f"{sw['swing_buf_min']:.2f} x Vdd (buffered output). Margin to loss of oscillation is unswept. "
      "Two bench conditions sit under these figures: the buffer output is open in the swing/current decks "
      "(currents and buffered swing are for an unloaded buffer; the loaded values and the direction of the "
      "error are unknown), and the loaded period is an early-window estimate ("
      f"{BC['sc3_points_period_ends_before_settle']} of {BC['sc3_points']} `sc3` points end their crossings before the "
      f"{ns(BC['settle_from_s'])} settling bound used for swing and current).")
    A("")
    A("Every entropy figure here is simulation-derived and provisional until "
      "silicon; every `sigma_1` is a single draw (idealized ~16 % 1-sigma error for 20 "
      "independent Gaussian period errors, not a calibrated figure) beside DR-0002 "
      "Sec 6's ~1.5-2x injected-level systematic, so every N and rate ceiling "
      "inherits both. The 1 us Q and every longer-window rate assume independent accumulation "
      "from the 20-period draw. "
      f"At {pt({'point': AC['point']})}, the 20 periods span {ns(AC['span_s'])}; raw sigma_1 is "
      f"{AC['sigma_1_raw_s']*1e12:.3f} ps and sigma_8 is {AC['sigma_8_raw_s']*1e12:.3f} ps, against "
      f"sqrt(8) x sigma_1 = {AC['sqrt8_sigma_1_s']*1e12:.3f} ps for independent accumulation. "
      "One draw cannot calibrate the accumulation law out to 1 us, so the rate figures are conditional on that model.")
    A("")
    return "\n".join(L)


# ---------------------------------------------------------------------------
# commands
# ---------------------------------------------------------------------------
def load_reqdir(reqdir):
    reqdir = Path(reqdir)
    chunks, missing = load_request_dir(reqdir)
    if missing:
        raise ReductionError(f"refused/failed requests present: {[m[0] for m in missing]}")
    rows = load_verified_rows(
        chunks,
        netlist_path=lambda n: reqdir / n / "netlist.cir",
        request_path=lambda n: reqdir / n / "request.json",
    )
    return chunks, rows


def baseline_comparison(rows, red, worker_pdk_stamp):
    point = tuple(red["ring3"]["binding_corner"])
    binding = {r["config"]: r for r in rows if key_of(r["temp_c"], r["vdd_v"], r["corner"]) == point}
    control_k = binding["ctrl5"]["sigma_1_corrected"] ** 2 / binding["sc5"]["t0_loaded_s"] ** 3
    core = []
    for temp, tag in ((-40, "m40C"), (125, "125C")):
        directory = CORE_POWER.SLUG / "corners" / f"ts20u-{tag}-1.98V"
        run = CORE_POWER.fleet_run(directory, temp, "20u")
        report = json.loads((directory / "report.json").read_text())
        valid = [m["value"] for m in report["corners"][0]["measurements"]
                 if m["name"] == "x_snap_valid" and m["status"] == "pass" and m["unit"] == "V"]
        if len(valid) != 1 or not _finite_number(valid[0]):
            raise ReductionError(f"{directory.name}: expected one finite x_snap_valid measurement in volts")
        core.append({
            "report": f"sim/post-layout-sampler-core/corners/{directory.name}/report.json",
            "pdk": report["provenance"]["pdk"]["version"], "temp_c": temp,
            "schematic_uw": CORE_POWER.uw(run["schematic"]["total_a"]),
            "extracted_uw": CORE_POWER.uw(run["extracted"]["total_a"]),
            "extracted_raw_valid_v": valid[0],
        })
    return {
        "historical_ring5_pdk": json.loads(CTRL_RECORD.read_text())["pdk"]["installed_commit"],
        "study_pdk": worker_pdk_stamp,
        "batch_ring5_k": control_k, "gain_vs_batch_ring5": red["k3"] / control_k,
        "sampler_core_20us": core,
    }


def sampler_port_reading():
    """Which extracted sampler sits behind each port in the hot 20 us report.

    The archived PEX library renames ports (DR-0021, #865), so the port names
    alone do not say which D input was sampled.
    """
    corners = CORE_POWER.SLUG / "corners"
    plan = json.loads((corners / "ts20u-125C-1.98V-probe" / "plan.json").read_text())
    report = json.loads((corners / "ts20u-125C-1.98V" / "report.json").read_text())
    values = {m["name"]: m["value"] for m in report["corners"][0]["measurements"]}
    d_of = {e["port"]: e["d_net"] for e in plan["sampler_map"]}
    vdd_port = next((port for port, d in d_of.items() if d == "vdd"), None)
    if d_of.get("raw_valid") != "xo" or vdd_port != "ring_bit1":
        raise ReductionError(f"sampler_port_reading: unexpected sampler map {d_of}")
    return {
        "raw_valid_port": {"d_net": d_of["raw_valid"], "v": values["x_snap_valid"]},
        "vdd_tied_sampler_port": {"port": vdd_port, "v": values["x_snap_bit1"]},
    }


def ee_review_evidence(rows, red):
    """Stress the sizing law with the archived short-window data.

    These ratios describe individual draws, not a calibrated accumulation
    law or evidence that the model applies at the sampler's time scale.
    """
    grid = load_ring5_grid()
    ratios = {
        key_of(r["temp_c"], r["vdd_v"], r["corner"]):
        r["sigma_8_raw"] ** 2 / (8 * r["sigma_1_raw"] ** 2)
        for r in grid
    }
    n = red["committed"]["n"]
    q_required = red["q_required"]
    rate = red["committed"]["rate_kbps"] * 1e3
    scenarios = {}
    for name, point, k in (
        ("historical_ss", (-40.0, 1.62, "ss"), red["k5"]),
        ("matched_min", tuple(red["ring5"]["binding_corner"]), red["ring5"]["k"]),
    ):
        ratio = ratios[point]
        q = n * k / rate
        scenarios[name] = {
            "point": list(point), "sigma8_variance_ratio": ratio,
            "q_at_operating_point": q, "q_if_ratio_persisted": q * ratio,
            "model_clock_hz": rate_ceiling_at_n(n, k, q_required),
            "model_clock_hz_if_ratio_persisted": rate_ceiling_at_n(n, k * ratio, q_required),
        }
    minimum, maximum = min(ratios, key=ratios.get), max(ratios, key=ratios.get)
    binding3 = tuple(red["ring3"]["binding_corner"])
    binding = {r["config"]: r for r in rows
               if key_of(r["temp_c"], r["vdd_v"], r["corner"]) == binding3}
    jitter_ratio = binding["ring3"]["sigma_1_corrected"] / binding["ctrl5"]["sigma_1_corrected"]
    period_ratio = binding["sc5"]["t0_loaded_s"] / binding["sc3"]["t0_loaded_s"]
    hot = {r["config"]: r for r in rows
           if key_of(r["temp_c"], r["vdd_v"], r["corner"]) == HOT_KEY}
    sensitivity = {}
    for scale in (0.5, 0.7, 1.0, 1.5, 2.0):
        k = red["k3"] * scale ** 2
        sensitivity[f"sigma_x{scale:g}"] = {
            "n_1mbps": entropy_n(k, q_required, RATE_1MBPS),
            "ring_buffer_model_kbps": rate_ceiling_at_n(red["power"]["n_power_row_ring3"], k, q_required) / 1e3,
        }
    return {
        "model_q_h0": q_required / MARGIN_M,
        "clock_sensitivity": scenarios,
        "historical_ring5_accumulation": {
            "points": len(ratios), "min_point": list(minimum), "min_ratio": ratios[minimum],
            "max_point": list(maximum), "max_ratio": ratios[maximum],
        },
        "same_batch_gain_factors": {
            "sigma_ratio": jitter_ratio, "sigma_ratio_squared": jitter_ratio ** 2,
            "period_ratio": period_ratio, "period_ratio_cubed": period_ratio ** 3,
            "ring3_to_ring5_period_per_stage": 5 / (3 * period_ratio),
        },
        "hot_buffer": {
            "point": list(HOT_KEY), "ring3_swing_fraction": hot["sc3"]["swing_frac_ring"],
            "buffer3_swing_fraction": hot["sc3"]["swing_frac_buf"],
            "buffer3_current_ua": hot["sc3"]["i_buf_a"] * 1e6,
            "buffer5_current_ua": hot["sc5"]["i_buf_a"] * 1e6,
            "buffer3_to_ring_current": hot["sc3"]["i_buf_a"] / hot["sc3"]["i_ring_run_a"],
            "buffer5_to_ring_current": hot["sc5"]["i_buf_a"] / hot["sc5"]["i_ring_run_a"],
        },
        "sigma_sensitivity": sensitivity,
        "usable_rate_ceiling_hz": None,
        "ring3_loop_gain_margin": "unmeasured",
        "ring3_buffer_loaded_logic_levels": "unmeasured",
        "long_window_accumulation": "unmeasured",
    }


def study_results(rows, worker_pdk_stamp, *, legacy=False, port_rename=True):
    """The complete set of derived fields saved and verified on replay."""
    mismatch = load_mismatch_corners()
    red = full_reduction(rows, mismatch)
    ctrl_j = control_gate_jitter(rows, load_control_targets())
    verdicts = derive_verdicts(red)
    power = red["power"]
    peak_corners = (f"ring5 at {format_point(power['ring5_peak_power']['point'])}, "
                    f"ring3 at {format_point(power['ring3_peak_power']['point'])}")
    result = {
        "tolerances": {"jitter_tbar": TOL_TBAR_JITTER,
                       "sigma_binding": TOL_SIGMA_BINDING, "sigma_coarse": TOL_SIGMA_COARSE,
                       "sc_tbar": TOL_TBAR_SC, "sc_swing": TOL_SWING_SC, "sc_current": TOL_CURRENT_SC},
        "control_jitter": ctrl_j,
        "control_sc": control_gate_sc(rows, load_ring5_loaded()),
        "reduction": red,
        "baseline_comparison": baseline_comparison(rows, red, worker_pdk_stamp),
        "conclusion": verdicts["conclusion"],
        "limiting_quantity": (f"peak per-ring active power ({peak_corners}) "
                              f"against the < {ROW_ACTIVE_UW:g} uW active-power row"),
        # keys below postdate the first two records; replay skips keys a record lacks
        "mismatch_corners": mismatch,
        "verdicts": verdicts,
        "ring3_window_sensitivity": window_sensitivity(rows),
        "swing_matched": swing_matched(rows),
        "control_envelope": control_envelope(ctrl_j),
        "bench_conditions": bench_conditions(rows, red),
        "idle_two_word": idle_two_word(red),
        "ring3_accumulation_check": ring3_accumulation_check(rows),
        "sampler_inventory": sampler_inventory(red),
        "sampling_frequency_range": sampling_frequency_range(rows),
    }
    if not legacy:
        result["ee_review_evidence"] = ee_review_evidence(rows, red)
        if port_rename:
            result["sampler_port_reading"] = sampler_port_reading()
        result["limiting_quantity"] = (
            f"Peak per-ring active power ({peak_corners}) against the < {ROW_ACTIVE_UW:g} uW "
            "budget in the archived geometry, with inadequate three-stage buffer swing "
            "at the hot corner. Usable rate ceiling unestablished."
        )
    return result


def emit_record(reqdir, author="loom-builder@sky130-trng"):
    chunks, rows = load_reqdir(reqdir)
    provenance = batch_provenance(chunks)
    results = study_results(rows, provenance["worker_pdk_stamp"])
    red = results["reduction"]
    now, sha, rid = new_record_id(REPO)
    body = render_body(rows, red, results["control_jitter"], results["control_sc"], results, reuses_archive=False)
    jobs = provenance["jobs"]
    header = [
        f"# {rid} -- {SLUG}", "",
        f"**Claim**: {CLAIM}", "",
        f"**Level**: schematic-level transistor (`klt sim` batch, {EXPECTED_JOBS} units = "
        "2 jitter configs (ctrl5 at 1 (T,V) + ring3 at 4 (T,V)) + 2 swing/current "
        "configs (sc5 control + sc3) at 4 (T,V), all x {tt,ss,ff})",
        "**Status**: simulation-derived; provisional until silicon",
        "**Seed**: 1 on jitter decks. Each ngspice-47 run draws a fresh noise stream. "
        "The swing/current decks are deterministic.",
        f"**Analysis**: `sim/{SLUG}/reduce.py` (replay with `--check`)",
        f"**Requests**: `sim/{SLUG}/make-requests.py`; testbenches "
        f"`sim/{SLUG}/testbench/tb_ring_jitter_klt.spice`, "
        f"`sim/{SLUG}/testbench/tb_ring_swing_current_klt.spice`",
        f"**Batch jobs**: {', '.join(f'`{j}`' for j in jobs)}", "",
        "## Source records", "",
        f"- Jitter-vehicle control target (`sim/ro-ring-jitter-accumulation/records/`): `{red['control_targets_record']}`",
        f"- Swing/current control targets (`sim/ro-ring5-swing-and-current/records/`): "
        + ", ".join(f"`{rid}`" for rid in RING5_SC_RECORD_IDS),
        f"- Operating point, w_90 grid, entropy inputs (`sim/ro-array-operating-point/records/`): `{red['op_record']}`",
        "- Array sizing, `M*Q_H0`, numerical floor (`sim/ro-array-sizing/records/`): `20260825-071619-54f5715`",
        "- Jitter grid for the sigma_1-vs-T_0 fit (`sim/ro-ring-jitter-accumulation/records/`): "
        + ", ".join(f"`{rid}`" for rid in JITTER_RING5_RECORD_IDS),
        "- Array-level 125 C current (`sim/ro-array-core-combining/records/`): `20261008-135357-847b454`",
        "- Sampler offset, ladder periods, lock model (`sim/local-mismatch-monte-carlo/records/`): "
        + ", ".join(f"`{rid}`" for rid in MISMATCH_IDS),
        "- Standby survey (`sim/ro-array-idle-leakage/records/`): `20261106-185750-8deaf42`",
        "- Post-layout sampler_dff timing (`sim/post-layout-sampler-dff/records/`): `20260907-120320-e82623e`", "",
        "---", "",
    ]
    cdir = REPO / "sim" / SLUG / "corners" / rid
    write_corner_bundle(cdir, reqdir, chunks, records_dir=REPO / "sim" / SLUG / "records", rid=rid)
    written = None
    try:
        summary = {
            "slug": SLUG, "claim": CLAIM,
            "level": "transistor", "status": "simulation-derived; provisional until silicon",
            "seed": "1 on jitter decks, fresh ngspice-47 noise streams. Deterministic swing/current decks.",
            "testbench": f"sim/{SLUG}/testbench/ (2 templates, via sim/{SLUG}/make-requests.py)",
            "analysis": f"sim/{SLUG}/reduce.py",
            "klt_sim": {**provenance, "responses": f"sim/{SLUG}/corners/{rid}/*.klt-sim.json.gz"},
            **results,
        }
        written = mint_record(REPO / "sim" / SLUG / "records", REPO, rid, header, body, summary,
                              author=author, now=now, sha=sha)
    finally:
        if written is None:
            shutil.rmtree(cdir)
    if written is None:
        return 1
    print(f"record {rid} written")
    return 0


def emit_superseding(prior_rid, author="loom-doctor@sky130-trng"):
    """Mint a corrected interpretation of an existing record from its immutable bundle.

    The current reducer regenerates the results and checks the original batch provenance.
    """
    records = HERE / "records"
    prior_json = json.loads((records / f"{prior_rid}.json").read_text())
    if prior_json.get("record_type") == "ee_local_probes":
        raise ReductionError("EE local probes have a separate reducer; use reduce-ee-probes.py")
    if prior_json.get("record_type") == "ee_fleet_jitter":
        raise ReductionError("the fleet jitter campaign has a separate reducer; use reduce-fleet-jitter.py")
    prior_md = (records / f"{prior_rid}.md").read_text().splitlines()
    cut = prior_md.index("---")
    citation = prior_json["klt_sim"]["responses"]
    chunks, rows = archived_rows(prior_json)
    klt = {**batch_provenance(chunks), "responses": citation}
    results = study_results(rows, klt["worker_pdk_stamp"])
    now, sha, rid = new_record_id(REPO)
    body = render_body(rows, results["reduction"], results["control_jitter"], results["control_sc"], results,
                       reuses_archive=True)
    header = [f"# {rid} -- Raw-rate options, interpretation tied to computed results", "",
              f"This record supersedes [{prior_rid}]({prior_rid}.md). It reuses the original batch "
              "measurements with the current reducer.", ""]
    prior_details = [line.replace(prior_rid, rid) for line in prior_md[2:cut + 1]
                     if not line.startswith(("This analysis reuses", "This record supersedes"))]
    header += ["\n".join(prior_details).lstrip("\n"), ""]
    summary = {
        "slug": SLUG, "claim": CLAIM, "level": "transistor",
        "status": "simulation-derived; provisional until silicon",
        "seed": prior_json["seed"], "testbench": prior_json["testbench"], "analysis": prior_json["analysis"],
        "klt_sim": klt, **results,
    }
    written = mint_record(records, REPO, rid, header, body, summary, author=author, now=now, sha=sha,
                          supersedes=prior_rid)
    if written is None:
        return 1
    print(f"record {rid} written")
    return 0


def legacy_power_and_spacing_fields(result):
    """Reconstruct the six immutable reports' field names from the replayed grid.

    In their shared bundle, maximum current and maximum power coincide for both
    topologies. Preserve every value those formats originally checked.
    """
    red = result["reduction"]
    power = red["power"]
    for family in ("ring5", "ring3"):
        peak = power.pop(family + "_peak_power")
        power[family + "_worst_per_ring_ua"] = peak["per_ring_ua"]
        power[family + "_worst_point"] = peak["point"]
    result["limiting_quantity"] = ("per-ring active supply current at the worst measured corner "
                                   f"({format_point(power['ring3_worst_point'])}) against the < 500 uW active-power row")
    verdicts = result["verdicts"]
    for option in ("S", "SJ"):
        del verdicts[option + "_meets_power_row"]
        verdicts[option + "_over_budget"] = power[option + "_uw"] > ROW_ACTIVE_UW
    for scale in verdicts["scales"].values():
        del scale["ring_buffer_meets_power_row_at_n_1mbps"]
        scale["ring_buffer_over_budget_at_n_1mbps"] = scale["ring_buffer_uw_at_n_1mbps"] > ROW_ACTIVE_UW
    for corner in result["mismatch_corners"].values():
        del corner["draws_with_gap_below_2pct"], corner["valid_four_ring_draws"]
    lock = red["lock"]
    red["lock"] = {
        "characterized_span": lock["ring5_ff_nominal_span"],
        "pooled_sigma_pct": lock["ring5_ff_pooled_sigma_pct"],
        "n_lock_free_max": lock["ring5_ff_nominal_2pct_packing_limit"],
        "S_ring5_adjacent_spacing_in_span": lock["S_ring5"]["adjacent_spacing_in_span"],
    }
    for old, model in (("committed_N4", "committed_N4"), ("S_ring5", "S_ring5"),
                       ("S_ring3", "S_ring3_hypothetical_from_ring5_ff")):
        red["lock"][old + "_expected_pairs_within_2pct_unspaced"] = lock[model]["expected_pairs_within_2pct_unspaced"]


def archived_rows(rec, *, corners_dir=None):
    # A corrected interpretation can cite the original run's immutable bundle.
    citation = rec["klt_sim"]["responses"]
    match = re.fullmatch(rf"sim/{SLUG}/corners/([0-9]{{8}}-[0-9]{{6}}-[0-9a-f]+)/\*\.klt-sim\.json\.gz", citation)
    if not match:
        raise ReductionError(f"invalid raw-response citation {citation!r}")
    cdir = Path(corners_dir) if corners_dir is not None else HERE / "corners" / match[1]
    chunks = read_corner_bundle(cdir)
    rows = load_verified_rows(
        chunks,
        netlist_path=lambda n: cdir / f"{n}.netlist.cir",
        request_path=lambda n: cdir / f"{n}.request.json",
    )
    return chunks, rows


def check_record(recpath, *, corners_dir=None):
    rec = json.loads(Path(recpath).read_text())
    if rec.get("record_type") == "ee_local_probes":
        probes = load_module("raw_rate_ee_probes", HERE / "reduce-ee-probes.py")
        try:
            return probes.check_record(recpath, corners_dir=corners_dir)
        except probes.RD.ReductionError as exc:
            raise ReductionError(str(exc)) from exc
    if rec.get("record_type") == "ee_fleet_jitter":
        fleet = load_module("raw_rate_fleet_jitter", HERE / "reduce-fleet-jitter.py")
        try:
            return fleet.check_record(recpath, corners_dir=corners_dir)
        except fleet.RD.ReductionError as exc:
            raise ReductionError(str(exc)) from exc
    rid = rec["record_id"]
    citation = rec["klt_sim"]["responses"]
    chunks, rows = archived_rows(rec, corners_dir=corners_dir)
    provenance = batch_provenance(chunks)
    results = study_results(rows, provenance["worker_pdk_stamp"], legacy=rid in PRE_EE_REVIEW_RECORDS,
                            port_rename=rid not in PRE_PORT_RENAME_RECORDS)
    if rid not in PRE_PORT_RENAME_RECORDS and "sampler_port_reading" not in rec:
        raise ReductionError(f"record {rid} lacks required field(s): sampler_port_reading")
    if rid in PRE_COMPARISON_RECORDS:
        del results["baseline_comparison"]
    elif rid in PRE_RAW_VALID_RECORDS:
        for row in results["baseline_comparison"]["sampler_core_20us"]:
            del row["extracted_raw_valid_v"]
    if rid == "20261121-115332-7b5b48ca":
        # The original summary predates publication of digest scope and worker provenance.
        provenance = {k: provenance[k] for k in ("jobs", "backend", "models_lib_sha256")}
    elif rid in LEGACY_MISSING_KEYS:
        # These revisions reported only the worker's executed stamp text.
        del provenance["worker_pdk"]
    expected = {"klt_sim": {**provenance, "responses": citation}, **results}
    legacy_spacing = rid in LEGACY_MISSING_KEYS or rid == "20261206-151231-aeffcf4e"
    if legacy_spacing or rid == "20261206-160812-be7616d7":
        # These seven publications used the historical ss coefficient for option S.
        red = expected["reduction"]
        del red["ring5"]
        red["ring_power_bound"]["rate_kbps_ring5"] = rate_ceiling_at_n(
            red["power"]["n_power_row_ring5"], red["k5"], red["q_required"]) / 1e3
    if legacy_spacing:
        legacy_power_and_spacing_fields(expected)
    # Only a historical format may omit a late key, and only the keys it predates.
    exempt = LEGACY_MISSING_KEYS.get(rid, frozenset())
    missing = [k for k in LATE_KEYS if k not in rec and k not in exempt]
    if missing:
        raise ReductionError(f"record {rid} lacks required field(s): {', '.join(missing)}")
    expected = {k: v for k, v in expected.items() if k in rec or k not in LATE_KEYS}
    saved = {key: rec[key] for key in expected if key in rec}
    differences = replay_diff(expected, saved, strict_types=True)
    if differences:
        raise ReductionError("replay: " + "\n".join(differences))
    print(f"record {rid} replays clean (both controls + reduction equality)")
    return 0


def known_answer():
    """Committed-evidence checks that need no new responses."""
    load_control_targets()
    op = load_op_record()
    k5, q = op["entropy"]["k"], op["entropy"]["q_required"]
    assert entropy_n(k5, q, RATE_1MBPS) == 78
    assert 77.0e3 < rate_ceiling_at_n(6, k5, q) < 78.5e3
    fit = sigma1_vs_t0_alpha(load_ring5_grid())
    assert 0.0 < fit["alpha"] < 1.0, fit
    locks = lock_proximity(78, 1.1686, 2.74)
    assert locks["expected_pairs_within_2pct_unspaced"] > 100
    # the committed loaded grid's worst per-ring current matches DR-0010 R3's anchor
    loaded = load_ring5_loaded()
    worst = max((d["i_ring_run_a"] + d["i_buf_a"]) for d in loaded.values())
    assert 30e-6 < worst < 40e-6, worst
    print(f"known-answer OK: N@1Mbps=78, historical ss sizing estimate={rate_ceiling_at_n(6,k5,q)/1e3:.2f} kbps, "
          f"alpha={fit['alpha']:.3f}, worst ring5 ring+buf={worst*1e6:.2f} uA, "
          f"E[pairs<2%]@78={locks['expected_pairs_within_2pct_unspaced']:.0f}")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--emit-record")
    ap.add_argument("--check")
    ap.add_argument("--emit-superseding", metavar="PRIOR_RECORD_ID")
    ap.add_argument("--known-answer", action="store_true")
    args = ap.parse_args(argv)
    if args.emit_record:
        return emit_record(args.emit_record)
    if args.emit_superseding:
        return emit_superseding(args.emit_superseding)
    if args.check:
        return check_record(args.check)
    if args.known_answer:
        return known_answer()
    ap.error("give exactly one of --emit-record / --check / --known-answer")


if __name__ == "__main__":
    raise SystemExit(main())
