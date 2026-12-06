# area-limiter-study

This study evaluates the structural options in DR-0010 against the
`< 0.05 mm2` whole-block area target (#599). The current geometry
record measures the F1 supply extensions from the drawn met1 rails, models
an RO1 bridge on met3, and gives candidate output lanes for both folds.
It supersedes the prior December geometry estimates. The November gate
record supplies the digital synthesis and functional measurements. The gate
record links its raw artifacts through its committed manifest.
[Current floorplan estimates](records/20261205-031517-1c886990.md) ·
[Source gate measurements](records/20261121-082710-14fc78f.md)

* **Item 1 (measured, `level: gate`)**: functional area attribution of the
  September four-word unconstrained `trng_digital` netlist — every one of the 2320
  mapped instances owns exactly one row (FIFO storage anchors = the 128
  `raw_mem` + 128 `cond_mem` Q-driven bits), rows sum to the committed
  22,203.7952 µm2 against the pinned Liberty deck
  (`sha256:8e78e14…`). Includes a same-tool baseline control synthesis and
  the two-word study variant (`harness/variant_fifo2.v`) with RTL and
  mapped-netlist comparisons against the model at both depths. Its FIFO
  storage occupies 29.3% of mapped area and the shared cells can change
  the ranking. Production uses separate two-word RTL.
  [Production mapping and equivalence](../digital-synthesis/records/20261203-175028-5587b2ac.md)
* **Item 2 (estimated — placement dry run)**: folded `sampler_core`
  arrangements from the committed cell recipe's own geometry. F1 (samplers
  3+3, ring row byte-identical) is the recommended estimate.
* **Item 3 (measured inputs, exact arithmetic)**: the composition-overhead
  account — non-macro area of the drawn four-word block decomposed into
  five disjoint rectangles.
* **Item 4 (estimated)**: combined options on the `rep65-slew0531` baseline
  and the committed 40 % baseline, with confidence labels, the
  reachability verdict and the largest remaining limiter.

Nothing here modifies `digital/rtl/`, any committed `layout/` cell, any
decision-record option or the `< 0.05 mm2` row. The whole-block figures
that are not composed-and-verified are labelled estimates, as in #226/#251.

## Reproducing

For the November gate record’s historical geometry (items 2 and 4), use
the harness at `557b63049fe08d4284f7fcf8cf12be63586e1956`. That revision
gives an F1 width of 218.675 µm. For current floorplan comparisons, replay
the December geometry (F1 width 220.400 µm) from the November gate measurement.

```sh
python3 sim/area-limiter-study/harness/run-study.py --geometry-from 20261121-082710-14fc78f
```

The gate replay reads the original four-word RTL from Git commit
`a4c3194f38b9a13225ad6ebd0c70d82ec73df90c` and checks its SHA-256 against
the recorded synthesis input before using it as the control. Use a checkout
containing that commit for the following commands.

Cold start (needs `klt`, a native `yosys`, `iverilog`, and an installed
sky130A PDK whose `sky130_fd_sc_hd__tt_025C_1v80` Liberty deck hashes to
`sha256:8e78e144…` — the deck the 20260910-001436-a4c3194 synthesis record
pins; both `~/.volare` and `~/.ciel` roots are searched):

```
python3 sim/area-limiter-study/harness/run-study.py                 # dry run
python3 sim/area-limiter-study/harness/run-study.py --emit-record   # + record
```

Per-piece reruns: `attribute_digital_area.py --liberty <deck> --out …`,
`fold_sampler_core.py`, `composition_overhead.py`, `combine_options.py`
(each is stdlib-only and prints its own JSON). For synthesis, use
`run-study.py` with the templates in `harness/requests/`. The runner
creates `four-word-control.v` in its workdir and fills in the source
path in `baseline-control.json` before submitting the request.
