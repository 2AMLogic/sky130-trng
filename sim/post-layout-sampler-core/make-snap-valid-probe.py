#!/usr/bin/env python3
"""Emit the ff / +125 C / 1.98 V single-corner probe deck of issue #865.

PR #628's hot 20 us report reads `x_snap_valid` = 0.000397 V (logic LOW)
while the other three `*_snap_valid` legs read 1.98 V. `raw_valid` should be
deterministic: `design/sampler_core.spice` ties the `d` pin of its sampler
(`xsv`) to `vdd`. This probe is the archived hot deck plus `.save` lines and
`.meas` cards only -- no card of the archived deck is edited, so its circuit
and stimulus are exactly PR #628's (the plan pins the archived deck's sha256
and the generator refuses to emit a probe whose base is not that deck).

What it adds:

* the extracted samplers' internal nodes, mapped from the committed PEX
  library (`layout/pex-sampler-core/sampler_core_pex.spice`) by connectivity,
  never by spelling: for every one of the six sampler_dff copies, which
  top-level net feeds its input gate (`xo`, `ro1`-`ro4` or `vdd`) and which
  library port its output inverter drives. The map is what shows that the
  library's `raw_valid` port is driven by the sampler whose input is `xo`
  and that the `vdd`-tied sampler drives the `ring_bit1` port
  (`layout/pex-sampler-core/pex.json` names six extractor nets by explicit,
  order-sensitive `$N` aliases; `layout/sampler_core/lvs.json`, the record
  the descriptor says they were built from, assigns four of them to other
  ports -- the re-extraction of #181 renumbered the `$N` nets).
* clock, reset, both ports' outputs and the two samplers' master/slave
  nodes at the reset release, before and after the 20.32 us capture edge,
  over the two hold phases (clk high 20.32-30.28 us: slave transparent;
  clk low 30.28-40.32 us: slave opaque) and at the 35.3 us snapshot.

Run it (one corner, one ngspice, local -- the batch leg took 2758 s):

    python3 sim/post-layout-sampler-core/make-snap-valid-probe.py \\
        sim/post-layout-sampler-core/corners
    klt sim sim/post-layout-sampler-core/corners/ts20u-125C-1.98V-probe/request.json \\
        --backend local -o sim/post-layout-sampler-core/corners/ts20u-125C-1.98V-probe \\
        --outdir <scratch>

The request carries PR #628's 74 cards (the two `*_snap_valid` snapshots
now with the generator's rail limits) plus the probe cards, so the report
both reproduces the archived power totals and grades the deterministic
output. Nothing here simulates anything.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "layout" / "bin"))
from _hashing import sha256_file, sha256_text  # noqa: E402

ARCHIVE = HERE / "corners" / "ts20u-125C-1.98V"
PEX_LIB = REPO / "layout" / "pex-sampler-core" / "sampler_core_pex.spice"
PEX_DESCRIPTOR = REPO / "layout" / "pex-sampler-core" / "pex.json"
LVS_RECORD = REPO / "layout" / "sampler_core" / "lvs.json"
DESIGN_LIB = REPO / "design" / "sampler_core.spice"
#: the library PR #628's hot run (and so this probe) was simulated on, and the
#: sizing study's hashed snapshot of its descriptor alias table. Issue #942
#: re-derived the live library's six output aliases, so the live library is no
#: longer the one the archived deck inlined; the probe stays bound to the one
#: the archived run used, recovered from the committed probe deck.
STALE_LIBRARY_SHA256 = "2aad0267cba9c927a33ab2adfc9f869f962137ac089393a3a79b59d950f05521"
STALE_ALIAS_TABLE = REPO / "sim" / "sampler-core-sizing-study" / "analysis" / "fleet-wiring.json"
#: tracked verbatim copy of that library (layout/pex-sampler-core/sampler_core_pex.spice
#: at da45e124, before #942). The probe deck itself is gitignored, so it cannot
#: be the source on a fresh checkout; this file is, and its sha is re-checked.
ARCHIVED_LIBRARY = HERE / "corners" / "ts20u-125C-1.98V-probe" / "archived_pex_library.spice"
LIB_BEGIN = "* ---- committed post-layout library (sampler_core_pex) ----\n"
LIB_END = "\n* ---- substrate return node"

CORE = "sampler_core_pex__core"
WRAPPER = "sampler_core_pex"
#: the extracted leg's instance of the wrapper (make-ts20u-requests.py deck_body)
DUT = "xarr"
#: the wrapper's single instance of the core
CORE_INSTANCE = "xpex"

OUTPUT_PORTS = ("raw_bit", "raw_valid", "ring_bit1", "ring_bit2",
                "ring_bit3", "ring_bit4")

# instants (seconds). E1/E2/E3 = rising clk edges (320 ns + k*Ts),
# F1/F2 = falling edges. The slave latch is transparent while clk is high.
E2 = 320e-9 + 20e-6
F2 = E2 + 9.96e-6
E3 = E2 + 20e-6
PRE_E2 = E2 - 1e-9      # 1 ns before the capture edge
POST_E2 = E2 + 20e-9    # 20 ns after it: both latches settled
PRE_F2 = F2 - 10e-9
POST_F2 = F2 + 20e-9
SNAP = 35.3e-6
HOLD_HI = (E2 + 80e-9, PRE_F2)     # clk high after E2: slave transparent
HOLD_LO = (POST_F2, E3 - 20e-9)    # clk low after F2: slave opaque


def _gen():
    spec = importlib.util.spec_from_file_location(
        "make_ts20u_requests", HERE / "make-ts20u-requests.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


class _Netlist:
    """The committed PEX core as a device list over DC-connected net groups.

    The extractor splits every layout net into fragments joined by via/wire
    resistors; a union-find over the resistors regroups them. MOSFET
    terminals are never merged.
    """

    def __init__(self, path: Path):
        lines = path.read_text().splitlines()
        i0 = next(i for i, l in enumerate(lines)
                  if l.startswith(f".subckt {CORE} "))
        i1 = next(i for i, l in enumerate(lines)
                  if l.startswith(f".ends {CORE}"))
        self.ports = lines[i0].split()[2:]
        self.mos: list[tuple[str, str, str, str, str, str]] = []
        parent: dict[str, str] = {}

        def find(x: str) -> str:
            while parent.setdefault(x, x) != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for line in lines[i0 + 1:i1]:
            if not line or line.startswith("*"):
                continue
            t = line.split()
            if t[0].startswith("X") and len(t) >= 5:
                model = t[5] if len(t) > 5 else ""
                kind = "p" if "pfet" in model else "n"
                self.mos.append((t[0], t[1], t[2], t[3], t[4], kind))
            elif t[0].startswith("R") and len(t) >= 4:
                parent[find(t[1])] = find(t[2])
            elif t[0].startswith("C"):
                pass
            else:
                raise SystemExit(f"unparsed card in {CORE}: {line[:80]}")
        self.find = find
        self.port_of: dict[str, str] = {}
        for p in self.ports:
            self.port_of.setdefault(find(p), p)

    def comp(self, net: str) -> str:
        return self.find(net)

    def named(self, comp: str) -> str | None:
        return self.port_of.get(comp)

    def of(self, kind: str, *term: str):
        """MOSFETs of polarity `kind` whose (d, g, s, b) components match.

        A wildcard is ``None``. The core promotes several sampler-internal
        nets to ports (``m``, ``s``, ``qb`` ...), so ``named()`` is no guide
        to what is a top-level signal: pass the port's component instead.
        """
        out = []
        for name, d, g, s, b, k in self.mos:
            if k != kind:
                continue
            c = (self.comp(d), self.comp(g), self.comp(s), self.comp(b))
            if all(w is None or w == v for w, v in zip(term, c)):
                out.append((name, d, g, s, b, k, c))
        return out

    def one(self, what: str, kind: str, *term: str):
        hits = self.of(kind, *term)
        if len(hits) != 1:
            raise SystemExit(f"{what}: expected one device, found {len(hits)}")
        return hits[0]


def map_samplers(pex: Path = PEX_LIB) -> list[dict]:
    """The six sampler copies of the PEX core, traced by connectivity.

    Each entry names the library port the output inverter drives, the
    top-level net on the input gate, and the fragments to probe. Entries
    follow OUTPUT_PORTS; the extractor's fragment numbers carry no copy
    index, so they are never parsed.
    """
    N = _Netlist(pex)
    vdd, vss = N.comp("vdd"), N.comp("vss")
    clk = N.comp("clk")
    rst = N.comp("rst_n")
    top = {N.comp(n): n for n in ("xo", "ro1", "ro2", "ro3", "ro4")}
    samplers = []
    # Each sampler_dff carries its own clock inverter, so its clkb is its own
    # net (the core exposes five of them as ports clkbn1..5). Start from the
    # input gate's pfet (d clk m vdd) with d a ring tap, the combining node
    # or vdd; the nfet on the same d and m names that sampler's clkb. The
    # slave's feedback gate (qb clk s vdd) has no such d.
    for tg_p in N.of("p", None, clk, None, vdd):
        if N.comp(tg_p[1]) not in top and N.comp(tg_p[1]) != vdd:
            continue
        d, m = tg_p[1], tg_p[3]
        dc, mc = N.comp(d), N.comp(m)
        tg_n = N.one("input gate nfet", "n", dc, None, mc, vss)
        clkb = N.comp(tg_n[2])
        nand_n = N.one("master NAND nfet", "n", None, mc, None, vss)
        mbc = N.comp(nand_n[1])
        inv = N.one("master inverter nfet", "n", None, mbc, vss, vss)
        mcc = N.comp(inv[1])
        N.one("master feedback nfet", "n", mcc, clk, mc, vss)
        stg = N.one("slave gate nfet", "n", mbc, clk, None, vss)
        sc = N.comp(stg[3])
        out = N.one("output inverter nfet", "n", None, sc, vss, vss)
        qc = N.comp(out[1])
        snand = N.one("slave NAND nfet", "n", None, qc, None, vss)
        qbc = N.comp(snand[1])
        N.one("slave feedback nfet", "n", qbc, clkb, sc, vss)
        rst_p = N.one("master reset pfet", "p", mbc, rst, None, vdd)
        srst_p = N.one("slave reset pfet", "p", qbc, rst, None, vdd)
        samplers.append({
            "port": N.named(qc),
            "d_net": N.named(dc) or d,
            "q_fragment": out[1],
            "nodes": {
                "d": tg_p[1], "m": tg_n[3], "m_nand": nand_n[2],
                "mb": stg[1], "mb_nand": nand_n[1], "mc": inv[1],
                "s": out[2], "s_gate": stg[3], "qb": snand[1],
                "clkb": tg_n[2], "clk": tg_p[2],
                "rst_n": rst_p[2], "rst_n_slave": srst_p[2],
            },
        })
    by_port = {s["port"]: s for s in samplers}
    if len(samplers) != len(OUTPUT_PORTS) or sorted(by_port) != sorted(OUTPUT_PORTS):
        raise SystemExit(f"sampler map covers {sorted(by_port)}, not {OUTPUT_PORTS}")
    samplers = [by_port[p] for p in OUTPUT_PORTS]
    for s in samplers:
        for k, v in s["nodes"].items():
            s["nodes"][k] = f"{DUT}.{CORE_INSTANCE}.{v}"
    return samplers


def lvs_assignment() -> dict[str, str]:
    """`layout/sampler_core/lvs.json`'s net for each of the six output ports."""
    lvs = json.loads(LVS_RECORD.read_text())
    if lvs.get("status") != "match":
        raise SystemExit("lvs.json is not a match record")
    out = {}
    for e in lvs["net_correspondence"]:
        ref = e["reference"].lower()
        if ref in OUTPUT_PORTS and e.get("pin"):
            out[ref] = e["layout"]
    if sorted(out) != sorted(OUTPUT_PORTS):
        raise SystemExit("lvs.json does not name all six sampler output pins")
    return out


