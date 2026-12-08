# Work Plan

This backlog snapshot is generated from GitHub labels.

<!-- guide:plan-body:start -->
_Generated: 2026-12-07T03:06:18Z (snapshot; compare against live labels)_
## Operator Attention: Merge-Risk-Hold Pileup

Judge-approved PRs under a hold (`loom:blocked` or `loom:operator`) — a human merge decision, or the prerequisite shown, is missing.

- **#612**: sim/area-limiter-study: measure FIFO storage and compare whole-block floorplans *(held: champion ratification hold)*

## Very Important

`loom:very-important` (one counts per workspace); every stage takes these first.

- **#307**: Run and record the 12-point coupled whole-block PVT matrix on the klt batch fleet *(held)*

## Important

`loom:important`; taken before unlabelled work.

- **#174**: Whole-block characterization: post-layout PVT, dynamic power and IR evidence *(held)*
- **#308**: Whole-block static IR and digital dynamic power: replace assumed loads with measured per-supply currents (follow-up of #174) *(held)*
- **#314**: Re-pin open_pdks to f6eeac7 (ciel) — fleet retires volare c6d73a3
- **#372**: Move the layout klt pin (pdk-nightly.yml, pdk.json, REPRODUCE.md) to klayout-tools 0.8.0 *(held)*
- **#381**: verify-whole: adapt the whole-block harness to klayout-tools 0.8.0 VNB handling
- **#383**: pdk-nightly is red *(held)*
- **#702**: Route and electrically verify the production depth-2 digital macro, including functional and SDF replay *(held)*
- **#862**: Re-realise the gate model so a d_genlut cannot lose a transition under the coupled solver (follow-up of #853)
- **#865**: sim: x_snap_valid reads logic LOW at ff/+125C/1.98V extracted in Ts=20us sampler_core run (root cause)

## Ready

Human-approved issues (`loom:issue`) ready for implementation — excluding held (`loom:blocked`/`loom:operator`/`loom:frozen`), `loom:building`, and issues with an open linked PR (native admission `OPEN_PR`; listed under Issues with Open PRs).

- **#865**: sim: x_snap_valid reads logic LOW at ff/+125C/1.98V extracted in Ts=20us sampler_core run (root cause)

## Issues with Open PRs (Not Dispatchable)

`loom:issue` issues an open linked PR already holds — native admission would refuse them (`OPEN_PR`); listed with the PR and its stage, not counted above.

_None._

## In Progress

Issues currently being built (`loom:building`).

- **#221**: Decision record request: local mismatch can cap tt raw-bit H below DR-0004's 0.5 floor; adjacent rings approach 1:1
- **#230**: CI: guard that every test_*.py is wired into a CI workflow and path filter
- **#314**: Re-pin open_pdks to f6eeac7 (ciel) — fleet retires volare c6d73a3
- **#371**: Regenerate composite layout cells, trng_digital/trng_whole and pex libraries under klayout-tools 0.8.0
- **#381**: verify-whole: adapt the whole-block harness to klayout-tools 0.8.0 VNB handling
- **#599**: Area row (< 0.05 mm2): measure each structural option DR-0010 names, starting from the repaired 65 % floorplan, and find what limits the layout
- **#600**: Raw rate row (> 1 Mbps): evidence study of sample-before-combine and higher-jitter ring options against the rate, power and area rows
- **#679**: Two more stale klt-pin/verb-availability prose claims survive #674 (pdk-nightly.yml comment, signoff/README.md attest note)
- **#692**: corner-run repo_state() reports dirty: false when git status cannot run, and mint_record has no working-tree disclosure
- **#708**: Committed sim evidence records carry AWS instance/AMI identifiers; two EE-key ratification passes paused on an unnamed 'disclosure issue' in simulation metadata
- **#749**: ro_array_core recipe no longer rebuilds: 0.8.0 leaf regens moved the taps its declared ports name (compose-cell --check red)
- **#767**: Remove the unconditional equivalence claim from RTL-cosim reports
- **#796**: Remove the Vth-drift replay fallback that masks a mismatched response digest
- **#862**: Re-realise the gate model so a d_genlut cannot lose a transition under the coupled solver (follow-up of #853)
- **#909**: Always-ready streaming receiver loses words when the selected FIFO starts empty
- **#921**: Sampler core power: sizing study to meet the <500 µW whole-block target at ff / 1.98 V
- **#928**: Consolidate the sim-side library-seam probes onto design/_test_check.py: five hand-rolled import collectors and three by-path needle lists that disagree on the same re-fork
- **#929**: Drop the duplicate scratch render from the characterization CI gate
- **#930**: Consolidate the fleet job-id readers: write_corner_bundle labels a 9-shard fleet run "local (single-unit reference run)", so 6 of its 7 callers discard its return and re-derive

## PRs Awaiting Review

PRs waiting on Judge (`loom:review-requested`).

- **#903**: feat(signoff): make routine item-7 freshness drift advisory between milestones *(held)*
- **#924**: fix: require all three netlist digests to agree in Vth-drift replay
- **#925**: docs: add sim evidence rule to omit instance IDs and client paths
- **#926**: feat(sim): sampler-core sizing study, finalists measured at ff/1.98 V
- **#931**: ci: update the nightly grader reference and simplify the characterization gate
- **#932**: refactor(test): consolidate the sim-side library-seam probes into design/_test_check.py
- **#933**: refactor(sim): consolidate the fleet job-id readers

