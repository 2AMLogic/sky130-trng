#!/usr/bin/env python3
"""Emit the measured G+X requests of issue #921 (operator ruling ``d19-w7-f5``).

The sizing study's ``gatex`` leg was a labelled projection: the committed
extraction with 24 XOR device cards halved and every wire kept. This module
replaces that projection with the candidate's own extracted circuit,
``layout/pex-sampler-core-min/sampler_core_min_pex.spice`` -- ``klt extract
--parasitics`` over ``layout/sampler_core_min/``, the DRC-clean, LVS-matching
composition of the half-width XOR tree -- and measures it beside a matched
``base`` control on the same fleet and day.

Every request is the #604 control deck's two legs (xarr = the extracted
circuit, xctl = the pre-layout schematic of the same variant), one batch job:

power points, ff / 1.98 V, Ts = 20 us (``-ts20u-<t>-1.98V``)
``gxbase``
    PR #628's deck with the committed extraction: make-ts20u-requests.py's
    ``base``, rendered by that module, byte for byte outside the inlined
    library block. The matched control.
``gx``
    Candidates G + X, MEASURED: the gated clock (HIGH 19.8 us / LOW 200 ns,
    the ``gate`` deck's) on the candidate's own extracted circuit. The
    schematic leg inlines design/candidates/xor2-min/sampler_core.spice.

entropy-binding corner, ss / -40 C / 1.62 V, Ts = 20 us
``gxbase-entropycorner-m40C-1.62V``
    The control at 1.62 V: committed circuit, PR #628's clock.
``gx-entropycorner-m40C-1.62V``
    The candidate at 1.62 V: gated clock.
    Both add eight late crossing cards (``x_r<i>c`` / ``x_r<i>d``) whose rise
    counts put the two crossings near 22 us and 38 us, inside W_ACT, so the
    loaded-ring period is read over the operating interval itself -- after
    clocking has started -- instead of before the first clock edge. The rise
    counts are derived from two short local probes (``-probe-``, below), one
    single-corner ``klt sim --backend local`` each, and recorded in plan.json.

Nothing here simulates anything. Reproduce the request directories with:

    python3 sim/sampler-core-sizing-study/make-gx-requests.py <corners> --points probes
    python3 sim/sampler-core-sizing-study/run-gx-probes.py <corners>     # local, one at a time
    python3 sim/sampler-core-sizing-study/make-gx-requests.py <corners> --points both
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "layout" / "bin"))
sys.path.insert(0, str(REPO / "sim" / "bin"))
sys.path.insert(0, str(HERE))
from _hashing import sha256_file, sha256_text  # noqa: E402
import _publish  # noqa: E402
from loadmod import load_module  # noqa: E402

gen = load_module("make_ts20u_requests", HERE / "make-ts20u-requests.py")

#: the candidate's two libraries and the name of its extracted subcircuit
CANDIDATE_DESIGN = REPO / "design" / "candidates" / "xor2-min" / "sampler_core.spice"
CANDIDATE_PEX = REPO / "layout" / "pex-sampler-core-min" / "sampler_core_min_pex.spice"
CANDIDATE_PEX_SUBCKT = "sampler_core_min_pex"

VARIANTS = ("gxbase", "gx")
#: DR-0003's entropy-binding corner: process, temperature, supply, tag
ENTROPY = ("ss", -40.0, 1.62, "m40C")
#: where the late crossings are aimed, inside W_ACT = 20.32-40.32 us
LATE_AIM_S = (22e-6, 38e-6)
LATE_MARGIN_S = 1.0e-6
#: the local probes' transient: long enough for the control deck's rise=3/13 estimator
PROBE_TSTOP = "1u"

_GX_HEADER = [
    "* sampler_core sizing study (issue #921), candidates G + X, MEASURED: Ts = 20 us.",
    "* Derived from issue #604's Ts = 20 us deck (PR #628, the `gxbase` control of",
    "* this run): same two legs, same release instants, same W_RST / W_ACT windows,",
    "* same snapshot. G: clk HIGH 19.8u / LOW 200n per period (control: 9.96u /",
    "* 10.04u); the rising (capture) edges are unchanged. X: the xor2 main structure",
    "* at half width. Both legs carry the candidate: xarr = sampler_core_min_pex, the",
    "* candidate's OWN extraction (layout/sampler_core_min/, DRC-clean and",
    "* LVS-matching layout/pex-sampler-core-min/), xctl = the matching pre-layout",
    "* library design/candidates/xor2-min/sampler_core.spice. klt sim appends",
    "* .lib/.temp/.tran and the .meas cards from request.json; this body carries",
    "* none of them.",
]


def _t(x: float) -> str:
    return gen._t(x)


def deck_body(*, vdd: float, clock_high_s: float, design: str, pex: str, pex_subckt: str,
              header: list[str], design_banner: str, pex_banner: str, helper: bool) -> str:
    """The #604 control deck's two-leg circuit body at *vdd* (no .lib/.tran/.meas).

    The same cards make-ts20u-requests.py's ``deck_body`` writes -- sources,
    both legs, the start-up states, the saved vectors and (with ``helper``, as
    every candidate carries) the two zero-load power helpers -- with the
    supply, the clock, the two libraries and the extracted subcircuit's name
    as parameters. ``test_study.py`` pins that at 1.98 V with the committed
    libraries this reproduces that module's ``base`` and ``gate`` bodies byte
    for byte.
    """
    clock_high = _t(clock_high_s)
    h: list[str] = []
    a = h.append
    h.extend(header)
    a(".option scale=1u")
    a("")
    a(design_banner)
    h.extend(l.rstrip() for l in design.splitlines())
    a("")
    a(pex_banner)
    h.extend(l.rstrip() for l in pex.splitlines())
    a("")
    a("* ---- substrate return node: hard tie (control deck's own choice) ---")
    a("Vsub vsubs 0 dc 0")
    a("")
    a("* ---- post-layout WHOLE CELL (extracted leg, prefix p) --------------")
    for i in (1, 2, 3, 4):
        a(f"Vddrp{i} pvddr{i} 0 dc {vdd}")
    a(f"Vddp pvdd 0 dc {vdd}")
    for i in (1, 2, 3, 4):
        a(f"Venp{i} pen{i} 0 PULSE(0 {vdd} 5n 100p 100p {_t(gen.EN_WIDTH_S)} {_t(2 * gen.EN_WIDTH_S)})")
    a(f"Vrstnp prst_n 0 PULSE(0 {vdd} 300n 100p 100p {_t(gen.RST_WIDTH_S)} {_t(2 * gen.RST_WIDTH_S)})")
    a(f"Vclkp pclk 0 PULSE(0 {vdd} {_t(gen.CLK_T0_S)} 100p 100p {clock_high} {_t(gen.TS_S)})")
    a(f"xarr pen1 pen2 pen3 pen4 pvddr1 pvddr2 pvddr3 pvddr4 pvdd 0 pclk prst_n")
    a("+ praw_bit praw_valid pring_bit1 pring_bit2 pring_bit3 pring_bit4")
    a(f"+ {pex_subckt}")
    a("")
    a("* ---- pre-layout control (schematic leg, prefix-free) ---------------")
    for i in (1, 2, 3, 4):
        a(f"Vddr{i} vddr{i} 0 dc {vdd}")
    a(f"Vdd vdd 0 dc {vdd}")
    for i in (1, 2, 3, 4):
        a(f"Ven{i} en{i} 0 PULSE(0 {vdd} 5n 100p 100p {_t(gen.EN_WIDTH_S)} {_t(2 * gen.EN_WIDTH_S)})")
    a(f"Vrstn rst_n 0 PULSE(0 {vdd} 300n 100p 100p {_t(gen.RST_WIDTH_S)} {_t(2 * gen.RST_WIDTH_S)})")
    a(f"Vclk clk 0 PULSE(0 {vdd} {_t(gen.CLK_T0_S)} 100p 100p {clock_high} {_t(gen.TS_S)})")
    a("xctl en1 en2 en3 en4 vddr1 vddr2 vddr3 vddr4 vdd 0 clk rst_n")
    a("+ raw_bit raw_valid ring_bit1 ring_bit2 ring_bit3 ring_bit4")
    a("+ sampler_core")
    a("")
    a("* ---- ring start-up states (control deck's own .ic set) -------------")
    a(".ic v(xarr.ro1)=0 v(xarr.ro2)=0 v(xarr.ro3)=0 v(xarr.ro4)=0")
    a(".ic v(xctl.ro1)=0 v(xctl.ro2)=0 v(xctl.ro3)=0 v(xctl.ro4)=0")
    a("")
    a("* ---- saved trace set: exactly the .meas inputs (control deck's own")
    a("* ---- memory requirement; save_mode netlist in the request) ---------")
    a(".save v(xarr.ro1) v(xarr.ro2) v(xarr.ro3) v(xarr.ro4) v(xarr.xo)")
    a(".save v(xctl.ro1) v(xctl.ro2) v(xctl.ro3) v(xctl.ro4) v(xctl.xo)")
    a(".save v(praw_bit) v(praw_valid) v(pring_bit1) v(pring_bit2) v(pring_bit3) v(pring_bit4)")
    a(".save v(raw_bit) v(raw_valid) v(ring_bit1) v(ring_bit2) v(ring_bit3) v(ring_bit4)")
    a(".save i(Vddrp1) i(Vddrp2) i(Vddrp3) i(Vddrp4) i(Vddp)")
    a(".save i(Vddr1) i(Vddr2) i(Vddr3) i(Vddr4) i(Vdd)")
    if not helper:
        return "\n".join(h) + "\n"
    a("")
    a("* ---- graded whole-core power: one zero-load helper per leg. Each")
    a("* sums its leg's five rail currents (negative when delivering) times")
    a("* VDD onto an unloaded node -- no current path, no load on any rail --")
    a("* so a plain .meas AVG card can grade the W_ACT mean against 500 uW.")
    a(f"Bxpw xpwr 0 V = -(i(Vddrp1) + i(Vddrp2) + i(Vddrp3) + i(Vddrp4) + i(Vddp)) * {vdd}")
    a(f"Bspw spwr 0 V = -(i(Vddr1) + i(Vddr2) + i(Vddr3) + i(Vddr4) + i(Vdd)) * {vdd}")
    a(".save v(xpwr) v(spwr)")
    return "\n".join(h) + "\n"


def measurements(*, vdd: float, gated: bool, late: dict[str, dict[str, int]] | None = None,
                  probe: bool = False) -> list[dict]:
    """make-ts20u-requests.py's card list at *vdd*, plus the late crossing cards.

    ``gated`` selects the two windowed sampler-bank cards and the two graded
    power cards the study's candidates carry (``base`` has neither). ``late``
    maps ``p -> {ring: (rise_c, rise_d)}`` for the added crossing cards.
    ``probe`` keeps only the eight ring-period cards: the short local runs exist
    to choose those rise counts.
    """
    meas: list[dict] = []

    def avg(name: str, expr: str, w: tuple[float, float], unit: str = "A"):
        meas.append({"name": name, "unit": unit,
                     "spice": f".meas tran {name} AVG {expr} FROM={_t(w[0])} TO={_t(w[1])}"})

    legs = {
        "x": dict(rails=[f"Vddrp{i}" for i in (1, 2, 3, 4)], blk="Vddp", dut="xarr",
                  outs=("praw_bit", "praw_valid", "pring_bit1", "pring_bit2",
                        "pring_bit3", "pring_bit4")),
        "s": dict(rails=[f"Vddr{i}" for i in (1, 2, 3, 4)], blk="Vdd", dut="xctl",
                  outs=("raw_bit", "raw_valid", "ring_bit1", "ring_bit2",
                        "ring_bit3", "ring_bit4")),
    }
    half = 0.5 * vdd
    for p, L in legs.items():
        if not probe:
            for i, rail in enumerate(L["rails"], 1):
                avg(f"{p}_ir{i}_rst", f"i({rail})", gen.W_RST)
                avg(f"{p}_ir{i}_act", f"i({rail})", gen.W_ACT)
                avg(f"{p}_ir{i}_lo", f"i({rail})", gen.W_LO)
                avg(f"{p}_ir{i}_hi", f"i({rail})", gen.W_HI)
            avg(f"{p}_ib_rst", f"i({L['blk']})", gen.W_RST)
            avg(f"{p}_ib_act", f"i({L['blk']})", gen.W_ACT)
            avg(f"{p}_ib_lo", f"i({L['blk']})", gen.W_LO)
            avg(f"{p}_ib_hi", f"i({L['blk']})", gen.W_HI)
            if gated:
                avg(f"{p}_ib_gate", f"i({L['blk']})", gen.W_GATE)
                avg(f"{p}_ib_pregate", f"i({L['blk']})", gen.W_PREGATE)
        # ring periods, the control deck's own estimator (rise=3/rise=13)
        for i in (1, 2, 3, 4):
            for tag, rise in (("a", 3), ("b", 13)):
                meas.append({
                    "name": f"{p}_r{i}{tag}", "unit": "s",
                    "spice": f".meas tran {p}_r{i}{tag} when v({L['dut']}.ro{i})"
                             f"={half:.6g} rise={rise}"})
        if late and p in late:
            for i, (rise_c, rise_d) in late[p].items():
                for tag, rise in (("c", rise_c), ("d", rise_d)):
                    meas.append({
                        "name": f"{p}_r{i}{tag}", "unit": "s",
                        "spice": f".meas tran {p}_r{i}{tag} when v({L['dut']}.ro{i})"
                                 f"={half:.6g} rise={rise}"})
        if probe:
            continue
        # combining-node swing / bias over the settled span
        for tag, kind in (("max", "MAX"), ("min", "MIN"), ("avg", "AVG")):
            meas.append({
                "name": f"{p}_xo_{tag}", "unit": "V",
                "spice": f".meas tran {p}_xo_{tag} {kind} v({L['dut']}.xo)"
                         f" FROM={_t(100e-9)} TO={gen.TSTOP}"})
        # output levels at 35.3 us; a single reading cannot identify the capture edge
        for out in L["outs"]:
            name = f"{p}_snap_{'_'.join(out.split('_')[1:]) or out}"
            entry = {"name": name, "unit": "V",
                     "spice": f".meas tran {name} FIND v({out}) AT={_t(gen.SNAP_S)}"}
            if out.endswith("valid"):
                entry["limits"] = {"min": 0.9 * vdd}
            meas.append(entry)
    if gated and not probe:
        for p in legs:
            meas.append({
                "name": f"{p}_pwr_act", "unit": "W",
                "spice": f".meas tran {p}_pwr_act AVG v({p}pwr) FROM={_t(gen.W_ACT[0])} TO={_t(gen.W_ACT[1])}",
                "limits": {"max": gen.TARGET_W},
            })
    return meas


def _request(meas: list[dict], *, backend: str, process: str, temp_c: float, vdd: float,
             tstop: str) -> dict:
    return {
        "netlist": "netlist.cir",
        "engine": "ngspice",
        "backend": backend,
        "netlist_source": "extracted",
        "models": {"pdk": gen.PDK, "lib": gen.LIB},
        "corners": {
            "process": [process],
            "temperature_c": [temp_c],
            "supply_v": {n: [vdd] for n in gen.SUPPLY_RAILS},
        },
        "analysis": {"kind": "tran", "args": f"{gen.TSTEP} {tstop} uic"},
        "measurements": meas,
        "options": {"timeout_s": gen.UNIT_TIMEOUT_S, "keep_artifacts": True,
                    "save_mode": "netlist",
                    "ngspice_init": ["set measureprec=12", "set numdgt=12"]},
        **({"batch": {"poll_timeout_s": gen.POLL_TIMEOUT_S}} if backend == "batch" else {}),
    }


def _libraries(design: Path, pex: Path, subckt: str) -> dict:
    return {"design_lib": {"path": design.relative_to(REPO).as_posix(), "sha256": sha256_file(design)},
            "pex_lib": {"path": pex.relative_to(REPO).as_posix(), "sha256": sha256_file(pex),
                        "subckt": subckt}}


def _timing(vdd: float, clock_high_s: float) -> dict:
    return {"ts_s": gen.TS_S, "clk_t0_s": gen.CLK_T0_S, "clk_high_s": clock_high_s,
            "clk_low_s": gen.TS_S - clock_high_s, "duty": clock_high_s / gen.TS_S,
            "en_release_s": 5e-9, "rst_release_s": 300e-9,
            "en_width_s": gen.EN_WIDTH_S, "rst_width_s": gen.RST_WIDTH_S,
            "tstep": gen.TSTEP, "vdd_v": vdd,
            "ring_oscillation_interval_s": gen.TS_S,
            "ring_oscillation_interval_note": "en rises at 5 ns and never falls inside the run: "
                                              "the rings oscillate through every sample period"}


def _body(variant: str, vdd: float) -> tuple[str, Path, Path, str, float]:
    """(body, design lib, pex lib, pex subckt, clk high) for *variant* at *vdd*."""
    gated = variant == "gx"
    clock_high = gen.GATE_HIGH_S if gated else gen.BASE_HIGH_S
    if variant == "gx":
        design, pex, subckt = CANDIDATE_DESIGN, CANDIDATE_PEX, CANDIDATE_PEX_SUBCKT
        design_banner = f"* ---- candidate pre-layout library ({design.relative_to(REPO).as_posix()}) ----"
        pex_banner = f"* ---- candidate post-layout library ({subckt}) ----"
    else:
        design, pex, subckt = gen.DESIGN_LIB, gen.PEX_LIB, "sampler_core_pex"
        design_banner = "* ---- committed pre-layout library (design/sampler_core.spice) ----"
        pex_banner = "* ---- committed post-layout library (sampler_core_pex) ----"
    if vdd == gen.VDD and not gated:
        header = gen.deck_body("base").split(".option scale=1u", 1)[0].splitlines()
    else:
        header = _GX_HEADER if gated else [
            "* sampler_core sizing study (issue #921), the `gxbase` control at DR-0003's",
            "* entropy-binding corner: Ts = 20 us, ss / -40 C / 1.62 V. The #604 control",
            "* deck's two legs, committed libraries, PR #628's clock (clk HIGH 9.96u / LOW",
            "* 10.04u). klt sim appends .lib/.temp/.tran and the .meas cards from",
            "* request.json; this body carries none of them.",
        ]
    body = deck_body(vdd=vdd, clock_high_s=clock_high, design=design.read_text(),
                     pex=pex.read_text(), pex_subckt=subckt, header=header,
                     design_banner=design_banner, pex_banner=pex_banner,
                     helper=gated or vdd != gen.VDD)
    return body, design, pex, subckt, clock_high


def probe_dir(outroot: Path, variant: str) -> Path:
    return outroot / f"{variant}-entropycorner-probe-{ENTROPY[3]}-{ENTROPY[2]:g}V"


def probe_report(outroot: Path, variant: str) -> dict:
    """The committed report of *variant*'s local probe: a run that completed."""
    path = probe_dir(outroot, variant) / "report.json"
    if not path.is_file():
        raise ValueError(f"{path.parent.name}: no probe report; run run-gx-probes.py first")
    report = json.loads(path.read_text())
    if report.get("status") not in ("pass", "fail"):
        raise ValueError(f"{path.parent.name}: probe report is {report.get('status')!r}")
    return report


