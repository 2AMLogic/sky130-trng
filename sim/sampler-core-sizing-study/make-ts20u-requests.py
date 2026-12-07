#!/usr/bin/env python3
"""Emit the issue #921 finalist runs: sampler_core at Ts = 20 us, ff / 1.98 V.

Three deck variants, each one batch request per failing temperature, each
carrying BOTH legs of sim/post-layout-sampler-core/'s control deck (xarr = the
flat-extracted `sampler_core_pex`, xctl = `design/sampler_core.spice`'s own
pre-layout `.subckt sampler_core`):

``base``
    The matched control: issue #604's Ts = 20 us deck (PR #628's
    make-ts20u-requests.py) reproduced byte for byte -- 49.8 % clk duty, four
    continuously enabled rings -- so the baseline is measured on the same
    fleet, the same runner and the same day as the candidates. Its
    netlist.cir sha256 must equal PR #628's recorded one (checked below).
    Since issue #942 renamed four sampler-output ports in the committed PEX
    library, "PR #628's" from the live tree means PR #628's deck outside the
    inlined library block; the library is pinned separately (see
    PR628_SANS_PEX_SHA256 and baseline_problem()). The committed evidence
    under corners/ stays bound to PR #628's library, and analysis/study.py
    still refuses a `base` report whose deck is not PR #628's byte for byte.
``gate``
    Candidate G, sampler clock gating. Identical circuit, identical rising
    clk edges; the clk LOW phase -- the sampler masters' transparent window,
    10.04 us of every 20 us at 49.8 % duty -- is narrowed to 200 ns before
    each capture edge (clk high 19.8 us). The rings and combining tree retain their geometry.
    Between scheduled edges the samplers stop tracking their
    toggling inputs for 99 % of each period.
``gatex``
    Candidates G + X, PROJECTED. ``gate`` plus candidate X, the committed
    `xor2` with its eight main-structure devices halved to the minimum width
    (0.84/0.42 um). The schematic leg carries the resized gate in the
    netlist. The extracted leg is a **PEX-annotated resize, not an
    extraction**: the committed library's 24 XOR main-structure device cards
    (selected by model, L, W and gate net -- exactly 3 gates x 8 devices) are
    rewritten to the halved width with area/perimeter following the layout's
    own 0.47 um diffusion extension, and every extracted wire R/C is kept
    unchanged. No resized layout exists; `layout/xor2/` is a generator-
    composed cell whose resize re-routes the array and the whole-cell
    composition, which is a layout increment outside this study's bound.

Windows are PR #628's: W_RST = 50-250 ns (reset held), W_ACT = 20.32-40.32 us
(exactly one complete settled clk period, rising edge at both ends), snapshot
at 35.3 us. The graded checks are new: the whole-core active power of each
leg (five rails x 1.98 V) against the strict < 500 uW bound, and `raw_valid`
high at the snapshot on both legs.

Nothing here simulates anything. Reproduce the request directories with:

    python3 sim/sampler-core-sizing-study/make-ts20u-requests.py \\
        sim/sampler-core-sizing-study/corners --points both

Submit with `klt sim <d>/request.json --backend batch --submit-only
--wait-for-capacity 600 --format json`, read with `--job-status`, collect
with `--attach <job id> -o <d>` (see submit-ts20u.py).
"""
from __future__ import annotations

import argparse
import json
import re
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

gen = load_module("make_probe_requests", HERE / "make-probe-requests.py")

DESIGN_LIB = REPO / "design" / "sampler_core.spice"
PEX_LIB = REPO / "layout" / "pex-sampler-core" / "sampler_core_pex.spice"
CONTROL_TEMPLATE = REPO / "sim" / "post-layout-sampler-core" / "testbench" / "tb_post_layout_sampler_core.spice"

PDK = "sky130A"
LIB = "libs.tech/combined/sky130.lib.spice"

VDD = 1.98
SUPPLY_RAILS = ("Vddrp1", "Vddrp2", "Vddrp3", "Vddrp4", "Vddp",
                "Vddr1", "Vddr2", "Vddr3", "Vddr4", "Vdd")
