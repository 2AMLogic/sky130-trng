#!/usr/bin/env python3
"""Build a local klt power-measurement request from one verified #307 grid deck.

The coupled model retains its grid corner and fixed 1.8 V input levels.
Reset releases at 300 ns and all rings stay on. The bus
is quiet throughout. Average both clock phases and their edges over exactly
one 20 us period starting at the first rising edge (320 ns).
"""
import argparse
import json
import math
import sys
from pathlib import Path

BLOCK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BLOCK))
sys.path.insert(0, str(BLOCK.parents[1] / "layout/bin"))
sys.path.insert(0, str(BLOCK.parents[0] / "bin"))
from active_power import SUPPLIES, nonnegative
from _hashing import sha256_bytes, sha256_file, sha256_text
from replay_equal import replay_equal

RAILS = (*SUPPLIES, "vss")


def active_deck(source: bytes) -> str:
    """Apply the full-period stimulus to a grid netlist, preserving the circuit."""
    template = source.decode().splitlines()
    cards = {
        "Vclk clk 0 PULSE(0 1.8 320n 100p 100p 49.8n 100n)": "Vclk clk 0 PULSE(0 1.8 320n 100p 100p 9959.9n 20u)",
        "Vrstn rst_n 0 PULSE(0 1.8 300n 100p 100p 10u 20u)": "Vrstn rst_n 0 PULSE(0 1.8 300n 100p 100p 30u 60u)",
    }
    for idx in range(1, 5):
        prefix = f"Ven{idx} en{idx} 0 PULSE(0 1.8 5n 100p 100p "
        cards[prefix + "1u 2u)"] = prefix + "30u 60u)"
    if any(template.count(src) != 1 for src in cards):
        raise ValueError("grid clock, reset or ring stimulus changed")
    lines = []
    for line in template:
        if line == ".option scale=1u":
            line += " KLU"
        elif line in cards:
            line = cards[line]
        elif line.startswith(("Vbus_", "Vout_ready ")):
            line = " ".join(line.split()[:3]) + " DC 0"
        elif line.startswith(".save "):
            continue
        lines.append(line)
    lines.append(".save " + " ".join(f"i(V{rail})" for rail in RAILS) + " v(clk) v(rst_n) v(en1)")
    return "\n".join(lines) + "\n"


def prepare(grid, step_ps):
    request = json.loads((grid / "request.json").read_text())
    source = (grid / request["netlist"]).read_bytes()
    point = json.loads((grid / "plan.json").read_text())
    if sha256_bytes(source) != point["netlist_sha256"]:
        raise ValueError(f"{grid.name}: grid deck differs from its generated plan")
    deck = active_deck(source)
    measures = []
    for name, start, stop in (("cycle", "320n", "20320n"), ("high", "320n", "10280n"),
                              ("low", "10280n", "20320n"), ("w1", "50n", "250n")):
        for rail in RAILS:
            key = f"i_{rail}_{name}"
            measures.append({"name": key, "spice": f".meas tran {key} AVG i(V{rail}) FROM={start} TO={stop}"})
    for node in ("rst_n", "en1"):
        key = f"min_{node}"
        measures.append({"name": key, "spice": f".meas tran {key} MIN v({node}) FROM=320n TO=20320n"})
    request.pop("batch")
    request.update(backend="local", measurements=measures, analysis={"kind": "tran", "args": f"{step_ps}p 20321n"})
    request["options"].update(timeout_s=7200, ngspice_init=["set num_threads=1", "set ng_nomodcheck"])
    return request, deck