def render_probe(outdir: Path, variant: str) -> tuple[dict[str, str], dict]:
    """The short local run whose early crossings choose the late rise counts."""
    body, design, pex, subckt, clock_high = _body(variant, ENTROPY[2])
    meas = measurements(vdd=ENTROPY[2], gated=False, probe=True)
    request = _request(meas, backend="local", process=ENTROPY[0], temp_c=ENTROPY[1],
                       vdd=ENTROPY[2], tstop=PROBE_TSTOP)
    plan = {
        "name": outdir.name,
        "purpose": f"issue #921 G+X measurement, variant {variant}: local single-corner probe "
                   f"at DR-0003's entropy-binding corner, choosing the late crossing rise counts",
        "variant": variant, "kind": "probe", "backend": "local",
        "level": "measured (extracted circuit)" if variant == "gx" else "measured (extracted circuit, control)",
        "netlist_sha256": sha256_text(body), **_libraries(design, pex, subckt),
        "timing": _timing(ENTROPY[2], clock_high) | {"tstop": PROBE_TSTOP},
        "analysis": request["analysis"], "corners": request["corners"],
        "measurement_count": len(meas),
    }
    files = {"netlist.cir": body,
             "request.json": json.dumps(request, indent=2) + "\n",
             "plan.json": json.dumps(plan, indent=2, sort_keys=True) + "\n"}
    return files, plan