#: the two failing temperatures of issue #604's table (ff / 1.98 V)
POINTS = [(-40.0, "m40C"), (125.0, "125C")]

TSTEP = "50p"
TSTOP = "40.4u"
#: DR-0003's sampling period
TS_S = 20e-6
CLK_T0_S = 320e-9
BASE_HIGH_S = 9.96e-6   # 49.8 % duty, the control template's own ratio
GATE_LOW_S = 200e-9     # candidate G: the masters' transparent window
GATE_HIGH_S = TS_S - GATE_LOW_S
EN_WIDTH_S = 50e-6      # > tstop: en never falls inside the run
RST_WIDTH_S = 50e-6     # > tstop: rst_n never re-asserts inside the run

#: windows (seconds). E2 = CLK_T0 + Ts, E3 = E2 + Ts.
W_RST = (50e-9, 250e-9)
W_ACT = (CLK_T0_S + TS_S, CLK_T0_S + 2 * TS_S)          # one complete period
W_LO = (W_ACT[0], W_ACT[0] + TS_S / 2)                  # stationarity halves
W_HI = (W_ACT[0] + TS_S / 2, W_ACT[1])
#: candidate G: the transparent window inside W_ACT and the 200 ns before it
W_GATE = (W_ACT[1] - GATE_LOW_S, W_ACT[1])
W_PREGATE = (W_GATE[0] - GATE_LOW_S, W_GATE[0])
SNAP_S = 35.3e-6   # output level after the first two rising edges

#: whole-job ceiling is 3600 s (fleet_config); 3480 s + 120 s overhead fits.
UNIT_TIMEOUT_S = 3480
POLL_TIMEOUT_S = 3700

#: the README's whole-block active-power target, in watts. A core-only total
#: below it is necessary, not sufficient: #308 tracks the digital share.
TARGET_W = 500e-6
#: `raw_valid` must read a logic high at the snapshot: d is tied to vdd.
RAW_VALID_MIN_V = 0.9 * VDD

VARIANTS = ("base", "gate", "gatex")

#: PR #628's recorded `netlist_sha256` for BOTH Ts = 20 us request directories
#: (corners/ts20u-m40C-1.98V and ts20u-125C-1.98V, plan.json at commit
#: 19107f5cc7e742d40295cb53a6ce775869a598cc): the pinned baseline evidence
#: issue #921 names. `base` must reproduce that deck byte for byte.
PR628_NETLIST_SHA256 = "36342ad55f4ec1c3a290aa455275e2fb03f791011833a66a0d412faf3b5100b9"
#: The PEX library that deck inlined (the same plan.json's `pex_lib.sha256`).
#: Issue #942 renamed four sampler-output ports in
#: layout/pex-sampler-core/sampler_core_pex.spice, so from the live tree `base`
#: can no longer hash to PR628_NETLIST_SHA256. What it must still reproduce is
#: PR #628's deck everywhere OUTSIDE the inlined library block, pinned as the
#: deck's sha256 with that block removed (derived once, before #942, from the
#: deck that hashed to PR628_NETLIST_SHA256). With PR #628's own library the
#: byte-for-byte rule still holds; see baseline_problem().
PR628_PEX_LIB_SHA256 = "2aad0267cba9c927a33ab2adfc9f869f962137ac089393a3a79b59d950f05521"
PR628_SANS_PEX_SHA256 = "860215b25aee92feb4740bcc14e246b597ccfa60c49e96b3bd73839cebf5bf7c"

_PEX_MAIN = re.compile(
    r"^(?P<inst>Xn\d+) (?P<nodes>\S+ \S+ \S+ \S+) sky130_fd_pr__(?P<dev>[pn])fet_01v8"
    r" L=0\.15 W=(?P<w>1\.68|0\.84) AS=(?P<as>[0-9.]+) AD=(?P<ad>[0-9.]+)"
    r" PS=(?P<ps>[0-9.]+) PD=(?P<pd>[0-9.]+)$")
