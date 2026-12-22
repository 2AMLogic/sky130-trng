# layout/ro_array_core_min

**The entropy-source array with its three `xor2` instances replaced by
[`layout/xor2_min/`](../xor2_min/README.md) -- composed DRC-clean and
LVS-clean.** It is the array half of candidate X of the
[sampler-core sizing study](../../sim/sampler-core-sizing-study/README.md)
(issue #921, operator ruling `d19-w7-f5`), built beside the committed
[`layout/ro_array_core/`](../ro_array_core/README.md), which is untouched.

This directory is **generated**: do not edit `cell.json` by hand.

```bash
python3 layout/bin/variant-cells.py --check                                   # descriptor == base + the stated change
python3 layout/bin/variant-cells.py                                           # (re)write it (after layout/xor2_min is built)
python3 layout/bin/compose-cell.py layout/ro_array_core_min/cell.json --check
python3 layout/bin/compose-cell.py layout/ro_array_core_min/cell.json
```

Build order is `layout/xor2_min` first: this cell places
`../xor2_min/xor2_min.gds`.

## Result

| Step | Verdict | Evidence |
|---|---|---|
| `klt drc --deck sky130` | **clean, 0 violations** | `drc.json` |
| `klt extract --deck sky130` | **132 devices (66 nfet, 66 pfet), 96 nets**, 86 pins | `extract.json`, `ro_array_core_min.spice` |
| `klt lvs` vs. the candidate library's `.subckt ro_array_core` | **match** -- 132/132 devices, 96/96 nets, 0 errors (the one recorded mismatch is the documented `topology.flattened` notice, as for the committed cell) | `lvs.json`, `ro_array_core_min.ref.spice` |

Composed frame `x -0.585..216.485, y -3.51..31.085 um`, identical to
`ro_array_core`'s. `ro_array_core_min.gds` is
`sha256:32ebef95219c770498cb9bcda9eeb24704cffd73146b5be819531459bec12e7c`.
klt 0.8.0 / KLayout 0.30.12 / open_pdks `c6d73a35f524070e85faff4a6a9eef49553ebc2b`.

The device and net counts equal the committed array's because the candidate
changes widths, not topology: against `design/candidates/xor2-min/
ro_array_core.spice` all 132 devices match, and the leaf control in
`layout/xor2_min/` shows `klt lvs` refuses these widths against the
committed library -- so this match is a match to the half-width gate.

## The descriptor is the committed one plus four substitutions

`layout/bin/variant-cells.py` derives it from `layout/ro_array_core/cell.json`
by counted exact-text substitutions: the three `xor2` instances (`xa1`,
`xa2`, `xa3`) point at `../xor2_min/xor2_min.gds` (cell `xor2_min`), the cell
is renamed and the LVS reference re-pointed at the candidate library. Every
placement origin, every route waypoint, every hand-declared port and all six
stages are the committed text.

That is enough because `xor2_min` keeps `xor2`'s footprint and every port
coordinate this descriptor declares on it -- `a`, `b`, `y`, `y_m1`, `b_m1`,
the `vdd` and `vss` stubs -- so the composition is geometrically the committed
drawing with three smaller cells inside. It composed DRC-clean with no
hand edit; the met1 stubs the array draws over the `xor2` footprints
(`ro1`..`ro4` to `xa*.a`/`xa*.b`, the `y_m1`/`b_m1` landings) land on the same
nets' metal as before.

## What is and is not signed off

**Is:** DRC-clean on `klt`'s curated sky130 deck and LVS-matching the
candidate library, reproducible from `cell.json`.

**Is not:** not a design change (the committed `ro_array_core` remains the
ratified baseline), not sign-off DRC, and not characterized on its own -- the
array-level `layout/pex-array/` has no candidate sibling because nothing
measures the candidate array alone; its measurement is the whole-chain one,
`layout/pex-sampler-core-min/`.

The committed array's own extras are not repeated here: `lvs-negative-controls.py`
(the width and topology controls, which belong to the committed cell's
four-ring sizing) and `vss-tap-scan.py` are unchanged by this candidate and
stay where they are.

## Files

As for `layout/ro_array_core/`: `cell.json` (generated), the per-stage
`*.compose.request.json` / `*.compose.response.json` and `*.gds`, the
composed `ro_array_core_min.gds`, and `drc.json`, `extract.json`,
`ro_array_core_min.spice`, `lvs.request.json`, `lvs.json`,
`ro_array_core_min.ref.spice`.
