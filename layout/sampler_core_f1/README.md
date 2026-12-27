# layout/sampler_core_f1

**The whole `sampler_core` chain -- four rings, their buffers, the XOR
combining tree and the six-`sampler_dff` digitizer bank -- with the
six-sampler bank folded from one 330.96 um row into two rows of three
(the F1 fold of the area-limiter study, issue #609): composed
DRC-clean, LVS-clean and `klt erc`-clean.** The committed
[`layout/sampler_core/`](../sampler_core/README.md) is untouched: this is
built beside it, on the curator's "build beside, not over" ruling, the way
[`layout/sampler_core_min/`](../sampler_core_min/README.md) was. Same design
subckt (`design/sampler_core.spice`), same child GDS files, same LVS
reference. Adopting it in `layout/trng_whole/` is issue #611's, not this
directory's.

Record date 2026-12-24, on `main` at `ea37deb7`.

## Result

| Step | Verdict | Evidence |
|---|---|---|
| `klt drc --deck sky130` | **clean, 0 violations** (the committed cell's 62-rule coverage on deck `sha256:ba0f9788…`, unchanged) | `drc.json` |
| `klt extract --deck sky130` | **264 devices (132 nfet, 132 pfet), 152 nets**, 130 pins | `extract.json`, `sampler_core_f1.spice` |
| `klt lvs` vs. `design/sampler_core.spice`'s `.subckt sampler_core` | **match** -- 264/264 devices, 152/152 nets, 0 errors (the one recorded mismatch is the documented `topology.flattened` notice, as for the committed cell) | `lvs.json`, `sampler_core_f1.ref.spice` |
| `klt erc` | **clean, 0 findings**; `vddr1`-`vddr4`, `vdd`, `vss` each resolve to exactly one island; all six tie declarations checked | `erc.json`, `erc-supply-spec.json` |

**Geometry.** Composed frame `x -2.265..216.485, y -3.585..78.355 um`:
**218.750 x 81.940 um = 17,924.375 um2** (the issue's 17,924.4), the
child-bbox envelope from the adopted `ro_array_core` and `sampler_dff`
dimensions at database-unit precision -- no route protrudes on any edge, so
nothing has to be reported under the issue's protrusion clause. Against the
committed one-row cell (331.035 x 58.305, 19,301 um2) that is **-7.1 %
macro area and -112.285 um of width**, the envelope the issue quoted from its
baseline table (`218.750 x 81.940`). The array is the committed child stream
placed once, unrotated, at `(0, 47.270)`; `test_sampler_core_f1.py`'s
geometry group shows every non-routing layer of both children inside the
composed cell exactly where the children's own streams have them.

`sampler_core_f1.gds` is
`sha256:c876a1cd359888b2de2491e0d2862c7e0aebe64b4d8bc1a273cdb8a50e11ba8e`.
Built and re-verified on **klt 0.8.0** (KLayout 0.30.14, the pinned build's
engine), open_pdks `c6d73a35f524070e85faff4a6a9eef49553ebc2b`, curated
`sky130` deck `sha256:ba0f97887e3d231aec8b54f1f52f2941ded0228f0234b6759712bcaca0e942e6`
-- `layout/pdk.json`'s pins.

## The fold

| instance | committed origin | F1 origin | transform |
|---|---|---|---|
| `sb` | (0, 0) | (0, 0) | unchanged |
| `sv` | (55.66, 0) | (55.66, 0) | unchanged |
| `sr1` | (111.32, 0) | (111.32, 0) | unchanged |
| `sr2` | (166.98, 0) | (0, 23.635) | (-166.98, +23.635) |
| `sr3` | (222.64, 0) | (55.66, 23.635) | (-166.98, +23.635) |
| `sr4` | (278.3, 0) | (111.32, 23.635) | (-166.98, +23.635) |
| `ro_array_core` | (0, 23.635) | (0, 47.270) | (0, +23.635) |

Both rows sit at the recipe's own 55.66 um pitch; the second row is one
inter-row offset (23.635 um, the committed array offset) above the first and
the array one more above that, so both routing channels keep the committed
cell's 12.9 um height and the composition keeps the array's east edge
(216.485) as its own. The issue's implementation guidance named these
coordinates; nothing in them was re-derived. Everything downstream of
`place` was.

## The descriptor

[`cell.json`](cell.json) has fifteen stages: the committed chain with its
two data-stage pairs and its four-stage vss strap each folded into one
stage per layer, plus four new `riser_*` stages. Stage comments in the file
say, per stage, what moved and what was measured.

| stage | layer | what it draws |
|---|---|---|
| `place` | - | six `sampler_dff` instances at the F1 origins |
| `route_supplies` | met1 | vdd and vss chains, one per row (row 1's legs are the committed text) |
| `route_ctrl` | met2 | clk and rst_n chains, one per row, each leg the committed shape at its row's height |
| `riser_m1a`, `riser_m2a`, `riser_m1b`, `riser_m2b` | met1 / met2 / met1 / met2 | **new:** join the two rows' four chains through the inter-instance gaps |
| `place_array` | - | one `ro_array_core` at (0, 47.270) |
| `data_m1` | met1 | the six d stubs, the array-side escapes, and ro1's eastward haul |
| `route_data` | met2 | the `xo`, `ro1`-`ro4` hauls, re-aimed at the folded rows |
| `vss_strap1`, `vss_strap2` | met2, met1 | the vss strap out of the array and the row-2 vss rail's east extension |
| `vdd_strap1`, `vdd_strap2`, `vdd_strap3` | met1, met2, met1 | the committed vdd strap, translated, and the row-2 vdd rail's east extension |

The committed `data_m1`/`data2_m1` and `route_data`/`route_data2` pairs
became one met1 stage and one met2 stage; their routes are the same legs.

**The risers.** Each gap between two instances holds only the four shared
buses, so it is a free column between them, and the two rows' gaps line up
(same pitch, same x). The supplies go through the sb|sv gap, clk and rst_n
through the sv|sr1 gap:

- `vss` is row 1's bottom rail to row 2's bottom rail; it crosses the met2
  clk lane and rst_n haul on met1 and the row-1 vdd rail (met1) on a 2 um
  met2 bridge at y 6.0..8.0 -- 2 vias.
- `vdd` is row 1's top rail to row 2's top rail: met2 from the rail at
  y = 7.0 to y = 21.0, over the channel and row 2's vss rail, then met1
  under row 2's clk lane and rst_n haul -- 2 vias.
- `clk` leaves its row-1 lane on met2, ducks under the row-1 rst_n haul on
  met1 (y 4.0..6.0), and lands on row 2's lane on met2 -- 2 vias.
- `rst_n` leaves the row-1 haul on met2, crosses to y = 21.0, ducks under
  row 2's clk lane on met1 (y 21.0..22.9) and lands on row 2's haul -- 2
  vias.

Columns 51.3 (vss) / 52.6 (vdd) and 107.3 (clk) / 108.6 (rst_n), 0.8 and
1.3 um apart, so no 0.42 um via pad comes within 0.14 um of its neighbour's
wire. Eight via1 cuts in all join the rows: the cell draws 259 where the
committed cell draws 253 (those eight, less the two the vss strap's dropped
met2 bridge needed), with mcon (717) and licon1 (2180) counts unchanged.

**ro1 goes round the rows.** `sr1`'s d input is in row 1 at x = 117.985,
which in row 2 is `sr4`'s own d column, so the committed channel haul cannot
drop there any more. ro1 now leaves its committed west-edge escape at
y = 40.0 and runs east along the channel on **met1** to x = 165, east of
both rows, then met2 down to y = 13 and back west to sr1's stub top. On
met1 it passes under every met2 descent into row 2 without interaction.
This is the one route in the cell that got substantially longer (+117.7 um).

**ro2, ro3 and ro4 shorten.** Each now drops from its committed west- or
east-margin column straight into the row-2 stub below it, through the row-2
vdd rail on met2 as the committed cell did through the one row's. ro2 and
ro3 keep the committed ordering -- ro3, the further target, takes the higher
lane (42.8 vs 42.0) and the eastern column -- so neither crosses the other's
descent. `xo`'s west-margin column (x = -1.5) now also passes sr2's west
margin, which is met2-free exactly as sb's is.

**The straps land on row 2.** The array's vdd and vss access points are the
committed ones, translated. The vdd strap keeps its committed column (the
x = 213.7 jog, the met2 bridge past the array-internal bar) and the same
17.8 um drop, which now ends on the second row's top rail; the vss strap no
longer runs east to x = 218 (which would have
protruded 1.6 um past the envelope) but follows the array's own east riser
straight south. Both then run west along the row-2 rail to sr4's own rail as
one L-shaped leg. East of sr4 both rows are empty, so the 53 um extensions
cross nothing but ro1's met2 leg, and the vdd extension stops at x = 213.7 so
the vss drop never meets it -- which is why the committed met2 bridge over
the sampler row's vdd rail is gone.

**Measured routing.** gen-compose's own `route_length_um`, summed over the
fifteen stage responses: **2,000.5 um against the committed cell's
2,096.9 um (-96.4 um, -4.6 %)**. The study's dry run expected ~+220 um of
added routing. Measured, the two straps do add +202 um (their rail
extensions, alongside ro1's +117.7 um detour and ro4's +27.9), but the
per-row chains, risers included, are 134 um shorter and ro2/ro3 are 334 um
shorter, because their hauls no longer cross half the cell. Drawn metal
area barely moves: met1 681.9 -> 733.0 um2, met2 722.6 -> 665.7 um2. The
study's "+220 um" was a pre-routing estimate; the routed cell's own number
is this one.

**Friction filed** (this repo's canary protocol): the first build drew each
rail extension and the strap landing on it as two same-net legs meeting
end-to-end, and every stage composed `routed: true` while `klt drc` found
two `met1.width.1` notches at each junction, between the two legs' 45-degree
end caps. Redrawn as one L-shaped leg (above), clean. Filed generically as
[klayout-tools#11063](https://github.com/2AMLogic/klayout-tools/issues/11063);
same family as the closed "same-net notch only `klt drc` sees" issues, on
the released 0.8.0.

## The 18 analog access points

`sampler_core_f1.gds` carries no top-level pin shapes; each boundary
connection is a point on drawn conductor, as in the committed cell. These
are [`layout/trng_whole/floorplan.json`](../trng_whole/floorplan.json)'s 18
`analog_ports` in the folded frame -- the handoff #611 consumes. Each was
probed on its layer in the composed stream; the sixth column is the label
set of the net found there.

| port | x (um) | y (um) | layer | width (um) | net labels (fold) | committed (x, y) |
|---|---|---|---|---|---|---|
| `en1` | 5.74 | 49.470 | li1 (67/20) | 0.42 | `en,en1,g_en` | (5.74, 25.835) |
| `en2` | 61.04 | 49.470 | li1 | 0.42 | `en,en2,g_en` | (61.04, 25.835) |
| `en3` | 116.34 | 49.470 | li1 | 0.42 | `en,en3,g_en` | (116.34, 25.835) |
| `en4` | 171.64 | 49.470 | li1 | 0.42 | `en,en4,g_en` | (171.64, 25.835) |
| `vddr1` | 15.0 | 53.270 | met2 (69/20) | 0.42 | `vddr,vddr1,…` | (15.0, 29.635) |
| `vddr2` | 70.0 | 53.270 | met2 | 0.42 | `vddr,vddr2,…` | (70.0, 29.635) |
| `vddr3` | 132.0 | 53.270 | met2 | 0.42 | `vddr,vddr3,…` | (132.0, 29.635) |
| `vddr4` | 180.0 | 53.270 | met2 | 0.42 | `vddr,vddr4,…` | (180.0, 29.635) |
| `vdd` | 190.0 | 54.770 | met2 | 0.42 | `vdd,vdd_b1..b4,vdd_x1..x3,…` | (190.0, 31.135) |
| `vss` | 144.0 | 58.070 | met2 | 0.42 | `vss,vss_x1..x3,…` | (144.0, 34.435) |
| `clk` | 108.0 | -1.700 | met2 | 0.17 | `clk,ctrlb,inv_clk_clk_via,…` | unchanged |
| `rst_n` | 124.0 | 5.000 | met2 | 0.17 | `rst_n,nand_m_en,nand_s2_en` | unchanged |

The six q outputs, **by instance and both coordinates**, since sr2/sr3/sr4
now share x positions with sb/sv/sr1 and a y off by one inter-row offset
still lands on a q pad -- the wrong sampler's. Each is the instance's own
`q` net (`a,inv_q_y,nand_s2_a,q,y`, in-cell labels), six distinct nets, each
confined to its own instance's footprint:

| port | instance | x (um) | y (um) | layer | committed (x, y) |
|---|---|---|---|---|---|
| `raw_bit` | `sb` | 44.9 | 2.710 | met2 (69/20), 0.42 | unchanged |
| `raw_valid` | `sv` | 100.56 | 2.710 | met2, 0.42 | unchanged |
| `ring_bit1` | `sr1` | 156.22 | 2.710 | met2, 0.42 | unchanged |
| `ring_bit2` | `sr2` | 44.9 | **26.345** | met2, 0.42 | (211.88, 2.71) |
| `ring_bit3` | `sr3` | 100.56 | **26.345** | met2, 0.42 | (267.54, 2.71) |
| `ring_bit4` | `sr4` | 156.22 | **26.345** | met2, 0.42 | (323.2, 2.71) |

The instance identity is measured, not inferred from x: for each pad the
probed net's whole geometry lies inside that instance's bounding box, and
each sampler's `d` pad is on the design's net (`sb`←`xo`, `sv`←`vdd`,
`sr1`←`ro1`, `sr2`←`ro2`, `sr3`←`ro3`, `sr4`←`ro4`). The committed
floorplan's rule `q = origin + (44.9, 2.71)` holds unchanged; only
`sampler_origins_um` changes, and `clk`/`rst_n` still land on the row-1
chains at the committed coordinates.

## The ERC ties

`erc-supply-spec.json` is the committed spec with its six `ties[]`
`well_boxes` carried through the fold by
[`erc-fold-ties.py`](erc-fold-ties.py): every box by the transform of the
geometry it asserts (42 sampler boxes by (-166.98, +23.635), 69 array boxes
by (0, +23.635), 42 unchanged). The script refuses to write unless the tap
(65/44) and nwell (64/20) area inside each tie's boxes is identical in the
two streams -- and that check caught something: the committed substrate list
has one 2 um-proximity cluster spanning the sr1|sr2 gap (x 159.43..166.68),
whose two taps the fold separates. It is split into sr1's box in place and
sr2's box one fold away, so `substrate_vss` has 65 boxes where the committed
spec has 64. Stackup, vias and nets are the committed spec's verbatim.

## Reproducing

From the repo root, with `klt` 0.8.0 on `PATH` (`layout/pdk.json`;
`uvx --from "klayout-tools==0.8.0" klt …` on a host whose shared install
differs):

```bash
python3 layout/bin/compose-cell.py layout/sampler_core_f1/cell.json --check
klt erc layout/sampler_core_f1/sampler_core_f1.gds \
  layout/sampler_core_f1/erc-supply-spec.json --format json > /tmp/erc.json
diff /tmp/erc.json layout/sampler_core_f1/erc.json        # (1)
uv run --no-project --with klayout==0.30.14 python -I \
  layout/sampler_core_f1/erc-fold-ties.py                 # rewrites the spec; diff it
python3 layout/test_sampler_core_f1.py                    # the contract below
```

(1) `erc.json` records the KLayout engine it ran on; a host whose klt 0.8.0
bundles a different engine will differ in that one field only. `klt erc`
exits 4 on this run because its antenna half is `not_checked` without
`--pdk`; the verdict to gate on is `erc_status` (clean), as the committed
cells' own ERC records do. Both the spec and the report reproduce byte for
byte from these two commands.

Regenerating the cell end to end:
`python3 layout/bin/compose-cell.py layout/sampler_core_f1/cell.json` writes
every stage artifact, the GDS, `drc.json`, `extract.json`, `lvs.json`;
then `klt erc … > layout/sampler_core_f1/erc.json` as above. The nightly
`compose-cell.py --check` globs `layout/*/cell.json` and picks this cell up.

| file | sha256 |
|---|---|
| `sampler_core_f1.gds` | `c876a1cd359888b2de2491e0d2862c7e0aebe64b4d8bc1a273cdb8a50e11ba8e` |
| `cell.json` | `75a8c15b82c8b9a8972e16ff5732cb1185f94b68b0e9afc8688187bcb8898ecb` |
| `erc-supply-spec.json` | `5bb830e3f6f76b1253a859fab8c700e03fef23758b4da36e3692f8f9e464e161` |
| `erc.json` | `412532dced6dd59e0a7d47e64dd413672b61533018a91452469cb2ec6a0db8e3` |
| `drc.json` | `e52df6c9cf3c4f1d8fb50425d20c993ba6b1d027850d9155b7b2d630e51552fa` |
| `lvs.json` | `c52841fbbed924723ec2c0bb6288b66b146662788092d2b1b632a9e3d1135509` |
| `sampler_core_f1.spice` (extracted) | `71355d4bb28d951d8ef09f7f9c0a0384fa9352154268b035964509e74492ecf4` |

`extract.json` itself is not listed: it records its own run time
(`timing`), so its file hash is not stable from run to run even though its
verdict fields and the netlist it writes are -- which is what
`compose-cell.py --check` compares.

Inputs (the issue's baseline table, unchanged on `main`):
`ro_array_core.gds` `4d285a2ca755a357fcec0d1bce8a5ba87cf473cd6c0bc1898797e4f682ad56fe`,
`sampler_dff.gds` `b86a56bc1bff6929826f99171a817f5475bee05f510aa1448f95938271492a7e`.
`place_array.compose.response.json` records the array's
`source_digest` `sha256:edb710e3…`, the same digest the committed cell's own
`place_array` response records for the same file.

[`../test_sampler_core_f1.py`](../test_sampler_core_f1.py) pins all of the
above: the descriptor's origins and single array placement, the input
hashes, the four verdicts and their hashes, the bbox at database-unit
precision, the children's non-routing geometry in place, and the 18 access
points. Its geometry group needs python `klayout` and skips without it; it
is not wired into `ci.yml`, which `signoff/block-manifest.json` item 10
pins by hash.

## What is and is not signed off

**Is:** DRC-clean on `klt`'s curated sky130 deck, LVS-matching the design
netlist, `klt erc`-clean with every supply in one island, reproducible from
`cell.json`, inside the F1 envelope.

**Is not:**

- **Not a design change and not adopted.** The committed `sampler_core`
  remains the ratified baseline and `layout/trng_whole/` still composes it;
  whether the whole block takes the fold is #611's compose/verify, and the
  Area target's verdict does not move on a macro-only number.
- **Not characterised.** No PEX extraction or post-layout simulation of this
  cell exists; the committed cell's post-layout decks ran on its geometry.
  The fold changes every inter-block route's length and moves the array one
  row further from three of the samplers, so its parasitic statement is
  expected to differ and is unmeasured. Any entropy or timing claim for the
  folded floorplan awaits that.
- **Not sign-off DRC.** Whole-block project verification on `klt`'s decks,
  with the same 62-rule coverage and the same uncovered layers (the three
  label layers) as the committed cell.
- **No route-length model beyond one number.** The 2,000.5 um above is
  drawn-wire length, not resistance or capacitance.