def descriptor_aliases(stale: bool = False) -> dict[str, str]:
    """{port: extractor net} for the six output ports, from the live descriptor
    or (``stale``) the sizing study's snapshot of the table #628's library used."""
    if stale:
        table = json.loads(STALE_ALIAS_TABLE.read_text())["net_aliases"]
    else:
        desc = json.loads(PEX_DESCRIPTOR.read_text())
        table = next(c for c in desc["cells"] if c["name"] == WRAPPER)["net_aliases"]
    return {a.lower(): n for n, a in table.items() if a.lower() in OUTPUT_PORTS}


def archived_library() -> str:
    """The PEX library block PR #628's deck inlined, from the tracked evidence copy.

    Refuses anything that does not hash to the plan-pinned library.
    """
    lib = ARCHIVED_LIBRARY.read_text()
    if sha256_text(lib) != STALE_LIBRARY_SHA256:
        raise SystemExit("the committed archived library copy is not the archived one")
    return lib


def design_sources() -> dict[str, str]:
    """`design/sampler_core.spice`: the net on each sampler's `d` pin, by output."""
    out = {}
    for line in DESIGN_LIB.read_text().splitlines():
        t = line.split()
        if len(t) == 8 and t[0].startswith("xs") and t[7] == "sampler_dff":
            out[t[4]] = t[1]
    if sorted(out) != sorted(OUTPUT_PORTS):
        raise SystemExit("design/sampler_core.spice does not name six sampler_dff outputs")
    return out


