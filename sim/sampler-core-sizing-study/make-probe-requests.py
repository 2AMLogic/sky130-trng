#!/usr/bin/env python3
"""Emit the local single-corner probe requests of the issue #921 sizing study.

Every probe is a PRE-LAYOUT (schematic) deck over the committed primitives of
`design/sampler_core.spice`, run one corner at a time on the local ngspice
(`klt sim --backend local`). Probes exist to RANK the candidates: they split
the shared-VDD rail of sim/post-layout-sampler-core/analysis/
active-power-budget.md into its consumers and project each candidate's
saving. They are not the finalists' extracted evidence -- that is
make-ts20u-requests.py's job.

Deck: `sc_split`, an instrumented copy of `.subckt sampler_core` whose one
shared `vdd` pin is replaced by six -- the four `ro_buf` buffers, the two
first-level `xor2` gates, the root `xor2`, the `xo` sampler, the four ring-tap
samplers and the `raw_valid` sampler -- so each consumer's current is read on
its own source. Ring rails stay on `vddr1..4`. Devices and sizing are the
committed ones; only the supply split is new.

Candidates the probes vary:

* ``clk`` -- ``base``: the committed control clock (49.8 % high, Ts = 100 ns,
  the same clock sim/post-layout-sampler-core/'s control deck uses); ``gate``:
  identical rising edges, the LOW phase (the sampler master's transparent
  window) narrowed to 1 ns -- the Ts = 100 ns scale model of a 200 ns window
  at Ts = 20 us; ``hold``: clk held at VDD (master never transparent).
* ``xor`` -- ``std``: the committed `xor2`; ``min``: `xor2_min`, the committed
  gate with its four 1.68/0.84 um main-structure devices halved to the
  0.84/0.42 um minimum (the input inverters are already minimum).

`w90` probes re-run sim/xor-combining-bandwidth/'s own pulse-width sweep on
both XOR variants (the committed deck instantiates `xor2` by name, so the
resized gate needs its own deck).

Nothing here simulates anything. Reproduce with:

    python3 sim/sampler-core-sizing-study/make-probe-requests.py <empty-dir> --set all
    python3 sim/sampler-core-sizing-study/run-probes.py <empty-dir> --set all

`<empty-dir>` is a fresh directory: a directory that already holds a report
is refused when its inputs would change. run-probes.py runs the probe
directories only, sequentially; never glob `corners/*/` (it also holds the six
batch-fleet Ts = 20 us requests).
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
sys.path.insert(0, str(HERE))
from _hashing import sha256_file, sha256_text  # noqa: E402
import _publish  # noqa: E402

DESIGN_LIB = REPO / "design" / "sampler_core.spice"
W90_TEMPLATE = REPO / "sim" / "xor-combining-bandwidth" / "testbench" / "tb_xor2_pulse_width.spice"

PDK = "sky130A"
LIB = "libs.tech/combined/sky130.lib.spice"

VDD_FF = 1.98
#: the two failing temperatures of the #604 table (ff / 1.98 V)
FF_POINTS = [(-40.0, "m40C"), (125.0, "125C")]
#: DR-0003's entropy-binding corner (ss / -40 C / 1.62 V)
ENTROPY_POINT = ("ss", -40.0, 1.62, "m40C")

TSTEP = "50p"
TSTOP = "850n"
CLK_T0_S = 320e-9
PERIOD_S = 100e-9          # the committed control's Ts
BASE_HIGH_S = 49.8e-9      # the committed control's 49.8 % duty
GATE_HIGH_S = 99e-9        # 1 ns LOW window -> 200 ns at Ts = 20 us
W_RST = (50e-9, 250e-9)
W_ACT = (420e-9, 820e-9)   # four complete clk periods, rising edge to rising edge
EDGE_S = 100e-12

#: supply rails of the instrumented deck, in report order, as
#: (voltage-source name, net): the four ring rails, then the six consumers of
#: the design's one shared `vdd`. A `corners.supply_v` key is the SOURCE name.
RAILS = (("Vr1", "vddr1"), ("Vr2", "vddr2"), ("Vr3", "vddr3"), ("Vr4", "vddr4"),
         ("Vb", "vddb"), ("Vx12", "vddx12"), ("Vx3", "vddx3"),
         ("Vsb", "vddsb"), ("Vsr", "vddsr"), ("Vsv", "vddsv"))
RAIL_NAMES = tuple(n for _, n in RAILS)

CLK_KINDS = ("base", "gate", "hold")
XOR_KINDS = ("std", "min")

#: the committed xor2 main-structure widths and their halved values (um)
XOR_MAIN = {"p": (1.68, 0.84), "n": (0.84, 0.42)}

W90_WIDTHS_PS = [500, 300, 200, 140, 100, 70, 50, 35, 25]


def _t(x: float) -> str:
    """Format a seconds value the way this deck family writes time tokens."""
    for div, suf in ((1e-3, "m"), (1e-6, "u"), (1e-9, "n"), (1e-12, "p")):
        if x >= div:
            return f"{x / div:.6g}{suf}"
    return f"{x:.6g}"


#: committed sky130_fd_pr device geometry (unitless, at .option scale=1u) of
#: the minimum-width 1.8 V core devices -- token-for-token what the committed
#: `ro_buf` / `xor2` input inverters carry -- so a halved main-structure
#: device is exactly a committed minimum-width device, not a re-derivation.
GEOM_MIN = {
    "p": "W=0.84 nf=1 ad=0.2436 as=0.2436 pd=2.26 ps=2.26 nrd=0.345238095238095",
    "n": "W=0.42 nf=1 ad=0.1218 as=0.1218 pd=1.42 ps=1.42 nrd=0.69047619047619",
}
NRS_MIN = {"p": "0.345238095238095", "n": "0.69047619047619"}

_MAIN_RE = re.compile(
    r"^(?P<inst>XM(?P<dev>[pn])[1-4]) (?P<nodes>\S+ \S+ \S+ \S+) sky130_fd_pr__(?P=dev)fet_01v8"
    r" L=0\.15 W=(?P<w>[0-9.]+) nf=1 ad=(?P<ad>[0-9.]+) as=(?P<as>[0-9.]+)"
    r" pd=(?P<pd>[0-9.]+) ps=(?P<ps>[0-9.]+) nrd=(?P<nrd>[0-9.]+)$")


def xor2_min_subckt() -> str:
    """`.subckt xor2_min`: the committed `xor2` with its main structure halved.

    Rewrites the eight two-line `XMp1..4` / `XMn1..4` cards of the committed
    `.subckt xor2` text (and nothing else) to the minimum-width geometry, so
    the only electrical difference from the committed gate is the main-
    structure width. Refuses (ValueError) if the committed text no longer
    has the shape it keys on.
    """
    text = DESIGN_LIB.read_text()
    start = text.index(".subckt xor2 ")
    end = text.index(".ends", start) + len(".ends")
    lines = text[start:end].splitlines()
    lines[0] = lines[0].replace(".subckt xor2 ", ".subckt xor2_min ", 1)
    out: list[str] = []
    n_dev = 0
    i = 0
    while i < len(lines):
        m = _MAIN_RE.match(lines[i])
        if not m:
            out.append(lines[i])
            i += 1
            continue
        kind = m["dev"]
        if float(m["w"]) != XOR_MAIN[kind][0]:
            raise ValueError(f"committed xor2 {m['dev']} width {m['w']} is not "
                             f"the {XOR_MAIN[kind][0]} this rewrite keys on")
        cont = lines[i + 1]
        mm = re.match(r"^\+ nrs=[0-9.]+ (.*)$", cont)
        if not mm:
            raise ValueError(f"unexpected continuation card: {cont!r}")
        out.append(f"{m['inst']} {m['nodes']} sky130_fd_pr__{kind}fet_01v8"
                   f" L=0.15 {GEOM_MIN[kind]}")
        out.append(f"+ nrs={NRS_MIN[kind]} {mm.group(1)}")
        n_dev += 1
        i += 2
    if n_dev != 8:
        raise ValueError(f"rewrote {n_dev} main-structure devices, expected 8")
    return "\n".join(out)


def deck_body(clk: str, xor: str, vdd: float) -> str:
    """The instrumented circuit body (no .lib/.temp/.tran/.meas: klt owns those)."""
    design = DESIGN_LIB.read_text()
    h: list[str] = []
    a = h.append
    a("* sampler_core sizing-study probe (issue #921): PRE-LAYOUT, instrumented.")
    a(f"* clk={clk} xor={xor}. sc_split = design/sampler_core.spice's own")
    a("* sampler_core with its shared vdd pin split into six consumer rails so")
    a("* each consumer's current is read on its own source. Devices and sizing")
    a("* are the committed ones (only xor=min halves the XOR main structure).")
    a("* Rings on vddr1..4; buffers on vddb; xa1/xa2 on vddx12; xa3 on vddx3;")
    a("* the xo sampler on vddsb; the four ring-tap samplers on vddsr; the")
    a("* raw_valid sampler on vddsv. Ts = 100 ns scale model of the 20 us deck:")
    a("* clk=base keeps the committed control's 49.8 % duty; clk=gate keeps the")
    a("* same rising edges and narrows the LOW (master-transparent) phase to")
    a("* 1 ns, the scale model of 200 ns at Ts = 20 us; clk=hold pins clk high.")
    a(".option scale=1u")
    a("")
    a("* ---- committed pre-layout library (design/sampler_core.spice) ----")
    h.extend(l.rstrip() for l in design.splitlines())
    if xor == "min":
        a("")
        a("* ---- resized combining gate (main structure halved to minimum) ----")
        h.extend(xor2_min_subckt().splitlines())
    a("")
    xg = "xor2" if xor == "std" else "xor2_min"
    a("* ---- instrumented sampler_core: six consumer rails in place of vdd ----")
    a(".subckt sc_split en1 en2 en3 en4 vddr1 vddr2 vddr3 vddr4 vddb vddx12 vddx3"
      " vddsb vddsr vddsv vss clk rst_n"
      " raw_bit raw_valid ring_bit1 ring_bit2 ring_bit3 ring_bit4")
    a("xr1 en1 rn1 vddr1 vss ro_ring5 wstv=0.42 lstv=2 cld=0.5f")
    a("xr2 en2 rn2 vddr2 vss ro_ring5 wstv=0.44 lstv=2 cld=0.5f")
    a("xr3 en3 rn3 vddr3 vss ro_ring5 wstv=0.46 lstv=2 cld=0.5f")
    a("xr4 en4 rn4 vddr4 vss ro_ring5 wstv=0.48 lstv=2 cld=0.5f")
    for i in (1, 2, 3, 4):
        a(f"xb{i} rn{i} ro{i} vddb vss ro_buf")
    a(f"xa1 ro1 ro2 t1 vddx12 vss {xg}")
    a(f"xa2 ro3 ro4 t2 vddx12 vss {xg}")
    a(f"xa3 t1 t2 xo vddx3 vss {xg}")
    a("xsb xo clk rst_n raw_bit vddsb vss sampler_dff")
    a("xsv vddsv clk rst_n raw_valid vddsv vss sampler_dff")
    for i in (1, 2, 3, 4):
        a(f"xsr{i} ro{i} clk rst_n ring_bit{i} vddsr vss sampler_dff")
    a(".ends")
    a("")
    a("* ---- supplies: ring rails, then the six shared-VDD consumers --------")
    for src, net in RAILS:
        a(f"{src} {net} 0 dc {vdd:g}")
    a("")
    a("* ---- stimulus (control deck's own release instants) -----------------")
    for i in (1, 2, 3, 4):
        a(f"Ven{i} en{i} 0 PULSE(0 {vdd:g} 5n {_t(EDGE_S)} {_t(EDGE_S)} 1u 2u)")
    a(f"Vrst_n rst_n 0 PULSE(0 {vdd:g} 300n {_t(EDGE_S)} {_t(EDGE_S)} 10u 20u)")
    if clk == "hold":
        a(f"Vclk clk 0 dc {vdd:g}")
    else:
        high = BASE_HIGH_S if clk == "base" else GATE_HIGH_S
        a(f"Vclk clk 0 PULSE(0 {vdd:g} {_t(CLK_T0_S)} {_t(EDGE_S)} {_t(EDGE_S)}"
          f" {_t(high)} {_t(PERIOD_S)})")
    a("xsc en1 en2 en3 en4 vddr1 vddr2 vddr3 vddr4 vddb vddx12 vddx3 vddsb vddsr vddsv 0"
      " clk rst_n raw_bit raw_valid ring_bit1 ring_bit2 ring_bit3 ring_bit4 sc_split")
    a("")
    a(".ic v(xsc.ro1)=0 v(xsc.ro2)=0 v(xsc.ro3)=0 v(xsc.ro4)=0")
    a("")
    a(".save v(xsc.ro1) v(xsc.ro2) v(xsc.ro3) v(xsc.ro4) v(xsc.xo) v(xsc.t1) v(xsc.t2)")
    a(".save v(raw_bit) v(raw_valid) v(ring_bit1) v(ring_bit2) v(ring_bit3) v(ring_bit4)")
    a(".save " + " ".join(f"i({src})" for src, _ in RAILS))
    return "\n".join(h) + "\n"


def measurements(clk: str, vdd: float) -> list[dict]:
    meas: list[dict] = []

    def avg(name: str, expr: str, w: tuple[float, float]):
        meas.append({"name": name, "unit": "A",
                     "spice": f".meas tran {name} AVG {expr} FROM={_t(w[0])} TO={_t(w[1])}"})

    for src, net in RAILS:
        avg(f"i_{net}_act", f"i({src})", W_ACT)
        avg(f"i_{net}_rst", f"i({src})", W_RST)
    for i in (1, 2, 3, 4):
        for tag, rise in (("a", 3), ("b", 13)):
            meas.append({"name": f"r{i}{tag}", "unit": "s",
                         "spice": f".meas tran r{i}{tag} when v(xsc.ro{i})={0.5 * vdd:.6g} rise={rise}"})
    for tag, kind in (("max", "MAX"), ("min", "MIN"), ("avg", "AVG")):
        meas.append({"name": f"xo_{tag}", "unit": "V",
                     "spice": f".meas tran xo_{tag} {kind} v(xsc.xo) FROM={_t(W_ACT[0])} TO={_t(W_ACT[1])}"})
    if clk == "hold":
        return meas
    # captured values 50 ns into each low phase, the control deck's own snapshots
    for i, t in enumerate((400e-9, 500e-9, 600e-9, 700e-9, 800e-9), 1):
        for out in ("raw_bit", "raw_valid", "ring_bit1", "ring_bit2",
                    "ring_bit3", "ring_bit4"):
            meas.append({"name": f"snap{i}_{out}", "unit": "V",
                         "spice": f".meas tran snap{i}_{out} FIND v({out}) AT={_t(t)}"})
    # the sampling instant itself: v(xo) at each capture (rising) edge
    for i, t in enumerate((420e-9, 520e-9, 620e-9, 720e-9), 1):
        meas.append({"name": f"xo_at_edge{i}", "unit": "V",
                     "spice": f".meas tran xo_at_edge{i} FIND v(xsc.xo) AT={_t(t - 1e-11)}"})
    return meas


def render_request(outdir: Path, *, corner: str, temp_c: float, vdd: float,
                   clk: str, xor: str) -> tuple[dict[str, str], dict]:
    """The files of one probe request directory, in memory: (files, request)."""
    body = deck_body(clk, xor, vdd)
    meas = measurements(clk, vdd)
    request = {
        "netlist": "netlist.cir",
        "engine": "ngspice",
        "backend": "local",
        "netlist_source": "schematic",
        "models": {"pdk": PDK, "lib": LIB},
        "corners": {
            "process": [corner],
            "temperature_c": [temp_c],
            "supply_v": {src: [vdd] for src, _ in RAILS},
        },
        "analysis": {"kind": "tran", "args": f"{TSTEP} {TSTOP} uic"},
        "measurements": meas,
        "options": {"keep_artifacts": False, "save_mode": "netlist",
                    "ngspice_init": ["set measureprec=12", "set numdgt=12"]},
    }
    plan = {
        "name": outdir.name,
        "purpose": "issue #921 sizing-study probe (pre-layout, instrumented rail split)",
        "level": "projected (schematic)",
        "netlist_sha256": sha256_text(body),
        "design_lib": {"path": str(DESIGN_LIB.relative_to(REPO)),
                       "sha256": sha256_file(DESIGN_LIB)},
        "variant": {"clk": clk, "xor": xor,
                    "clk_high_s": None if clk == "hold" else
                    (BASE_HIGH_S if clk == "base" else GATE_HIGH_S)},
        "timing": {"ts_s": PERIOD_S, "clk_t0_s": CLK_T0_S,
                   "edge_s": EDGE_S, "en_release_s": 5e-9, "rst_release_s": 300e-9,
                   "tstep": TSTEP, "tstop": TSTOP, "uic": True},
        "windows": {"w_rst_s": list(W_RST), "w_act_s": list(W_ACT)},
        "analysis": request["analysis"],
        "corners": request["corners"],
        "measurement_count": len(meas),
    }
    files = {"netlist.cir": body,
             "request.json": json.dumps(request, indent=2) + "\n",
             "plan.json": json.dumps(plan, indent=2, sort_keys=True) + "\n"}
    return files, request


def make_request(outdir: Path, **kw) -> dict:
    files, request = render_request(outdir, **kw)
    _publish.publish(outdir, files)
    return request


def w90_body(xor: str, vdd: float) -> str:
    """sim/xor-combining-bandwidth/'s own nine-gate pulse-width sweep, on one XOR variant."""
    design = DESIGN_LIB.read_text()
    gate = "xor2" if xor == "std" else "xor2_min"
    h: list[str] = []
    a = h.append
    a("* issue #921 sizing study: the xor-combining-bandwidth w_90 sweep")
    a("* (sim/xor-combining-bandwidth/testbench/tb_xor2_pulse_width.spice) on")
    a(f"* {gate}. Nine identical gates, each driven by a 50 % duty PULSE whose")
    a("* high time is 8 ps longer than the swept half-period w, each output")
    a("* loaded by one further gate input -- the committed deck's own method.")
    a(".option scale=1u")
    h.extend(l.rstrip() for l in design.splitlines())
    if xor == "min":
        h.extend(xor2_min_subckt().splitlines())
    a(f"Vdd vdd 0 dc {vdd:g}")
    for i, w in enumerate(W90_WIDTHS_PS, 1):
        # the committed deck's own rule: half-period w, high = w - 8 ps,
        # period = 2w (8 ps rise + 8 ps fall inside the high time)
        high = w - 8
        period = 2 * w
        a(f"Va{i} a{i} 0 PULSE(0 {vdd:g} 2n 8p 8p {high}p {period}p)")
        a(f"xu{i} a{i} 0 y{i} vdd 0 {gate}")
        a(f"xl{i} y{i} 0 z{i} vdd 0 {gate}")
    a(".save " + " ".join(f"v(y{i})" for i in range(1, 10)) + " v(a1) v(y1)")
    return "\n".join(h) + "\n"


