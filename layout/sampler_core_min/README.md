# layout/sampler_core_min

**The whole `sampler_core` chain -- four rings, their buffers, the XOR
combining tree and the six-`sampler_dff` digitizer bank -- with the
half-width XOR tree of [`layout/ro_array_core_min/`](../ro_array_core_min/README.md)
inside it: composed DRC-clean and LVS-clean.** This is the layout of the
sizing study's measured G+X candidate (issue #921, operator ruling
`d19-w7-f5`). Candidate G, sampler clock gating, is a clock waveform and
draws nothing; candidate X is these three `xor2_min` instances. The committed
[`layout/sampler_core/`](../sampler_core/README.md) is untouched.

[`layout/pex-sampler-core-min/`](../pex-sampler-core-min/README.md) extracts
this cell; `sim/sampler-core-sizing-study/records/` carries what was measured
on that extraction.

This directory is **generated**: do not edit `cell.json` by hand.

```bash
python3 layout/bin/variant-cells.py --check                                     # descriptor == base + the stated change
python3 layout/bin/variant-cells.py                                             # (re)write it (after ro_array_core_min is built)
python3 layout/bin/compose-cell.py layout/sampler_core_min/cell.json --check
python3 layout/bin/compose-cell.py layout/sampler_core_min/cell.json
```

Build order is `layout/xor2_min`, then `layout/ro_array_core_min`, then this
cell: its `place_array` stage places `../ro_array_core_min/ro_array_core_min.gds`.

## Result

| Step | Verdict | Evidence |
|---|---|---|
| `klt drc --deck sky130` | **clean, 0 violations** | `drc.json` |
| `klt extract --deck sky130` | **264 devices (132 nfet, 132 pfet), 152 nets**, 130 pins | `extract.json`, `sampler_core_min.spice` |
| `klt lvs` vs. the candidate library's `.subckt sampler_core` | **match** -- 264/264 devices, 152/152 nets, 0 errors (the one recorded mismatch is the documented `topology.flattened` notice, as for the committed cell) | `lvs.json`, `sampler_core_min.ref.spice` |

Composed frame `x -2.265..328.77, y -3.585..54.72 um`, identical to
`sampler_core`'s. `sampler_core_min.gds` is
`sha256:ef94c04d3d9692ae88368236346d154f4434f89848e8ae5ae73774ea16ce1b6a`.
klt 0.8.0 / KLayout 0.30.12 / open_pdks `c6d73a35f524070e85faff4a6a9eef49553ebc2b`.

## The descriptor is the committed one plus four substitutions

`layout/bin/variant-cells.py` derives it from `layout/sampler_core/cell.json`
by counted exact-text substitutions: the `ro_array_core` instance points at
`../ro_array_core_min/ro_array_core_min.gds` (cell `ro_array_core_min`), the
cell is renamed and the LVS reference re-pointed at
`design/candidates/xor2-min/sampler_core.spice`. All fourteen stages, every
placement origin, every route waypoint, every hand-declared port (the
`ro1`..`ro4`/`xo` taps into the array at their exact coordinates, the supply
straps) and the scan scripts' measured claims are the committed text, because
`ro_array_core_min` keeps `ro_array_core`'s footprint and port coordinates.
The cell composed DRC-clean with no hand edit.

## What is and is not signed off

**Is:** DRC-clean on `klt`'s curated sky130 deck and LVS-matching the
candidate library, reproducible from `cell.json`.

**Is not:**

- **Not a design change.** The committed `sampler_core` remains the ratified
  baseline until an operator decision adopts the candidate.
- **Not `klt erc`.** The committed cell's `erc.json` (issue #154, T1 item 11)
  is not repeated here: it needs klt 0.6.0 and the candidate's supply
  geometry -- rails, straps, ties -- is the committed drawing.
- **Not the committed cell's scan scripts re-run.** `data-path-scan.py`,
  `vdd-strap-scan.py` and `vss-strap-scan.py` measure routes this candidate
  does not change.
- **Not sign-off DRC, and not whole-block.** `layout/trng_whole/` composes
  the committed `sampler_core`; no candidate top level exists.
