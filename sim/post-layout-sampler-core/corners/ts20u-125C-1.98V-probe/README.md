# `x_snap_valid` LOW at ff / +125 C / 1.98 V extracted: the probe (issue #865)

PR #628's hot 20 us run ([`../ts20u-125C-1.98V/report.json`](../ts20u-125C-1.98V/report.json))
read `x_snap_valid` = 0.000397 V at the 35.3 us snapshot while the three other
`*_snap_valid` legs read 1.98 V. `raw_valid` should be deterministic:
`design/sampler_core.spice` ties the `d` pin of its sampler (`xsv`) to `vdd`.

**Root cause: an extraction artifact, not a sampler failure and not the deck.**
The committed PEX library wires the port named `raw_valid` to the sampler whose
input is the combining node `xo`. The 0.000397 V is a correctly captured and
correctly held sample of `xo`, which was LOW at the 20.32 us capture edge. The
`vdd`-tied sampler drives the port named `ring_bit1`, and that port read 1.98 V
in both extracted reports (`x_snap_bit1`).

## Why the ports are misnamed

`layout/pex-sampler-core/pex.json` names the six sampler outputs through
explicit, order-sensitive aliases on the extractor's `$N` net names.
`layout/sampler_core/lvs.json` (`status: match`), the record the descriptor
says they were built from, assigns four of them differently since the cell chain
was regenerated in `3588d770`:

| extractor net `...|nand_s2_a_via2|q|y` | `pex.json` alias | `lvs.json` reference | input of the sampler that drives the port |
|---|---|---|---|
| (no suffix) | `raw_bit` | `RING_BIT2` | `ro2` |
| `$1` | `raw_valid` | `RAW_BIT` | `xo` |
| `$2` | `ring_bit1` | `RAW_VALID` | `vdd` |
| `$3` | `ring_bit2` | `RING_BIT1` | `ro1` |
| `$4`, `$5` | `ring_bit3`, `ring_bit4` | agree | `ro3`, `ro4` |

At `b587a856` (before the regeneration) the six aliases matched `lvs.json`
exactly. `pex.json` has not changed since `a0ba0152`; the library was
re-extracted on the regenerated chain in `da45e124` with the stale table, so
`sampler_core_pex.spice` (`2aad0267...`) carries it. The GDS and the LVS match
are correct; only the rename is wrong. Correcting the descriptor and re-reading
the affected records is #942; the tool-side need (reference net names from the
LVS correspondence instead of aliases on anonymous names) is
klayout-tools#9334 (`docs/friction-ledger.md`).

The last column is `plan.json`'s `sampler_map`, derived from the committed
library by connectivity (`make-snap-valid-probe.py`: a union-find over the
extractor's via resistors, then each sampler traced from its input gate through
the master NAND, the slave gate and the output inverter to the port it drives).
The same map is the `alias_check` block: four ports whose library input
disagrees with the design's `d` pin.

## The run

