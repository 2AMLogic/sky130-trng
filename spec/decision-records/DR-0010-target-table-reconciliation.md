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

The original reconciliation on 2026-10-10 used `origin/main` at `0d8f3c7`.
Row 7 also uses the repaired-route study committed later that day at
`60ab258c`. [Repaired routes][repaired-routes]

For the #909 stream fix, the December 4 synthesis record (`20261204-043746-04e5087c`)
supplies mapped area (row 5) and TT leakage (row 8). The RTL/model replay
(`20261204-043653-04e5087c`) covers the register-ownership interface (row 10). [Synthesis record](../../sim/digital-synthesis/records/20261204-043746-04e5087c.md) · [Interface replay](../../sim/digital-rtl-equivalence/records/20261204-043653-04e5087c.md)

Row 8 takes its standby limit from DR-0018 and its 10 MHz sampler power
from the corrected November 21 PEX summary at `7e950913`. The 50 kHz
corner results come from the separate PR #628 at `0f6bf2cc`. [Standby decision](DR-0018-idle-power-target.md) · [10 MHz summary](../../sim/pex-sampler-core/records/20261121-041842-fa7dd286.md) · [50 kHz study on #628](https://github.com/2AMLogic/sky130-trng/blob/0f6bf2cc01e951613ad378a42277fac3930d4ceb/sim/post-layout-sampler-core/analysis/active-power-budget.md)

## The reconciliation table

Disposition vocabulary: **keep** = keep the README target, the design must
close the gap; **amend to X** = proposed new target with rationale; **defer to
#N** = not decidable on current evidence, owned by the named issue.
Everything sky130-derived is simulation-derived and provisional until silicon.

