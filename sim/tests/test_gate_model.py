#!/usr/bin/env python3
"""Unit tests for the gate-level digital model generator (issue #486).

Runs with the standard library only -- no klt, no PDK, no ngspice -- so it is
a CI test::

    python3 sim/tests/test_gate_model.py

Three kinds of check, in order of strength:

1. **Correspondence with the real routed netlist** (AC2). The parse of the
   committed ``layout/trng_digital/trng_digital.routed.v`` is checked against
   its own counts and port list, and then the **committed manifest** of the
   recorded run is checked against that parse: every routed instance is
   accounted for as a primitive, a declared polarity inverter or a declared
   load-only no-op, the cell-type histogram agrees, and the bridged port list
   is exactly the module's bit-expanded port list. That is the real generated
   model being checked against the real netlist, without needing the PDK.
2. **Fail-closed behaviour** (AC2). A synthetic cell library and netlist drive
   the refusal paths: an unknown cell, an output pin with neither a Liberty
   ``function`` nor an ``ff`` group, a multiply-driven net, a net that is read
   but never driven, and a falling-edge flop. The generator must exit non-zero
   and leave **no** output directory behind -- one refusal is driven through
   the real CLI as a subprocess, with a passing positive control beside it.
3. **Unit behaviour of the two reductions.** The Liberty-function to
   ``d_genlut`` truth-table mapping (including the measured index ordering) and
   the NLDM bilinear interpolation with clamping, both on hand-computable
   inputs. Two facts about ngspice's digital primitives are MEASURED and pinned
   here so a refactor cannot drift off them: ``d_genlut``'s table index puts
   the first connected input in the LSB, and ``d_dff``'s set/reset are active
   high (an active-low clear needs a polarity inverter).

A fourth group regenerates the model from the **real** Liberty deck and
compares it with the committed manifest; it is skipped when the PDK install is
absent, which is why group 1 does not depend on it.

A fifth group (#815) pins the seams the 12-point coupled grid is built
through: the XSPICE emitter and the deck-to-cells loader live in
``gate_model_lib.py`` and the CLI re-exports the same objects, the coupled
strobe reference and capture-decode live in ``program.py`` and the comparator
imports them, and the coupled **matrix** measurement set is the nominal
coupled set plus the ring-rail currents and the throughput tap, shared cards
byte-identical.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
BLOCK = REPO / "sim" / "post-layout-whole-block"
GENERATOR = BLOCK / "make-gate-model.py"
ROUTED_V = REPO / "layout" / "trng_digital" / "trng_digital.routed.v"
#: the committed manifest of the recorded full-program run
COMMITTED_MANIFEST = BLOCK / "corners" / "gate-model-full" / "gate-model.manifest.json"

sys.path.insert(0, os.path.join(REPO, "sim", "bin"))
from loadmod import load_module  # noqa: E402

# issue #776: the pure-stdlib Verilog/Liberty/NLDM frontend is imported
# directly from gate_model_lib.py; make_gate_model (G below) stays for the
# emitter/deck/CLI surface and re-exports the same objects.
sys.path.insert(0, str(BLOCK))
import gate_model_lib as GL  # noqa: E402
from gate_model_lib import (  # noqa: E402
    CellModel,
    GateModelError,
    NldmTable,
    extract_cell_blocks,
    load_liberty_cells,
    netname,
    parse_liberty_group,
    parse_verilog,
    truth_table,
)

G = load_module("make_gate_model", GENERATOR)
MN = load_module("make_netlist_for_gate_model", BLOCK / "make-netlist.py")
CMP = load_module("compare_gate_model", BLOCK / "analysis" / "compare-gate-model.py")


# --------------------------------------------------------------------------
# A synthetic cell library and netlist: small enough to hand-check, shaped
# exactly like the real deck (same group nesting, same attribute spellings).
# --------------------------------------------------------------------------

def liberty(cells: str, threshold: str = "50.000000000",
            templates: str | None = None) -> str:
    if templates is None:
        templates = GOOD_TEMPLATES
    return f"""library ("synthetic_hd") {{
    delay_model : "table_lookup";
    time_unit : "1ns";
    voltage_unit : "1V";
    capacitive_load_unit(1.0000000000, "pf");
    input_threshold_pct_fall : {threshold};
    input_threshold_pct_rise : {threshold};
{templates}{cells}}}
"""


#: the library-level LUT templates the synthetic deck's NLDM tables sit on,
#: shaped like the real deck's. The TRAP is deliberate: power_inputs_1 is a
#: ``power_lut_template`` (never read for delays) appearing BEFORE del_2_2
#: with a DIFFERENT variable_1, exactly like ``power_inputs_1`` precedes
#: ``del_1_7_7`` in sky130_fd_sc_hd__tt_025C_1v80.lib. Library-level
#: attribute lines fold into the flat ``header`` dict with ``setdefault``,
#: so header["variable_1"] is power_inputs_1's -- a generator that validated
#: its delay tables against the flat header would refuse this known-good
#: deck instead of building it.
GOOD_TEMPLATES = """    power_lut_template ("power_inputs_1") {
        variable_1 : "input_transition_time";
        variable_2 : "total_output_net_capacitance";
    }
    lu_table_template ("del_2_2") {
        variable_1 : "input_net_transition";
        variable_2 : "total_output_net_capacitance";
    }
"""

#: the same template with its two axes transposed -- what at(slew, load)
#: would silently read back-to-front
TRANSPOSED_TEMPLATES = """    lu_table_template ("del_2_2") {
        variable_1 : "total_output_net_capacitance";
        variable_2 : "input_net_transition";
    }
"""


def nldm(name: str, v00: str, v01: str, v10: str, v11: str) -> str:
    """A 2x2 NLDM table over slew [0.1, 0.5] ns and load [0.001, 0.009] pF."""
    return f"""                {name} ("del_2_2") {{
                    index_1("0.1000000000, 0.5000000000");
                    index_2("0.0010000000, 0.0090000000");
                    values("{v00}, {v01}", \\
                        "{v10}, {v11}");
                }}
"""


def comb_cell(name: str, inputs: list[str], out: str, function: str,
              rise=("0.100", "0.300", "0.500", "0.700"),
              fall=("0.200", "0.400", "0.600", "0.800")) -> str:
    pins = ""
    for p in inputs:
        pins += f"""        pin ("{p}") {{
            capacitance : 0.0020000000;
            direction : "input";
        }}
"""
    arcs = ""
    for p in inputs:
        arcs += f"""            timing () {{
                related_pin : "{p}";
                timing_sense : "non_unate";
                timing_type : "combinational";
{nldm("cell_rise", *rise)}{nldm("cell_fall", *fall)}            }}
"""
    return f"""    cell ("{name}") {{
        area : 5.0000000000;
{pins}        pin ("{out}") {{
            direction : "output";
            function : "{function}";
{arcs}        }}
    }}
"""


DFRTP = """    cell ("sky130_fd_sc_hd__dfrtp_1") {
        area : 20.0000000000;
        ff ("IQ","IQ_N") {
            clear : "!RESET_B";
            clocked_on : "CLK";
            next_state : "D";
        }
        pin ("CLK") {
            capacitance : 0.0030000000;
            clock : "true";
            direction : "input";
        }
        pin ("D") {
            capacitance : 0.0040000000;
            direction : "input";
        }
        pin ("RESET_B") {
            capacitance : 0.0050000000;
            direction : "input";
        }
        pin ("Q") {
            direction : "output";
            function : "IQ";
            timing () {
                related_pin : "CLK";
                timing_type : "rising_edge";
""" + nldm("cell_rise", "0.900", "1.100", "1.300", "1.500") \
    + nldm("cell_fall", "1.000", "1.200", "1.400", "1.600") + """            }
            timing () {
                related_pin : "CLK";
                timing_type : "setup_rising";
            }
            timing () {
                related_pin : "RESET_B";
                timing_type : "clear";
""" + nldm("cell_rise", "0.700", "0.700", "0.700", "0.700") \
    + nldm("cell_fall", "0.800", "0.800", "0.800", "0.800") + """            }
        }
    }
"""

#: a cell with an output pin but neither a function nor an ff group
NO_FUNCTION = """    cell ("sky130_fd_sc_hd__bad_1") {
        area : 1.0000000000;
        pin ("A") {
            capacitance : 0.0020000000;
            direction : "input";
        }
        pin ("Y") {
            direction : "output";
            timing () {
                related_pin : "A";
                timing_type : "combinational";
""" + nldm("cell_rise", "0.100", "0.100", "0.100", "0.100") \
    + nldm("cell_fall", "0.100", "0.100", "0.100", "0.100") + """            }
        }
    }
"""

#: an antenna tie: an input pin and no output pin at all
DIODE = """    cell ("sky130_fd_sc_hd__diode_2") {
        area : 3.0000000000;
        pin ("DIODE") {
            capacitance : 0.0070000000;
            direction : "input";
        }
    }
"""

#: the real a21oi_1 output function, copied verbatim from
#: sky130_fd_sc_hd__tt_025C_1v80.lib (so the hand-computed table below is a
#: check on the PDK's own expression, not on a paraphrase of it)
A21OI_FUNCTION = "(!A1&!B1) | (!A2&!B1)"

SYNTH_LIB = liberty(
    comb_cell("sky130_fd_sc_hd__a21oi_1", ["A1", "A2", "B1"], "Y", A21OI_FUNCTION)
    + comb_cell("sky130_fd_sc_hd__inv_1", ["A"], "Y", "(!A)")
    + comb_cell("sky130_fd_sc_hd__and2_1", ["A", "B"], "X", "(A&B)")
    + DFRTP + NO_FUNCTION + DIODE)

#: a synthetic module carrying the four DR-0017 boundary inputs (the generator
#: asserts the boundary against program.boundary_signals(), so they must be
#: present) plus one testbench input and the observed outputs.
SYNTH_V = """/* synthetic */
module trng_digital (alarm,
    clk,
    raw_bit,
    raw_valid,
    rst_n,
    bus_re,
    gated);
 output alarm;
 input clk;
 input raw_bit;
 input raw_valid;
 input rst_n;
 input bus_re;
 output gated;
 wire n1;
 wire n2;
 wire q1;
 sky130_fd_sc_hd__a21oi_1 u1 (.A1(raw_bit),
    .A2(raw_valid),
    .B1(bus_re),
    .Y(n1));
 sky130_fd_sc_hd__dfrtp_1 u2 (.CLK(clk),
    .D(n1),
    .RESET_B(rst_n),
    .Q(q1));
 sky130_fd_sc_hd__inv_1 u3 (.A(q1),
    .Y(n2));
 sky130_fd_sc_hd__inv_1 u4 (.A(q1),
    .Y());
 sky130_fd_sc_hd__diode_2 ANTENNA_1 (.DIODE(clk));
 sky130_fd_sc_hd__and2_1 u5 (.A(n2),
    .B(q1),
    .X(alarm));
 assign gated = n2;