| | archived (PR #628) | this probe |
|---|---|---|
| deck | `36342ad55f4e...` | `461b2c138a50...` = the archived deck plus `.save` lines; every archived card unchanged (`plan.json` pins both) |
| request | 74 cards, backend batch | the same 74 (the two `*_snap_valid` now with the rail limits) plus 81 probe cards, backend local, `waveforms: true` |
| PDK | open_pdks `f6eeac7d`, search root `~/.ciel` | the same revision, `--pdk-root ~/.ciel` |
| simulator | ngspice 47 (fleet runner klt 0.9.0, m6i.4xlarge, 2758 s) | ngspice 47 (local build 2026-11-13, klt 0.10.1.dev959, 2656 s) |

The probe reproduces the archived run: all 74 common cards agree to the last
recorded digit (largest relative difference 0), including `x_snap_valid` =
0.0003967781204152 V and the leg totals 599.616 uW (extracted) and 569.072 uW
(schematic). The trace below is therefore the archived reading's own waveform.

`report.json` has status `fail`: `x_snap_valid` misses the new VDD +/- 50 mV
limit (`s_snap_valid` passes it). That is the limit doing its job on this deck,
not a failed probe. The run carries one warning, `waveform_too_large`: the raw
is over klt's 1 GiB JSON-conversion ceiling, so klt kept it as an artifact and
skipped its JSON conversion. As `sim/README.md`'s "Public evidence content"
rule asks, the committed report carries no client-local path: the ngspice
binary and the scratch artifact locations are `null` (`redact-report.py`).

## What the trace establishes

Extracted leg, ff / +125 C / 1.98 V. `s0` is the sampler behind the `raw_valid`
port (input on `xo`); `s1` the one behind `ring_bit1` (input tied to `vdd`).
Values from `report.json` (`p_*` cards); `trace.csv` holds the waveforms.

**Deck.** `prst_n` is 0 V at 250 ns and never below 1.98 V from 310 ns to the
end of the run. At both latches the reset is 0 V at 250 ns (`rst_n__t10`,
`rst_n__t12`) and never below 1.9796 V after release, on the master and the
slave NAND alike. Clock edges cross 0.99 V at 320.005 ns, 10.28015 us,
20.32005 us, 30.28015 us and 40.32005 us. The deck's reset and clock are what
`plan.json` says; the first Curator observation (a 10 us reset pulse) does not
apply to this deck.

**Capture at E2 = 20.32 us.** With the clock low the master follows `d`:

| | `s0` (`raw_valid` port, `d = xo`) | `s1` (`ring_bit1` port, `d = vdd`) |
|---|---|---|
| `d` 1 ns before E2 / at E2 | 1.563 mV / 1.778 mV | 1.980 V / 1.980 V |
| master `m` 1 ns before E2 | 1.582 mV | 1.97999990 V |
| master `m` 20 ns after E2 | 0.379 mV | 1.97999946 V |
| `m` over clk high, 20.34-30.27 us | -0.44 ... 3.11 mV | 1.97999936 ... 1.97999950 V |

Both masters close on their input at the edge and hold it for the whole high
phase: `s0` captured a LOW, `s1` a HIGH. `v(xarr.xo)` is 1.6 mV before the
edge and 1.4 mV 20 ns after it; the LOW is the combining node's value there,
not a sampling glitch.

**Hold to the snapshot.** The slave `s` is the complement of the output:

| `q` = port | at 250 ns (reset) | 400 ns (after E1) | 1 ns before E2 | 20 ns after E2 | clk high 20.4-30.27 us | clk low 30.3-40.3 us |
|---|---|---|---|---|---|---|
| `praw_valid` (`s0`) | 0.383 mV | 0.384 mV | 0.384 mV | 0.384 mV | 0.376 ... 0.391 mV | 0.348 ... 0.449 mV |
| `pring_bit1` (`s1`) | 0.372 mV | 1.980 V | 1.980 V | 1.980 V | 1.97999967 V | 1.97999967 ... 1.97999968 V |

`s0` captured `xo` LOW at E1 as well, so its output never moves: it is LOW
before E2, after E2, across the falling edge at 30.28 us and at 35.3 us, with
no transition in between. `s1` went HIGH at the first capture and stays there;
its input reads 1.980 V at both capture edges and in every sampled row of
`trace.csv`. After the next rising edge (40.32 us) `praw_valid` reads 1.98 V
again: the sampler keeps capturing `xo`. Nothing is lost across the 15 us hold
at the maximum-leakage corner, on either instrumented sampler.

**In-deck schematic control.** `v(raw_valid)` reads 0.404 mV at 250 ns and
1.980 V at 400 ns, and stays within 1.9743 ... 1.9894 V from 400 ns to
40.3 us, the same behaviour as the `vdd`-tied sampler on the extracted leg.

**What the probe does not establish.** Which `xo` bit a given corner captures:
that is entropy, and the cold run's HIGH and this run's LOW are both valid
samples. The archived cold `x_snap_valid` = 1.98 V is the `xo` sampler's HIGH
bit, not evidence of a working `raw_valid`.

## Verdict for DR-0021

599.616 uW stands as a measurement of a functioning hot-corner extracted
circuit on open_pdks `f6eeac7d`: both instrumented samplers captured and
held, all six extracted outputs sit at a rail at the snapshot, and port names
do not change the circuit or its rail currents. It remains a recorded failure
against the README's `< 500 uW` whole-block target. DR-0021's decision (P-C)
is unchanged.

## Limits

`make-ts20u-requests.py` now puts `{"min": 1.93, "max": 2.03}` (VDD +/- the
whole-block program's 50 mV rail tolerance) on `x_snap_valid` and
`s_snap_valid`; the ten bit snapshots stay ungraded. `grading.json` is
`grade-snap-valid.py`'s output: klt's own evaluator (`klayout_tools.sim`
`_evaluate_limits`) fails the archived hot extracted 0.000397 V (margin
-1.9296 V) and passes the three archived near-rail readings (margin +0.050 V),
and this run's report grades the same way. CI re-grades with `--check` on the
pinned klt build; `test_make_ts20u_requests.py` mirrors the grade klt-free.

The archived reports passed with `coverage.measurements_with_limits = 0`; klt
had labelled every card `characterization_without_limits` under
`coverage.inapplicable`, and nothing in this repository read it.

## Files

| file | what |
|---|---|
| `request.json`, `plan.json` | the probe request (regenerate with `make-snap-valid-probe.py <corners>`); `plan.json` carries the deck sha, the sampler map and the alias check |
| `report.json` | `klt sim` report: 155 cards, status `fail` on `x_snap_valid` |
| `trace.csv`, `trace.json` | the reduced waveform (266 rows) and its provenance: the raw's sha256, 808,110 points x 63 vectors, the sample windows |
| `grade-snap-valid.py`, `grading.json` | the evaluator demonstration |
| `reduce-trace.py` | rawfile to `trace.csv` |
| `redact-report.py` | drops the client-local paths from `report.json` |

`netlist.cir` is gitignored like every deck under `corners/`: it is the
generator's output. Because it is not tracked, the generator does not read it:
`archived_pex_library.spice` is a verbatim copy of the PEX library PR #628's
deck inlined (`layout/pex-sampler-core/sampler_core_pex.spice` at `da45e124`,
before #942 re-extracted it; sha256 `2aad0267...`, pinned in `plan.json` and
re-checked on every run), so a fresh checkout regenerates the same deck. The rawfile is not committed (1.19 GB); `trace.json`
records its sha256.

## Reproduce

```sh
python3 sim/post-layout-sampler-core/make-snap-valid-probe.py sim/post-layout-sampler-core/corners
klt sim sim/post-layout-sampler-core/corners/ts20u-125C-1.98V-probe/request.json \
    --backend local --pdk-root ~/.ciel -o /tmp/snap-valid-probe \
    --report-out sim/post-layout-sampler-core/corners/ts20u-125C-1.98V-probe/report.json
python3 sim/post-layout-sampler-core/corners/ts20u-125C-1.98V-probe/redact-report.py
python3 sim/post-layout-sampler-core/corners/ts20u-125C-1.98V-probe/reduce-trace.py \
    /tmp/snap-valid-probe/*/waveform.raw --check
python3 sim/post-layout-sampler-core/corners/ts20u-125C-1.98V-probe/grade-snap-valid.py --check
```

About 50 minutes for one corner on 8 threads. The circuit is the archived deck,
so the 74 common cards reproduce the archived report exactly on the same PDK
revision and simulator major.
