#!/usr/bin/env python3
"""Liberty pin-energy activity ESTIMATE of the digital half's switching power.

Gate-level activity from Icarus Verilog on ``layout/trng_digital/trng_digital.routed.v``
(the gate model's source and the digital half of ``layout/trng_whole``) under the
full-period stimulus of ``ir/active-period.py`` (clk 1.8 V from 320 ns, Ts = 20 us,
rst_n released at 300 ns, the bus quiet, the sampler's ``raw_valid`` one clk edge
after reset), counted over the analog measurement window 320-20320 ns and priced
with the repo's pinned Liberty views: every input-pin toggle costs the receiver's
``internal_power`` at the nominal slew index plus its pin capacitance at the view's
voltage; every output toggle (every clock toggle for a flop's clock-related output
arc) costs the driver's output ``internal_power`` at that slew and the summed pin load.

Level: ESTIMATE (gate-level activity x Liberty pin energies). Not a measurement, not
transistor level. Omitted: wire capacitance (connectivity-only extract), driver
short-circuit energy beyond the tables, slews (one nominal index), the analog run's
own sampler-side drivers of ``raw_bit`` / ``raw_valid``. It never enters a measured
sum and cannot meet the 500 uW target. Leakage is separate (``digital-leakage.py``).

Usage: digital-switching.py [--libs-ref DIR] [--window-ns A B] [--format json|text]
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "layout" / "bin"))
sys.path.insert(0, str(REPO / "sim/post-layout-whole-block"))
import pvt_deck_map as pvt
from _hashing import sha256_file, sha256_text  # noqa: E402

ROUTED_V = REPO / "layout/trng_digital/trng_digital.routed.v"
DEFAULT_LIBS = Path.home() / ".ciel/sky130A/libs.ref"
PERIOD_NS = 20000
DEFAULT_WINDOW_NS = (320, 20320)
SLEW_INDEX = 3  # 0.122 ns: the fourth of the seven input-slew indices

TESTBENCH = """`timescale 1ns / 1ps
// ir/active-period.py's stimulus on the routed digital half: clk 1.8 V PULSE from
// 320 ns, 9959.9 ns high every 20 us; rst_n 1.8 V from 300 ns; the bus quiet; the
// sampler's raw_valid high one clk edge after reset; one raw sample at that edge.
module tb;
  reg clk = 0, rst_n = 0, raw_bit = 0, raw_valid = 0;
  reg bus_re = 0, bus_we = 0, out_ready = 0;
  reg [3:0] bus_addr = 0;
  reg [31:0] bus_wdata = 0;
  wire alarm, gated, startup_done, out_valid;
  wire [31:0] bus_rdata, out_data;
  trng_digital dut (.alarm(alarm), .bus_re(bus_re), .bus_we(bus_we), .clk(clk), .gated(gated),
    .out_ready(out_ready), .out_valid(out_valid), .raw_bit(raw_bit), .raw_valid(raw_valid),
    .rst_n(rst_n), .startup_done(startup_done), .bus_addr(bus_addr), .bus_rdata(bus_rdata),
    .bus_wdata(bus_wdata), .out_data(out_data));
  initial begin
    #300 rst_n = 1;
    #0.3 raw_bit = RAW_BIT_VALUE;
    raw_valid = 1;
  end
  initial begin
    #320 clk = 1;
    forever begin
      #9959.9 clk = 0;
      #10040.1 clk = 1;
    end
  end
  initial begin
    $dumpfile("tb.vcd");
    $dumpvars(0, dut);
    #20321 $finish;
  end
endmodule
"""


def parse_liberty(text: str) -> dict:
    """Minimal Liberty reader: groups and attributes, nested as {name: [groups]}."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = text.replace("\\\n", " ")
    tokens = re.findall(r"(?P<group>\w+)\s*\((?P<args>[^)]*)\)\s*\{|(?P<attr>\w+)\s*:\s*(?P<value>[^;]*);"
                        r"|(?P<complex>\w+)\s*\((?P<cvalue>[^;]*)\)\s*;|\}", text)
    root = {"args": [], "attrs": {}, "groups": collections.defaultdict(list)}
    stack = [None]
    current = root

    def add(group, args):
        node = {"args": [a.strip().strip('"') for a in args.split(",")], "attrs": {}, "groups": collections.defaultdict(list)}
        current["groups"][group].append(node)
        return node

    for group, args, attr, value, complex_, cvalue in tokens:
        if group:
            node = add(group, args)
            stack.append(current)
            current = node
        elif attr:
            current["attrs"][attr] = value.strip().strip('"')
        elif complex_:
            current["attrs"][complex_] = cvalue
        else:
            current = stack.pop()
            if current is None:
                break
    return root["groups"]["library"][0]


def _floats(s: str) -> list:
    return [float(x) for x in re.findall(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", s)]


def interpolate(index: list, values: list, x: float) -> float:
    if x <= index[0]:
        return values[0]
    if x >= index[-1]:
        return values[-1]
    for i in range(len(index) - 1):
        if index[i] <= x <= index[i + 1]:
            f = (x - index[i]) / (index[i + 1] - index[i])
            return values[i] + f * (values[i + 1] - values[i])
    return values[-1]


def cell_energies(lib: dict, cell: str) -> dict | None:
    """Per-pin energies (pJ) and capacitances (pF) of one Liberty cell."""
    node = next((c for c in lib["groups"].get("cell", []) if c["args"][0].strip() == cell), None)
    if node is None:
        return None
    out = {"sequential": "ff" in node["groups"], "pins": {}}
    for pin in node["groups"].get("pin", []):
        name = pin["args"][0].strip()
        p = {"direction": pin["attrs"].get("direction"), "capacitance": float(pin["attrs"].get("capacitance", 0.0)),
             "input": {"rise_power": 0.0, "fall_power": 0.0}, "outputs": []}
        for ip in pin["groups"].get("internal_power", []):
            related = ip["attrs"].get("related_pin")
            for kind in ("rise_power", "fall_power"):
                for table in ip["groups"].get(kind, []):
                    attrs = table["attrs"]
                    if "index_1" not in attrs or "values" not in attrs:
                        continue
                    i1 = _floats(attrs["index_1"])
                    vals = _floats(attrs["values"])
                    if "index_2" in attrs:
                        i2 = _floats(attrs["index_2"])
                        n = len(i2)
                        rows = [vals[k * n:(k + 1) * n] for k in range(len(i1))]
                        p["outputs"].append({"related": related, "i1": i1, "i2": i2, "rows": rows})
                    elif p["direction"] == "input":
                        p["input"][kind] = vals[SLEW_INDEX]
        out["pins"][name] = p
    return out


def parse_netlist(text: str):
    """Instances (type, name, {pin: net}) and the assign aliases of the routed netlist."""
    instances, aliases = [], {}
    for m in re.finditer(r"sky130_fd_sc_hd__(\w+)\s+(\S+)\s*\((.*?)\);", text, re.S):
        pins = {pin: net.strip() for pin, net in re.findall(r"\.(\w+)\s*\(\s*([^\s()]+)\s*\)", m[3])}
        instances.append(("sky130_fd_sc_hd__" + m[1], m[2], pins))
    for m in re.finditer(r"^\s*assign\s+(\S+)\s*=\s*([^;]+);", text, re.M):
        aliases[m[1].strip()] = m[2].strip()
    return instances, aliases


def run_activity(netlist: Path, libs_ref: Path, raw_bit: int, window_ns):
    """Toggle count per routed net inside the window, from Icarus Verilog."""
    verilog = libs_ref / "sky130_fd_sc_hd/verilog"
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "tb.v").write_text(TESTBENCH.replace("RAW_BIT_VALUE", str(raw_bit)))
        sim = tmp / "sim.vvp"
        compile_cmd = ["iverilog", "-g2012", "-s", "tb", "-o", str(sim), str(tmp / "tb.v"), str(netlist),
                       str(verilog / "primitives.v"), str(verilog / "sky130_fd_sc_hd.v")]
        subprocess.run(compile_cmd, check=True, capture_output=True, text=True)
        subprocess.run(["vvp", str(sim)], cwd=tmp, check=True, capture_output=True, text=True)
        return read_vcd((tmp / "tb.vcd").read_text(), window_ns)


def read_vcd(text: str, window_ns):
    """Toggle counts of the DUT scope's nets inside [window_ns[0], window_ns[1])."""
    header, _, body = text.partition("$enddefinitions $end")
    scale = {"1ps": 1e-3, "10ps": 1e-2, "100ps": 1e-1, "1ns": 1.0}[re.search(r"\$timescale\s+(\S+)\s+\$end", header)[1]]
    window = [t / scale for t in window_ns]
    scope, ids = [], {}
    for line in header.splitlines():
        line = line.strip()
        if line.startswith("$scope"):
            scope.append(line.split()[2])
        elif line.startswith("$upscope"):
            scope.pop()
        elif line.startswith("$var") and scope == ["tb", "dut"]:
            fields = line.split()
            ids[fields[3]] = (fields[4], int(fields[2]))
    counts = collections.Counter()
    state, time = {}, 0
    for line in body.splitlines():
        line = line.strip()
        if not line:
            continue
        if line[0] == "#":
            time = int(line[1:])
            continue
        inside = window[0] <= time < window[1]
        if line[0] in "bB":
            value, ident = line[1:].split()
            if ident not in ids:
                continue
            value = value.rjust(ids[ident][1], value[0] if value[0] in "xz" else "0")
            old = state.get(ident, "x" * ids[ident][1])
            for bit in range(ids[ident][1]):
                if inside and value[bit] != old[bit] and "x" not in (old[bit], value[bit]):
                    counts[_bit_name(ids[ident], bit)] += 1
            state[ident] = value
        elif line[0] in "01xz":
            ident = line[1:]
            if ident in ids:
                if inside and line[0] != "x" and state.get(ident, "x") not in ("x", line[0]):
                    counts[_bit_name(ids[ident], 0)] += 1
                state[ident] = line[0]
    return counts


def _bit_name(var, bit):
    name, width = var
    return name if width == 1 else f"{name}[{width - 1 - bit}]"


def _arc_energy(t: dict, load_pf: float) -> float:
    return interpolate(t["i2"], [interpolate(t["i1"], row, t["i1"][SLEW_INDEX]) for row in t["rows"]], load_pf)


def _output_energy(tables: list, load_pf: float) -> float:
    """Mean rise/fall arc energy per related pin, then the smallest related pin.

    A net rises as often as it falls. The pin that caused a combinational
    output transition is not known from a toggle count, so the cheapest arc is
    used: a lower bound on the driver's internal energy.
    """
    by_related = collections.defaultdict(list)
    for t in tables:
        by_related[t["related"]].append(_arc_energy(t, load_pf))
    return min((sum(v) / len(v) for v in by_related.values()), default=0.0)


def _input_energy(p: dict) -> float:
    return (p["input"]["rise_power"] + p["input"]["fall_power"]) / 2


def estimate(instances, aliases, activity, lib: dict, voltage: float):
    """Price every toggle of the window with the Liberty pin energies of one view."""
    def canonical(net):
        seen = set()
        while net in aliases and net not in seen:
            seen.add(net)
            net = aliases[net]
        return net

    cells = {}
    for cell, _, _ in instances:
        if cell not in cells:
            cells[cell] = cell_energies(lib, cell)
    missing = sorted(c for c, e in cells.items() if e is None)
    if missing:
        raise SystemExit(f"no Liberty cell for {missing}")
    nets = collections.defaultdict(lambda: {"driver": None, "receivers": []})
    for cell, _, pins in instances:
        model = cells[cell]
        for pin, raw in pins.items():
            net = canonical(raw)
            direction = model["pins"].get(pin, {}).get("direction")
            if direction == "output":
                nets[net]["driver"] = (cell, pin)
            elif direction == "input":
                nets[net]["receivers"].append((cell, pin))
    load = {net: sum(cells[c]["pins"][p]["capacitance"] for c, p in v["receivers"]) for net, v in nets.items()}
    total_pj, by_kind, toggles = 0.0, collections.Counter(), collections.Counter()
    for raw, count in activity.items():
        net = canonical(raw)
        if net not in nets or not count:
            continue
        toggles[net] += count
        for cell, pin in nets[net]["receivers"]:
            p = cells[cell]["pins"][pin]
            e = p["capacitance"] * voltage ** 2 + _input_energy(p)
            total_pj += count * e
            by_kind["input"] += count * e
        driver = nets[net]["driver"]
        if driver and not cells[driver[0]]["sequential"]:
            e = _output_energy(cells[driver[0]]["pins"][driver[1]]["outputs"], load[net])
            total_pj += count * e
            by_kind["output"] += count * e
    # A flop's clock- or reset-related output arc is spent on that pin's toggles,
    # whether or not Q moved: mean rise/fall arc energy per related pin.
    for cell, _, pins in instances:
        model = cells[cell]
        if not model["sequential"]:
            continue
        for pin, p in model["pins"].items():
            if p["direction"] != "output":
                continue
            by_related = collections.defaultdict(list)
            for t in p["outputs"]:
                by_related[t["related"]].append(t)
            for related, tables in by_related.items():
                net = canonical(pins[related])
                count = toggles.get(net, 0)
                e = sum(_arc_energy(t, load[net]) for t in tables) / len(tables)
                total_pj += count * e
                by_kind["flop_output"] += count * e
    return {"energy_pj": total_pj, "power_uw": total_pj * 1e-12 / (PERIOD_NS * 1e-9) * 1e6,
            "by_kind_pj": dict(by_kind), "clock_toggles": {n: c for n, c in toggles.items() if n == "clk"}}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--libs-ref", type=Path, default=DEFAULT_LIBS)
    ap.add_argument("--window-ns", type=int, nargs=2, default=list(DEFAULT_WINDOW_NS))
    ap.add_argument("--raw-bit", type=int, choices=(0, 1), default=0)
    ap.add_argument("--format", choices=("text", "json"), default="json")
    a = ap.parse_args(argv)
    if a.window_ns[1] - a.window_ns[0] != PERIOD_NS:
        raise SystemExit("the window must span exactly one Ts = 20 us period")
    text = ROUTED_V.read_text()
    instances, aliases = parse_netlist(text)
    activity = run_activity(ROUTED_V, a.libs_ref, a.raw_bit, tuple(a.window_ns))
    iverilog = subprocess.run(["iverilog", "-V"], capture_output=True, text=True, check=True).stdout.splitlines()[0]
    verilog = a.libs_ref / "sky130_fd_sc_hd/verilog"
    views, libs = {}, {}
    for deck, pin in pvt.DECK_SHA256.items():
        path = a.libs_ref / pvt.LIB_SUBDIR / deck
        digest = sha256_file(path)
        if digest != pin:
            raise ValueError(f"{deck}: expected {pin}, found {digest}")
        view = path.stem.split("__")[1]
        if view not in libs:
            libs[view] = parse_liberty(path.read_text())
        _, temp, voltage = pvt.deck_corner(deck)
        views[view] = {"liberty": deck, "liberty_sha256": digest, "temperature_c": temp, "vdd_v": voltage,
                       "slew_index_ns": SLEW_INDEX} | estimate(instances, aliases, activity, libs[view], voltage)
    flops = sum(1 for c, _, _ in instances if c in ("sky130_fd_sc_hd__dfrtp_1", "sky130_fd_sc_hd__dfstp_1"))
    out = {
        "level": "ESTIMATE: gate-level activity (Icarus Verilog, routed netlist, connectivity-only) x Liberty pin "
                 "energies at one nominal slew index; not a measurement, not transistor level",
        "netlist": str(ROUTED_V.relative_to(REPO)), "netlist_sha256": sha256_file(ROUTED_V),
        "cell_models_sha256": {n: sha256_file(verilog / n) for n in ("primitives.v", "sky130_fd_sc_hd.v")},
        "testbench_sha256": sha256_text(TESTBENCH.replace("RAW_BIT_VALUE", str(a.raw_bit))),
        "iverilog": iverilog, "instance_count": len(instances), "flop_count": flops,
        "clock": "clk 1.8 V, first rising edge 320 ns, 9959.9 ns high, Ts = 20 us; one rising and one falling edge in the window",
        "window_ns": list(a.window_ns), "period_ns": PERIOD_NS,
        "activity": {"input_pin_toggles": int(sum(v for k, v in activity.items() if k in ("clk", "clknet_0_clk") or k.startswith("clknet_"))),
                     "total_net_toggles": int(sum(activity.values())), "nets_toggling": len(activity),
                     "raw_bit": a.raw_bit, "bus": "quiet (re = we = 0, CTRL.EN stays 0 after reset)"},
        "method": {
            "input_pin": "toggles x (internal_power at slew index 0.122 ns + pin capacitance x view voltage^2)",
            "combinational_output": "toggles x min over related pins of output internal_power(slew index, summed receiver pin load)",
            "flop_output": "clock/reset pin toggles of the instance x min over output arcs of internal_power(slew index, summed receiver pin load)",
            "units": "Liberty internal_power in pJ (1 V x 1 mA x 1 ns), pin capacitance in pF, power = energy / 20 us",
            "slew_index_ns": SLEW_INDEX},
        "omitted": ["wire capacitance (no extraction in the routed netlist)",
                    "the analog run's own sampler-side drivers of raw_bit and raw_valid",
                    "slew and load dependence beyond the nominal index and the summed pin load",
                    "any state the quiet bus never reaches (no read, no write, CTRL.EN = 0)"],
        "views": views,
    }
    if a.format == "json":
        print(json.dumps(out, indent=2))
    else:
        for view, r in views.items():
            print(f"{view:14} {r['power_uw']:9.4f} uW  {r['liberty_sha256'][:16]}  {r['by_kind_pj']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
