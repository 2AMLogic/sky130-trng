# digital

The digital section: health tests, conditioner, and the register/streaming
interface. Everything **downstream of the raw tap**.

`design/` stops at `raw_bit` on purpose — the analog/digital verification
boundary is drawn there, so everything in this directory is a behavioural
model plus RTL, and none of it is ever a SPICE subcircuit
(`spec/porting-plan.md` §1.1, gf180-trng DR-0009's cost argument: a
transistor-level run of a 256-sample conditioner block extrapolates to days,
a 10⁶-sample entropy dataset to decades).

Full statement of what is built here and why:
[`spec/decision-records/DR-0004-sky130-digital-section-architecture.md`](../spec/decision-records/DR-0004-sky130-digital-section-architecture.md)
(status **Proposed**).

## What is here

```
digital/
  model/          bit-exact, cycle-accurate Python behavioural model -- NORMATIVE
    params.py       alpha/W/K and the SP 800-90B cutoff formulas (and their evaluation)
    health.py       RCT, APT, start-up test, latch-and-gate policy
    conditioner.py  CRC-32 LFSR (K = 8), plus two independent references
    regmap.py       register map constants
    digital_top.py  the assembled section and its cycle contract
  rtl/
    trng_digital.v  synthesisable Verilog-2001 implementation of the model
  tb/
    tb_trng_digital.v  file-driven co-simulation testbench (carries no golden vectors)
```

**The model is normative and the RTL is an implementation of it.** If they
disagree, the RTL is wrong. `sim/digital-rtl-equivalence/` is the record that
they agree, cycle for cycle, over a directed program.

## Block diagram

```
raw_bit ─┬─► RCT  ─┐
         │  APT  ──┴─► health monitor ─► ALARM (sticky, W1C) ─► gate ─┐
         │                              start-up test (1024) ─────────┤
         │                                                            ▼
         ├─► raw packer (32b) ─► raw FIFO ──────────────► RAW_DATA  (never gated)
         │                                    │
         └─► CRC-32 LFSR (256b) ─► cond FIFO ─┴─► DATA           (gated)
                                                    │
                              OUT_MODE ─► mux ─► out_data/out_valid/out_ready
```

## Register map

Word-addressed; software byte offset is `4 × word`.

| Word | Byte | Name | Access | Contents |
|---|---|---|---|---|
| 0x0 | 0x00 | `CTRL` | RW | `[0]` EN, `[1]` OUT_MODE (0 = raw, 1 = conditioned), `[2]` SOFT_RST (self-clearing) |
| 0x1 | 0x04 | `STATUS` | RO | `[0]` STARTUP_DONE, `[1]` GATED, `[2]` RAW_TAP_VALID, `[3]` RAW_FIFO_VALID, `[4]` COND_FIFO_VALID, `[5]` ALARM, `[11:8]` raw FIFO level, `[15:12]` conditioned FIFO level, `[16]` RAW_OVF, `[17]` COND_OVF |
| 0x2 | 0x08 | `RAW_DATA` | RO, pops | 32 raw bits, LSB-first. **Never gated** |
| 0x3 | 0x0C | `DATA` | RO, pops | one non-vetted CRC-32 word (no full-entropy claim, DR-0004 §3.3); reads 0 and does not pop while gated |
| 0x4 | 0x10 | `ALARM` | RW1C | `[0]` RCT, `[1]` APT, `[2]` STARTUP |
| 0x5 | 0x14 | `HT_RCT_CUTOFF` | RO | `C_RCT` as built (81) |
| 0x6 | 0x18 | `HT_APT_CUTOFF` | RO | `C_APT` as built (824) |
| 0x7 | 0x1C | `HT_APT_WINDOW` | RO | `W` as built (1024) |
| 0x8 | 0x20 | `HT_STARTUP` | RO | start-up test length as built (1024) |
| 0x9 | 0x24 | `HT_COND_BLOCK` | RO | raw bits per conditioned word (256) |
| 0xA | 0x28 | `ID` | RO | `0x54524E47` ("TRNG") |

