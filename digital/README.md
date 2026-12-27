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
| 0x1 | 0x04 | `STATUS` | RO | `[0]` STARTUP_DONE, `[1]` GATED, `[2]` RAW_TAP_VALID, `[3]` RAW_FIFO_VALID, `[4]` COND_FIFO_VALID, `[5]` ALARM, `[11:8]` raw FIFO level (0..2), `[15:12]` conditioned FIFO level (0..2), `[16]` RAW_OVF, `[17]` COND_OVF |
| 0x2 | 0x08 | `RAW_DATA` | RO, pops | 32 raw bits, LSB-first. **Never gated** |
| 0x3 | 0x0C | `DATA` | RO, pops | one conditioned word; reads 0 and does not pop while gated |
| 0x4 | 0x10 | `ALARM` | RW1C | `[0]` RCT, `[1]` APT, `[2]` STARTUP |
| 0x5 | 0x14 | `HT_RCT_CUTOFF` | RO | `C_RCT` as built (81) |
| 0x6 | 0x18 | `HT_APT_CUTOFF` | RO | `C_APT` as built (824) |
| 0x7 | 0x1C | `HT_APT_WINDOW` | RO | `W` as built (1024) |
| 0x8 | 0x20 | `HT_STARTUP` | RO | start-up test length as built (1024) |
| 0x9 | 0x24 | `HT_COND_BLOCK` | RO | raw bits per conditioned word (256) |
| 0xA | 0x28 | `ID` | RO | `0x54524E47` ("TRNG") |