endmodule
"""


def write_pair(tmp: Path, verilog: str = SYNTH_V, lib: str = SYNTH_LIB):
    v = tmp / "synth.v"
    l = tmp / "synth.lib"
    v.write_text(verilog)
    l.write_text(lib)
    return v, l


def build(tmp: Path, verilog: str = SYNTH_V, lib: str = SYNTH_LIB, **kw):
    """Parse + build a gate model from a synthetic pair, in process."""
    v, l = write_pair(tmp, verilog, lib)
    design = parse_verilog(v)
    blocks, header, templates = extract_cell_blocks(l, set(design.cell_histogram()))
    cells = {n: CellModel(n, g, templates) for n, g in blocks.items()}
    kwargs = dict(supply_v=1.8, slew_ns=0.1, port_load_pf=0.0,
                  liberty_path=l, liberty_sha256="0" * 64, threshold_pct=50.0)
    kwargs.update(kw)
    return design, G.build_gate_model(design, cells, **kwargs)


# --------------------------------------------------------------------------
# 1. correspondence with the real routed netlist (AC2)
# --------------------------------------------------------------------------

class TestRoutedNetlistCorrespondence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.design = parse_verilog(ROUTED_V)
        cls.hist = cls.design.cell_histogram()

    def test_parse_counts_match_the_committed_netlist(self):
        # re-derived from the file, not quoted from the issue: the same two
        # numbers a grep over the netlist gives.
        text = ROUTED_V.read_text()
        grep_instances = len(re.findall(r"^\s*sky130_fd_sc_hd__", text, re.M))
        grep_types = len(set(re.findall(r"sky130_fd_sc_hd__[a-z0-9_]+", text)))
        self.assertEqual(len(self.design.instances), grep_instances)
        self.assertEqual(len(self.hist), grep_types)
        self.assertEqual(sum(self.hist.values()), len(self.design.instances))

    def test_sequential_cells_are_the_two_flop_types(self):
        seq = {c for c in self.hist if "df" in c}
        self.assertEqual(seq, {"sky130_fd_sc_hd__dfrtp_1", "sky130_fd_sc_hd__dfstp_1"})

    def test_port_list_matches_the_module_header(self):
        header = re.search(r"\bmodule\s+trng_digital\s*\((.*?)\)\s*;",
                           ROUTED_V.read_text(), re.S).group(1)
        declared = [t.strip() for t in header.replace("\n", " ").split(",") if t.strip()]
        base = []
        for p in self.design.port_bits():
            m = re.match(r"^(.*?)_\d+_$", p)
            base.append(m.group(1) if m else p)
        # every bit-expanded port traces back to a header port, and every
        # header port contributes at least one bit
        self.assertEqual(set(base), set(declared))
        self.assertEqual(len(self.design.port_bits()),
                         len(self.design.port_bits("input"))
                         + len(self.design.port_bits("output")))

    def test_escaped_identifiers_are_parsed_not_dropped(self):
        # 576 connections in the committed netlist use Yosys's escaped-identifier
        # form (\raw_mem[3] [30]); a parser that ignored them would silently
        # lose nets, so assert they survive as flat bracket-free names.
        text = ROUTED_V.read_text()
        n_escaped = len(re.findall(r"\.\w+\(\s*\\", text))
        self.assertGreater(n_escaped, 0)
        flat = [n for _, _, pins in self.design.instances for n in pins.values()
                if re.match(r"^\w+_\d+__\d+_$", n)]
        self.assertGreater(len(flat), 0)
        for _, _, pins in self.design.instances:
            for net in pins.values():
                self.assertRegex(net, r"^[A-Za-z_][A-Za-z0-9_]*$",
                                 "net name is not a flat SPICE identifier")

    def test_netname_agrees_with_make_netlist(self):
        # make-netlist.py owns the port spelling of the committed
        # trng_whole.sim.spice.gz body. netname() must not diverge from it on
        # any port bit, or the two decks would address different nets by the
        # same name.
        for name, direction, msb, lsb in self.design.ports:
            if msb is None:
                self.assertEqual(netname(name), MN._normalise_name(name))
            else:
                for i in range(min(msb, lsb), max(msb, lsb) + 1):
                    tok = f"{name}[{i}]"
                    self.assertEqual(netname(tok), MN._normalise_name(tok))

    def test_committed_manifest_accounts_for_every_routed_instance(self):
        m = json.loads(COMMITTED_MANIFEST.read_text())
        self.assertEqual(m["routed_instances"], len(self.design.instances))
        accounted = (m["primitives"]["d_genlut"] + m["primitives"]["d_dff"]
                     + len(m["declared_no_op_instances"]))
        self.assertEqual(accounted, len(self.design.instances),
                         "primitives + declared no-ops must equal the routed count")
        # one d_dff per sequential instance, and nothing else is sequential
        n_seq = sum(v for k, v in self.hist.items() if "df" in k)
        self.assertEqual(m["primitives"]["d_dff"], n_seq)
        # every declared no-op names a real instance and gives a reason
        insts = {i for _, i, _ in self.design.instances}
        for noop in m["declared_no_op_instances"]:
            self.assertIn(noop["instance"], insts)
            self.assertTrue(noop["reason"], "a no-op must be declared, not silent")

    def test_committed_manifest_histogram_and_ports_match_the_parse(self):
        m = json.loads(COMMITTED_MANIFEST.read_text())
        self.assertEqual(m["cell_histogram"], self.hist)
        self.assertEqual(m["ports"]["all"], self.design.port_bits())
        self.assertEqual(m["ports"]["inputs"], self.design.port_bits("input"))
        self.assertEqual(m["ports"]["outputs"], self.design.port_bits("output"))
        # every port is bridged exactly once, on the side its direction says
        bridged = (m["boundary"]["analog_digital"] + m["boundary"]["testbench_driven"]
                   + m["boundary"]["observed"])
        self.assertEqual(sorted(bridged), sorted(self.design.port_bits()))
        self.assertEqual(len(bridged), len(set(bridged)))

    def test_committed_manifest_boundary_is_dr0017s(self):
        m = json.loads(COMMITTED_MANIFEST.read_text())
        sys.path.insert(0, str(BLOCK))
        import program as P  # noqa: E402
        expected = sorted(n for n, v in P.boundary_signals().items()
                          if v["dir"] in ("analog->digital", "tb->both"))
        self.assertEqual(m["boundary"]["analog_digital"], expected)
        self.assertEqual(m["boundary"]["supplies"], ["vdd", "vss"])
        self.assertEqual(m["source_netlist_sha256"], G.sha256_file(ROUTED_V),
                         "the committed manifest must describe the committed netlist")


# --------------------------------------------------------------------------
# 2. fail-closed behaviour (AC2)
# --------------------------------------------------------------------------

class TestFailsClosed(unittest.TestCase):
    def assert_refuses(self, needle: str, *, verilog=SYNTH_V, lib=SYNTH_LIB):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            with self.assertRaises(GateModelError) as cm:
                build(tmp, verilog, lib)
            self.assertIn(needle, str(cm.exception))

    def test_unknown_cell(self):
        v = SYNTH_V.replace("sky130_fd_sc_hd__and2_1 u5", "sky130_fd_sc_hd__nosuch_9 u5")
        self.assert_refuses("is not in", verilog=v)

    def test_output_pin_without_function_or_ff(self):
        v = SYNTH_V.replace("""sky130_fd_sc_hd__inv_1 u3 (.A(q1),
    .Y(n2));""", """sky130_fd_sc_hd__bad_1 u3 (.A(q1),
    .Y(n2));""")
        self.assert_refuses("no Liberty function and no ff group", verilog=v)

    def test_multiply_driven_net(self):
        v = SYNTH_V.replace(""" sky130_fd_sc_hd__inv_1 u4 (.A(q1),
    .Y());""", """ sky130_fd_sc_hd__inv_1 u4 (.A(q1),
    .Y(n2));""")
        self.assert_refuses("driven by both", verilog=v)

    def test_net_read_but_never_driven(self):
        v = SYNTH_V.replace(".B1(bus_re)", ".B1(dangling_net)")
        self.assert_refuses("never driven", verilog=v)

    def test_unconnected_input_pin(self):
        v = SYNTH_V.replace(".A2(raw_valid),\n", "")
        self.assert_refuses("unconnected", verilog=v)

    def test_falling_edge_flop_has_no_mapping(self):
        lib = SYNTH_LIB.replace('clocked_on : "CLK";', 'clocked_on : "!CLK";')
        self.assert_refuses("rising-edge only", lib=lib)

    def test_liberty_threshold_other_than_50_is_refused(self):
        # every adc_bridge is a comparator at the deck's own delay-measurement
        # threshold; a deck that measures elsewhere needs that re-derived.
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            only_inv = """module trng_digital (clk, raw_bit, raw_valid, rst_n, gated);
 input clk;
 input raw_bit;
 input raw_valid;
 input rst_n;
 output gated;
 sky130_fd_sc_hd__inv_1 u1 (.A(clk),
    .Y(gated));