def w90_measurements(vdd: float) -> list[dict]:
    meas: list[dict] = []
    for i in range(1, 10):
        for tag, kind in (("x", "MAX"), ("n", "MIN")):
            meas.append({"name": f"v{tag}{i}", "unit": "V",
                         "spice": f".meas tran v{tag}{i} {kind} v(y{i}) FROM=8n TO=12n"})
    meas.append({"name": "ta1", "unit": "s",
                 "spice": f".meas tran ta1 when v(a1)={0.5 * vdd:.6g} rise=5"})
    meas.append({"name": "ty1", "unit": "s",
                 "spice": f".meas tran ty1 when v(y1)={0.5 * vdd:.6g} rise=5"})
    return meas


def render_w90_request(outdir: Path, *, corner: str, temp_c: float, vdd: float,
                       xor: str) -> tuple[dict[str, str], dict]:
    body = w90_body(xor, vdd)
    meas = w90_measurements(vdd)
    request = {
        "netlist": "netlist.cir",
        "engine": "ngspice",
        "backend": "local",
        "netlist_source": "schematic",
        "models": {"pdk": PDK, "lib": LIB},
        "corners": {"process": [corner], "temperature_c": [temp_c],
                    "supply_v": {"vdd": [vdd]}},
        "analysis": {"kind": "tran", "args": "0.5p 12n"},
        "measurements": meas,
        "options": {"keep_artifacts": False, "save_mode": "netlist",
                    "ngspice_init": ["set measureprec=12", "set numdgt=12"]},
    }
    plan = {
        "name": outdir.name,
        "purpose": "issue #921 sizing study: w_90 of one XOR variant (pre-layout)",
        "level": "projected (schematic)",
        "method": "sim/xor-combining-bandwidth/testbench/tb_xor2_pulse_width.spice",
        "method_sha256": sha256_file(W90_TEMPLATE),
        "widths_ps": W90_WIDTHS_PS,
        "netlist_sha256": sha256_text(body),
        "design_lib": {"path": str(DESIGN_LIB.relative_to(REPO)),
                       "sha256": sha256_file(DESIGN_LIB)},
        "variant": {"xor": xor},
        "analysis": request["analysis"],
        "corners": request["corners"],
        "measurement_count": len(meas),
    }
    files = {"netlist.cir": body,
             "request.json": json.dumps(request, indent=2) + "\n",
             "plan.json": json.dumps(plan, indent=2, sort_keys=True) + "\n"}
    return files, request


