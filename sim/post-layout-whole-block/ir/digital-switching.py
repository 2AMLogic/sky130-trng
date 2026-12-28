#!/usr/bin/env python3
"""Liberty pin-energy activity ESTIMATE of the digital half's switching power.

Gate-level activity from Icarus Verilog on ``layout/trng_digital/trng_digital.routed.v``
(the gate model's source and the digital half of ``layout/trng_whole``) under the
full-period stimulus of ``ir/active-period.py`` (clk 1.8 V from 320 ns, Ts = 20 us,
rst_n released at 300 ns, the bus quiet, the sampler's ``raw_valid`` one clk edge
after reset), counted over the analog measurement window 320-20320 ns and priced
with the repo's pinned Liberty views: each input edge incurs its receiver's internal energy at the
nominal slew. A rising input also draws CV² from the supply. Each output edge
incurs driver internal energy at that slew and the output net's summed pin load.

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
OMITTED = ["wire capacitance (no extraction in the routed netlist)",
           "the analog run's own sampler-side drivers of raw_bit and raw_valid",
           "slew and load dependence beyond the nominal index and the summed pin load",
           "any state the quiet bus never reaches (no read, no write, CTRL.EN = 0)"]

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
    @(posedge clk);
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
             "input": {"rise_power": 0.0, "fall_power": 0.0}, "outputs": {"rise_power": [], "fall_power": []}}
        for ip in pin["groups"].get("internal_power", []):
            related = ip["attrs"].get("related_pin")
            for kind in ("rise_power", "fall_power"):
                for table in ip["groups"].get(kind, []):
                    attrs = table["attrs"]
                    if "index_1" not in attrs or "values" not in attrs:
                        continue
                    vals = _floats(attrs["values"])
                    if "index_2" in attrs:
                        i2 = _floats(attrs["index_2"])
                        n = len(i2)
                        # index_1 selects a slew row, index_2 a load within that row.
                        row = vals[SLEW_INDEX * n:(SLEW_INDEX + 1) * n]
                        p["outputs"][kind].append({"related": related, "loads": i2, "energies": row})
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
    timescale = re.search(r"\$timescale\s+(\S+)\s+\$end", header)[1]
    ticks_per_ns = {"1ps": 1000, "10ps": 100, "100ps": 10, "1ns": 1}[timescale]
    start, stop = (t * ticks_per_ns for t in window_ns)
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
    counts = collections.defaultdict(collections.Counter)
    state = {}
    first_time = time = None
    for line in body.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("#"):
            time = int(line[1:])
            if first_time is None:
                first_time = time
            continue
        if line[0] in "bB":
            value, ident = line[1:].split()
            value = value.lower()
        elif line[0] in "01xz":
            value, ident = line[0], line[1:]
        else:
            continue
        if ident not in ids:
            continue
        width = ids[ident][1]
        value = value.rjust(width, value[0] if value[0] in "xz" else "0")
        old = state.get(ident)
        if old is not None and time is not None and start <= time < stop:
            for bit, (before, after) in enumerate(zip(old, value)):
                if before != after and before in "01" and after in "01":
                    counts[_bit_name(ids[ident], bit)]["rise" if after == "1" else "fall"] += 1
        state[ident] = value
    if first_time is None or not first_time <= start < stop <= time:
        raise ValueError(f"activity window {window_ns} ns is outside the simulated trace")
    return counts


def _bit_name(var, bit):
    name, width = var
    return name if width == 1 else f"{name}[{width - 1 - bit}]"


KINDS = ("pin_charging", "input", "output", "flop_output")


def estimate(instances, aliases, activity, lib: dict, voltage: float, per_instance: bool = False):
    """Price every toggle of the window with the Liberty pin energies of one view.

    With ``per_instance`` the same pricing is also attributed to the instance
    that draws it (#308): a net's pin charging and output-arc energy to its
    driver, each receiver's input energy to that receiver. A net no routed
    instance drives (``clk``, ``raw_bit``, ``raw_valid``: the analog side or the
    bench) has its pin charging reported under ``external_driver_pj`` instead,
    so nothing is placed for a driver the digital half does not contain."""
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
    for cell, name, pins in instances:
        model = cells[cell]
        for pin, raw in pins.items():
            net = canonical(raw)
            direction = model["pins"].get(pin, {}).get("direction")
            if direction == "output":
                nets[net]["driver"] = (cell, pin, pins, name)
            elif direction == "input":
                nets[net]["receivers"].append((cell, pin, name))
    load = {net: sum(cells[c]["pins"][p]["capacitance"] for c, p, _ in v["receivers"]) for net, v in nets.items()}
    edges_by_net = {canonical(raw): edges for raw, edges in activity.items()}
    by_kind = dict.fromkeys(KINDS, 0.0)
    by_instance = collections.defaultdict(lambda: dict.fromkeys(KINDS, 0.0))
    external = dict.fromkeys(KINDS, 0.0)
    for net, edges in edges_by_net.items():
        if net not in nets:
            continue
        rises, falls = edges.get("rise", 0), edges.get("fall", 0)
        charging = rises * load[net] * voltage ** 2
        by_kind["pin_charging"] += charging
        driver = nets[net]["driver"]
        drawn = by_instance[driver[3]] if driver else external
        drawn["pin_charging"] += charging
        for cell, pin, name in nets[net]["receivers"]:
            internal = cells[cell]["pins"][pin]["input"]
            energy = rises * internal["rise_power"] + falls * internal["fall_power"]
            by_kind["input"] += energy
            by_instance[name]["input"] += energy
        if driver:
            cell, pin, connections, name = driver
            model = cells[cell]
            tables = model["pins"][pin]["outputs"]
            for edge, count in edges.items():
                # The VCD counts do not associate an output edge with a
                # specific input edge. Price the least costly eligible arc.
                arcs = tables[edge + "_power"]
                active_arcs = [arc for arc in arcs if canonical(connections[arc["related"]]) in edges_by_net]
                # An input just before the window may still cause an output
                # inside it. In that case all characterized arcs are candidates.
                energies = (interpolate(arc["loads"], arc["energies"], load[net]) for arc in active_arcs or arcs)
                kind = "flop_output" if model["sequential"] else "output"
                energy = count * min(energies, default=0.0)
                by_kind[kind] += energy
                by_instance[name][kind] += energy
    total_pj = sum(by_kind.values())
    out = {"energy_pj": total_pj, "power_uw": total_pj * 1000 / PERIOD_NS,
           "by_kind_pj": by_kind, "clock_toggles": {"clk": sum(activity.get("clk", {}).values())}}
    if per_instance:
        out["by_instance_pj"] = {name: dict(kinds) for name, kinds in sorted(by_instance.items())}
        out["external_driver_pj"] = external
        out["attribution"] = ("pin charging and output-arc energy to the driving instance, input internal "
                              "energy to each receiving instance; pin charging of a net no routed instance "
                              "drives is not attributed")
    return out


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
    try:
        activity = run_activity(ROUTED_V, a.libs_ref, a.raw_bit, tuple(a.window_ns))
    except ValueError as exc:
        ap.error(str(exc))
    clock_edges = activity.get("clk", {})
    iverilog = subprocess.run(["iverilog", "-V"], capture_output=True, text=True, check=True).stdout.splitlines()[0]
    verilog = a.libs_ref / "sky130_fd_sc_hd/verilog"
    views = {}
    for deck, pin in pvt.DECK_SHA256.items():
        path = a.libs_ref / pvt.LIB_SUBDIR / deck
        digest = sha256_file(path)
        if digest != pin:
            raise ValueError(f"{deck}: expected {pin}, found {digest}")
        view = path.stem.split("__")[1]
        lib = parse_liberty(path.read_text())
        _, temp, voltage = pvt.deck_corner(deck)
        views[view] = {"liberty": deck, "liberty_sha256": digest, "temperature_c": temp, "vdd_v": voltage,
                       "slew_index": SLEW_INDEX} | estimate(instances, aliases, activity, lib, voltage)
    flops = sum(1 for c, _, _ in instances if c in ("sky130_fd_sc_hd__dfrtp_1", "sky130_fd_sc_hd__dfstp_1"))
    out = {
        "level": "ESTIMATE: gate-level activity (Icarus Verilog, routed netlist, connectivity-only) x Liberty pin "
                 "energies at one nominal slew index; not a measurement, not transistor level",
        "netlist": str(ROUTED_V.relative_to(REPO)), "netlist_sha256": sha256_file(ROUTED_V),
        "cell_models_sha256": {n: sha256_file(verilog / n) for n in ("primitives.v", "sky130_fd_sc_hd.v")},
        "testbench_sha256": sha256_text(TESTBENCH.replace("RAW_BIT_VALUE", str(a.raw_bit))),
        "iverilog": iverilog, "instance_count": len(instances), "flop_count": flops,
        "clock": ("clk 1.8 V, first rising edge 320 ns, 9959.9 ns high, Ts = 20 us; "
                  f"{clock_edges.get('rise', 0)} rising and {clock_edges.get('fall', 0)} falling in the window"),
        "window_ns": list(a.window_ns), "period_ns": PERIOD_NS,
        "activity": {"clock_tree_net_toggles": sum(sum(edges.values()) for net, edges in activity.items()
                                                     if net == "clk" or net.startswith("clknet_")),
                     "raw_valid_edges": dict(activity.get("raw_valid", {})),
                     "total_net_toggles": sum(sum(edges.values()) for edges in activity.values()), "nets_toggling": len(activity),
                     "raw_bit": a.raw_bit, "bus": "quiet (re = we = 0, CTRL.EN stays 0 after reset)"},
        "method": {
            "input_pin": "rise/fall internal_power per observed edge at nominal slew (~0.122 ns), plus C x V^2 per rising edge",
            "combinational_output": "per output edge, minimum matching rise/fall arc at summed output load, using toggling related pins when available",
            "flop_output": "same output-edge rule on Q, using Q receiver load; clock pin internal energy is counted separately",
            "units": "Liberty internal_power in pJ (1 V x 1 mA x 1 ns), pin capacitance in pF, power = energy / 20 us",
            "slew_index": SLEW_INDEX},
        "omitted": OMITTED,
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
