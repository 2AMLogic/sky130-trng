---
dr: DR-0021-analog-active-power-budget
title: "Analog active power at ff / 1.98 V -- the 500 uW row is not met at the Ts = 20 us study point; operator selected P-C (keep < 500 uW, investigate redesign)"
status: Accepted
date: 2026-11-21
deciders: operator (rjwalters), 2026-12-06, attended /fleet:decide round 20261206-r27 Q3 — option P-C. Study proposed by the Builder on #604.
supersedes: n/a (the operator retained the existing whole-block target)
superseded_by: n/a
related: "#604 (this study), #921 (the P-C redesign sizing study), #597 (formal 12-corner PEX evidence), #174 (whole-block power), #201 (idle/leakage), DR-0003 (the N = 4 / Ts = 20 us operating point that fixes the continuous-current term), DR-0010 row 8 and R3 (the target row and the array-only near-bound already recorded), DR-0018 (the idle half of the Power row, Accepted), sim/post-layout-sampler-core/analysis/active-power-budget.md (this record's evidence base), #865 (the low raw_valid reading in the hot extracted 20 us run, resolved as a PEX port rename), #942 (the descriptor correction)"
---

# DR-0021: analog active power at ff / 1.98 V

## Status

- 2026-11-21: **Proposed.** The original study used the measurements
  from #604 to present three options to the operator.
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
- 2026-12-07: **Accepted**, unchanged. Evidence note for
  [#865](https://github.com/2AMLogic/sky130-trng/issues/865): the low
  `raw_valid` reading in the hot extracted 20 us run is a port rename in
  the committed PEX library, not a sampler failure. 599.6 uW is a
  measurement of a functioning hot-corner extracted circuit and stays a
  recorded failure against `< 500 uW`. No option changes.
- 2026-12-19: **Accepted**, unchanged; the G+X candidate is measured.
  Operator ruling (attended `/fleet:decide` round `decide-20261219T142700Z`,
  `d19-w7-f5`): keep the `< 500 uW` target and fund the G+X layout,
  extraction and measurement. The
  [measured record](../../sim/sampler-core-sizing-study/records/20261219-225248-7bc37a8a.md)
  lays X out beside the committed cells (DRC-clean, LVS-matching) and
  measures the candidate on its own extraction: 448.3 uW at -40 C and
  475.2 uW at +125 C, against a control re-run the same day at 566.5 /
  590.7 uW. The extracted core alone is under 500 uW at both temperatures
  and leaves 51.7 / 24.8 uW for the digital section and every other load;
  at +125 C that sits inside DR-0018's standby bracket for the digital
  section alone, and no digital switching power is measured (#308), so a
  whole-block pass is neither demonstrated nor excluded. The candidate's
  loaded-ring period at the entropy corner is the control's to 0.013 %;
  raw-bit entropy remains open. The README row and every spec value are
  unchanged: the committed design is untouched, adopting the candidate is a
  new operator decision, and the four 20 us results of 2026-12-07 stay
  recorded failures against `< 500 uW`.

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

The September 100 ns records used open_pdks `c6d73a35`, PEX SHA-256
`2bad455e…`, ngspice 46 and a 5 ps transient step. The 20 us runs used
open_pdks `f6eeac7d`, the re-extraction `2aad0267…`, ngspice 47 and a
50 ps step. Across these configurations the reset-held totals differ by
0.02–0.54% in the 50–250 ns window. Section 1 retains the historical
budgets. Section 3 reports
a clock-rate delta only when a 100 ns fleet report at the same temperature
matches the 20 us design, PEX, model library, simulator build and requested
settings. Both 20 us reports omit the effective ngspice initialization
lines and digest. Any future delta using these reports therefore assumes
the runners applied the requested initialization.

**Low `raw_valid` reading in the hot extracted 20 us run (resolved, #865).**
With `d` tied to `vdd` and reset released, three legs read VDD at the
35.3 us snapshot, 15 us after the capture edge. At ff / +125 C / 1.98 V
the extracted leg reads 0.000397 V (logic LOW) for `x_snap_valid`.
This deck drew 599.616 uW, 50.384 uW below the proposed 650 uW allocation.
P-A's 47.4 uW figure comes from the separate 602.6 uW maximum in #597's
100 ns extracted grid.

The LOW is a sample of the combining node `xo`, not of the `vdd`-tied
sampler. `layout/pex-sampler-core/pex.json` names six extractor nets by
explicit, order-sensitive `$N` aliases; four of them have disagreed with
`layout/sampler_core/lvs.json`, the match record they were built from, since
the cell chain was regenerated (`3588d770`), and the re-extraction of #184
carried the stale table into `sampler_core_pex.spice` (`2aad0267...`). By
connectivity of that library the sampler whose input is `xo` drives the port
named `raw_valid`, and the `vdd`-tied sampler drives the port named
`ring_bit1`, which read 1.98 V in both extracted reports. A single-corner
probe of PR #628's own hot deck, run locally on the same open_pdks revision
and reproducing all 74 archived cards to the last digit, traced both
samplers' master and slave nodes
([probe](../../sim/post-layout-sampler-core/corners/ts20u-125C-1.98V-probe/README.md)).
Reset never re-asserted at either latch. The `vdd`-tied sampler captured VDD
at the 320 ns edge and held it to the snapshot. The `xo` sampler captured a
LOW at the 20.32 us edge and held it unchanged to the snapshot. Nothing is
lost across the hold at the maximum-leakage corner.

599.616 uW therefore characterizes a functioning hot-corner extracted
circuit on open_pdks `f6eeac7d`: port names do not change the circuit or its
rail currents. It remains a recorded failure against `< 500 uW`. The two
`*_snap_valid` snapshots carry VDD +/- 50 mV limits in the 20 us request
generator, and the archived LOW fails them under `klt sim`'s evaluator; the
archived reports passed only because no card carried a limit. Extracted-leg
readings of `raw_bit`, `raw_valid`, `ring_bit1` and `ring_bit2` from that
library stay misnamed until the descriptor is corrected
([#942](https://github.com/2AMLogic/sky130-trng/issues/942)); the tool-side
need is klayout-tools#9334.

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
- **Redesign baseline.** At ff / +125 C / 1.98 V the standalone array
  averaged 473.9 uW over 60–200 ns (DR-0010 R3). Its distance to 500 uW
  was 26.1 uW. The assembled `sampler_core` presents different loads.
  Its five schematic rails averaged 569.072 uW over 20.32–40.32 us at
  the same corner, giving a margin of −69.072 uW before digital power.
  The assembled schematic and extracted measurements at both temperatures
  are the baselines for the sizing study in #921.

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
  20 us. P-A lacked a functioning envelope maximum at 20 us and an
  independently justified allowance for the analog partition. The market
  review found no comparable active-partition benchmark for 650 uW. The
  gf180 port also retained the whole-block target after a measured miss.
  [gf180-trng DR-0023](https://github.com/2AMLogic/gf180-trng/blob/4d5276a113023880af973ca4394e21f33d2f50ad/spec/decision-records/DR-0023-power-rollup-digital-term-becomes-measured-gate-level-power.md)
- **P-B (corner exceptions; not adopted).** Retain `< 500 uW` with exceptions at the
  two measured ff / 1.98 V corners. Both lie inside the stated envelope,
  and the operator retained both in the power requirement.
- **P-C (selected 2026-12-06).** Use the assembled core's rail measurements
  to size redesign candidates. The extracted core alone exceeds 500 uW by
  77.157 uW at −40 C and 99.616 uW at +125 C. A whole-block pass must also
  cover the remaining loads. The sizing study will check candidate power,
  DR-0002 jitter and DR-0003 combining and entropy at the relevant corners.
  [Sizing study #921](https://github.com/2AMLogic/sky130-trng/issues/921)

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

1. Run the P-C sizing study against the strict `< 500 uW` whole-block
   target in [#921](https://github.com/2AMLogic/sky130-trng/issues/921).
   The study reported on 2026-12-07 and its G+X candidate was measured on
   the candidate's own extraction on 2026-12-19; the whole-block verdict
   waits on the digital section's switching power (#308) and the
   disposition of the measured limit returns to the operator.
2. Collect the two matched 100 ns controls at ff / 1.98 V, −40 C and
   +125 C, and regenerate the clock-rate deltas for
   [#604](https://github.com/2AMLogic/sky130-trng/issues/604).
3. Resolve the `x_snap_valid` anomaly (#865) before relying on 599.6 uW.
   Done 2026-12-07: the LOW is a PEX port rename, the circuit functioned,
   and 599.6 uW stands. The descriptor correction is tracked in #942.
4. #597 keeps ownership of the formal 12-corner PEX table this study's
   ff / 1.98 V rows slot into.