_XOR_GATE_NET = re.compile(r"^(ro[1-4]|t1|t2|xor_an.*|xor_bn.*)$")


def _t(x: float) -> str:
    """Format a seconds value the way this deck family writes time tokens."""
    if x >= 1e-6 or x == round(x, 6):
        for div, suf in ((1e-3, "m"), (1e-6, "u"), (1e-9, "n"), (1e-12, "p")):
            if x >= div:
                v = x / div
                return f"{v:.6g}{suf}"
    for div, suf in ((1e-9, "n"), (1e-12, "p")):
        if x >= div:
            return f"{x / div:.6g}{suf}"
    return f"{x:.6g}"


def pex_resize(text: str) -> tuple[str, int]:
    """Halve the XOR main structure of the extracted library, keep every wire.

    Rewrites exactly the 24 `sampler_core_pex` device cards that are the three
    `xor2` gates' eight main-structure devices each: (pfet, L = 0.15,
    W = 1.68) or (nfet, L = 0.15, W = 0.84), with the GATE node on a combining
    net (`ro1..4`, `t1`, `t2`, `xor_an*`, `xor_bn*`). Widths halve; the
    diffusion area (AS/AD) scales with the width and the perimeter (PS/PD)
    loses twice the width it loses, which is the layout's own 0.47 um
    diffusion extension applied to the new width. Every other card -- the
    other 240 devices, all 1056 R and all C/Cc elements -- is untouched.
    Raises ValueError unless exactly 24 cards are rewritten.
    """
    out: list[str] = []
    n = 0
    for line in text.splitlines():
        m = _PEX_MAIN.match(line)
        if m:
            gate_net = m["nodes"].split()[1].split("__")[0]
            is_main = ((m["dev"] == "p" and m["w"] == "1.68")
                       or (m["dev"] == "n" and m["w"] == "0.84"))
            if is_main and _XOR_GATE_NET.match(gate_net):
                w_old = float(m["w"])
                w_new = w_old / 2
                as_, ad_ = float(m["as"]) / 2, float(m["ad"]) / 2
                ps_, pd_ = (float(m["ps"]) - 2 * (w_old - w_new),
                            float(m["pd"]) - 2 * (w_old - w_new))
                line = (f"{m['inst']} {m['nodes']} sky130_fd_pr__{m['dev']}fet_01v8"
                        f" L=0.15 W={w_new:g} AS={as_:g} AD={ad_:g} PS={ps_:g} PD={pd_:g}")
                n += 1
        out.append(line)
    if n != 24:
        raise ValueError(f"rewrote {n} XOR main-structure cards, expected 24")
    return "\n".join(out) + "\n", n


def design_resize(text: str) -> str:
    """The pre-layout library with `.subckt xor2`'s main structure halved."""
    lines = gen.xor2_min_subckt().splitlines()
    lines[0] = lines[0].replace(".subckt xor2_min ", ".subckt xor2 ", 1)
    start = text.index(".subckt xor2 ")
    end = text.index(".ends", start) + len(".ends")
    return text[:start] + "\n".join(lines) + text[end:]


