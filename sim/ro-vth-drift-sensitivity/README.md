# ro-vth-drift-sensitivity

Issue #254. End-of-life drift **sensitivity** of the ring-oscillator array: a bounded
threshold-voltage shift (BTI/HCI-like) applied to every NMOS and PMOS of the committed
`design/ro_ring5.spice` and `design/ro_array_core.spice`, swept across PVT. Everything here
is simulation-derived and provisional until silicon, and it is a first-order electrical
model only.

**This is a sensitivity bound, not a lifetime prediction.** Nothing in this slug converts a
threshold offset into a time, voltage, duty cycle or temperature, ratifies a lifetime or a
guard band, or changes a spec. The operator ruled on 2026-10-15 (#262, decided): the operating
point is nominal-only for aging, and end-of-life qualification requires a reliability-backed
mission profile and a Vth guard band
([October 15 ruling](https://github.com/2AMLogic/sky130-trng/issues/262#issuecomment-6202634084)).

| File | Role |
|---|---|
| `aging.py` | the deterministic aged-netlist generator and the signed gate-offset wrappers (`vth_wrap_nfet`, `vth_wrap_pfet`); rejects unsupported device shapes |
| `campaign.py` | the PVT x shift grid, the required-key manifest, and the mechanical derivation of each `klt sim` request from the **unmodified** source testbenches |
| `make-requests.py` | writes `OUTDIR/<name>/{netlist.cir,request.json,plan.json}` (controls or grid) |
| `coverage-manifest.json` | the 222 required `(deck, corner, T, Vdd, dVtn, d|Vtp|)` keys; `analysis/sensitivity.py --check-manifest` fails if it drifts from the generator |
| `testbench/tb_dc_gate_offset.spice` | control 1: wrapped + unwrapped reference devices in one DC deck |
| `analysis/sensitivity.py` | reduction: metrics, matched zero-shift pairing, coverage check, controls/grid records, calibration artifact, `--check` replay, `--supersede RECORD` (re-reduce that record's own responses into a correcting record) |
| `analysis/behavioral_replay.py` | matched-seed behavioral replay through the existing raw-bit min-entropy reduction |
| `records/<id>.{md,json}` | append-only records (controls, sensitivity, behavioral replay); `records/<id>.calibration.json` is the versioned calibration artifact |
| `corners/<id>/` | per request: raw `*.klt-sim.json.gz` (job id inside), `*.request.json`, `*.netlist.cir`, `*.plan.json` |
| `../tests/test_vth_drift.py` | unit tests: wrapper generation, rejection, manifest, metrics, fail-closed rows, calibration negative tests |

## Model

For each instance of the pinned `sky130_fd_pr__nfet_01v8` / `sky130_fd_pr__pfet_01v8` the
generator swaps only the model token for a wrapper subcircuit that puts a voltage-controlled
source in series with the gate:

- NMOS, `dVtn >= 0`: `V(g_device) = V(g_original) - dVtn`
- PMOS, `d|Vtp| >= 0`: `V(g_device) = V(g_original) + d|Vtp|`

Drain/source/body nets and all 14 instance parameters are untouched (the generator requires the
exact parameter set and four nets, else `UnsupportedDevice`). The PDK and the committed
schematic-generated netlists are not edited; the aged netlist is derived text, inlined into each
request. The two shifts are read from independent global DC knob nodes (`vth_dvn`, `vth_dvp`) and
swept with `klt sim` `corners.supply_v` `alter` (the same mechanism as
`ro-array-supply-perturbation/`). Every unit `.meas`-es the knob nodes and the reduction rejects a
row whose read-back differs from its request, so a dropped `alter` cannot masquerade as a
shifted run.

**Why 20 mV and 60 mV.** 20 mV is the finite-difference resolution: it keeps four points
(0/20/40/60) for a monotonicity check while the pilot shows it already moves the ring period by
~6 % at `tt` / 27 C / 1.8 V, well above the 0.1 % deterministic tolerance. 60 mV is the declared
outer stress point, three steps out. Neither value is derived from SKY130 stress data. No public
SKY130-specific reliability source was relied on; general NBTI/PBTI/HCI literature on tens-of-mV
shifts in 130 nm-class CMOS is only illustrative and not technology-specific. No source is used to
turn the sweep into a lifetime.

## Replay

```bash
python3 sim/ro-vth-drift-sensitivity/make-requests.py REQDIR --set controls     # DC probe, unwrapped controls, pilot (local, one at a time)
python3 sim/ro-vth-drift-sensitivity/make-requests.py REQDIR --set grid         # 21 requests -> batch fleet (KLT_SIM_BACKEND=batch)
klt sim REQDIR/<name>/request.json -o REQDIR/<name>/out --format json > REQDIR/<name>/resp.json
python3 sim/ro-vth-drift-sensitivity/analysis/sensitivity.py --emit-controls REQDIR
python3 sim/ro-vth-drift-sensitivity/analysis/sensitivity.py --emit-record REQDIR --controls <controls rid>
python3 sim/ro-vth-drift-sensitivity/analysis/behavioral_replay.py --emit-record
# checks (no simulator needed)
python3 sim/ro-vth-drift-sensitivity/analysis/sensitivity.py --check-manifest
python3 sim/ro-vth-drift-sensitivity/analysis/sensitivity.py --check sim/ro-vth-drift-sensitivity/records/<id>.json
python3 sim/ro-vth-drift-sensitivity/analysis/behavioral_replay.py --regenerate-check sim/ro-vth-drift-sensitivity/records/<behavioral id>.json
python3 sim/tests/test_vth_drift.py
```

**What `--check` proves.** A committed record still re-derives, from its own committed raw
responses alone, to the figures the record stores — and that proof does **not** depend on the
interpreter running the check. Float-bearing replay comparisons (controls, rows/summary, the
calibration artifact's re-derived metrics) run through the shared replay equality
`sim/bin/replay_equal.py` (rel=1e-9 relative): builtin float `sum()` is naive on CPython ≤ 3.11
and compensated on ≥ 3.12, so the same raw responses re-derive ~1-ulp (≈1e-16 relative) apart
across that split, and exact equality made `--check` report MATCHES only on the version that
happened to mint the record (issue #519). The gate is `|a−b| <= 1e-9·|v|` with **no absolute
floor** (DR-0020, issue #547): every non-zero float is bound at the full 1e-9 relative — this
study's headline σ jitter metrics included. `sigma_1_raw`/`sigma_1_corrected` (~1.3–1.4e-12)
and `numerical_floor` (~6.5e-13) sit far below the ~1e-12 absolute floor the comparator carried
until DR-0020 removed it, which had let a ~70–155 % relative re-derivation drift on exactly
those fields read MATCH; the 1e-9 relative bound now holds at every magnitude, and #467's
lock-proximity correction still fails `--check`. Exact equality is the only special case:
`0.0` equals `-0.0`, and a field that replays to any non-zero value — however tiny — where the
record committed exactly `0.0` reads DIFFERS by design (a clamp firing vs not is a real change,
not numerical noise). The
integrity pins stay hash-exact: the committed
`.calibration.json`'s own sha256 and all 216 `source_rows.*.row_sha256` pins (under its
`entries`) are compared with `==` on a SHA-256 against the record's own committed rows; no
tolerance bridges a hash, and a tampered artifact or row still fails closed. Each response's
own input digest is gated the same way (issue #796): `provenance.input.content_hash` must
equal the sha256 of the committed netlist *and* the plan's `netlist_sha256` — all three, no
fallback — so a response filed against another deck fails `--check` even when the stored
netlist still regenerates byte-identically; the request and all three digests go to stderr.

`--emit-record` refuses to mint a grid record unless a PASSing controls record exists, the generator
hashes match it, every one of the 222 keys is present exactly once, every row is usable, and every
shifted row has its matched zero-shift row.

## Campaign design

- `ring5` (`tb_ro_ring5_jitter.spice`): common-mode 0/20/40/60 mV over tt/ss/ff x -40/27/125 C x
  1.62/1.8/1.98 V. Seed 1, `.tran` max step 20p, 21 crossings / 20 periods, noise amplitude 2.0e-3 and
  the 20n..115n swing window are the source deck's own.
- `array` (`tb_ro_array_core.spice`): the same common-mode grid (tmax 5p, stop 200n, source measurements),
  plus asymmetric (60, 0) and (0, 60) mV at ss/-40 C/1.62 V, tt/27 C/1.8 V, ff/-40 C/1.98 V.
- One request = one (deck, T, Vdd) point x process list x zipped shift units; 21 requests.

**Deliberate deviation: ring `.tran` stop is 175n, not 115n.** 115n is sized for the slowest *time-zero*
corner (5 + 20 x 4.82 ns). A shifted ring is up to ~20 % slower (pilot), so 21 crossings would not fit.
The stop is raised uniformly for the zero-shift and shifted rows of this campaign (so each pair is
like-for-like). A side effect is that the noise realization differs from the historical 115n records
(noise sources are generated over the stop time), so `sigma_1` here is **not** comparable row-for-row to
the historical records: compare only within this campaign.

## Estimator limits (inherited, not tightened)

20 periods give ~16 % (1-sigma) on `sigma_1` and ~32 % on `Q_ring`; one seed per point; fixed injection
level good to ~1.5-2x; `sigma_1` is deflated by the tt/27 C/1.8 V numerical floor (not re-measured under
shift, not per corner). Because this noise is larger than the 3.6 % DR-0003 margin, the DR-0003/DR-0004
view reports both an *as-measured* variant and a *period-only* variant (`sigma_1` held at the matched
zero-shift row, only the ring periods move); only the latter resolves the period term.

## Records

| Record | What |
|---|---|
| `records/20261010-164921-7e279ab.*` | controls (PASS): DC gate offset within 1 uV for 0/20/40/60 mV and the asymmetric (60,0)/(0,60) mV pairs, wrapped current equal to the unwrapped device at the shifted gate, zero-shift equivalence (array within 0.1 %; ring period/swing within 0.1 %, `sigma_1` within the 2-sigma band of two noise realizations), tt/27 C/1.8 V pilot monotone (+6.1/+12.8/+20.1 % ring, +5.8/+12.1/+19.0 % array period). **Its `aging_sha256` pin predates the pure refactors of `aging.py`, so `--emit-record` refuses against it until the controls are re-run** -- see "Controls-record `aging.py` pin history" below |
| `records/20261010-175052-7e279ab.*` (+ `.calibration.json`) | the 222-row sensitivity grid, matched zero-shift pairing, small-rational approach, DR-0003/DR-0004 view, batch job ids. **Superseded for its lock-proximity fields by `20261113-150554-fb302c35`** -- see "DR-0005 lock-proximity correction" below |
| `records/20261113-150554-fb302c35.*` (+ `.calibration.json`) | the same grid re-reduced under DR-0005's own lock-proximity convention (issue #467); `Supersedes: 20261010-175052-7e279ab`. **Replay this one.** |
| `records/20261010-175419-7e279ab.*` | matched-seed behavioral replay (108 streams, model output). Carries no lock-proximity field; not superseded |

Headline (see the records for the tables): a 60 mV common-mode shift -- the outer stress point of
this sensitivity sweep, not a guard band -- slows the ring by +9.9 % to +31 %
across the PVT grid; DR-0003's 1.036 `Q` margin is exhausted within 3-8 mV of common-mode shift at every grid
point (period term only); the model-derived `H` bound crosses DR-0004's `H = 0.5` evaluation floor within 60 mV
at 3 of 27 grid points; the closest small-rational approach stays above 6 % (6.15 % under DR-0005's own
convention; the superseded record reported 6.55 % -- see below). Issue #262 is decided (operator ruling,
2026-10-15): the operating point is nominal-only for aging, and end-of-life qualification requires a
reliability-backed mission profile and a Vth guard band; the ruling sets neither a numerical guard band nor a
lifetime and authorizes no resizing
([October 15 ruling](https://github.com/2AMLogic/sky130-trng/issues/262#issuecomment-6202634084));
nothing in `spec/` is changed here.

## DR-0005 lock-proximity correction (issue #467)

`analysis/sensitivity.py` used to compute `lock_proximity` with an
**order-dependent** form (`r = periods[j] / periods[i]` in pair-enumeration
order, searching both `p/q` and `q/p`). DR-0005 section 2 fixes the convention
as slower period over faster period against a rational written `>= 1`, so the
old form reported **more** margin from the lock rational than DR-0005's own
definition gives, and printed the rational upside down (`3/4` where DR-0005
writes `4/3`). The analysis now uses the shared `sim/bin/lock_proximity.py`.

`sim/` records are append-only, so `20261010-175052-7e279ab` is untouched and
`20261113-150554-fb302c35` supersedes it, re-reducing the **same committed raw
responses** (no re-simulation; the `corners/` bundle is copied byte-for-byte)
with its own `.calibration.json`. All 114 array rows' `lock_proximity.distance`
move, by up to 0.031; the grid minimum goes **6.55 % -> 6.15 %**, rational
`3/4` -> `4/3`. The headline statement above ("stays above 6 %") still holds.

The correction reaches **only** the lock-proximity fields --
`rows[].metrics.lock_proximity.{distance,rational,meaning}`,
`rows[].delta.lock_distance`, `summary.lock_by_shift`,
`summary.asymmetric[].lock_distance` and
`summary.envelope.rows[].points[].lock_distance`. Every other row, delta,
envelope and summary field is byte-identical (`sim/tests/test_vth_drift.py`
asserts exactly this). Nothing in the DR-0003 `Q`-margin or DR-0004 `H`-floor
view changes; `lock_proximity` is a reported column with no gate on it.

**`--check` on `20261010-175052-7e279ab` now exits 1 by design** -- it carries
the old convention and is never edited. Replay the superseding id:

```bash
python3 sim/ro-vth-drift-sensitivity/analysis/sensitivity.py --check \
    sim/ro-vth-drift-sensitivity/records/20261113-150554-fb302c35.json
```

The superseding replay prints `generator hashes: DIFFER` and **exits 0**
(DR-0019, below): the record pins the `aging.py` bytes that minted it
(`25607e21...`, pre-#492) and the file has since moved
(#487/#492 moved the digest helper into `layout/bin/_hashing.py`), but the
evidence itself reproduces -- rows/summary MATCH, calibration MATCH, netlists
regenerate byte-identically -- and byte-identical netlist regeneration is the
discriminator that decides the exit code, per DR-0019.

**Provenance pins are reported, not gated (DR-0019, issue #528).** Operator
ruling 2026-11-15 (`/fleet:decide` round 20261111-r14, q100, option (b)):
`check()`'s exit code no longer folds in the file-provenance legs
(`generator_sha256`, `aging_sha256`). A record's provenance block records
*which bytes minted it*; it is not an assertion that the tree still carries
them, and a mismatch is expected drift as the shared digest helper evolves.
The old contract was already partial -- the record's `analysis_sha256` and
`manifest_sha256` pins were never gated -- so gating `aging_sha256` alone was
an accident of which helper got consolidated, not a principle. A stale pin
stays visible (the `DIFFER` print is retained); the accepted loss is a
behaviour change that produces byte-identical netlists, guarded behaviourally
by `layout/test_hashing.py` and by the replay's own rows/summary and
calibration re-derivation. No record is minted or edited for a byte move;
see `spec/decision-records/DR-0019-provenance-pin-exit-contract.md`.

The controls record `20261010-164921-7e279ab` and the behavioral-replay record
`20261010-175419-7e279ab` contain no lock-proximity field and are **not**
superseded; the controls record's own `--check` still passes unchanged.

A future correction of this shape uses `sensitivity.py --supersede RECORD.json`,
which re-reduces that record's own committed responses into a new record,
calibration artifact and bundle; it never edits the record it supersedes.

## Controls-record `aging.py` pin history (issue #498)

`records/20261010-164921-7e279ab` is this study's controls record, and its
`provenance.aging_sha256` pins the `aging.py` bytes as of the commit that minted
it (`01309d60`, 2026-10-10). Since then `aging.py`'s bytes have moved by **pure
refactor, with the behaviour unchanged**: `c52cc9ba` (2026-11-07, #455) replaced
the in-file `sha256_file` one-liner with a re-export of
`layout/bin/_hashing.py`'s byte-identical implementation, and the #487
digest-helper consolidation (PR #492, merged as `0fd83357`) has since moved
them a second time. Neither changes what `aging.py` computes.

The consequence is the guard working as designed, not a defect:
`sensitivity.py --emit-record --controls 20261010-164921-7e279ab` refuses while
the file's bytes differ from the pin, because `--emit-record` admits **fresh**
simulation output, and "same generator as the controls" is exactly what the pin
asserts on that path. The refusal message reports both digests and points here.
How to read it:

- **Bytes-only move** (the case so far): the committed evidence is not
  invalidated and nothing needs re-running. `--check` replays each committed
  record from its **own** raw responses, and the byte moves do not touch those
  replay legs: the controls record's own `--check` passes, and the documented
  replay `--check records/20261113-150554-fb302c35.json` still reports
  matching rows/summary and calibration, byte-identical netlist regeneration
  and agreement among the response, stored netlist and plan digests. Since DR-0019
  (`spec/decision-records/DR-0019-provenance-pin-exit-contract.md`, resolving
  issue #528), the provenance pins are **reported, not gated**: that replay
  still prints `generator hashes: DIFFER` -- the record pins the pre-#492
  `aging.py` bytes -- and exits 0 because all five replay checks pass:
  rows/summary, calibration, byte-identical netlist regeneration, input
  digest agreement and manifest coverage. The regeneration check (`ok_gen`)
  verifies that the current generator still produces the stored netlists
  byte-for-byte, which is what the refusal message asks the reader to check.
  `--supersede` never applied the byte pin, because it re-reduces committed
  responses rather than admitting fresh simulation. The pin is restored whenever
  the controls campaign is next re-run for a study extension.
- **Behaviour really changed**: the refusal is the guard doing its job -- re-run
  the controls (`--emit-controls`) and cite the new controls record.

The two checks that discriminate the cases are named in the refusal message:
`analysis/sensitivity.py --check RECORD.json` (proves the netlists still
regenerate byte-identically from the committed plans) and
`layout/test_hashing.py` (the behavioural guard on the shared digest helper).
Changing what the pin covers would weaken a ratified evidence guard to make
refactors cheaper; that is a `spec/` decision record, not something this study
changes on its own (issue #498 records the reasoning).

## Execution notes (what did not go to plan)

- The fleet runner is klt 0.5.0 and refuses the host's 0.7.0 client (`batch_runner_version_mismatch`; already
  tracked in `2AMLogic/klayout-tools` #2948 / #2851). The grid was submitted with a throwaway
  `uvx --from "klayout-tools==0.6.0" klt sim` client; no host tool was changed. Controls ran with the host klt
  locally (single points).
- First grid attempt at the array deck's source stop (200n) lost one unit (`tt1b` measurement: the 50th edge of
  the slowest shifted ring falls after 200n). The array stop was raised to 300n for every array row and the
  controls re-minted; the aborted first-attempt responses were not recorded.
- Four ring units aborted on the fleet (`2AMLogic/klayout-tools#3067`). Two cleared on a same-stop re-run; two
  (ss / -40 C / 1.62 V at 20 and 40 mV) failed deterministically with ngspice `Timestep too small` at the final
  breakpoint and were re-run with the ring stop nudged to 180n, which changes their noise realization: they are
  flagged `stop_override` and only their period/swing (not `sigma_1`/`Q_ring` deltas) are comparable to the
  matched zero-shift row. No unit was dropped.