def make_w90_request(outdir: Path, **kw) -> dict:
    files, request = render_w90_request(outdir, **kw)
    _publish.publish(outdir, files)
    return request


def render_set(outroot: Path, which: str) -> list[tuple[Path, dict[str, str]]]:
    """Render (never write) the request directories of one probe set."""
    out: list[tuple[Path, dict[str, str]]] = []
    if which in ("split", "all"):
        combos = [("base", "std"), ("gate", "std"), ("hold", "std"),
                  ("base", "min"), ("gate", "min")]
        for clk, xor in combos:
            for temp_c, tag in FF_POINTS:
                d = outroot / f"split-{clk}-{xor}-{tag}-1.98V"
                out.append((d, render_request(d, corner="ff", temp_c=temp_c, vdd=VDD_FF,
                                              clk=clk, xor=xor)[0]))
    if which in ("entropy", "all"):
        corner, temp_c, vdd, tag = ENTROPY_POINT
        for clk, xor in (("base", "std"), ("gate", "std"), ("base", "min"), ("gate", "min")):
            d = outroot / f"entropycorner-{clk}-{xor}-{tag}-1.62V"
            out.append((d, render_request(d, corner=corner, temp_c=temp_c, vdd=vdd,
                                          clk=clk, xor=xor)[0]))
    if which in ("w90", "all"):
        for xor in XOR_KINDS:
            d = outroot / f"w90-{xor}-m40C-1.98V"
            out.append((d, render_w90_request(d, corner="ff", temp_c=-40.0, vdd=VDD_FF,
                                              xor=xor)[0]))
            d = outroot / f"w90-{xor}-m40C-1.62V"
            out.append((d, render_w90_request(d, corner="ss", temp_c=-40.0, vdd=1.62,
                                              xor=xor)[0]))
    return out


def emit(outroot: Path, which: str) -> list[Path]:
    """Write the request directories of one probe set; return them.

    The whole set is rendered and checked first: a directory that already
    holds a report/job/error whose inputs would change refuses the set, and
    nothing is written (`_publish.EvidenceConflict`).
    """
    batch = render_set(outroot, which)
    _publish.publish_batch(batch)
    return [d for d, _ in batch]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("outdir", type=Path,
                    help="output directory (usually sim/sampler-core-sizing-study/corners)")
    ap.add_argument("--set", choices=("split", "entropy", "w90", "all"), default="all")
    args = ap.parse_args(argv)
    try:
        written = emit(args.outdir, args.set)
    except _publish.EvidenceConflict as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    for d in written:
        req = json.loads((d / "request.json").read_text())
        c = req["corners"]
        print(f"wrote {d} ({c['process'][0]}/{c['temperature_c'][0]:+g}C, "
              f"{len(req['measurements'])} measurements)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