| # | README row | README target (stretch) | Measured / derived on sky130 (citation) | Proposed disposition |
|---|---|---|---|---|
| 1 | Entropy source | N-way free-running RO array, XOR-combined ahead of one sampler; N re-sized from a jitter budget at the entropy-binding corner (stretch: metastability hybrid secondary tap) | `N = 4` five-stage rings, balanced 3-gate XOR tree: `N_max_combine = 6`, the independent-ring jitter model at 50 kbps requires `N >= 4` (DR-0003 §1–3; `sim/xor-combining-bandwidth/`, `sim/ro-array-operating-point/`). Entropy-binding corner `ss`/−40 °C/1.62 V (DR-0002). The `N` the row asked to be "re-sized" has been re-sized. No metastability-hybrid evidence exists. | **keep** (text already satisfied by DR-0003's `N = 4`; ratifying DR-0002/DR-0003 closes it). Stretch: **defer** — no issue or evidence exists; leave as an unevidenced stretch. |
| 2 | Raw rate | `> 1 Mbps` sustained at the raw tap, binding at the slowest-RO corner (stretch `> 4 Mbps`) | The independent-ring model gives an upper bound of **~78 kbps** for six rings. The XOR combining gate limits the array to six at `ff`/−40 °C/1.98 V (DR-0003 §1–2, table; `sim/xor-combining-bandwidth/`, `sim/ro-array-operating-point/`). Chosen **raw sampling rate of 50 kbps** (`T_s` = 20 µs, `N = 4`). Assuming independent ring jitter, the model predicts `H` = 0.5415 bit/sample and reaches the 0.5 sizing target at 19.31 µs (51.78 kbps). The TT mismatch study found 60 of 1,800 pairings below 0.5, with a minimum bias-limited entropy of 0.4718 bit/sample. The entropy delivery rate depends on the raw entropy floor under review in #221 (row 3). | **amend to 50 kbps** (DR-0003 §3, carried here unchanged; ceiling ~78 kbps stated alongside). **Cost, stated explicitly:** at 50 kbps the sampling rate is one twentieth of 1 Mbps and one eightieth of 4 Mbps; only redesigning the combining gate (wider devices, a different tree) raises the ceiling, per DR-0003's own "Follow-up required". Ratifying this amendment accepts that cost. |
| 3 | Raw min-entropy per bit | `H0` = 0.5 bit/sample as a design *target* at the entropy-binding corner (a sizing input, not a claim) | Not settled by evidence; three non-comparable sources. (a) Transistor-level, 24 raw bits/corner, one seed, at `T_s` = 100 ns (not DR-0003's 20 µs): `H_hat` = 0.3053 (`tt`/`ff`), 0.1898 (`ss`) — `sim/raw-bit-min-entropy/records/20260906-003407-6b86c9c.md`. (b) Behavioral (not transistor-level), 131072-bit streams at the literal 20 µs: `H_MCV` ≈ 0.985–0.990 at the corners listed, independence assumed by construction — `sim/raw-bit-volume-campaign/records/20261008-061809-56e0fb7.md`, `…20261008-135454-847b454.md`. (c) Static bias from local mismatch, `H_bias` worst case: `tt` 0.4718 (60 of 1800 array×sampler pairings below DR-0004's 0.5 floor), `ss` 0.6425, `ff` 0.6800 — `sim/local-mismatch-monte-carlo/records/20261009-111125-e57ad27.md`, `…111126…`, `…111127…`. | **defer to #221**, which asks whether the floor, the operating point and the lock-proximity criterion need amending or a trim/selection mechanism is required. This record neither restates nor pre-empts that analysis. Until #221 is decided the README value stays as is (**keep, provisionally**). |
| 4 | Quality | designed-for-SP 800-90B (raw access + RCT/APT + entropy-source model); validation deferred to silicon (stretch: AIS-31 PTG.2 structure) | Raw access never gated, RCT/APT, start-up test (DR-0004 §2, §2.5, §4.1). Only Tier 1/Tier 2 work exists; the repository makes no Tier 3 claim (DR-0004 §3.3). No AIS-31 work exists. | **keep** (the "designed-for, validation deferred" wording already matches the evidence). Stretch: **defer** — no evidence or owning issue. |
| 5 | Conditioning | non-vetted CRC-32 LFSR compression, `K` = 8 (256 raw bits : one 32-bit word) (stretch: vetted conditioner if area budget allows) | DR-0004 §3.3 limits the entropy claim to the raw tap. DATA carries no full-entropy claim. Implemented generator `0x04C11DB7`, register seeded `0xFFFFFFFF`, re-seeded per 256-bit block (DR-0004 §3.1; `sim/digital-conditioner-equivalence/`). Synthesized digital section 23919.19 µm² at the 50 kHz constraint (2671 instances), of which this block is a part (`sim/digital-synthesis/`, record `20261204-043746-04e5087c`, open_pdks `f6eeac7d` off the `sim/pdk.json` pin `c6d73a35` (re-pin and re-qualification tracked by #314/#315), klt 0.10.1.dev112 / yosys 0.67+post). The register-ownership rule adds the read-strobe/address claim and the RCT/APT trip comparison to the `out_valid` path. The preceding #909 mapping (`20261203-191903-6dcb829d`, 21647.01 µm², 2400 instances) used the same yosys 0.67+post and the same off-pin open_pdks `f6eeac7d`; only the klt build differs (dev21 vs dev112). The pair therefore isolates **+10.5 % area (+2272.18 µm²) and +11.3 % instances (+271)**, attributed to the trip-predicate edit with the klt build difference as the only residual confound. The September mapping used yosys 0.69+post at the project PDK pin and is not comparable. The pre-#909 composition missed the area limit. The corrected footprint needed to assess the stretch is pending (row 7). | **keep.** Stretch: **defer to the area decision** (row 7); it cannot be evaluated until the operator chooses the area option. |
| 6 | Health tests | continuous RCT + APT on raw stream; cutoffs re-derived from sky130 corners, not copied | `C_RCT` = 81, `C_APT` = 824 at `H` = 0.5, α = 2⁻⁴⁰, `W` = 1024; exact APT degeneracy floor `H` = 0.0390625; table over an `H` grid so a measured `H` moves the cutoff by lookup (DR-0004 §2; `sim/digital-health-test-parameters/`). Values coincide with gf180-trng's because the formulas and parameters coincide; recomputed, not copied. **Conditional on row 3.** | **keep** (derived and implemented). Cutoff values **defer to #221** insofar as a changed `H` floor changes them. |
| 7 | Area | `< 0.05 mm²` | The drawn pre-#909 whole block occupied **0.126116 mm²** (378.16 × 333.5 µm, 2.522× target, `layout/trng_whole/report.json`). The digital die alone occupied 0.060050 mm² (54,877.6 µm² core, 42.6334 % utilisation, `layout/trng_digital/pnr.json`) and the sampler occupied 0.019297 mm². In #226 the 40/55/65 % digital routes occupied 0.060050 / 0.044291 / 0.037787 mm². At 65 %, the unrepaired route (#226) and the repaired route (#251) both gave a **whole-block estimate of 0.093609 mm²** (1.87× target, closing 42.7 % of the gap). The original 55/65 % routes had slew and capacitance violations. The repaired 65 % route passed both final-route limits at all 16 audited corners. The unrepaired study’s zero-overhead floor was 0.042349 mm² from the routed cells (46.1 % of target) and analog macro (38.6 %). DR-0003 §7’s 0.0026–0.0088 mm² device-count estimate covers only the array. The corrected RTL still needs a route and whole-block composition. The corrected mapping is 10.5 % larger (row 5), so the miss is robust to it: scaling the repaired 65 % route (0.037787 mm²) by the row 5 synthesized-area ratio (23919.19 / 21647.01 = 1.105) gives about 0.0418 mm² digital (0.037787 × 1.105) plus 0.019297 mm² analog, about 0.0611 mm² before composition overhead, still above 0.05 mm². The report therefore keeps Area `unmet` on the stale-route measurement (`layout/trng_whole/report.json`) and flags it as a stale route, not as `not measured`. [Unrepaired study][original-routes] · [Repaired study][repaired-routes] | **Operator decides.** See “Operator options: area” below. |
| 8 | Power | < 500 µW active; idle ≤ 200 µW worst-corner envelope, 125 °C digital term counted as a labelled extrapolation (simulation-derived, pre-layout; DR-0018) | With a 10 MHz clock (100 ns) at ff/1.98 V, the extracted `sampler_core` drew 585.3 µW at −40 °C and 602.6 µW at +125 °C. The extraction used off-pin open_pdks `f6eeac7d` (project pin `c6d73a35`; re-pin tracked by #314/#315). The absolute values use fleet model library SHA-256 `48de7c677e2c6e7d09b2559279de9f818be71010a4aa933d728eb4db3b133c84` (`pex-sampler-core/20261121-041842-fa7dd286`, corrected summary and source report). The core contains the rings, buffers and XOR tree (`design/sampler_core.spice`), so these five-rail totals already include the array. They set lower bounds of 1.17× and 1.21× the active budget for the whole block under those conditions. At 50 kHz (20 µs), PR #628 reports a cold-corner miss. The hot reading has an unresolved functional check (#865). P-1 gives both readings. The signoff report grades Power **unmet** from the cold sampler’s 577.16 µW lower bound. The complete 50 kHz rail sum is pending. The DR-0018 standby survey passed for the earlier mapping at 114.9 µW including hot-corner extrapolation. The corrected mapping gives 10.58 / 10.49 nW at TT/25 °C/1.8 V (unconstrained / 50 kHz, off-pin open_pdks `f6eeac7d` versus `c6d73a35`, synthesis record in row 5). | **Operator decides** on active power (P-1/P-2 below). #174 measures the full rail sum. **Keep** the DR-0018 standby limit. |
| 9 | Operating envelope | −40 … +125 °C; supply per device flavor (1.8 V core, 3.3 V I/O available) — confirm before ratification | Entropy source and sampler are built from the 1.8 V core pair, because sky130 ships no matched 3.3 V core N/P pair (DR-0001); PVT grids use 1.62 / 1.8 / 1.98 V (±10 %) and −40 / 27 / 125 °C (`sim/ro-array-core-combining/records/` incl. `20261008-1353{55,56,57}-847b454`; `sim/raw-bit-volume-campaign/records/20261008-135454-847b454.md`). | **keep** the temperature range. The supply wording "confirm before ratification" is discharged only by ratifying **DR-0001** (1.8 V ±10 % core); that is a clarification of the row, not a relaxation. |
| 10 | Interface | streaming, mode-selectable raw / conditioned; raw access always available and never gated | Two-path register/streaming interface, raw path never gated, latch-and-gate failure policy on the conditioned path (DR-0004 §4, §2.5 failure policy; corrected RTL tested by `digital-rtl-equivalence/20261204-043653-04e5087c`; routed functional evidence predates #909). The `out_valid` cone includes `bus_re`, `bus_addr` and the raw tap through the RCT/APT compare (DR-0004 §4.5). The only timing evidence is ABC's wire-free 4.77 ns whole-design bound, with no stated host input-arrival window. **Ratification gate:** routed input-to-`out_valid` timing across corners against a stated host input-arrival window and receiver setup budget. Time-to-first-valid derived: 0.64 ms first raw word, 25.60 ms first conditioned word (DR-0004 §6). A register read that pops the selected FIFO owns that word: the stream sees no handshake on that edge and takes the next word exactly once (DR-0004 §4.5). On an RCT/APT trip edge, a simultaneous `DATA` read returns zero and a ready receiver counts the pre-edge valid conditioned word. Register priority already gives each word to one consumer. An integration can schedule reads externally for fairness or a particular allocation. Replacing the priority rule requires an operator decision on #909. | **keep.** |

## Re-verification notes

- **R1 — rate.** DR-0003 §2 table and §3 were re-read; the 78 kbps / 50 kbps /
  `N = 4` / 19.31 µs / `H` = 0.5415 figures match the issue.
- **R2 — area.** `layout/trng_whole/report.json` gives 0.126116 mm² and a
  ratio to target of 2.522 for the historical composition. Row 7 cites the
  two digital compaction studies used to estimate a smaller footprint.
  The README row does not state whether the `< 0.05 mm²` is a
  whole-block or an array-only figure; the Chipalooza scorecard grades it
  whole-block.
- **R3 — power: the issue's 431.6 µW is not the worst array-only figure any
  more.** 431.6 µW (= 218.0 µA × 1.98 V) is the worst of DR-0003's grid. The
  later 125 °C records (`sim/ro-array-core-combining/records/20261008-135357-847b454.md`,
  issue #197) report `i_array_total` = 239.36 µA at `ff`/125 °C/1.98 V. Taking
  supply × current as DR-0003 does, that is **≈ 473.9 µW (derived here, not
  stated in the record), 94.8 % of 500 µW**, array only. The Chipalooza
  document's 431.6 µW figure and "86.3 % of the budget" therefore understate
  the array-only worst case across the full README envelope. This record does
  not edit those documents.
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

Option A-1 — **hold `< 0.05 mm²`.** Route and compose the corrected 50 kHz
mapping to measure the gap, if any. The 50 kHz synthesis record in row 5 gives 23,919.1904 µm²
of mapped cell area across 2,671 instances. The whole-block footprint
requires a new route and composition. The October compaction study (#226) tested three
utilisations on the pre-#909 design. Its best estimate was 1.87× target,
and its routed cells alone occupied 46 % of the target at that setting.
If the corrected layout also misses, #226 lists several candidates for study.
Folding the 330.96 µm-wide analog row or placing the macros side by side could
reduce the 0.029273 mm² row allowance. Other proposals include changing FIFO
depth or storage, reducing space for inter-macro lanes, supply escape and pads,
or changing `N`. FIFO or architecture changes would require a design decision
and re-verification.

Option A-2 — **amend the target with justification.** The operator would
need the corrected whole-block footprint and a rationale for the new limit
and its scope. The pre-#909 composition measured 0.126116 mm². At 65 %
utilisation, both historical digital routes gave the same re-stacked
whole-block estimate of 0.093609 mm². The final-route audit of the original
`util65` counted 1,522 max-slew and 48 max-capacitance violations. The repaired
`rep65-slew0531` had zero of each across all 16 audited corners. Only the
unrepaired study derived the 0.042349 mm² floor by adding 23,052.1 µm² of
routed cells to the analog macro at zero overhead. Neither study composed the
65 % digital macro into a whole block. The corrected design still needs its
own route and composition. [Unrepaired study][original-routes] · [Repaired study and final-route audits][repaired-routes]

[original-routes]: ../../sim/digital-floorplan-compaction/records/20261009-214736-760b4d3.md
[repaired-routes]: ../../sim/digital-repaired-compaction/records/20261010-105914-824542d.md

## Operator options: power

**P-1 — Hold the active target.** At the 50 kHz design point, PR #628 measured
577.16 µW across the extracted sampler’s five rails at ff/1.98 V/−40 °C,
with `x_snap_valid` high (1.98 V). This partition alone exceeds 500 µW.
At +125 °C the same sum was 599.62 µW, but `x_snap_valid` was only
0.000397 V where a high was expected. The hot reading cannot establish
power for a functioning sampler until #865 resolves the discrepancy.
The signoff report sums the cold run’s five extracted rail currents from the
archived [corner report](../../sim/post-layout-sampler-core/corners/ts20u-m40C-1.98V/report.json).
Both original corner reports are committed on PR #628 at `0f6bf2cc`.
#604 tracks design iteration and #174 tracks the complete block sum. The array-only
473.9 µW in R3 is context for the partition measurement. This accounting
follows the approach in gf180-trng DR-0023. [50 kHz study at its reviewed revision](https://github.com/2AMLogic/sky130-trng/blob/0f6bf2cc01e951613ad378a42277fac3930d4ceb/sim/post-layout-sampler-core/analysis/active-power-budget.md)

**P-2 — Amend the active target through a separate decision record.** The
operator would need to justify a whole-block budget at the intended sample
rate, including digital power. This record takes no position between P-1 and P-2.

DR-0018 binds the standby comparison to the labelled 125 °C extrapolation.
At ff/125 °C/1.98 V the historical survey reported 11.07 µW analog plus
103.80 µW extrapolated digital, or 114.87 µW total. The Liberty lower-bound
estimate at that corner was 38.04 µW. With that analog load the digital
term could reach 188.93 µW before the sum exceeded 200 µW. A new cell mix
needs its own corner calculation to establish where it falls in that margin.

## Consequences if ratified as proposed

- Rows 1, 4–6, 9, 10 stay as written (row 9's supply wording is clarified via
  DR-0001); the rate row is amended to 50 kbps; rows 3, 6 (cutoff values),
  and 7 remain open against #221 and the area options. Row 8 records the active
  miss and the operator’s P-1/P-2 choice.
- The Challenge #4 scorecard can then grade the rate row against 50 kbps
  without a relaxation having been made by an agent.
- `spec/porting-plan.md` §5 question 3 can be marked answered.

## Follow-up required (not done by this record)

1. On operator ratification of the rate amendment: edit `README.md`'s
   "Raw rate" row to 50 kbps (ceiling ~78 kbps noted; stretch row reworded
   per the ratified cost), and update `docs/chipalooza/challenge-4-proposal.md`
   §4 row B verdict accordingly.
2. Operator choice on area (A-1 or A-2) and on the response to the active-power miss (#604).
3. Disposition of row 3 and the row 6 cutoffs from #221.
4. Optionally correct the array-only power figure in
   `docs/chipalooza/challenge-4-proposal.md` row D to reflect R3.
