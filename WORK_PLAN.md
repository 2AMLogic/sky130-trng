# Work Plan

This backlog snapshot is generated from GitHub labels.

<!-- guide:plan-body:start -->
_Generated: 2026-12-25T15:46:10Z (snapshot; compare against live labels)_
## Operator Attention: Merge-Risk-Hold Pileup

Judge-approved PRs under a hold (`loom:blocked` or `loom:operator`) — a human merge decision, or the prerequisite shown, is missing.

- **#988**: feat(layout): recompose the two-word whole block and measure its drawn area *(held: champion critical-file hold)*

## Very Important

`loom:very-important` (one counts per workspace); every stage takes these first.

- **#307**: Run and record the 12-point coupled whole-block PVT matrix on the klt batch fleet

## Important

`loom:important`; taken before unlabelled work.

- **#174**: Whole-block characterization: post-layout PVT, dynamic power and IR evidence *(held)*
- **#308**: Whole-block static IR and digital dynamic power: replace assumed loads with measured per-supply currents (follow-up of #174) *(held)*
- **#314**: Re-pin open_pdks to f6eeac7 (ciel) — fleet retires volare c6d73a3
- **#703**: Recompose the whole block with the verified two-word FIFO macro and measure its drawn area

## Ready

Human-approved issues (`loom:issue`) ready for implementation — excluding held (`loom:blocked`/`loom:operator`/`loom:frozen`), `loom:building`, and issues with an open linked PR (native admission `OPEN_PR`; listed under Issues with Open PRs).

- **#600**: Raw rate row (> 1 Mbps): evidence study of sample-before-combine and higher-jitter ring options against the rate, power and area rows

## Issues with Open PRs (Not Dispatchable)

`loom:issue` issues an open linked PR already holds — native admission would refuse them (`OPEN_PR`); listed with the PR and its stage, not counted above.

_None._

## In Progress

Issues currently being built (`loom:building`).

- **#221**: Decision record request: local mismatch can cap tt raw-bit H below DR-0004's 0.5 floor; adjacent rings approach 1:1
- **#230**: CI: guard that every test_*.py is wired into a CI workflow and path filter
- **#314**: Re-pin open_pdks to f6eeac7 (ciel) — fleet retires volare c6d73a3
- **#599**: Area row (< 0.05 mm2): measure each structural option DR-0010 names, starting from the repaired 65 % floorplan, and find what limits the layout
- **#703**: Recompose the whole block with the verified two-word FIFO macro and measure its drawn area
- **#749**: ro_array_core recipe no longer rebuilds: 0.8.0 leaf regens moved the taps its declared ports name (compose-cell --check red)
- **#767**: Remove the unconditional equivalence claim from RTL-cosim reports
- **#909**: Always-ready streaming receiver loses words when the selected FIFO starts empty

## PRs Awaiting Review

PRs waiting on Judge (`loom:review-requested`).

_None._

## Approved (Awaiting Merge)

PRs that passed review (`loom:pr`); unmarked PRs are queued for Champion auto-merge, PRs marked `*(held …)*` are not (the hold decides).

- **#988**: feat(layout): recompose the two-word whole block and measure its drawn area — closes #703 *(held: champion critical-file hold)*

## Proposed

Issues carrying `loom:curated`.

- **#174**: Whole-block characterization: post-layout PVT, dynamic power and IR evidence *(curated)* *(held)*
- **#221**: Decision record request: local mismatch can cap tt raw-bit H below DR-0004's 0.5 floor; adjacent rings approach 1:1 *(curated)*
- **#230**: CI: guard that every test_*.py is wired into a CI workflow and path filter *(curated)*
- **#307**: Run and record the 12-point coupled whole-block PVT matrix on the klt batch fleet *(curated)*
- **#314**: Re-pin open_pdks to f6eeac7 (ciel) — fleet retires volare c6d73a3 *(curated)*
- **#347**: Adopt the common artifact store for sim evidence (manifests in git, bytes via klt artifact) *(curated)* *(held)*
- **#599**: Area row (< 0.05 mm2): measure each structural option DR-0010 names, starting from the repaired 65 % floorplan, and find what limits the layout *(curated)*
- **#600**: Raw rate row (> 1 Mbps): evidence study of sample-before-combine and higher-jitter ring options against the rate, power and area rows *(curated)*
- **#611**: Compose and verify the compacted two-word digital macro with the folded F1 sampler as a whole block *(curated)* *(held)*
- **#703**: Recompose the whole block with the verified two-word FIFO macro and measure its drawn area *(curated)*
- **#749**: ro_array_core recipe no longer rebuilds: 0.8.0 leaf regens moved the taps its declared ports name (compose-cell --check red) *(curated)*
- **#767**: Remove the unconditional equivalence claim from RTL-cosim reports *(curated)*
- **#909**: Always-ready streaming receiver loses words when the selected FIFO starts empty *(curated)*
- **#921**: Sampler core power: sizing study to meet the <500 µW whole-block target at ff / 1.98 V *(curated)* *(held)*

## Proposed (Architect / Hermit)

_None._

## Epics

- **#3**: Track the gap to T1 sim-validated / bronze (klayout-tools design-evidence tiers) *(held)*
- **#170**: Whole-block integration: compose analog+digital GDS, block DRC/LVS and post-layout PVT (remaining #18 AC3) *(held)*

## Backlog Balance

| Bucket | Count |
|------|-------|
| Operator merge-risk holds | 1 |
| Very important | 1 |
| Important | 4 |
| Ready (`loom:issue`, net of holds/building/open-linked-PRs) | 1 |
| In Progress (`loom:building`) | 8 |
| Held, no other bucket | 7 |
| PRs awaiting review | 0 |
| Approved PRs awaiting merge | 1 |
| Curated | 14 |
| Architect / Hermit proposals | 0 |
| Active epics | 2 |
<!-- guide:plan-body:end -->