def late_rises(probe_report: dict) -> dict[str, dict[str, int]]:
    """``{"x": {ring: (rise_c, rise_d)}}`` from a probe report's early crossings.

    The control deck's estimator gives each extracted-leg ring's period over
    rises 3 to 13; the late counts are the whole cycles that fit before each
    aim time. Refuses unless both aimed crossings land inside W_ACT with
    LATE_MARGIN_S to spare.
    """
    out: dict[str, dict[str, int]] = {"x": {}}
    m = {mm["name"]: mm["value"] for mm in probe_report["corners"][0]["measurements"]}
    for i in (1, 2, 3, 4):
        period = (m[f"x_r{i}b"] - m[f"x_r{i}a"]) / 10
        rises = [math.floor(aim / period) for aim in LATE_AIM_S]
        for rise in rises:
            if not gen.W_ACT[0] + LATE_MARGIN_S <= rise * period <= gen.W_ACT[1] - LATE_MARGIN_S:
                raise ValueError(
                    f"ring {i}: rise {rise} at {rise * period * 1e6:.3f} us is not inside "
                    f"W_ACT with {LATE_MARGIN_S * 1e6:.1f} us to spare")
        out["x"][str(i)] = rises
    return out


def render_entropy(outdir: Path, variant: str, probe_report: dict) -> tuple[dict[str, str], dict]:
    """The entropy-binding-corner request: the control deck at 1.62 V plus late crossings."""
    body, design, pex, subckt, clock_high = _body(variant, ENTROPY[2])
    late = late_rises(probe_report)
    meas = measurements(vdd=ENTROPY[2], gated=variant == "gx", late=late)
    request = _request(meas, backend="batch", process=ENTROPY[0], temp_c=ENTROPY[1],
                       vdd=ENTROPY[2], tstop=gen.TSTOP)
    plan = {
        "name": outdir.name,
        "purpose": f"issue #921 G+X measurement, variant {variant}: DR-0003's entropy-binding "
                   f"corner, Ts = 20 us, loaded-ring period over the operating interval",
        "variant": variant, "kind": "entropy-corner",
        "level": "measured (extracted circuit)" if variant == "gx" else "measured (extracted circuit, control)",
        "netlist_sha256": sha256_text(body), **_libraries(design, pex, subckt),
        "timing": _timing(ENTROPY[2], clock_high),
        "windows": {"w_rst_s": list(gen.W_RST), "w_act_s": list(gen.W_ACT),
                    "w_lo_s": list(gen.W_LO), "w_hi_s": list(gen.W_HI),
                    "snapshot_s": gen.SNAP_S,
                    **({"w_gate_s": list(gen.W_GATE), "w_pregate_s": list(gen.W_PREGATE)}
                       if variant == "gx" else {})},
        "late_crossings": {"aims_s": list(LATE_AIM_S), "margin_s": LATE_MARGIN_S,
                           "estimator": "rise=3 / rise=13 of the local probe, period / 10",
                           "probe": probe_dir(CORNERS, variant).name,
                           "probe_netlist_sha256": probe_report["environment"]["netlist_sha256"],
                           "rises": late},
        "graded": {"snap_valid": {"min_v": 0.9 * ENTROPY[2]}},
        "analysis": request["analysis"], "corners": request["corners"],
        "measurement_count": len(meas),
        "fleet": {"unit_timeout_s": gen.UNIT_TIMEOUT_S, "poll_timeout_s": gen.POLL_TIMEOUT_S,
                  "whole_job_ceiling_s": 3600},
    }
    files = {"netlist.cir": body,
             "request.json": json.dumps(request, indent=2) + "\n",
             "plan.json": json.dumps(plan, indent=2, sort_keys=True) + "\n"}
    return files, plan


