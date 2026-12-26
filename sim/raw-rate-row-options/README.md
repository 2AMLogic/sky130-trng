# raw-rate-row-options

Issue #600. Evidence study for the README's `> 1 Mbps` raw-rate row: the two
structural levers the XOR width-scaling experiment (#282,
`sim/xor-combining-alternatives/`) did not touch, each and combined, against the
unchanged rate, power, area and idle rows. Everything here is
**simulation-derived and provisional until silicon**. It chooses nothing:
no target, schematic, layout or DR status is amended, and no implementation
issue is filed from it.

| Lever | Definition |
|---|---|
| `S` (sample-before-combine) | one `sampler_dff` per ring (the `ring_bit` taps `sampler_core.spice` already instantiates), XOR taken digitally after sampling, so `N_max_combine` no longer applies. Not drawn anywhere: adopting it is a topology decision needing its own ratified record (README row 1 says "XOR-combined ahead of a single sampler"). |
| `J` (higher-Q ring) | Three inversions (`ro_nand2` + 2 `ro_stage`) compared with five at fixed device widths and lengths. The 27-point five-stage jitter fit varies only process, voltage and temperature. The direction of a width or length change remains unknown. |

Four schematic-level configurations cover 39 corner results in 13 batch requests.
The November 21 requests and responses mislabel these decks as `extracted`.
The [corrected interpretation](records/20261204-041032-571019df.md) identifies the
source and the model revision recorded by the runner. The
[December 6 interpretation](records/20261206-100557-837fb99c.md) supersedes it and derives every verdict
sentence from computed values. The [December 6 revised interpretation](records/20261206-121126-e04005cb.md) supersedes that and states two
bench conditions of the swing/current decks. The [following revision](records/20261206-144929-ab31c663.md)
supersedes it. It treats the loaded currents, swing and rate, and the direction of their error, as unknown
(the buffer output is open, so the archive has no DFF-loaded measurement), identifies the ~16 % jitter
uncertainty as an idealized figure and the 1 us extrapolation as model-conditional, labels the area (N DFFs) and
standby (N+2 DFFs) rows as distinct scenarios, and derives the metastability frequency ranges from the crossings
(early window). The [batch provenance revision](records/20261206-151231-aeffcf4e.md) verifies the original batch provenance
and reports the spacing limits and sampler-offset examples at their measured corners. The
[power and spacing revision](records/20261206-160812-be7616d7.md) compares active power across the measured corners
and labels the three-stage spacing estimates as hypothetical transfers from the five-stage ring.
The [matched-grid revision](records/20261206-174846-d0dbaaec.md) uses the lowest modeled five-stage
rate across the 12 matched jitter and loaded-period points for option S.
The [December 7 record](records/20261207-035302-4edc145d.md) compares both five-stage jitter baselines
and distinguishes historical ss sizing from the 12-point minimum. It qualifies
both analog XOR rate estimates and records the hot extracted raw_valid voltage
alongside the 20 µs sampler-core power. The [EE-review replay](records/20261221-053028-f83fecc8.md)
records the operator's rejection of the 50 kbps amendment, evaluates the historical
accumulation ratios and the two-sided jitter sensitivity, and withholds a usable
three-stage rate ceiling pending electrical and long-window evidence. It uses
the same 39 archived units. The [port-rename correction](records/20261224-092826-7e6e5043.md)
is the current interpretation: it supersedes that replay's reading of the hot
extracted `raw_valid` port. The [December 21 local EE probes](records/20261221-055902-16d5a0f9.md)
add 20 new schematic-level single-corner runs, including the two historical
per-corner controls, the clocked-DFF buffer/load sweep and matched long/short
jitter draws. All earlier records and their raw bundles are preserved. The
[December 26 fleet campaign record](records/20261226-055737-328f5f33.md) is
the first with fleet-run binding-corner draws: the baseline control passes,
the tt and three-stage ss long pairs are reduced, and 13 of 21 campaign
requests are listed with the fleet's `batch_no_capacity`.

