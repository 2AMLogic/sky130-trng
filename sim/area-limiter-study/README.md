# area-limiter-study

This study evaluates the structural options in DR-0010 against the
`< 0.05 mm2` whole-block area target (#599). The current geometry
record measures the F1 supply extensions from the drawn met1 rails, models
an RO1 bridge on met3, and gives candidate output lanes for both folds.
It supersedes the prior December geometry estimates. The November gate
record supplies the digital synthesis and functional measurements. The gate
record links its raw artifacts through its committed manifest.
[Current floorplan estimates](records/20261206-151929-59a79273.md) ·
[Source gate measurements](records/20261121-082710-14fc78f.md) ·
[Historical and current replay revisions](#reproducing)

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

## Area comparison

The four-word GDS occupies **0.126116 mm²**. Composition overhead accounts
for 37.1% of that footprint. Two stacking rectangles contain 75.2% of the
overhead. Aligning the west edges of the same macros increases the bounding
box by 659 µm² in one pair and saves up to 10,715 µm² in another.

All 18 recorded rows use square digital macros, following the rep65
floorplan request (aspect ratio 1.0). On the rep65 baseline the lowest
fixed-pin-edge estimate is **0.061219 mm²** for F1 with the FIFO-2 study
variant, 0.011219 mm² above the target. The estimated digital die occupies
the most area, followed by F1. The lowest edge-aligned estimate is
**0.055898 mm²**, for F2 (recorded, not recommended). Both assume the three Q-tap pairs reach distinct
met5 lanes with at least 7 µm pitch. The fixed-edge estimate omits a new
escape corridor for the four taps west of the digital east edge at x = 200 µm.
[Fold geometry and all floorplan rows](records/20261206-151929-59a79273.md)

### Digital area and FIFO depth

At TT, 25 °C, 1.80 V, FIFO storage accounts for 10,542.6 µm² of the
four-word mapping and 4,722.0 µm² of the 16,129.2 µm² two-word study
variant. Assigning its 2,939.1 µm² shared and unassigned cells to the
health tests would put them at 5,713.0 µm², above FIFO storage. The adopted
two-word production RTL maps to 16,264.3 µm² unconstrained. DR-0004 §4.4
records its service deadlines and standby leakage estimate.
[Gate measurements](records/20261121-082710-14fc78f.md) · [Gate replay revisions](#reproducing) ·
[Production mapping](../digital-synthesis/records/20261203-175028-5587b2ac.md) ·
[DR-0004](../../spec/decision-records/DR-0004-sky130-digital-section-architecture.md)

Rep65 routed the **50 kHz constrained** September netlist (SHA-256
`9d2b8aed…`). Its 22,099.9456 µm² of synthesized cells correspond to 58.48%
of the 37,787.5 µm² die. After repair, 23,431.2 µm² of cells occupy
62.01% of the die or 69.88% of the 33,532.2 µm² core. The area study
scales from the **unconstrained** September netlist (`d03e7f46…`),
which maps to 22,203.7952 µm². Dividing that area by the rep65 die area
gives 58.76%. Its reciprocal, 1.702, is the assumed die area per unit of
unconstrained synthesized area across the two runs.
[September synthesis record](../digital-synthesis/records/20260910-001436-a4c3194.md) ·
[Rep65 routing record](../digital-repaired-compaction/records/20261010-105914-824542d.md) ·
[Rep65 netlist provenance](../digital-repaired-compaction/runs/20261010-092825-main/rep65-slew0531/pnr-output.json)

With F1 fixed, a **114.78 µm digital square** gives equality at 0.050000 mm².
Alignment adds 2.15 µm of escape width and reduces the allowable square side
to 112.58 µm. At the cross-run scaling above, the fixed-edge square allows
about **7,741 µm²** of synthesized cells. Reaching equality would require
cuts of about 8,390 µm² for the study variant or 8,520 µm² for production.
Removing all 4,722.0 µm² of FIFO storage and 186.4 µm² of FIFO control
attributed in the study variant would still leave 11,221 µm². Even if
repaired cells occupied 80% of that square die, using the same cross-run
conversion would give a synthesized budget of only
114.78² × 0.80 × (22,203.7952 / 23,431.2) ≈ 9,990 µm².

Aspect ratio matters because F1 already sets the width. For example, giving
the estimated 27,449.47 µm² FIFO-2 die F1’s full 220.4 µm width would
reduce its height to 124.544 µm. With the same escape, lanes and pads,
the aligned bounding box would be 222.55 × (124.544 + 112.085) µm, or
0.052662 mm². At equality this width would allow about 14,580 µm² of
synthesized cells under the same scaling. This rectangular sensitivity
calculation sits outside the 18 rows and has no pin-access or routing check.

The same-tool four-to-two reduction of 6,073.3 µm² includes logic changes.
There is no synthesis measurement for depths one or zero. Two is the
minimum depth that can hold a second queued word behind the word being read.
The sibling study also relates FIFO depth to the area budget, idle power
and streaming service time.
[gf180-trng DR-0019](https://github.com/2AMLogic/gf180-trng/blob/13e78e4a/spec/decision-records/DR-0019-area-row-versus-output-fifo-dominated-digital-section.md) ·
[gf180-trng DR-0020](https://github.com/2AMLogic/gf180-trng/blob/13e78e4a/spec/decision-records/DR-0020-fifo-depth-set-to-two-against-power-area-and-streaming.md)

### Electrical limits of the folds

F1 retains the ring row and folds six samplers into two rows. Including the
VSS landing gives a 220.400 × 81.940 µm envelope. The met1 rail extensions
total 110.830 µm. Summing the modeled route polylines adds 280.49 µm gross
and saves 281.71 µm net, counting overlapping segments separately. The
array’s internal buffer-to-XOR routing stays in place. On the branches to
sampler D pins, RO2 and RO3 each lose 166.98 µm, RO1 gains 23.635 µm and
two via2 transitions, and RO4 gains 27.85 µm. The XOR output (`xo`)
gains 23.635 µm on its route to the bit sampler, changing the load at
which the root resolves a pulse.

DR-0003’s schematic measurements give a worst-corner combining ceiling of
6 and N = 4 edge retention of 0.559–0.678. DR-0006 §1 reports
0.6996–0.8208 across its extracted **array** grid. For the **unfolded
sampler core**, the November PEX comparison gives 0.500805 schematic and
0.550755 extracted at TT, 27 °C, 1.80 V. Extracted retention spans
0.478407–0.649328 across 12 corners, with the minimum at SS, −40 °C,
1.98 V. The PEX report measures retention at N = 4. To establish a
post-layout combining ceiling, #609 needs the resolvable pulse width
`w_90` and loaded ring period for matched folded and unfolded extractions.
The met3 bridge and met4 Q taps require the routing roles introduced in
klayout-tools#2738. #611 tracks folded whole-block composition.
[DR-0003 schematic measurements](../../spec/decision-records/DR-0003-sky130-trng-operating-point.md) ·
[DR-0006 array measurements](../../spec/decision-records/DR-0006-array-level-post-layout-and-wstv-decorrelation.md) ·
[November sampler-core PEX record](../pex-sampler-core/records/20261121-001303-7330672.md) ·
[Per-corner PEX values](../pex-sampler-core/runs/20261121-001303-7330672/pex-report.json)

F1 changes the supply path and places clocked samplers opposite one another.
The 0.17 µm wide met1 extensions run 53.265 µm from row B to the VDD
strap and 57.565 µm to VSS. This placement study models their lengths
only. Qualifying F1 requires extracted supply and return resistance and
switching current to determine droop at the ring rails. At SS, −40 °C,
1.62 V, DR-0012 puts static margin exhaustion at 3.93 mV below nominal.
The three pairs of samplers now face each other across a 12.965 µm gap
(23.635 µm row pitch less 10.670 µm sampler height) and share a clock.
DR-0009 measured one row. Repeat its tied/float/solo substrate comparison
on the folded sampler core to assess coupling with both rows switching.
[DR-0012 supply-quality bracket](../../spec/decision-records/DR-0012-ro-array-supply-quality-requirement.md) ·
[DR-0009 substrate comparison](../../spec/decision-records/DR-0009-sampler-core-substrate-bracket-and-wstv-decorrelation.md)

F2 is recorded, not recommended. Its
163.98 × 137.24 µm envelope (3,208 µm² analog area increase, 0.055898 mm²
edge-aligned with a square FIFO-2 macro) reuses `ro_array_core`’s
48.395 × 34.595 µm `ring4`-to-east-edge and full vertical array spans
(rather than the 41.000 × 5.520 µm `ro_ring5` master alone) as an
unverified routing and support-cell allowance for the four output buffers
and three XOR cells. Substituting the bare 5.520 µm `ro_ring5` child
height at 55.3 µm pitch reduces F2’s height to 108.165 µm and the
edge-aligned square-macro estimate to 0.051018 mm² at the assumed rep65
scale. That sensitivity cannot bound the production footprint. For example,
if the same 16,129.2 µm² of synthesized cells occupied 70% of the core
and the core occupied 88.74% of the die as in rep65, the digital square
would have a 161.14 µm side. The same bare-ring geometry would then give
(163.98 + 2.15) × (161.14 + 108.165 + 20.005 + 10.14) µm², or
0.049747 mm². Both calculations omit support-cell placement and routing.
The production comparison requires the routed two-word macro (#702) and
its composed outline (#703).
F1 preserves ring spacing; F2 gives each ring a vertical neighbour, with
the skew required for decorrelation still unmeasured (DR-0003 §8).
Injection locking could reduce raw min-entropy below the row 3 floor. A
drawn F2 needs a decorrelation measurement and DR-0009’s tied/float/solo
substrate comparison.
[DR-0009 substrate comparison](../../spec/decision-records/DR-0009-sampler-core-substrate-bracket-and-wstv-decorrelation.md)

### Market comparison

Kote et al. report 0.029 mm² and up to 20 Mb/s for a fabricated 130 nm
generator with time-multiplexed metastability sources. Its source and
readout cover a different set of functions from this block’s continuous
health tests, conditioner and dual output paths. The comparison supplies
no competitive replacement area for A-2. The production two-word
footprint awaits routing and composition in #702/#703. The choice between
A-1 and A-2 remains with the operator.
[Kote et al., Radioengineering 27(3), pp. 796–805 (2018)](https://www.radioeng.cz/fulltexts/2018/18_03_0796_0805.pdf)

For A-1 (hold the area target),
the gf180 sibling adopted option C in DR-0019, recording its miss and
holding the same limit while it settled FIFO depth. DR-0020 then selected
two words per path.
[gf180-trng DR-0019](https://github.com/2AMLogic/gf180-trng/blob/13e78e4a/spec/decision-records/DR-0019-area-row-versus-output-fifo-dominated-digital-section.md) ·
[gf180-trng DR-0020](https://github.com/2AMLogic/gf180-trng/blob/13e78e4a/spec/decision-records/DR-0020-fifo-depth-set-to-two-against-power-area-and-streaming.md)

## Reproducing

Replay clarification (2026-12-06). For the November gate record’s historical
geometry (items 2 and 4), use
the harness at `557b63049fe08d4284f7fcf8cf12be63586e1956`. That revision
gives an F1 width of 218.675 µm and a fixed-edge minimum of 0.060740 mm²
with square digital macros. The December geometry includes the VSS landing
and gives 220.400 µm and 0.061219 mm² respectively. Replay the current
geometry from the November gate measurement with the following command.
[December geometry record](records/20261206-151929-59a79273.md)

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