The four `HT_*` registers exist because the cutoffs are **provisional**: they
are a formula evaluation at an assumed `H`, and no sky130 raw bitstream has
been simulated yet (issue #21). Exposing them read-only means software can
check what the silicon was actually built with instead of trusting a
document.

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
| FIFO depth | 2 words per path | operator selection (#610), DR-0004 §4.4; raw fills in 1.28 ms, conditioned in 10.24 ms at 50 kbit/s |

At 50,000 valid raw bits/s, each FIFO buffers two word periods. Starting
empty at a word boundary, pop `RAW_DATA` **before 1.92 ms** and sustain at
least one pop per 0.64 ms. For `DATA` after startup, pop **before 15.36 ms**
and sustain one pop per 5.12 ms. A third arrival sees the full FIFO even
when a pop occurs on that edge. These deadlines assume register reads.

A stream transfer accepts the selected head word when `out_valid` and
`out_ready` are both high before the rising edge; a word the edge enqueues
is visible from the next cycle on. A register read that pops the selected
FIFO (`RAW_DATA` in raw mode, a successful `DATA` read in conditioned mode)
owns that word: `out_valid` is low on that edge, the bus returns the word,
and the stream's next transfer is the following word, exactly once. The
other FIFO stays independently readable. On the edge that trips a health
test (RCT or APT) the conditioned stream shows no valid, with or without a
`DATA` read (#1002): the trip flushes the conditioned FIFO first, the read
returns zero and pops nothing, and a ready receiver counts no word. The
raw stream is never gated and still transfers on that edge. `out_valid` is
therefore combinational in the register-read strobe and address and in the
raw tap.
See [DR-0004 §4.5](../spec/decision-records/DR-0004-sky130-digital-section-architecture.md#45-consumer-ownership-of-each-fifo).
Measured on the RTL with READY held high from reset, the receiver takes all
three words in order on each path and every register-pop collision delivers
each word once ([receiver record](../sim/digital-rtl-equivalence/records/20261227-203813-d12917b5.md)).
The #1002 trip suppresses conditioned transfers even when software writes
the corresponding ALARM bit on that edge (#1003). The newly raised flags
survive the clear, while other selected flags clear. The raw stream still
transfers. The committed route predates these repairs, so the interface row
stays unmet until the route is repeated.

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
(`clock_period_ns: 20000`). With #1002 and #1003 together the 50 kHz
mapping has 1,753 cells. The [standby replay](../sim/ro-array-idle-leakage/records/20261227-204027-bad53a4d.md)
estimates 85.96 µW at the worst corner including the 125 °C extrapolation.
The archived synthesis and gate co-simulation results below predate #1002.

With the #1003 ALARM fix alone both map to 1721 instances
(16330.66 µm² unconstrained, 16218.05 µm² at 50 kHz).
[Synthesis and gate co-simulation record](../sim/digital-synthesis/records/20261227-185420-695dbd54.md).
The #909 stream-pop repair mapped to 1774 instances (16279.36 µm² / 16178.02 µm²).
That earlier #1003 mapping gives a worst-corner standby estimate of 85.90 µW with
the digital leakage extrapolated to 125 °C.
[Standby record](../sim/ro-array-idle-leakage/records/20261227-195433-20240afe.md).
The pre-#909 two-word mapping was 1748
instances, 16264.35 / 16179.27 µm², and the pre-#701 four-word design
mapped to 2320 instances, 22203.80 µm² / 22099.95 µm² (record
`20260910-001436-a4c3194`); both are kept as append-only history. `klt equiv` (`"yosys-sequential"` engine --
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

**Reproducing the two-word mapping.** Use open_pdks
`f6eeac7dad085ffcc829ccfd721f7b4ce39edcf7` (the project pin is
`c6d73a35`, `sim/pdk.json`; the re-pin is tracked by #314/#315), Yosys
0.67+post and Icarus 13.0. Set `PDK_ROOT` to the directory that contains
this build of `sky130A`. The #1003 record used klayout-tools 0.9.2.dev111+g978f7464fae1.
The [#909 record](../sim/digital-synthesis/records/20261225-184200-96e1db4f.md) used
klayout-tools 0.10.12.dev16. Versions 0.10.12.dev16 and 0.4.0 mapped the
pre-#909 RTL to identical cell counts and areas with the same Yosys and
Liberty deck. [Earlier replay and reproduction commands](../sim/digital-synthesis/records/20261203-170822-4eb71307.md).

```bash
# either request document, run standalone --
PDK=sky130A klt synthesize digital/flow/unconstrained/synthesize-trng-digital.json --format json
PDK=sky130A klt synthesize digital/flow/constrained-50khz/synthesize-trng-digital-50khz.json --format json

# Both configurations, sequential equivalence and gate co-simulation:
python3 sim/digital-synthesis/harness/synthesize-and-verify.py
```

## Place and route (issues #166, #702)

Two designs of the section are named targets of the one physical chain
(`sim/bin/digital_targets.py`): `depth2`, the production two-word FIFO
design, and `fourword`, the pre-#701 design. Each has its own request,
tool pins and committed macro directory; every harness
(`sim/digital-pnr/`, `sim/digital-functional-verification/`,
`sim/digital-sdf-timed-verification/`) takes `--target` and defaults to
`depth2`. What follows describes `fourword`, the original route.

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

What it establishes (see the record for numbers): the section routes with 0
route-DRC and 0 antenna violations; `klt drc --deck sky130` is clean on the
routed GDS; cell-level LVS matches the as-built netlist; `klt sta` on the
routed DEF plus extracted SPEF meets setup and hold at all 16 shipped
`sky130_fd_sc_hd` Liberty corners at 20000 ns; the routed netlist
reproduces the four-word normative model over the existing directed program
(gate co-sim; the committed route is the pre-#701 four-word design and does
**not** match the two-word model, 1,108 of 4,239 cycles differ); and four negative controls (LVS pin swap, LVS deleted instance, a
1 ns clock, an xor-to-and mutant in co-sim) are detected.

**The production two-word macro (`--target depth2`, issue #702).**
`digital/flow/place-and-route/depth2/` holds the request (the same flow
plus `max_transition_ns: 0.531`, the electrical repair of #236) and the
pins of the two-word route: klt 0.8.0, the netlist digest of the December
synthesis record (`sim/digital-synthesis/records/20261203-175028-5587b2ac.json`)
and the RTL digest it proves. The netlist itself is artifact-stored
(`manifests/artifacts/digital-synthesis-20261123-212218-18490379.manifest.json`)
and is restored with `klt artifact get --all -o <repo> <that manifest>`,
never committed. The macro and its klt reports are committed under
`layout/trng_digital_depth2/`; the record is
`sim/digital-pnr/records/20261224-050637-ab12ca58.json`: DRC clean, cell-level LVS match
with every supply rail one net, 16-corner post-route STA with 0 setup and
0 hold violations, the final-route Liberty max-slew / max-capacitance audit
clean at all 16 corners, the routed netlist bit-exact against the
two-word model over the 4,239-cycle directed program, and the four
negative controls detected. The same netlist then passes the native
`klt functional-verification` suite functionally
(`sim/digital-functional-verification/records/20261224-050913-a73c991c`) and with the
post-route SDF back-annotated (`sim/digital-sdf-timed-verification/records/20261224-051210-eaaa7e59`).
Layout detail: `layout/README.md`, "`layout/trng_digital_depth2/`".

That route is of the **pre-#909** RTL (`eb37fb2d…`). Replayed against the
current program, the routed netlist differs from the model on 123 of 12,025 cycles
([route replay](../sim/digital-functional-verification/records/20261227-203806-59edc075.md)).
The route, its STA, SDF and whole-block evidence therefore describe the
earlier design until the depth-2 route is repeated on the repaired RTL.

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
- **Any entropy estimate.** The health tests and the conditioner are logic;
  the min-entropy they are parameterised by comes from the analog source and
  has not been simulated for sky130 (issue #21).