def deck_body(variant: str) -> str:
    """The two-leg circuit body (no .lib/.temp/.tran/.meas: klt owns those)."""
    design = DESIGN_LIB.read_text()
    pex = PEX_LIB.read_text()
    h: list[str] = []
    a = h.append
    if variant == "base":
        a("* sampler_core analog active power at DR-0003's Ts = 20 us -- issue")
        a("* #604's operating-point batch experiment. Derived from the committed")
        a("* same-deck control sim/post-layout-sampler-core/testbench/")
        a("* tb_post_layout_sampler_core.spice (see plan.json: three stimulus")
        a("* deviations, all recorded). Both legs of that deck are preserved")
        a("* verbatim below: xarr = the flat-extracted sampler_core_pex DUT over")
        a("* layout/sampler_core/, xctl = design/sampler_core.spice's own")
        a("* .subckt sampler_core pre-layout control, netlists inlined from the")
        a("* committed libraries (sha256 in plan.json). Windows: W_RST = 50-250n")
        a("* (stimulus-identical to the committed controls' reset-held window);")
        a("* W_ACT = 20.32u-40.32u = exactly one complete settled clk period")
        a("* (edges at both endpoints); halves at 30.32u are a stationarity")
        a("* indicator. Snapshot at 35.3u = mid-low opaque-slave phase. klt sim")
        a("* appends .lib/.temp/.tran and the .meas cards from request.json;")
        a("* this body carries none of them.")
    else:
        a("* sampler_core sizing study (issue #921): Ts = 20 us, ff / 1.98 V.")
        a("* Derived from issue #604's Ts = 20 us deck (PR #628, reproduced as")
        a("* this study's `base` control): same two legs, same libraries, same")
        a("* release instants, same W_RST / W_ACT windows, same snapshot.")
        if variant == "gate":
            a("* Candidate G, sampler clock gating: clk HIGH 19.8u / LOW 200n per")
            a("* period (control: 9.96u / 10.04u). The rising (capture) edges are")
            a("* unchanged, so every sample is taken at the same instant as the")
            a("* control's; the sampler masters, transparent while clk is low, stop")
            a("* tracking their ring-rate inputs for 99 % of each period.")
        else:
            a("* Candidates G + X, PROJECTED: `gate` plus candidate X, the xor2")
            a("* main structure halved to the minimum width. The schematic leg")
            a("* (xctl) carries the resized gate. The extracted leg (xarr) is a")
            a("* PEX-ANNOTATED RESIZE, NOT AN EXTRACTION: the 24 XOR main-structure")
            a("* device cards of the committed library are halved (area with W,")
            a("* perimeter less 2 dW) and every extracted wire R/C is kept.")
        a("* klt sim appends .lib/.temp/.tran and the .meas cards from")
        a("* request.json; this body carries none of them.")
    if variant == "gatex":
        design = design_resize(design)
        pex, n = pex_resize(pex)
        assert n == 24
    clock_high = _t(BASE_HIGH_S if variant == "base" else GATE_HIGH_S)
    clock_period = _t(TS_S)
    a(".option scale=1u")
    a("")
    a("* ---- committed pre-layout library (design/sampler_core.spice) ----")
    h.extend(l.rstrip() for l in design.splitlines())
    a("")
    a("* ---- committed post-layout library (sampler_core_pex) ----")
    h.extend(l.rstrip() for l in pex.splitlines())
    a("")
    a("* ---- substrate return node: hard tie (control deck's own choice) ---")
    a("Vsub vsubs 0 dc 0")
    a("")
    a("* ---- post-layout WHOLE CELL (extracted leg, prefix p) --------------")
    for i in (1, 2, 3, 4):
        a(f"Vddrp{i} pvddr{i} 0 dc {VDD}")
    a(f"Vddp pvdd 0 dc {VDD}")
    for i in (1, 2, 3, 4):
        a(f"Venp{i} pen{i} 0 PULSE(0 {VDD} 5n 100p 100p {_t(EN_WIDTH_S)} {_t(2 * EN_WIDTH_S)})")
    a(f"Vrstnp prst_n 0 PULSE(0 {VDD} 300n 100p 100p {_t(RST_WIDTH_S)} {_t(2 * RST_WIDTH_S)})")
    a(f"Vclkp pclk 0 PULSE(0 {VDD} {_t(CLK_T0_S)} 100p 100p {clock_high} {clock_period})")
    a("xarr pen1 pen2 pen3 pen4 pvddr1 pvddr2 pvddr3 pvddr4 pvdd 0 pclk prst_n")
    a("+ praw_bit praw_valid pring_bit1 pring_bit2 pring_bit3 pring_bit4")
    a("+ sampler_core_pex")
    a("")
    a("* ---- pre-layout control (schematic leg, prefix-free) ---------------")
    for i in (1, 2, 3, 4):
        a(f"Vddr{i} vddr{i} 0 dc {VDD}")
    a(f"Vdd vdd 0 dc {VDD}")
    for i in (1, 2, 3, 4):
        a(f"Ven{i} en{i} 0 PULSE(0 {VDD} 5n 100p 100p {_t(EN_WIDTH_S)} {_t(2 * EN_WIDTH_S)})")
    a(f"Vrstn rst_n 0 PULSE(0 {VDD} 300n 100p 100p {_t(RST_WIDTH_S)} {_t(2 * RST_WIDTH_S)})")
    a(f"Vclk clk 0 PULSE(0 {VDD} {_t(CLK_T0_S)} 100p 100p {clock_high} {clock_period})")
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
    if variant != "base":
        a("")
        a("* ---- graded whole-core power: one zero-load helper per leg. Each")
        a("* sums its leg's five rail currents (negative when delivering) times")
        a("* VDD onto an unloaded node -- no current path, no load on any rail --")
        a("* so a plain .meas AVG card can grade the W_ACT mean against 500 uW.")
        a("Bxpw xpwr 0 V = -(i(Vddrp1) + i(Vddrp2) + i(Vddrp3) + i(Vddrp4) + i(Vddp)) * 1.98")
        a("Bspw spwr 0 V = -(i(Vddr1) + i(Vddr2) + i(Vddr3) + i(Vddr4) + i(Vdd)) * 1.98")
        a(".save v(xpwr) v(spwr)")
    return "\n".join(h) + "\n"


