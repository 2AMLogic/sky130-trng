---
dr: DR-0010-target-table-reconciliation
title: reconciling README.md's "Target specification (DRAFT)" table with the repository's own sky130 evidence — a single ratification packet for the operator
status: Proposed
date: 2026-10-10
deciders: unratified — Proposed by the Builder on #239; ratification is an operator action
supersedes: "n/a — this record supersedes nothing. It packages deltas that DR-0003 (rate) and DR-0004 (digital rows) already propose, adds the area and power evidence that has landed since, and routes the rows that are not decidable yet to the issues that own them. It relaxes no spec value."
superseded_by: n/a
related: "#239 (this record), #18 (Chipalooza sign-off epic), #221 (min-entropy floor vs local mismatch), #174 (whole-block post-layout characterization), #201 (gated-off/idle leakage across PVT), #226 (closed; floorplan compaction), DR-0001, DR-0002, DR-0003, DR-0004, spec/porting-plan.md §5 question 3, docs/chipalooza/challenge-4-proposal.md §4 and sign-off scorecard"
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
- No spec value is relaxed here. "Amend" appears only where an existing
  Proposed record already carries the amendment (rate), and it is explicitly
  the operator's to accept or reject. Area and power are deliberately left
  undecided.

## Context

`README.md` still carries the gf180-derived draft values. The repository's own
evidence has since moved well past them, but the only places that say so are
scattered: DR-0003 §3 says the rate row "moves from `> 1 Mbps` (draft) to
`50 kbps`" but is only Proposed; the area and power figures live in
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
| 1 | Entropy source | N-way free-running RO array, XOR-combined ahead of one sampler; N re-sized from a jitter budget at the entropy-binding corner (stretch: metastability hybrid secondary tap) | `N = 4` five-stage rings, balanced 3-gate XOR tree: `N_max_combine = 6`, entropy floor at 50 kbps is `N >= 4` (DR-0003 §1–3; `sim/xor-combining-bandwidth/`, `sim/ro-array-operating-point/`). Entropy-binding corner `ss`/−40 °C/1.62 V (DR-0002). The `N` the row asked to be "re-sized" has been re-sized. No metastability-hybrid evidence exists. | **keep** (text already satisfied by DR-0003's `N = 4`; ratifying DR-0002/DR-0003 closes it). Stretch: **defer** — no issue or evidence exists; leave as an unevidenced stretch. |
| 2 | Raw rate | `> 1 Mbps` sustained at the raw tap, binding at the slowest-RO corner (stretch `> 4 Mbps`) | Architectural ceiling **~78 kbps at any `N`**, set by the XOR combining gate's bandwidth, binding at `ff`/−40 °C/1.98 V (DR-0003 §1–2, table; `sim/xor-combining-bandwidth/`, `sim/ro-array-operating-point/`). Chosen operating point **50 kbps** (`T_s` = 20 µs, `N = 4`, guaranteed `H` = 0.5415 against `H0` = 0.5; smallest `T_s` at which `N = 4` clears the requirement is 19.31 µs = 51.78 kbps). | **amend to 50 kbps** (DR-0003 §3, carried here unchanged; ceiling ~78 kbps stated alongside). **Cost, stated explicitly:** the `> 4 Mbps` stretch becomes unreachable with this RO + XOR topology (as is the `> 1 Mbps` target itself, by roughly two orders of magnitude); only redesigning the combining gate (wider devices, a different tree) raises the ceiling, per DR-0003's own "Follow-up required". Ratifying this amendment accepts that cost. |
| 3 | Raw min-entropy per bit | `H0` = 0.5 bit/sample as a design *target* at the entropy-binding corner (a sizing input, not a claim) | Not settled by evidence; three non-comparable sources. (a) Transistor-level, 24 raw bits/corner, one seed, at `T_s` = 100 ns (not DR-0003's 20 µs): `H_hat` = 0.3053 (`tt`/`ff`), 0.1898 (`ss`) — `sim/raw-bit-min-entropy/records/20260906-003407-6b86c9c.md`. (b) Behavioral (not transistor-level), 131072-bit streams at the literal 20 µs: `H_MCV` ≈ 0.985–0.990 at the corners listed, independence assumed by construction — `sim/raw-bit-volume-campaign/records/20261008-061809-56e0fb7.md`, `…20261008-135454-847b454.md`. (c) Static bias from local mismatch, `H_bias` worst case: `tt` 0.4718 (60 of 1800 array×sampler pairings below DR-0004's 0.5 floor), `ss` 0.6425, `ff` 0.6800 — `sim/local-mismatch-monte-carlo/records/20261009-111125-e57ad27.md`, `…111126…`, `…111127…`. | **defer to #221**, which asks whether the floor, the operating point and the lock-proximity criterion need amending or a trim/selection mechanism is required. This record neither restates nor pre-empts that analysis. Until #221 is decided the README value stays as is (**keep, provisionally**). |
| 4 | Quality | designed-for-SP 800-90B (raw access + RCT/APT + entropy-source model); validation deferred to silicon (stretch: AIS-31 PTG.2 structure) | Raw access never gated, RCT/APT, start-up test (DR-0004 §2, §2.5, §4.1). Only Tier 1/Tier 2 work exists; the repository makes no Tier 3 claim (DR-0004 §3.3). No AIS-31 work exists. | **keep** (the "designed-for, validation deferred" wording already matches the evidence). Stretch: **defer** — no evidence or owning issue. |
| 5 | Conditioning | non-vetted CRC-32 LFSR compression, `K` = 8 (256 raw bits : one 32-bit word) (stretch: vetted conditioner if area budget allows) | Implemented as specified: generator `0x04C11DB7`, register seeded `0xFFFFFFFF`, re-seeded per 256-bit block (DR-0004 §3.1; `sim/digital-conditioner-equivalence/`). The conditioner is part of the digital section. At two-word depth that section maps to 1,748 cells, 16,264.35 µm² unconstrained and 16,179.27 µm² at 50 kHz ([same-toolchain mapping comparison](../../sim/digital-synthesis/records/20261203-170822-4eb71307.md)). The historical four-word section occupied 22,099.95 µm² at 50 kHz. The stretch is gated on "area budget allows", and the last drawn block (four-word FIFOs) missed the area target in row 7. | **keep.** Stretch: **defer to the area decision** (row 7); it cannot be evaluated until the operator chooses the area option. |
| 6 | Health tests | continuous RCT + APT on raw stream; cutoffs re-derived from sky130 corners, not copied | `C_RCT` = 81, `C_APT` = 824 at `H` = 0.5, α = 2⁻⁴⁰, `W` = 1024; exact APT degeneracy floor `H` = 0.0390625; table over an `H` grid so a measured `H` moves the cutoff by lookup (DR-0004 §2; `sim/digital-health-test-parameters/`). Values coincide with gf180-trng's because the formulas and parameters coincide; recomputed, not copied. **Conditional on row 3.** | **keep** (derived and implemented). Cutoff values **defer to #221** insofar as a changed `H` floor changes them. |
| 7 | Area | `< 0.05 mm²` | The two-word drawn footprint is **not measured**. It requires the routed macro (#702) and whole-block composition (#703). **Four-word whole block, drawn: 0.126116 mm² (378.16 × 333.5 µm), 2.522× target** — `layout/trng_whole/report.json` `area`. Macros: `trng_digital` 0.06005 mm² (die 60049.5 µm², core 54877.6 µm², 42.6334 % utilisation — `layout/trng_digital/pnr.json`), `sampler_core` 0.019297 mm². Digital macro alone exceeds the target. Compaction study (#226, `sim/digital-floorplan-compaction/records/20261009-214736-760b4d3.md`): digital P&R at 40/55/65 % requested utilisation gives die 0.060050 / 0.044291 / 0.037787 mm²; best re-stacked estimate (not composed) 0.093609 mm² (1.87× target) at 65 %, removing 42.7 % of the gap; floors — analog bbox alone 38.6 % of target, routed std-cell area 0.023052 mm² (46.1 %), cells + analog at 100 % utilisation with zero overhead 0.042349 mm². The 55/65 % points raise unrepaired library max-slew/cap violations and are not promoted. Earlier array-only *device-count estimate* 0.0026–0.0088 mm² (DR-0003 §7) is not a layout measurement and excludes sampler and digital. | **Operator decides; no recommendation made here.** See "Operator options: area" below. |
| 8 | Power | `< 500 µW` active, `≤ 200 µW` standby (DR-0018) | Array-only active power spans 81.0 µW (`ss`/−40 °C/1.62 V) to 473.9 µW (`ff`/125 °C/1.98 V, R3). The two-word pre-layout standby estimate combines the 27-point analog survey with mapped digital leakage. Its worst case is 84.87 µW at `ff`/125 °C/1.98 V, of which 73.80 µW comes from state-averaged Liberty cell leakage extrapolated 25 °C above the hottest view. [Standby replay](../../sim/ro-array-idle-leakage/records/20261203-170822-4eb71307.md) | Standby meets the accepted DR-0018 limit in simulation. Whole-block active power, including the switching digital section, still awaits #308. |
| 9 | Operating envelope | −40 … +125 °C; supply per device flavor (1.8 V core, 3.3 V I/O available) — confirm before ratification | Entropy source and sampler are built from the 1.8 V core pair, because sky130 ships no matched 3.3 V core N/P pair (DR-0001); PVT grids use 1.62 / 1.8 / 1.98 V (±10 %) and −40 / 27 / 125 °C (`sim/ro-array-core-combining/records/` incl. `20261008-1353{55,56,57}-847b454`; `sim/raw-bit-volume-campaign/records/20261008-135454-847b454.md`). | **keep** the temperature range. The supply wording "confirm before ratification" is discharged only by ratifying **DR-0001** (1.8 V ±10 % core); that is a clarification of the row, not a relaxation. |
| 10 | Interface | streaming, mode-selectable raw / conditioned; raw access always available and never gated | DR-0004 §4 specifies separate raw and conditioned data registers and a mode-selectable stream. At 50 kbps the first raw word forms after 0.64 ms and the first conditioned word after 25.60 ms including startup (§6). Starting empty, the [receiver](../../sim/digital-rtl-equivalence/records/20261204-045649-e555dda8.md) accepted 0 of 3 expected raw words and 0 of 3 conditioned words. Register reads with READY high delivered A twice with both queue occupancies in both modes. The routed tests in `sim/digital-functional-verification/` cover the historical four-word design. Two-word routed verification awaits #702. | **Keep the target. Streaming delivery is unmet** pending ordered receiver transfers and register-pop arbitration on both paths (#909). |

## Re-verification notes

- **R1 — rate.** DR-0003 §2 table and §3 were re-read; the 78 kbps / 50 kbps /
  `N = 4` / 19.31 µs / `H` = 0.5415 figures match the issue.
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

## Operator options: rate (proposed amendment)

Option R-A (proposed): ratify the amendment to **50 kbps** with the ~78 kbps
ceiling recorded, as DR-0003 §3 already proposes. Cost: the `> 4 Mbps` stretch
is unreachable with this RO + XOR topology.

Option R-B: keep `> 1 Mbps`. The evidence says this cannot be met by any array
size on this topology (`N` the entropy law wants is 78 at 1 Mbps against
`N_max_combine` = 6); it would need a redesigned combining gate, which no
issue currently owns. Listed for completeness.

Redesign evidence for R-B (#282, `sim/xor-combining-alternatives/records/20261011-074331-ba1ae9e.md`;
`klt sim` batch, DR-0003's nine PVT points, baseline control reproducing the
committed `w_90` and loaded ring periods within +-5 % / +-2 %): widening every
MOS in the three XOR instances by exactly 2x (topology and `N = 4` unchanged)
cuts the single-gate `w_90` by about 5 % but leaves the binding
`N_max_combine` at 6 (ff / -40 C / 1.98 V) and moves the raw-rate ceiling from
79.46 to 80.15 kbps (+0.9 %; 52.98 to 53.43 kbps at the committed `N = 4`), at
+98 % first-stage input capacitance, +49 % mean active power and +100 % XOR
device area. This variant therefore does not change the evidence in this
packet. It is evidence only: the rate row, the options above and this record's
Proposed / operator-owned status are unchanged.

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

Measurement evidence for A-1/A-2 (#599). FIFO storage accounts for 10,542.6
of the mapped digital netlist’s 22,203.8 µm² (47.5%). The depth-2 variant
synthesizes at 16,129.2 µm² (−27.4% against its same-tool control). Adopting
it would change the DR-0004 §4.4 buffering contract.
[Gate measurements](../../sim/area-limiter-study/records/20261121-082710-14fc78f.md)

The composed block occupies **0.126116 mm²**. Composition overhead accounts
for 37.1% of that area, and the two stacking-artifact rectangles occupy 75%
of the overhead. Subtracting the aligned bounding-box area from the fixed
area for each pair of identical macros gives estimated recovery of −659 to
+10,715 µm². For example, the 40% FIFO-2/F1 case saves 2,842 µm² even
though F1 is wider than digital (220.400 vs 208.856 µm).

F1 folds the samplers into two rows of three and retains the ring row.
Including the VSS landing gives a 220.400 × 81.940 µm envelope. The VDD and
VSS extensions from the drawn met1 rail ends total 110.830 µm. With RO1
crossing row B on met3, the estimated internal routing change is −281.71 µm.
The best fixed-pin-edge estimate on rep65 is **0.061219 mm² (1.224× target)**. The folded fixed-pin-edge rows (and the paired deltas and 114.78 µm boundary) are bbox packing bounds, not routable floorplans: with the digital east pin edge held at x = 200 µm the narrowed analog macro leaves 20.4 µm (F1) or 0 µm (F2) east of it, so the four shared/inter-macro taps land west of x = 200 µm over the digital macro and cannot use the committed nested-L east corridor. A different escape topology is needed and its area is not included.
The digital macro remains the largest contributor. Both stacking options
and their equality boundaries assume the three coincident Q-tap pairs can
fan out to distinct met5 lanes within the estimated envelope. With F1 fixed, the
0.050000 mm² equality boundary allows a digital square 114.78 µm per side.
Edge alignment adds 2.15 µm of escape width and tightens that boundary to
112.58 µm. The strict target requires a smaller square. Even the larger
square provides only 13,173 µm² for the variant’s 16,129 µm² of mapped cells.

The lowest estimate among the studied rows is **0.055898 mm²** for edge-aligned
FIFO-2/F2, but it is not offered as an anchor: it rests on a ring arrangement
the study recommends against. F2 grows the analog macro by 3,208 µm² and adds
a vertical neighbour on every ring, whose decorrelating-skew gap against
DR-0003 §8 is unmeasured. Layout, PEX and DR-0009's tied/float/solo bracket
now exist, so that precondition is discharged; a drawn F2 bracketed against
them would be needed before this row could be used (tracked in #609/#611).
Its digital die scales from synthesis at assumed utilisation, and pin access
still needs verification. The study recommends against F2. The drawn block provides the
integration footprint pending composition and verification of a replacement
in #611. The F1 implementation and FIFO-depth decision are tracked in #609
and #610. F1 has not been dry-run through `klt gen-compose`; its met3/met4 routing needs `layer_role` `metal4`/`metal5` (klayout-tools#2738, klt >= 0.8.0; the committed pin 0.6.0 lacks them). A-1 and A-2 remain proposed for the operator.
`klt economy layout/trng_whole/trng_whole.gds --top trng_whole --format json`
(klt `0.10.1.dev337+g069efa640428`, run on the review host, not the 0.6.0
layout pin; input `sha256:af2f8dfe2800599e97d769bdedd14924c9fa3f24fc7e1c4f43ccd72ac5572ddd`)
reports utilization 0.5184, bbox tightness 1.0, dead margins of 94.54 µm
(right) and 55.583 µm (top), and a largest empty region of true area
18,109 µm² (14.4% of the 126,116 µm² bbox). That region's own bounding box is
x 200.0 to 330.96 µm, y 0 to 271.1 µm, with `fill_fraction` 0.51: it is a
background swath connecting several smaller gaps, not one clean empty
rectangle, and it does not span the full block height. In particular it does
not show a free east strip: no east routing corridor is sized in this study.
These are the AREA-EFF inputs for whether the area is well spent; they are
cited here as measured on the drawn block, not on any estimated row.

FIFO depth ladder. Only depth 2 was synthesised (16,129.2 µm²). Depth 1 and
depth 0 were not, and they change the DR-0004 §4.4 buffering contract further
than depth 2 does. A storage-only bound from the measured 10,542.6 µm² at depth
4 (about 2,636 µm² per entry) puts the additional saving at depth 1 at no more
than about 2,636 µm², and at depth 0 at no more than about 5,271 µm². Closing
the F1 digital-square equality boundary (13,173 µm², 114.78 µm per side)
from 16,129 µm² needs about 2,956 µm² more, so depth 1 cannot reach it by
this bound; only depth 0 could, by removing the buffer altogether. These are
unmeasured arithmetic bounds, not synthesis results. A storage style change
(the candidate DR-0010 A-1 names) is likewise not priced. Measuring depth 1/0
and storage style is part of the FIFO-depth decision, #610.

F1's fold moves every buffer-to-XOR haul asymmetrically (ro2/ro3 −166.98 µm;
ro1/ro4/xo +23.6 to +27.9 µm) and adds an RO1 met3 bridge over row B plus
clk/rst_n risers. Coupling and haul timing are not modelled, so DR-0003's
w_90 and N_max_combine = 6 ceiling holds at the committed geometry only. Any
folded layout must re-measure both before they are cited for it (#609).

[Corrected geometry and paired estimates](../../sim/area-limiter-study/records/20261205-031517-1c886990.md)

## Operator options: power (pending evidence, not pre-decided)

Not decidable now. The array-only worst case (R3, ≈ 473.9 µW) already sits
within 6 % of the `< 500 µW` target before the sampler, digital dynamic power
and any layout parasitics are added; whether the whole block closes is exactly
what #308 will measure under #174. DR-0018 settled the standby target after
the #201 survey. An operator decision on active power awaits the whole-block
measurement.

## Consequences if ratified as proposed

- Rows 1, 4–6, 9 and 10 retain their targets, with the supply clarified by
  DR-0001. The proposed rate is 50 kbps. Row 3 and the row 6 cutoffs await
  #221. Two-word area (row 7) awaits #702/#703 and whole-block active power
  (row 8) awaits #308. Row 10 streaming delivery remains unmet pending #909.
- The Challenge #4 scorecard can then grade the rate row against 50 kbps
  without a relaxation having been made by an agent.
- `spec/porting-plan.md` §5 question 3 can be marked answered.

## Follow-up required (not done by this record)

1. On operator ratification of the rate amendment: edit `README.md`'s
   "Raw rate" row to 50 kbps (ceiling ~78 kbps noted; stretch row reworded
   per the ratified cost), and update `docs/chipalooza/challenge-4-proposal.md`
   §4 row B verdict accordingly.
2. Operator choice on area (A-1 or A-2) and, once #308 lands, on active power.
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
