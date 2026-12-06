# sampler_core sizing study (issue #921)

DR-0021 kept the README's `< 500 uW` whole-block active-power target and sent
the two corners that miss it, ff / 1.98 V at -40 C and +125 C, to a bounded
sizing study. This directory is that study. Everything here is
simulation-derived and provisional until silicon.

The evidence is the record under `records/` (`analysis/study.py --emit-record`
mints it; `--check` replays it). This page says what is in the directory and
how to regenerate it.

## What was measured

| level | what it is | what it can support |
|---|---|---|
| projected (schematic) | pre-layout probe on the local ngspice, Ts = 100 ns scale model of the 20 us deck | ranking candidates |
| measured (extracted) | the committed `sampler_core_pex` library on the batch fleet at Ts = 20 us | a saving, or a miss, of the bound |
| projected (PEX-annotated) | that extracted leg with 24 XOR device cards halved and every wire kept; **not an extraction** | a projection, labelled as one |

Three deck variants ran on the fleet, each at both temperatures, each with
both legs of the #604 control deck:

- `base`: PR #628's Ts = 20 us deck, byte for byte, so the baseline is
  measured on the same fleet, runner and day as the candidates. It reproduces
  PR #628's own reports.
- `gate`: candidate G, sampler clock gating. The clk LOW phase, the sampler
  masters' transparent window, narrows from 10.04 us to 200 ns per period.
  Rings, combining tree and every capture edge are unchanged.
- `gatex`: candidates G + X, the committed `xor2` with its main structure
  halved to the minimum width. The extracted leg is a labelled projection.

## Directory

| path | contents |
|---|---|
| `analysis/study.py` | the reducer: every table and the record, or nothing (`EvidenceError`) |
| `make-probe-requests.py` | the local probe requests: the instrumented rail split, the clock and XOR variants, the `w_90` sweep, the entropy-corner decks |
| `run-probes.py` | runs the probes one at a time on the local ngspice (`--backend local`) |
| `make-ts20u-requests.py` | the three Ts = 20 us deck variants and their graded cards |
| `submit-ts20u.py` | submit, status and collect for the fleet jobs (`--wait-for-capacity 600`, never a hand-launched grid) |
| `corners/<name>/` | per request: `request.json`, `plan.json`, the collected `report.json`; the deck itself is regenerated, not committed |
| `records/` | the append-only reduction record (`<id>.md`, `<id>.json`) |
| `test_study.py` | stdlib-only unit test; wired into CI |

## Reproduce

```bash
# reduce what is committed (prints the record body; mints nothing)
python3 sim/sampler-core-sizing-study/analysis/study.py

# replay the committed record
python3 sim/sampler-core-sizing-study/analysis/study.py --check \
    sim/sampler-core-sizing-study/records/<id>.json

# regenerate the probe requests and re-run them locally, one corner at a time
python3 sim/sampler-core-sizing-study/make-probe-requests.py \
    sim/sampler-core-sizing-study/corners --set all
python3 sim/sampler-core-sizing-study/run-probes.py sim/sampler-core-sizing-study/corners --set all

# regenerate the Ts = 20 us requests (the `base` deck must hash to PR #628's)
python3 sim/sampler-core-sizing-study/make-ts20u-requests.py \
    sim/sampler-core-sizing-study/corners --points both
python3 sim/sampler-core-sizing-study/submit-ts20u.py status
```

The fleet jobs take about 50 minutes each on a `c7i.4xlarge` and the fleet
runner is klt 0.9.x: `submit-ts20u.py`'s docstring gives the pinned client
 invocation.

## Two rules the reducer enforces

- **A failing candidate is a result.** klt exits 3 when a graded card misses
  its limit. Such a job completed, and its report is reduced like any other;
  the record names the cards that missed. Any other way for a job to end
  refuses the reduction.
- **A validity reading needs the right wiring.** The extracted leg's graded
  `raw_valid` card (logic high at the snapshot; its `d` pin is tied to VDD)
  is a validity result only if the extracted library wires that port as the
  design does. The reducer compares the six sampler-output aliases of
  `layout/pex-sampler-core/pex.json` with the LVS record they cite and, where
  they disagree, reports the extracted-leg readings as measurements of the
  committed library rather than as validity results.