def measurements(variant: str) -> list[dict]:
    """The request's measurements[]: PR #628's 74 plus the graded checks."""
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
    for p, L in legs.items():
        for i, rail in enumerate(L["rails"], 1):
            avg(f"{p}_ir{i}_rst", f"i({rail})", W_RST)
            avg(f"{p}_ir{i}_act", f"i({rail})", W_ACT)
            avg(f"{p}_ir{i}_lo", f"i({rail})", W_LO)
            avg(f"{p}_ir{i}_hi", f"i({rail})", W_HI)
        avg(f"{p}_ib_rst", f"i({L['blk']})", W_RST)
        avg(f"{p}_ib_act", f"i({L['blk']})", W_ACT)
        avg(f"{p}_ib_lo", f"i({L['blk']})", W_LO)
        avg(f"{p}_ib_hi", f"i({L['blk']})", W_HI)
        if variant != "base":
            avg(f"{p}_ib_gate", f"i({L['blk']})", W_GATE)
            avg(f"{p}_ib_pregate", f"i({L['blk']})", W_PREGATE)
        # ring periods, the control deck's own estimator (rise=3/rise=13)
        for i in (1, 2, 3, 4):
            for tag, rise in (("a", 3), ("b", 13)):
                meas.append({
                    "name": f"{p}_r{i}{tag}", "unit": "s",
                    "spice": f".meas tran {p}_r{i}{tag} when v({L['dut']}.ro{i})"
                             f"={0.5 * VDD:.6g} rise={rise}"})
        # combining-node swing / bias over the settled span
        for tag, kind in (("max", "MAX"), ("min", "MIN"), ("avg", "AVG")):
            meas.append({
                "name": f"{p}_xo_{tag}", "unit": "V",
                "spice": f".meas tran {p}_xo_{tag} {kind} v({L['dut']}.xo)"
                         f" FROM={_t(100e-9)} TO={TSTOP}"})
        # output levels at 35.3 us; a single reading cannot identify the capture edge
        for out in L["outs"]:
            name = f"{p}_snap_{'_'.join(out.split('_')[1:]) or out}"
            entry = {"name": name, "unit": "V",
                     "spice": f".meas tran {name} FIND v({out}) AT={_t(SNAP_S)}"}
            if out.endswith("valid"):
                entry["limits"] = {"min": RAW_VALID_MIN_V}
            meas.append(entry)
    # the graded whole-core active power per leg (candidates only: `base`
    # stays PR #628's deck byte for byte, and the reducer grades its total
    # from the rail cards). A `.meas AVG` card takes one vector, a file-scope
    # `.meas` result is invisible to a later `expr`, and klt's `windowed`
    # helper vector is not added to an explicit save set -- so the deck
    # exposes the five-rail sum as ONE vector through a zero-load behavioral
    # source (deck_body) and this plain card averages and grades it.
    # Sources read negative when delivering, hence the source's leading minus.
    if variant != "base":
        for p in legs:
            meas.append({
                "name": f"{p}_pwr_act", "unit": "W",
                "spice": f".meas tran {p}_pwr_act AVG v({p}pwr) FROM={_t(W_ACT[0])} TO={_t(W_ACT[1])}",
                # inclusive: the fleet runner (klt 0.9.0) predates the
                # exclusive_bounds feature. The strict "< 500 uW, and exactly
                # 500 fails" rule is applied by the reducer to the unrounded
                # rail sum; an exactly-500 total is a measure-zero event.
                "limits": {"max": TARGET_W},
            })
    return meas


