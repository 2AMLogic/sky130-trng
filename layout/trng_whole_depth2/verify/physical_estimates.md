# Whole-block physical estimates (issue #283)

**Informational geometry estimates only -- NOT foundry sign-off. The pinned curated sky130 deck ships no density and no antenna rules, so no foundry window, threshold, runset or pass/fail stands behind any number here. Simulation- and extraction-derived estimates are provisional until silicon.**

## Definitions (part of the artifact's contract)

### density

- **quantity**: per-window drawn-area fraction of a layer: unioned geometry area inside the window / clipped window area inside the boundary
- **counted_layers**: poly, li1 and met1..met5 DRAWING layer/datatypes, resolved through the pinned deck layer table (inputs.layer_map); pin, label and marker datatypes are not counted
- **geometry**: unioned, hierarchy- and transform-flattened shapes of the layer under the top cell: overlaps and repeated instances are counted once
- **boundary**: the top cell's bounding box (density.boundary)
- **window_um**: 100.0
- **stride_um**: 100.0
- **window_provenance**: ARBITRARY choice: the pinned curated deck has no density rule and no window dimensions (see drc_coverage_audit.json), so nothing foundry-defined is implied. Tiles run row-major from the boundary's lower-left corner and are clipped at the boundary
- **denominator**: the window's own area inside the boundary, so a partial window at the boundary edge is judged against the area it actually has; zero-area windows are skipped and counted, never divided by
- **grid_validation**: the computation refuses window_um <= 0, stride_um <= 0 and stride_um > window_um

### antenna

- **quantity**: naive cumulative antenna ratio per electrical net and level: (sum of li1..level conductor area attributed to the net) / (summed MOS gate W*L on that net)
- **levels**: ['li1', 'met1', 'met2', 'met3', 'met4', 'met5']
- **ratio_convention**: cumulative from li1 upward is the primary, emitted ratio; the per-level areas themselves are committed too, so any other convention is re-derivable from the same artifact
- **conductor_source**: a flat li1/met1..met5 + mcon/via connectivity extraction of the committed GDS (compose-whole.py flat_extract: metal-level connectivity only, no device recognition). A conductor component is attributed to a gate net only when every label it carries is in that gate net's label set and in no other gate net's; everything else is excluded and counted
- **gate_source**: the committed klt extraction extract.json.gz: each analog MOSFET's gate net (named by its own label set) and its params w_um * l_um
- **gate_area**: W*L summed per gate net, um2; only the analog (non-abstracted) devices' gates are known
- **digital_exclusion**: every gate inside the abstracted digital standard cells is EXCLUDED -- cell-internal gate geometry does not exist in the committed extraction. The exclusion is reported against a defined denominator (placed device-bearing instances: analog devices + abstracted instances), never an invented area fraction; see coverage.gate_area.digital_exclusion
- **zero_gate_nets**: a conductor component whose only candidate net has zero known gate area is EXCLUDED from the ratios and COUNTED; a zero-gate net never produces an infinite ratio or a pass
- **unmatched_gate_nets**: a gate net with no attributable conductor component is listed and excluded (its metal cannot be identified by label alone)
- **not_modelled**: ['process sequencing (a real antenna rule applies per process step, not to the finished stack)', 'diode relief', 'side-wall / perimeter conductor area', 'foundry threshold values']
- **verdict**: none: ratios are estimates for human review; there is no pass/fail against any foundry antenna rule anywhere in this artifact

## Density

Boundary: top-cell bbox (-13.265, 0.0) .. (331.035, 299.565) um, 103140.2295 um2. Grid: 100.0 um x 100.0 um tiles (arbitrary choice -- see definitions), 12 counted windows, 0 skipped as zero-area. Denominator is the clipped window area inside the boundary. No threshold is applied: a density number here is not a density-rule verdict.

| layer | drawn um2 | whole-block density | windows | density min | max | mean |
|---|---|---|---|---|---|---|
| `poly` (66/20) | 4486.011 | 0.043494 | 12 | 0.000000 | 0.146416 | 0.037829 |
| `li1` (67/20) | 10880.091 | 0.105488 | 12 | 0.000000 | 0.314011 | 0.092543 |
| `met1` (68/20) | 12369.255 | 0.119927 | 12 | 0.000000 | 0.336686 | 0.104689 |
| `met2` (69/20) | 4737.538 | 0.045933 | 12 | 0.000000 | 0.127947 | 0.041134 |
| `met3` (70/20) | 1406.406 | 0.013636 | 12 | 0.000000 | 0.055709 | 0.011726 |
| `met4` (71/20) | 4715.353 | 0.045718 | 12 | 0.000000 | 0.120218 | 0.039329 |
| `met5` (72/20) | 7521.216 | 0.072922 | 12 | 0.000000 | 0.113140 | 0.064141 |

