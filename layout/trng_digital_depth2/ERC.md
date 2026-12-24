# trng_digital_depth2 supply ERC and signoff LVS (T1 items 4 and 11, digital column; issue #979)

Native `klt erc` evidence that the two-word digital macro's two supplies are
each one connected island and that its well/substrate ties are real, plus the
`klt lvs` report whose `power_connectivity` verdict item 11's digital column
also requires. Structural only; not a foundry LVS/ERC/latch-up signoff, and
not IR-drop/EM (#174). The four-word macro's own evidence, which this
re-derives rather than copies, is in `layout/trng_digital/ERC.md`.

| File | What it is |
|---|---|
| `erc-supply-spec.json` | The native `klt erc` request (spec). Generated; do not hand-edit. |
| `erc.json` | The native `klt erc --findings-only --compact` report, unedited. |
| `erc-negative-controls.json` | Isolated mutation controls and their recorded verdicts. |
| `trng_digital.layout.lvs.spice` | The layout-side netlist `lvs.json` compared: the P&R harness's `trng_digital.layout.abstract.spice` with the substrate pin `VNB` removed from every standard-cell stub and instance. |
| `lvs.request.json` / `lvs.json` | The signoff LVS request and klt's report (the report the P&R harness wrote to `lvs.json` is superseded; the P&R record `sim/digital-pnr/records/20261224-050637-ab12ca58` still summarises it). |
| `lvs-run.json` | Inputs, the `VNB` removal count, the verdict and the LVS controls. |

## Pins

- klt `0.8.0` for every report here: the build `ci.yml`'s `signoff-check`
  grades on and the P&R target's pin
  (`digital/flow/place-and-route/depth2/tool-pins.json`), so the producer and
  the grader are one build. It resolved KLayout 0.30.14 here, the version the
  macro's P&R evidence records; each report carries
  `klayout_version_mismatch: true` because the build was tested against
  0.30.12. `erc.json` `provenance.klt_version` and `lvs-run.json`
  `klt_version` record the producer.
- Input GDS `sha256:2280d211...` = `erc.json` `provenance.input.content_hash`
  = `drc.json`'s input hash (the `3.digital` pin).
- Spec `sha256:e81f1766...` = `erc.json` `provenance.spec.content_hash`.
- PDK layer numbers: sky130A, open_pdks `f6eeac7...` (the fleet install the
  macro was routed on, per its P&R record; the three `pdk.json` files still
  pin `c6d73a35...`, #314/#315). No PDK is passed to `klt erc`, and the report
  is identical with or without `PDK_ROOT`.

## Cold-start reproduction

```bash
# throwaway env with the pinned build (not the host's klt): klt 0.8.0 resolves klayout 0.30.14
uv venv /tmp/klt080 && uv pip install --python /tmp/klt080/bin/python "klayout-tools==0.8.0"
export PATH=/tmp/klt080/bin:$PATH
# 1. regenerate the spec (cross-checks pnr.json/DEF/GDS; fails loudly on drift)
python -I layout/trng_digital/erc-gen-supply-spec.py --macro layout/trng_digital_depth2
# 2. the native run (~5 s; exit 4 is the expected --findings-only status, gate on erc_status)
klt erc layout/trng_digital_depth2/trng_digital.gds layout/trng_digital_depth2/erc-supply-spec.json \
    --findings-only --compact --format json > layout/trng_digital_depth2/erc.json
klt erc --check layout/trng_digital_depth2/erc.json    # re-hashes the GDS and spec against the report's pins
# 3. negative controls (6 x ~8 s)
python -I layout/trng_digital/erc-negative-controls.py --macro layout/trng_digital_depth2 --compact
# 4. signoff LVS (3 x ~6 s; resolves the sky130A install itself when $PDK_ROOT is unset)
python3 layout/bin/lvs-digital-macro.py
# 5. tier report (item-9 evidence is generated into scratch; see signoff/README.md "Rendering the report")
```

Both ERC scripts default to the four-word macro and reproduce its committed
artifacts; `--macro layout/trng_digital_depth2` selects this one. `--compact`
makes the controls run the exact command `erc.json` was produced with.

## What the ERC report says

- `VPWR`, `VGND`: `matched_islands: 1` each; `erc_findings: []`; `erc_status: clean`.
- Stackup: poly (gate role), li1, met1-met5 with the six cut layers. It covers
  every `pnr.json` `power.straps[].layer` (met1, met4, met5) and every layer in
  the DEF special nets (met1-met5). `71/5` carries no text so met4 is declared
  without a label layer (labels come from met1 cells and met3/met5 top text).
- Ties, both in `erc_coverage.checked`, nothing in `skipped` or `inapplicable`:
  - `nwell_vpwr`: the drawn nwell (64/20, 37 merged wells) against the dedicated
    tap layer 65/44 (525 n-taps), wired via li1. Every well must hold a tap
    reaching VPWR.
  - `substrate_vgnd`: sky130 has no drawn p-well, so this is the native
    substrate form (`well_layer: null` + 525 `well_boxes`, one per p-tap
    polygon). It grades as `checked_by_well_assertion`: the regions are the
    caller's assertion, derived from the GDS p-taps, and each is falsified on
    its own. klt 0.8.0's `well_assertion_coverage` quotes the two shares that
    keep the assertion honest: `uncovered_tap_fraction: 0.625` is the n-taps,
    which by construction lie outside the asserted substrate boxes, and
    `extent_uncovered_fraction: 0.998949` says the boxes cover about 0.1 % of
    the top cell, nowhere near the whole-extent assertion it refuses as
    degenerate.
- The generator asserts `pnr.json placed.tapcells` (525) == tapcell instances in
  the DEF == n-taps == p-taps in the GDS, and that `power.pdn` is true.
- `lvs.json` `power_connectivity.status` is `match` over `VPWR`, `VGND`, `VPB`
  (see "Signoff LVS" below).

The committed `erc.json` is the tool's own `--compact` output (3.8 KB): no
array was emptied by hand. Without `--compact` the same run is 12.2 MB of
all-`unchecked` antenna scaffolding (per `compact`: 4,184 gates, 25,104
skipped gate-level records and 4,184 gate-reference levels), which is the
envelope the four-word macro pruned by hand on
klt 0.7.0 (issue #494); 0.8.0 ships the tool-side fix for that gap
(klayout-tools#2965), so no prune is applied here. The verdict-bearing fields
(`nets`, `erc_findings`, `erc_status`, the tie entries of `erc_coverage`) are
identical with and without the flag, and the `compact` block keeps the real
counts.

## Negative controls (all detected)

Each mutates a copy of the GDS (or spec) in a temp dir; the committed artifacts
are untouched. See `erc-negative-controls.json` for findings and input hashes
(mutated GDS copies are written without timestamp stamps, so a re-run on the
pinned build reproduces that file byte for byte; the script refuses a klt that
is not the build `erc.json` names).

| Control | Mutation | Result |
|---|---|---|
| P0 | none | clean, 1 island per supply |
| N1 | delete the met4-met5 cuts (71/44) | `erc.unconnected_net` x2, 2 islands per supply |
| N2 | met5 box bridging the two lowest full-width straps (one VGND, one VPWR) | `erc.supply_short` |
| N3 | remove n-tap from all 14 tapcells of one well | `erc.missing_tie` (that well) |
| N4 | remove the p-tap from one tapcell | `erc.missing_tie` (its substrate box) |
| N5 | spec: nwell tie declared on VGND | `erc.missing_tie` x37 |

The counts differ from the four-word controls (16 tapcells, 43 findings) only
because the geometry does: 37 wells and 525 tapcells here against 43 and 704.

## Signoff LVS: what `lvs.json` is, and the `VNB` removal

`lvs.json` compares `trng_digital.layout.lvs.spice` against the as-built
`trng_digital.routed.v` (`reference.form: gate-level-verilog`), the same
compare the P&R harness runs. It reads `status: match`, 0 errors and 35
warnings-only mismatches (1 `topology.power_only_pruned`: the fill and tap
circuits; 33 `topology.reference_port_alias_joined`; 1
`topology.top_level_pins_anchored`), and `power_connectivity.status: match`
over `VPWR`, `VGND`, `VPB` on all 6390 instances with no finding.

**Why the layout netlist is not the harness's extraction verbatim.** Under
klt 0.8.0 the abstract-cell extraction keeps the substrate-only `VNB` pin on
every standard-cell stub and binds it to whatever conductor sits at the centre
of its LEF box (klayout-tools#4571), so the pin lands on unrelated nets and
`power_connectivity.status` reads `mismatch` whatever the rails do. On this
macro (`lvs-run.json` `substrate_pin_strip`) the pin sits on 5865 instances of
66 cell types: on 4457 it reaches `VGND`, on 1408 something else (`rst_n`
315, `VPWR` 94, the rest assorted internal nets).
`layout/bin/lvs-digital-macro.py` removes it with the whole-block verifier's
`strip_substrate_pins`
(`layout/bin/verify_whole_lib.py`, `layout/trng_whole/verify/README.md`) and
compares the result. The removal is counted, the tool's own status is never
edited, and what it costs is stated: **substrate continuity is not checked by
this report**, on either side of the removal. `body_verification` stays
`unchecked` (the pre-extracted-netlist request form has no deck).

**Why not a newer klt instead.** klayout-tools#4571 is fixed upstream in 0.9.0,
but only for the logic cells, and both tagged builds tried on this GDS in a
throwaway env still read `power_connectivity.status: mismatch`. On 0.9.1 and
on 0.10.9 (the latest release at the time of writing) the 1792 logic cells
bind `VNB` to the deck substrate net `vsubs`, but the 4072 fill cells still
resolve it by probe onto `VGND` and the antenna diode onto `clk`, its own
signal: three nets, one finding. On 0.10.9 the extract's own recommended
disclosure, `hints.layout_short_nets` joining `vsubs` to `VGND`, still leaves
the diode's pin apart (two nets). That remainder is filed as
klayout-tools#10972. No tagged release clears the finding on this macro
without the removal, and moving the producer off the 0.8.0 grading pin would
buy nothing.

**The `match` is a live check.** Two controls in `lvs-run.json`, each a
mutation of the stripped layout netlist: swapping `VPWR` and `VGND` on one
instance turns `power_connectivity` to `mismatch`
(`power.inconsistent_pin_net` on `VPWR`, `VGND`) while the signal compare stays
`match`; swapping the `A_N` and `B` nets on one `and3b_1` instance turns the
signal compare to `mismatch` with one error.

## Coverage limits (not claimed)

- Substrate tie is a caller-asserted region (well assertion), not a drawn layer.
- `--findings-only`: the antenna half did not run (`status: not_checked`;
  `coverage.nothing_checked_reasons: ["findings_only", "gate_reference_level"]`);
  no `active_layer` is declared, so no gate-area claim is made. DRC/antenna are
  separate items.
- Matching is by labels (VPWR/VGND on met1 cell pins, met2 pin labels and
  met3/met5 top text). The 19 layers in
  `erc_coverage.layers_in_stream_without_declaration` are outside the spec's
  stackup and are not modelled. VPB/VNB pin labels are not modelled;
  fill/endcap rails, tap spacing/latch-up rules and per-cell internal rails
  are not checked.
- `pnr.json` records its GDS at an uncommitted build path with no GDS hash; the
  link is by identical tapcell count/DEF layers (checked by the generator) and
  the shared DRC/ERC input hash, not by a recorded P&R-to-GDS hash.
- `power_connectivity: match` is per-instance pin-to-net correctness over the
  three rail pins, not geometric rail/grid continuity (that is the ERC half) or
  IR drop. Cell internals are the PDK's and are not compared.
