---
dr: DR-0022-gate-model-one-delay-per-primitive
title: The gate-level digital half emits one delay per primitive -- the Liberty rise/fall pair's maximum in both directions -- so an XSPICE primitive cannot lose a transition under the coupled solver
status: Proposed
date: 2026-12-01
deciders: "pending operator ratification. Directed by issue #862 (Curator-enhanced and Champion-approved 2026-12-01, the follow-up of #853), whose acceptance criteria require a spec/ decision record if the realisation departs from DR-0017 option (b)'s as-recorded form. Ratification is an operator action; this record changes no ratified value."
supersedes: "n/a -- amends how DR-0017 option (b)'s digital half is realised (records/20261114-gate-model-realisation.md, disclosed deviation 1 and 7). DR-0017 is not edited: it left the realisation to the follow-up 'to choose and to evidence', and this is that choice revised on evidence. No threshold, target-table row, verdict or #18 acceptance criterion is relaxed."
superseded_by: n/a
related: "#862 (this record), #853 (the mechanism record), #486 (the first realisation), #815, #823, #843, DR-0017, klayout-tools#8340"
---

# DR-0022: one delay per primitive in the gate-level digital half

## Status

- 2026-12-01: **Proposed** by the Builder of #862, on the evidence of
  `records/20261130-223000-697d5750.md` (the fault), the ngspice-47 source
  (the mechanism), a real-engine reproducer (`sim/tests/test_gate_model.py`,
  `TestEngineReproducer`) and the twelve-point re-run
  (`records/20261201-*`, 12 of 12 MET). Ratification is the operator's.

The 2026-12-01 simulation record cites this proposal by its original number,
DR-0021. That number was assigned to the analog active-power budget before
this proposal was integrated.

## Context

DR-0017 option (b) realises the digital section as a **timed-delay XSPICE
netlist** (`records/20261114-gate-model-realisation.md`): every routed
`sky130_fd_sc_hd` instance is one `d_genlut` (combinational) or `d_dff`
(sequential) primitive carrying **one scalar rise / fall pair per cell**,
reduced from the point's Liberty deck. Under the coupled deck (the analog
partition at transistor level sharing the solver) that realisation can
**lose a transition**: at ff / -40 C / 1.98 V an `a21oi` (rise 113 ps, fall
44 ps) whose two inputs moved 10.8 ps apart answered the first input and
never the second, sat at the wrong value for the rest of the cycle, and the
raw FIFO stepped back by one -- 3 of 75 edges on the wave probe, which edges
decided by the solver's timepoints (`records/20261130-223000-697d5750.md`).
The timer finds positive register-to-register margins in the model at that point; the standalone model
reproduces the normative word; the fault needs the coupled solver.

**The mechanism, from the ngspice-47 source** (`src/xspice/evt/`,
`src/spicelib/analysis/dctran.c`, `src/xspice/icm/digital/d_genlut/cfunc.mod`):

1. `d_genlut` compares its LUT output with its own last evaluation
   (`out_old`) and posts one event per change: `event_time = now +
   rise_delay | fall_delay` by the direction of that change.
2. `EVTqueue_output` (`evtqueue.c`) splices a new output event into the
   output's time-ordered list and, **when it lands before a pending event
   of the same output, marks the pending event `removed`**. For one
   primitive's own events that is only possible when the **pending
   transition is the slower one**: a 113 ps rise pending, a 44 ps fall
   posted 10.8 ps later (`54.8 < 113`). With equal delays a primitive's own
   events are always posted in chronological order and nothing is ever
   spliced before anything.
3. `dctran.c` dequeues every event with `event_time <= CKTtime + CKTdelta`
   -- the **projected** timepoint -- before the step is accepted, so the
   remover (the fall, at +54.8 ps) can be consumed while the removed rise
   (+113 ps) is still pending; `EVTdequeue_output` then steps `current`
   past the removed event.
4. If that step is **rejected** (truncation error), `EVTbackup_output_queue`
   (`evtbackup.c`) cuts events posted after the backup time, un-removes
   events removed after it, and **resets `current` to "the first event with
   `event_time > new_time`" without testing the `removed` flag**. Backed out
   into `(remover, removed]` = `(+54.8, +113]` ps, the removed rise is
   current again and fires at +113 ps; its two input events lie before the
   backup time and are not re-posted, so no evaluation corrects it. The gate
   sits at a value its inputs do not imply until the next clock.

