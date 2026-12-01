# Work Plan

This roadmap is generated from the current GitHub label state.

<!-- guide:plan-body:start -->
_Generated: 2026-12-01T01:10:31Z (snapshot; compare against live labels)_
## Operator Attention: Merge-Risk-Hold Pileup

Judge-approved PRs under a hold (`loom:blocked` or `loom:operator`) — a human merge decision, or the prerequisite shown, is missing.

- **#524**: docs(signoff): pin the t1-report regeneration command to klayout-tools 0.8.0 *(held: champion ratification hold)*
- **#612**: sim/area-limiter-study: measure the area row's structural options (FIFO storage leads at 47.5%, best combination 0.0607 mm2) *(held: champion ratification hold)*
- **#620**: feat(sim): raw-rate row options evidence -- sample-before-combine and 3-inversion ring study *(held: champion ratification hold)*
- **#628**: sim: measured sampler_core active-power budget at Ts=20us; DR-0021 corrected to measured values *(held: The two 100 ns controls for #604 need a fleet worker provisioned with the batch-runner-submit AWS profile.)*
- **#711**: feat(digital): two-word FIFOs with RTL and mapped-netlist equivalence evidence *(held: champion ratification hold)*
- **#810**: docs: record generate-agents-md.sh pin as permanent, repo-owned *(held: champion ratification hold)*
- **#868**: chore: resync installed Loom surfaces to 0.20.62, adding the docs-only fast-path siblings *(held: champion merge-risk hold)*

## Very Important

`loom:very-important` (one counts per workspace); every stage takes these first.

- **#307**: Run and record the 12-point coupled whole-block PVT matrix on the klt batch fleet *(held)*

## Important

`loom:important`; taken before unlabelled work.

- **#174**: Whole-block characterization: post-layout PVT, dynamic power and IR evidence *(held)*
- **#308**: Whole-block static IR and digital dynamic power: replace assumed loads with measured per-supply currents (follow-up of #174) *(held)*
- **#314**: Re-pin open_pdks to f6eeac7 (ciel) — fleet retires volare c6d73a3
- **#372**: Move the layout klt pin (pdk-nightly.yml, pdk.json, REPRODUCE.md) to klayout-tools 0.8.0 *(held)*
- **#383**: pdk-nightly is red *(held)*

## Ready

Human-approved issues (`loom:issue`) ready for implementation — excluding held (`loom:blocked`/`loom:operator`/`loom:frozen`), `loom:building`, and issues with an open linked PR (native admission `OPEN_PR`; listed under Issues with Open PRs).

_None._

## Issues with Open PRs (Not Dispatchable)

`loom:issue` issues an open linked PR already holds — native admission would refuse them (`OPEN_PR`); listed with the PR and its stage, not counted above.

- **#230**: CI: guard that every test_*.py is wired into a CI workflow and path filter — open PR #231 (draft)
- **#314**: Re-pin open_pdks to f6eeac7 (ciel) — fleet retires volare c6d73a3 — open PR #316 (held)
- **#381**: verify-whole: adapt the whole-block harness to klayout-tools 0.8.0 VNB handling — open PR #388 (approved)
- **#514**: signoff/README.md's t1-report regeneration command carries no klt version pin, so a host klt silently renders a wrong build block — open PR #524 (held)

## In Progress

Issues currently being built (`loom:building`).

- **#221**: Decision record request: local mismatch can cap tt raw-bit H below DR-0004's 0.5 floor; adjacent rings approach 1:1
- **#371**: Regenerate composite layout cells, trng_digital/trng_whole and pex libraries under klayout-tools 0.8.0
- **#599**: Area row (< 0.05 mm2): measure each structural option DR-0010 names, starting from the repaired 65 % floorplan, and find what limits the layout
- **#600**: Raw rate row (> 1 Mbps): evidence study of sample-before-combine and higher-jitter ring options against the rate, power and area rows
- **#604**: Design iteration: sampler_core analog active power exceeds the 500 uW target at ff/high-Vdd corners (pre-layout already; post-layout adds +6-13%)
- **#679**: Two more stale klt-pin/verb-availability prose claims survive #674 (pdk-nightly.yml comment, signoff/README.md attest note)
- **#692**: corner-run repo_state() reports dirty: false when git status cannot run, and mint_record has no working-tree disclosure
- **#697**: Committed signoff attestation artifacts serialize every concurrent sim/ PR into a merge-conflict treadmill
- **#701**: Adopt two-word raw and conditioned FIFOs in DR-0004 and prove the production RTL and mapped netlists
- **#749**: ro_array_core recipe no longer rebuilds: 0.8.0 leaf regens moved the taps its declared ports name (compose-cell --check red)
- **#762**: pdk-nightly.yml's klt install comment still claims no tagged release contains commit 5edb557f91d0 — four releases now do
- **#767**: Remove the unconditional equivalence claim from RTL-cosim reports
- **#808**: Loom pin for generate-agents-md.sh now describes an unreachable exit condition (retired upstream)
- **#853**: ff / -40 C / 1.98 V stays UNMET on the comparator deck: the first raw word is assembled six cycles early -- a timing race at the fastest Liberty deck, mechanism not established
- **#860**: Installed Loom surfaces missing judge-docs-only-fast-path.md and champion-docs-only-fast-path.md, so the docs-only fast path is unreachable
- **#864**: friction-ledger: 37 of 38 rows marked "open" are closed upstream, hiding retirable workarounds

## PRs Awaiting Review

PRs waiting on Judge (`loom:review-requested`).

_None._

## Approved (Awaiting Merge)

PRs that passed review (`loom:pr`); unmarked PRs are queued for Champion auto-merge, PRs marked `*(held …)*` are not (the hold decides).

