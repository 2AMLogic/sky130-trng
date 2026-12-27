# ro-array-idle-leakage

Issue #201. **Idle / leakage survey** of the committed pre-layout `design/sampler_core.spice` (the four-ring
`ro_array_core`, XOR tree and six `sampler_dff`) with its enables low (rings gated off through `ro_nand2`) and the
sampler idle: `.op` supply current at tt/ss/ff x -40/27/125 C x 1.62/1.8/1.98 V, combined with the library's digital
leakage at a mapped Liberty view. Everything here is **simulation-derived and provisional until silicon**.

The [original four-word survey](records/20261106-185750-8deaf42.md) supplied
the 27 analog operating points and the estimate behind the 200 µW idle target
adopted in [DR-0018](../../spec/decision-records/DR-0018-idle-power-target.md).
The two-word FIFO replay combines those analog responses with the 1,748-cell
digital mapping that preceded the #909 repair. It gives 84.87 µW at the worst
corner including the 125 °C digital extrapolation.
[Two-word standby record](records/20261203-170822-4eb71307.md)
The repaired RTL maps to 1,774 cells; re-summed the same way it gives 85.31 µW
at that corner, with the analog term unchanged. That record includes the
inventory check and replay command.
[Standby record after #909](records/20261225-184528-b70da6f1.md)

The #1003 ALARM fix alone maps to 1,721 cells at 50 kHz. Replaying the same
analog responses and Liberty views gives 85.90 µW at ff / 125 °C / 1.98 V
including the digital extrapolation.
[Standby record after #1003](records/20261227-195433-20240afe.md)

With both #1002 and #1003, the 50 kHz mapping has 1,753 cells. The
worst estimate is 85.96 µW at ff / 125 °C / 1.98 V including extrapolation.
[Combined standby replay](records/20261227-204027-bad53a4d.md)

| File | Role |
|---|---|
| `testbench/tb_idle.spice` | assembled `sampler_core`, en1..4 = 0, clk = 0, rst_n = Vk, per-rail current sensors, sampler latches clamped to their stable state |
| `testbench/tb_idle_leaf.spice` | the same leaf cells as independent instances at their idle input levels: the "leaf-cell sum" the assembled current is compared against (contention-path signature, DR-0007) |
| `make-requests.py` | writes the `klt sim` requests (`idle` and `leaf` legs, one request per process, 27 units each, `analysis.kind = op`, currents as `expr` measurements); `--probe` writes one single-unit request for a local debug run |
| `analysis/idle_leakage.py` | reduction: analog-to-Liberty view mapping, aggregation, flags, worst corners, record minting (`--emit-record REQDIR`) and replay (`--check`) |
| `records/<id>.{md,json}` | append-only record |
| `corners/<id>/` | exactly what was submitted and the raw `klt sim` responses |
| `../tests/test_idle_leakage.py` | unit tests: all 27 grid points map to a named view, 125 C points flagged extrapolated, tt -40 C fallback, aggregation, flags, invalid-unit rejection |

Reproduce the original four-word survey with `python3 sim/ro-array-idle-leakage/make-requests.py REQDIR`, then submit the grid as `klt sim --batch-set
REQDIR/*/request.json` (fleet backend; never hand `ngspice` loops), save each request's report as `REQDIR/<name>/resp.json`,
then `python3 sim/ro-array-idle-leakage/analysis/idle_leakage.py --emit-record REQDIR`.

### Generate the two-word standby record

From the repository root, use klayout-tools 0.4.0, Yosys 0.67+post and the
open_pdks revision `f6eeac7dad085ffcc829ccfd721f7b4ce39edcf7`.
Set `PDK_ROOT` to the directory containing `sky130A`. Reuse the six saved
analog responses and select the newly synthesized 50 kHz mapping explicitly.

```bash
study=sim/ro-array-idle-leakage
bundle="$study/corners/20261106-185750-8deaf42"
work=$(mktemp -d)
for plan in "$bundle"/*.plan.json; do
  name=$(basename "$plan" .plan.json)
  mkdir -p "$work/requests/$name"
  for input in plan.json request.json netlist.cir; do
    cp "$bundle/$name.$input" "$work/requests/$name/$input"
  done
  gzip -dc "$bundle/$name.klt-sim.json.gz" > "$work/requests/$name/resp.json"
done
klt synthesize digital/flow/constrained-50khz/synthesize-trng-digital-50khz.json \
  --pdk sky130A --format json > "$work/50khz-synthesize-output.json"
python3 "$study/analysis/idle_leakage.py" --emit-record "$work/requests" \
  --synth-output "$work/50khz-synthesize-output.json" \
  --liberty-dir "$PDK_ROOT/sky130A/libs.ref/sky130_fd_sc_hd/lib"
```

The writer records the selected file, its SHA-256 and its complete cell
inventory. The pre-#909 two-word mapping has 1,748 cells and gives 84.87 µW
combined standby at ff / 125 °C / 1.98 V with digital extrapolation; the
repaired one has 1,774 cells and gives 85.31 µW. Omitting
`--synth-output` selects the original 2,320-cell mapping and reproduces
114.87 µW at that corner with the same analog responses.

## Method notes that a reader needs

- **Original four-word digital term.** `cell_leakage_power` summed over the mapped `trng_digital` instance counts of
  `sim/digital-synthesis/runs/20260910-001436-a4c3194/50khz-constrained-synthesize-output.json` (2320 cells). The issue
  text cites record `20261015-214950-df2fc8b` for the counts; that record is the lag-count prototype study and has no
  `trng_digital` instance list, so the `trng_digital` synthesis record is used. Liberty leakage is a flat, state-averaged
  figure, not a worst-state one.
- **Corner mapping** (fixed, see the `idle_leakage.py` docstring): same process; nearest listed temperature; supply at or
  above Vdd for tt/ff, nearest for ss. The library has no 125 C view (hottest 100 C), no tt -40 C view and no tt
  1.62/1.98 V view, so every 125 C digital figure is a lower bound; a separate, labelled exponential-in-T column
  extrapolates it. The recommendation uses the extrapolated worst case.
- **Latch state.** At `clk = 0` each `sampler_dff` slave latch holds its last sampled value, so the `.op` is
  under-determined and has an unstable mid-rail solution (`s = qb` about 0.85-0.9 V) with uA of crowbar current. The
  first grid run landed on it in several units (e.g. ff / 27 C / 1.8 V: 78 uA on the vdd rail). A `.nodeset` hint and
  tighter solver options each only moved the problem to another corner, so the slave node `s` of every flip-flop is now
  held by an ideal source at the rail of the stable state it holds after sampling its own idle input (`q = d`). The
  current each clamp supplies is measured and reported (`i_cl_*`; share of the block current: median 2.7 %, max 4.5 %,
  flagged above 5 %).
- **Solver options.** `gmin = 1e-15`, `abstol = 1e-15`, `reltol = 1e-6`: the default `gmin` (1e-12 S across every junction) is
  not negligible against sub-nA standby currents (leaf deck, ss / -40 C / 1.98 V: 2.7e-10 A at the default vs 1.2e-10 A).
  Raising `itl1` / `gminsteps` as well made other corners fail, so they are not set.
- **Invalid units are rejected, not trusted.** `klt sim` reports a unit that hit ngspice's non-convergence fallbacks as
  `pass` (with a `nonconvergence` diagnostic) and can return negative supply currents; the analysis rejects any unit
  with that diagnostic or a negative rail current. One leaf-deck unit (ss / -40 C / 1.98 V) is rejected this way and its
  leaf cross-check is recorded as unavailable; its assembled-deck figure is valid and unaffected.
- **Run history.** Five earlier grids were submitted and discarded before any was committed (the un-clamped deck with
  metastable latch states; the `.nodeset` deck; a deck with `itl1`/`gminsteps`; and two clamp-deck variants with the
  validity gate being added), each for the reason above. Only the final grid is recorded.
- **Local cross-check** (test plan): a single-unit `klt sim --backend local` run of the final deck at tt / 27 C / 1.8 V
  gives 8.577555 nA, identical to the fleet unit.
- **Not established**: any silicon figure; post-layout leakage; a worst-state digital figure; the idle current of other
  states (rst_n low, clk toggling); fs/sf corners; Monte Carlo.
- **Tool gaps filed** (generic, `2AMLogic/klayout-tools`): #5077 (an `op` of a bistable circuit silently converges to the
  unstable mid-rail solution; no way to pin or detect node states), #5078 (`analysis.kind: "op"` requires an empty
  `args` key). Related existing: #1626 (no leakage field in `klt synthesize`), #2492 (`fail_on_diagnostic`).