## Naive antenna ratios

Cumulative conductor area / gate W*L per net and level. Estimates only: process sequencing, diode relief, side-wall area and foundry thresholds are not modelled, and there is no pass/fail here.

| level | nets rated | worst ratio | worst net |
|---|---|---|---|
| `li1` | 33 | 126.69 | `VGND|g_vss_m1|inv_clk_vss|inv_mc_vss|..s_x1|vss_x2|vss_x3` |
| `met1` | 33 | 333.03 | `VGND|g_vss_m1|inv_clk_vss|inv_mc_vss|..s_x1|vss_x2|vss_x3` |
| `met2` | 33 | 350.61 | `VGND|g_vss_m1|inv_clk_vss|inv_mc_vss|..s_x1|vss_x2|vss_x3` |
| `met3` | 33 | 358.13 | `VGND|g_vss_m1|inv_clk_vss|inv_mc_vss|..s_x1|vss_x2|vss_x3` |
| `met4` | 33 | 480.36 | `VGND|g_vss_m1|inv_clk_vss|inv_mc_vss|..s_x1|vss_x2|vss_x3` |
| `met5` | 33 | 615.21 | `VGND|g_vss_m1|inv_clk_vss|inv_mc_vss|..s_x1|vss_x2|vss_x3` |

Worst nets by cumulative met5 ratio (of 33 rated):

| net | gate um2 | gates | components | cumulative ratio per level |
|---|---|---|---|---|
| `VGND|g_vss_m1|inv_clk_vss|inv_mc_vss|..s_x1|vss_x2|vss_x3` | 18.000 | 20 | 1 | li1=126.7 met1=333.0 met2=350.6 met3=358.1 met4=480.4 met5=615.2 |
| `a|inv_q_y|inv_q_y_via|inv_q_y_via2|na..via2|q|ring_bit1|y` | 0.252 | 2 | 1 | li1=9.0 met1=10.4 met2=17.8 met3=18.7 met4=24.3 met5=445.6 |
| `a|inv_q_y|inv_q_y_via|inv_q_y_via2|na..via2|q|ring_bit2|y` | 0.252 | 2 | 1 | li1=9.0 met1=10.4 met2=17.8 met3=18.7 met4=24.3 met5=445.6 |
| `a|inv_q_y|inv_q_y_via|inv_q_y_via2|na..via2|q|ring_bit3|y` | 0.252 | 2 | 1 | li1=9.0 met1=10.4 met2=17.8 met3=18.7 met4=24.3 met5=445.6 |
| `a|inv_q_y|inv_q_y_via|inv_q_y_via2|na..via2|q|ring_bit4|y` | 0.252 | 2 | 1 | li1=9.0 met1=10.4 met2=17.8 met3=18.7 met4=24.3 met5=445.6 |
| `en|en1|g_en` | 0.252 | 2 | 1 | li1=3.0 met1=3.7 met2=4.4 met3=5.3 met4=10.8 met5=285.4 |
| `en|en2|g_en` | 0.252 | 2 | 1 | li1=3.0 met1=3.7 met2=4.4 met3=5.3 met4=10.8 met5=285.4 |
| `en|en3|g_en` | 0.252 | 2 | 1 | li1=3.0 met1=3.7 met2=4.4 met3=5.3 met4=10.8 met5=285.4 |

## Coverage and exclusions

- Gate W*L known for 264 analog devices over 37 gate net(s), 61.452 um2 total; 0 device(s) lacked params and are counted, not dropped.
- Digital exclusion: all gates inside 6390 abstracted standard-cell instances (67 cell types) are excluded -- 0.039675 of 6654 placed device-bearing instances have known gate area. Gate-net side: 33 rated, 0 listed with zero known gate area (never rated, never infinite), 4 with no attributable conductor geometry (listed in the JSON).
- Conductor side: 5829 flat components, 1961 labeled, 69 attributed to a gate net, 0 ambiguous (label set shared between gate nets), 1892 labeled but matching no gate net, 3868 unlabeled. Attributed-area fraction per level: li1=0.229893, met1=0.332552, met2=0.114055, met3=0.098239, met4=0.470142, met5=0.449543.

## Regeneration

```
python3 layout/bin/verify-whole.py estimates   # regenerate both files
python3 layout/bin/verify-whole.py check       # drift gate (fails on any difference)
```

Both files are generated from one document; neither is hand-edited.