def render_power(outdir: Path, variant: str, temp_c: float) -> tuple[dict[str, str], dict]:
    """A power-point request (ff / 1.98 V): `gxbase` from make-ts20u-requests.py, `gx` here."""
    if variant == "gxbase":
        return gen.render_request(outdir, temp_c, "base")
    body, design, pex, subckt, clock_high = _body(variant, gen.VDD)
    meas = measurements(vdd=gen.VDD, gated=True)
    request = _request(meas, backend="batch", process="ff", temp_c=temp_c, vdd=gen.VDD,
                       tstop=gen.TSTOP)
    plan = {
        "name": outdir.name,
        "purpose": f"issue #921 G+X measurement, variant {variant}: Ts = 20 us, ff / 1.98 V, "
                   f"sampler_core power on the candidate's own extracted circuit",
        "variant": variant, "kind": "power",
        "level": "measured (extracted circuit)",
        "netlist_sha256": sha256_text(body), **_libraries(design, pex, subckt),
        "control_template": {"path": gen.CONTROL_TEMPLATE.relative_to(REPO).as_posix(),
                             "sha256": sha256_file(gen.CONTROL_TEMPLATE)},
        "timing": _timing(gen.VDD, clock_high),
        "windows": {"w_rst_s": list(gen.W_RST), "w_act_s": list(gen.W_ACT),
                    "w_lo_s": list(gen.W_LO), "w_hi_s": list(gen.W_HI),
                    "w_gate_s": list(gen.W_GATE), "w_pregate_s": list(gen.W_PREGATE),
                    "snapshot_s": gen.SNAP_S},
        "graded": {"snap_valid": {"min_v": 0.9 * gen.VDD},
                   "pwr_act": {"max_w": gen.TARGET_W, "in_report_bound": "inclusive",
                               "strict_rule_in_reducer": True, "in_report": True},
                   "note": "the power bound is the whole-BLOCK target applied to the core "
                           "alone: necessary, not sufficient. #308 tracks the digital share"},
        "analysis": request["analysis"], "corners": request["corners"],
        "measurement_count": len(meas),
        "fleet": {"unit_timeout_s": gen.UNIT_TIMEOUT_S, "poll_timeout_s": gen.POLL_TIMEOUT_S,
                  "whole_job_ceiling_s": 3600},
    }
    files = {"netlist.cir": body,
             "request.json": json.dumps(request, indent=2) + "\n",
             "plan.json": json.dumps(plan, indent=2, sort_keys=True) + "\n"}
    return files, plan


