# raw-bit-volume-campaign

Issue #188. The only transistor-level raw-bit evidence
(`sim/raw-bit-min-entropy/`) is 24 samples per corner at Ts = 100 ns. This slug
supplies **>= 1e5 raw bits per tt/ss/ff corner** as `level: behavioral`
streams from a calibrated model, plus a small independent-seed transistor
cross-check run on the batch fleet.

Why behavioral: the #21 testbench costs ~46 s + ~0.12 s per simulated ns, so
1e5 bits is ~1.4e6 s per corner at Ts = 100 ns and ~2400 s per *bit* at
DR-0003's Ts = 20 us. Splitting into seeds does not cut simulated time.

| File | Role |
|---|---|
| `behavioral_raw_bit.py` | the campaign CLI around `sim/bin/raw_bit_model.py` (issue #797), which holds the model (4 free-running rings with white period jitter, XOR, ideal edge sampler) and the calibration loader for committed records; the CLI runs the cross-checks, stream generation, record minting (`--emit-record`) and the reproducibility check (`--regenerate-check`) |
| `make-requests.py` | `klt sim` batch requests. Default: the #21 testbench, unmodified, one noise seed per request, tt/ss/ff at 27 C / 1.8 V. `--deck combining`: the combining deck, unmodified, one request per (T, Vdd) point (default the 125 C hot grid), tt/ss/ff bundled |
| `derive-combining.py` | turns the combining batch responses into append-only `ro-array-core-combining` records (deck `let` figures recomputed; raw response kept under `sim/ro-array-core-combining/corners/<id>/klt-sim.json`) |
| `transistor_pvt_crosscheck.py` | issue #289 reducer for the non-nominal transistor cross-check (below): validates every `klt sim` response against its request manifest, reduces per (process, T, Vdd), `--ingest` / `--emit-record` / `--check` |
| `transistor/seed*.klt-sim.json` | committed batch responses (job id in `environment.remote.job_id`) read by the cross-check |
| `transistor/pvt/` | issue #289 units: `<key>.manifest.json` + `<key>.klt-sim.json` per (PVT point, seed), read by `transistor_pvt_crosscheck.py` |
| `records/`, `runs/<id>/` | append-only record (`.md`/`.json`) and the packed-hex bitstreams |

```bash
python3 sim/raw-bit-volume-campaign/make-requests.py REQDIR --seeds 101,102,103
klt sim REQDIR/s101/request.json -o REQDIR/s101/out --format json > REQDIR/s101/resp.json   # KLT_SIM_BACKEND=batch
cp REQDIR/s101/resp.json sim/raw-bit-volume-campaign/transistor/seed101.klt-sim.json
python3 sim/raw-bit-volume-campaign/behavioral_raw_bit.py --emit-record
python3 sim/raw-bit-volume-campaign/behavioral_raw_bit.py --regenerate-check sim/raw-bit-volume-campaign/records/<id>.json
```

Calibration PVT points are those that have both a `ro-array-core-combining`
and an `ro-ring-jitter-accumulation` (ring5) record. The #188 record uses
27 C/1.8 V, -40 C/1.62 V, -40 C/1.98 V; issue #197 adds the 125 C end of the
README operating envelope (125 C at 1.62/1.8/1.98 V, tt/ss/ff), see below.
Streams are provisional, simulation-derived, and not an SP 800-90B
or SP 800-22 result (the battery is a separate issue). Records are append-only:
a correction mints a new record naming the one it supersedes.

## 125 C extension (issue #197)

The ring5 jitter records at 125 C already existed
(`20260825-061916-54f5715` 1.62 V, `-061114-` 1.8 V, `-062221-` 1.98 V, all
tt/ss/ff). Only the combining half was missing, so only it was run; both decks
are unmodified and the jitter records are reused, not rerun.

```bash
python3 sim/raw-bit-volume-campaign/make-requests.py REQDIR --deck combining   # p1..p3: 125 C x 1.62/1.8/1.98 V
klt sim REQDIR/pN/request.json -o REQDIR/pN/out --format json > REQDIR/pN/resp.json   # KLT_SIM_BACKEND=batch
python3 sim/raw-bit-volume-campaign/derive-combining.py REQDIR                  # mints the combining records
python3 sim/raw-bit-volume-campaign/behavioral_raw_bit.py --set hot --emit-record
python3 sim/raw-bit-volume-campaign/behavioral_raw_bit.py --regenerate-check sim/raw-bit-volume-campaign/records/<hot id>.json
```

**Status: evidence produced.** The first submission attempt was refused by the
fleet (runner klt 0.5.0 vs client 0.6.0, `batch_runner_version_mismatch`;
tool gap 2AMLogic/klayout-tools#2851); after the runner matched, the three
combining requests ran on the batch fleet (all pass; jobs
`klt-sim-b56cd6e8d900` 1.62 V, `klt-sim-7ad46dacd155` 1.8 V,
`klt-sim-1f559388f909` 1.98 V) and were committed as combining records
`20261008-135355-847b454`, `-135356-`, `-135357-`. No local fallback was run.
The hot volume record is `records/20261008-135454-847b454`.

`--set hot` mints a record with ONLY the 18 hot streams (3 process x 3 supplies
x 2 Ts, 131072 bits each) and runs the jitter cross-check over all six PVT
points. Failing cross-check rows are listed under "Findings" in the record, not
filtered. The p_hat / Hamming cross-checks in that record exist only at 27 C/1.8 V
(there was no transistor-level raw-bit run at 125 C then; the non-nominal points
are covered by the #289 cross-check below). The #188 record is not modified or
superseded.

## Battery and 90B analysis of these streams (issue #195)

`sim/raw-bit-min-entropy/analysis/raw-bit-battery.py` has an explicit
volume-record input. It reads the source JSON's `streams` manifest, resolves
each file under `runs/<record_id>/`, decodes packed hex MSB first, and aborts
on any missing, malformed, truncated, wrong-length or wrong-hash stream (the
hash is of the hex text without its trailing newline). Per stream it runs the
single-sequence battery, a segmented pass-proportion battery (16 x 8192-bit
non-overlapping segments), and the 90B estimators (min H and binding
estimator), grouped by Ts. Failures are reported, never filtered.

```bash
python3 sim/raw-bit-min-entropy/analysis/raw-bit-battery.py \
    --volume-record sim/raw-bit-volume-campaign/records/<id>.json            # print only
python3 sim/raw-bit-min-entropy/analysis/raw-bit-battery.py \
    --volume-record sim/raw-bit-volume-campaign/records/<id>.json --emit-record
python3 sim/raw-bit-min-entropy/analysis/raw-bit-battery.py \
    --check sim/raw-bit-min-entropy/records/<derived-id>.json                # replay, writes nothing
```

The derived append-only record lands in `sim/raw-bit-min-entropy/records/`
(`level: behavioral (derived)`); `--check` exits nonzero if results, input
hashes or rendered tables change. Runtime is about one minute (pure Python).

## Standards-sized streams, 2^20 bits (issue #253)

SP 800-90B's non-IID estimators are specified for ~1e6 samples; at 2^17 the
confidence penalty is wider. `behavioral_raw_bit.py` now takes `--nbits`
(default 131072, so #188/#197 behaviour is unchanged) and `--set all`
(base + hot = 36 streams). The model, calibration, master seed and per-stream
seed labels are unchanged, so the first 2^17 bits of each new stream are
bit-identical to the corresponding #188/#197 stream.

```bash
python3 sim/raw-bit-volume-campaign/behavioral_raw_bit.py --set all --nbits 1048576 --emit-record
python3 sim/raw-bit-volume-campaign/behavioral_raw_bit.py --regenerate-check sim/raw-bit-volume-campaign/records/<id>.json
```

The record `20261010-095913-3966094` supersedes `20261008-061809-56e0fb7`
and `20261008-135454-847b454` by name; both stay untouched and still replay
(`--regenerate-check` reads each stream's declared `n`). The period-uncertainty
sensitivity table stays at 2^17 samples per draw (not re-run). The battery
adapter derives its segment count as `n // 8192` (16 at 2^17, 128 at 2^20). The
derived battery/90B record and the min-H shift versus the 2^17 records are in
`sim/raw-bit-min-entropy/records/` (see its "Shift versus the 2^17 records"
section). Measured runtime at 2^20 in pure Python, single process: generation
+ stats for the 36 streams ~15 min; battery + 90B pass (and each `--check`
replay) ~11 min for all 36 streams. No vectorisation or coverage reduction was
needed. Replay the derived record with
`raw-bit-battery.py --check sim/raw-bit-min-entropy/records/20261010-102516-3966094.json`.
Its `--compare` option reports the min-H shift against earlier derived records.

## Non-nominal transistor raw-bit cross-check (issue #289)

The p_hat / seed-to-seed Hamming cross-checks above were 27 C/1.8 V only. #289 extends
the same short-window method (the #21 testbench unmodified, Ts = 100 ns, 24 samples,
tt/ss/ff bundled per request, same sampler) to the calibrated non-nominal PVT set. The
bands are the existing 99 % model-ensemble bands and are not retuned after results;
disagreements are investigated and reported, not absorbed.

**Bounded matrix, declared before any run**: 5 points (-40 C/1.62 V, -40 C/1.98 V,
125 C/1.62 V, 125 C/1.8 V, 125 C/1.98 V) x tt/ss/ff x 4 seeds (101..104) = 20 batch
requests, 60 corner-runs. A Hamming comparison needs >= 4 usable seeds per
(process, T, Vdd) cell; a sequence needs >= 23 valid samples.

```bash
python3 sim/raw-bit-volume-campaign/make-requests.py REQDIR --pvt=-40:1.62,-40:1.98,125:1.62,125:1.8,125:1.98 --seeds 101,102,103,104
klt sim REQDIR/<key>/request.json -o REQDIR/<key>/out --format json --wait-for-capacity 600 > REQDIR/<key>/resp.json   # KLT_SIM_BACKEND=batch, one per unit; --batch-set submits several at once
python3 sim/raw-bit-volume-campaign/transistor_pvt_crosscheck.py --ingest REQDIR   # no-overwrite copy into transistor/pvt/
python3 sim/raw-bit-volume-campaign/transistor_pvt_crosscheck.py                   # print the reduction
python3 sim/raw-bit-volume-campaign/transistor_pvt_crosscheck.py --emit-record     # append-only record
python3 sim/raw-bit-volume-campaign/transistor_pvt_crosscheck.py --check sim/raw-bit-volume-campaign/records/<id>.json
```

* Unit name `<key>` = `pvt_<T>C_<V>V_Ts100ns_seed<S>`; PVT, Ts and seed are all in the
  request directory, manifest and committed file names (`transistor/pvt/<key>.manifest.json`,
  `<key>.klt-sim.json`). Duplicate identities are flagged as collisions.
* `make-requests.py` without `--pvt` is unchanged and byte-identical (nominal `s<seed>`
  requests); the nominal loader reads only `transistor/seed*.klt-sim.json`, so existing
  records and streams are untouched and still replay.
* The klt corner id carries no supply, so the supply is bound by the request manifest: the
  response must match the manifest's netlist sha256 (swapped-PVT/seed responses fail with
  `pvt_mismatch`), its corner temperature, and the declared supply (the highest valid-high
  level must be within 5 % of Vdd, else `supply_mismatch`; the 0.5 x Vdd thresholds always
  come from the manifest). Samples not within 20 % of a rail are counted as indeterminate.
* Row statuses (every one is kept and listed in the record): `ok`, `tool_fail`,
  `pvt_mismatch`, `supply_mismatch`, `corner_missing`, `measurement_missing`,
  `too_few_valid`, `bad_unit` (missing/invalid manifest or response, collision). Cells are
  `inside`/`outside` (all declared seeds usable), `incomplete`, `insufficient_seeds`,
  `no_data` or `no_calibration`. `matrix_complete` is true only if every cell is
  `inside`/`outside` and no undeclared PVT is present; points are never pooled.
  A failed job is graded per corner only when a requested corner accounts for klt's report
  verdict (`fail` for exit 3, `error` or `inconclusive` for exit 4). For example, a corner
  that did not converge gets `tool_fail` with its diagnostic codes, and passing siblings
  stay usable. A report-wide failure such as `not_checked`, a runner mismatch (exit 87)
  or a whole-job timeout (exit 124) gives every corner of the unit a `tool_fail` row.
* The record carries tool/PDK/netlist hashes (`environment` of each response), job ids,
  per-seed sample counts, invalid/indeterminate counts, p_hat and Hamming with model bands.
* Controls: `sim/tests/test_raw_bit_pvt_crosscheck.py` (swapped PVT/temperature, missing
  corner/seed/manifest/response, wrong supply, failed tool responses, collisions,
  undeclared points; synthetic fixtures only, never evidence).

**Status: evidence produced, matrix INCOMPLETE by one cell** (record `20261221-064326-5afed235`,
`--check` replays). All 20 units ran on the batch fleet on 2026-12-21 with no local fallback:
the probe `pvt_125C_1.8V_Ts100ns_seed101` (job `klt-sim-35aacb9fff1e`) as one `klt sim
--wait-for-capacity 600`, the other 19 as one `klt sim --batch-set --max-in-flight 10
--capacity-retries 3 --wait-for-capacity 600` (no refusal). Runner klt 0.10.0, client klt
0.10.10, ngspice 47, sky130A open_pdks f6eeac7d, `runner_compatibility: match`, spot
m6i/m7i/c6i/c7i.4xlarge (one c6i.8xlarge), 152-221 s per job; every job id is in the
record. 16 units pass on
all three corners. The four `-40 C/1.62 V` units (seeds 101..104, jobs `klt-sim-39ff93cfe6c8`,
`klt-sim-6e8600df93f5`, `klt-sim-c408ad9c89c4`, `klt-sim-b90457784845`) end on klt's verdict
exit 4: their **tt** corner aborts with `timestep_too_small` at t = 1e-7 s (node `vclk#branch`)
on every seed, while ss and ff pass. Per the operator ruling of 2026-12-21 that
nonconvergence is a recorded finding; the matrix, bands and solver options are unchanged.

Result as the tool computes it: 56 of 60 rows `ok`, 4 `tool_fail` (all tt at -40 C/1.62 V),
so that cell is `no_data` and `matrix_complete` is false. The other 14 cells are `inside`
their #188 99 % bands for both p_hat (0.500-0.792) and Hamming; none is `outside` and no
band was retuned. Every compared cell used all four seeds. The start-up sample is invalid
for ss at -40 C/1.62 V, tt and ss at 125 C/1.62 V and ss at 125 C/1.8 V (23 usable samples,
as for nominal ss); no sample is indeterminate. Reported, not absorbed: the seed-to-seed
Hamming distance sits at the low end of its band at the 1.62 V points (125 C: 0.087-0.160;
-40 C: 0.125 for ff and 0.0000 for ss, the band's lower edge, where all four seeds give the
same 23-bit sequence) against 0.153-0.333 at 1.98 V. A seed-independent 2.4 us window is
consistent with a window still dominated by the `.ic`/`uic` start-up (#216 owns start-up
transients); it was not investigated further here and is not a band disagreement.

On 2026-10-11, client klt 0.7.0 reported `runner_batch_version_mismatch` against runner
0.5.0 (exit 87) for jobs `klt-sim-73ca7992bfe9` and `klt-sim-f040aa152070`. The attempt
with client 0.6.0 (`klt-sim-08f37305d25a`) exited 4 with errors on all three corners.
[PR #290](https://github.com/2AMLogic/sky130-trng/pull/290), 2AMLogic/klayout-tools#2851.

On 2026-11-05, the shared spot quota caused `batch_no_capacity`. On 2026-11-13, the probe
passed (`klt-sim-e115a7bddc81`)
but the four `-40 C/1.62 V` units errored or stalled (`klt-sim-5ec364aff503`,
`klt-sim-f0583b9424c4`, `klt-sim-562407f2d971`, `klt-sim-25d223a58f01`) and the step stopped
for a ruling. Those jobs had expired from the fleet bucket by 2026-12-21, so nothing was
reconciled from them and all 20 units were re-run.

**Remaining limits**: a 24-sample, Ts = 100 ns, 4-seed model check, not a million-bit
transistor run and not a Ts = 20 us (50 kbps) validation, which stays an extrapolation;
the tt corner at -40 C/1.62 V has no transistor comparison (ngspice nonconvergence, above);
simulation-derived and provisional until silicon.
