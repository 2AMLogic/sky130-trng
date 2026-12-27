# design/candidates

Netlist-level **candidates**: variants of the committed design that exist to
be laid out and measured, not to be simulated as the design. Nothing here is
ratified, nothing here is netlisted from a schematic, and nothing under
`design/*.spice` or `design/xschem/` changes when a candidate is added -- so
every committed record that pins the committed libraries by hash still
replays.

A candidate directory holds a generator and the libraries it derives from the
committed netlists. Each library is the committed text with a stated,
counted, machine-checked change, so `diff design/<cell>.spice
candidates/<name>/<cell>.spice` is the whole definition of the candidate.

| candidate | what it changes | why it exists |
|---|---|---|
| [`xor2-min/`](xor2-min/) | the eight main-structure devices of `.subckt xor2` at half width (pfet 1.68 -> 0.84 um, nfet 0.84 -> 0.42 um at L = 0.15 um) | issue #921's G+X power candidate (operator ruling `d19-w7-f5`): the layout cells `layout/xor2_min`, `layout/ro_array_core_min`, `layout/sampler_core_min` are compared against these libraries by `klt lvs`, and the candidate's pre-layout simulation leg inlines them |

A candidate becomes the design only by an operator decision; that change
would then go through `design/xschem/` and `design/netlist.py` like any
other.