CORNERS = HERE / "corners"


def render_set(outroot: Path, points: str, variants: tuple[str, ...] = VARIANTS
               ) -> list[tuple[Path, dict[str, str]]]:
    """Every request directory of the selected points, in memory, validated as one batch.

    ``points`` is ``probes`` (the two local probe requests), ``power``, ``entropy``
    (which needs each probe's committed ``report.json`` to place its late
    crossings) or ``both`` (power and entropy).
    """
    batch: list[tuple[Path, dict[str, str]]] = []
    if points == "probes":
        for v in variants:
            d = probe_dir(outroot, v)
            batch.append((d, render_probe(d, v)[0]))
    if points in ("power", "both"):
        for v in variants:
            for temp_c, tag in gen.POINTS:
                d = outroot / f"{v}-ts20u-{tag}-1.98V"
                batch.append((d, render_power(d, v, temp_c)[0]))
    if points in ("entropy", "both"):
        for v in variants:
            d = outroot / f"{v}-entropycorner-{ENTROPY[3]}-{ENTROPY[2]:g}V"
            files = render_entropy(d, v, probe_report(outroot, v))[0]
            batch.append((d, files))
    return batch


def emit(outroot: Path, points: str, variants: tuple[str, ...] = VARIANTS) -> list[Path]:
    """Render every request, validate the batch, then write (nothing on a refusal)."""
    batch = render_set(outroot, points, variants)
    _publish.publish_batch(batch)
    return [d for d, _ in batch]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("outdir", type=Path,
                    help="output directory (usually sim/sampler-core-sizing-study/corners)")
    ap.add_argument("--points", choices=("probes", "power", "entropy", "both"), default="both")
    ap.add_argument("--variants", default=",".join(VARIANTS), help="comma-separated subset of gxbase,gx")
    args = ap.parse_args(argv)
    variants = tuple(v for v in args.variants.split(",") if v)
    bad = [v for v in variants if v not in VARIANTS]
    if bad:
        ap.error(f"unknown variant(s): {bad}")
    try:
        written = emit(args.outdir, args.points, variants)
    except (ValueError, OSError, gen.BaselineMismatch, _publish.EvidenceConflict) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    for d in written:
        plan = json.loads((d / "plan.json").read_text())
        c = plan["corners"]
        print(f"wrote {d} ({plan['variant']}, {c['process'][0]}/{c['temperature_c'][0]:+g} C, "
              f"{plan['measurement_count']} measurements, netlist {plan['netlist_sha256'][:16]})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
