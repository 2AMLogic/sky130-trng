---
dr: DR-0010-target-table-reconciliation
title: reconciling README.md's "Target specification (DRAFT)" table with the repository's own sky130 evidence — a single ratification packet for the operator
status: Proposed
date: 2026-10-10
deciders: unratified — Proposed by the Builder on #239; ratification is an operator action
supersedes: "n/a — this record supersedes nothing. It packages the digital-row deltas DR-0004 already proposes, records the operator's rejection of DR-0003's 50 kbps rate amendment (>1 Mbps retained, unmet), adds the area and power evidence that has landed since, and routes the rows that are not decidable yet to the issues that own them. It relaxes no spec value."
superseded_by: n/a
related: "#239 (this record), #18 (Chipalooza sign-off epic), #221 (min-entropy floor vs local mismatch), #174 (whole-block post-layout characterization), #201 (gated-off/idle leakage across PVT), #226 (closed; floorplan compaction), DR-0001, DR-0002, DR-0003, DR-0004, DR-0021, spec/porting-plan.md §5 question 3, docs/chipalooza/challenge-4-proposal.md §4 and sign-off scorecard"
---

# DR-0010: target-table reconciliation (rate, area, power, and every other README row)

## Status

- 2026-10-10: **Proposed.** Not accepted by anyone. This is a *ratification
  packet*: one table, one row per row of `README.md`'s "Target specification
  (DRAFT)", each with the current README value, the sky130 value the
  repository has measured or derived (cited to a committed file), and a
  proposed disposition. Ratification is an operator action; no agent
  declares this record Accepted.
- This record does **not** edit `README.md`. The README table changes only
  after the operator ratifies, in a follow-up edit this record names (see
  "Follow-up required").
