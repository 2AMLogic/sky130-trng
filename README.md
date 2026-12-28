# sky130-trng

A true random number generator on
[SkyWater sky130](https://github.com/google/skywater-pdk), a 130 nm CMOS
open PDK — designed by AI agents driving
[klayout-tools](https://github.com/2AMLogic/klayout-tools) and the
open-source xschem + ngspice flow.

**The two-word FIFO design has passed RTL and mapped-netlist equivalence checks,
and its digital macro is routed and physically verified**
([`layout/trng_digital_depth2/`](layout/README.md),
[#702](https://github.com/2AMLogic/sky130-trng/issues/702)): DRC-clean on the
curated deck, cell-level LVS-matched, 16-corner post-route STA and the
final-route electrical audit clean, with functional and SDF-annotated replay of
the routed netlist. Composed with the analog macro as the two-word whole block
([`layout/trng_whole_depth2/`](layout/trng_whole_depth2/README.md),
[#703](https://github.com/2AMLogic/sky130-trng/issues/703)), it passes the same
whole-block DRC, mixed-level LVS and fault controls on the coverage stated
below, and draws 0.103 mm² against the < 0.05 mm² area target (unmet).
The analog chain has transistor-level PVT and post-layout evidence, and the
earlier four-word digital macro was placed, routed and composed with it in
[`layout/trng_whole/`](layout/trng_whole/). That layout passed whole-block DRC and
mixed-level LVS within their stated coverage, with isolated fault
controls ([`layout/trng_whole/verify/`](layout/trng_whole/verify/README.md),
issue #173; curated-deck project verification, not foundry sign-off), and the
analog cells were regenerated clean on the current deck (#181). That coverage
is the curated sky130 DRC deck (clean, 0 violations; some deck rules skipped, no
antenna/density/seal-ring/latch-up) and an LVS at a declared mixed-level
boundary (analog at transistor level, digital at standard-cell level with
cell internals not compared); see the
[verification coverage and limitations](layout/trng_whole/verify/README.md).
Whole-block post-layout characterization (PVT, dynamic power and IR drop)
remains open in #174. The four-word layout measured 0.126 mm² against the
< 0.05 mm² area target (unmet; the raw-rate target is likewise unmet at the
50 kbps operating point). Entropy claims remain provisional until silicon: the
health-test cutoffs have been replayed over simulated raw streams from a
behavioural model ([record](sim/digital-health-test-parameters/records/20261008-150251-cd45d91.md)),
which is not a measurement. Spec and decision-record ratification is an
operator decision. DR-0017, DR-0018, and DR-0021 are Accepted. DR-0021 keeps the
< 500 µW active-power target and records the decision to investigate a sampler
redesign.

**Built agent-native.** Every specification, decision record, testbench, and
line of documentation here is produced by AI agents working from a ratified
spec and an append-only evidence trail — not human-authored work that agents
merely assisted with. Verification is the product: every claim traces to a
recorded result under PVT corners, and for a TRNG that extends to entropy
evidence — statistical test batteries on simulated bitstreams, provisional
until silicon. Where the agents hit friction with the open-source tooling —
most often [klayout-tools](https://github.com/2AMLogic/klayout-tools) — that
friction is filed as a public issue against the tool itself, so the fix
benefits everyone using sky130, not just this repo.

## Why this block, on this PDK

This is a port, and that is the whole experimental design. The fleet's
[gf180-trng](https://github.com/2AMLogic/gf180-trng) is a proven design: a
ratified spec, twenty-plus decision records, a working entropy-source
architecture (an XOR-combined free-running ring-oscillator array with
continuous health tests), and hundreds of append-only evidence records. This
repo carries that design to a second CMOS process. If the design is the one
we understand best, then anything that breaks here is the PDK, the deck, or
the tools — not the circuit. **The PDK is the variable, not the design.**

One thing is expected *not* to carry over cleanly, and it is the interesting
part: sky130's device leakage and noise corners differ from gf180mcu's, so
the entropy source's bias points and the health-monitor thresholds must be
re-derived for this process rather than copied. A TRNG's entire claim rests
on the physical noise behavior of its devices, which makes it an unusually
honest probe of how much of a "proven design" is actually portable.

## Target specification (DRAFT — engineering to ratify)

The draft deliberately mirrors gf180-trng's
[ratified spec](https://github.com/2AMLogic/gf180-trng) — same block, second
PDK. Where sky130's devices make a target inappropriate rather than merely
harder, change it and record why.

| Parameter | Target | Stretch |
|---|---|---|
| Entropy source | N-way array of independent free-running ring oscillators, XOR-combined ahead of a single sampler; N re-sized from a jitter budget at the entropy-binding corner | metastability hybrid as a secondary tap |
| Raw rate | > 1 Mbps sustained at the raw tap, binding at the slowest-RO corner | > 4 Mbps |
| Raw min-entropy per bit | H₀ = 0.5 bit/sample as a design *target* at the entropy-binding corner — a sizing input, not a claim, until measured | — |
| Quality | designed-for-SP 800-90B (raw access + RCT/APT + entropy-source model); validation deferred to measured silicon | AIS-31 PTG.2 structure |
| Conditioning | non-vetted CRC-32 LFSR compression, K = 8 (256 raw bits in : one 32-bit word out) | vetted conditioner if the area budget allows |
| Health tests | continuous RCT + APT on the raw stream; cutoffs re-derived from sky130 noise/leakage corners, not copied from gf180 | — |
| Power | < 500 µW active; idle ≤ 200 µW worst-corner envelope, 125 °C digital term counted as a labelled extrapolation (simulation-derived, pre-layout; [DR-0018](spec/decision-records/DR-0018-idle-power-target.md)) | — |
| Area | < 0.05 mm² | — |
| Operating envelope | −40 … +125 °C; supply per sky130 device flavor (1.8 V core, 3.3 V I/O devices available) — confirm before ratification | — |
| Interface | streaming, mode-selectable raw / conditioned; raw access always available and never gated | — |

**Scope**: entropy source only — no DRBG, no seeding semantics. An
integrator that needs a DRBG supplies its own and treats this block as the
seed source.

Maturity ladder: spec ratified → schematic simulated across PVT → layout
DRC/LVS-clean → post-layout re-verification → shuttle seat → measured
silicon. **The current two-word design has reached digital synthesis.**
The four-word layout supplies the historical whole-block DRC and LVS evidence.
The specification and decision-record
status is documented in [`spec/`](spec/).

## Repo layout

```
spec/          ratified spec + decision records
design/        schematics / netlists (xschem) -- up to and including the raw tap
digital/       everything downstream of the raw tap: behavioural model + RTL
sim/           testbenches + PVT corner results (ngspice), plus behavioural records
layout/        GDS + DRC/LVS reports (klayout-tools driven), plus layout/pex/,
               the extracted post-layout netlist sim/ simulates
measurements/  silicon characterization (empty until tape-out; layout contract and
               plan: measurements/README.md, spec/silicon-characterization-plan.md)
```

## Reproducing the results

[`REPRODUCE.md`](REPRODUCE.md) is the cold-start index: for each result family
(design netlists, layout DRC/LVS, post-layout PVT campaigns, raw-bit/entropy
campaigns, digital flow) the command, tool versions and pinned PDK revision.
A CI check keeps it consistent with the tree.

## Tool friction

[`docs/friction-ledger.md`](docs/friction-ledger.md) indexes every
`2AMLogic/klayout-tools` issue this port cites (the canary's friction output):
the generic tool gap, where it bit, upstream state, and any workaround. A CI
check fails if the tree cites an issue the ledger lacks.

## Chipalooza

[`docs/chipalooza/challenge-4-proposal.md`](docs/chipalooza/challenge-4-proposal.md)
tracks this block's status against Open Circuit Design's Chipalooza
Challenge #4 (Sky130) brief — I/O mapped to the slot budget, every spec row
re-derived from recorded evidence and marked met/unmet, and the remaining
whole-block characterization and specification gaps before it is
submission-ready.

## License

Apache License 2.0 — see [LICENSE](LICENSE).
