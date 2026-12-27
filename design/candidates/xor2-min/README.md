# design/candidates/xor2-min

The committed design with one change: `.subckt xor2`'s eight main-structure
devices (`XMp1`..`XMp4`, `XMn1`..`XMn4`) at half their committed width -- the
sky130 minimum-width pair the gate's own input inverters already use (pfet
0.84/0.15 um, nfet 0.42/0.15 um). This is candidate **X** of the
[sampler-core sizing study](../../../sim/sampler-core-sizing-study/README.md)
(issue #921), funded as a layout and measurement increment by the operator
ruling `d19-w7-f5`.

| file | what it is |
|---|---|
| `make.py` | derives both libraries from `design/*.spice`; `--check` fails on drift |
| `ro_array_core.spice` | `design/ro_array_core.spice` with `.subckt xor2` halved -- the LVS reference of `layout/xor2_min` and `layout/ro_array_core_min` |
| `sampler_core.spice` | `design/sampler_core.spice` with `.subckt xor2` halved -- the LVS reference of `layout/sampler_core_min` and the candidate's pre-layout simulation leg |

```bash
python3 design/candidates/xor2-min/make.py          # (re)write both libraries
python3 design/candidates/xor2-min/make.py --check  # exit 1 on drift, write nothing
```

## The rewrite is a copy, not a derivation

Each halved card carries, token for token, the `L`/`W`/`nf`/`ad`/`as`/`pd`/
`ps`/`nrd` of the committed inverter device of the same flavour in the same
`.subckt xor2`, and `nrs` from its continuation card. The arithmetic halving
-- `W`/2, `AD`/`AS`/2, `PD`/`PS` less twice the width lost, `NRD`/`NRS`
doubled -- is checked against those tokens to 1e-12 and the derivation
refuses to run if the two disagree, so a committed netlist that no longer has
this shape is an error rather than a silently different candidate. Exactly
eight cards are rewritten; every other line is the committed text. The
sizing study's `gatex` projection applied the same rewrite in memory to the
same netlists (`make-ts20u-requests.py: design_resize`); the body of
`sampler_core.spice` here is byte-identical to its output.

Subckt names are kept, so each library is a drop-in replacement for its
committed twin: `klt lvs` compares `layout/xor2_min` against `.subckt xor2`
of `ro_array_core.spice` here, exactly as `layout/xor2` is compared against
`design/ro_array_core.spice`.

## Not the ratified design

`design/README.md`'s sizing table still describes the committed gate. This
candidate has no schematic and `design/netlist.py` does not export it.
Adopting it is an operator decision that awaits the measured result
(`sim/sampler-core-sizing-study/records/`).