- 2026-12-20: the [operator ruling on PR #620](https://github.com/2AMLogic/sky130-trng/pull/620#issuecomment-7902480091)
  rejects rate option R-A (50 kbps). R-B retains the >1 Mbps row as unmet.
  The other dispositions remain subject to the decisions recorded below.
- 2026-12-23: the [operator ruling on PR #620](https://github.com/2AMLogic/sky130-trng/pull/620#issuecomment-8016366728)
  (`r48-p11`) carries the >1 Mbps raw-rate target forward as unmet, as ruled
  on 2026-12-20 (`r46-m15`). Landing DR-0010 does not claim it is met.

## Context

`README.md` still carries the gf180-derived draft values. The repository's own
evidence has since moved well past them, but the only places that say so are
scattered: DR-0003 §3 says the rate row "moves from `> 1 Mbps` (draft) to
`50 kbps`" but is only Proposed (the operator rejected that amendment on 2026-12-20); the area and power figures live in
`layout/trng_whole/report.json` and `docs/chipalooza/challenge-4-proposal.md`;
`spec/porting-plan.md` §5 question 3 ("What raw-rate target does sky130's own
array sizing actually support") is still literally open. The Challenge #4
scorecard consequently reports "no row is Met against its README target"
(`docs/chipalooza/challenge-4-proposal.md`, AC2) — a statement about a stale
target table as much as about the design.

`CLAUDE.md` forbids agents relaxing the spec to make results pass, so the only
legitimate path is a decision record routed to the operator. This is it.

All figures below were re-read from the committed files cited in the table at
the `origin/main` commit this record was written against (`0d8f3c7`), not
copied from the issue or from the Chipalooza document. Where a re-read changed
or sharpened a figure, that is called out in "Re-verification notes".

## The reconciliation table

Disposition vocabulary: **keep** = keep the README target, the design must
close the gap; **amend to X** = proposed new target with rationale; **defer to
#N** = not decidable on current evidence, owned by the named issue.
Everything sky130-derived is simulation-derived and provisional until silicon.

| # | README row | README target (stretch) | Measured / derived on sky130 (citation) | Proposed disposition |
|---|---|---|---|---|
| 1 | Entropy source | N-way free-running RO array, XOR-combined ahead of one sampler; N re-sized from a jitter budget at the entropy-binding corner (stretch: metastability hybrid secondary tap) | `N = 4` five-stage rings, balanced 3-gate XOR tree: `N_max_combine = 6`, the historical entropy sizing estimate at 50 kbps is `N >= 4` (DR-0003 §1–3; `sim/xor-combining-bandwidth/`, `sim/ro-array-operating-point/`). DR-0002 used `ss`/−40 °C/1.62 V for sizing. Row 2 also evaluates matched loaded periods. `N = 4` is sized only for the historical 20 µs point. At 1 µs the same model gives `Q = 3.05e-4` at `N = 4`, 5.1 % of `M·Q_H0 = 5.946e-3`, and calls for 78 rings. No metastability-hybrid evidence exists. | **keep** the target. `N` is **open** at `> 1 Mbps`. DR-0002 and DR-0003 as written carry the rejected 50 kbps point, so ratifying them unamended does not close this row. Stretch: **defer** — no issue or evidence exists; leave as an unevidenced stretch. |
| 2 | Raw rate | `> 1 Mbps` sustained at the raw tap, binding at the slowest-RO corner (stretch `> 4 Mbps`) | The historical four-ring, 20 µs operating point is 50 kbps. The ss / −40 °C / 1.62 V entropy sizing model gives `H = 0.5415` and a model clock limit of 51.78 kHz at `M·Q_H0`; the minimum across 12 matched loaded-period points is 51.34 kHz at tt / −40 °C / 1.62 V. Neither the entropy model nor independent jitter accumulation is validated here. See R1 and the R-B study below. | **Keep >1 Mbps, unmet.** Operator rejected R-A on 2026-12-20 (PR #620). Sustained throughput and entropy at the target remain unestablished. |
| 3 | Raw min-entropy per bit | `H0` = 0.5 bit/sample as a design *target* at the entropy-binding corner (a sizing input, not a claim) | Not settled by evidence; three non-comparable sources. (a) Transistor-level, 24 raw bits/corner, one seed, at `T_s` = 100 ns (not DR-0003's 20 µs): `H_hat` = 0.3053 (`tt`/`ff`), 0.1898 (`ss`) — `sim/raw-bit-min-entropy/records/20260906-003407-6b86c9c.md`. (b) Behavioral (not transistor-level), 131072-bit streams at the literal 20 µs: `H_MCV` ≈ 0.985–0.990 at the corners listed, independence assumed by construction — `sim/raw-bit-volume-campaign/records/20261008-061809-56e0fb7.md`, `…20261008-135454-847b454.md`. (c) Static bias from local mismatch, `H_bias` worst case: `tt` 0.4718 (60 of 1800 array×sampler pairings below DR-0004's 0.5 floor), `ss` 0.6425, `ff` 0.6800 — `sim/local-mismatch-monte-carlo/records/20261009-111125-e57ad27.md`, `…111126…`, `…111127…`. | **defer to #221**, which asks whether the floor, the operating point and the lock-proximity criterion need amending or a trim/selection mechanism is required. This record neither restates nor pre-empts that analysis. Until #221 is decided the README value stays as is (**keep, provisionally**). |
| 4 | Quality | designed-for-SP 800-90B (raw access + RCT/APT + entropy-source model); validation deferred to silicon (stretch: AIS-31 PTG.2 structure) | Raw access never gated, RCT/APT, start-up test (DR-0004 §2, §2.5, §4.1). Only Tier 1/Tier 2 work exists; the repository makes no Tier 3 claim (DR-0004 §3.3). No AIS-31 work exists. | **keep** (the "designed-for, validation deferred" wording already matches the evidence). Stretch: **defer** — no evidence or owning issue. |
| 5 | Conditioning | non-vetted CRC-32 LFSR compression, `K` = 8 (256 raw bits : one 32-bit word) (stretch: vetted conditioner if area budget allows) | Implemented as specified: generator `0x04C11DB7`, register seeded `0xFFFFFFFF`, re-seeded per 256-bit block (DR-0004 §3.1; `sim/digital-conditioner-equivalence/`). The conditioner is part of the digital section. After the #909 stream-pop repair it maps to 1,774 cells, 16,279.36 µm² unconstrained and 16,178.02 µm² at 50 kHz ([synthesis record](../../sim/digital-synthesis/records/20261225-184200-96e1db4f.md)); the pre-fix two-word mapping had 1,748 cells and 16,264.35 / 16,179.27 µm² ([same-toolchain mapping comparison](../../sim/digital-synthesis/records/20261203-170822-4eb71307.md)). The historical four-word section occupied 22,099.95 µm² at 50 kHz. The stretch is gated on "area budget allows", and the last drawn block (four-word FIFOs) missed the area target in row 7. | **keep.** Stretch: **defer to the area decision** (row 7); it cannot be evaluated until the operator chooses the area option. |
| 6 | Health tests | continuous RCT + APT on raw stream; cutoffs re-derived from sky130 corners, not copied | `C_RCT` = 81, `C_APT` = 824 at `H` = 0.5, α = 2⁻⁴⁰, `W` = 1024; exact APT degeneracy floor `H` = 0.0390625; table over an `H` grid so a measured `H` moves the cutoff by lookup (DR-0004 §2; `sim/digital-health-test-parameters/`). Values coincide with gf180-trng's because the formulas and parameters coincide; recomputed, not copied. **Conditional on row 3.** | **keep** (derived and implemented). Cutoff values **defer to #221** insofar as a changed `H` floor changes them. |
| 7 | Area | `< 0.05 mm²` | The two-word drawn footprint is **not measured**. It requires the routed macro (#702) and whole-block composition (#703). **Four-word whole block, drawn: 0.126116 mm² (378.16 × 333.5 µm), 2.522× target** — `layout/trng_whole/report.json` `area`. Macros: `trng_digital` 0.06005 mm² (die 60049.5 µm², core 54877.6 µm², 42.6334 % utilisation — `layout/trng_digital/pnr.json`), `sampler_core` 0.019297 mm². Digital macro alone exceeds the target. Compaction study (#226, `sim/digital-floorplan-compaction/records/20261009-214736-760b4d3.md`): digital P&R at 40/55/65 % requested utilisation gives die 0.060050 / 0.044291 / 0.037787 mm²; best re-stacked estimate (not composed) 0.093609 mm² (1.87× target) at 65 %, removing 42.7 % of the gap; floors — analog bbox alone 38.6 % of target, routed std-cell area 0.023052 mm² (46.1 %), cells + analog at 100 % utilisation with zero overhead 0.042349 mm². The 55/65 % points raise unrepaired library max-slew/cap violations and are not promoted. Earlier array-only *device-count estimate* 0.0026–0.0088 mm² (DR-0003 §7) is not a layout measurement and excludes sampler and digital. | **Operator decides; no recommendation made here.** See "Operator options: area" below. |
| 8 | Power | `< 500 µW` active, `≤ 200 µW` standby (DR-0018) | Array-only active power spans 81.0 µW (`ss`/−40 °C/1.62 V) to 473.9 µW (`ff`/125 °C/1.98 V, R3). The two-word pre-layout standby estimate combines the 27-point analog survey with mapped digital leakage. With the #909 mapping its worst case is 85.31 µW at `ff`/125 °C/1.98 V, of which 74.24 µW comes from state-averaged Liberty cell leakage extrapolated 25 °C above the hottest view ([standby replay](../../sim/ro-array-idle-leakage/records/20261225-184528-b70da6f1.md)); the pre-fix two-word mapping gave 84.87 µW ([earlier replay](../../sim/ro-array-idle-leakage/records/20261203-170822-4eb71307.md)). Active: at `T_s` = 20 µs the sampler core alone (rings, buffers, XOR, samplers) draws 519.1–599.6 µW in all four schematic/extracted legs at `ff`/1.98 V, −40 and +125 °C ([DR-0021](DR-0021-analog-active-power-budget.md), Accepted). | Standby meets the accepted DR-0018 limit in simulation. **Active: keep `< 500 µW`, not met** at that point (DR-0021, option P-C: investigate a redesign). The whole-block total, including the switching digital section, still awaits #308. |
| 9 | Operating envelope | −40 … +125 °C; supply per device flavor (1.8 V core, 3.3 V I/O available) — confirm before ratification | Entropy source and sampler are built from the 1.8 V core pair, because sky130 ships no matched 3.3 V core N/P pair (DR-0001); PVT grids use 1.62 / 1.8 / 1.98 V (±10 %) and −40 / 27 / 125 °C (`sim/ro-array-core-combining/records/` incl. `20261008-1353{55,56,57}-847b454`; `sim/raw-bit-volume-campaign/records/20261008-135454-847b454.md`). | **keep** the temperature range. The supply wording "confirm before ratification" is discharged only by ratifying **DR-0001** (1.8 V ±10 % core); that is a clarification of the row, not a relaxation. |
| 10 | Interface | streaming, mode-selectable raw / conditioned; raw access always available and never gated | DR-0004 §4 specifies separate raw and conditioned data registers and a mode-selectable stream. At the historical 50 kbps point the first raw word forms after 0.64 ms and the first conditioned word after 25.60 ms including startup (§6); an always-ready receiver takes each one clock later. Before #909 the [receiver](../../sim/digital-rtl-equivalence/records/20261204-045649-e555dda8.md) accepted 0 of 3 expected words on each path, and register reads with READY high delivered A twice. The repair (DR-0004 §4.5) is verified at RTL and on both mapped netlists: the [RTL/model replay](../../sim/digital-rtl-equivalence/records/20261225-183950-3efb8ad3.md) matches on 10,657 cycles over 16 phases, and the [receiver](../../sim/digital-rtl-equivalence/records/20261225-183954-3efb8ad3.md) takes all three words in order on each path while each register-pop collision delivers every word once. The committed two-word route and its SDF-timed run predate the repair: replayed against the corrected model the route differs on 121 cycles ([route replay](../../sim/digital-functional-verification/records/20261225-183958-3efb8ad3.md)). The `out_valid` cone includes `bus_re`, `bus_addr` and the raw tap through the RCT/APT compare. The only timing evidence is ABC's wire-free 4.76 ns whole-design bound, and no **host bus or raw-tap** input-arrival window is stated. **Ratification gate:** routed input-to-`out_valid` timing across corners against a stated host bus and raw-tap input-arrival window and the receiver's setup budget. A `DATA` read on a trip edge returns zero and a ready receiver counts the pre-edge word. Register priority gives each word to one consumer; replacing it requires an operator decision on #909. | **Keep the target. Streaming delivery is met at RTL and on both mappings (#909), unmet on the route** until the depth-2 route is repeated. |

## Re-verification notes

- **R1 — rate.** The historical four-ring operating point has `Q = 0.006157`.
  The sizing function gives `H(0) = 1 − 4/(π² ln 2) ≈ 0.415` bit/sample
  even though a known-phase oscillator sampled deterministically has zero entropy.
  Its validity at the operating Q and for sampled XOR is unestablished.
  The 0.5415 figure and all rates and ring counts derived from H are sizing
  estimates. Row 3 lists the separate sampled-bit evidence.
- **R2 — four-word area.** `layout/trng_whole/report.json` gives 0.126116 mm² and a
  ratio to target of 2.522; the macro split and the compaction numbers above
  match `sim/digital-floorplan-compaction/records/20261009-214736-760b4d3.md`
  as committed. The README row does not state whether the `< 0.05 mm²` is a
  whole-block or an array-only figure; the Chipalooza scorecard grades it
  whole-block.
- **R3 — power: the issue's 431.6 µW is not the worst array-only figure any
  more.** 431.6 µW (= 218.0 µA × 1.98 V) is the worst of DR-0003's grid. The
  later 125 °C records (`sim/ro-array-core-combining/records/20261008-135357-847b454.md`,
  issue #197) report `i_array_total` = 239.36 µA at `ff`/125 °C/1.98 V. Taking
  supply × current as DR-0003 does, that is **≈ 473.9 µW (derived here, not
  stated in the record), 94.8 % of 500 µW**, array only. The smaller 431.6 µW value covered the original DR-0003 grid.
- **R4 — min-entropy.** The `0.1898 / 0.3053` figures are taken from the
  `20260906-003407-6b86c9c` record (24 bits per corner, `T_s` = 100 ns). The
  behavioral and mismatch figures were added from records committed after the
  Chipalooza table was written; all three are listed because they disagree in
  kind, not just in value, and the choice among them is #221's.

## Operator decision: rate (R-B selected)

Option R-A (**rejected**, 2026-12-20): the 50 kbps amendment from DR-0003 §3.
The market key found the rate uncompetitive and the operating point already
misses the active-power target. The [operator ruling](https://github.com/2AMLogic/sky130-trng/pull/620#issuecomment-7902480091)
retains the original target.

Option R-B (**selected**): keep `> 1 Mbps`, recorded as unmet. At 1 Mbps the five-stage sizing model calls for
78 rings, while the mean-edge-spacing criterion permits six. R-B remains
open pending evidence of sustained raw-tap throughput at the entropy target.

Redesign evidence for R-B (#282, `sim/xor-combining-alternatives/records/20261011-074331-ba1ae9e.md`;
`klt sim` batch, DR-0003's nine PVT points, baseline control reproducing the
committed `w_90` and loaded ring periods within +-5 % / +-2 %): widening every
MOS in the three XOR instances by exactly 2x (topology and `N = 4` unchanged)
cuts the single-gate `w_90` by about 5 % but leaves the binding
`N_max_combine` at 6 (ff / -40 C / 1.98 V) and moves the mean-spacing rate estimate from
79.46 to 80.15 kbps (+0.9 %; 52.98 to 53.43 kbps at the committed `N = 4`), at
+98 % first-stage input capacitance, +49 % mean active power and +100 % XOR
device area. This variant therefore does not change the evidence in this
packet. It is evidence only: the rate row, the options above and this record's
Proposed / operator-owned status are unchanged.

Structural-lever evidence for R-B (#600, [EE-review replay](../../sim/raw-rate-row-options/records/20261221-053028-f83fecc8.md)).
The 39 schematic-level results include a five-stage jitter period control
(0.02% agreement) and a deterministic swing/current control (within 0.5%).
At the historical 20 µs interval the sampler core exceeds the retained
< 500 µW whole-block target. DR-0021 gives schematic/extracted totals of
519.1/577.2 µW at −40 °C and 569.1/599.6 µW at +125 °C (ff / 1.98 V,
open_pdks `f6eeac7d`, rings included). All four legs exceed the target and
count as failures. In the hot extracted run the port named `raw_valid` read
0.397 mV because the committed PEX library puts that name on the sampler whose
D is `xo`, a captured LOW; the `vdd`-tied sampler drives `ring_bit1`, which
read 1.98 V (DR-0021, #865). The [port-rename correction](../../sim/raw-rate-row-options/records/20261224-092826-7e6e5043.md)
supersedes the replay's reading of that port. Sampling before digital XOR removes the
analog combining constraint, but 78 five-stage rings in the 1 Mbps sizing
model consume an estimated 5.17 mW and 0.262 mm² (rings and open-output
buffers for power, plus one DFF per ring for area). Both figures exclude
other block overhead. DR-0002's historical ss / −40 °C / 1.62 V design input
stands. The tt minimum comes from only 12 matched points and further covered
PVT measurements and a decision record are required to replace it.
At four rings the independent-jitter model gives a 51.34 kHz maximum sample
clock on those matched points at M·Q_H0. The historical 27-point grid's
raw σ₈²/(8σ₁²) ranges from 0.220 to 3.222. At ss it is 0.640, which if it
persisted to 20 µs would scale Q from 0.006157 to 0.003941, below even the
unmargined Q_H0 = 0.003964 (33.14 kHz model clock with margin). At tt the
analogous scenario gives 27.34 kHz. These short-window ratios cannot
establish the long-window law. H(0) is non-physical and the validated
maximum clock and raw entropy remain unmeasured. The historical ~78 kbps
combining estimate uses mean edge spacing from nine isolated XOR width
measurements and does not establish sustained rate.
For the three-stage ring, the same-batch ss coefficient ratio of 4.60 factors
into 0.683 from corrected jitter squared and 6.728 from loaded period cubed.
Its per-stage loaded period is 0.883 of the five-stage value, so the extra
apparent gain is tied to the changed operating point. The hot ff / 125 °C /
1.98 V node swing is 0.165 × Vdd and open buffer swing 0.511 × Vdd. Its
buffer draws 25.58 µA versus 13.14 µA for ring5 (1.50 versus 0.65 times ring
current). The ideal three-stage gain requirement is 2.0 per stage against
1.236 for five. Existing isolated-stage gain measurements do not establish
this loaded loop's margin. The open-output geometry has no demonstrated
usable DFF input levels. The historical power-cap arithmetic (5 rings at
84.36 µW each) consequently has no validated S+J rate. Under the same
assumptions, σ₁ multipliers 0.5 / 0.7 / 1 / 1.5 / 2 give 65 / 127 / 260 /
585 / 1040 kbps and 77 / 40 / 20 / 9 / 5 rings at 1 Mbps. These are diagnostic
calculations on the failed geometry. The record retains the power, area,
idle and lock-proximity comparisons. The subsequent
[local EE probes](../../sim/raw-rate-row-options/records/20261221-055902-16d5a0f9.md)
add measured failures at ff / 125 °C / 1.98 V: all ten tested three-stage
buffer/loading geometries failed two-rail DFF capture, while the loaded
five-stage control captured both. The original loaded ring3 buffer spanned
1.044–1.974 V, with 85.86 µW ring-plus-buffer power. At ss / −40 °C /
1.62 V four bare-ring5 short noise draws give raw σ₁ of 2.815–5.256 ps.
The matched long noise-on/off pair spans 24.975 µs and gives a raw variance
ratio of 0.155 at a 20.003 µs lag (89.104 ps raw σ, 2.461 ps noise-off
floor). The long-lag estimate comes from one detrended trajectory per arm.
The [fleet campaign](../../sim/raw-rate-row-options/records/20261226-055737-328f5f33.md)
of 2026-12-26 reproduces the committed five-stage ss / −40 °C / 1.62 V period
to −0.005 % and raw σ₁ to −9.6 %, inside the study's gates. In one 25 µs
trajectory per vehicle, the floor-subtracted variance ratio at the 20 µs lag
is 0.336 at tt and 0.619 for the three-stage ss ring: below independent
accumulation in both, and each resting on one essentially independent
interval, so neither fixes the ensemble law. Fleet capacity refused the ss
long pair and the short-draw spread (13 of 21 requests). No rate, ring count
or sample clock is re-derived from these draws, and the options, dispositions
and status above are unchanged. The ensemble accumulation measurement, the
remaining PVT/jitter draws, direct loaded-loop gain and loaded noise
measurements are outstanding. The >1 Mbps target remains unmet while the
physical usable-rate ceiling is unestablished.

## Operator options: area (not pre-decided)

Option A-1 — **hold `< 0.05 mm²` and name the work needed.** In the four-word
study (#226), routed standard cells alone occupied 0.023052 mm² (46.1% of
the target). The best re-stacked estimate was still 1.87× the target.
The operator selected two-word FIFOs in #610 and #701 implements them.
At 50 kHz this saves 5,920.68 µm² of mapped cells. Standby leakage can be
recomputed from the cell inventory. Drawn area also depends on placement,
routing, macro outlines and pad geometry. Compare the routed two-word macro
(#702) and its composed bounding box (#703) with the target before deciding
whether further changes are needed. Other options from #226 include folding
the 330.96 µm analog row, reducing inter-macro or pad overhead, or revisiting
the ring count. Each would require new design and verification work.

Option A-2 — **amend the target with justification.** The operator would
choose the new figure and define whether it bounds the whole block or its
macros. The four-word study reported the following areas.

| Four-word area | Basis |
|---|---|
| 0.126116 mm² | Drawn whole-block bounding box, 2.522× the target. |
| 0.093609 mm² | Estimated re-stack at 65% requested utilisation, with unresolved slew and capacitance violations. |
| 0.042349 mm² | Ideal lower bound for the four-word design only, summing 0.023052 mm² of routed cells and 0.019297 mm² of analog macro at 100% utilisation with zero overhead. |

The two-word physical comparison awaits #702/#703. Amending the target would
change the constraint for future designs and requires an operator rationale.

## Operator options: power (decided for the sampler core by DR-0021)

[DR-0021](DR-0021-analog-active-power-budget.md) (Accepted) owns active power.
The operator selected P-C: keep `< 500 µW` and investigate a redesign. The
committed sampler core fails that bound at `T_s` = 20 µs before any digital
switching power is added (519.1–599.6 µW, row 8). The array-only figure in R3
(≈ 473.9 µW) is one part of that total. DR-0021 also records a measured but
unadopted G+X candidate. The whole-block total awaits #308 under #174. DR-0018
settled the standby target after the #201 survey.

## Consequences of the rate decision and remaining proposals

- Rows 1, 4–6, 9 and 10 retain their targets, with the supply clarified by
  DR-0001. The >1 Mbps rate target remains unmet. Row 3 and the row 6 cutoffs await
  #221. Two-word area (row 7) awaits #702/#703. Active power (row 8) is not met
  by the sampler core (DR-0021); the whole-block total awaits #308. Row 10 streaming delivery remains unmet pending #909.
- The Challenge #4 scorecard continues to grade the rate row against >1 Mbps.
  `spec/porting-plan.md` §5 question 3 remains open pending validated throughput evidence.

## Follow-up required (not done by this record)

1. Obtain the R-B electrical and entropy evidence identified above. The
   README target and Challenge #4 row B remain >1 Mbps and unmet per the
   operator ruling.
2. Operator choice on area (A-1 or A-2). Active power follows DR-0021 (P-C);
   the whole-block measurement is #308.
3. Disposition of row 3 and the row 6 cutoffs from #221.
4. For row 10, #909 must demonstrate that an always-ready receiver starting
   with an empty FIFO accepts all three expected payloads in order in each
   mode. The conditioned check runs after startup. Also test a concurrent READY
   and register read for each mode with one word (A) and two distinct words
   (A, B) queued. Drive the read and READY, let the pins settle, and sample
   VALID and DATA before the rising edge. Require VALID low on that edge and
   check the registered response for A afterward. Keep READY high with no
   further arrivals or reads. The stream must stay idle for the one-word
   case and deliver only B exactly once for the two-word case (DR-0004 §4.4).
