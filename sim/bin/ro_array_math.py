"""Shared RO-array sizing laws, combining-bandwidth interpolation, the
combining-array derivation, and the committed-record loaders that feed them.
Standard library only.

This is the reusable half of three campaign CLIs -- the array-sizing reduction
(`sim/ro-array-sizing/analysis/array-sizing.py`), the operating-point
reduction (`sim/ro-array-operating-point/analysis/operating-point.py`) and
the combining-record deriver
(`sim/raw-bit-volume-campaign/derive-combining.py`) -- which re-export it.
Pure arithmetic and record loading: it mints nothing, imports no campaign
CLI, record or evidence module, and reads no record until a loader is asked
for one.  The campaigns that share the math import it directly instead of
executing another campaign's CLI by path (issue #849; the seam
`raw_bit_volume.py` opened in #790, `bitstream_stats.py` continued in #794
and `raw_bit_model.py` in #797).

Part 1 -- sizing laws (DR-0007 §2, carried over from gf180-trng per
         `spec/porting-plan.md` §1.1)
    Q_ring(T_s) = sigma_1^2 * T_s / T_0^3, the per-ring white-noise law
    (`q_ring`). The sizing model uses the expression from Baudet, Lubicz,
    Micolod and Tassiaux (CHES 2011) in `h_from_q`, inverted by `q_for_h`.
    It gives about 0.415 bit at Q = 0. Its use for sampled-XOR min-entropy
    at this operating point requires validation. `sized_n` is the array size that
    reaches `M * Q_H0` at the entropy-binding corner.  `T_S_TARGET` is the
    sampler period the measured Q is quoted at.  `deflate` removes the
    solver's own `--noise-amp 0` numerical floor in quadrature, the
    conservative direction.
Part 2 -- combining bandwidth (`interpolate_w90`)
    The pulse width where the fanout-1 swing crosses `W90_BAR` x Vdd,
    linearly interpolated walking the swept widths (`WIDTHS_DESC`) from
    widest to narrowest; None when the sweep never crosses the bar.
Part 3 -- the combining-array derivation (`derive_combining`)
    The `ro_array_core` deck's own `.control let` formulas, recomputed from
    the raw measurements (klt sim `expr` cannot read top-level .meas
    results).

Repo root
---------
Record paths resolve against this module's ``REPO_ROOT`` unless a caller
passes ``records_dir=``.

Caveat kept by every consumer: simulation-derived; provisional until silicon.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

# --- Spec rows the sizing reduction is evaluated against ----------------------
# README.md "Target specification" table, Raw rate row: "> 1 Mbps sustained at
# the raw tap". One raw bit per sample clock at the raw tap (DR-0003's raw-tap
# definition, §1.1) => T_s = 1 us. This is a DRAFT target row, not a ratified
# one, and Q is linear in T_s, so the report also tabulates N(T_s).
T_S_TARGET = 1.0e-6
# README.md "Raw min-entropy per bit" row: H0 = 0.5 bit/sample as a design
# target at the entropy-binding corner.
H0_TARGET = 0.5
# DR-0007 §2 declared design margin.
MARGIN_M = 1.5

# Baudet et al. bound constant: 4 / (pi^2 ln 2)
BAUDET_A = 4.0 / (math.pi**2 * math.log(2.0))
BAUDET_B = 4.0 * math.pi**2

CONV_RECORDS = REPO_ROOT / "sim" / "ro-ring-timestep-convergence" / "records"
XOR_RECORDS = REPO_ROOT / "sim" / "xor-combining-bandwidth" / "records"
RING5_RECORDS = REPO_ROOT / "sim" / "ro-ring5-swing-and-current" / "records"
SIZING_RECORDS = REPO_ROOT / "sim" / "ro-array-sizing" / "records"

WIDTHS_DESC = [500, 300, 200, 140, 100, 70, 50, 35, 25]
SWING_KEY = {w: f"swing_w{w:03d}" if w >= 100 else f"swing_w0{w}" for w in WIDTHS_DESC}
W90_BAR = 0.90


# ------------------------------------------------------------------ sizing laws
def h_from_q(q: float) -> float:
    """Return the entropy sizing estimate for a given Q."""
    return 1.0 - BAUDET_A * math.exp(-BAUDET_B * q)


def q_for_h(h: float) -> float:
    """Invert the sizing expression at the specified entropy target."""
    return -math.log((1.0 - h) / BAUDET_A) / BAUDET_B


def q_ring(sigma_1: float, t_0: float, t_s: float) -> float:
    return sigma_1**2 * t_s / t_0**3


def deflate(sigma_1: float, floor: float | None) -> float:
    if not floor:
        return sigma_1
    return math.sqrt(max(sigma_1**2 - floor**2, 0.0))


def sized_n(q_min: float, t_s: float, h0: float, margin: float) -> int:
    q_req = margin * q_for_h(h0)
    # Q is linear in T_s, so rescale the measured Q (computed at T_S_TARGET).
    q_at_ts = q_min * (t_s / T_S_TARGET)
    return max(1, math.ceil(q_req / q_at_ts))


def load_convergence(*, records_dir: Path | None = None) -> tuple[list[dict], dict[str, float]]:
    """Return the timestep-convergence sweep and the per-tmax numerical floor.

    The floor is a `--noise-amp 0` run of the *same* deck, seed and timestep:
    whatever `sigma_1` it reads back was manufactured by the transient solver,
    not by device noise. Every measured `sigma_1` at that timestep is therefore
    corrected in quadrature, `sqrt(max(s^2 - floor^2, 0))`, before it reaches
    the sizing law. That correction lowers `sigma_1`, lowers `Q`, and RAISES
    the sized `N` -- i.e. it is the conservative direction, which is why it is
    applied rather than merely noted.

    Records are read under ``records_dir`` (default: this module's
    ``CONV_RECORDS``).
    """
    records_dir = CONV_RECORDS if records_dir is None else Path(records_dir)
    rows: list[dict] = []
    floors: dict[str, float] = {}
    if not records_dir.is_dir():
        return rows, floors
    for path in sorted(records_dir.glob("*.json")):
        rec = json.loads(path.read_text())
        tran = rec.get("tran", {})
        tmax = str(tran.get("tmax", "?"))
        na = str(tran.get("noise_amp", "2.0e-3")).strip()
        for corner in rec["corners"]:
            m = corner.get("measurements", {})
            if "sigma_1" not in m:
                continue
            row = {
                "record_id": rec["record_id"], "tmax": tmax, "noise_amp": na,
                "t_0": m["tbar"], "sigma_1": m["sigma_1"],
                "sigma_2": m.get("sigma_2"), "sigma_4": m.get("sigma_4"),
                "sigma_8": m.get("sigma_8"), "swing_frac": m.get("swing_frac"),
                "is_floor": na in ("0", "0.0", "0e0"),
            }
            rows.append(row)
            if row["is_floor"]:
                floors[tmax] = m["sigma_1"]
    rows.sort(key=lambda r: (r["is_floor"], float(r["tmax"].rstrip("p"))))
    return rows, floors


# ----------------------------------------------------------- combining bandwidth
def _pvt_key(rec: dict) -> tuple[float, float]:
    return (rec["pvt"]["temp_c"], rec["pvt"]["vdd_v"])


def interpolate_w90(measurements: dict) -> float | None:
    """Linear-interpolate the pulse width where swing crosses W90_BAR, walking
    from the widest (highest-swing) pulse down to the narrowest."""
    prev_w, prev_s = None, None
    for w in WIDTHS_DESC:
        s = measurements[SWING_KEY[w]]
        if prev_s is not None and prev_s >= W90_BAR > s:
            frac = (prev_s - W90_BAR) / (prev_s - s)
            return prev_w + frac * (w - prev_w)
        prev_w, prev_s = w, s
    return None


def load_xor_points(*, records_dir: Path | None = None) -> dict[tuple[float, float, str], dict]:
    records_dir = XOR_RECORDS if records_dir is None else Path(records_dir)
    out: dict[tuple[float, float, str], dict] = {}
    if not records_dir.is_dir():
        return out
    for path in sorted(records_dir.glob("*.json")):
        rec = json.loads(path.read_text())
        t, v = _pvt_key(rec)
        for corner in rec["corners"]:
            if not corner.get("ok"):
                continue
            m = corner["measurements"]
            w90 = interpolate_w90(m)
            out[(t, v, corner["corner"])] = {
                "record_id": rec["record_id"],
                "w90_s": None if w90 is None else w90 * 1e-12,
            }
    return out


def load_ring5_points(*, records_dir: Path | None = None) -> dict[tuple[float, float, str], dict]:
    records_dir = RING5_RECORDS if records_dir is None else Path(records_dir)
    out: dict[tuple[float, float, str], dict] = {}
    if not records_dir.is_dir():
        return out
    for path in sorted(records_dir.glob("*.json")):
        rec = json.loads(path.read_text())
        t, v = _pvt_key(rec)
        for corner in rec["corners"]:
            if not corner.get("ok"):
                continue
            m = corner["measurements"]
            out[(t, v, corner["corner"])] = {
                "record_id": rec["record_id"],
                "t0_loaded_s": m["tbar"],
                "i_ring_run": m.get("i_ring_run"),
                "i_ring_stop": m.get("i_ring_stop"),
                "i_buf": m.get("i_buf"),
                "swing_frac_ring": m.get("swing_frac_ring"),
                "swing_frac_buf": m.get("swing_frac_buf"),
            }
    return out


def load_sizing(*, records_dir: Path | None = None) -> dict | None:
    records_dir = SIZING_RECORDS if records_dir is None else Path(records_dir)
    if not records_dir.is_dir():
        return None
    latest = sorted(records_dir.glob("*.json"))
    if not latest:
        return None
    return json.loads(latest[-1].read_text())


# ------------------------------------------------------- combining-array derivation
def derive_combining(m: dict, vdd):
    """The combining deck's .control `let` block, verbatim formulas. KeyError if a raw
    measurement is missing (a failed .meas must not be papered over)."""
    d = dict(m)
    for i in (1, 2, 3, 4):
        d[f"tr{i}"] = (m[f"t{i}b"] - m[f"t{i}a"]) / 10
    d["f_ideal2"] = 1 / d["tr1"] + 1 / d["tr2"]
    d["f_ideal"] = sum(1 / d[f"tr{i}"] for i in (1, 2, 3, 4))
    d["skew_span"] = d["tr1"] / d["tr4"]
    d["swing_frac_xo"] = (m["vxo_max"] - m["vxo_min"]) / vdd
    d["f_xo"] = 48 / (m["txo_b"] - m["txo_a"])
    d["edge_retention"] = d["f_xo"] / d["f_ideal"]
    d["f_t1"] = 48 / (m["tt1b"] - m["tt1a"])
    d["retention_n2"] = d["f_t1"] / d["f_ideal2"]
    d["retention_n4"] = d["edge_retention"]
    d["bias_xo"] = m["vxo_avg"] / vdd
    d["bias_t1"] = m["vt1_avg"] / vdd
    d["i_rings"] = -(m["i1"] + m["i2"] + m["i3"] + m["i4"])
    d["i_block"] = -m["ib"]
    d["i_array_total"] = d["i_rings"] + d["i_block"]
    d["p_array_total"] = d["i_array_total"] * vdd
    return d