| Config | Deck | Role |
|---|---|---|
| `ctrl5` | `tb_ring_jitter_klt.spice` | the committed 5-stage transient-noise jitter vehicle itself at ss/tt/ff, -40 C, 1.62 V -- baseline control vs committed record `20260825-060208-54f5715`. Two-tier gate: `tbar` +-(1/2)% (deterministic), `sigma_1` statistical (+-(35)% at the historical operating point’s binding corner `ss`, +-(60)% coarse elsewhere, plus the padded envelope of archived and manually transcribed draws described under Findings) because ngspice-47 `trnoise` is not same-seed replayable. |
| `ring3` | `tb_ring_jitter_klt.spice` | the 3-inversion ring's jitter + swing on the noise vehicle, 4 (T,V) x {tt,ss,ff}. |
| `sc5` | `tb_ring_swing_current_klt.spice` | the committed deterministic swing/current deck (`sim/ro-ring5-swing-and-current/`'s own method) re-run on its own 4 x 3 grid -- deterministic baseline control: loaded `tbar`/swing +-(2)%, currents +-(5)% vs the four committed records. |
| `sc3` | `tb_ring_swing_current_klt.spice` | the same measurement on the 3-inversion ring: its own LOADED period (no ratio estimate), its own per-ring supply current for the power row, and the buffered-output swing that answers DR-0002 Sec 2's sub-five-stage question. |

| File | Role |
|---|---|
| `testbench/tb_ring_jitter_klt.spice` | transient-noise jitter vehicle template, method-derived byte-for-byte from `sim/ro-ring-jitter-accumulation/testbench/tb_ro_ring5_jitter.spice` (same trnoise calibration NA=2.0e-3/NT=2e-10, same `.option seed=1`, same tstop/TMAX); the `.control` estimator is re-expressed as `.meas` cards because the klt sim runner owns the deck's single `.control` block |
| `testbench/tb_ring_swing_current_klt.spice` | deterministic swing/current template, derived likewise from `sim/ro-ring5-swing-and-current/testbench/tb_ro_ring5_swing_current.spice` |
| `make-requests.py` | builds the decks and the 13 `klt sim` requests; asserts 39 jobs |
| `reduce.py` | fail-closed reduction; `--emit-record REQDIR`, `--check RECORD` (replay from committed raw responses), `--known-answer` |
| `records/<id>.{md,json}` | append-only record |
| `corners/<id>/` | per request: `*.klt-sim.json.gz` (raw response, job id inside), `*.request.json`, `*.netlist.cir`, `*.plan.json` |
| `../tests/test_raw_rate_options.py` | unit tests (no simulator) |

```bash
python3 sim/raw-rate-row-options/make-requests.py REQDIR                     # 13 requests = 39 jobs
uvx --from "klayout-tools==0.9.1" klt sim REQDIR/<d>/request.json -o REQDIR/<d>/out \
    --format json --wait-for-capacity 600 > REQDIR/<d>/resp.json            # KLT_SIM_BACKEND=batch
python3 sim/raw-rate-row-options/reduce.py --emit-record REQDIR
python3 sim/raw-rate-row-options/reduce.py --check sim/raw-rate-row-options/records/<id>.json
python3 sim/raw-rate-row-options/reduce.py --known-answer
python3 sim/tests/test_raw_rate_options.py
```

Client note: the fleet runner (klt 0.9.0) refuses 0.8.0 clients
(`batch_runner_version_mismatch`), so submissions use `klayout-tools==0.9.1`
(the version this repo's pdk-nightly workflow already pins) even though CI's
sim pin remains 0.8.0 -- see the friction ledger.

## Method

Reduction (`reduce.py`), inheriting every law unchanged from the committed
records: `Q_ring = sigma_1^2 T_s / T_0^3` (quadrature-corrected `sigma_1`,
floor 0.646 ps), `Q_array >= M*Q_H0` = 5.946e-3, `N_max_combine =
floor(T_0_loaded / (2 w_90))`, peak per-ring active power from the maximum of
`Vdd × (I_ring + I_buf)` over each topology’s swing/current grid, area from two anchors (DR-0003 Sec 7 device-count floor; the
`sampler_core` macro's um2/device), idle scaled from the standby survey, lock
proximity from the committed mismatch model's figures plus the wstv-span
spacing arithmetic. Two baseline controls run before any new number is
trusted; replay compares all saved reduction and control fields. The decks
use ideal DC rails. Applying the stage-count result to hardware requires
pin-level droop and ripple evidence at the new ring frequencies under
Proposed DR-0012. The study assumes no particular regulator or filter.

The entropy sizing function gives H(0) ≈ 0.415 bit/sample even for a
known-phase oscillator with zero jitter. Its validity at the operating Q
and for sampled XOR has yet to be established. H = 0.5415 at the historical
four-ring, 20 µs point and all dependent rates and counts are sizing estimates.
At four rings the historical ss coefficient gives 51.78 kbps. The minimum
across the 12 matched five-stage points is 76.31368 s⁻¹ at tt / −40 °C /
1.62 V, giving a model maximum sample clock of 51.34 kHz at M·Q_H0.
The historical 50 kbps operating point is 20× below 1 Mbps. The operator
rejected the 50 kbps amendment on 2026-12-20 ([PR #620 ruling](https://github.com/2AMLogic/sky130-trng/pull/620#issuecomment-7902480091)).
The >1 Mbps target is unmet. The eight-period variance ratio at the historical
ss point is 0.640 and the 27-point five-stage grid spans 0.220–3.222. If the
ss ratio persisted to 20 µs, Q would fall from 0.006157 to 0.003941, below
the unmargined Q_H0 of 0.003964. The model clock with margin then becomes
33.14 kHz (27.34 kHz in the analogous tt scenario). Neither scenario establishes
a usable sample clock. DR-0002's historical ss design input remains in force
pending the complete matched PVT grid and a decision record.

## Findings

- `sc5` reproduces the committed deterministic grid to <0.5% at every point
  (tbar to 1e-3); `ctrl5`'s `tbar` to +-(0.02)% with `sigma_1` inside the
  statistical gates.
- At the committed four-ring operating point (20 µs), the sampler core alone
  fails the retained < 500 µW whole-block target. At ff / 1.98 V on open_pdks
  `f6eeac7d`, schematic/extracted totals are 519.1/577.2 µW at −40 °C and
  569.1/599.6 µW at +125 °C. These totals include the rings, and all four
  legs exceed 500 µW and count as failures. In the hot extracted run the port
  named `raw_valid` read 0.397 mV: the committed PEX library puts that name on
  the sampler whose D is `xo` (a captured LOW), and the `vdd`-tied sampler
  drives `ring_bit1`, which read 1.98 V.
  [DR-0021](../../spec/decision-records/DR-0021-analog-active-power-budget.md) records that decision.
- For J, the lowest modeled Q among the 12 ring3 points occurs at ss / −40 °C / 1.62 V.
  All 12 gain ratios compare three-stage draws on open_pdks `f6eeac7d` with
  historical five-stage jitter and loaded periods on `c6d73a35`. At this corner
  the ratio is **4.02×**. Using the five-stage control from the same batch gives
  **4.60×** (309.224 / 67.272 s⁻¹). The same-batch ratio is 0.683 from
  corrected σ₁ squared times 6.728 from the loaded-period ratio cubed. The
  per-stage loaded period is 0.883 of ring5's and the corrected jitter ratio
  is 0.827 (the ideal independent-stage value is √(3/5) = 0.775). These
  are single-draw diagnostic ratios at the measured operating points, not a
  stage-count gain that can be transferred to a functioning three-stage design.
  The gain, ring counts and rates assume that the buffer preserves bare-ring
  jitter and that ring5’s nominal 0.646 ps noise-off floor applies to ring3.
  The ss draw spans 46.710 ns and gives raw σ₈ = 4.969 ps against √8·σ₁ = 7.967 ps.
  Rates at 1 µs and longer assume independent accumulation. Under these assumptions
  the 1 Mbps model requires 20 rings. The minimum ring-node swing
  is 0.165 x Vdd at ff/125 C/1.98 V for the buffer-loaded `sc3` deck. The matched
  buffer-loaded `sc5` ring5 deck gives 0.782 x Vdd there; DR-0002 §2's 0.809 x Vdd
  is the unloaded jitter vehicle and not a like-for-like value. No bar is applied.
  The ideal identical-stage gain requirement increases from 1.236 to 2.0.
  DR-0002's isolated-stage gain measurements leave the enabled NAND and
  loaded feedback-loop gain unmeasured. The deck forces an initial condition
  and sweeps nothing toward loss of oscillation, so that margin is open.
  Two bench conditions sit under the power and loaded-period figures. In all
  24 `sc3`/`sc5` decks the buffer output (`robA`) drives no other element: `i_buf`,
  the buffered swing and every power bound derived from them (`N_power`, 260 / 585 /
  1,040 kbps) are for an unloaded buffer. The proposed sampler connects its input to the
  master latch through clocked transistors; the loaded values and the direction of the
  error are unknown, so applying them needs a matched measurement with the clocked DFF. The loaded
  period uses `tc3`/`tc11` with no window (ff/125 C/1.98 V: 2.001-5.433 ns), while
  swing and current average from 20 ns; 10 of 12 `sc3` points finish the period
  measurement before 20 ns. Loaded `T_0`, the Q ratios, `N_min_entropy` and
  `N_max_combine` are early-window estimates. This is the committed method's own
  window, inherited, not introduced here.
  The 49.05x hot-corner Q ratio is window-sensitive: raw σ is 2.499 ps over all
  20 periods and 1.496 ps after dropping the first three. The ring5 control is
  one archived draw per process; its envelope also uses typed `CONTROL_PROBE_PS`
  values (not replayed) padded by 10 %. The buffered output is at or above
  0.95 x Vdd at 8 of the 9 -40 C / 27 C points (exception ff/27 C/1.80 V,
  0.947235) and falls to 0.51-0.85 at 125 C. `N_max_combine`
  is 2 under the mean-edge-spacing rule, giving an estimated 104 kbps over the
  nine points shared with the XOR width bench. Asynchronous edges can arrive
  closer than that mean. Sustained throughput requires measurements of the
  buffered waveform and sampled entropy.
  Its 8 ps rail-to-rail edges exclude the hot buffered waveform. At ff /
  125 °C / 1.98 V the loaded period is 429 ps and buffer swing is 0.511 × Vdd.
  The combining limit at 125 °C is unmeasured.
- Lever S removes the combining cap. The entropy model requires N = 78
  (ring5) or 20 (ring3) at 1 Mbps. Rings and buffers alone draw 3.4–10.3×
  the active-power budget at those counts with open buffer outputs. Power and
  entropy scaling assign identical per-ring power and σ₁²/T₀³ to every ring.
  The committed array detunes the starvation widths from 0.42 to 0.48 µm for
  period spacing. Per-width power and jitter were not measured. The power
  calculation is limited by **peak power per ring and buffer** in the tested geometry. At ff / 125 °C / 1.98 V the archive gives
  66.31 µW for ring5 and 84.36 µW for ring3. The strict 500 µW budget permits
  seven five-stage rings and buffers. Their conditional rate bound is 89.84 kbps
  at tt / −40 °C / 1.62 V. The historical five-stage estimate of 77.66 kbps
  at six rings and the three-stage estimate of 104 kbps at two rings use
  mean edge spacing and the same nine isolated XOR pulse-width measurements.
  A physical ceiling requires evidence relating pulse loss to sampled entropy.
  At ff / −40 °C / 1.98 V the nominal five-stage period span is
  1.1686× and the pooled spread is 2.74%. A minimum 2% gap fits eight rings
  there, six at ss / −40 °C / 1.62 V and nine at tt / 27 °C / 1.80 V.
  Six is the tightest nominal packing limit studied. At ff, 14 of 30 four-ring
  mismatch draws had an adjacent period ratio below 1.02. Physical injection locking
  remains undetermined. Both the three-stage tuning span and mismatch spread are unmeasured.
  At ff the sampler offset σ is 16.0 mV and sampler-only post-XOR duty spans
  0.5377–0.5442. At ss these are 30.6 mV and 0.3633–0.3709. For 11 independent
  bits the modeled bias is below 10⁻⁷ at ff and reaches 3.19×10⁻⁷ using p = 0.3633
  at ss. The proposed per-ring DFF input biases and correlations remain unmeasured.
- **Negative result for the tested geometry.** At ff / 125 °C / 1.98 V,
  the open buffer swing is only 0.511 × Vdd. Its current is 25.58 µA for
  ring3 versus 13.14 µA for ring5, or 1.50 and 0.65 times the respective
  ring currents. No usable input logic levels have been demonstrated with
  a DFF load. Giving the model the full 500 µW budget permits five of the
  archived rings and buffers. The two-sided σ₁ sensitivity at that count
  gives 65 / 127 / 260 / 585 / 1040 kbps for σ multipliers 0.5 / 0.7 / 1 /
  1.5 / 2, respectively (77 / 40 / 20 / 9 / 5 modeled rings at 1 Mbps).
  These calculations use the collapsed-swing geometry and unvalidated
  independent-jitter law. They establish no usable S+J rate ceiling.
  Five rings, buffers and DFFs occupy an estimated 0.013888 mm². The
  committed four-word digital macro alone occupies 0.06005 mm² against the
  0.05 mm² whole-block target. The drawn two-word footprint is unmeasured.
  Whole-block feasibility remains unestablished.


The idle model uses ring5’s stopped current (0.255 µA) for both topologies.
At ff / 125 °C / 1.98 V the ring3 deck gives 0.128 µA, so the substitution
adds 5.0 µW to the 20-ring estimate. The 0.762 µA allocated per DFF also
includes residual buffer and XOR leakage. With the four-word digital term extrapolated
to 125 °C the estimates are 264 µW for S and 147 µW for S+J. With the two-word
digital estimate (73.8013 µW, `sim/ro-array-idle-leakage/records/20261203-170822-4eb71307`)
and the same analog assumptions they are 233.83 µW and 117.08 µW. Whole-block
idle compliance remains open.

## EE electrical probes and remaining fleet measurements

The baseline batch resubmission failed before the upload in this Doctor
workspace because the AWS CLI was unavailable. Supplying the fleet
provisioning script and probing with an isolated AWS CLI also confirmed
the absence of AWS credentials. The [local EE probe record](records/20261221-055902-16d5a0f9.md)
therefore records two scoped single-corner diagnostics through `klt sim`
with open_pdks `f6eeac7d`. The original open-output ring5 ff control and
bare-ring ss jitter control both passed their existing per-corner gates.

- At ff / 125 °C / 1.98 V, all ten tested ring3 buffer/loading geometries
  failed to demonstrate correct captures of both logic states. The loaded
  five-stage comparison captured both. The original loaded ring3 buffer
  spanned 1.044–1.974 V with 85.86 µW ring-plus-buffer power, and neither
  rail qualified for capture at the ten clock edges. At 1 fF and 2 fF per
  stage the original buffer geometry had no settled half-rail ring crossing.
  The clocked DFF supply power and capture counts are recorded separately.
  The result is scoped to one required hot corner and the measured sizing
  and load sweep.
- At ss / −40 °C / 1.62 V, four independent five-stage bare-ring noise
  draws yielded raw σ₁ from 2.815 to 5.256 ps (sample SD 1.076 ps).
  In the matched 25 µs noise-on/off pair the recorded spans were 24.975 µs.
  At the measured 20.003 µs lag the raw variance ratio was 0.155, raw
  σ was 89.104 ps and the noise-off floor was 2.461 ps. This is a
  single detrended trajectory per arm with correlated overlapping
  intervals. Additional long draws are needed for an accumulation law.

Reproduce the local probe archive or regenerate the scoped diagnostic
requests. Select the local installation of the same PDK explicitly.

```bash
python3 sim/raw-rate-row-options/reduce-ee-probes.py --check sim/raw-rate-row-options/records/20261221-055902-16d5a0f9.json
python3 sim/raw-rate-row-options/reduce-ee-probes.py --prepare-local LOCAL_REQDIR
# One request at a time, preserving each response in its request directory
klt sim LOCAL_REQDIR/<draw>/request.json --backend local --pdk-root PDK_ROOT --format json > LOCAL_REQDIR/<draw>/resp.json
python3 sim/raw-rate-row-options/reduce-ee-probes.py --emit-record LOCAL_REQDIR
```

`--emit-record` fails closed when a slot's saved plan, name or executed deck
disagree (ring stages, buffer devices, load, noise seed) or when the four short
noise draws are not distinct decks. A fresh record describes only the execution
provenance passed with `--execution-note TEXT`; with no note it states none.
The December 21 record keeps its historical AWS statement and replays unchanged.

The fleet jitter campaign remains prepared via `make-ee-jitter-requests.py`.
It generates 21 one-unit batch requests for the bare five-stage ss and tt
and three-stage ss vehicles at −40 °C / 1.62 V. Each point has four settled
160 ns noise draws, a matched noise-off control, and 25 µs noise-on/off
draws. Full-resolution rising-crossing series preserve timing precision
at long offsets. The actual span is derived from the timestamps. Use a
fresh output directory and retain each response with its request, deck
and plan. `make-ee-buffer-requests.py` prepares the hot loaded-buffer
comparison and sizing/load sweep for matching fleet execution.

```bash
python3 sim/raw-rate-row-options/make-ee-jitter-requests.py EE_REQDIR
python3 sim/raw-rate-row-options/make-ee-buffer-requests.py BUF_REQDIR
klt sim EE_REQDIR/<draw>/request.json --dry-run --format json
klt sim EE_REQDIR/<draw>/request.json --backend batch --format json --wait-for-capacity 600 > EE_REQDIR/<draw>/resp.json 2> EE_REQDIR/<draw>/resp.stderr
```

A failed single run prints its `--format json` error envelope on stderr and
leaves `resp.json` empty
([klayout-tools#11288](https://github.com/2AMLogic/klayout-tools/issues/11288)),
so keep `resp.stderr`: the reducer reads that envelope from it.

### Fleet attempt of 2026-12-25: no responses

The campaign and the exact committed control deck were submitted with klt
0.9.1 from about 08:23 to 10:55 UTC. **No request returned a simulation
response**, so there is no record, no baseline control and no new conclusion.
Three failures were observed: `batch_no_capacity` (fleet vCPU bound),
`batch_concurrency_cap` (50-instance bound, with 38 other launches waiting),
and the client's fixed 900 s limit on the launch command
([klayout-tools#11162](https://github.com/2AMLogic/klayout-tools/issues/11162)).
No grid was run locally.

`reduce-fleet-jitter.py` reduces and replays the campaign once responses
exist. It lists each missing slot with its error, and draws no conclusion
unless the control passes. It mints nothing if a slot has neither a response
nor a recorded error, or if no slot has a usable response. Its conclusion text
is written for the one-long-draw campaign and compares each resolved 20 µs
ratio with 1. The reducer reads failed single-run errors from
`<slot>/resp.stderr`. Usable draws must share the fleet runner version, the
simulator version, the executed worker PDK stamp and the runner model-library
digest. Client klt versions are recorded separately because the collecting
host was reprovisioned mid-campaign. Run when the fleet has capacity, control
first. Member directories are named `request`, `request-1`, … (every request
file has the same stem), so the reducer finds each report through the saved
`set-*.json` envelopes. Run `klt sim` from inside `EE_REQDIR`, and give any
resubmission a new `set-*.json` name and `-o` directory:

```bash
python3 sim/raw-rate-row-options/make-ee-jitter-requests.py EE_REQDIR
python3 sim/raw-rate-row-options/reduce-fleet-jitter.py --prepare-baseline EE_REQDIR
cd EE_REQDIR
klt sim --backend batch --wait-for-capacity 600 --format json -o set-baseline --batch-set baseline-ctrl5/request.json > set-baseline.json
klt sim --backend batch --wait-for-capacity 600 --format json -o set-campaign --batch-set ctrl5-*-*/request.json ring3-ss-*/request.json > set-campaign.json
cd -
python3 sim/raw-rate-row-options/reduce-fleet-jitter.py --emit-record EE_REQDIR
```

The commands above use a 600 s capacity budget for initial submissions. On
December 26, refused members were retried as single requests with shorter
budgets. Twelve retries exhausted 360 s and the retry for `ctrl5-ss-long-off`
exhausted 240 s. Their final error was `batch_no_capacity`. Three successful
responses record a 420 s budget. Name batch sets in lexicographic
submission order (use zero-padded retry numbers). The reducer reads those sets
first, then each slot's single-run files in order (`report.json`, `resp.json`,
`resp.stderr`). A usable response takes precedence. If every attempt fails,
the record keeps the last error in that order.

### Fleet campaign of 2026-12-26: control and two long pairs, 13 slots refused

The [record](records/20261226-055737-328f5f33.md) holds the first fleet-run
binding-corner draws, submitted from 03:54 to 05:57 UTC. The retained
refusals report `batch_no_capacity` on the shared vCPU budget. Stale launch
reservations held up to 1184 vCPU against the fleet's 224, so launches were
admitted only in short windows. **8 of 21 campaign requests and the control
returned usable responses.** The other 13 are listed with their final retry
errors.

- **Baseline control passes.** The committed five-stage deck at ss / −40 °C /
  1.62 V gives 4.8223 ns against 4.8225 ns (−0.005 %) and raw σ₁ of 3.259 ps
  against 3.606 ps (−9.6 %), inside the ±0.5 % and ±35 % gates.
- **Long pairs.** One noise-on and one noise-off 25 µs trajectory per vehicle.
  The floor-subtracted variance ratio at the 20 µs lag is **0.336 at tt** and
  **0.619 for the three-stage ss ring**. Both stay near 0.9 from 16 to 256
  periods and fall beyond about 1000 periods. The matched noise-off floor is
  small in both (noise-off σ at most 3.65 ps against noise-on σ of 134 ps or
  more at 20 µs). Each value rests on one essentially independent 20 µs
  interval.
- **Not measured.** The ss noise-off long draw was refused, so the
  five-stage ss long pair is unmeasured on the fleet. The fleet refused three
  short noise-on draws for each five-stage vehicle (ss and tt) and all four
  for the three-stage ss vehicle. The short-draw spread is unresolved for all
  three vehicles.

The conclusion is unchanged in kind: the data cannot fix a raw-rate ceiling and
no candidate topology is proposed. The missing measurement is the variance of
the 20 µs accumulated phase across an ensemble of independent noise-on draws.

**Recovering a refused member.** A capacity timeout can leave a staged job
pending. The batch set can then stop submitting later members while that job
is outstanding. Keep every job ID for the affected request from the submission
log and batch-set member entry. [Fleet report](https://github.com/2AMLogic/klayout-tools/issues/11334)

1. Check each ID with `klt sim <request.json> --job-status <job_id> --format json`.
   A job can still show `pending` during allocation. Use the original request
   with `klt sim <request.json> --backend batch --attach <job_id> --format json`
   to wait for or collect that job's report.
2. To withdraw a queued job for retry, use the provisioner's atomic
   `cancel-queued <job_id> --apply` where supported. Require a receipt with
   that same `job_id` and `state` equal to `cancelled`. Ordinary `klt sim --cancel`
   can terminate a running simulation. If allocation wins, withdrawal is
   unavailable, or the receipt is missing, retain the ID for status or attachment.
3. Resubmit a member only when the set confirms it was never submitted, or
   when every earlier job for that member is confirmed withdrawn or terminal
   without a usable result.

Before deriving a usable rate or power cap for a redesigned three-stage
ring and buffer:

- The fleet baseline passes and one long pair each is measured at tt and ring3
  ss (2026-12-26). Still needed: the ss long pair, the short-draw spread, and
  additional independent long draws to quantify variability at the 20 µs lag.
- Evaluate small-signal gain of the enabled NAND and loaded stage at the
  actual trip/loop operating point. A viable buffer and ring geometry
  needs both rail captures over the required PVT grid, settled period,
  per-rail supply power and loaded jitter with matched noise-off controls.
- Preserve executed PDK provenance and immutable corner bundles. Re-derive
  N and sizing-model limits only if the measured accumulation law and
  electrical behavior support them. Raw entropy and usable rate remain
  open pending the required sampled-source and silicon evidence.