class BaselineMismatch(Exception):
    """The `base` deck is not PR #628's (byte for byte, or outside the PEX library)."""


def baseline_problem(body: str) -> str | None:
    """Why a `base` deck *body* is not PR #628's, or None when it is.

    PR #628's deck byte for byte when the live PEX library is PR #628's own;
    otherwise PR #628's deck with the inlined PEX library block removed. The
    library is the one input issue #942 deliberately changed, and everything
    around it -- header, design library, stimulus, every card -- must still
    be exactly what PR #628 ran. Any other drift (design library, template,
    this generator) is refused as before.
    """
    if sha256_text(body) == PR628_NETLIST_SHA256:
        return None
    pex = PEX_LIB.read_text()
    if body.count(pex) != 1:
        return "the live PEX library is not inlined verbatim exactly once"
    if sha256_text(pex) == PR628_PEX_LIB_SHA256:
        return (f"the deck is not PR #628's byte for byte although the PEX library is "
                f"PR #628's own ({sha256_text(body)} != {PR628_NETLIST_SHA256})")
    i = body.index(pex)
    sans = body[:i] + body[i + len(pex):]
    if sha256_text(sans) != PR628_SANS_PEX_SHA256:
        return (f"the deck differs from PR #628's outside the inlined PEX library "
                f"({sha256_text(sans)} != {PR628_SANS_PEX_SHA256})")
    return None


