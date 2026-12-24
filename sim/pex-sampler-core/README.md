# pex-sampler-core

The analog partition's T1 **item 7 (post-layout verification)** evidence
slug: native `klt pex` **schematic-vs-extracted delta reports** for the
whole composed `sampler_core` cell. Filed by issue #597 — item 7 is
kind-restricted (a `klt pex` report is the only envelope the grader
accepts for an analog partition), and before this slug no such report
existed: the `post-layout-*` campaigns are real measurements, but they
run from `klt extract --parasitics` netlists through `sim/bin` harnesses,
which item 7 by design does not accept.

## Why `--measure-command` (and not `klt sim` testbench requests)

Every delta row here reads DUT-internal nets (`ro1`–`ro4`, `xo`) whose
extracted-leg names are KLayout-joined multi-label spellings
(`ro1|ro1_esc|sr1_d_stub|…`) — characters no `.meas` card can quote, and
names that do not exist at all on the schematic leg. Testbench mode
re-runs one byte-identical deck on both netlists, so no single `.meas`
card can express these rows on both legs. `klt pex --measure-command`
keeps the comparison itself in `klt pex`: it runs the committed harness
once per side and computes every `delta[]` row; the harness never
compares the two sides. The measurement mode is disclosed in the
envelope's `measurement` block.

The harness (`harness/pex-measure.py`) renders the committed body
template (`testbench/tb_sampler_core_body.spice` — `sim/post-layout-sampler-core/`'s
own whole-cell deck reduced to one DUT instance) per PVT point and per
leg, applies the committed alias map (`net-aliases.json`, from `klt
lvs`'s own net correspondence) to the extracted netlist it is handed, and
submits one `klt sim` corner request per (temperature, supply) point with
the tt/ss/ff axis bundled in — the grid is expressed as `klt sim`
requests on the batch fleet, never a hand-launched ngspice loop.

## Spec rows

Eleven rows map to the README target-table rows the analog partition
owns: `ring{1..4}_period_ns`, `xo_edge_retention`, `raw_tap_freq_mhz`,
`xo_swing_frac`, `xo_bias_frac` (Entropy source / Raw rate support;
verdicts live in item 8), `active_power_uw` / `reset_power_uw` (Power),
and `sampler_reset_max_v` (Interface). The **only limit** carried is
`active_power_uw` < 500 µW; every other row is limit-free ("measured,
therefore comparable", the same default unlimited `klt sim` gives).

## Records

| Record | Verdict |
|---|---|
| `records/20261210-222652-f69cdf6d` (run artifacts under `runs/20261210-222652-f69cdf6d/`) — **cited as 7.analog** (issue #952), measured on the klayout-tools 0.8.0 `sampler_core` GDS (`sha256:76d3f856…`) | `fail` — 130/132 rows pass; `active_power_uw` fails at `ff/-40C/1.98V` (571.4 µW) and `ff/125C/1.98V` (595.3 µW) **on both legs** (pre-layout already 519/567 µW; parasitics add 5–10 %). Follow-up: issue #604. Disclosures (`extraction.model` limits, `body_bias: biased`, the two klt builds and the PDK split, the run history and why it was cited rather than re-run, fleet-submission retries) in the record and its `.md`. |
| `records/20261121-001303-7330672` (run artifacts under `runs/20261121-001303-7330672/`) — history: measured on the earlier GDS (`sha256:e3ff54a9…`) and cited from #597 until #383 retired it | `fail` — 130/132 rows pass; `active_power_uw` fails at `ff/-40C/1.98V` and `ff/125C/1.98V` **on both legs** (pre-layout already 519/567 µW; parasitics add 6–13 %). Follow-up: issue #604. Disclosures (`extraction.model` limits, `body_bias: biased`, PDK/deck pins) in the record and its `.md`. |

The [corrected summary](records/20261121-041842-fa7dd286.md) gives the power increase at each
failing corner and the peak reset voltage on each leg. The original
[input hashes](runs/20261121-001303-7330672/input-hashes.json) identify the harness
version used by the batch jobs (commit `16d1aef2`).

Signoff CI compares the working `layout/sampler_core/sampler_core.gds`
with the layout digest in the cited PEX report, including when that report
fails, and re-hashes the run's other pinned inputs. A layout regeneration
therefore requires a new run and citation; the #371/#372 regeneration's is
`20261210-222652-f69cdf6d`.

## Reproducing the cited run

The record's `pex_invocation` is the command and its "Reproduction" block
the environment. Four things about it are easy to get wrong:

- `klt pex` ran on klt **0.8.0** with KLayout 0.30.12 (`layout/pdk.json`'s
  `klt_version_pin`, the build that regenerated the GDS), so the report is
  the command's stdout — 0.8.0 has no `--envelope-out` and no
  `--wait-for-capacity`. The harness passes `--wait-for-capacity 600` and
  `batch.capacity_wait_s: 600` on each of its own `klt sim` requests.
- The harness's `klt sim` client is whatever `PEX_SAMPLER_CORE_KLT` names
  (default: `klt` on `PATH`) and the fleet runner refuses another
  major.minor than its own, so point it at a throwaway install of the
  runner's version (`PEX_SAMPLER_CORE_KLT=<venv>/bin/klt`).
- The harness submits a leg's four points at once, and each launch reserves
  the largest instance type of its pool (32 vCPU) against the fleet's shared
  budget. When little of that budget is left the four reservations pile up
  and every one is refused with `batch_no_capacity` once the 600 s wait is
  spent — how two re-submissions on 2026-12-23 ended
  (2AMLogic/2am#10101, 2AMLogic/2am#10172). Their extractions still ran and
  were byte-identical to the cited run's two netlists.
- Commit the responses and the decks in their redacted form (sim/README.md
  "Public evidence content") before minting the record. `klt pex` hands the
  harness absolute paths ([klayout-tools#10874](https://github.com/2AMLogic/klayout-tools/issues/10874)),
  so the decks are committed with the DUT named by its repo-relative path;
  the fleet hashed the as-submitted copy, so a response's `netlist_sha256`
  cannot be re-hashed from the committed deck.
  `sim/tests/test_pex_sampler_core.py` regenerates each deck from the
  committed template instead.

## PVT grid

`sim/post-layout-sampler-core/`'s own four-point grid crossed with the
process axis: 27 C/1.8 V, −40 C/1.62 V, −40 C/1.98 V, 125 C/1.98 V ×
tt/ss/ff — 12 corners per leg, both legs on the same batch fleet model
library.