def reduce_report(grid, output, request, deck):
    """Verify the report is from this full-period deck at the requested PVT."""
    path = output / "report.json"
    report = json.loads(path.read_text())
    corner, = report["corners"]
    env = report["environment"]
    if report["status"] != "pass" or corner["status"] != "pass":
        raise ValueError(f"{grid.name}: incomplete transient")
    digest = sha256_text(deck)
    if digest != env["netlist_sha256"] or digest != sha256_file(output / request["netlist"]):
        raise ValueError("active-period deck hash mismatch")
    if json.loads((output / "request.json").read_text()) != request:
        raise ValueError("active-period request mismatch")
    # klt reports measurement names but omits their time intervals. Verify the
    # runner's generated analysis and measurement cards before using the means.
    executed, = (output / "run").glob("*/corner.cir")
    cards = executed.read_text().splitlines()
    expected = [m["spice"] for m in request["measurements"]]
    if ([line for line in cards if line.startswith(".meas ")] != expected
            or [line for line in cards if line.startswith("tran ")] != ["tran " + request["analysis"]["args"]]):
        raise ValueError("executed transient or measurement windows differ from request")
    plan = json.loads((grid / "plan.json").read_text())
    pvt = plan["corners"]
    voltages = {k: v[0] for k, v in pvt["supply_v"].items()}
    if ([corner["process"]] != pvt["process"] or [corner["temperature_c"]] != pvt["temperature_c"]
            or corner["supply_v"] != voltages or len(set(voltages.values())) != 1):
        raise ValueError("report corner differs from grid point")
    volts = voltages["Vvdd"]
    values = {m["name"]: m["value"] for m in corner["measurements"] if m["status"] == "pass"}
    if set(values) != {m["name"] for m in request["measurements"]}:
        raise ValueError("missing full-period measurements")
    if not all(math.isfinite(v) for v in values.values()) or min(values["min_rst_n"], values["min_en1"]) < 1.75:
        raise ValueError("unresolved reset/enable or non-finite measurements")
    currents, powers = {}, {}
    for window in ("high", "low", "cycle", "w1"):
        rails = {rail: -values[f"i_{rail}_{window}"] for rail in SUPPLIES}
        if not all(nonnegative(v) for v in rails.values()):
            raise ValueError(f"{window}: invalid delivered current")
        powers[window] = volts * sum(rails.values()) * 1e6
        currents[window] = rails
    # ngspice rounds its measurement text; allow for the last integration step.
    if not replay_equal(powers["cycle"], .498 * powers["high"] + .502 * powers["low"], rel=1e-4):
        raise ValueError("full-cycle power disagrees with the two phase integrals")
    return {"process": corner["process"], "temp_c": corner["temperature_c"], "vdd_v": volts,
            "source": grid.name, "clock_period_ns": 20000, "window_ns": [320, 20320],
            "clock_high_ns": 9960, "rings_on": True, "reset_released": True, "bus": "quiet",
            "transient": request["analysis"], "ngspice_init": request["options"]["ngspice_init"],
            "delivered_cycle_a": currents["cycle"], "delivered_high_a": currents["high"],
            "delivered_low_a": currents["low"], "return_cycle_a": values["i_vss_cycle"],
            "phase_power_uw": powers, "measured_digital_leakage_uw": None, "measured_digital_switching_uw": None,
            "regenerated_grid_deck_sha256": plan["netlist_sha256"], "active_deck_sha256": digest,
            "request_sha256": sha256_file(output / "request.json"), "report_sha256": sha256_file(path),
            "executed_corner_deck_sha256": sha256_file(executed),
            "klt": report["provenance"]["klt_version"], "pdk": report["provenance"]["pdk"]["version"],
            "model_library_sha256": env["models_lib_sha256"], "ngspice": env["engine_version"],
            "ngspice_binary_sha256": env["engine_build"]["binary_sha256"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("grid", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--step-ps", type=int, choices=(20, 50, 100), default=50)
    parser.add_argument("--reduce", action="store_true", help="read report.json and print verified cycle data")
    args = parser.parse_args()
    req, deck = prepare(args.grid, args.step_ps)
    if args.reduce:
        print(json.dumps(reduce_report(args.grid, args.output, req, deck), indent=2))
    else:
        args.output.mkdir(parents=True, exist_ok=True)
        (args.output / req["netlist"]).write_text(deck)
        (args.output / "request.json").write_text(json.dumps(req, indent=2) + "\n")
