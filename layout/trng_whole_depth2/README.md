# layout/trng_whole_depth2

**Whole-block composition of the TWO-WORD design (issue #703, closing the
depth-2 adoption #610; contributes to #18 AC3): the verified `sampler_core`
analog macro and the verified two-word `trng_digital` digital macro of #702
(`layout/trng_digital_depth2/`) placed in one top cell `trng_whole`, every
boundary, clock/reset and supply connection routed, with a combined LVS
reference, an interface table, whole-block DRC, mixed-level LVS and fault
controls.** Provisional until silicon.

It is the sibling of [`layout/trng_whole/`](../trng_whole/README.md), the
four-word block, which stays in place byte-for-byte as historical evidence:
its `report.json` and `trng_whole.gds` are hash-pinned inputs of the
floorplan studies (`sim/digital-floorplan-compaction`, `sim/tests/test_floorplan_compaction.py`)
and of the whole-block post-layout chain (`sim/post-layout-whole-block`,
whose committed simulation netlist is bound to that GDS by hash). Both
directories share `layout/bin/compose-whole.py`, `layout/bin/verify-whole.py`
and their two contract tests; nothing in `layout/trng_whole/` was changed.

## Result

| Step | Verdict | Evidence |
|---|---|---|
| input audit: 113 digital DEF pins vs GDS labels vs RTL bits; 18 analog `trng_top` pins vs nets | pass (0 errors) | `report.json` `audits.interface`, `audits.digital_geometry` |
| digital macro bound to its P&R record: GDS, DEF, routed Verilog, abstract netlist, RTL and tool pins are the files `sim/digital-pnr/records/20261224-050637-ab12ca58.json` minted | pass (6/6 hashes) | `audits.pnr_record_binding` |
| analog port audit: 18 declared ports vs a flat extraction of `sampler_core.gds` | pass; 18 distinct extracted nets | `audits.analog_ports` |
| `klt gen-compose` (explicit placement, `top_metal` routing, 107 label-only pins) | **18/18 nets `routed`, 22/22 legs routed, `landed_on_block` true, `unrouted_nets: []`, 107 `pins[]` promoted**, no warnings | `compose.request.json`, `compose.response.json`, `trng_whole.gds` |
| composed-stream connectivity audit (li1..met5, labels) | 18 nets -> 18 distinct clusters; 107 digital external pins isolated; `vddr1`-`vddr4` distinct, none merged with `vdd`/`vss` | `audits.composed_connectivity` |
| combined reference structure audit | pass (123-port `trng_whole`, 11 subckts, digital black box) | `trng_whole.ref.spice` |
| whole-block `klt drc --deck sky130` (curated deck) | **clean, 0 violations** | `drc-informational.json`, `verify/drc.json` |
| mixed-level LVS vs the generated reference | **match, 0 errors; 123/123 ports clean** | `verify/verify.json`, `verify/coverage.md` |
| fault controls (swaps, disconnect, supply short) | **5/5 detected**; the untouched baseline still matches afterwards | `verify/controls/` |
| `compose-whole.py --check` (isolated rebuild) | matches | see "Reproducing" |
| **area** | **Unmet**, 0.10314 mm2 vs 0.05 mm2 (2.06x) | `report.json` `area`, the measurement record below |

Not claimed: post-layout characterization (#174 on this block), density,
antenna, seal ring, foundry sign-off. The verification verdict lives in
[`verify/README.md`](verify/README.md), which is authoritative for coverage
and limitations; `report.json`'s own `status` is the composition-time
statement, as in the four-word directory.

## Macros

| Macro | Revision | Orientation | Origin (x, y) | Placed bbox x0..x1, y0..y1 |
|---|---|---|---|---|
| `dig` | `layout/trng_digital_depth2/trng_digital.gds`, sha256 `2280d2111189174a648799d1a8e472ed10379489badeb6c04ef0ffba345a3118`; P&R record `20261224-050637-ab12ca58` (#702); RTL `eb37fb2dd5540f28467812ebb089d9a5640ff6afe79c36b6269c4fd18d59a66e` | `rotate_180` | (200.0, 211.115) | -11.115..200.0, 0.0..211.115 |
| `ana` | `layout/sampler_core/sampler_core.gds`, sha256 `76d3f856930a1350efcd1357dc2d70191f6779f51f7a96121ec79aef676c347e` (unchanged since the four-word composition) | `mirror_x` | (328.77, 234.705) | 0.0..331.035, 231.12..289.425 |
| `pads` | `trng_whole_pins` (`klt draw`) | none | (0, 0) | 4.07..324.53, 296.565..299.565 |

The floorplan uses [the RTL snapshot](inputs/trng_digital.v) from
`ab12ca5863324231692bb94f59ee125fcd9c02be:digital/rtl/trng_digital.v`,
the source revision recorded by #702. The area measurement describes that
routed revision. Later edits to the live RTL apply to future routes.
`compose-whole.py` checks the snapshot and the other five digital inputs
against the digests in `macros.digital.pnr_record` before publishing.
The original measurement records the live source path and floorplan digest
at measurement time. The replay report records the snapshot path and the
digest of the floorplan that selects it.

### What the new die forced

The two-word DEF die is 211.115 um square (the four-word one was 245.05), and
the four shared pins -- still met3 on the macro's local west edge -- sit in
the reverse y order (`raw_bit` 159.46, `raw_valid` 151.30, `clk` 128.18,
`rst_n` 75.14 local). With the four-word recipe (both macros `mirror_x`) the
digital pins would descend in y while the mirrored analog taps descend in x,
and every one of the four nested-L chords would cross: unroutable on the one
available routing metal. Rotating the digital macro by 180 deg restores
ascending y (51.655, 59.815, 82.935, 135.975) with its pin edge still facing
the analog macro, and puts VGND on the composed topmost met5 stripe again, so
the four-word supply scheme carries over unchanged. `floorplan.json`'s
`_comment` has the derivation. The vertical spacings are the four-word's;
only what the new die forced changed.

The 29 south-edge met2 pins (`bus_wdata[3..31]`) now sit on the composed north
edge (y = 210.873) and remain label-only promotions, as before.

### Supply distribution

- `vss`: `VGND` is tapped on its composed topmost stripe (local y = 18.24,
  composed y = 192.875) at composed x = 184.77 and runs straight north to the
  analog `vss` lane, then on to its boundary pad.
- `vdd`: `VPWR`'s composed topmost stripe (local y = 31.84) is overlaid by
  that `VGND` stripe, so it escapes west through its stripe tip (composed
  x = -3.92) to a lane outside the digital bbox (x = -12.465), along the gap
  lane (y = 223.065) to the analog `vdd` lane (x = 138.77) and up to its pad.
  That 1.35 um excursion is why the bbox starts at x = -13.265.
- `vddr1`..`vddr4`: four dedicated met5 routes of 33.725 um each, never joined
  to each other or to `vdd` (audited on the composed stream). Four independent
  supplies at the boundary pads; no regulator is drawn or implied.
- This is the layout obligation of DR-0003 section 8 / DR-0009 only. Coupling,
  period scatter, IR and every other measurement obligation stay open.

Route lengths (met5, 1.6 um): `raw_bit` 270.03, `raw_valid` 206.21, `clk`
236.30, `rst_n` 167.26, `vdd` 278.57, `vss` 105.19, `en1-4` 37.525 each,
`vddr1-4` 33.725 each, `ring_bit1-4` 60.65 each (`report.json` `routing`).

## Area

Basis: axis-aligned bounding box of all drawn (non-text) geometry of the
composed top cell, routing and pads included, no halo/keep-out/seal ring,
against the README `Area < 0.05 mm2` row, unchanged.

| | Value |
|---|---|
| combined bbox | x -13.265..331.035, y 0.0..299.565 um |
| size | 344.3 x 299.565 um |
| area | 103140.23 um2 = **0.10314 mm2** |
| target | 0.05 mm2 (unchanged) |
| result | **Unmet** (2.06x) |
| macro bboxes | `trng_digital` 0.04457 mm2, `sampler_core` 0.019301 mm2, sum 0.063871 mm2 |

Comparators:

- **Prior drawn baseline, four-word block: 0.126141 mm2** (378.235 x 333.5 um,
  `layout/trng_whole/report.json`, the four-word composition as regenerated on
  klt 0.8.0). The two-word block draws 18.2 % less. (The four-word README, the
  ROADMAP and the compaction records cite 0.126116 mm2, that block's area
  before the regeneration; the difference is 0.02 %.)
- **Strict target: < 0.05 mm2. Unmet.** The digital die alone (0.04457 mm2)
  is now under the target, but the two macros' bboxes sum to 0.063871 mm2, so
  no placement of these two unchanged macros can meet it. That sum is
  arithmetic, not a drawn measurement.
- **0.060740 mm2 study projection:** not a matching comparator. It assumes
  the rep65 + F1 analog configuration (#609, #611), which this build does not
  use, and it is not in this tree.

The append-only measurement record is
`sim/post-layout-whole-block/records/20261224-155234-0fa2c697.json`, and the
characterization report's Area row reads it. Its producer is
[`_mint_area_record.py`](_mint_area_record.py)
(`python3 layout/trng_whole_depth2/_mint_area_record.py`, from the repository
root), which reads this directory's `report.json` and `verify/` and the
four-word `report.json`. Each run writes a new timestamped record, so run it
only when a new measurement is wanted, not to check the committed one.
It refuses, writing nothing, if the verification or fault-control reports are
not about the composed layout. The record supersedes `20261224-135140-ae7270a8`, whose power-history limit
said #308 had run on the four-word block. That one superseded
`20261224-125205-aa9996cb`, which recorded the routing and
composing PDKs as one field. That one superseded `20261224-100326-8e3721e5`,
which called the verifying open_pdks install the pinned one.

## Reproducing

```bash
# klt 0.8.0 (layout/pdk.json klt_version_pin), KLayout 0.30.12. A worktree
# venv: uv venv .venv && uv pip install --python .venv "klayout-tools==0.8.0" "klayout==0.30.12"
export PATH="$PWD/.venv/bin:$PATH"
python3 layout/bin/compose-whole.py layout/trng_whole_depth2/floorplan.json --check      # isolated rebuild, diff, exit 1 on drift
python3 layout/bin/compose-whole.py layout/trng_whole_depth2/floorplan.json --informational-drc   # republish + drc-informational.json
python3 layout/bin/verify-whole.py all --spec-dir layout/trng_whole_depth2      # DRC, extraction, LVS, coverage, fault controls
python3 layout/bin/verify-whole.py audit --spec-dir layout/trng_whole_depth2     # DRC coverage audit
python3 layout/bin/verify-whole.py estimates --spec-dir layout/trng_whole_depth2 # density / antenna estimates
python3 layout/bin/verify-whole.py check --spec-dir layout/trng_whole_depth2     # reproduce the committed verification
python3 layout/test_compose_whole.py       # composition contract, both blocks
python3 layout/test_verify_whole.py        # verification evidence contract, both blocks
```

The same contract as the four-word directory: the build runs in a scratch
directory and publishes only after every audit passed, and `--check` rebuilds
and diffs the stable fields, the canonical geometry hash and every text
artifact. Both `--check`s are on the nightly (`.github/workflows/pdk-nightly.yml`).

### Hashes

| Artifact | sha256 |
|---|---|
| `floorplan.json` | `7a683eab950ee5b71727b2fc08b98bd7c844204d50c73f630a35641e04f71b03` |
| `trng_whole.gds` | see `report.json` `outputs`; canonical geometry 180873 merged polygons, 44115 labels, 39 layers, `6c3e7364616ff7f5cecd5abaeb33e8da5f7b320110bb9ec7655f4934f66e02b8` |
| `trng_whole.ref.spice` | `report.json` `outputs` |
| digital inputs | `report.json` `inputs_sha256`, equal to the #702 record's `geometry_sha256` / `input_hashes` |

Every input and output digest is in `report.json`; `layout/test_compose_whole.py`
re-hashes each of them.

## Tools and the open_pdks mismatch

Composing tools: klt `0.8.0` (`layout/pdk.json` `klt_version_pin`), KLayout
0.30.12, the same tagged release the #702 macro was routed with. The digital
macro was routed on, and this block was composed and verified on, open_pdks
`f6eeac7dad085ffcc829ccfd721f7b4ce39edcf7` (the fleet install), while
`layout/pdk.json` pins `c6d73a35f524070e85faff4a6a9eef49553ebc2b`; the analog
macro was composed on the pinned one. `report.json` `tool` records
`macro_open_pdks`, `composing_open_pdks` and the reconciliation. The re-pin
is #314 and is not resolved here. The four-word composition, minted on the
pinned PDK, rebuilds byte-identically on `f6eeac7d`, which is the evidence
that the compose step does not depend on the difference; the nightly runs
both `--check`s on the pinned PDK.

## Files

Same names as `layout/trng_whole/`: `floorplan.json` (hand-authored,
justified inline), `compose.request.json` / `compose.response.json`,
`pins.draw.*` / `trng_whole_pins.gds`, `trng_whole.gds`,
`trng_whole.ref.spice`, `interface.md` / `interface.json`, `report.json`,
`drc-informational.json`, and `verify/` (the #173 verification set).
