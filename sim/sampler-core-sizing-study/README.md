# sampler_core sizing study (issue #921)

DR-0021 kept the README's `< 500 uW` whole-block active-power target and sent
the two corners that miss it, ff / 1.98 V at -40 C and +125 C, to a bounded
sizing study. This directory is that study. Everything here is
simulation-derived and provisional until silicon.

The [corrected study record](records/20261207-021900-1e19af50.md) supersedes
`20261206-235526-47c5c47d`. It reuses the six fleet reports and gives the
evidence limits for clock gating and sample validity.

Issue #942 found the cause of that record's "sample validity on the extracted
circuit is unverified" limit: the committed PEX library misnamed four
sampler-output ports, so the extracted-leg `raw_bit`, `raw_valid`,
`ring_bit1` and `ring_bit2` columns of its output table are under the wrong
names. The [re-read record](records/20261207-181950-b3acf48b.md) re-labels
them from `layout/sampler_core/lvs.json`: `raw_valid` reads VDD in all six
reports, every recorded `x_snap_valid` failure graded the `xo` sampler's
`raw_bit`, and the power tables, which never depended on the port names,
stand as recorded.

## Result in one table

Extracted leg, whole `sampler_core` core, strict `< 500 uW`:

| | -40 C | +125 C | level |
|---|---:|---:|---|
| `base` (PR #628's deck) | 577.2 uW | 599.6 uW | measured |
| `gate`, candidate G | 507.5 uW | 527.0 uW | measured |
| `gatex`, candidates G + X | 455.5 uW | 481.9 uW | projected, not extracted |

G saves 69.6 / 72.6 uW and still misses the core-only bound by 7.5 / 27.0 uW.
G+X clears the core-only bound on a projection and leaves 44.5 / 18.1 uW for
the digital section and every other load; at +125 C that is below the digital
section's standby leakage alone on DR-0018's survey. Neither outcome the
issue names as done is reached, so the record goes back to the operator with
these limits. Gated jitter and candidate entropy remain open. The ring
periods at the entropy corner precede the first clock edge. The baseline
behavioural minimum is 0.6674 bit/sample over 18 corners with 1,048,576
samples each. See sections 5 and 6 of the corrected record.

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
  PR #628's own reports. (Since #942 renamed four sampler-output ports in the
  PEX library, a deck rendered from the live tree reproduces PR #628's outside
  the inlined library block and the generator refuses anything else; the
  committed reports stay PR #628's, and `study.py` still refuses a `base`
  report whose deck is not PR #628's byte for byte.)
- `gate`: candidate G, sampler clock gating. The clk LOW phase, the sampler
  masters' transparent window, narrows from 10.04 us to 200 ns per period.
  The clock retains the scheduled rising edges at 0.32 us and 20.32 us.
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
| `records/` | append-only Markdown and JSON study records |
| `test_study.py` | stdlib-only unit test; wired into CI |

## Reproduce

```bash
# reduce what is committed (prints the record body; mints nothing)
python3 sim/sampler-core-sizing-study/analysis/study.py

# replay the committed record
python3 sim/sampler-core-sizing-study/analysis/study.py --check \
    sim/sampler-core-sizing-study/records/20261207-021900-1e19af50.json

# regenerate the probe requests and re-run them locally, one corner at a time,
# in a FRESH directory (a directory that already holds a report is refused when
# its inputs would change, and the runner never globs the batch requests)
python3 sim/sampler-core-sizing-study/make-probe-requests.py /tmp/probes --set all
python3 sim/sampler-core-sizing-study/run-probes.py /tmp/probes --set all

# regenerate the Ts = 20 us requests (the `base` deck must hash to PR #628's)
python3 sim/sampler-core-sizing-study/make-ts20u-requests.py /tmp/ts20u --points both
python3 sim/sampler-core-sizing-study/submit-ts20u.py status   # reads the committed job ids
```

`_publish.py` renders every request in memory and writes only after the whole
batch is validated: a changed baseline deck, or inputs that would differ from
those next to a saved report, exit 1 with nothing written. `collect` publishes
only a completed (`pass`/`fail`; klt exit 3 is evidence) report of the job in
`submit.json`; an infrastructure error is kept as `error-<job>-<n>.json` and
exits non-zero.

The fleet jobs take about 50 minutes each on a `c7i.4xlarge` and the fleet
runner is klt 0.9.x: `submit-ts20u.py`'s docstring gives the pinned client
 invocation.

## Two rules the reducer enforces

- **A failing candidate is a result.** klt exits 3 when a graded card misses
  its limit. Such a job completed, and its report is reduced like any other;
  the record names the cards that missed. Any other way for a job to end
  refuses the reduction.
- **The output wiring belongs to the simulated deck.** Each report must match
  its row's process, temperature and every supply rail. For the fleet jobs the
  reducer also checks the deck and PEX library hashes against the six output
  aliases and LVS rows preserved in `analysis/fleet-wiring.json`. The snapshot
  identifies the source commit and both source file hashes. Four aliases in
  those decks disagree with LVS (#865). On the schematic, all six
  `raw_valid` readings are high at 35.3 us. Either of the two preceding
  rising edges could set the tied-high sampler, so capture at 20.32 us is
  unverified on both legs.
