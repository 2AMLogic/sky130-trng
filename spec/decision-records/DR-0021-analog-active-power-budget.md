---
dr: DR-0021-analog-active-power-budget
title: "Analog active power at ff / 1.98 V -- the 500 uW row is not met at the Ts = 20 us study point; operator selected P-C (keep < 500 uW, investigate redesign)"
status: Accepted
date: 2026-11-21
deciders: operator (rjwalters), 2026-12-06, attended /fleet:decide round 20261206-r27 Q3 — option P-C. Study proposed by the Builder on #604.
supersedes: n/a (this record proposes a disposition for issue #604's design-iteration finding; it amends nothing by itself)
superseded_by: n/a
related: "#604 (this study), #921 (the P-C redesign sizing study), #597 (formal 12-corner PEX evidence), #174 (whole-block power), #201 (idle/leakage), DR-0003 (the N = 4 / Ts = 20 us operating point that fixes the continuous-current term), DR-0010 row 8 and R3 (the target row and the array-only near-bound already recorded), DR-0018 (the idle half of the Power row, Accepted), sim/post-layout-sampler-core/analysis/active-power-budget.md (this record's evidence base)"
---

# DR-0021: analog active power at ff / 1.98 V

## Status

- 2026-11-21: **Proposed.** Not accepted by anyone. This record measures
  nothing itself; it reduces issue #604's measurements into the options the
  operator must choose among. It edits no README row, no spec value and no
  historical verdict.
- 2026-12-06: **Accepted** (option P-C only; P-A and P-B are not adopted).
  Operator ruling: the operator chose
  option P-C: **keep the `< 500 uW` target and investigate a redesign**
  (2026-12-06, attended `/fleet:decide` round 20261206-r27, Q3). The
  `< 650 uW` allocation (P-A) is **not adopted** and no corner exception
  (P-B) is granted. The sizing study is tracked in issue
  [#921](https://github.com/2AMLogic/sky130-trng/issues/921), which stays
  open as the tracker until it reports. The README row and every spec value
  are unchanged; the four 20 us results remain recorded failures against
  `< 500 uW`.

## Context

At the two ff / 1.98 V corners studied in #604, the schematic
`sampler_core` alone exceeds the README's `< 500 uW` whole-block active
bound. At 20 us and -40 C, the schematic exceeds the bound by 19.124 uW.
The extracted leg draws a further 58.033 uW, accounting for 75.2% of its
77.157 uW excess. At +125 C the schematic excess is 69.072 uW, and the
extracted leg adds 30.544 uW (30.7% of its 99.616 uW excess).

At the 20 us sampling period in DR-0003 (Proposed), the fleet runs in
`sim/post-layout-sampler-core/corners/ts20u-*/` measured the following
totals with all four rings enabled. Section 2 of `analysis/active-power-budget.md`
gives the ring and shared-VDD currents for each total.

Both 20 us reports identify sky130A open_pdks
`f6eeac7dad085ffcc829ccfd721f7b4ce39edcf7` in `provenance.pdk.version`.
The four values below characterize that revision. The simulation harness pins
`c6d73a35f524070e85faff4a6a9eef49553ebc2b`. Applying these results to
that pin requires verifying model equivalence or rerunning both corners there.
[Cold report](../../sim/post-layout-sampler-core/corners/ts20u-m40C-1.98V/report.json),
[hot report](../../sim/post-layout-sampler-core/corners/ts20u-125C-1.98V/report.json),
[harness pin](../../sim/pdk.json).

| corner | leg | 20 us total | excess over 500 uW |
|---|---|---:|---:|
| ff / -40 C / 1.98 V | schematic | 519.1 uW | 19.1 uW |
| ff / -40 C / 1.98 V | extracted | 577.2 uW | 77.2 uW |
| ff / +125 C / 1.98 V | schematic | 569.1 uW | 69.1 uW |
| ff / +125 C / 1.98 V | extracted | 599.6 uW | 99.6 uW |

The September 100 ns records used PEX SHA-256 `2bad455e…`, ngspice 46,
and a 5 ps transient step. The 20 us runs used the re-extraction
`2aad0267…`, ngspice 47, and a 50 ps step. Reset-held totals agree within
0.54% across these configurations. This check covers only the 50–250 ns
reset window. Section 1 retains the historical budgets. Section 3 reports
a clock-rate delta only when a 100 ns fleet report at the same temperature
matches the 20 us design, PEX, model library, simulator build and requested
settings. Both 20 us reports omit the effective ngspice initialization
lines and digest. Any future delta using these reports therefore assumes
the runners applied the requested initialization.

**Low `raw_valid` reading in the hot extracted 20 us run.**
With `d` tied to `vdd` and reset released, three legs read VDD at the
35.3 us snapshot, 15 us after the capture edge. At ff / +125 C / 1.98 V
the extracted leg reads 0.000397 V (logic LOW) for `x_snap_valid`.
This deck drew 599.616 uW, 50.384 uW below the proposed 650 uW allocation.
P-A's 47.4 uW figure comes from the separate 602.6 uW maximum in #597's
100 ns extracted grid.

The snapshot has no voltage limit, so the runner reported `pass` even
at logic LOW. If the sampler lost state during the hold, it failed at
this operating point. A defect in the extracted deck could also affect
the power reading. Issue #865 tracks the cause. Until it is resolved,
the 599.616 uW measurement cannot establish a functioning worst case.

All four totals exceed 500 uW at the proposed cadence. The six DFFs share
VDD with the buffers and the XOR tree (`design/sampler_core.spice`), and
the reports give four ring-rail currents plus one shared-VDD current per
leg, so this experiment does **not** isolate the sampler bank's absolute
power; no sampler-specific figure is claimed. The budget lines at the cold
corner (schematic leg, 20 us): ring rails 173.5 uW, shared VDD
(buffers + XOR + six samplers) 345.7 uW.

Design constraints at the measured operating point:

- **Ring duty cycle.** DR-0003's
  entropy basis assumes continuously running rings accumulated over
  Ts = 20 us (`Q_array = 4 * Q_ring_loaded(20 us)` = 1.036x the
  requirement); gating rings between samples destroys the accumulation the
  min-entropy target is derived from.
- **Array size.** DR-0003 §2 gives N_min = 4 at 20 us and N_min = 1 at
  100 us. Power and
  throughput at a redesigned operating point would need verification.
- **The corner is inside the recorded envelope.** DR-0010 row 9 (DR-0010
  is `status: Proposed`) records 1.62-1.98 V and -40...+125 C as the
  envelope; ff / 1.98 V cannot be declared out of scope without amending
  that row.
- **The array-only figure already sits at 94.8 % of the budget at the hot
  corner** (DR-0010 R3: 473.9 uW array-only, ff / 125 C / 1.98 V), leaving
  26.1 uW before the remaining loads of the composed cell. (The
  array-only decks and these decks are different configurations; the
  difference between them is not a measurement of the sampler bank's
  power.) The four 20 us legs exceed 500 uW by 19.1-99.6 uW. A re-sizing
  campaign (ring stage W/L, buffer strength) that recovers that excess
  while re-clearing DR-0002's jitter basis and DR-0003's combining and
  entropy bounds is a re-derivation of the operating point, not a
  "smallest supported iteration", and no issue currently owns it. These
  numbers do not by themselves rule out a periphery-only redesign.

## Decision

**Operator selected P-C (2026-12-06); P-A and P-B are not adopted and are retained below as the options considered.** Record all four 20 us results on open_pdks
`f6eeac7d` as failures
against the README's `< 500 uW` whole-block active-power target. At
ff / 1.98 V, `sampler_core` alone exceeds that target on both the schematic
and extracted legs at -40 C and +125 C. The operator chose among the following
options; the selection is P-C.

- **P-A (unvalidated option; not adopted).** Allocate `< 650 uW` of active power to
  `sampler_core`. This would give 47.4 uW of headroom above the largest
  extracted value in #597's **100 ns** PEX grid (602.6 uW at
  ff / +125 C / 1.98 V). The cold ff / 1.98 V corner also fails at
  585.3 uW. The other ten extracted active-power rows pass.
  [Formal PEX report, run 20261121-001303-7330672](../../sim/pex-sampler-core/runs/20261121-001303-7330672/pex-report.json)

  The formal run used extracted netlist `6caa0363…` with quasi-static
  lumped RC and vertical-overlap coupling only. Every device body had a
  DC path (zero unbiased bodies) without a synthesized body tie.
  [Extraction and body-bias disclosures](../../sim/pex-sampler-core/records/20261121-001303-7330672.md)

  The **20 us** runs used extracted netlist `2aad0267…` and measured
  599.6 uW at the hot corner. Only two corners have been measured at
  20 us. To support P-A, establish the maximum across the operating envelope by
  measurement or a validated bound. Justify the allowance with quantified
  uncertainty or an independently derived partition budget, and account
  for the remaining whole-block loads in #174. The market review found
  no comparable active-partition benchmark for 650 uW.
- **P-B (corner exceptions; not adopted).** Retain `< 500 uW` with exceptions at the
  two measured ff / 1.98 V corners. Both lie inside the stated envelope,
  so an exception needs an independent operating requirement or a
  justified change to that envelope. Even the hot array-only figure
  (473.9 uW) leaves only 26.1 uW for the remaining loads.
- **P-C (SELECTED 2026-12-06; tracked in #921): open a re-derivation campaign** (ring/buffer sizing against
  DR-0002/DR-0003 bases) targeting recovery of the 19.1-99.6 uW excess. Cost: a
  multi-issue campaign re-opening the DR-0002/DR-0003 basis measurements; no
  guarantee of success (the hot array-only figure leaves 26.1 uW of
  headroom before the remaining loads).

P-A was not selected, so the following applies only if a later decision
reopens it: record the analog allocation explicitly in
the spec and Chipalooza proposal. Updating the README whole-block figure
requires the whole-block evidence from #174 and a separate decision.

## Consequences if P-A were ever ratified (not selected; retained for reference)

- Any amended analog figure applies to the sampler_core partition.
- The two ff / 1.98 V rows of #597's PEX grid and of the committed
  post-layout controls remain recorded failures against `< 500 uW`; the
  spec change is forward-looking only.
- #174's whole-block characterization gains a stated analog-partition
  allocation to compare with the digital and other loads.
- Silicon characterization (DR-0014) must re-measure the same budget
  lines; the simulation-derived figures stay provisional until then.

## Follow-up required (not done by this record)

0. Run the redesign sizing study in [#921](https://github.com/2AMLogic/sky130-trng/issues/921)
   under P-C. The `< 500 uW` target stays in force until that study reports
   and a separate decision says otherwise.

1. Collect the two short 100 ns fleet controls and regenerate the clock-rate
   comparison for the operator’s choice among P-A / P-B / P-C.
2. On P-A: document the scope and basis of the analog allocation. Revisit
   whole-block power when #174 lands.
3. Resolve the `x_snap_valid` anomaly (#865) before relying on 599.6 uW.
4. #597 keeps ownership of the formal 12-corner PEX table this study's
   ff / 1.98 V rows slot into.