def render_request(outdir: Path, temp_c: float, variant: str) -> tuple[dict[str, str], dict]:
    """The files of one request directory, in memory: (files, plan). Writes nothing."""
    body = deck_body(variant)
    meas = measurements(variant)
    if variant == "base" and (problem := baseline_problem(body)) is not None:
        raise BaselineMismatch(f"{outdir}: the base deck is not PR #628's: {problem}")
    request = {
        "netlist": "netlist.cir",
        "engine": "ngspice",
        "backend": "batch",
        "netlist_source": "extracted",
        "models": {"pdk": PDK, "lib": LIB},
        "corners": {
            "process": ["ff"],
            "temperature_c": [temp_c],
            "supply_v": {n: [VDD] for n in SUPPLY_RAILS},
        },
        "analysis": {"kind": "tran", "args": f"{TSTEP} {TSTOP} uic"},
        "measurements": meas,
        "options": {"timeout_s": UNIT_TIMEOUT_S, "keep_artifacts": True,
                    "save_mode": "netlist",
                    "ngspice_init": ["set measureprec=12", "set numdgt=12"]},
        "batch": {"poll_timeout_s": POLL_TIMEOUT_S},
    }
    high = BASE_HIGH_S if variant == "base" else GATE_HIGH_S
    plan = {
        "name": outdir.name,
        "purpose": f"issue #921 sizing study, variant {variant}: Ts = 20 us, ff / 1.98 V, sampler_core power",
        "variant": variant,
        "level": "measured (extracted circuit)" if variant != "gatex"
                 else "projected (PEX-annotated resize of the extracted leg; not an extraction)",
        "netlist_sha256": sha256_text(body),
        "design_lib": {"path": str(DESIGN_LIB.relative_to(REPO)),
                       "sha256": sha256_file(DESIGN_LIB),
                       "resized_xor2": variant == "gatex"},
        "pex_lib": {"path": str(PEX_LIB.relative_to(REPO)),
                    "sha256": sha256_file(PEX_LIB),
                    "resized_xor2_main_devices": 24 if variant == "gatex" else 0},
        "control_template": {"path": str(CONTROL_TEMPLATE.relative_to(REPO)),
                             "sha256": sha256_file(CONTROL_TEMPLATE)},
        "timing": {"ts_s": TS_S, "clk_t0_s": CLK_T0_S,
                   "clk_high_s": high, "clk_low_s": TS_S - high, "duty": high / TS_S,
                   "en_release_s": 5e-9, "rst_release_s": 300e-9,
                   "en_width_s": EN_WIDTH_S, "rst_width_s": RST_WIDTH_S,
                   "tstep": TSTEP, "tstop": TSTOP, "uic": True},
        "windows": {"w_rst_s": list(W_RST), "w_act_s": list(W_ACT),
                    "w_lo_s": list(W_LO), "w_hi_s": list(W_HI),
                    "snapshot_s": SNAP_S},
        "graded": {"snap_valid": {"min_v": RAW_VALID_MIN_V},
                   "pwr_act": {"max_w": TARGET_W, "in_report_bound": "inclusive (runner klt 0.9.0)",
                               "strict_rule_in_reducer": True,
                               "in_report": variant != "base"},
                   "note": "the power bound is the whole-BLOCK target applied "
                           "to the core alone: necessary, not sufficient. The "
                           "reducer grades all three variants' totals from the "
                           "rail cards; only the candidates carry the in-report "
                           "helper (base stays PR #628's deck byte for byte)"},
        "analysis": request["analysis"],
        "corners": request["corners"],
        "measurement_count": len(meas),
        "fleet": {"unit_timeout_s": UNIT_TIMEOUT_S,
                  "poll_timeout_s": POLL_TIMEOUT_S,
                  "whole_job_ceiling_s": 3600},
    }
    if variant != "base":
        plan["windows"].update(w_gate_s=list(W_GATE), w_pregate_s=list(W_PREGATE))
    files = {"netlist.cir": body,
             "request.json": json.dumps(request, indent=2) + "\n",
             "plan.json": json.dumps(plan, indent=2, sort_keys=True) + "\n"}
    return files, plan


def make_request(outdir: Path, temp_c: float, variant: str) -> dict:
    files, plan = render_request(outdir, temp_c, variant)
    _publish.publish(outdir, files)
    return json.loads(files["request.json"])


def emit(outroot: Path, which: str, variants: tuple[str, ...] = VARIANTS) -> list[Path]:
    """Render every request, validate the batch, then write.

    Raises BaselineMismatch (base deck not PR #628's) or
    _publish.EvidenceConflict (a directory holding a report/job would get
    different inputs) BEFORE any file is written.
    """
    sel = {"m40": [POINTS[0]], "hot": [POINTS[1]], "both": POINTS}[which]
    batch: list[tuple[Path, dict[str, str]]] = []
    for variant in variants:
        for temp_c, tag in sel:
            d = outroot / f"{variant}-ts20u-{tag}-1.98V"
            batch.append((d, render_request(d, temp_c, variant)[0]))
    _publish.publish_batch(batch)
    return [d for d, _ in batch]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("outdir", type=Path,
                    help="output directory (usually sim/sampler-core-sizing-study/corners)")
    ap.add_argument("--points", choices=("both", "m40", "hot"), default="both")
    ap.add_argument("--variants", default=",".join(VARIANTS),
                    help="comma-separated subset of base,gate,gatex")
    args = ap.parse_args(argv)
    variants = tuple(v for v in args.variants.split(",") if v)
    bad = [v for v in variants if v not in VARIANTS]
    if bad:
        ap.error(f"unknown variant(s): {bad}")
    try:
        written = emit(args.outdir, args.points, variants)
    except (BaselineMismatch, _publish.EvidenceConflict) as e:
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
