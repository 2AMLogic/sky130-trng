# Work Plan

This backlog snapshot is generated from GitHub labels.

<!-- guide:plan-body:start -->
_Generated: 2026-12-24T04:05:50Z (snapshot; compare against live labels)_
## Operator Attention: Merge-Risk-Hold Pileup

Judge-approved PRs under a hold (`loom:blocked` or `loom:operator`) — a human merge decision, or the prerequisite shown, is missing.

- **#620**: feat(sim): raw-rate row options evidence -- sample-before-combine and 3-inversion ring study *(held: champion merge-risk hold)*
- **#878**: fix(gate-model): emit one delay per primitive so a gate cannot lose a transition under the coupled solver *(held)*

## Very Important

`loom:very-important` (one counts per workspace); every stage takes these first.

- **#307**: Run and record the 12-point coupled whole-block PVT matrix on the klt batch fleet *(held)*
- **#862**: Re-realise the gate model so a d_genlut cannot lose a transition under the coupled solver (follow-up of #853)

## Important

`loom:important`; taken before unlabelled work.

- **#174**: Whole-block characterization: post-layout PVT, dynamic power and IR evidence *(held)*
- **#308**: Whole-block static IR and digital dynamic power: replace assumed loads with measured per-supply currents (follow-up of #174) *(held)*
- **#314**: Re-pin open_pdks to f6eeac7 (ciel) — fleet retires volare c6d73a3
- **#702**: Route and electrically verify the production depth-2 digital macro, including functional and SDF replay
- **#703**: Recompose the whole block with the verified two-word FIFO macro and measure its drawn area *(held)*

## Ready

Human-approved issues (`loom:issue`) ready for implementation — excluding held (`loom:blocked`/`loom:operator`/`loom:frozen`), `loom:building`, and issues with an open linked PR (native admission `OPEN_PR`; listed under Issues with Open PRs).

- **#470**: Move the remaining SPICE continuation folders onto join_continuations and fix its comment-line token loss
- **#609**: Fold sampler_core's sampler bank into two rows of three (F1) and re-verify the cell

## Issues with Open PRs (Not Dispatchable)

`loom:issue` issues an open linked PR already holds — native admission would refuse them (`OPEN_PR`); listed with the PR and its stage, not counted above.

- **#862**: Re-realise the gate model so a d_genlut cannot lose a transition under the coupled solver (follow-up of #853) — open PR #878 (held)

## In Progress

Issues currently being built (`loom:building`).

- **#221**: Decision record request: local mismatch can cap tt raw-bit H below DR-0004's 0.5 floor; adjacent rings approach 1:1
- **#230**: CI: guard that every test_*.py is wired into a CI workflow and path filter
- **#314**: Re-pin open_pdks to f6eeac7 (ciel) — fleet retires volare c6d73a3
- **#495**: Continue the #173 seam: move ~500 lines of PDK-free verdict logic out of verify-whole.py into verify_whole_lib.py
- **#599**: Area row (< 0.05 mm2): measure each structural option DR-0010 names, starting from the repaired 65 % floorplan, and find what limits the layout
- **#600**: Raw rate row (> 1 Mbps): evidence study of sample-before-combine and higher-jitter ring options against the rate, power and area rows
- **#702**: Route and electrically verify the production depth-2 digital macro, including functional and SDF replay
- **#749**: ro_array_core recipe no longer rebuilds: 0.8.0 leaf regens moved the taps its declared ports name (compose-cell --check red)
- **#767**: Remove the unconditional equivalence claim from RTL-cosim reports
- **#909**: Always-ready streaming receiver loses words when the selected FIFO starts empty
- **#969**: Move ci.yml's 506-line per-suite comment header into test docstrings, keeping a short policy header

## PRs Awaiting Review

PRs waiting on Judge (`loom:review-requested`).

- **#972**: refactor(layout): move PDK-free verdict logic into verify_whole_lib

## Approved (Awaiting Merge)

PRs that passed review (`loom:pr`); unmarked PRs are queued for Champion auto-merge, PRs marked `*(held …)*` are not (the hold decides).

- **#620**: feat(sim): raw-rate row options evidence -- sample-before-combine and 3-inversion ring study *(held: champion merge-risk hold)*
- **#878**: fix(gate-model): emit one delay per primitive so a gate cannot lose a transition under the coupled solver — closes #862 *(held)*

## Proposed

Issues carrying `loom:curated`.

- **#174**: Whole-block characterization: post-layout PVT, dynamic power and IR evidence *(curated)* *(held)*
- **#221**: Decision record request: local mismatch can cap tt raw-bit H below DR-0004's 0.5 floor; adjacent rings approach 1:1 *(curated)*
- **#230**: CI: guard that every test_*.py is wired into a CI workflow and path filter *(curated)*
- **#307**: Run and record the 12-point coupled whole-block PVT matrix on the klt batch fleet *(curated)* *(held)*
- **#314**: Re-pin open_pdks to f6eeac7 (ciel) — fleet retires volare c6d73a3 *(curated)*
- **#347**: Adopt the common artifact store for sim evidence (manifests in git, bytes via klt artifact) *(curated)* *(held)*
- **#470**: Move the remaining SPICE continuation folders onto join_continuations and fix its comment-line token loss *(curated)*
- **#599**: Area row (< 0.05 mm2): measure each structural option DR-0010 names, starting from the repaired 65 % floorplan, and find what limits the layout *(curated)*
- **#600**: Raw rate row (> 1 Mbps): evidence study of sample-before-combine and higher-jitter ring options against the rate, power and area rows *(curated)*
- **#609**: Fold sampler_core's sampler bank into two rows of three (F1) and re-verify the cell *(curated)*
- **#702**: Route and electrically verify the production depth-2 digital macro, including functional and SDF replay *(curated)*
- **#749**: ro_array_core recipe no longer rebuilds: 0.8.0 leaf regens moved the taps its declared ports name (compose-cell --check red) *(curated)*
- **#767**: Remove the unconditional equivalence claim from RTL-cosim reports *(curated)*
- **#771**: 7.digital SDF evidence re-mint is blocked: empty-artifact staging and the post-#347 citation scheme *(curated)* *(held)*
- **#862**: Re-realise the gate model so a d_genlut cannot lose a transition under the coupled solver (follow-up of #853) *(curated)*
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
| Operator merge-risk holds | 2 |
| Very important | 2 |
| Important | 5 |
| Ready (`loom:issue`, net of holds/building/open-linked-PRs) | 2 |
| In Progress (`loom:building`) | 11 |
| Held, no other bucket | 8 |
| PRs awaiting review | 1 |
| Approved PRs awaiting merge | 2 |
| Curated | 17 |
| Architect / Hermit proposals | 0 |
| Active epics | 2 |
<!-- guide:plan-body:end -->