## Approved (Awaiting Merge)

PRs that passed review (`loom:pr`); unmarked PRs are queued for Champion auto-merge, PRs marked `*(held …)*` are not (the hold decides).

- **#388**: fix(verify): strip klt 0.8.0 VNB from abstracted stubs, regenerate whole-block evidence
- **#612**: sim/area-limiter-study: measure FIFO storage and compare whole-block floorplans — closes #599 *(held: champion ratification hold)*
- **#684**: docs(signoff): drop the rottable grader-pin value from the pdk-nightly.yml cross-reference — closes #679

## Proposed

Issues carrying `loom:curated`.

- **#5**: Champion: Merge-Risk Hold Digest *(curated)* *(held)*
- **#174**: Whole-block characterization: post-layout PVT, dynamic power and IR evidence *(curated)* *(held)*
- **#221**: Decision record request: local mismatch can cap tt raw-bit H below DR-0004's 0.5 floor; adjacent rings approach 1:1 *(curated)*
- **#230**: CI: guard that every test_*.py is wired into a CI workflow and path filter *(curated)*
- **#289**: Extend seeded transistor raw-bit model cross-checks beyond nominal PVT *(curated)* *(held)*
- **#307**: Run and record the 12-point coupled whole-block PVT matrix on the klt batch fleet *(curated)* *(held)*
- **#314**: Re-pin open_pdks to f6eeac7 (ciel) — fleet retires volare c6d73a3 *(curated)*
- **#347**: Adopt the common artifact store for sim evidence (manifests in git, bytes via klt artifact) *(curated)* *(held)*
- **#371**: Regenerate composite layout cells, trng_digital/trng_whole and pex libraries under klayout-tools 0.8.0 *(curated)*
- **#381**: verify-whole: adapt the whole-block harness to klayout-tools 0.8.0 VNB handling *(curated)*
- **#596**: Whole-block PVT (DR-0017 option b): build the coupled analog + gate-model deck and measure one fleet run to size the 12-point matrix *(curated)* *(held)*
- **#599**: Area row (< 0.05 mm2): measure each structural option DR-0010 names, starting from the repaired 65 % floorplan, and find what limits the layout *(curated)*
- **#600**: Raw rate row (> 1 Mbps): evidence study of sample-before-combine and higher-jitter ring options against the rate, power and area rows *(curated)*
- **#679**: Two more stale klt-pin/verb-availability prose claims survive #674 (pdk-nightly.yml comment, signoff/README.md attest note) *(curated)*
- **#692**: corner-run repo_state() reports dirty: false when git status cannot run, and mint_record has no working-tree disclosure *(curated)*
- **#708**: Committed sim evidence records carry AWS instance/AMI identifiers; two EE-key ratification passes paused on an unnamed 'disclosure issue' in simulation metadata *(curated)*
- **#749**: ro_array_core recipe no longer rebuilds: 0.8.0 leaf regens moved the taps its declared ports name (compose-cell --check red) *(curated)*
- **#767**: Remove the unconditional equivalence claim from RTL-cosim reports *(curated)*
- **#771**: 7.digital SDF evidence re-mint is blocked: empty-artifact staging and the post-#347 citation scheme *(curated)* *(held)*
- **#773**: Infra: host defaults.json (208 KB) breaks loom_resolve_config's jq merge with E2BIG *(curated)* *(held)*
- **#796**: Remove the Vth-drift replay fallback that masks a mismatched response digest *(curated)*
- **#857**: Resolve scoped netlist paths in synthesize-and-verify.py with the host klt *(curated)* *(held)*
- **#862**: Re-realise the gate model so a d_genlut cannot lose a transition under the coupled solver (follow-up of #853) *(curated)*
- **#865**: sim: x_snap_valid reads logic LOW at ff/+125C/1.98V extracted in Ts=20us sampler_core run (root cause) *(curated)*
- **#909**: Always-ready streaming receiver loses words when the selected FIFO starts empty *(curated)*
- **#921**: Sampler core power: sizing study to meet the <500 µW whole-block target at ff / 1.98 V *(curated)*

## Proposed (Architect / Hermit)

- **#470**: Consolidate the eight hand-rolled SPICE continuation-line folders: three behaviours for the same input across layout and sim scripts *(hermit)* *(held)*
- **#495**: Continue the #173 seam: move ~500 lines of PDK-free verdict logic out of verify-whole.py into verify_whole_lib.py *(hermit)* *(held)*
- **#927**: Drop the repo-owned generate-agents-md.sh generator: resync now delivers .loom/AGENTS.md in a format the fork cannot reproduce *(hermit)* *(held)*

## Epics

- **#3**: Track the gap to T1 sim-validated / bronze (klayout-tools design-evidence tiers) *(held)*
- **#170**: Whole-block integration: compose analog+digital GDS, block DRC/LVS and post-layout PVT (remaining #18 AC3) *(held)*

## Backlog Balance

| Bucket | Count |
|------|-------|
| Operator merge-risk holds | 1 |
| Very important | 1 |
| Important | 9 |
| Ready (`loom:issue`, net of holds/building/open-linked-PRs) | 1 |
| In Progress (`loom:building`) | 19 |
| Held, no other bucket | 14 |
| PRs awaiting review | 7 |
| Approved PRs awaiting merge | 3 |
| Curated | 26 |
| Architect / Hermit proposals | 3 |
| Active epics | 2 |
<!-- guide:plan-body:end -->