A stream transfer accepts the selected head when ready and valid are both
high before the rising edge. A register read that pops the selected FIFO
(`RAW_DATA` in raw mode, a successful `DATA` read in conditioned mode) owns
that word: `out_valid` is low on that edge, the bus returns the word, and the
stream's next transfer is the following word, exactly once. The other FIFO
stays independently readable. A `DATA` read does not claim the word on a
health-trip edge: the trip flushes the conditioned FIFO first, the read
returns zero and pops nothing, and a ready receiver counts the valid
pre-edge word even though the alarm is set on that edge. `out_valid` is combinational in the register-read
strobe and address and in the raw tap. See
[DR-0004 §4.5](../spec/decision-records/DR-0004-sky130-digital-section-architecture.md#45-consumer-ownership-of-each-fifo).

At 50,000 raw samples/s, the CRC produces at most 6,250 output bits/s
(32 bits per 256 samples). The entropy assessment applies to the raw tap.
The read-only `HT_*` registers expose the implemented health-test parameters.
The cutoffs assume 0.5 bit of min-entropy per raw sample and must be
recalculated if the floor changes under #221. [DR-0010 rows 2–6](../spec/decision-records/DR-0010-target-table-reconciliation.md)

## Parameters as built

| Parameter | Value | Status |
|---|---|---|
| `alpha` (false-alarm rate) | 2⁻⁴⁰ | re-derived at this repo's own 50 kbps raw rate — DR-0004 §2.2 |
| `W` (APT window) | 1024 | SP 800-90B §4.4.2, binary source |
| `H` (cutoffs evaluated at) | 0.5 bit/sample | README **design target**, not a measurement |
| `C_RCT` | 81 | formula evaluation at `H` = 0.5 — **provisional** |
| `C_APT` | 824 | formula evaluation at `H` = 0.5 — **provisional** |
| start-up test | 1024 samples (20.48 ms at 50 kHz) | SP 800-90B §4.3 |
| conditioner | CRC-32 LFSR, `K` = 8 (256 raw bits → one 32-bit word) | non-vetted; no full-entropy claim |
| FIFO depth | 4 words per path | area/latency trade, DR-0004 §4.4 |

**Every entropy-dependent number here is provisional and
simulation-derived.** Nothing in this directory has been measured on
silicon, and none of it is an SP 800-90B entropy assessment.

## Running it

```bash
# fast unit tests (stdlib only, no simulator, no PDK)
python3 sim/tests/test_digital_section.py

# the cutoff derivation, printed
python3 digital/model/params.py

# the evidence campaigns (add --emit-record to mint an append-only record)
python3 sim/digital-health-test-parameters/analysis/health-test-cutoffs.py
python3 sim/digital-conditioner-equivalence/harness/conditioner-equivalence.py
python3 sim/digital-section-behavioral/harness/digital-section-campaign.py
python3 sim/digital-rtl-equivalence/harness/rtl-cosim.py          # needs iverilog

# synthesis against sky130_fd_sc_hd, klt-equiv proof, gate-level cosim
python3 sim/digital-synthesis/harness/synthesize-and-verify.py --emit-record   # needs klt, iverilog
```

## Synthesis (issue #117)

`digital/flow/{unconstrained,constrained-50khz}/synthesize-trng-digital*.json`
are committed `klt synthesize` requests against `sky130_fd_sc_hd` at
`tt_025C_1v80`: one unconstrained (`clock_period_ns: null`, the reproducible
cell-count baseline), one at this block's own 50 kHz sample-clock period
(`clock_period_ns: 20000`). Both map to 2671 instances (24053.07 µm² /
23919.19 µm² respectively — record `20261204-043746-04e5087c`, the
off-pin #909 run described below); `klt equiv` (`"yosys-sequential"` engine --
this design has flip-flops, so the default combinational engine is a hard
scope error) proves both mapped netlists sequentially equivalent to the
source RTL, and the same directed stimulus program
`sim/digital-rtl-equivalence/` uses reproduces the normative behavioural
model's trace bit-for-bit through both mapped netlists. First `level: gate`
record in this repository: `sim/digital-synthesis/records/`. See that
record for cell count, area, ABC's pre-layout `critical_path_ps` estimate
(not signoff STA -- no placement, no wire RCs) and Liberty-summed leakage
for both configurations, and `sim/README.md`'s "`level: gate` records"
section for the convention.

To reproduce the corrected mapping, use the record’s klt
`0.10.1.dev112+g995164d46fa5`, yosys `0.67+post` and sky130A build below.
The project pins open_pdks `c6d73a35` in `sim/pdk.json`. The #909 run
used `f6eeac7d` (re-pin tracked by #314/#315). The earlier mapping used the project pin, klt 0.4.0 and
yosys 0.69+post. These runs do not isolate an RTL effect on area or leakage.
The [provenance note](../sim/digital-synthesis/records/20261204-043746-04e5087c/provenance.md) identifies both environments. Both synthesis records pin the same TT
Liberty deck
(`sha256:8e78e14442062dba34d414fca6490b2f6b96038d4510d1438ca44fee31487135`).

```bash
volare enable --pdk sky130 f6eeac7dad085ffcc829ccfd721f7b4ce39edcf7
klt pdk find --pdk sky130A --format json  # verify the resolved version is f6eeac7d…
# either request document, run standalone --
PDK=sky130A klt synthesize digital/flow/unconstrained/synthesize-trng-digital.json --format json
PDK=sky130A klt synthesize digital/flow/constrained-50khz/synthesize-trng-digital-50khz.json --format json

# -- or the full harness (both configs + klt equiv + gate-level cosim +
#    record mint) in one command:
python3 sim/digital-synthesis/harness/synthesize-and-verify.py --emit-record
```

## Place and route (issue #166)

`digital/flow/place-and-route/pnr-trng-digital-50khz.json` is a committed
`klt place-and-route` request (sky130hd, 40 % target utilisation, met3/met2
I/O, PDN/tap/filler from the `sky130hd` power preset, `clk` at 20000 ns,
input/output delay 4000 ns, no timing exceptions, seed 20260905) over the
klt-equiv-proven 50 kHz-constrained netlist from #117. Tool pins (klt,
OpenROAD image digest, KLayout, open_pdks, input hashes) are in
`digital/flow/place-and-route/tool-pins.json`; the harness refuses to run on
drift unless `--allow-tool-drift` (which marks the record).

```bash
# place + route + SPEF/SDF, DRC, LVS, 16-corner post-route STA, routed
# co-sim, negative controls, record mint -- one command (~30 min)
python3 sim/digital-pnr/harness/pnr-and-verify.py --emit-record
```

Since #250 the run also gates on `electrical_final_route` (Liberty max-slew /
max-capacitance on the extracted final route, 16 corners; see
`sim/digital-electrical-repair/README.md`). The committed unrepaired baseline
fails it by design, so a new `--emit-record` needs a separately reviewed
geometry repair first.