- **#388**: fix(verify): strip klt 0.8.0 VNB from abstracted stubs, regenerate whole-block evidence
- **#524**: docs(signoff): pin the t1-report regeneration command to klayout-tools 0.8.0 — closes #514 *(held: champion ratification hold)*
- **#612**: sim/area-limiter-study: measure the area row's structural options (FIFO storage leads at 47.5%, best combination 0.0607 mm2) — closes #599 *(held: champion ratification hold)*
- **#620**: feat(sim): raw-rate row options evidence -- sample-before-combine and 3-inversion ring study — closes #600 *(held: champion ratification hold)*
- **#628**: sim: measured sampler_core active-power budget at Ts=20us; DR-0021 corrected to measured values *(held: The two 100 ns controls for #604 need a fleet worker provisioned with the batch-runner-submit AWS profile.)*
- **#684**: docs(signoff): drop the rottable grader-pin value from the pdk-nightly.yml cross-reference — closes #679
- **#709**: feat(signoff): regenerate item-9 attestation aggregate on main (DR-0021) — closes #697
- **#711**: feat(digital): two-word FIFOs with RTL and mapped-netlist equivalence evidence — closes #701 *(held: champion ratification hold)*
- **#763**: docs: drop rotted no-tagged-release claim about pinned klt commit
- **#810**: docs: record generate-agents-md.sh pin as permanent, repo-owned — closes #808 *(held: champion ratification hold)*
- **#868**: chore: resync installed Loom surfaces to 0.20.62, adding the docs-only fast-path siblings — closes #860 *(held: champion merge-risk hold)*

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
- **#514**: signoff/README.md's t1-report regeneration command carries no klt version pin, so a host klt silently renders a wrong build block *(curated)*
- **#596**: Whole-block PVT (DR-0017 option b): build the coupled analog + gate-model deck and measure one fleet run to size the 12-point matrix *(curated)* *(held)*
- **#599**: Area row (< 0.05 mm2): measure each structural option DR-0010 names, starting from the repaired 65 % floorplan, and find what limits the layout *(curated)*
- **#600**: Raw rate row (> 1 Mbps): evidence study of sample-before-combine and higher-jitter ring options against the rate, power and area rows *(curated)*
- **#604**: Design iteration: sampler_core analog active power exceeds the 500 uW target at ff/high-Vdd corners (pre-layout already; post-layout adds +6-13%) *(curated)*
- **#679**: Two more stale klt-pin/verb-availability prose claims survive #674 (pdk-nightly.yml comment, signoff/README.md attest note) *(curated)*
- **#692**: corner-run repo_state() reports dirty: false when git status cannot run, and mint_record has no working-tree disclosure *(curated)*
- **#697**: Committed signoff attestation artifacts serialize every concurrent sim/ PR into a merge-conflict treadmill *(curated)*
- **#701**: Adopt two-word raw and conditioned FIFOs in DR-0004 and prove the production RTL and mapped netlists *(curated)*
- **#749**: ro_array_core recipe no longer rebuilds: 0.8.0 leaf regens moved the taps its declared ports name (compose-cell --check red) *(curated)*
- **#762**: pdk-nightly.yml's klt install comment still claims no tagged release contains commit 5edb557f91d0 — four releases now do *(curated)*
- **#767**: Remove the unconditional equivalence claim from RTL-cosim reports *(curated)*
- **#773**: Infra: host defaults.json (208 KB) breaks loom_resolve_config's jq merge with E2BIG *(curated)* *(held)*
- **#808**: Loom pin for generate-agents-md.sh now describes an unreachable exit condition (retired upstream) *(curated)*
- **#853**: ff / -40 C / 1.98 V stays UNMET on the comparator deck: the first raw word is assembled six cycles early -- a timing race at the fastest Liberty deck, mechanism not established *(curated)*
- **#857**: Resolve scoped netlist paths in synthesize-and-verify.py with the host klt *(curated)* *(held)*
- **#860**: Installed Loom surfaces missing judge-docs-only-fast-path.md and champion-docs-only-fast-path.md, so the docs-only fast path is unreachable *(curated)*
- **#864**: friction-ledger: 37 of 38 rows marked "open" are closed upstream, hiding retirable workarounds *(curated)*

## Proposed (Architect / Hermit)

- **#470**: Consolidate the eight hand-rolled SPICE continuation-line folders: three behaviours for the same input across layout and sim scripts *(hermit)* *(held)*
- **#495**: Continue the #173 seam: move ~500 lines of PDK-free verdict logic out of verify-whole.py into verify_whole_lib.py *(hermit)* *(held)*
- **#780**: Remove the local netlist override that masks stale whole-block archives in --check *(hermit)* *(held)*
- **#796**: Remove the Vth-drift replay fallback that masks a mismatched response digest *(hermit)* *(held)*

## Epics

- **#3**: Track the gap to T1 sim-validated / bronze (klayout-tools design-evidence tiers) *(held)*
- **#170**: Whole-block integration: compose analog+digital GDS, block DRC/LVS and post-layout PVT (remaining #18 AC3) *(held)*

## Backlog Balance

| Bucket | Count |
|------|-------|
| Operator merge-risk holds | 7 |
| Very important | 1 |
| Important | 5 |
| Ready (`loom:issue`, net of holds/building/open-linked-PRs) | 0 |
| In Progress (`loom:building`) | 16 |
| Held, no other bucket | 23 |
| PRs awaiting review | 0 |
| Approved PRs awaiting merge | 11 |
| Curated | 28 |
| Architect / Hermit proposals | 4 |
| Active epics | 2 |
<!-- guide:plan-body:end -->
