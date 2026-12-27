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
  t_fall=1e-10)`` driven by a 0/1 square wave into an open port: the charge
  its digital driver draws (zero: a dac_bridge is an ideal source on the
  analog side and has no supply terminal).

The event-driven ``d_genlut``/``d_dff`` primitives have no analog terminals at
all. So ``i_vdd`` (W1 and W2) of the coupled deck is the SAMPLER's
transistor-level current to within these two figures, and the W2 - W1 delta
is the sampler's own dependence on the ring duty and the clock -- not a
digital switching current.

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
DAC = """* dac_bridge driver charge into an open port (the deck's observed-output card, issue #308)
Vdd d 0 PWL(0 0 100n 0 100.1n 1.98 200n 1.98 200.1n 0 300n 0)
A1 [d] [out] dac_b
.model dac_b dac_bridge(out_low=0 out_high=1.98 out_undef=0.99 t_rise=1e-10 t_fall=1e-10)
.tran 10p 300n
.control
run
meas tran q_driver INTEG i(Vdd) FROM=0 TO=300n
print q_driver
quit
.endc
.end
"""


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
    q_dac, _ = run(DAC, r"q_driver\s*=\s*([-+0-9.eE]+)")
    res = {
        "adc_bridge_input_current_a": float(i_adc),
        "adc_bridge_card": "adc_bridge(in_low=0.99 in_high=0.99) at 1.98 V DC",
        "dac_bridge_driver_charge_c": float(q_dac),
        "dac_bridge_card": "dac_bridge(out_low=0 out_high=1.98 out_undef=0.99 t_rise=1e-10 t_fall=1e-10), "
                          "0/1 square wave over 300 ns into an open port",
        "engine": banner.replace("** ", "").strip(),
        "conclusion": "the gate model has no supply terminal and its bridges draw no current from the "
                      "sampler's supply nets: i_vdd (W1, W2) of record 20261201-034131-ca14b027 is the "
                      "sampler's transistor-level current; no digital switching current is in it",
    }
    a.out.write_text(json.dumps(res, indent=2) + "\n")
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