Committed outputs: `layout/trng_digital/` (routed GDS/DEF, as-built Verilog,
SPEF/SDF gzipped, abstract layout SPICE, klt JSON reports) and the
append-only record under `sim/digital-pnr/records/` (versions, input
hashes, area, per-corner timing, negative controls).

The October 3 P&R record reports zero route-DRC and antenna violations,
a clean `klt drc --deck sky130` check on the GDS, and a cell-level LVS
match to the as-built netlist. The routed DEF and extracted SPEF met setup
and hold at all 16 shipped `sky130_fd_sc_hd` Liberty corners at 20000 ns.
All four negative controls were detected (LVS pin swap, deleted instance,
1 ns clock and xor-to-and co-simulation mutant).

The committed `layout/trng_digital/trng_digital.routed.v` matched the
**pre-#909 model and directed program** at `fa76b17` on all 4,239 cycles
(seed 20260905). Against the register-ownership model and 9,595-cycle program, that
same routed netlist differs on 122 cycles (replayed through `sim/digital-synthesis/harness/gate_cosim.py`, Icarus 13.0). The current RTL and both synthesized
netlists passed the updated program. A routed implementation of the fix is pending.
[October P&R record](../sim/digital-pnr/records/20261003-212010-fa76b17.md) · [Corrected synthesis record](../sim/digital-synthesis/records/20261204-043746-04e5087c.md)

What it does **not** establish: the DRC deck is klt's curated `sky130` deck,
not the foundry deck, with no metal-fill/density coverage; LVS compares
cells as black boxes against a signal-pin-only Verilog reference (no
intra-cell devices; supply connectivity only by klt's own
`power_connectivity` check; filler/tap cells pruned, not matched); the SPEF
is first-order lumped RC at the `nom` interconnect corner; no
unconstrained-endpoint list is reported by klt; the in-flow max-slew/cap
check flags library-limit violations at four low-voltage ss corners (not
repaired, disclosed in the record); the co-sim is FUNCTIONAL/UNIT_DELAY, not
SDF timing simulation. Simulation-derived, provisional until silicon.
Analog/digital composition and whole-block sign-off remain on #18.

## Deliberately not here

- **Whole-block physical sign-off.** Place-and-route of this section
  alone is done (next section); analog/digital top-level composition, the
  1.8 V supply distribution across the whole block, IR drop, dynamic power,
  foundry-signoff DRC, coupling-aware signoff extraction and SDF-annotated
  simulation remain open on issue #18.
- **A host-clock domain crossing.** The register bus is in the 50 kHz sample
  clock domain. A real integration wants a CDC to a faster host bus; the
  synchroniser and FIFO handshake for that are not designed here.
- **A vetted conditioner.** The README's stretch row (a vetted conditioner
  if the area budget allows) is untouched — this is the non-vetted CRC-32
  the target-specification table names.
- **Raw entropy characterization.** DR-0010 row 3 summarizes the source
  simulations and the unresolved raw min-entropy floor under #221.
