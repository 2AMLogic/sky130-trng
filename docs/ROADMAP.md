# Roadmap

sky130-trng ports the gf180-trng ring-oscillator entropy source to SkyWater sky130 to find out what breaks in
the PDK, the deck and the tools. The deliverable is an entropy-source block (no DRBG) whose every claim against
the [README target table](../README.md#target-specification-draft--engineering-to-ratify) traces to a recorded
result, graded as T1 sim-validated by `klt signoff` (#3), with each tool gap met on the way filed against
klayout-tools and indexed in [`friction-ledger.md`](friction-ledger.md). The step it is driving toward now is
the two-word-FIFO design routed, composed and characterized as a whole block (#702, #703, #174).

Status as of 2026-12-21, `main` @ `07428be9`. Issue and PR numbers are this repo's unless prefixed.
[`WORK_PLAN.md`](../WORK_PLAN.md) is a generated snapshot of label state; this file gives the order and why.
The evidence of record lives in [`signoff/`](../signoff/README.md), [`spec/`](../spec/README.md) and the
append-only records under `sim/` and `layout/`; where this file and a record disagree, the record is right.

## Where it stands

Position on the README's maturity ladder: **the current two-word design has reached digital synthesis.** The
two-word FIFOs (operator selection 2026-11-23, #610) passed RTL and mapped-netlist equivalence (#701, closed
2026-12-05); the routed macro (#702) and the recomposed whole block (#703) do not exist yet. The earlier
four-word layout supplies the historical whole-block curated-deck DRC and mixed-level LVS evidence within
stated coverage ([`layout/trng_whole/verify/`](../layout/trng_whole/verify/README.md)).

The graded verdict is the `klt signoff` 0.8.0 render of `signoff/block-manifest.json`
([rendered on demand](../signoff/README.md#rendering-the-report-ci-does-exactly-this), never committed since
#900): **9 of 22 T1 rows met**, down from 15 of 22 at four-word depth. The fall is deliberate.
[`signoff/README.md`](../signoff/README.md) records that the four-word route's digital DRC, LVS,
power-delivery and SDF citations were retired when the RTL changed, and digital items 1 and 2 fail because
the synthesis and place-and-route inventories describe the older RTL. Items 5, 6 and 8 stay unmet on both
partitions. Item 7 is cited on the analog partition, on a `fail` report (active power above 500 µW at two
ff/high-Vdd corners, #604; re-cited on the 0.8.0 layout by #952), and `7.digital` waits on the two-word route
(#702). Tracker: #3.

[`signoff/characterization-report.md`](../signoff/characterization-report.md) (T1 item 8) reads overall
**fail: 5 met, 3 unmet, 2 not measured of 10 targets.**

| Target row | Verdict | Why, and who owns it |
|---|---|---|
| Raw rate | unmet | 50 kbps operating point against > 1 Mbps (DR-0003); the operator kept the target on 2026-12-20 (PR #620); evidence study #600 |
| Raw min-entropy | unmet | one tt local-mismatch record at `H_bias` 0.472 against the 0.5 floor; #221 |
| Interface | unmet | streaming delivery met at RTL and on both mappings since the #909 repair; the committed route predates it |
| Power | not measured | idle half met against DR-0018's 200 µW envelope; whole-block active record pending #308 |
| Area | not measured | two-word drawn area pending #702 and #703; the four-word block measured 0.126116 mm² against < 0.05 mm² |

Whole-block PVT (#174, #307): the 12-point coupled matrix has run on the fleet under DR-0017 option (b), at
mixed level with a connectivity-only extract. **11 of 12 points MET; ff / −40 °C / 1.98 V UNMET**
([record](../sim/post-layout-whole-block/records/20261130-195809-ba5306bb.md)). The cause is established: a
lost transition in the timed-delay gate model's realisation, not a race in the design or the Liberty deck
([record](../sim/post-layout-whole-block/records/20261130-223000-697d5750.md)); the fix is #862.

Analog active power: [DR-0021](../spec/decision-records/DR-0021-analog-active-power-budget.md) keeps the
< 500 µW target. The committed `sampler_core` exceeds it at ff / 1.98 V; the G+X candidate measures 448.3 µW
(−40 °C) and 475.2 µW (+125 °C) core-only on its own extraction
([record](../sim/sampler-core-sizing-study/records/20261219-225248-7bc37a8a.md)). The committed design is
untouched, and a whole-block pass is neither demonstrated nor excluded until #308.

Decision records: DR-0017, DR-0018 and DR-0021 are Accepted; the other seventeen are Proposed. DR-0013 exists
only in open PR #249.

Tool pins: grader and layout are both on klayout-tools 0.8.0 (`layout/pdk.json`; #372 and #383 closed, so
`pdk-nightly` is no longer red on the drift guard). open_pdks is still `c6d73a3`; the re-pin to `f6eeac7`
(#314) is not merged.

## Now (open, with a PR or a builder)

1. **Re-realise the gate model so a gate cannot lose a transition under the coupled solver** (#862,
   `loom:very-important`; PR #878, approved and operator-held). The PR already carries the superseding
   record for all twelve points
   ([`20261201-034131-ca14b027`](https://github.com/2AMLogic/sky130-trng/blob/3d13325f32682bff40d82579386827441e41a7c0/sim/post-layout-whole-block/records/20261201-034131-ca14b027.json):
   `expected=12, met=12, unmet=0, complete=true`). It is not on `main`, so the 11 of 12 above stands until the
   PR merges; what it waits on is the
   [owner sign-off](https://github.com/2AMLogic/sky130-trng/pull/878#issuecomment-7915951527) the operator
   reserved, not another fleet run. The engine defect is klayout-tools#8340.
2. **Finish the klayout-tools 0.8.0 tail**: the whole-block verify adaptation (#381, PR #388, approved), the
   composite and pex regeneration issue (#371, PR #382) and the `ro_array_core` recipe whose taps moved (#749,
   PR #754). The pin itself has moved; these and the tracker #366 are still open. #371 is the stated
   prerequisite of #702.
3. **Repeat the depth-2 route on the #909-repaired RTL.** The stream-pop repair is in the RTL, the model and
   both mappings; the committed route, its SDF run and the whole-block captures still describe the design that
   lost words, which keeps the Interface row unmet.
4. **Finish the two evidence studies on the unmet rows.** Raw rate (#600, PR #620: sample-before-combine and a
   three-inversion ring): the operator rejected the amendment to 50 kbps on 2026-12-20 and kept > 1 Mbps as
   an unmet target ([ruling](https://github.com/2AMLogic/sky130-trng/pull/620#issuecomment-7902480091)).
   PR #620 records that in DR-0010; it is approved as a partial delivery of #600 and held for
   [ratification](https://github.com/2AMLogic/sky130-trng/pull/620#issuecomment-7904295527). The
   2026-12-26 fleet run passed its baseline control and measured one long jitter pair each
   at tt and three-stage ss, below independent accumulation at 20 µs in both; it fixed no
   rate ceiling. The ss pair, the short-draw spread and an ensemble accumulation
   measurement remain unmeasured. Area
   (#599, PR #612: each structural option DR-0010 names) is evidence only and decides nothing about its
   target.
5. **Signoff plumbing under the milestone cadence** ([`CLAUDE.md`](../CLAUDE.md)): run the strict item-7
   checks once in the record producer (#939, PR #950; PR #903 makes routine drift advisory), drop the fixed
   equivalence claim from RTL-cosim reports (#767, PR #772), and guard that every `test_*.py` is wired into
   CI (#230, draft PR #231).
6. **Get the open_pdks re-pin green** (#314, PR #316, labelled blocked with a CI failure).

## Next (unblocked by a named item)

- **Reconcile #307 against the landed matrix record.** After #862 (PR #878 merged). The superseding record is
  already produced on that PR, so no further fleet run or record is scheduled: check #307's acceptance
  criteria against the record once it is on `main`. Close only when all twelve points are MET there. O5d, O7
  and O8 stay UNMET under DR-0017, so this does not by itself meet #18 AC3.
- **Route and electrically verify the two-word digital macro**, with functional and SDF replay (#702,
  `loom:important`). After #371. It is the route the retired digital citations (DRC, LVS, power delivery,
  SDF) need on the current RTL.
- **Recompose the whole block with that macro and measure its drawn area** (#703), which closes the adoption
  tracker #610 and gives the Area row a measurement. After #702.
- **Repeat the SDF-timed run on the two-word route so `7.digital` can be cited** (#771, operator-held; after
  #702). The analog half of item 7 is cited again (#952): run `20261210-222652-f69cdf6d` is measured,
  recorded and pinned to the committed 0.8.0 `sampler_core` GDS, and the milestone gate's analog check
  passes on it. `7.digital` stays uncited until the SDF-timed run is repeated on the two-word route.
- **Measured per-supply currents for static IR and digital dynamic power** (#308, `loom:important`), replacing
  the assumed ring loads. After #307; it also supplies the whole-block active-power record the Power row and
  #921 wait on.
- **Re-qualify reference records under open_pdks `f6eeac7`** (#315). After #314; old records stay append-only.

## Later (each needs an answer first)

- **Active power: adopt G+X, measure first, or relax?** (#921, operator-held.) The operator's 2026-12-21
  ruling asks for a ranked decision block before ruling; adopting the candidate is a new operator decision
  (DR-0021), and its raw-bit entropy is open.
- **Raw min-entropy below the floor at tt** (#221, DR-0013 in PR #249): amend the floor, the operating point
  or the lock-proximity criterion, or add trim or selection?
- **Raw rate: what reaches > 1 Mbps?** The target itself is decided: the operator rejected the 50 kbps
  amendment and kept > 1 Mbps, unmet (2026-12-20; PR #620 carries DR-0010's record of it and awaits
  ratification). What stays open is how to meet it. PR #620's DR-0010 text leaves the row open pending
  evidence of sustained raw-tap throughput at the entropy target, and #600's study of the two structural
  options is unfinished: its 2026-12-26 fleet campaign passed the baseline control and found
  sub-independent jitter accumulation at 20 µs in one trajectory each at tt and three-stage ss, but
  fixed no rate ceiling.
- **Area: hold < 0.05 mm² or amend it?** Not decided. DR-0010 presents both options without a recommendation
  and waits on the two-word measurement (#702, #703). #599 supplies the evidence; the folded-sampler cell
  and whole block (#609, #611) are labelled blocked.
- **T1 item 5, both partitions.** Needs a ratified spec; DR-0010 is the packet for the target table and
  DR-0004 gates the digital row.
- **T1 item 6.** `6.analog` cites three `klt yield` reports (#598) and stays unmet on purpose: the one
  statistical row, raw min-entropy, is unratified and states no target yield. See
  [`sim/local-mismatch-monte-carlo/`](../sim/local-mismatch-monte-carlo/README.md).
- **External interface.** DR-0011 recommends a wrapper against an assumed pin budget; no wrapper exists and
  the `ro_mon` monitor pin is not implemented.

## Blocked and waiting

- **Ratification.** Seventeen decision records and the README target table are Proposed; the README calls
  ratification an operator decision. T1 item 5 and the Chipalooza submission status both wait on it. PR #620,
  which records the raw-rate ruling in DR-0010, is under a Champion ratification hold.
- **Whole-block chain:** #18 (AC3) <- #170 <- #174 <- #307 and #308 <- #862.
- **End-of-life Vth drift** (#262, decided 2026-10-15): the operating point is nominal-only for aging.
  End-of-life qualification requires a reliability-backed mission profile and a Vth guard band; the
  ruling sets no numerical guard band and no lifetime, and authorizes no resizing
  ([October 15 ruling](https://github.com/2AMLogic/sky130-trng/issues/262#issuecomment-6202634084)).
- **Operator-held:** PRs #878 (#862), #754 (#749) and #612 (#599); issues #921 and #771; the
  merge-risk digest #5.
- **Labelled blocked:** #347 and #356 (evidence bytes in the artifact store, DR-0016 Proposed), #906 (fleet
  roll-up path resolution), #786 (no CI guard on the area study's record), #470 (SPICE continuation-line
  folders), #495 (the verify-whole split along the #173 seam).
- **Upstream:** the klayout-tools issues this repo cites are indexed in [`friction-ledger.md`](friction-ledger.md).

## Not planned

- A DRBG or seeding semantics: entropy source only ([README](../README.md)).
- Relaxing a target to make a result pass; changes go through `spec/` with a decision record
  ([`CLAUDE.md`](../CLAUDE.md)).
- A < 650 µW active-power allocation or a corner exception: DR-0021 records both as not adopted.
- Resizing for aging: the #262 ruling authorizes none.
- Minting signoff evidence after every change; it is minted at milestones ([`CLAUDE.md`](../CLAUDE.md)).
- A foundry sign-off claim. Verification here is the curated deck and a mixed-level LVS, and the README says so.

## Open direction questions

1. Should the open_pdks re-pin (#314) land before #702 routes the two-word macro, so that the new digital
   evidence is minted once on `f6eeac7`, or does the route proceed on `c6d73a3` and get re-qualified under #315?
2. Can target-table rows be ratified one at a time now (DR-0010), or does ratification wait until the
   two-word area (#703) and whole-block active power (#308) are measured?
3. The README's maturity ladder ends at a shuttle seat and measured silicon, and no issue tracks either. Is a
   shuttle seat in scope for this block, and which evidence state gates it?
