#!/usr/bin/env python3
"""Pure, stdlib-only extraction and three-way comparison library for the
Icarus + SDF vs gate-model cross-check (issues #812, #894).

Split out of ``cross-check-icarus-sdf.py`` verbatim so unit tests and callers
can import the trace extraction and comparison logic by name without executing
the CLI driver or its sibling simulator harnesses (``make-gate-model.py``,
``fv-sdf-cosim.py``, ``fv-cosim.py``, ``rtl-cosim.py``) -- following the
``*_lib.py`` seam established by ``gate_model_lib.py`` (#776, #815),
``compose_whole_lib.py`` (#775), ``physical_estimates_lib.py`` (#818),
``compose_cell_lib.py`` (#831), and ``pex_netlist_lib.py`` (#834).

Depends only on the Python standard library plus this repo's own stdlib-only
``program`` and ``measurement_names`` modules: no ``loadmod``, no
``_klt_common``, no ``subprocess``, no ``evidence_paths``, no
``gate_model_lib``.
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SLUG = HERE.parent
REPO = SLUG.parents[1]

sys.path.insert(0, str(SLUG))
sys.path.insert(0, str(REPO / "sim" / "bin"))

import program as P  # noqa: E402
from measurement_names import duplicate_measurement_names  # noqa: E402

SCALAR_SIGNALS = ("out_valid", "alarm", "gated", "startup_done")


class CrossCheckError(ValueError):
    """Fail-closed error on malformed inputs, missing measurements, or bad runs."""


def extract_gate_model_trace(report: dict, plan: dict, n_cycles: int) -> dict:
    """Decode ``n_cycles`` of digital responses from a gate-model ``klt sim`` report."""
    corners = report.get("corners") or []
    if len(corners) != 1:
        raise CrossCheckError(
            f"expected exactly one corner in gate-model report, got {len(corners)}")
    corner = corners[0]
    plan_cycles = int(plan["program"]["cycles"])
    if n_cycles > plan_cycles:
        raise CrossCheckError(
            f"requested N={n_cycles} cycles exceeds gate-model plan ({plan_cycles})")

    measurements = corner.get("measurements") or []
    declared_count = int(plan["measurement_count"])
    if len(measurements) != declared_count:
        raise CrossCheckError(
            f"gate-model report carries {len(measurements)} measurements, "
            f"plan.json declares {declared_count}")
    duplicates = duplicate_measurement_names(measurements)
    if duplicates:
        raise CrossCheckError(
            f"gate-model report carries duplicate measurement name(s) {duplicates}")
    measured = {m["name"]: m["value"] for m in measurements}

    supply_v = float(plan["reductions"]["supply_v"])
    undecodable: list[dict] = []

    rdata_bits: dict[int, dict[int, float | None]] = {}
    odata_bits: dict[int, dict[int, float | None]] = {}
    scalars: dict[int, dict[str, int | None]] = {}
    for name, value in measured.items():
        m = P.RDATA_RE.match(name)
        if m:
            k = int(m.group(1))
            if k + 1 < n_cycles:
                rdata_bits.setdefault(k, {})[int(m.group(2))] = value
            continue
        m = P.ODATA_RE.match(name)
        if m:
            k = int(m.group(1))
            if k < n_cycles:
                odata_bits.setdefault(k, {})[int(m.group(2))] = value
            continue
        m = P.SCALAR_RE.match(name)
        if m:
            sig, k = m.group(1), int(m.group(2))
            if k < n_cycles:
                b = P.decode(value, supply_v)
                if b is None:
                    undecodable.append({"measurement": name, "value": value})
                scalars.setdefault(k, {})[sig] = b

    # program.decode_word refuses a partial word with ValueError; here that
    # is a CrossCheckError like every other malformed report
    try:
        rdata = {
            k: P.decode_word("rdata", k, rdata_bits[k], supply_v, undecodable)
            for k in sorted(rdata_bits)
        }
        odata = {
            k: P.decode_word("odata", k, odata_bits[k], supply_v, undecodable)
            for k in sorted(odata_bits)
        }
    except ValueError as exc:
        raise CrossCheckError(str(exc)) from exc

    for k in range(n_cycles):
        row = scalars.get(k, {})
        missing_sigs = [s for s in SCALAR_SIGNALS if s not in row]
        if missing_sigs:
            raise CrossCheckError(
                f"gate-model report missing scalar measurements {missing_sigs} at cycle {k}")

    env = report.get("environment") or {}
    return {
        "n_cycles": n_cycles,
        "plan_cycles": plan_cycles,
        "corner_id": corner.get("corner_id"),
        "corner_status": corner.get("status"),
        "supply_v": supply_v,
        "ngspice_version": (
            plan.get("tools", {}).get("ngspice")
            or f"ngspice-{env.get('engine_version', 'unknown')}"
        ),
        "ngspice_binary_sha256": (env.get("engine_build") or {}).get("binary_sha256"),
        "liberty_deck": plan.get("liberty_deck"),
        "liberty_sha256": plan.get("liberty_sha256"),
        "routed_netlist_sha256": plan.get("routed_netlist_sha256"),
        "netlist_sha256": plan.get("netlist_sha256"),
        "gate_model_sha256": plan.get("gate_model_sha256"),
        "raw_bit_pattern": plan.get("raw_bit_pattern"),
        "rdata": rdata,
        "odata": odata,
        "scalars": scalars,
        "undecodable": undecodable,
    }


def _is_resolved_int(val) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _first_out_valid(values: list) -> tuple[int | None, list[int]]:
    """Return ``(first_cycle_with_1, unresolvable_cycles)``."""
    first: int | None = None
    bad: list[int] = []
    for k, v in enumerate(values):
        if not _is_resolved_int(v) or v not in (0, 1):
            bad.append(k)
        elif v == 1 and first is None:
            first = k
    return first, bad


def _fmt_val(val, *, is_word: bool) -> str:
    if val is None:
        return "UNDECODABLE"
    if _is_resolved_int(val):
        return f"0x{val:08x}" if is_word else str(val)
    return str(val)


def _three_way_check(
    signal: str,
    cycle: int,
    g_val,
    i_val,
    m_val: int,
    *,
    is_word: bool,
    measurement: str,
    read_cycle: int | None = None,
) -> tuple[dict, dict | None]:
    """One ``(gate, icarus, model)`` resolution check; ``(entry, disagreement)``.

    ``entry`` carries the three values and their pairwise agreements;
    ``disagreement`` is ``None`` when all three agree, else the report row. A
    word entry (``is_word``) names the cycle whose read it answers in
    ``read_cycle`` (``None`` for the streaming port); a scalar entry has none.
    Used once per bus_rdata word, out_data word and per-cycle scalar, so the
    three blocks of :func:`compare_traces` cannot drift apart (#826).
    """
    gi_ok = _is_resolved_int(g_val) and _is_resolved_int(i_val) and g_val == i_val
    gm_ok = _is_resolved_int(g_val) and g_val == m_val
    im_ok = _is_resolved_int(i_val) and i_val == m_val
    entry = {
        "signal": signal,
        "measurement": measurement,
        "cycle": cycle,
        "gate": g_val,
        "icarus": i_val,
        "model": m_val,
        "gate_vs_icarus": gi_ok,
        "gate_vs_model": gm_ok,
        "icarus_vs_model": im_ok,
        "all_match": gi_ok and gm_ok and im_ok,
    }
    if is_word:
        entry["read_cycle"] = read_cycle
    if entry["all_match"]:
        return entry, None
    shown = {src: _fmt_val(val, is_word=is_word)
             for src, val in (("gate", g_val), ("icarus", i_val), ("model", m_val))}
    where = f" (read in cycle {read_cycle})" if read_cycle is not None else ""
    disagreement = {
        "kind": "word" if is_word else "scalar",
        "cycle": cycle,
        "signal": signal,
        "measurement": measurement,
        **shown,
        "detail": (
            f"{signal} mismatch at cycle {cycle}{where}: "
            f"gate={shown['gate']} icarus={shown['icarus']} model={shown['model']}"
        ),
    }
    return entry, disagreement


def compare_traces(
    gate_obs: dict,
    icarus_rows: list[dict],
    model_rows: list[dict],
    n_cycles: int,
) -> dict:
    """Compare gate-model, Icarus + SDF, and normative model traces word for word.

    Fail-closed rules:
    * Refuses truncated traces (``len(icarus_rows) != n_cycles`` or missing
      gate cycles) via :class:`CrossCheckError`.
    * Never coerces unresolvable ``X``/``Z`` strings or ``None`` to 0.
    * When ``N`` is shorter than the first ``out_valid`` assertion,
      ``first_out_valid["status"]`` is ``"not_reached"``, never ``"match"``.
    * Any disagreement across gate/Icarus/model sets ``verdict = "fail"``.
    """
    if len(icarus_rows) != n_cycles:
        raise CrossCheckError(
            f"Icarus trace has {len(icarus_rows)} cycles, expected {n_cycles}")
    if len(model_rows) < n_cycles:
        raise CrossCheckError(
            f"model trace has {len(model_rows)} cycles, need at least {n_cycles}")
    for k, row in enumerate(icarus_rows):
        if row.get("cycle") != k:
            raise CrossCheckError(
                f"Icarus row {k} carries cycle={row.get('cycle')!r}, expected {k}")

    disagreements: list[dict] = []
    word_checks: list[dict] = []
    scalar_checks: list[dict] = []

    if gate_obs.get("corner_status") != "pass":
        disagreements.append({
            "kind": "gate_status",
            "cycle": None,
            "signal": "corner_status",
            "gate": gate_obs.get("corner_status"),
            "icarus": None,
            "model": "pass",
            "detail": f"gate-model corner status is {gate_obs.get('corner_status')!r}",
        })
    for u in gate_obs.get("undecodable") or []:
        disagreements.append({
            "kind": "undecodable",
            "cycle": None,
            "signal": u["measurement"],
            "gate": u["value"],
            "icarus": None,
            "model": None,
            "detail": f"gate-model measurement {u['measurement']} undecodable ({u['value']!r})",
        })

    # -- 1. bus_rdata words captured by the gate model (read in k, observed in k+1)
    for read_k in sorted(gate_obs["rdata"]):
        obs_k = read_k + 1
        if obs_k >= n_cycles:
            continue
        entry, disagreement = _three_way_check(
            "bus_rdata", obs_k,
            gate_obs["rdata"][read_k],
            icarus_rows[obs_k]["bus_rdata"],
            int(model_rows[obs_k]["model"]["bus_rdata"]),
            is_word=True, measurement=f"rdata_k{read_k}_b*", read_cycle=read_k,
        )
        word_checks.append(entry)
        if disagreement:
            disagreements.append(disagreement)

    # -- 2. out_data words captured by the gate model (observed in cycle k)
    for obs_k in sorted(gate_obs["odata"]):
        if obs_k >= n_cycles:
            continue
        g_ov = gate_obs["scalars"][obs_k]["out_valid"]
        i_ov = icarus_rows[obs_k]["out_valid"]
        m_ov = int(model_rows[obs_k]["model"]["out_valid"])
        if g_ov == 0 and i_ov == 0 and m_ov == 0:
            word_checks.append({
                "signal": "out_data",
                "measurement": f"odata_k{obs_k}_b*",
                "read_cycle": None,
                "cycle": obs_k,
                "gate": None,
                "icarus": None,
                "model": None,
                "not_compared": "out_valid = 0 in model, gate model and Icarus",
                "gate_vs_icarus": True,
                "gate_vs_model": True,
                "icarus_vs_model": True,
                "all_match": True,
            })
            continue
        entry, disagreement = _three_way_check(
            "out_data", obs_k,
            gate_obs["odata"][obs_k],
            icarus_rows[obs_k]["out_data"],
            int(model_rows[obs_k]["model"]["out_data"]),
            is_word=True, measurement=f"odata_k{obs_k}_b*",
        )
        word_checks.append(entry)
        if disagreement:
            disagreements.append(disagreement)

    # -- 3. scalar observables across all N cycles
    for k in range(n_cycles):
        for sig in SCALAR_SIGNALS:
            entry, disagreement = _three_way_check(
                sig, k,
                gate_obs["scalars"][k][sig],
                icarus_rows[k][sig],
                int(model_rows[k]["model"][sig]),
                is_word=False, measurement=f"{sig}_k{k}",
            )
            scalar_checks.append(entry)
            if disagreement:
                disagreements.append(disagreement)

    # -- 4. Icarus vs normative model across ALL N cycles (including non-read
    #       cycles where the gate model had no bus_rdata/out_data .meas card)
    checked_rdata_cycles = {w["cycle"] for w in word_checks if w["signal"] == "bus_rdata"}
    checked_odata_cycles = {
        w["cycle"] for w in word_checks
        if w["signal"] == "out_data" and not w.get("not_compared")
    }
    icarus_full_total = 0
    icarus_full_matched = 0
    for k in range(n_cycles):
        m_row = model_rows[k]["model"]
        # bus_rdata on every cycle
        i_rd = icarus_rows[k]["bus_rdata"]
        m_rd = int(m_row["bus_rdata"])
        ok_rd = _is_resolved_int(i_rd) and i_rd == m_rd
        icarus_full_total += 1
        if ok_rd:
            icarus_full_matched += 1
        elif k not in checked_rdata_cycles:
            disagreements.append({
                "kind": "icarus_vs_model",
                "cycle": k,
                "signal": "bus_rdata",
                "measurement": None,
                "gate": None,
                "icarus": _fmt_val(i_rd, is_word=True),
                "model": _fmt_val(m_rd, is_word=True),
                "detail": (
                    f"Icarus bus_rdata vs model mismatch at cycle {k}: "
                    f"icarus={_fmt_val(i_rd, is_word=True)} "
                    f"model={_fmt_val(m_rd, is_word=True)}"
                ),
            })
        # out_data wherever model or Icarus reports out_valid != 0
        if int(m_row["out_valid"]) == 1 or icarus_rows[k]["out_valid"] != 0:
            i_od = icarus_rows[k]["out_data"]
            m_od = int(m_row["out_data"])
            ok_od = _is_resolved_int(i_od) and i_od == m_od
            icarus_full_total += 1
            if ok_od:
                icarus_full_matched += 1
            elif k not in checked_odata_cycles:
                disagreements.append({
                    "kind": "icarus_vs_model",
                    "cycle": k,
                    "signal": "out_data",
                    "measurement": None,
                    "gate": None,
                    "icarus": _fmt_val(i_od, is_word=True),
                    "model": _fmt_val(m_od, is_word=True),
                    "detail": (
                        f"Icarus out_data vs model mismatch at cycle {k}: "
                        f"icarus={_fmt_val(i_od, is_word=True)} "
                        f"model={_fmt_val(m_od, is_word=True)}"
                    ),
                })

    # -- 5. First out_valid assertion cycle across all three
    g_first, g_bad = _first_out_valid([gate_obs["scalars"][k]["out_valid"] for k in range(n_cycles)])
    i_first, i_bad = _first_out_valid([icarus_rows[k]["out_valid"] for k in range(n_cycles)])
    m_first, m_bad = _first_out_valid([int(model_rows[k]["model"]["out_valid"]) for k in range(n_cycles)])

    if g_bad or i_bad or m_bad:
        fov_status = "mismatch"
        disagreements.append({
            "kind": "first_out_valid",
            "cycle": None,
            "signal": "out_valid",
            "gate": g_first,
            "icarus": i_first,
            "model": m_first,
            "detail": (
                f"unresolvable out_valid cycles prevent first-assertion match: "
                f"gate_bad={g_bad} icarus_bad={i_bad} model_bad={m_bad}"
            ),
        })
    elif g_first is None and i_first is None and m_first is None:
        fov_status = "not_reached"
    elif g_first == i_first == m_first:
        fov_status = "match"
    else:
        fov_status = "mismatch"
        disagreements.append({
            "kind": "first_out_valid",
            "cycle": None,
            "signal": "out_valid",
            "gate": g_first,
            "icarus": i_first,
            "model": m_first,
            "detail": (
                f"first out_valid assertion cycle disagrees: "
                f"gate={g_first} icarus={i_first} model={m_first}"
            ),
        })

    first_out_valid = {
        "gate": g_first,
        "icarus": i_first,
        "model": m_first,
        "status": fov_status,
    }

    compared_words = [w for w in word_checks if not w.get("not_compared")]
    matched_words = [w for w in compared_words if w["all_match"]]
    matched_scalars = [s for s in scalar_checks if s["all_match"]]
    gi_total = len(compared_words) + len(scalar_checks)
    gi_matched = (
        sum(1 for w in compared_words if w["gate_vs_icarus"])
        + sum(1 for s in scalar_checks if s["gate_vs_icarus"])
    )

    return {
        "issue": 812,
        "n_cycles": n_cycles,
        "first_out_valid": first_out_valid,
        "word_checks": word_checks,
        "scalar_checks": scalar_checks,
        "disagreements": disagreements,
        "counts": {
            "words_compared": len(compared_words),
            "words_matched": len(matched_words),
            "words_not_compared": len(word_checks) - len(compared_words),
            "scalars_compared": len(scalar_checks),
            "scalars_matched": len(matched_scalars),
            "gate_vs_icarus_total": gi_total,
            "gate_vs_icarus_matched": gi_matched,
            "icarus_full_word_checks_total": icarus_full_total,
            "icarus_full_word_checks_matched": icarus_full_matched,
            "disagreements": len(disagreements),
        },
        "verdict": "pass" if not disagreements else "fail",
    }
