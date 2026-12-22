# layout/xor2_min

**The combining-tree XOR gate with its main structure at half width, composed
DRC-clean and LVS-clean -- the layout half of candidate X of the
[sampler-core sizing study](../../sim/sampler-core-sizing-study/README.md)
(issue #921, operator ruling `d19-w7-f5`).** It is a *candidate* cell: the
committed [`layout/xor2/`](../xor2/README.md) is untouched, so every record
pinned to it still replays, and this cell sits beside it with the same
footprint and the same ports.

`design/candidates/xor2-min/ro_array_core.spice`'s `.subckt xor2` is the
committed gate with `XMp1`..`XMp4` at 0.84 um and `XMn1`..`XMn4` at 0.42 um
(L = 0.15 um) -- the pair the gate's own input inverters already use. Same
twelve devices, same ten nets; only four widths differ.

This directory is **generated**: do not edit `cell.json` by hand.

```bash
python3 layout/bin/variant-cells.py --check                              # descriptor == base + the stated change
python3 layout/bin/variant-cells.py                                      # (re)write it from layout/xor2/cell.json
python3 layout/bin/compose-cell.py layout/xor2_min/cell.json --check    # rebuild and compare verdicts
python3 layout/bin/compose-cell.py layout/xor2_min/cell.json            # rebuild in place
python3 layout/xor2_min/lvs-negative-control.py                          # from this directory, after a rebuild
```

Run those on the pin in `layout/pdk.json`: klt 0.8.0, KLayout 0.30.12,
open_pdks `c6d73a35f524070e85faff4a6a9eef49553ebc2b` through `PDK_ROOT`
(`volare enable --pdk sky130 c6d73a35...`).

## Result

| Step | Verdict | Evidence |
|---|---|---|
| `klt gen-compose` (stage `core`, li1) | **13/13 net legs routed** (`vdd` x5, `mid`, `y` x3, `vss` x4), 12 endpoints promoted as bare pins | `core.compose.response.json` |
| `klt gen-compose` (final stage, met1) | **8/8 net legs routed** (`a`, `an`, `b`, `bn`, two legs each), 0 warnings | `compose.response.json` |
| `klt drc --deck sky130` | **clean, 0 violations** | `drc.json` |
| `klt extract --deck sky130` | **12 devices (6 nfet, 6 pfet), 10 nets**, 8 pins | `extract.json`, `xor2_min.spice` |
| `klt lvs` vs. the candidate library's `.subckt xor2` | **match** -- 12/12 devices, 10/10 nets, 0 mismatches, 0 errors | `lvs.json`, `xor2_min.ref.spice` |
| LVS negative controls | the same layout **mismatches** the committed unhalved library (0/12 devices) and a gate-swapped reference; the unperturbed candidate reference reproduces the match | `lvs-negative-control.py`, `lvs-negative-control.json` |

Composed frame `x -6.25..16.175, y -1.625..14.12 um`, identical to `xor2`'s,
and the GDS top cell's extent is `xor2`'s database unit for database unit
(`-6.885, -1.625 .. 17.085, 16.085 um`). `xor2_min.gds` is
`sha256:bd727b5f3b3a1cec80ec9b61a0bb13dc22a4b910585e25c62970bb5ac2ccf5dc`.
Generated on klt 0.8.0 / KLayout 0.30.12, curated deck content hash
`sha256:ba0f97887e3d231a...`.

The negative control is the load-bearing one for this cell. The candidate
differs from the committed gate only in eight widths, so a `klt lvs` that did
not compare `W` would match the same layout against either library and the
match would not say which gate was built. It does compare: against
`design/ro_array_core.spice` every one of the 12 devices is unmatched.

## The resize: four widths, four origins, nothing else

`layout/bin/variant-cells.py` derives this descriptor from
`layout/xor2/cell.json` by counted exact-text substitutions, so
`diff ../xor2/cell.json cell.json` is the whole change:

| block | change |
|---|---|
| `mp13`, `mp24` (PMOS series pairs) | `w_um` 1.68 -> 0.84; origin `y` 13.84 -> 13.42 |
| `mn34`, `mn12` (NMOS series pairs) | `w_um` 0.84 -> 0.42; origin `y` 2.58 -> 2.79 |
| `nwt1`, `nwt2`, `pst`, `inv_a`, `inv_b` | unchanged |
| every route waypoint, every pin, both stages' layer roles | unchanged |
| `lvs.reference` | `design/candidates/xor2-min/ro_array_core.spice` |

Each row origin is moved by exactly the half-width its devices lost, in the
direction that keeps the diffusion edge the pads sit on where it was. The
result, read off the two cells' committed `klt gen` responses:

| port | `xor2` | `xor2_min` |
|---|---|---|
| `mp13`/`mp24` `U0_S0`, `U0_D0`, `U0_S1` | y = 13.00 um | y = 13.00 um (unchanged) |
| `mn34`/`mn12` `U0_S0`, `U0_D0`, `U0_S1` | y = 3.00 um | y = 3.00 um (unchanged) |
| `mp13`/`mp24` gates | y = 11.40 um | y = 11.82 um |
| `mn34`/`mn12` gates | y = 4.18 um | y = 3.97 um |

Because every source/drain pad kept its coordinate, the whole li1 stage
(`vdd`, `mid`, `y`, `vss`) is the committed drawing. Only the met1 gate nets
see moved endpoints, and `gen-compose` re-routes those to the new gate
positions on its own: DRC-clean on the first build, no waypoint edited.

**Why pad positions are the interface.** The parents never look inside this
cell. `layout/ro_array_core/cell.json` declares ports on `xor2` by coordinate
-- `y` at xor2-local `(1.55, 13.0)`, the `vdd` stub on the attic leg at
`(-1.12, 13.8)`, the `vss` stub on the substrate tap at `(3.92, -1.29)`, the
`y_m1`/`b_m1` landings -- and routes to them. `layout/test_variant_cells.py`
checks, from the committed `klt gen` responses, that all twelve pad
coordinates are unchanged and that the three `xa*` instances' declared ports
are the committed ones; `layout/ro_array_core_min` then places this cell with
the committed descriptor and nothing else, which is why that cell composes
DRC-clean without one route moved.

## What is and is not signed off

**Is:** the composed `xor2_min.gds` is DRC-clean under `klt`'s curated sky130
deck and LVS-matches the half-width `.subckt xor2`, with the match shown
width-sensitive, and every step's request/response is committed beside the
stream and reproducible from `cell.json` alone.

**Is not:**

- **Not sky130 sign-off DRC** -- the same curated-subset qualification as
  `layout/xor2/README.md` states; read `drc.json`'s `coverage` block.
- **Not a design change.** This is a candidate laid out to be measured; the
  committed design, its netlists and `layout/xor2` are the ratified baseline
  until an operator decision adopts the candidate.
- **No standalone characterization here.** The gate's measured behaviour is
  the sizing study's, on the assembled cell:
  `layout/pex-sampler-core-min/` extracts `sampler_core_min`, and
  `sim/sampler-core-sizing-study/records/` carries the power, loaded-ring
  period and sampler-output readings.

## Files

| File | What it is |
|---|---|
| `cell.json` | the descriptor `layout/bin/compose-cell.py` drives -- generated by `layout/bin/variant-cells.py` from `layout/xor2/cell.json` |
| `gen/*.gen.json`, `gen/*.gds` | per-block `klt gen` responses and streams (the seven generated blocks) |
| `core.compose.request.json` / `core.compose.response.json` | stage `core` (li1) |
| `compose.request.json` / `compose.response.json` | the final stage (met1) |
| `core.gds` | stage `core`'s composed stream |
| `xor2_min.gds` | the composed candidate cell |
| `drc.json`, `extract.json`, `xor2_min.spice`, `lvs.json`, `lvs.request.json`, `xor2_min.ref.spice` | the verification trail, as for every cell under `layout/` |
| `lvs-negative-control.py`, `lvs-negative-control.json` | the width and topology controls that show the match is not vacuous |