endmodule
"""
            v, l = write_pair(tmp, only_inv, liberty(
                comb_cell("sky130_fd_sc_hd__inv_1", ["A"], "Y", "(!A)"),
                threshold="40.000000000"))
            out = tmp / "out"
            with self.assertRaises(GateModelError) as cm:
                G.main([str(out), "--verilog", str(v), "--liberty", str(l)])
            self.assertIn("input_threshold_pct", str(cm.exception))
            self.assertFalse(out.exists())

    def test_cli_exits_non_zero_and_writes_nothing(self):
        """The whole point of fail-closed: no partial model on disk."""
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            v, l = write_pair(
                tmp,
                SYNTH_V.replace("sky130_fd_sc_hd__and2_1 u5",
                                "sky130_fd_sc_hd__nosuch_9 u5"),
                SYNTH_LIB)
            out = tmp / "out"
            proc = subprocess.run(
                [sys.executable, str(GENERATOR), str(out),
                 "--verilog", str(v), "--liberty", str(l)],
                capture_output=True, text=True, timeout=300)
            self.assertNotEqual(proc.returncode, 0, proc.stdout)
            self.assertIn("nosuch", proc.stderr)
            self.assertFalse(out.exists(), "a refused run must leave no output")

    def test_cli_succeeds_on_the_synthetic_pair(self):
        """The positive control for the test above: same CLI, mappable cells."""
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            v, l = write_pair(tmp)
            out = tmp / "out"
            proc = subprocess.run(
                [sys.executable, str(GENERATOR), str(out),
                 "--verilog", str(v), "--liberty", str(l), "--cycles", "4"],
                capture_output=True, text=True, timeout=300)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            for name in ("gate-model.cir", "gate-model.manifest.json",
                         "netlist.cir", "request.json", "plan.json"):
                self.assertTrue((out / name).is_file(), name)
            req = json.loads((out / "request.json").read_text())
            self.assertEqual(req["engine"], "ngspice")
            # The plan names itself after its own output directory; a
            # hardcoded name made every request claim to be the probe, and
            # sim/*/corners/ is append-only, so a wrong slug is permanent.
            plan = json.loads((out / "plan.json").read_text())
            self.assertEqual(plan["name"], out.name)
            # issue #668: the #595 fix overrides exactly one prose key at
            # the plan layer. The manifest's pre-#595 wording ("option 1
            # vs 2 is open, #431") stays byte-stable as #486 evidence, so
            # every plan must state the settled choice instead.
            self.assertEqual(plan["boundary_load_option"]["option"], 2)
            self.assertIn("option 2", plan["reductions"]["input_load"])
            self.assertNotIn("is open", plan["reductions"]["input_load"])
            # The complement the override exists to preserve: the emitted
            # manifest's wording of that field must still be the historical
            # #486 value, byte for byte (only that field -- the synthetic
            # circuit's counts and hashes differ by construction).
            emitted_manifest = json.loads(
                (out / "gate-model.manifest.json").read_text())
            committed_manifest = json.loads(COMMITTED_MANIFEST.read_text())
            self.assertEqual(emitted_manifest["reductions"]["input_load"],
                             committed_manifest["reductions"]["input_load"])
            # klt sim owns .lib/.temp/.tran and the .control block: the body
            # must carry NONE of them (comments excepted).
            cards = [ln for ln in (out / "netlist.cir").read_text().splitlines()
                     if not ln.startswith("*")]
            for forbidden in (".control", ".endc", ".tran", ".end", ".lib", ".temp"):
                self.assertFalse([ln for ln in cards if ln.startswith(forbidden)],
                                 f"{forbidden} must be left to klt sim")


# --------------------------------------------------------------------------
# 3. the two reductions, on hand-computable inputs
# --------------------------------------------------------------------------

class TestTruthTable(unittest.TestCase):
    def test_a21oi_table_matches_a_hand_computation(self):
        pins = ["A1", "A2", "B1"]
        table = truth_table(A21OI_FUNCTION, pins)
        # index = A1 + 2*A2 + 4*B1 (first input is the LSB -- measured)
        expect = ""
        for idx in range(8):
            a1, a2, b1 = idx & 1, (idx >> 1) & 1, (idx >> 2) & 1
            expect += "1" if ((not a1 and not b1) or (not a2 and not b1)) else "0"
        self.assertEqual(table, expect)
        # and spelled out, so a change to either side is visible in review:
        # Y = !((A1&A2)|B1): 1 unless (A1&A2) or B1
        self.assertEqual(table, "1110" "0000")

    def test_index_order_puts_the_first_input_in_the_lsb(self):
        # the ordering is a MEASURED property of ngspice's d_genlut (four
        # one-hot table_values against all four input combinations), so pin it.
        self.assertEqual(truth_table("(A&!B)", ["A", "B"]), "0100")
        self.assertEqual(truth_table("(!A&B)", ["A", "B"]), "0010")

    def test_nand_and_nor_and_xor_and_constants(self):
        self.assertEqual(truth_table("(!A) | (!B)", ["A", "B"]), "1110")
        self.assertEqual(truth_table("(!A&!B)", ["A", "B"]), "1000")
        self.assertEqual(truth_table("A^B", ["A", "B"]), "0110")
        self.assertEqual(truth_table("A'", ["A"]), "10")
        self.assertEqual(truth_table("A B", ["A", "B"]), "0001")  # juxtaposition
        self.assertEqual(truth_table("1", ["A"]), "11")

    def test_xor_binds_tighter_than_and(self):
        # Liberty's documented precedence: '^' over '&'/juxtaposition, the
        # opposite of C. Both mixed forms are asserted over all 8 rows so the
        # two nestings cannot pass by accident (issue #496 item 4).
        pins = ["A", "B", "C"]
        # (A ^ B) & C
        expect = ""
        for idx in range(8):
            a, b, c = idx & 1, (idx >> 1) & 1, (idx >> 2) & 1
            expect += "1" if ((a ^ b) and c) else "0"
        self.assertEqual(truth_table("A ^ B & C", pins), expect)
        self.assertEqual(truth_table("A ^ B & C", pins), "00000110")
        # A & (B ^ C)
        expect = ""
        for idx in range(8):
            a, b, c = idx & 1, (idx >> 1) & 1, (idx >> 2) & 1
            expect += "1" if (a and (b ^ c)) else "0"
        self.assertEqual(truth_table("A & B ^ C", pins), expect)
        self.assertEqual(truth_table("A & B ^ C", pins), "00010100")
        # juxtaposition follows the same precedence as an explicit '&'
        self.assertEqual(truth_table("A B ^ C", pins), "00010100")

    def test_function_referencing_an_unknown_pin_is_refused(self):
        with self.assertRaises(GateModelError):
            truth_table("(A&C)", ["A", "B"])

    def test_unparseable_function_is_refused(self):
        for expr in ("(A&", "A&&B", "A@B", "A)"):
            with self.assertRaises(GateModelError):
                truth_table(expr, ["A", "B"])


class TestNldmReduction(unittest.TestCase):
    def templates(self) -> dict:
        lines = ['lu_table_template ("del_2_2") {',
                 'variable_1 : "input_net_transition";',
                 'variable_2 : "total_output_net_capacitance";',
                 "}"]
        g = parse_liberty_group(lines)
        return {g.args[0]: g}

    def table(self, tname: str = "del_2_2"):
        lines = [f'cell_rise ("{tname}") {{',
                 "index_1(\"0.1, 0.5\");",
                 "index_2(\"0.001, 0.009\");",
                 "values(\"1.0, 2.0\", \"3.0, 5.0\");",
                 "}"]
        return NldmTable(parse_liberty_group(lines), "test", self.templates())

    def test_corner_values_are_exact(self):
        t = self.table()
        self.assertAlmostEqual(t.at(0.1, 0.001), 1.0)
        self.assertAlmostEqual(t.at(0.1, 0.009), 2.0)
        self.assertAlmostEqual(t.at(0.5, 0.001), 3.0)
        self.assertAlmostEqual(t.at(0.5, 0.009), 5.0)

    def test_bilinear_midpoint(self):
        t = self.table()
        # slew midpoint, load midpoint -> mean of the four corners
        self.assertAlmostEqual(t.at(0.3, 0.005), (1.0 + 2.0 + 3.0 + 5.0) / 4)
        # load midpoint at the fast slew row only
        self.assertAlmostEqual(t.at(0.1, 0.005), 1.5)

    def test_out_of_range_is_clamped_never_extrapolated(self):
        t = self.table()
        self.assertAlmostEqual(t.at(0.0, 0.0), 1.0)
        self.assertAlmostEqual(t.at(99.0, 99.0), 5.0)
        self.assertAlmostEqual(t.at(0.0, 99.0), 2.0)

    def test_malformed_table_is_refused(self):
        lines = ["cell_rise (\"bad\") {",
                 "index_1(\"0.1, 0.5\");",
                 "index_2(\"0.001, 0.009\");",
                 "values(\"1.0, 2.0\", \"3.0\");",
                 "}"]
        with self.assertRaises(GateModelError):
            NldmTable(parse_liberty_group(lines), "bad", self.templates())

    def test_transposed_template_axes_are_refused(self):
        # at(slew, load) brackets index_1 with slew and index_2 with load; a
        # deck whose template swaps the axes would be read transposed, so it
        # is refused rather than silently accepted (issue #496 item 2).
        lines = ['lu_table_template ("del_2_2") {',
                 'variable_1 : "total_output_net_capacitance";',
                 'variable_2 : "input_net_transition";',
                 "}"]
        g = parse_liberty_group(lines)
        tmpl = {g.args[0]: g}
        with self.assertRaises(GateModelError) as cm:
            NldmTable(self._raw_table(), "test", tmpl)
        self.assertIn("transposed", str(cm.exception))

    def test_unknown_template_name_is_refused(self):
        with self.assertRaises(GateModelError) as cm:
            self.table(tname="del_9_9")
        self.assertIn("does not define", str(cm.exception))

    def _raw_table(self):
        lines = ["cell_rise (\"del_2_2\") {",
                 "index_1(\"0.1, 0.5\");",
                 "index_2(\"0.001, 0.009\");",
                 "values(\"1.0, 2.0\", \"3.0, 5.0\");",
                 "}"]
        return parse_liberty_group(lines)

    def test_delay_is_the_max_over_arcs_and_floored(self):
        with tempfile.TemporaryDirectory() as td:
            _, model = build(Path(td))
            # Hand arithmetic. q1 is read by u3.A, u4.A and u5.B, each
            # 0.002 pF, so C_load = 0.006 pF; the slew operating point is
            # 0.1 ns = index_1[0], so only the fast-slew row is used.
            #   CLK->Q   cell_rise row 0: 0.9 .. 1.1 ns over load 0.001..0.009
            #            -> 0.9 + 0.2 * (0.005/0.008) = 1.025 ns
            #            cell_fall row 0: 1.0 .. 1.2 -> 1.125 ns
            #   RESET_B->Q arc is 0.7/0.8 ns flat, so the max over the two
            #   arcs is the CLK arc. Index [0][0] (0.9/1.0) is NOT what a
            #   silent reduction would have given -- that is the point.
            dff = [ln for ln in model.body if ".model mu2 d_dff" in ln]
            self.assertEqual(len(dff), 1, model.body)
            # since #862 the emitted pair is ONE delay, the pair's maximum
            # (GL.ONE_DELAY_RULE): 1.125 ns in both directions. The Liberty
            # rise, 1.025 ns, is still what CellModel.delays() returns -- the
            # reduction above is unchanged, only what the emitter writes.
            self.assertIn("rise_delay=1.125e-09", dff[0])
            self.assertIn("fall_delay=1.125e-09", dff[0])
            self.assertIn(f"clk_delay={G._eng(G.MIN_DELAY_S)}", dff[0])


# --------------------------------------------------------------------------
# 4. emitted-netlist structure, on the synthetic pair
# --------------------------------------------------------------------------

class TestEmittedStructure(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.design, self.model = build(Path(self._td.name))
        self.body = self.model.body
        self.text = self.model.text()

    def tearDown(self):
        self._td.cleanup()

    def test_instance_accounting(self):
        m = self.model.manifest
        self.assertEqual(m["routed_instances"], 6)
        # u1 a21oi, u3 inv, u5 and2 -> genlut; u2 -> d_dff;
        # u4 (output open) and ANTENNA_1 (no output pin) -> declared no-ops
        self.assertEqual(m["primitives"], {"d_genlut": 3, "d_dff": 1})
        self.assertEqual(len(m["declared_no_op_instances"]), 2)
        self.assertEqual(
            {n["instance"] for n in m["declared_no_op_instances"]}, {"u4", "ANTENNA_1"})
        self.assertEqual(m["polarity_inverters"], 1)

    def test_active_low_clear_gets_a_shared_polarity_inverter(self):
        inv = [ln for ln in self.body if ln.startswith("Apol0 ")]
        self.assertEqual(len(inv), 1, self.body)
        self.assertEqual(inv[0].split()[1:3], ["dn_rst_n", "dn_pol0_rst_n"])
        dff = next(ln for ln in self.body if ln.startswith("Au2 "))
        # d_dff node order: data clk set reset out nout
        self.assertEqual(dff.split()[1:7],
                         ["dn_n1", "dn_clk", "null", "dn_pol0_rst_n", "dn_q1", "null"])

    def test_bridges_cover_every_port_once(self):
        # issue #823: the sampler's raw pins have their own card; with the
        # boundary and testbench cards every input port is bridged exactly
        # once, in a netlist order that does not depend on how the boundary
        # is grouped into cards (#843: all three name one comparator)
        boundary = next(ln for ln in self.body if ln.startswith("Aadc_boundary "))
        self.assertEqual(re.findall(r"\[(.*?)\]", boundary)[0].split(), ["clk", "rst_n"])
        raw = next(ln for ln in self.body if ln.startswith("Aadc_raw "))
        self.assertEqual(re.findall(r"\[(.*?)\]", raw)[0].split(), ["raw_bit", "raw_valid"])
        tb = next(ln for ln in self.body if ln.startswith("Aadc_tb "))
        self.assertEqual(re.findall(r"\[(.*?)\]", tb)[0].split(), ["bus_re"])
        bridged = [n for ln in self.body if ln.startswith("Aadc_")
                   for n in re.findall(r"\[(.*?)\]", ln)[0].split()]
        self.assertEqual(sorted(bridged), sorted(self.design.port_bits("input")))
        dac = " ".join(self.text.splitlines()[
            next(i for i, ln in enumerate(self.body) if ln.startswith("Adac_obs ")):])
        # 'gated' is an assign alias of n2, so the bridge's digital side must be
        # the DRIVEN net, not the alias
        self.assertIn("dn_n2", dac)
        self.assertIn("gated", dac)

    def test_supply_nets_exist_by_name(self):
        self.assertIn("Vvdd vdd 0 dc 1.8", self.body)
        self.assertIn("Vvss vss 0 dc 0", self.body)

    def test_bridge_threshold_tracks_the_supply(self):
        _, m2 = build(Path(self._td.name) / "x" if False else Path(self._td.name),
                      supply_v=1.62)
        r = m2.manifest["reductions"]
        self.assertAlmostEqual(r["adc_bridge_in_low_v"], 1.62 * 0.5)
        self.assertAlmostEqual(r["adc_bridge_in_high_v"], 1.62 * 0.5)
        self.assertAlmostEqual(r["dac_bridge_out_high_v"], 1.62)
        self.assertNotIn("adc_raw_bridge_in_v", r)

    def test_every_bridge_is_one_comparator(self):
        # records/20261130-141500-823-x-probe.md: the sampler's output crosses
        # the boundary band mid-transition in 7-19 ps, and a solver timepoint
        # inside it latches UNKNOWN through the whole model -- so #823 gave the
        # raw pins a bridge with no band, in_low == in_high == the deck's own
        # threshold. #843: the same pulse on a TESTBENCH input (its PWL edge
        # crosses the band at a solver timepoint) left nets stuck at X through
        # the gate model, and a flop latched one; so every bridge -- boundary,
        # raw pins, testbench -- is now that one comparator, and no banded
        # model remains in the deck.
        raw = self.unwrapped("Aadc_raw ")
        self.assertEqual(raw.split()[1:], ["[raw_bit", "raw_valid]",
                                           "[dn_raw_bit", "dn_raw_valid]", "adc_b"])
        self.assertEqual(self.unwrapped("Aadc_boundary "),
                         "Aadc_boundary [clk rst_n] [dn_clk dn_rst_n] adc_b")
        self.assertEqual(self.unwrapped("Aadc_tb "), "Aadc_tb [bus_re] [dn_bus_re] adc_b")
        self.assertEqual([ln for ln in self.body if ln.startswith(".model adc_")],
                         [".model adc_b adc_bridge(in_low=0.9 in_high=0.9)"])
        self.assertIn("* bridge threshold: 0.9000 V (50 % of supply, the deck's own): every adc_bridge "
                      "a comparator with no UNKNOWN state (issues #823, #843)", self.body)
        r = self.model.manifest["reductions"]
        self.assertAlmostEqual(r["adc_bridge_in_low_v"], 0.9)
        self.assertAlmostEqual(r["adc_bridge_in_high_v"], 0.9)
        self.assertEqual(self.model.manifest["boundary"]["raw_pins"], ["raw_bit", "raw_valid"])
        self.assertEqual(self.model.manifest["boundary"]["analog_digital"],
                         ["clk", "raw_bit", "raw_valid", "rst_n"])

    def unwrapped(self, prefix: str) -> str:
        """A single emitted card with its ``+`` continuations joined back up."""
        out = None
        for ln in self.body:
            if ln.startswith(prefix):
                out = ln
            elif out is not None and ln.startswith("+"):
                out += " " + ln[1:].strip()
            elif out is not None:
                break
        self.assertIsNotNone(out, prefix)
        return out

    def test_genlut_input_load_is_the_liberty_capacitance(self):
        card = self.unwrapped(".model mu1 d_genlut")
        loads = re.search(r"input_load=\[(.*?)\]", card).group(1).split()
        self.assertEqual(len(loads), 3)                 # A1 A2 B1
        self.assertTrue(all(abs(float(x) - 2e-15) < 1e-18 for x in loads), loads)

    def test_load_only_instance_still_loads_its_driver(self):
        # u4's input capacitance must appear in q1's C_load even though u4
        # contributes no primitive: the no-op is a logic no-op, not an
        # electrical one. q1 drives u3.A, u4.A and u5.B -> 3 x 0.002 pF.
        self.assertEqual(len(self.model.manifest["declared_no_op_instances"]), 2)
        card = self.unwrapped(".model mu3 d_genlut")
        rise = float(re.search(r"rise_delay=\[(.*?)\]", card).group(1))
        # 0.006 pF is past index_2's 0.009 upper bound? no: 0.006 < 0.009, so
        # the lookup interpolates rather than clamps, giving a value strictly
        # between the 0.001 and 0.009 columns of the fast-slew row.
        self.assertGreater(rise, 0.100e-9)
        self.assertLess(rise, 0.300e-9)

    def test_no_card_exceeds_the_wrap_width(self):
        for ln in self.body:
            if ln.startswith("*"):
                continue
            self.assertLessEqual(len(ln), G.WRAP_COLS + 8, ln)

    def test_net_name_collision_is_refused(self):
        v = SYNTH_V.replace(".Y(n1));", ".Y(\\n1 [0]));").replace(
            " wire n1;", " wire n1;\n wire n1_0_;")
        v = v.replace(".D(n1),", ".D(\\n1 [0]),")
        # introduce a second token that flattens to the same flat name
        v = v.replace(".A(q1),\n    .Y());", ".A(n1_0_),\n    .Y());")
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(GateModelError) as cm:
                build(Path(td), verilog=v)
            self.assertIn("collision", str(cm.exception))


# --------------------------------------------------------------------------
# 4b. one delay per primitive: a gate cannot sit at a value its inputs do not
#     imply under the coupled solver (issue #862)
# --------------------------------------------------------------------------
# records/20261130-223000-697d5750.md: under the coupled deck an a21oi whose
# two inputs move 10.8 ps apart (rise 113 ps, fall 44 ps) answered the first
# input and never the second, and sat at the wrong value for the rest of the
# cycle. The ngspice-47 source says why. EVTqueue_output (evt/evtqueue.c)
# splices a new output event in time order and, when it lands BEFORE a pending
# event of the same output, marks the pending one ``removed``. That needs the
# pending transition to be the SLOWER one: a rise of 113 ps pending, a fall of
# 44 ps posted 10.8 ps later. EVTdequeue_output then consumes the remover and
# steps ``current`` past the removed event -- but dctran.c dequeues events up
# to the PROJECTED timepoint before the step is accepted, and a rejected step
# runs EVTbackup_output_queue, which resets ``current`` to "first event with
# event_time > new_time" WITHOUT skipping ``removed`` events. Backed out into
# (remover, removed] = (+54.8, +113] ps, the removed rise is current again and
# fires at +113 ps with its input events already consumed: no corrector.
# With ONE delay per primitive a primitive's own events are always posted in
# chronological order, nothing is ever spliced before anything, and the path
# is closed. The real-engine reproducer below pins both halves.

_MALIGNANT_A21OI_LIB = liberty(
    comb_cell("sky130_fd_sc_hd__a21oi_1", ["A1", "A2", "B1"], "Y", A21OI_FUNCTION,
              rise=("0.300",) * 4, fall=("0.120",) * 4)
    + comb_cell("sky130_fd_sc_hd__inv_1", ["A"], "Y", "(!A)")
    + comb_cell("sky130_fd_sc_hd__and2_1", ["A", "B"], "X", "(A&B)")
    + DFRTP + NO_FUNCTION + DIODE)


def primitive_delays(card: str) -> tuple[float, float]:
    """(rise, fall) of one emitted ``d_genlut`` / ``d_dff`` model card."""
    rise = re.search(r"rise_delay=\[?\s*([0-9.e+-]+)\s*\]?", card)
    fall = re.search(r"fall_delay=\[?\s*([0-9.e+-]+)\s*\]?", card)
    assert rise and fall, card
    return float(rise.group(1)), float(fall.group(1))


class TestOneDelayPerPrimitive(unittest.TestCase):
    """Every emitted primitive carries ONE delay, the maximum of its Liberty
    rise/fall pair at the operating point, in both directions."""

    def cards(self, model) -> dict[str, str]:
        out = {}
        for ln in model.body:
            m = re.match(r"^\.model (m\S+) (d_genlut|d_dff)\(", ln)
            if m:
                out[m.group(1)] = self.unwrapped(model.body, f".model {m.group(1)} ")
        return out

    def unwrapped(self, body: list[str], prefix: str) -> str:
        out = None
        for ln in body:
            if ln.startswith(prefix):
                out = ln
            elif out is not None and ln.startswith("+"):
                out += " " + ln[1:].strip()
            elif out is not None:
                break
        assert out is not None, prefix
        return out

    def test_every_primitive_is_emitted_with_one_delay(self):
        with tempfile.TemporaryDirectory() as td:
            _, model = build(Path(td))
        cards = self.cards(model)
        self.assertEqual(sorted(cards), ["mu1", "mu2", "mu3", "mu5"])
        for name, card in cards.items():
            rise, fall = primitive_delays(card)
            self.assertEqual(rise, fall, f"{name}: rise {rise} != fall {fall}: a primitive "
                             "with a slower direction lets the event kernel remove a pending "
                             "transition and revive it after a rejected step (#862)")

    def test_the_delay_is_the_liberty_pairs_maximum(self):
        # Hand arithmetic at the synthetic operating point (slew 0.1 ns =
        # index_1[0], so only the fast-slew row is used; see
        # TestNldmReduction for the pair). Comb cells: cell_rise row 0 runs
        # 0.1 .. 0.3 ns and cell_fall row 0 0.2 .. 0.4 ns over load
        # 0.001 .. 0.009 pF, so the pair's maximum is always the fall row.
        #   mu1 a21oi: n1 is read by u2.D only, 0.004 pF -> frac 0.375
        #              -> rise 0.175, fall 0.275 -> 0.275 ns
        #   mu3 inv:   n2 is read by u5.A (0.002 pF; 'gated' is an alias of
        #              n2 and carries no port load) -> frac 0.125
        #              -> rise 0.125, fall 0.225 -> 0.225 ns
        #   mu5 and2:  alarm is a port with no receiver -> C_load 0, clamped
        #              to index_2[0] -> rise 0.100, fall 0.200 -> 0.200 ns
        #   mu2 dff:   q1 is read by u3.A, u4.A, u5.B = 0.006 pF -> CLK arc
        #              rise 1.025, fall 1.125; the RESET_B arc is 0.7/0.8
        #              flat, so the max over arcs is the CLK arc -> 1.125 ns
        with tempfile.TemporaryDirectory() as td:
            _, model = build(Path(td))
        cards = self.cards(model)
        expected = {"mu1": 0.275e-9, "mu3": 0.225e-9, "mu5": 0.200e-9, "mu2": 1.125e-9}
        for name, want in expected.items():
            rise, fall = primitive_delays(cards[name])
            self.assertAlmostEqual(rise, want, delta=1e-15, msg=name)
            self.assertAlmostEqual(fall, want, delta=1e-15, msg=name)

    def test_the_liberty_pair_is_unchanged_by_the_rule(self):
        with tempfile.TemporaryDirectory() as td:
            v, l = write_pair(Path(td))
            design = parse_verilog(v)
            blocks, header, templates = extract_cell_blocks(l, set(design.cell_histogram()))
            dfrtp = CellModel("sky130_fd_sc_hd__dfrtp_1",
                              blocks["sky130_fd_sc_hd__dfrtp_1"], templates)
            rise, fall = dfrtp.delays(0.1, 0.006, "Q")
            self.assertAlmostEqual(rise, 1.025e-9)
            self.assertAlmostEqual(fall, 1.125e-9)
            self.assertAlmostEqual(dfrtp.delay(0.1, 0.006, "Q"), 1.125e-9)

    def test_manifest_records_the_rule_and_its_cost(self):
        with tempfile.TemporaryDirectory() as td:
            _, model = build(Path(td))
        r = model.manifest["reductions"]
        self.assertIn("one delay per primitive", r["cell_delay"])
        self.assertIn("#862", r["cell_delay"])
        self.assertIn("pair's maximum", r["dff"])
        # the a21oi (0.3/0.12) and the and2 (0.1/0.2) pairs differ; the inv
        # and the dff pairs differ too (0.1/0.2 and 1.025/1.125 at their
        # loads): every emitted primitive here had an asymmetric pair, and the
        # largest equalisation is the flop's 0.1 ns
        cost = r["asymmetric_liberty_pairs"]
        self.assertEqual(cost["instances"], 4)
        self.assertEqual(cost["cell_types"], sorted("sky130_fd_sc_hd__" + c
                                  for c in ("and2_1", "a21oi_1", "dfrtp_1", "inv_1")))
        self.assertAlmostEqual(cost["max_difference_s"], 0.1e-9)
        self.assertIn("one delay per primitive", model.manifest["realisation"])
        self.assertTrue(any(ln.startswith("* one delay per primitive") for ln in model.body))


# The real-engine reproducer. The digital side is the record's gate: two
# flops on one leaf clock with CLK->Q fall 300 ps and rise 310.8 ps (the
# 10.8 ps offset of records/20261130-223000, scaled with the gate's delays)
# feeding !((q0 & en) | q1), table 11100000, the gate's .model card whatever
# build_gate_model emits for the synthetic a21oi above. The analog partition
# is a sine-driven diode behind an RC: its exponential turn-on is the
# curvature that makes the solver reject the one step whose backup lands
# between the remover's and the removed event's times. The timepoints are the
# solver's (ngspice-47, trtol forced to 1 with A-devices), so the disturber's
# delay is placed where that reject was measured to fall (2.02 ns for the
# 300/120 ps pair); it is not a function of the card.
REPRO_DECK = """\
* issue #862 reproducer: !((q0 & en) | q1), inputs 10.8 ps apart, analog on the solver
.param VDD=1.98
Vvdd vdd 0 dc {VDD}
Vvss vss 0 dc 0
Vclk clk 0 PWL(0 0 1.5n 0 1.6n {VDD} 41.6n {VDD} 41.7n 0 60n 0)
Aadc_clk [clk] [dn_clk] adc_b
Aadc_vdd [vdd] [one] adc_b
Aadc_vss [vss] [zero] adc_b
.model adc_b adc_bridge(in_low=0.99 in_high=0.99 rise_delay=1p fall_delay=1p)
AF0 zero dn_clk null null q0 null mF0
.model mF0 d_dff(rise_delay=300p fall_delay=300p clk_delay=1p set_delay=1p reset_delay=1p ic=1)
AF1 one dn_clk null null q1 null mF1
.model mF1 d_dff(rise_delay=310.8p fall_delay=310.8p clk_delay=1p set_delay=1p reset_delay=1p ic=0)
Aa [q0 one q1] [y] ma
GATE_MODEL
Adac [q0 q1 y] [q0a q1a ya] dac_b
.model dac_b dac_bridge(out_low=0 out_high={VDD} out_undef=0.99 t_rise=2p t_fall=2p)
DISTURBER
.tran 0.5p 3n 1.4n 100p
.print tran v(ya) v(q0a) v(q1a)
.end
"""
REPRO_DISTURBED = """\
Vr rk 0 SIN(0 1.5 2.5G 2.02n)
R1 rk r 1k
D1 r 0 DM
C1 r 0 20f
.model DM D"""
REPRO_QUIET = """\
Vr rk 0 DC 0
R1 rk r 1k
D1 r 0 DM
C1 r 0 20f
.model DM D"""
NGSPICE = shutil.which("ngspice")


def run_repro(card: str, disturber: str) -> tuple[float, float, float]:
    """Run the reproducer once; return (v(y) at the end, v(q0), v(q1)) read
    from the last timepoint of the ``.print`` table."""
    with tempfile.TemporaryDirectory() as td:
        deck = Path(td) / "repro.cir"
        deck.write_text(REPRO_DECK.replace("GATE_MODEL", card.replace(".model mu1 ", ".model ma "))
                        .replace("DISTURBER", disturber))
        proc = subprocess.run([NGSPICE, "-b", "-o", str(Path(td) / "log"), str(deck)],
                              capture_output=True, text=True, timeout=300)
        log = (Path(td) / "log").read_text()
    assert proc.returncode == 0 and "Transient Analysis" in log, log[-2000:]
    # ngspice splits a wide table into blocks that share the row index
    rows: dict[int, dict[str, float]] = {}
    for blk in re.split(r"\n(?=Index\s+time)", log):
        head = blk.split("\n", 1)[0]
        cols = head.split()[1:]
        for ln in blk.splitlines()[2:]:
            parts = ln.split()
            if len(parts) >= 2 and re.match(r"^\d+$", parts[0]):
                rows.setdefault(int(parts[0]), {}).update(zip(cols, map(float, parts[1:])))
    last = rows[max(rows)]
    return last["v(ya)"], last["v(q0a)"], last["v(q1a)"]


@unittest.skipUnless(NGSPICE is not None, "needs ngspice on PATH (ngspice-47 is the measured engine)")
class TestEngineReproducer(unittest.TestCase):
    """The real engine, on the card ``build_gate_model`` emits."""

    def emitted_a21oi_card(self) -> str:
        with tempfile.TemporaryDirectory() as td:
            _, model = build(Path(td), lib=_MALIGNANT_A21OI_LIB)
        card = next(ln for ln in model.body if ln.startswith(".model mu1 d_genlut("))
        return card

    def test_the_emitted_card_keeps_the_gate_at_what_its_inputs_imply(self):
        # q0 = 0 and q1 = 1 imply y = !((0 & 1) | 1) = 0, and the gate must
        # END there whatever the solver does with its steps
        y, q0, q1 = run_repro(self.emitted_a21oi_card(), REPRO_DISTURBED)
        self.assertEqual((q0, q1), (0.0, 1.98))
        self.assertLess(y, 0.1, f"the gate sits at {y} V with q0 = 0, q1 = 1: the lost "
                        "transition of records/20261130-223000, reproduced")

    def test_premise_an_asymmetric_pair_in_the_malignant_direction_is_lost(self):
        # The engine defect this realisation works around, pinned so the day a
        # pinned engine stops showing it, this fails and DR-0022 is revisited:
        # a 300 ps rise pending, a 120 ps fall posted 10.8 ps later -- the
        # fall removes the rise, the remover is consumed, a rejected step is
        # backed out between them and the removed rise fires with nothing
        # left to correct it
        card = ('.model ma d_genlut(table_values="11100000" rise_delay=[300p] '
                'fall_delay=[120p] input_load=[1p 1p 1p])')
        y, q0, q1 = run_repro(card, REPRO_DISTURBED)
        self.assertEqual((q0, q1), (0.0, 1.98))
        self.assertGreater(y, 1.9, "ngspice no longer loses the transition: the #862 pin "
                        "premise is gone, revisit DR-0022")

    def test_the_same_asymmetric_card_is_correct_without_the_analog_partition(self):
        # the record's isolated slice: the same pair, no rejected step, the
        # pending rise is cancelled and never revived
        card = ('.model ma d_genlut(table_values="11100000" rise_delay=[300p] '
                'fall_delay=[120p] input_load=[1p 1p 1p])')
        y, q0, q1 = run_repro(card, REPRO_QUIET)
        self.assertEqual((q0, q1), (0.0, 1.98))
        self.assertLess(y, 0.1)

    def test_the_reversed_asymmetry_is_not_malignant(self):
        # 120 ps rise pending, 300 ps fall posted later: the fall is appended
        # AFTER the pending rise, nothing is removed, the gate pulses and
        # ends where its inputs put it -- the malignant case needs the pending
        # transition to be the slower one, which is why the rule is equality
        # and not "fall >= rise"
        card = ('.model ma d_genlut(table_values="11100000" rise_delay=[120p] '
                'fall_delay=[300p] input_load=[1p 1p 1p])')
        y, q0, q1 = run_repro(card, REPRO_DISTURBED)
        self.assertEqual((q0, q1), (0.0, 1.98))
        self.assertLess(y, 0.1)


# --------------------------------------------------------------------------
# 5. the t_clk_first card tracks vih (issue #496 item 3)
# --------------------------------------------------------------------------

def short_cycles() -> list[dict]:
    sys.path.insert(0, str(BLOCK))
    import program as P  # noqa: E402
    return P.build_program(limit=4)[0]


class TestClkThresholdCard(unittest.TestCase):
    """The clock's 50 % crossing is ``vih * threshold_pct / 100`` -- NOT
    ``supply_v / 2``: ``--vih`` and ``--supply-v`` are independent knobs that
    merely coincide today, and clk is driven 0..vih (issue #496 item 3)."""

    def card(self, vih: float, pct: float = 50.0) -> str:
        meas, _ = G.measurement_cards(short_cycles(), vih, pct)
        (card,) = [m["spice"] for m in meas if m["name"] == "t_clk_first"]
        return card

    def test_committed_defaults_reproduce_the_committed_card(self):
        # byte-identical to the committed gate-model-full deck, so a
        # regeneration moves no committed artifact
        self.assertEqual(self.card(1.8),
                         ".meas tran t_clk_first WHEN v(clk)=0.9 RISE=1")

    def test_threshold_tracks_vih_not_a_literal(self):
        self.assertEqual(self.card(1.2),
                         ".meas tran t_clk_first WHEN v(clk)=0.6 RISE=1")
        self.assertEqual(self.card(1.8, pct=45.0),
                         ".meas tran t_clk_first WHEN v(clk)=0.81 RISE=1")


# --------------------------------------------------------------------------
# 5b. the card set is program.py's; its duplicate-name refusal stays the
#     generator's own fail-closed error (issue #804)
# --------------------------------------------------------------------------

class TestMeasurementCardsFailClosed(unittest.TestCase):
    """``measurement_cards`` delegates to ``program.gate_measurement_cards``
    (#804). The collector's ``ValueError`` on a repeated measurement name --
    which ``klt`` coverage cannot key -- must leave this CLI as the
    ``GateModelError`` it always raised (exit 2, nothing written)."""

    def test_the_real_set_has_no_repeated_name(self):
        meas, _save = G.measurement_cards(short_cycles(), 1.8, 50.0)
        self.assertEqual(len({m["name"] for m in meas}), len(meas))

    def test_a_repeated_name_leaves_as_gate_model_error(self):
        with mock.patch.object(G.P, "gate_measurement_cards",
                               side_effect=ValueError("duplicate measurement names")):
            with self.assertRaises(GateModelError) as cm:
                G.measurement_cards(short_cycles(), 1.8, 50.0)
        self.assertEqual(str(cm.exception), "duplicate measurement names")
        self.assertIsInstance(cm.exception.__cause__, ValueError)


# --------------------------------------------------------------------------
# 6. the reducer refuses incomplete evidence (issue #496 item 1)
# --------------------------------------------------------------------------

COMMITTED_GATE_PLAN = BLOCK / "corners" / "gate-model-full" / "plan.json"
COMMITTED_GATE_REPORT = BLOCK / "runs" / "20261114-gate-model-full" / "report.json"


class TestReducerMeasurementCompleteness(unittest.TestCase):
    """``compare()`` must refuse incomplete evidence (issue #496 item 1): a
    measurement the deck did not produce would otherwise silently decode as
    0 -- or never be checked at all -- and the verdict would say PASS."""

    def plan(self, measurement_count: int) -> dict:
        return {
            "realisation": "test",
            "reductions": {"supply_v": 1.8},
            "program": {"cycles": 4, "t_stop_ns": 200.0},
            "raw_bit_pattern": "0101",
            "measurement_count": measurement_count,
        }

    def compare(self, measurements: list[dict], measurement_count: int) -> dict:
        report = {"corners": [{
            "corner_id": "tt_test", "status": "pass", "runtime_s": 1.0,
            "measurements": measurements,
        }]}
        return CMP.compare(report, self.plan(measurement_count))

    @staticmethod
    def word(word: int = 0, drop: set[int] = frozenset()) -> list[dict]:
        return [{"name": f"rdata_k0_b{b}", "value": 1.8 if (word >> b) & 1 else 0.0}
                for b in range(32) if b not in drop]

    @staticmethod
    def scalars(values: dict[str, float] | None = None) -> list[dict]:
        # the four scalar observables of cycle 0, names per SCALAR_RE in
        # program.py (the comparator both CLIs share): <sig>_k0 for
        # alarm/gated/startup_done/out_valid
        values = values or {}
        return [{"name": f"{sig}_k0", "value": values.get(sig, 0.0)}
                for sig in ("alarm", "gated", "startup_done", "out_valid")]

    def test_count_mismatch_is_refused(self):
        meas = self.word()
        with self.assertRaises(SystemExit) as cm:
            self.compare(meas[:-1], measurement_count=len(meas))
        msg = str(cm.exception)
        self.assertIn(str(len(meas) - 1), msg)
        self.assertIn(str(len(meas)), msg)

    def test_word_missing_a_bit_is_refused_not_decoded_as_zero(self):
        with self.assertRaises(SystemExit) as cm:
            self.compare(self.word(drop={7}), measurement_count=31)
        msg = str(cm.exception)
        self.assertIn("rdata_k0", msg)
        self.assertIn("[7]", msg)

    def test_duplicate_word_bit_is_refused_even_when_the_list_length_matches(self):
        # issue #548: the count guard reads the LIST length, but every
        # check reads the DEDUPLICATED dict -- a repeated name displaces
        # the entry it duplicates and silently drops its check while the
        # verdict stays pass. This fixture is the word path: bit 0 of the
        # read word is overwritten by a gated_k0 name and a duplicate
        # gated_k0 is appended, so the list length still matches while
        # the rdata word silently loses a bit. (The scalar shape the
        # issue actually measured has its own test below.)
        meas = self.word()
        meas[0] = {"name": "gated_k0", "value": 0.0}
        meas.append({"name": "gated_k0", "value": 0.0})
        with self.assertRaises(SystemExit) as cm:
            self.compare(meas, measurement_count=len(meas))
        msg = str(cm.exception)
        self.assertIn("duplicate measurement name", msg)
        self.assertIn("gated_k0", msg)

    def test_duplicate_scalar_name_is_refused_the_shape_issue_548_measured(self):
        # the shape the issue measured: the alarm_k0 scalar entry is
        # overwritten with a repeated gated_k0 name and the list length
        # still matches the plan. Unlike a word bit a lost scalar has no
        # bit-set guard behind it, so without the dedup guard this
        # fixture compares cleanly -- verdict pass on a silently
        # shrunken check set (the issue's 311/311 became 310/310 PASS).
        # The values are the model's own cycle-0/cycle-1 expectations so
        # the shrunken comparison really would pass under mutation.
        n = CMP.P.N_SAMPLES_REG + CMP.P.N_SAMPLES_STREAM
        rows = CMP.P.model_replay([0, 1, 0, 1] + [0] * (n - 4))
        supply = 1.8
        model = {sig: rows[0]["model"][sig]
                 for sig in ("alarm", "gated", "startup_done", "out_valid")}
        word = self.word(rows[1]["model"]["bus_rdata"])
        meas = word + self.scalars({sig: supply * bit for sig, bit in model.items()})
        meas[len(word)] = {"name": "gated_k0", "value": supply * model["gated"]}
        # meas[len(word)] was alarm_k0; it is now a second gated_k0
        with self.assertRaises(SystemExit) as cm:
            self.compare(meas, measurement_count=len(meas))
        msg = str(cm.exception)
        self.assertIn("duplicate measurement name", msg)
        self.assertIn("gated_k0", msg)

    def test_duplicate_displacing_an_entry_no_check_reads_is_still_refused(self):
        # t_clk_first is measured by the deck but maps to no check in the
        # reducer, so displacing it is invisible to every check -- the
        # dedup guard is the only thing that notices.
        meas = self.word() + self.scalars() + [{"name": "t_clk_first",
                                                "value": 0.0}]
        meas[-1] = {"name": "alarm_k0", "value": 0.0}
        with self.assertRaises(SystemExit) as cm:
            self.compare(meas, measurement_count=len(meas))
        msg = str(cm.exception)
        self.assertIn("duplicate measurement name", msg)
        self.assertIn("alarm_k0", msg)

    def test_a_complete_word_still_decodes(self):
        n = CMP.P.N_SAMPLES_REG + CMP.P.N_SAMPLES_STREAM
        rows = CMP.P.model_replay([0, 1, 0, 1] + [0] * (n - 4))
        expect = rows[1]["model"]["bus_rdata"]
        result = self.compare(self.word(expect), measurement_count=32)
        check = next(c for c in result["checks"] if c["measurement"] == "rdata_k0_b*")
        self.assertTrue(check["match"])
        self.assertEqual(result["verdict"], "pass")

    def test_committed_full_run_exposes_missing_stream_word(self):
        # the committed 749-measurement run clears both new guards: the count
        # matches the plan and every word is complete
        plan = json.loads(COMMITTED_GATE_PLAN.read_text())
        report = json.loads(COMMITTED_GATE_REPORT.read_text())
        result = CMP.compare(report, plan)
        self.assertEqual(result["verdict"], "fail")
        # out_valid_k37: the pre-fix capture shows the stream valid on a RAW_DATA read
        # of the selected FIFO, which the register-ownership rule now owns (#909)
        self.assertEqual((result["checks_matched"], result["checks_total"]), (308, 311))
        self.assertEqual([(m["measurement"], m["simulated"], m["model"]) for m in result["mismatches"]],
                         [("odata_k74_b*", 0, 0xc2f6274b), ("out_valid_k37", 1, 0),
                          ("out_valid_k74", 0, 1)])


COUPLED_PLAN = BLOCK / "runs" / "20261128-coupled-full" / "requests" / "coupled-full" / "plan.json"
COUPLED_REPORT = BLOCK / "runs" / "20261128-coupled-full" / "report.json"

#: the cycles where the standalone decks' testbench strobe
#: (``program.cycle_inputs`` ``raw_valid``) is low while the sampler is out of
#: reset: every bus cycle of the program. The sampler has no input that could
#: hold ``raw_valid`` off there, so the live run shows it high at all of them.
STANDALONE_STROBE_LOW = [0, 1, 2, 3, 36, 37, 38, 39, 40, 41, 74]


class TestCoupledReplay(unittest.TestCase):
    """The coupled comparator against the captured batch-fleet run.

    The report is the real one (job ``klt-sim-7d6f0e6f474f``,
    ``records/20261128-coupled-rate.md``): the extracted transistor sampler
    drove the routed gate model, so ``raw_bit`` and ``raw_valid`` are what the
    sampler put on its pins. The earlier fixture overlaid the program's own
    strobe schedule on standalone output, which made the strobe check agree
    with itself and hid that the sampler's ``raw_valid`` is a level.

    Each test perturbs the capture independently of the digital responses it
    is compared with.
    """

    def setUp(self):
        self.report = json.loads(COUPLED_REPORT.read_text())
        self.plan = json.loads(COUPLED_PLAN.read_text())

    def sample(self, name):
        return next(m for m in self.report["corners"][0]["measurements"] if m["name"] == name)

    def test_pre_fix_capture_loses_the_second_valid(self):
        result = CMP.compare(self.report, self.plan)
        # out_valid_k37: as above, the pre-fix capture predates register ownership
        self.assertEqual((result["checks_matched"], result["checks_total"]), (308, 310))
        self.assertEqual([(m["measurement"], m["simulated"], m["model"]) for m in result["mismatches"]],
                         [("out_valid_k37", 1, 0), ("out_valid_k68", 0, 1)])
        self.assertEqual(result["valid_mismatches"], [])
        self.assertEqual(result["verdict"], "fail")
        self.assertTrue(result["pass_criterion"]["within_budget"])
        self.assertAlmostEqual(result["rate"]["s_per_simulated_ns"], 431.63 / 7870.0)

    def test_replay_uses_captured_bits(self):
        sample = self.sample("raw_bit_k4")
        sample["value"] = 1.8 - sample["value"]
        result = CMP.compare(self.report, self.plan)
        self.assertEqual(result["verdict"], "fail")
        self.assertTrue(any(m["measurement"].startswith(("rdata_", "odata_")) for m in result["mismatches"]))
        self.assertEqual(result["valid_mismatches"], [])
        self.assertTrue(result["pass_criterion"]["within_budget"])

    def test_refuses_unrelated_deck(self):
        self.report["environment"]["netlist_sha256"] = "different"
        with self.assertRaisesRegex(SystemExit, "differs from the coupled deck"):
            CMP.compare(self.report, self.plan)

    def test_deasserted_strobe_is_reported(self):
        # the sampler's raw_valid is high from the first clock after reset
        # and stays high (design/README.md): a low or undecodable strobe at
        # any capture is the sampler failing, whichever cycle it is
        self.sample("raw_valid_k36")["value"] = 0.0
        result = CMP.compare(self.report, self.plan)
        self.assertEqual(result["valid_mismatches"], [36])
        self.assertEqual(result["verdict"], "fail")
        self.setUp()
        self.sample("raw_valid_k4")["value"] = 0.9
        result = CMP.compare(self.report, self.plan)
        self.assertIn("raw_valid_k4", [m["measurement"] for m in result["level_decode"]["undecodable"]])
        self.assertEqual(result["verdict"], "fail")

    def test_the_strobe_reference_is_the_sampler_not_the_testbench(self):
        # the live sampler is high in every cycle the standalone testbench
        # schedule holds raw_valid low, and none of that is a mismatch
        result = CMP.compare(self.report, self.plan)
        self.assertEqual(result["standalone_strobe_low"], STANDALONE_STROBE_LOW)
        self.assertEqual(result["valid_mismatches"], [])
        cycles, _ = CMP.P.build_program()
        self.assertEqual(CMP.sampler_valid(cycles), [1] * len(cycles))
        # derived from the deck's own reset and clock timing, not assumed:
        # a reset released after the first edge leaves cycle 0's capture low
        with mock.patch.object(CMP.P, "RST_N_RELEASE_NS", 350.0):
            self.assertEqual(CMP.sampler_valid(cycles)[:3], [0, 1, 1])

    def test_missing_or_unresolved_evidence_cannot_pass(self):
        self.sample("raw_valid_k1")["value"] = 0.9
        self.report["corners"][0]["measurements"].remove(self.sample("gated_k0"))
        self.sample("clk_at_stop")["value"] = None
        result = CMP.compare(self.report, self.plan)
        self.assertEqual(result["checks_total"], 0)
        self.assertIn("gated_k0", result["missing_measurements"])
        self.assertIn("raw_valid_k1", [m["measurement"] for m in result["level_decode"]["undecodable"]])
        self.assertIsNone(result["rate"]["simulated_ns"])
        self.assertEqual(result["verdict"], "fail")


# --------------------------------------------------------------------------
# 7. against the real Liberty deck (skipped without the PDK)
# --------------------------------------------------------------------------

def real_liberty() -> Path | None:
    try:
        return G.resolve_liberty(None, "tt_025C_1v80")
    except Exception:
        return None


REAL_LIB = real_liberty()


@unittest.skipUnless(REAL_LIB is not None,
                     "needs the pinned sky130A PDK install (klt pdk find)")
class TestAgainstRealLiberty(unittest.TestCase):
    def test_regenerating_reproduces_the_committed_manifest(self):
        committed = json.loads(COMMITTED_MANIFEST.read_text())
        design = parse_verilog(ROUTED_V)
        blocks, header, templates = extract_cell_blocks(
            REAL_LIB, set(design.cell_histogram()))
        cells = {n: CellModel(n, g, templates) for n, g in blocks.items()}
        model = G.build_gate_model(
            design, cells,
            supply_v=committed["reductions"]["supply_v"],
            slew_ns=committed["reductions"]["slew_ns"],
            port_load_pf=committed["reductions"]["port_load_pf"],
            liberty_path=REAL_LIB,
            liberty_sha256=G.sha256_file(REAL_LIB),
            threshold_pct=committed["reductions"]["liberty_threshold_pct"])
        # The recorded installation directory is host-specific. Check the live
        # path and compare the library filename, content hash and all model data.
        self.assertEqual(model.manifest["liberty_deck"], str(REAL_LIB))
        self.assertEqual(REAL_LIB.name, Path(committed["liberty_deck"]).name)
        # since #823 the live manifest also records the raw pins' own card,
        # and since #843 the band's two edges are the threshold: that is the
        # whole of the difference from the measured one until #862, which
        # emits one delay per primitive (GL.ONE_DELAY_RULE): the realisation
        # string, the three reduction texts that say so, and the per-deck
        # cost of the rule are the whole of the difference since
        live = json.loads(json.dumps(model.manifest))
        raw_pins = live["boundary"].pop("raw_pins")
        self.assertEqual(raw_pins, ["raw_bit", "raw_valid"])
        expected = json.loads(json.dumps(committed))
        expected["liberty_deck"] = str(REAL_LIB)
        thr = committed["reductions"]["supply_v"] * committed["reductions"]["liberty_threshold_pct"] / 100
        expected["reductions"]["adc_bridge_in_low_v"] = expected["reductions"]["adc_bridge_in_high_v"] = thr
        expected["realisation"] += "; one delay per primitive since #862"
        r = expected["reductions"]
        r["nldm_reduction"] += (" -- the Liberty rise/fall pair, which the emitter then "
                                "replaces by one delay (cell_delay)")
        r["cell_delay"] = GL.ONE_DELAY_RULE
        r["dff"] = r["dff"].replace("one scalar rise/fall pair per flop",
                                    "one delay per flop (the Liberty pair's maximum, "
                                    "see cell_delay)")
        cost = live["reductions"]["asymmetric_liberty_pairs"]
        self.assertEqual(sorted(cost), ["cell_types", "instances", "max_difference_s"])
        self.assertTrue(0 < cost["instances"] <= 1808 + 456, cost)
        self.assertTrue(0 < cost["max_difference_s"] < 1e-9, cost)
        r["asymmetric_liberty_pairs"] = cost
        self.assertEqual(live, expected,
                         "the committed manifest is not what the generator now emits")


@unittest.skipUnless(REAL_LIB is not None,
                     "needs the pinned sky130A PDK install (klt pdk find)")
class TestOneDelayPerPrimitiveOnTheRealDeck(unittest.TestCase):
    """The same invariant on the routed netlist at the deck the fault was
    seen at (ff_n40C_1v95, the Liberty deck of ff / -40 C / 1.98 V)."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(BLOCK))
        pvt = load_module("pvt_deck_map", BLOCK / "pvt_deck_map.py")
        import program as P  # noqa: E402
        cls.design = parse_verilog(ROUTED_V)
        row = pvt.deck_row("ff", -40.0, 1.98)
        path = REAL_LIB.parent / row["liberty_deck"]
        cells, pct = load_liberty_cells(path, set(cls.design.cell_histogram()),
                                        P.EXPECTED_THRESHOLD_PCT)
        cls.model = GL.build_gate_model(
            cls.design, cells, supply_v=1.98, slew_ns=GL.DEFAULT_SLEW_NS,
            port_load_pf=GL.DEFAULT_PORT_LOAD_PF, liberty_path=path,
            liberty_sha256=row["liberty_sha256"], threshold_pct=pct)

    def test_every_primitive_has_one_delay_including_the_gate_that_lost_one(self):
        body = self.model.body
        cards = {}
        for i, ln in enumerate(body):
            m = re.match(r"^\.model (m\S+) (d_genlut|d_dff)\(", ln)
            if m:
                card = ln
                for cont in body[i + 1:]:
                    if not cont.startswith("+"):
                        break
                    card += " " + cont[1:].strip()
                cards[m.group(1)] = card
        self.assertEqual(len(cards), 1808 + 456)
        asymmetric = [n for n, c in cards.items() if primitive_delays(c)[0] != primitive_delays(c)[1]]
        self.assertEqual(asymmetric, [])
        # the a21oi of raw_count[1]'s carry (records/20261130-223000): the
        # Liberty pair at its load is 113.0 ps rise / 44.0 ps fall (rounded
        # there to 0.1 ps); emitted, one delay, the rise -- never below
        # either direction of the pair
        rise, fall = primitive_delays(cards["m_2344_"])
        self.assertEqual(rise, fall)
        self.assertAlmostEqual(rise * 1e12, 113.0, delta=0.1)
        cost = self.model.manifest["reductions"]["asymmetric_liberty_pairs"]
        self.assertGreater(cost["instances"], 0, "the real deck has asymmetric pairs")
        self.assertGreater(cost["max_difference_s"], 0.0)


# --------------------------------------------------------------------------
# 8. --point: the deck comes from the matrix mapping (issue #595)
# --------------------------------------------------------------------------

PVT = load_module("pvt_deck_map", BLOCK / "pvt_deck_map.py")


class TestPointFlag(unittest.TestCase):
    """``--point PROC:TEMP:VDD`` resolves its deck from ``pvt_deck_map.py``
    and fails closed everywhere else. These paths are klt-free: the
    malformed and unmapped refusals fire before any PDK resolution."""

    def test_parse_point(self):
        self.assertEqual(G.parse_point("ss:-40:1.62"), ("ss", -40.0, 1.62))
        self.assertEqual(G.parse_point("tt:27:1.8"), ("tt", 27.0, 1.8))
        # malformed -> ValueError; well-formed but unmapped -> DeckMapError
        # (a ValueError subclass) from pvt_deck_map.parse_point
        for bad in ("ss:-40", "ls:-40:1.62", "ss:-40C:1.62", "", "ss:40:1"):
            with self.assertRaises((GateModelError, ValueError), msg=bad):
                G.parse_point(bad)

    def test_unmapped_point_exits_non_zero_and_writes_nothing(self):
        with tempfile.TemporaryDirectory(prefix="gm-point-") as tmp:
            out = Path(tmp) / "out"
            with self.assertRaises(GateModelError) as cm:
                G.main([str(out), "--point", "tt:-40:1.65", "--cycles", "4"])
            self.assertIn("no Liberty deck mapping", str(cm.exception))
            self.assertFalse(out.exists(), "an unmapped point wrote output")

    def test_point_refuses_explicit_corner_knobs(self):
        for extra in (["--supply-v", "1.62"], ["--supply-v=1.62"],
                      ["--temp-c", "-40"], ["--corner", "ss_n40C_1v60"],
                      ["--liberty", "/dev/null"]):
            with tempfile.TemporaryDirectory(prefix="gm-point-") as tmp:
                with self.assertRaises(SystemExit, msg=extra):
                    G.main([str(Path(tmp) / "out"), "--point", "ss:-40:1.62",
                            "--cycles", "4", *extra])


@unittest.skipUnless(REAL_LIB is not None,
                     "needs the pinned sky130A PDK install (klt pdk find)")
class TestPvtDeckRowsAgainstPdk(unittest.TestCase):
    """Every row of the committed matrix-to-deck mapping names the deck file
    on disk and pins its sha256 (issue #595 AC: "rows carry sha256 that
    matches the file on disk")."""

    def test_all_12_rows_hash_match_disk(self):
        for key in PVT.matrix_points():
            row = PVT.DECK_TABLE[key]
            deck = G.resolve_liberty(None, row["liberty_corner"])
            self.assertEqual(
                G.sha256_file(deck), row["liberty_sha256"],
                f"{key}: {deck} does not match the pinned hash -- a PDK "
                "bump must re-derive pvt_deck_map.py, not be ignored")

    def test_point_run_carries_the_mapping_in_plan_and_request(self):
        with tempfile.TemporaryDirectory(prefix="gm-point-run-") as tmp:
            out = Path(tmp) / "ss-m40-1v62"
            rc = G.main([str(out), "--point", "ss:-40:1.62", "--cycles", "4"])
            self.assertEqual(rc, 0)
            plan = json.loads((out / "plan.json").read_text())
            request = json.loads((out / "request.json").read_text())
            # the point drives the request's process corner and temperature
            self.assertEqual(request["corners"]["process"], ["ss"])
            self.assertEqual(request["corners"]["temperature_c"], [-40.0])
            # the plan carries the boundary-load option and the mapping row
            self.assertEqual(plan["boundary_load_option"]["option"], 2)
            pvt = plan["pvt_point"]
            self.assertEqual((pvt["process"], pvt["temperature_c"],
                              pvt["supply_v"]), ("ss", -40.0, 1.62))
            want = PVT.deck_row("ss", -40.0, 1.62)
            self.assertEqual(pvt["liberty_sha256"], want["liberty_sha256"])
            self.assertEqual(pvt["liberty_deck"].endswith(want["liberty_deck"]), True)
            self.assertEqual(pvt["delay_direction"], want["delay_direction"])
            # the deck the netlist was actually reduced from is the mapped one
            self.assertEqual(plan["liberty_sha256"], want["liberty_sha256"])


# --------------------------------------------------------------------------
# 9. the shared emitter and the coupled oracle (issue #815)
# --------------------------------------------------------------------------


class TestSharedEmitter(unittest.TestCase):
    """``make-requests.py --set grid`` builds one gate model per matrix point
    by IMPORTING the emitter (#815), so the emitter lives in
    ``gate_model_lib.py`` and the CLI re-exports the very same objects."""

    def test_the_cli_re_exports_the_library_emitter(self):
        for name in ("build_gate_model", "load_liberty_cells", "GateModel", "wrap_card", "_eng",
                     "WRAP_COLS", "DEFAULT_SLEW_NS", "DEFAULT_PORT_LOAD_PF", "MIN_DELAY_S",
                     "parse_verilog", "GateModelError"):
            self.assertIs(getattr(G, name), getattr(GL, name), name)
        # defined once, in the library: no second copy to drift
        self.assertNotRegex(GENERATOR.read_text(), r"^def (build_gate_model|wrap_card|_eng|_ff_pin)\(")
        self.assertNotRegex(GENERATOR.read_text(), r"^class GateModel\b")

    def test_the_emitter_reads_the_boundary_from_program(self):
        self.assertIs(GL.P, G.P)
        self.assertIs(GL.ROUTED_V, G.P.ROUTED_V)
        self.assertIs(G.RAW_BIT_PATTERN, G.P.RAW_BIT_PATTERN)  # #826

    def test_the_comparator_shares_the_coupled_oracle_with_the_reducer(self):
        self.assertIs(CMP.sampler_valid, CMP.P.sampler_valid)
        self.assertIs(CMP.P.coupled_capture_decode, GL.P.coupled_capture_decode)
        self.assertEqual(CMP.P.SAMPLER_VALID_REFERENCE,
                         "sampler: raw_valid high one clk edge after rst_n releases and staying high "
                         "(design/README.md 'Pins that leave the block'; design/sampler_core.spice xsv)")
        # defined once, in program.py
        self.assertNotRegex((BLOCK / "analysis" / "compare-gate-model.py").read_text(),
                            r"^def sampler_valid\(")


class TestLoadLibertyCells(unittest.TestCase):
    """The one deck-to-cells loader both the CLI and the grid use (#815):
    the refusals the CLI always raised, now in the library."""

    SYNTH_CELLS = {"sky130_fd_sc_hd__a21oi_1", "sky130_fd_sc_hd__inv_1", "sky130_fd_sc_hd__and2_1",
                   "sky130_fd_sc_hd__dfrtp_1", "sky130_fd_sc_hd__bad_1", "sky130_fd_sc_hd__diode_2"}

    def load(self, lib_text: str, wanted: set[str], expected: float = 50.0):
        with tempfile.TemporaryDirectory(prefix="gm-load-") as tmp:
            lib = Path(tmp) / "synth.lib"
            lib.write_text(lib_text)
            return load_liberty_cells(lib, wanted, expected)

    def test_a_good_deck_loads_with_its_threshold(self):
        cells, threshold_pct = self.load(SYNTH_LIB, self.SYNTH_CELLS)
        self.assertEqual(threshold_pct, 50.0)
        self.assertEqual(set(cells), self.SYNTH_CELLS)
        self.assertTrue(cells["sky130_fd_sc_hd__dfrtp_1"].is_sequential())
        self.assertFalse(cells["sky130_fd_sc_hd__inv_1"].is_sequential())
        # only the wanted cells are materialised
        cells, _ = self.load(SYNTH_LIB, {"sky130_fd_sc_hd__inv_1"})
        self.assertEqual(set(cells), {"sky130_fd_sc_hd__inv_1"})

    def test_a_cell_the_deck_lacks_refuses(self):
        with self.assertRaisesRegex(GateModelError, "has no cell block for.*refusing to write"):
            self.load(SYNTH_LIB, {"sky130_fd_sc_hd__inv_1", "sky130_fd_sc_hd__nosuch_9"})

    def test_a_deck_without_thresholds_refuses(self):
        with self.assertRaisesRegex(GateModelError, "no input_threshold_pct_rise/_fall"):
            self.load(SYNTH_LIB.replace("input_threshold_pct_fall", "x_fall"), self.SYNTH_CELLS)

    def test_asymmetric_thresholds_refuse(self):
        with self.assertRaisesRegex(GateModelError, "asymmetric input thresholds 50.000000000/45.000000000"):
            self.load(SYNTH_LIB.replace("input_threshold_pct_fall : 50.000000000",
                                        "input_threshold_pct_fall : 45.000000000"), self.SYNTH_CELLS)

    def test_a_threshold_other_than_the_derived_one_refuses(self):
        inv_only = liberty(comb_cell("sky130_fd_sc_hd__inv_1", ["A"], "Y", "(!A)"),
                           threshold="40.000000000")
        with self.assertRaisesRegex(GateModelError, "input_threshold_pct is 40.0, not 50.0"):
            self.load(inv_only, {"sky130_fd_sc_hd__inv_1"})
        # the bridge threshold is derived FOR a threshold; a caller that
        # derived it for another one says so, and the deck loads
        cells, thr = self.load(inv_only, {"sky130_fd_sc_hd__inv_1"}, expected=40.0)
        self.assertEqual((thr, set(cells)), (40.0, {"sky130_fd_sc_hd__inv_1"}))


class TestCoupledCaptureDecode(unittest.TestCase):
    """``program.coupled_capture_decode``: the one decode of a coupled deck's
    every-cycle sampler captures, against the point's own rail."""

    @classmethod
    def setUpClass(cls):
        cls.cycles = CMP.P.build_program()[0]
        cls.n = len(cls.cycles)

    def capture(self, hi: float = 1.8, **override) -> dict:
        measured = {f"raw_valid_k{k}": hi for k in range(self.n)}
        measured.update({f"raw_bit_k{k}": hi * (k % 2) for k in range(self.n)})
        measured.update(override)
        return measured

    def test_a_clean_capture_is_one_strobe_and_one_bit_per_cycle(self):
        cap = CMP.P.coupled_capture_decode(self.capture(), 1.8, self.cycles)
        self.assertEqual(cap["strobes"], CMP.P.sampler_valid(self.cycles))
        self.assertEqual(cap["strobes"], [1] * self.n)
        self.assertEqual(cap["bits"], [k % 2 for k in range(self.n)])
        self.assertEqual(cap["strobe_cycles"], list(range(self.n)))
        self.assertEqual((cap["valid_mismatches"], cap["undecodable"]), ([], []))

    def test_an_undecodable_strobe_leaves_its_cycle_out(self):
        cap = CMP.P.coupled_capture_decode(self.capture(**{"raw_valid_k3": 0.9}), 1.8, self.cycles)
        self.assertEqual(len(cap["strobes"]), self.n - 1)
        self.assertNotIn(3, cap["strobe_cycles"])
        self.assertEqual([u["measurement"] for u in cap["undecodable"]], ["raw_valid_k3"])
        # no longer aligned with the cycles: the caller must not replay it
        self.assertNotEqual(len(cap["strobes"]), self.n)

    def test_a_deasserted_strobe_is_a_mismatch_and_consumes_no_bit(self):
        cap = CMP.P.coupled_capture_decode(self.capture(**{"raw_valid_k36": 0.0}), 1.8, self.cycles)
        self.assertEqual(cap["valid_mismatches"], [36])
        self.assertEqual((len(cap["strobes"]), len(cap["bits"])), (self.n, self.n - 1))
        self.assertEqual(cap["undecodable"], [])

    def test_an_undecodable_bit_is_named(self):
        cap = CMP.P.coupled_capture_decode(self.capture(**{"raw_bit_k4": 0.9}), 1.8, self.cycles)
        self.assertEqual(cap["undecodable"], [{"measurement": "raw_bit_k4", "value": 0.9}])
        self.assertEqual(len(cap["bits"]), self.n - 1)

    def test_an_absent_capture_is_undecodable_not_zero(self):
        cap = CMP.P.coupled_capture_decode(self.capture(**{"raw_bit_k4": None}), 1.8, self.cycles)
        self.assertEqual(cap["undecodable"], [{"measurement": "raw_bit_k4", "value": None}])
        cap = CMP.P.coupled_capture_decode({}, 1.8, self.cycles)
        self.assertEqual((cap["strobes"], cap["bits"]), ([], []))
        self.assertEqual([u["measurement"] for u in cap["undecodable"]],
                         [f"raw_valid_k{k}" for k in range(self.n)])

    def test_decode_is_against_the_supply(self):
        cap = CMP.P.coupled_capture_decode(self.capture(hi=1.62), 1.62, self.cycles)
        self.assertEqual((cap["strobes"], cap["undecodable"]), ([1] * self.n, []))
        cap = CMP.P.coupled_capture_decode(self.capture(hi=1.62), 1.98, self.cycles)
        self.assertEqual(cap["strobes"], [])   # 1.62 V is not a rail of a 1.98 V point
        self.assertEqual(len(cap["undecodable"]), self.n)


class TestCoupledMatrixMeasurements(unittest.TestCase):
    """``program.coupled_matrix_measurements``: the coupled set plus what O5a
    and O6 read, the shared cards byte-identical (#815)."""

    RAIL_CARDS = ({f"i_{r}_w{w}" for r in CMP.P.RAILS for w in (1, 2)}
                  | {f"q_{r}_w2" for r in CMP.P.RAILS} | {"i_vss_w2"})

    @classmethod
    def setUpClass(cls):
        cls.cycles = CMP.P.build_program()[0]

    def cards(self, entries) -> dict:
        by_name = {e["name"]: e["spice"] for e in entries}
        self.assertEqual(len(by_name), len(entries))   # no repeated name
        return by_name

    def test_matrix_is_the_coupled_set_plus_rails_and_tap(self):
        coupled = self.cards(CMP.P.coupled_measurements(self.cycles)[0])
        for supply in (1.62, 1.8, 1.98):
            entries, save = CMP.P.coupled_matrix_measurements(self.cycles, supply)
            matrix = self.cards(entries)
            self.assertEqual(set(matrix) - set(coupled), self.RAIL_CARDS | {"t_out_valid_first"}, supply)
            # the shared cards are byte-identical: the nominal rate deck's
            # measurement set is untouched
            for name, spice in coupled.items():
                self.assertEqual(matrix[name], spice, (supply, name))
            for net in ("vddr1", "vddr2", "vddr3", "vddr4"):
                self.assertIn(net, save)
            for src in ("Vvdd", "Vvss", "Vvddr1", "Vvddr2", "Vvddr3", "Vvddr4"):
                self.assertIn(f"i({src})", save)

    def test_rail_cards_are_the_flat_decks_cards(self):
        flat = self.cards(CMP.P.whole_block_measurement_cards(self.cycles)[0])
        matrix = self.cards(CMP.P.coupled_matrix_measurements(self.cycles, 1.8)[0])
        # what the matrix set shares with the flat deck beyond the coupled set
        shared = (set(flat) & set(matrix)) - set(self.cards(CMP.P.coupled_measurements(self.cycles)[0]))
        self.assertEqual(shared, self.RAIL_CARDS | {"t_out_valid_first"})
        for name in self.RAIL_CARDS:
            self.assertEqual(matrix[name], flat[name], name)
        # the flat deck keeps its own, fixed-level throughput tap
        self.assertEqual(flat["t_out_valid_first"],
                         ".meas tran t_out_valid_first WHEN v(out_valid)=1.4 RISE=1")
        self.assertNotEqual(matrix["t_out_valid_first"], flat["t_out_valid_first"])

    def test_out_valid_crossing_is_inside_the_dac_swing_at_every_supply(self):
        for supply in (1.62, 1.8, 1.98):
            matrix = self.cards(CMP.P.coupled_matrix_measurements(self.cycles, supply)[0])
            card = matrix["t_out_valid_first"]
            level = float(card.split("v(out_valid)=")[1].split()[0])
            self.assertEqual(card, f".meas tran t_out_valid_first WHEN v(out_valid)={level:g} RISE=1")
            # strictly between dac_bridge's out_undef (supply/2, where an X
            # sits) and out_high (supply): an X never counts, a 1 always crosses
            self.assertGreater(level, supply / 2)
            self.assertLess(level, supply)
            self.assertAlmostEqual(level, CMP.P.OUT_VALID_CROSS_FRAC * supply, places=9)


if __name__ == "__main__":
    unittest.main(verbosity=2)
