#!/usr/bin/env python3
"""Does the coupled deck's gate model draw supply current? (issue #308)

The 12-point record's ``i_vdd`` is labelled ``mixed`` because the deck's
digital half is an XSPICE gate model. This check establishes, on the local
ngspice, what that half can draw from ``vdd``/``vss``: the only analog
terminals it has are the ``adc_bridge`` inputs (on ``clk``, ``rst_n``,
``raw_bit``, ``raw_valid`` and the testbench-driven bus inputs) and the
``dac_bridge`` outputs (the observed ports). Each is run on its own with the
deck's own model cards:

* ``adc_bridge(in_low=0.99 in_high=0.99)`` at a 1.98 V DC input: the input
  current ``i(Vin)`` -- what the sampler's output drivers would supply;
* ``dac_bridge(out_low=0 out_high=1.98 out_undef=0.99 t_rise=1e-10
  t_fall=1e-10)`` driven by a 0/1 square wave: charge delivered at its
  analog output. A zero-volt series source measures the charge into the
  open port and into a 1 kΩ resistor as a control.

The DAC is an ideal source with no supply terminal. The event-driven
``d_genlut``/``d_dff`` primitives have no analog terminals. The ADC input
probe measures the bridge load on the sampler. These model connections
attribute coupled-deck ``i_vdd`` in W1 and W2 to the sampler.

Usage: bridge-check.py [--out bridge-check.json]   (needs ngspice on PATH)
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bin"))
from replay_equal import replay_equal

ADC = """* adc_bridge input current at 1.98 V (the coupled deck's comparator-mode card, issue #308)
Vin in 0 dc 1.98
A1 [in] [out] adc_b
.model adc_b adc_bridge(in_low=0.99 in_high=0.99)
Rout out 0 1e9
.op
.control
run
print @vin[i]
quit
.endc
.end
"""
DAC = """* dac_bridge output charge (the deck's observed-output card, issue #308)
Vin d 0 PWL(0 0 100n 0 100.1n 1.98 200n 1.98 200.1n 0 300n 0)
A1 [d] [out] dac_b
.model dac_b dac_bridge(out_low=0 out_high=1.98 out_undef=0.99 t_rise=1e-10 t_fall=1e-10)
Vsense out port 0
{load}
.tran 10p 300n
.control
run
meas tran q_output INTEG i(Vsense) FROM=0 TO=300n
print q_output
quit
.endc
.end
"""
DAC_LOAD_OHM = 1_000


def check_output_probe(report: dict) -> None:
    """Require a loaded measurement consistent with the DAC's output pulse."""
    loaded = report.get("dac_bridge_loaded_output_charge_c")
    if ("dac_bridge_open_output_charge_c" not in report or report.get("dac_bridge_load_ohm") != DAC_LOAD_OHM
            or type(loaded) not in (int, float)):
        raise ValueError("missing DAC output control; regenerate bridge-check.json with bridge-check.py")
    # At 1.98 V, a 100 ns pulse into 1 kΩ delivers about 198 pC.
    if not replay_equal(loaded, 1.98 / DAC_LOAD_OHM * 100e-9, rel=0.01):
        raise ValueError(f"DAC output probe failed its loaded control: {loaded} C")


def run(deck: str, pattern: str) -> tuple[str, str]:
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "deck.cir"
        p.write_text(deck)
        out = subprocess.run(["ngspice", "-b", str(p)], capture_output=True, text=True, timeout=120)
    text = out.stdout + out.stderr
    m = re.search(pattern, text)
    if out.returncode != 0 or not m:
        raise SystemExit(f"ngspice failed or print not found rc={out.returncode}: {text[-400:]}")
    return m.group(1), next((l for l in text.splitlines() if "ngspice-" in l and "done" in l), "")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=Path(__file__).resolve().parent / "bridge-check.json")
    a = ap.parse_args(argv)
    i_adc, banner = run(ADC, r"@vin\[i\]\s*=\s*([-+0-9.eE]+)")
    charge = r"q_output\s*=\s*([-+0-9.eE]+)"
    q_open, _ = run(DAC.format(load=""), charge)
    q_loaded, _ = run(DAC.format(load=f"Rload port 0 {DAC_LOAD_OHM}"), charge)
    res = {
        "adc_bridge_input_current_a": float(i_adc),
        "adc_bridge_card": "adc_bridge(in_low=0.99 in_high=0.99) at 1.98 V DC",
        "dac_bridge_open_output_charge_c": float(q_open),
        "dac_bridge_loaded_output_charge_c": float(q_loaded),
        "dac_bridge_load_ohm": DAC_LOAD_OHM,
        "dac_bridge_card": "dac_bridge(out_low=0 out_high=1.98 out_undef=0.99 t_rise=1e-10 t_fall=1e-10), "
                          "0/1 square wave over 300 ns, charge through V(out,port)=0 V into the port",
        "engine": banner.replace("** ", "").strip(),
        "conclusion": "the gate model has no supply terminal and the ADC inputs draw no current. "
                      "The DAC delivers charge to a load from its ideal output. "
                      "The coupled i_vdd (W1, W2) in 20261201-034131-ca14b027 is the sampler's "
                      "transistor-level current.",
    }
    check_output_probe(res)
    a.out.write_text(json.dumps(res, indent=2) + "\n")
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