Which edges lose the transition depends on where the analog solver's
rejected steps land -- the timepoint lottery the record saw. It is an
engine defect (klayout-tools#8340, open; the engine-pin candidate of #862
is unavailable until a fixed version exists). This record closes the
**realisation's exposure** to it, not the engine.

**Reproducer** (real ngspice-47, local, one `ngspice -b` per case,
`records/20261201-*` → `local-reproducer/`): the record's gate driven by two
`d_dff`s whose CLK->Q delays differ by 10.8 ps, with a sine-driven diode
behind an RC as the analog partition. A 300 / 120 ps pair **loses** the
transition (y ends at 1 with q0 = 0, q1 = 1); the same deck with 300 / 300,
with no analog disturber, or with the asymmetry reversed (120 / 300: the
pending transition is the faster one) ends at 0. The record's own pair,
113 / 44, loses at a knee placed 20 ps earlier than the 300 / 120 pair's
and is correct equalised. The test pins all six cases.

## Options

| | Option | Assessment |
|---|---|---|
| (a) | **Engine pin past the XSPICE fix** (klayout-tools#8340) | Not available: the issue is open, its curated scope is a docs caveat and a warning, and "a pin change stays out of scope until a reproducer and a fixed version exist". Nothing to pin. This record supplies the reproducer. |
| (b) | **`d_cosim` co-simulation** -- DR-0017's documented fallback | Rejected for the same reasons as on 2026-11-14 (`records/20261114-gate-model-realisation.md`): a shared object per netlist per corner, the delays still from Liberty outside ngspice, a build dependency -- to avoid a defect a one-number change per cell closes. The fallback stands for a `d_genlut` width or fan-in limit; that is not what bit here. |
| (c) | **Deck-level: keep every gate's inputs from moving within its delay** (per-flop-output buffers) | Rejected. Two flop outputs 10.8 ps apart stay 10.8 ps apart behind identical buffers; the property is the design's, not the deck's, and changing it is a synthesis change on a netlist the hold / setup table shows race-free. |
| (d) | **Deck-level: `fall_delay >= rise_delay` everywhere** | Rejected. It closes only one of the two malignant orders: a fast rise pending and a slow fall posted later is appended after the rise and safe, but the reverse (slow fall pending, fast rise posted) is still removed -- the reproducer's reversed case is the proof by symmetry. |
| **(e)** | **Chosen: one delay per primitive, the pair's maximum in both directions** | Closes the path by construction: a primitive's own events are posted in chronological order, no event of one primitive is ever spliced before another, `removed` is never set on a primitive's output, and no backup can revive anything. Still a timed-delay XSPICE netlist; the Liberty pair is still reduced and reported; the cost is bounded and recorded per deck. |

## Decision

`gate_model_lib.build_gate_model` emits every `d_genlut` and every `d_dff`
with **one delay**: `rise_delay == fall_delay == max(cell_rise, cell_fall)`
of the Liberty pair at the operating point, where the pair is the bilinear
NLDM interpolation at (slew, C_load), clamped, max over every delay arc to
the pin -- the reduction of 2026-11-14 unchanged up to that point
(`CellModel.delays()` still returns the pair; `CellModel.delay()` the
emitted value). Each `d_dff` also uses the same 1 ps base delay for its clock,
set and reset inputs, so the total output delay is independent of which
input triggered it. `gate_model_lib.ONE_DELAY_RULE` carries the statement into
every emitted header, manifest and `plan.json`, with the per-deck cost under
`reductions.asymmetric_liberty_pairs`.

What this changes in the model, stated plainly:

- **The faster direction of every asymmetric Liberty pair waits for the
  slower one** -- never more than the pair's difference. At the fault's deck
  (`ff_n40C_1v95`) every one of the 2 264 primitives had an asymmetric pair
  (58 cell types); the largest equalisation is 326.4 ps, the `a21oi` of the
  record 113.0 ps in both directions (44.0 -> 113.0). Over the twelve decks
  the maximum runs from 250.0 ps (ff / 125 C / 1.98 V) to 1 425.8 ps (ss /
  -40 C / 1.62 V). No direction is ever faster than Liberty says.
- **A hazard pulse is propagated at its full width** (transport delays, no
  inertial cancellation) where the asymmetric model cancelled some of them.
  At the record's own edge the two inputs now arrive in the benign order and
  the `a21oi` does not move at all; in general a pulse of the inputs'
  separation reaches the cone. `analysis/hold-setup-margins.py` times the
  emitted model at every deck: with one delay per primitive the
  register-to-register minimum hold slack **rises** at every point (ff /
  -40 C / 1.98 V: 287.3 -> 361.9 ps over 22 321 pairs, 0 negative; ss /
  -40 C / 1.62 V: 867.4 -> 1 098.6 ps), the leaf-clock spread **falls**
  (6.7 -> 4.9 ps at the fault's deck), the setup slack is unchanged at
  95.7 ns against `Ts` = 100 ns, and the sampler-to-register paths the timer
  called "by lot" **fewer**, not more (ff / -40 C / 1.98 V: 3 -> 0, every
  path safe by >= 20.6 ps; ss decks: 5 -> 1 or 2). These margins describe the emitted deck. Lengthening a fast data arc can
  increase the modelled hold margin. Physical hold closure requires timing
  checks with the routed design’s minimum delays and cell constraints.
- **Nothing else moves.** The truth tables, the bridges (one comparator at
  the deck's threshold since #843), the `input_load`s, the clock-tree
  delays' reduction, the program and the measurement set are unchanged;
  `test_make_requests.py` diffs the live nominal model against the archived
  one with the rule applied by hand and finds exactly the #823 / #843 bridge
  lines.

The archived nominal model (`corners/gate-model-full`,
`runs/20261114-gate-model-full/gate-model.cir.gz`) is the **measured**
artifact of the 2026-11-14 and 2026-11-28 records and is left byte-stable
as recorded; `--set controls` / `coupled-*` still reference it. Every deck
that carries credit (the 12-point grid and the fifo-probe, both through
`_PointModels.model`) is built by the live emitter and carries the rule.

## Evidence

- `sim/tests/test_gate_model.py`: `TestOneDelayPerPrimitive` (the rule and
  its hand arithmetic on the synthetic deck), `TestOneDelayPerPrimitiveOnTheRealDeck`
  (2 264 primitives symmetric, `_2344_` at 113 ps both ways, on the PDK),
  `TestEngineReproducer` (the real engine on the card the emitter writes:
  lost on an asymmetric pair, kept on the emitted one; the quiet, reversed
  and premise controls). Red on the previous realisation, green after.
- `records/20261201-*` (`sim/post-layout-whole-block/`): the fifo-probe
  `wave` unit at ff / -40 C / 1.98 V -- `raw_count` never off the model,
  pushed at cycle 36, no double step, no lost-transition cycle in 75, the
  word the deck's own replay -- and the 12-point coupled matrix re-run on
  the klt batch fleet: 12 of 12 MET, 311 responses equal to the normative
  model's replay at every point, the eleven prior MET points' ring-rail
  currents within 0.006 %.

## Consequences

- The gate model is immune to the kernel's removal/revival path by
  construction, on any engine version; the engine defect stays filed with a
  reproducer (klayout-tools#8340) and nothing here depends on its being
  fixed.
- When a pinned engine stops losing the transition,
  `TestEngineReproducer.test_premise_an_asymmetric_pair_in_the_malignant_direction_is_lost`
  fails by design: that is the signal to revisit this record, not a
  regression.
- Every gate-level digital result from here on is timed on the pair's
  maximum in both directions; its provenance says so (`reductions.cell_delay`
  in every `plan.json`), and the hold / setup table of each deck is in the
  record. The asymmetric-pair records are not edited; their twelve rows are
  superseded by the #862 record's.
- `d_cosim` stays the documented fallback for a `d_genlut` width or fan-in
  limit, as before.
- Simulation-derived and **provisional until measured on silicon**; not
  foundry sign-off.