def probe_measurements(gen, s0: dict, s1: dict) -> list[dict]:
    """The probe's own `.meas` cards (PR #628's 74 come from the generator)."""
    t = gen._t
    meas: list[dict] = []

    def m(name: str, card: str, unit: str = "V"):
        meas.append({"name": name, "unit": unit, "spice": f".meas tran {name} {card}"})

    def find(name: str, node: str, at: float):
        m(name, f"FIND v({node}) AT={t(at)}")

    def mm(name: str, node: str, w: tuple[float, float]):
        m(f"{name}_min", f"MIN v({node}) FROM={t(w[0])} TO={t(w[1])}")
        m(f"{name}_max", f"MAX v({node}) FROM={t(w[0])} TO={t(w[1])}")

    # -- clock and reset as the extracted leg sees them
    for k in (1, 2, 3):
        m(f"p_clk_r{k}", f"WHEN v(pclk)=0.99 RISE={k}", "s")
    for k in (1, 2):
        m(f"p_clk_f{k}", f"WHEN v(pclk)=0.99 FALL={k}", "s")
    find("p_rst_pin_rst", "prst_n", 250e-9)
    m("p_rst_pin_min", f"MIN v(prst_n) FROM={t(310e-9)} TO={t(40.4e-6)}")
    for tag, s in (("s0", s0), ("s1", s1)):
        find(f"p_rst_{tag}_rst", s["nodes"]["rst_n"], 250e-9)
        for k in ("rst_n", "rst_n_slave"):
            m(f"p_rst_{tag}_{k}_min",
              f"MIN v({s['nodes'][k]}) FROM={t(310e-9)} TO={t(40.4e-6)}")

    # -- the sampler behind the `raw_valid` port (s0) and behind `ring_bit1` (s1)
    for tag, s, port in (("s0", s0, "praw_valid"), ("s1", s1, "pring_bit1")):
        n = s["nodes"]
        find(f"p_{tag}_d_pre_e2", n["d"], PRE_E2)
        find(f"p_{tag}_d_at_e2", n["d"], E2)
        find(f"p_{tag}_m_pre_e2", n["m"], PRE_E2)
        find(f"p_{tag}_m_post_e2", n["m"], POST_E2)
        mm(f"p_{tag}_m_hi", n["m"], HOLD_HI)
        for k in ("mb", "mc", "s", "qb"):
            find(f"p_{tag}_{k}_pre_e2", n[k], PRE_E2)
            find(f"p_{tag}_{k}_post_e2", n[k], POST_E2)
        find(f"p_{tag}_q_rst", port, 250e-9)
        find(f"p_{tag}_q_post_e1", port, 400e-9)
        find(f"p_{tag}_q_pre_e2", port, PRE_E2)
        find(f"p_{tag}_q_post_e2", port, POST_E2)
        find(f"p_{tag}_q_pre_f2", port, PRE_F2)
        find(f"p_{tag}_q_post_f2", port, POST_F2)
        mm(f"p_{tag}_s_hi", n["s"], HOLD_HI)
        mm(f"p_{tag}_s_lo", n["s"], HOLD_LO)
        mm(f"p_{tag}_q_hi", port, HOLD_HI)
        mm(f"p_{tag}_q_lo", port, HOLD_LO)

    # -- the combining node the `raw_valid` port's sampler actually samples
    find("p_xo_pre_e2", f"{DUT}.xo", PRE_E2)
    find("p_xo_at_e2", f"{DUT}.xo", E2)
    find("p_xo_post_e2", f"{DUT}.xo", POST_E2)

    # -- in-deck schematic control (xctl): the same instants on `raw_valid`
    #    (d tied to vdd) and `raw_bit` (d = xo)
    find("p_ss_valid_rst", "raw_valid", 250e-9)
    find("p_ss_valid_post_e1", "raw_valid", 400e-9)
    mm("p_ss_valid_hold", "raw_valid", (400e-9, E3 - 20e-9))
    find("p_ss_bit_pre_e2", "raw_bit", PRE_E2)
    find("p_ss_bit_post_e2", "raw_bit", POST_E2)
    mm("p_ss_bit_lo", "raw_bit", HOLD_LO)
    find("p_ss_xo_pre_e2", "xctl.xo", PRE_E2)
    return meas


def probe_saves(s0: dict, s1: dict) -> list[str]:
    saves = ["v(pclk)", "v(prst_n)", "v(clk)", "v(rst_n)", f"v({DUT}.xo)"]
    for s in (s0, s1):
        saves += [f"v({v})" for v in s["nodes"].values()]
    return saves


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("outdir", type=Path,
                    help="corners directory (usually sim/post-layout-sampler-core/corners)")
    args = ap.parse_args(argv)
    gen = _gen()
    live = PEX_LIB.read_text()
    stale = sha256_text(live) != STALE_LIBRARY_SHA256
    lib_text = archived_library() if stale else live
    with tempfile.TemporaryDirectory() as ltd:
        lib_path = Path(ltd) / "archived_pex.spice"
        lib_path.write_text(lib_text)
        samplers = map_samplers(lib_path)
    by_port = {s["port"]: s for s in samplers}
    s0, s1 = by_port["raw_valid"], by_port["ring_bit1"]

    archived_plan = json.loads((ARCHIVE / "plan.json").read_text())
    archived_sha = archived_plan["netlist_sha256"]
    with tempfile.TemporaryDirectory() as td:
        base_req = gen.make_request(Path(td) / "base", 125.0)
    body = gen.deck_body(False)
    if stale:
        if body.count(live.rstrip("\n")) != 1:
            raise SystemExit("base deck does not inline the live library once")
        body = body.replace(live.rstrip("\n"), lib_text.rstrip("\n"), 1)
    if sha256_text(body) != archived_sha:
        raise SystemExit("base deck is not PR #628's hot deck")
    saves = probe_saves(s0, s1)
    extra = ["", "* ---- issue #865 probe: saved nodes (no circuit change) ---------"]
    for i in range(0, len(saves), 6):
        extra.append(".save " + " ".join(saves[i:i + 6]))
    deck = body + "\n".join(extra) + "\n"

    dest = args.outdir / "ts20u-125C-1.98V-probe"
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "netlist.cir").write_text(deck)
    meas = list(base_req["measurements"]) + probe_measurements(gen, s0, s1)
    names = [m["name"] for m in meas]
    if len(set(names)) != len(names):
        raise SystemExit("duplicate measurement name")
    request = dict(base_req)
    request.pop("batch", None)
    request.update(backend="local", measurements=meas)
    # the trace needs the rawfile: with save_mode netlist only the deck's own
    # .save set is written, and only when waveforms is on as well
    request["options"] = {**request["options"], "waveforms": True}
    (dest / "request.json").write_text(json.dumps(request, indent=2) + "\n")

    aliases = descriptor_aliases(stale)
    lvs = lvs_assignment()
    design = design_sources()
    # which design net each extractor net is, by the LVS record matching the
    # library under analysis (the fleet-wiring.json snapshot when stale)
    lvs_source = STALE_ALIAS_TABLE if stale else LVS_RECORD
    lvs_by_layout = {e["layout"].upper(): e["reference"].lower()
                     for e in json.loads(lvs_source.read_text())["net_correspondence"]}
    ports = {}
    for p in OUTPUT_PORTS:
        net = aliases.get(p)
        ports[p] = {
            "descriptor_net": net,
            "lvs_net_for_that_extractor_net": lvs_by_layout.get((net or "").upper()),
            "design_d_pin": design[p],
            "library_d_pin": by_port[p]["d_net"],
            "agrees": (lvs_by_layout.get((net or "").upper()) == p
                       and by_port[p]["d_net"] == design[p]),
        }
    plan = {
        "name": dest.name,
        "purpose": "issue #865: why x_snap_valid reads LOW at ff/125C/1.98V extracted",
        "archived_run": {"directory": str(ARCHIVE.relative_to(REPO)),
                         "netlist_sha256": archived_sha,
                         "report": "report.json"},
        "netlist_sha256": sha256_text(deck),
        "netlist_delta": "appended .save lines only; every archived card unchanged",
        "request_delta": {"backend": "local (no batch block)",
                          "options.waveforms": "true (the rawfile for the trace)",
                          "measurements": "the archived 74 (two now with rail limits) plus the probe cards"},
        "design_lib": archived_plan["design_lib"],
        "pex_lib": archived_plan["pex_lib"],
        "timing": archived_plan["timing"],
        "analysis": request["analysis"],
        "corners": request["corners"],
        "archived_measurement_count": len(base_req["measurements"]),
        "probe_measurement_count": len(meas) - len(base_req["measurements"]),
        "saved_probe_nodes": saves,
        "instants_s": {"e2": E2, "f2": F2, "e3": E3, "pre_e2": PRE_E2,
                       "post_e2": POST_E2, "pre_f2": PRE_F2, "post_f2": POST_F2,
                       "snapshot": SNAP, "hold_hi": list(HOLD_HI),
                       "hold_lo": list(HOLD_LO)},
        "sampler_map": samplers,
        "alias_check": {
            "descriptor": str(PEX_DESCRIPTOR.relative_to(REPO)),
            "lvs_record": str(LVS_RECORD.relative_to(REPO)),
            "ports": ports,
            "mismatched_ports": sorted(p for p, r in ports.items() if not r["agrees"]),
        },
    }
    (dest / "plan.json").write_text(json.dumps(plan, indent=2, sort_keys=True) + "\n")
    print(f"wrote {dest} ({len(meas)} measurements, deck {plan['netlist_sha256'][:12]})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
