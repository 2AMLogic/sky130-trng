# post-layout-whole-block -- whole-block characterization (issue #174)

Append-only slug for the composed `layout/trng_whole/trng_whole.gds`
(sha256 `af2f8dfe2800599e97d769bdedd14924c9fa3f24fc7e1c4f43ccd72ac5572ddd`,
top `trng_whole`, 123 ports). Part of #170; contributes to #18 AC3.
Provisional, simulation-derived, not foundry sign-off, **not silicon**.

**Status of this slug: the 12-point coupled matrix is COMPLETE -- 12 of 12
points MET -- and #18 AC3 is NOT claimed** (O5d, O7 and O8 stay UNMET by
construction under DR-0017; `ac3_claimable` is `false`). The dated record
under `records/` (`20261201-034131-ca14b027`) covers the four-word routed
design and supersedes `20261130-195809-ba5306bb` for all twelve rows.
**#308** supplies measured W1/W2 rail currents, gate-level leakage and switching
estimates, and static IR scenarios on the four-word layout -- with and without
ESTIMATED per-instance digital loads, on met1-met5 and on the li1+mcon full stack.
No digital current is measured, so O5d, O7 and O8 remain UNMET. The
[power and IR record](#static-ir-klt-power-and-whole-block-active-power-measured-loads-308)
gives the coverage at the 20 µs operating point.
`records/20261130-223000-697d5750` established why the point that record
left UNMET failed: a lost `d_genlut` transition in the gate model's
timed-delay realisation under the coupled solver. The timer found positive
register-to-register hold margins in that deck. Under DR-0022 (#862), every
primitive now carries **one delay**, the Liberty rise/fall pair's maximum in
both directions, so the XSPICE event kernel can never remove and revive a
primitive's pending transition. In one line: every point of the DR-0017
option (b) coupled deck ran the whole program on the klt batch fleet on
2026-12-01 on that realisation and the digital responses equal the
normative model's replay at all twelve; at ff / -40 C / 1.98 V the raw FIFO
census shows `raw_count` never leaving the model and no lost-transition
cycle in 75, and the eleven earlier MET points' ring-rail currents are
unchanged within 0.006 %. The transistor-level flat-deck matrix those
points were first attempted with remains infeasible
(`records/20261106b-rate-probe-repinned-timeout.md`).
Nothing in this slug was computed by a hand-launched ngspice grid.

How the whole-block work is to be reduced (analog at transistor level, digital at gate level; digital-current, IR and `Ts` rows stay UNMET): `spec/decision-records/DR-0017-whole-block-reduced-work-pvt.md` (Accepted 2026-11-05, #404). How the digital half of that option is timed -- one delay per primitive, the Liberty rise/fall pair's maximum in both directions, and why an asymmetric pair could lose a transition under the coupled solver: `spec/decision-records/DR-0022-gate-model-one-delay-per-primitive.md` (Proposed 2026-12-01, #862).

## What is in the slug

| Path | What |
|---|---|
| `make-netlist.py` | `klt extract --deck sky130 --pdk sky130A` over the committed GDS, then recorded text transforms (port canonicalisation of header AND device body, `$` scrubbing, bracket de-indexing; #435). **Connectivity netlist: devices and nets of the layout, no extracted parasitics (no R/C).** The port map follows `-o` (`OUT.spice` -> `OUT.ports.json`, #478), so only a default-output run writes the committed map. `--check` is a byte compare and reproduces only under the klt build that produced the committed netlist, `0.9.1.dev102+gef1ec19c95f6`, **and** only on the GDS it was extracted from, sha256 `af2f8dfe2800599e97d769bdedd14924c9fa3f24fc7e1c4f43ccd72ac5572ddd` (see the next row); on any other build it reports the port-order difference and names both builds, and on any other GDS it reports that the layout changed after the netlist was produced, names both hashes and exits 1 (#976, `records/20261224-netlist-check-gds-moved.md`). |
| `trng_whole.sim.spice.gz`, `trng_whole.sim.ports.json` | its output (plain-text sha256 `965f1e6c29d771d5b8e18a3ea66ccabf93f0a5eb14c3f0c23810f39ae1052c36`, 25 355 X-instances of `sky130_fd_pr__{nfet,pfet,special_nfet}_01v8` + 1 `sky130_fd_pr__diode_pw2nd_05v5` X-instance, 123 ports) and the port-order map. The plain 15 MB copy is gitignored; `make-requests.py` reads the gz. **Produced by klt `0.9.1.dev102+gef1ec19c95f6` from GDS sha256 `af2f8dfe2800599e97d769bdedd14924c9fa3f24fc7e1c4f43ccd72ac5572ddd`** (the `trng_whole.gds` committed 2026-10-07 (`3588d770`), from which the netlist was derived on 2026-11-05); the top-level `.SUBCKT` port order is a klt-build artefact (klayout-tools#5534) and anonymous-net numbering belongs to one extraction (klayout-tools#1063), so `--check` reproduces these bytes only under that build **and on that GDS**: `uvx --from "klayout-tools @ git+https://github.com/2AMLogic/klayout-tools@ef1ec19c95f6" python3 sim/post-layout-whole-block/make-netlist.py --check` -> `check OK: byte-identical, 123 ports, 25356 devices` (record `records/20261113-ports-order-klt-build.md`, #478). The committed `layout/trng_whole/trng_whole.gds` was regenerated on 2026-12-10 (`78ce5a3c`, sha256 `6738c0eb87057caf19bc6b14420a390dcce437f2a218aaf2199db4f420df6ff5`) without re-deriving this netlist, so on the current tree that command exits 1 naming the GDS change. The netlist re-derived from the current GDS is this one up to numbering -- the same device/net graph with every port and every device's pin order fixed -- and the archive is **not** regenerated (#976, `records/20261224-netlist-check-gds-moved.md`). |
| `test_make_netlist.py` | the klt-free unit tests, run on every pull request (`.github/workflows/ci.yml`): the `$`-scrub collision guard, the pw2nd diode card rewrite, the all-card-type model check, the #435 body rename, and (#478) that the port map follows `-o` and that the committed header order still equals the committed `ports.json` order; (#976) that a differing netlist is reported as a layout change (both GDS hashes, exit 1) when the GDS on disk is not the one the committed netlist came from, and as the klt-build difference when it is. No klt, no PDK, no GDS, no ngspice. |
| `check-bin-coverage.py` | scans every device card of a flat netlist against the pinned PDK's model bins (control: pre-fix netlist reports 1760 uncovered, committed reports 0). Record: `records/20261029-bin-coverage-scan.md` (issue #386). |
| `records/20261030-fleet-probe-post-bin-fix.md` | one-unit fleet probe after the bin fix: ngspice gets past parse, then times out at 3480 s in analysis (issue #386, `runs/20261030-probe-post-bin-fix/`). |
| `program.py` | the one directed bus program (75 cycles, `Ts = 100 ns`, `T0 = 320 ns`): ID / HT_STARTUP / STATUS reads with `EN=0`, `CTRL.EN` write, 32 raw samples, `STATUS`/`RAW_DATA`/`ID`/`DATA`/`ALARM`/`STATUS` reads, 32 samples with `out_ready=1`, final `STATUS`; plus `model_replay()` which replays it through the normative model `digital/model/`. Since #804 it also owns what every deck and reducer takes from that program: the shared deck constants (`VIH`, `W1`, `RAILS`, `ROUTED_V`), the `.meas` card sets (`gate_measurement_cards`, `coupled_measurements`, `whole_block_measurement_cards`, over one collector that clips past `t_stop` and refuses a repeated name) and the rail-bounded response comparator (`decode` / `response_checks`), so `make-requests.py`, `make-gate-model.py` and the two analysis CLIs import them instead of executing a sibling CLI. Since #815 it also owns the coupled matrix set (`coupled_matrix_measurements`: the coupled set plus the ring-rail W1/W2 currents and the throughput tap, the shared cards byte-identical) and the coupled oracle's two shared pieces -- `sampler_valid` (the `raw_valid` the sampler itself shows) and `coupled_capture_decode` (every cycle's strobe and bit, decoded against the point's own rail) -- that both the nominal comparator and the 12-point reducer replay through. Since #826 it also owns the standalone `raw_bit` schedule every gate-model and Icarus + SDF run is driven with (`RAW_BIT_PATTERN`, `stimulus_vectors` holding each pattern bit across the non-strobe cycles, `format_stimulus_text` for the bench's `stimulus.txt`), the top-level `decode_word` and the public capture-name regexes, so `make-gate-model.py`, `analysis/tb_whole_block_program.py` and `analysis/cross-check-icarus-sdf.py` import them instead of carrying sibling copies. |
| `make-requests.py` | emits the `klt sim` requests: `--set controls` (startup probe, local + batch), `--set grid` (since #815: **twelve coupled requests, one per matrix point**, `grid-<proc>-<m40C|27C|125C>-<supply>V`, each one process at one (T, Vdd) on all five rails, `backend: batch`, `save_mode: netlist`, 917 measurements) and `--set coupled-probe` / `--set coupled-full` (the nominal coupled rate experiment). Each driven input's `PWL` card **holds its value and then switches over `EDGE_NS` = 0.1 ns** ending at `t_edge(k) + SKEW_NS`; a breakpoint list carrying only the change instants makes a `PWL` source ramp across the whole hold interval instead (#488, `records/20261114b-pwl-hold-point-stimulus-fix.md`). The committed `corners/*/plan.json` predate that fix and are **not** regenerated -- the next run writes a fresh corner directory, and no committed report has a measurement. Since #595 each grid request's `plan.json` also carries `gate_model_pvt`: the boundary-load option (2) plus the digital half's Liberty deck (path + sha256 + error directions, since #815 the point's own single row) from `pvt_deck_map.py`, with an unmapped point failing generation closed. Since #982 every `plan.json` carries two GDS stamps: `trng_whole_gds_sha256`, the GDS the inlined netlist was extracted from (`make-netlist.py`'s `PRODUCING_GDS_SHA256`), and `trng_whole_layout_gds_sha256`, `layout/trng_whole/trng_whole.gds` as it sits on disk when the plan is written -- different while the layout is ahead of the netlist; a plain `trng_whole.sim.spice` that is not byte-identical to the archive refuses generation. (#646: a read in the LAST cycle no longer emits its 32 `rdata_k74_b*` cards.) Since 2026-11-28 the grid's timeouts are sized from the measured coupled run (`records/20261128-coupled-rate.md`): `timeout_s` 864 s per unit (2x the measured 431.63 s), and since #815 `poll_timeout_s` 1284 s (one single-process unit's 984 s bound plus 300 s), the basis in `plan.json.timeouts`; a set the fleet's 3,600 s ceiling cannot hold refuses generation. **Since #815 the grid set emits the coupled deck per point** (DR-0017 option (b)): the extracted analog partition driving a gate model built for that point by the generator's emitter (`gate_model_lib.build_gate_model`, imported -- never the sibling CLI executed) from the deck the point maps to (the 8 distinct decks parsed once), with the 75-cycle program, the fixed 1.8 V input-high convention and the sampler as the sole source of both raw signals, plus `program.coupled_matrix_measurements` (the ring-rail W1/W2 currents and the throughput tap for O5a/O6). Its plan records the three partition hashes, the emitted netlist, gate model and Liberty sha256s and the point's `gate_model_pvt` deviations. Building the models needs the decks: `--libs-ref <dir>` (a sky130A install's `libs.ref`) or a resolvable `klt pdk find`; with neither, `--set grid` refuses before writing anything. The four committed `corners/grid-*` requests are the archived **flat-deck** grid (`grid-<T>-<V>`, three processes each, 21,600 / 6,600 s); they keep their filed values, are never regenerated, and never collide by name with the coupled set. |
| `test_make_requests.py` | the klt-free unit tests of the request generator's driven-input stimulus, run on every pull request (`.github/workflows/ci.yml`): every emitted `PWL` card evaluated at every cycle's `t_edge + CAPTURE_NS` must sit within 1 mV of a rail (the #488 control -- it fails on the pre-fix change-instants-only shape, where 344 of 3000 samples were >10 % off a rail), the hold/edge pair is asserted on the card text, breakpoint hygiene is checked (`t=0` first, `t_stop` last, no two breakpoints sharing a `f"{t:.1f}n"` timestamp, a constant input still two points), and `GRID_TIMEOUT_S` plus the committed grid requests' timeouts are pinned; (#507) every emitted measurement's `AT=`/`TO=` must sit within its own request's `.tran` stop across all four `--set` groups, the committed startup probes' nine over-`t_stop` cards are pinned in a known-stale ledger over `corners/*/request.json`, and the startup-probe timeouts (generator 3600 / 3480 + poll 3700 vs the committed batch pair's 14400 / 7000) are pinned (`records/20261115a-known-stale-startup-probe-requests.md`); (#646) a read in the last cycle emits no `rdata_k74_b*` measurement (card count 610 -> 578), earlier reads keep all 32 bits each, and a truncation whose last cycle is not a read changes nothing; (#595) the matrix-to-deck table covers tt/ss/ff x `GRID` exactly, every row IS the nearest shipped deck under the |dV|-first rule with self-consistent direction/estimate fields, an unmapped point fails `deck_row` and grid generation closed (with nothing written), and every generated grid plan carries `gate_model_pvt`; (#815) the twelve coupled grid requests are generated offline against a synthetic PDK (`SyntheticPdk`: the 8 mapped decks built from the 64 cells' committed pin/function structure, a distinct delay scale per deck) and checked for identity, mapped Liberty deck and sha256, per-deck delays, bridges and logic supply at the point's supply, partition/netlist hashes, the coupled matrix measurement set, the sampler as sole raw source at the fixed VIH, the 1-unit timeouts, the 8-deck parse cache, and the refusals (no PDK / no `--libs-ref`, a `--libs-ref` that is not a `libs.ref`, decks that do not hash to the pins, an unmapped point). Against the real install, `TestAgainstRealPdk` (skipped without it) checks every point names its pinned deck on disk, that every deck carries the raw pins' bandless bridge (#823), that the nominal point's gate model is the committed, measured one plus exactly the raw pins' bridge lines, and that the ss / -40 C / 1.62 V deck minus exactly that change hashes to the deck the fleet measured. No klt, no PDK, no ngspice. |
| `corners/<req>/` | request, plan (input hashes), report, stderr and `submit-attempts.log` for every submission, **including the failed ones** (they are the evidence). `netlist.cir` per request is gitignored (regenerated; sha256 in `plan.json` and the report). |
| `ir/run-ir.py`, `ir/*.json*` | `klt power` extraction + static IR + EM (see below). `ir/digital-loads.py` derives the per-instance ESTIMATE digital loads (`ir/digital-loads.json`): every routed instance matched by name to its DEF `COMPONENTS` entry, placed in whole-block coordinates by the `floorplan.json` recipe (verified against `interface.json`'s audited digital ports and the GDS instance transform), VPWR/VGND mapped to vdd/vss once, Liberty `cell_leakage_power` per cell and the switching estimate attributed per instance; `run-ir.py --digital-loads` places them beside the analog loads and refuses an unmapped, misplaced or unmatched row. `run-ir.py` builds the spec from `interface.json` (pads at the load case's supply), the measured loads of `measured-currents.json` (`collect-currents.py`: the 12 points' W1/W2 rail currents and `vss` return, report-sha256-verified) and the EM limits parsed from the installed `sky130_fd_sc_hd__nom.tlef` (`parse_em_limits`, mA/um and mA per via at Tj = 90 C); places the ring loads at their rail islands' centroids and the sampler's `vdd` current over the padded island's nodes inside the analog macro (never on a pad-less piece); reconciles attached vs measured current per rail and the `vss` return; checks KCL at every non-pad node and the I x R sum along the pad-to-worst-node path; and writes `spec.*`, `response.*.json.gz`, `summary.*` per case (`--stack met1-5|full`, `--sampler-placement distributed|port`, `--window w1|w2`, `--point`). `island-classify.py` locates each pad-less `vdd` conductor from its extracted met1 nodes and counts its physical contacts using KLayout; `bridge-check.py` measures the gate model's bridge currents on the deck's own cards (local ngspice); `digital-leakage.py` sums Liberty `cell_leakage_power` over the routed digital netlist; `record-308.py` mints the #308 record from these pieces. Contract tested by `sim/tests/test_whole_block_ir.py` (no klt). |
| `analysis/reduce-whole-block.py` | the reduction: enumerates the 12 points itself, marks a point MET only on a clean corner + oracle match, everything else UNMET with a reason; mints the record. Since #815 each `grid-*` report is first matched against its own `plan.json` / `request.json` (the deck it ran is the deck the plan hashed; each corner is one of the plan's points on all five rails) -- a mismatch is UNMET on the point it reports *and* on the point its plan asked for, unscored, and a second report claiming a point is UNMET rather than picked between -- and a coupled plan (`raw_source == "analog_sampler"`) is scored through the sampler's oracle (`program.sampler_valid` + `coupled_capture_decode`, every level against the point's own rail) over the coupled matrix set; any other plan, or none, keeps the flat-deck contract, so the archived flat `corners/grid-*` stay readable. Tested by `sim/tests/test_whole_block_reduction.py` (complete matrix MET; an omitted point, oracle mismatch, absent measurement, errored corner and klt error envelope are each UNMET; the committed nominal coupled capture replays to 75 strobes and 311 responses, and a corrupted capture, omitted current, wrong-point report, other deck, rail mismatch, duplicate point and failed unit are each UNMET). |
| `make-gate-model.py` | the **gate-level model of the digital half** (DR-0017 option (b), issue #486): every `sky130_fd_sc_hd` instance of `layout/trng_digital/trng_digital.routed.v` becomes one XSPICE event-driven primitive (`d_genlut` / `d_dff`) carrying one delay, reduced from one Liberty deck (the rise/fall pair's maximum in both directions since #862, DR-0022: an asymmetric pair let the XSPICE event kernel remove and revive a primitive's pending transition under the coupled solver), with `adc_bridge`/`dac_bridge` at the boundary; emits the model, a manifest, and a runnable `klt sim` request. **Fails closed** on an unknown cell, an output pin with no Liberty `function` and no `ff` group, a multiply-driven or undriven net, or a flop with no `d_dff` mapping -- and writes nothing. Record: `records/20261114-gate-model-realisation.md`. Since #595: `--point PROC:TEMP_C:VDD` takes the Liberty deck from `pvt_deck_map.py` (sha256-pinned, unmapped points refused) and derives the bridge supply, temperature and process corner from the point; every plan carries the boundary-load option (2). Since #815 the XSPICE emitter (`build_gate_model`) and the deck-to-cells loader live in `gate_model_lib.py`, re-exported here, so `make-requests.py --set grid` builds one model per matrix point by import instead of running this CLI twelve times. |
| `analysis/compare-gate-model.py` | the oracle comparison and rate reduction for a gate-model run: decodes each measured level (refusing anything that is not a resolved rail, so an UNKNOWN net can never round to 0), compares every digital response with `program.model_replay()`, and scores the measured s-per-simulated-ns against the pass criterion computed from the same constants. For a coupled deck (`plan.raw_source == "analog_sampler"`) the model is replayed with the captured sampler input and the strobes are checked against the sampler's documented `raw_valid`, not the standalone testbench's per-cycle strobe; since #815 that reference (`program.sampler_valid`) and the every-cycle strobe/bit decode (`program.coupled_capture_decode`) are `program.py`'s, shared with the 12-point reducer. |
| `pvt_deck_map.py` | the single source of truth for #595's two choices: the boundary-load option (2, Liberty input-pin capacitance of the receiving cells at the mapped deck) and the 12-row matrix-to-deck mapping -- each row a named deck, its pinned sha256, dT/dV, and the delay/power error directions under the declared nearest-deck rule (min \|dV\| first, tie-break \|dT\|). `deck_row`/`plan_entry` fail closed on unmapped points and on a PDK whose decks hash differently. Record: `records/20261121-pvt-deck-and-boundary-load.md`. |
| `analysis/first-x.py` | reduces one `--set x-probe` directory (plan, report, waveform JSON when captured) to the first cycle any flop output reads UNKNOWN and the flop outputs X at it, every probe net's first UNKNOWN in time order when the waveform came home, and per edge: the clock's threshold crossing, the leaf-clock window, each sampler pin's threshold crossing and each raw pin's X (#823; `records/20261130-141500-823-x-probe.md`). `--set x-probe` is `make-requests.py`'s localisation deck: one matrix point's own coupled deck truncated to `--cycles` (42), probe `dac_bridge`es with `out_undef` outside the 0/1 swing (at most 64 nodes per card: ngspice-47's dac_bridge corrupts its heap above ~144), waveforms of the boundary's data and reset nets and the sampler-pin cone (the clock tree is not bridged: its breakpoints restarted the solver into a non-converging 2 ps step in the ring-enable-low window, #843), a census of every flop output per cycle with its nodes saved, the `t_x_*` cards declaring a miss as `not_reached`; no credit. Pure reading, no simulator. |
| `test_first_x_census.py` | the klt-free unit tests of `analysis/first-x.py`'s census reduction (`census_from_measurements`, #836), run on every pull request (`.github/workflows/ci.yml`): the `xq_<flop>_k<k>` cards reduce to an `int` first X cycle and the exact sorted flop list X at it -- the control for PR #835's first two heads, where `for k in census` made the first cycle a flop name and the list unconditionally empty -- plus the empty census, a flop first X only later, resolved and `None` values ignored, the at-or-above-`X_LEVEL_V` threshold, no file access, and that `analyse()`'s three `census_*` keys are that function's output. No klt, no PDK, no ngspice. |
| `analysis/hold-setup-margins.py` | the hold / setup table of one matrix point's gate model from the model's own delays (#853): reads the emitted XSPICE netlist back as a timing graph (every delay from the `.model` cards), computes the clock tree's leaf arrivals by transition sense, every register-to-register hold and setup margin in the STA sign, and every sampler-pin-to-flop slack over the measured `raw_bit` offset range widened by the crossing quantum. `--point PROC:TEMP:VDD [--libs-ref DIR]` builds the point's model through the generator; `--model FILE` times a deck that ran. Pure reading, no simulator. Finding at ff_n40C_1v95: 66 flop clocks within 6.7 ps, smallest clk->Q 208 ps, 22 321 register pairs with minimum hold slack 287 ps and none negative; the sky130_fd_sc_hd decks carry no setup/hold constraint arcs, so both thresholds are 0 ps. Tested by `sim/tests/test_hold_setup_margins.py` (the timer on a hand-computed synthetic model: clock sense, a capture clock 100 ps late is not a hold race at 200 ps clk->Q and one 250 ps late is, the sampler slack range, three refusals, the section boundary, the CLI). No klt, no PDK (with `--model`), no ngspice. |
| `make-requests.py --set fifo-probe` | the raw FIFO census probe (#853): ONE matrix point's own GRID deck untouched -- the full program, the grid's own 917 cards, the netlist byte for byte -- with the raw FIFO's registers censused every cycle through the X probe's `dac_bridge` (`--census count\|fifo\|all`), one leaf clock watched for extra rising edges (`--clock-leaf`, default `raw_count[0]`'s; `dn_clk`, the root and the intermediates are refused, #843), optionally `--bridge NET` waveform-only nets, `--edge-times` (each censused bit's first rise and fall after every edge) and `--waveforms` (klt `options.waveforms`, refused over the runner's node cap). `gate_model_lib.FifoProbe`. Tested in `test_make_requests.py` (the deck is the grid deck plus exactly its probe block; the census modes; the leaf detector's cards; the refusals). |
| `analysis/fifo-probe.py` | reduces a `--set fifo-probe` unit to what the counter did: the census beside the normative model's own registers after every edge (a snapshot replay asserted equal to `program.model_replay` row for row), the per-edge steps, the leaf clock's edges and glitch flag, each bit's transition times, and the grid oracle scored as the 12-point reducer scores it. Tested by `sim/tests/test_fifo_probe_reduce.py` (the probe's levels never round, an absent census bit reads `None`, the clean vs glitching leaf, the model's counter 1 .. 31 at cycles 5 .. 35 pushed at 36, a double step read with its glitch). |
| `analysis/deck-axis-sensitivity.py` | the #595 direction evidence, pure Liberty parsing over the cell types the routed netlist uses: per-axis delay and `cell_leakage_power` ratios between deck pairs that isolate temperature (fixed V) and supply (fixed T). Finding: both sensitivities have the same sign (faster warm AND faster at high V -- temperature inversion), so every mapped row's net delay direction is established. Run on request (needs the PDK), not a CI test. |
| `sim/tests/test_gate_model.py` | the klt-free unit tests of the generator, run on every pull request: the committed manifest is checked against a fresh parse of the routed netlist (every instance accounted for, histogram, port list, DR-0017 boundary, and since #843 every `adc_bridge` one comparator at the deck's threshold -- the live manifest is the committed one plus the raw pins' card, with the band's two edges collapsed onto it, and since #862 the one-delay rule), the Liberty-function to truth-table mapping and the NLDM bilinear interpolation are checked on hand-computed values, every emitted primitive carries one delay equal to the Liberty pair's maximum (#862, on the synthetic and the real deck), and six refusal paths are checked to exit non-zero leaving no output; (#595) `--point` parsing/refusal paths are klt-free, and against the PDK all 12 pinned deck hashes match disk and a `--point` run carries the mapping in its plan and request. No klt, no PDK, no ngspice (the PDK-gated classes skip without it; the real-engine reproducer of #862 skips without ngspice). |

## The four PVT points

Resolved from the decision records, not the planning document: DR-0010
row 9 ratifies the envelope as 1.62 / 1.8 / 1.98 V (1.8 V +/-10 %) and
-40 / 27 / 125 C, and DR-0003 section 5 / DR-0008 fix the four (T, Vdd)
points every post-layout campaign in this repo uses:
(-40 C, 1.62 V), (27 C, 1.80 V), (-40 C, 1.98 V), (125 C, 1.98 V), each x
`tt`/`ss`/`ff` = 12 points. All five supplies (`vdd`, `vddr1`-`vddr4`) move
together with the point. Digital input high level is fixed at 1.8 V at every
corner (VIH(1.62 V) = 1.05 V accepts it); the supply sources carry the corner.

## Assumptions (declared, per the issue)

* Clock `clk` period `Ts = 100 ns`, **not DR-0003's 20 us** -- the same
  compute-budget deviation every post-layout sampler deck here states. The
  digital section is synchronous, so the program's cycle behaviour is
  independent of `Ts`; the analog sampling aperture is not, so raw-bit
  statistics from these decks are not entropy evidence at the ratified `Ts`.
* Reset: `rst_n` low until 300 ns; `clk` starts at 320 ns. Rings enabled at 5 ns.
* Loading: only the testbench's PWL/PULSE sources drive inputs; outputs are
  unloaded (no pad/off-chip capacitance model exists in the repo).
* Raw-tap boundary: the real post-layout sampler's `raw_bit`/`raw_valid`
  (internal to `trng_whole`) are measured at `Tedge(k)+80 ns` and fed to the
  normative model as the oracle's raw-tap stimulus.
* Throughput tap: `t_out_valid_first`, the first rise of `out_valid` (word
  availability after 32 raw samples at `Ts`). The start-up gate keeps
  `gated=1` for the 1024-sample window, which the budget cannot reach, so the
  conditioned `DATA` path is exercised only as a blocked read.
* Digital library/corner mapping: the digital cells are the extracted
  sky130_fd_sc_hd transistors, simulated with the same `.lib sky130.lib.spice`
  `tt`/`ss`/`ff` process corner as the analog devices (not Liberty STA).
* Power windows: W1 = rings running, digital reset-held, `clk` not started;
  W2 = every program cycle. The ring enable is `PULSE(0 VIH 5n 100p 100p 1u 2u)`:
  the rings are on for all of W1 (50-250 ns) and for 48.1 % of W2 (520-7770 ns),
  so W1 is the steady ring-running current and W2 is that current times the
  enable duty (W1 / W2 = 2.076-2.0795 at every measured point). Sign: `i(Vsrc)`
  is negative when the source delivers; the reducer negates. "Dynamic" digital
  power is `(I_vdd[W2] - I_vdd[W1]) * Vdd` for this program's activity only; it
  is negative at every measured point because the sampler's own `vdd` current
  follows the ring enable, so it is not a dynamic-power figure. Leakage and
  dynamic are not otherwise separable in a transient.

## Static IR (`klt power`) and whole-block active power: measured loads (#308)

The [current digital-load and full-stack record](records/20261228-111010-0ed194c7.md) reports
EM coverage for each solve. In each of the three converged full-stack cases, the solver
checked all 44 609 mcon edges against 0.36 mA per via at 90 °C and skipped 404 611 li1
edges because the LEF gives no li1 limit. A bounded solve can also skip edges whose
branch currents are unavailable. The record gives the counts and reasons by layer.
The [previous record](records/20261228-111010-0ed194c7.md) checked that the analog loads,
stack and pads match the baseline before attributing a droop change to digital loads.
The [second digital-load record](records/20261228-090951-9411ef9d.md) corrects the
rail reconciliation in the [first digital-load record](records/20261228-070702-9ebdb15c.md). It retains the
three measured power points from the [full-period record](records/20261228-050024-2017a231.md),
which superseded the [original full-period estimate](records/20261228-041434-f961791d.md).

**Archived (assumed loads, `ir/summary.json`, #174):** met1-met5 stack, four
ring loads of 20.55 uA each (DR-0003's per-ring maximum, an assumption) at the
ring islands' node centroids, pads at 1.8 V, no EM limits. Worst droop 8.05 mV
on `vss`; EM `not_checked`; GDS `af2f8dfe...`. **Partial, assumption-loaded.**

**Measured loads (`ir/summary.measured-loads.json`, #308):** the same stack on
the current GDS (`6738c0eb...`), with the 12-point coupled matrix's **measured**
per-supply currents (`ir/measured-currents.json`, every rail of every point of
record `20261201-034131-ca14b027`, report sha256 re-verified by
`ir/collect-currents.py`, the `vss` return read from the reports). Load case =
the worst-current point **ff / +125 C / 1.98 V, W1** (rings enabled, clk
stopped): four ring loads at their rail island centroids (98.44 uA), the
sampler's `vdd` current (237.94 uA) over 16 equal taps on the padded `vdd`
island inside the analog macro, every instance returning to `vss`; pads at
1.98 V. The gate model has no supply terminal, so the solve carries no
digital load. On the deck's own cards, `ir/bridge-check.py` measured 0 A at
the ADC input, 0 pC at the open DAC output and 197.9 pC at the DAC output
with a 1 kΩ load. EM limits per role come from the
installed sky130A `sky130_fd_sc_hd__nom.tlef` (`DCCURRENTDENSITY AVERAGE`,
sha256 `5de46c6f...`, **Iavg_max at Tj = 90 C**; installed SOURCES stamp
`f6eeac7d`, repository layout and sim pins `c6d73a35`), converted x 1e-3 to A/um
and A. Still **partial**: no via cut counting, no device bodies, static loads,
li1/mcon omitted.

| net | attached | worst droop | worst metal edge (90 C limit) | worst via edge (90 C limit) |
|---|---:|---:|---|---|
| `vdd` | 237.943 uA | 21.20 mV | met1 46.9 % (223.1 / 476 uA) | via 76.9 % (223.1 / 290 uA) |
| `vss` | 336.379 uA return | 28.02 mV | met1 43.7 % | via 71.8 % (208.2 / 290 uA) |
| `vddr1`-`vddr4` | 22.8-26.4 uA | 0.37-0.47 mV | met1/met2 <= 5.5 % | via <= 9.1 % |

Per rail the attached current equals the measured one; the `vss` return equals
the sum. Independent checks per net: KCL at every non-pad node (<= 1e-12 A)
and the sum of I x R along the pad-to-worst-node path against the solved
voltages (`vss`: 381 edges, -28.018128 vs -28.018128 mV). With the sampler load
concentrated at the macro's `vdd` port instead
(`ir/summary.measured-loads.port.json`) `vdd` droops 0.14 mV and the worst
droop is 14.60 mV. Both placements assume an allocation of the sampler current.
Keeping all four ring currents and concentrating the 237.943 uA sampler load at
`sampler_w1_00` (1.230, 274.420 um) gives 38.8815 mV on VSS.
In the distributed case, 223 uA (15 of the 16 taps) of the sampler's supply runs
through a chain of **single-cut met1-met2 `via` hops in series** (three, at
x = 115-116 um, y = 293-298 um, each one 0.15 x 0.15 um cut) on the analog
macro's `vdd` path, which uses the met1 rail as a conductor between met2
jumps. EM verdict
**`pass_partial`** (19 199 edges checked, 0 fail, 1 092 unchecked = the 12
pad-less tie pieces); the worst edge sits at 77 % of the 90 C limit **at the
125 C point**, where the 90 C limit does not apply: EM at 125 C is **open**.

**All twelve pad-less `vdd` ties connect to the padded island through li1/mcon** (`ir/island-contacts.json`). In the met1-met5 model `vdd`
is one padded island + 12 met1 pieces of 83 nodes / 91 edges, 3.0 x 1.1 um at
y = 272.6-273.7 um, one or two per ring position: each is the met1 `vdd` tie
of a sampler-core slice's `sampler_nand2`. Each tie has three distinct mcon
cuts landing on li1 and zero met1–met2 vias. On `vdd#1`, the three centers
are at x = 5.87, 7.83 and 8.45 µm, all at y = 272.83 µm. The neighboring
`y` conductor has its own contacts. The JSON lists the contact coordinates
and the labels on the connected metal and li1 for every tie. With li1 + mcon
declared and
`max_decomposition_cells: 200000` (klayout-tools#3124 closed; klt
commit `a53d10ccab03`), the full-stack extraction solves: **6 islands, 0 unsolved,
390 715 nodes** (`ir/summary.pads-only.full-stack.json`) -- all twelve merge
into the padded island. The earlier census also found twelve islands. Its
window counts included duplicate shapes and contacts on the neighboring signal. The superseding
record preserves the individual VDD contact coordinates. Follow-up for
layout: these ties are supplied through li1 (12.8 ohm/sq). The full-stack solve
**with loads** now completes on `klt` 0.10.15 (its SSOR solver with series/leaf
reduction, klayout-tools#11561 closed: `max_ir_iterations` bounds the solve and
`--progress` reports it): 390 715 nodes, 6 islands, all solved in about 1 300
iterations per island, where the earlier Jacobi-CG attempts ran 23 and 32 min of
CPU without finishing. `ir/run-ir.py --stack full` reproduces it; the response
(about 0.5 GB plain) is not retained, the summary carries the checks.
`VPWR`/`VGND` are labels on the same conductors as `vdd`/`vss`
(`interface.json` `supply_aliases`; `klt power` matches by any label carried),
so the new specs request the six physical nets only.

**Active power at Ts = 20 µs: unmet (measured).** W1 gives 603.4 µW at ff/−40 °C,
523.4 µW at tt/+125 °C and 666.0 µW at ff/+125 °C, all at 1.98 V with
reset held and the clock stopped; W2 averages the 100 ns bus program at
48.07% ring duty. Neither window measures a full active period. The
[current record](records/20261228-050024-2017a231.md) replays three complete coupled
Ts = 20 µs periods on the batch fleet (`tran 20p 20321n`, rings on, reset released
at 300 ns, bus quiet, measured over 320–20320 ns, job runtime 2229–2684 s):

| corner (1.98 V) | clock high (µW) | clock low (µW) | full cycle, five analog rails (µW) | W1 re-measured vs #307 |
|---|---:|---:|---:|---|
| ff / −40 °C | 541.47 | 754.51 | **648.42** | 604.77 vs 603.36 (+0.23 %) |
| ff / +125 °C | 631.99 | 834.90 | **733.85** | 665.23 vs 666.03 (−0.12 %) |
| tt / +125 °C | 474.51 | 651.21 | **563.21** | 523.44 vs 523.44 (+0.00 %) |

Each corner reaches the 500 µW target on the five measured analog rails alone, so
the strict target is a measured failure there, as DR-0021 expected; nine corners are
uncovered and a pass would need all twelve plus measured digital leakage and switching.
Each fleet report's executed model library and PDK were matched to its #307 worker run
before grading; the fleet's ngspice-47 binary is a different build from #307's
(`b53a1e33…` vs `e12148ba…`), and the W1 re-measurement on the same deck bounds what that
change moved at 0.23 %.

**Digital switching power estimate.** Icarus Verilog simulated the routed digital netlist
(2321 cells, 456 flops) over 320–20320 ns with a quiet bus and `CTRL.EN` at zero.
The VCD contains one rising and one falling clock edge. The clock tree accounts for 152
transitions and `raw_valid` rises at 320.3 ns, just after the first clock edge, giving 153
transitions on 77 nets. `ir/digital-switching.py` charges receiver capacitance on rising
edges and reads the Liberty rise/fall energy at the nominal slew and each output's pin
load. Flop outputs hold throughout the window and contribute zero output-arc energy.

For the three measured analog corners the mapped digital views give **1.33 µW**
(`tt_100C_1v80`), **1.52 µW** (`ff_n40C_1v95`) and **1.63 µW** (`ff_100C_1v95`).
Each estimate is below 0.24 % of its corresponding analog sum. The per-view breakdown in
`ir/digital-switching.json` excludes wire capacitance, slew variation and sampler-side
drivers. O5d still requires a digital current measurement. The twelve Liberty
leakage estimates use the same voltage-first deck mapping as the grid, each at the view's own
temperature and voltage. The [isolated sampler_core study](../post-layout-sampler-core/analysis/active-power-budget.md)
covers a full 20 µs period on the unloaded schematic and PEX configurations.
The coupled whole-block deck has its own extraction and loading.

**Digital-loaded static IR: ESTIMATE loads, placed per instance.** The routed logic does
support defensible instance loads, at estimate level: `ir/digital-loads.py` matches all
2 321 routed instances by name to the DEF `COMPONENTS` (8 605 components = 2 321 logic
cells incl. one `diode_2` + 5 580 fill + 704 tap; no type mismatch, none unmatched), maps
each DEF position into whole-block coordinates with the composition recipe
(`mirror_x` at x = 200 µm: whole = (200 − x, y); verified against `interface.json`'s
audited `clk`/`rst_n`/`VPWR`/`VGND` ports and the GDS instance transform, 0 µm
difference), maps VPWR/VGND to `vdd`/`vss` once, and derives two currents per instance at
the worst-current point's mapped view `ff_100C_1v95` (100 °C / 1.95 V). The view is 25 K
cooler and 0.03 V lower than the analog case, so it is expected to underestimate leakage.
The ff deck pair suggests a ×3.8 increase over the temperature gap at fixed voltage.
The cell scalars and this extrapolation give no guaranteed minimum for reset-held W1.
For example, the 348 routed `nor2_1` cells each use 3.970399 nW, while the same view's
conditional values range from 0.4408792 to 8.2658351 nW. The two loads are

* **leakage**, 14.0796 µA total: Liberty `cell_leakage_power` / 1.95 V per cell, static
  and state-independent -- the consistent digital term in the clock-stopped W1 window;
* **switching**, 0.8335 µA placed: the Liberty pin-energy estimate above attributed per
  instance (pin charging and output arcs to the driver, input energy to each receiver)
  and time-averaged over the quiet-bus Ts = 20 µs period; 0.96 nA on externally driven
  nets and 0.32 nA priced below zero are not placed.

Placed beside the W1 analog loads at ff / +125 °C / 1.98 V (`run-ir.py --digital-loads`):

| stack | digital load | worst droop | Δ vs no digital | vdd / vss attached |
|---|---|---:|---:|---|
| met1-met5 | none (baseline) | 28.0181 mV | — | 237.943 / 336.379 µA |
| met1-met5 | leakage 14.0796 µA | 28.0255 mV | +7.4 µV | 252.023 / 350.458 µA |
| met1-met5 | leakage + switching 14.9132 µA | 28.0259 mV | +7.8 µV | 252.856 / 351.292 µA |
| li1 + mcon | none | 30.2825 mV | — | 237.943 / 336.379 µA |
| li1 + mcon | leakage 14.0796 µA | 30.2898 mV | +7.4 µV | 252.023 / 350.458 µA |
| li1 + mcon | leakage + switching 14.9132 µA | 30.2903 mV | +7.8 µV | 252.856 / 351.292 µA |

Every instance attached to the padded `vdd` / `vss` islands (0 A unsolved); per rail the
attached current equals measured + estimated and the `vss` return their sum; the solver's
node injections match the snapped positions at every co-located node cluster on the full
stack (548 of 572 `vdd` clusters on met1-met5, the rest one small-cell leakage each
between two nodes 0.02 µm apart). EM is unchanged (`pass_partial`, 0 failures; the worst
edges are in the analog macro's `vdd` path). The leakage estimate is 5.92 % of the
sampler's measured `vdd` current and moves the worst droop by 0.026 %.
The W1 ground return is derived from all five analog supply currents and the
placed digital estimate. In each rail summary, `attached_minus_expected_a` is
the residual against that load model. `attached_minus_measured_a` compares
the attachment directly with the rail measurement and is null for W1 ground.
The digital current never enters a measured sum, so O7 stays UNMET and #18 AC3 stays open.

### Reproduce measured loads

Run from the repository root with the fleet artifact broker configured, the
sky130A HD library installed and `klt` built from commit `e5995b9c21b3`
(KLayout 0.30.14 for the IR solver and its Python bindings for the contact census). The collector unpacks the single report
from each restored tarball in memory and checks its digest against #307.

```bash
set -e
block=sim/post-layout-whole-block
ir=$block/ir
rid=20261201-034131-ca14b027
out=$(mktemp -d)
mkdir "$out/ir"
klt artifact get --all --prefix "$block/runs/$rid/grid-" \
    "manifests/artifacts/post-layout-whole-block-$rid.manifest.json" -o "$out/art"
python3 "$ir/collect-currents.py" "$block/records/$rid.json" "$out/art/$block/runs/$rid" "$out/ir/measured-currents.json"
loads="$out/ir/measured-currents.json"
# Per-instance ESTIMATE digital loads (iverilog + the pinned decks; the GDS check
# uses a Python that imports klayout.db, preferring the klt environment).
python3 "$ir/digital-loads.py" --require-gds-check --check "$ir/digital-loads.json" --out "$out/ir/digital-loads.json"
digital="$out/ir/digital-loads.json"
python3 "$ir/run-ir.py" "$out/ir" --measured "$loads"
python3 "$ir/run-ir.py" "$out/port" --measured "$loads" --sampler-placement port --no-response
python3 "$ir/run-ir.py" "$out/w2" --measured "$loads" --window w2 --no-response
cp "$out/port/"{spec,summary}.measured-loads.port.json "$out/ir/"
cp "$out/w2/"{spec,summary}.measured-loads.w2.json "$out/ir/"
python3 "$ir/run-ir.py" "$out/ir" --measured "$loads" --digital-loads "$digital" --digital-mode leakage
python3 "$ir/run-ir.py" "$out/ir" --measured "$loads" --digital-loads "$digital" --digital-mode leakage+switching
python3 "$ir/run-ir.py" "$out/ir" --measured "$loads" --stack full --pads-only --no-response
python3 "$ir/run-ir.py" "$out/ir" --measured "$loads" --stack full --no-response
python3 "$ir/run-ir.py" "$out/ir" --measured "$loads" --stack full --no-response --digital-loads "$digital" --digital-mode leakage
python3 "$ir/run-ir.py" "$out/ir" --measured "$loads" --stack full --no-response --digital-loads "$digital" --digital-mode leakage+switching
python3 "$ir/island-classify.py" --ir-dir "$out/ir" --out "$out/ir/island-contacts.json"
python3 "$ir/bridge-check.py" --out "$out/ir/bridge-check.json"
python3 "$ir/record-308.py" --ir-dir "$out/ir" --out-dir "$out/records"
```

Keep the record pair and its `<record-id>.inputs/` directory together. Each
path in `artifacts` resolves from the record's directory, and `artifact_sha256`
gives the exact digest of those bytes. Regenerated digital-load floats use the
shared relative replay comparison across Python versions. The distributed W1 solve needs its compressed
response. Rerunning that case with `--no-response` removes the previous response.
The record producer matches all twelve distinct corners, report and netlist hashes,
and ten W1/W2 rail currents per corner against #307. It checks the ground returns
and charge integrals against the report export pinned by the first #308 record.
The ranking sums the five measured rails per window. Each retained solver response
is checked against its spec, GDS and summary. It re-derives the digital loads
(`digital-loads.py --require-gds-check`, needs `iverilog` and the klt environment's
KLayout) and refuses a `digital-loads.json` that differs or disagrees with the
leakage and switching estimates, the GDS or the DEF; each digital scenario's
spec must carry exactly the analog instances plus that file's rows. `run-ir.py`
checks the named DEF positions and composed macro bounds before writing a spec.
The summary keeps solver convergence failures and their unsolved current. A
whole-block droop delta requires comparable solutions for every loaded island.
An EM violation returns exit 3 after `run-ir.py` writes the droop and all failing
edges to the summary, including with `--no-response`. The summary counts checked
and skipped edges by layer using the solver's net, island and edge identifiers.

The full-period experiment uses the regenerated grid deck, with its four-word
routed logic and analog sampler. Rings rise at 5 ns, reset releases at 300 ns,
the bus is quiet and the first clock period spans 320–20320 ns (49.8% high).
The return current is recorded separately. A completed run yields the analog
term only. A pass requires matched digital measurements over all twelve corners.
Before accepting an observation, the producer checks its corner's grid deck
against the hash in the #307 record. To reproduce that hash across PDK
installations, preparation, reduction and replay all use the #307 directory in the
Liberty source comment. The filename and every circuit card remain covered by the
hash. The regenerated full-period deck must match the digest of the submitted deck. Pass the original decks with `--grid-dir`, or
let the producer regenerate them locally. Prepare the request again for every
retry. Preparation gives that attempt a unique completion measurement at the final
clock edge. Both the klt report and ngspice log must contain it. The reducer
also checks the actual integration bounds and values in the engine log.
The local run directory holds the native outputs. The reducer exports the
public request and report, the executed measurement and transient cards, and
the corresponding lines from the engine log. It removes client paths and
private runner identifiers before hashing the public evidence. The record
producer replays that evidence from `active-period.json` and rejects supplied
digital terms. Both reduction and replay require the report's *executed* model
library digest and PDK identity to match the selected #307 worker run: a local
report's own digest, or a batch report's runner digest. The coupled supply sum
can establish a failure on its own.
The following commands add the three 1.98 V runs to the same fresh output. They go to the
batch fleet (`--backend batch`: one unit per job, `timeout_s` 3000 so the job fits the
fleet's 3,600 s ceiling; a local single corner may use the default backend instead). The
reducer reads the backend from the saved request. For a batch report the executed identity is
the runner's: `environment.remote.runner_models_lib_sha256` must equal the #307 worker's,
the client/runner model-library, runner-version and PDK-stamp comparisons must all match,
the worker's PDK stamp scope must be `executed` and the report's engine must be the worker's
binary. The worker must also verify the netlist closure: its sole entry must match the
regenerated full-period deck's SHA-256. The same run re-measures the W1
window on #307's own deck; a W1 power more than 2 % from #307's is refused, which bounds what
the engine build (the one input that may have moved) changed. The client/worker engine
comparison is recorded, not gated. `PDK_ROOT` pins the client's install (`~/.ciel` is the
`f6eeac7d` build #307 ran; `~/.volare` is the newer `c6d73a35` pin).

```bash
export PDK_ROOT="$HOME/.ciel"
python3 "$block/make-requests.py" "$out/grid" --set grid --libs-ref "$HOME/.ciel/sky130A/libs.ref"
for corner in grid-ff-m40C-1.98V grid-ff-125C-1.98V grid-tt-125C-1.98V; do
    unit="$out/period/$corner"
    python3 "$ir/active-period.py" "$out/grid/$corner" "$unit" --step-ps 20 --backend batch
    klt sim "$unit/request.json" --backend batch --dry-run -o "$unit/run"
    klt sim "$unit/request.json" --backend batch --submit-only --wait-for-capacity 600 \
        --submit-token "issue-308-$corner" --format json -o "$unit/run" > "$unit/submit.json"
    job=$(jq -r .job_id "$unit/submit.json")
    klt sim --job-status "$job"                                        # until state: done
    klt sim "$unit/request.json" --backend batch --attach "$job" -o "$unit/run" --report-out "$unit/report.json"
    python3 "$ir/active-period.py" "$out/grid/$corner" "$unit" --step-ps 20 --reduce > "$unit/observation.json"
done
jq -s . "$out"/period/*/observation.json > "$out/ir/active-period.json"
python3 "$ir/record-308.py" --ir-dir "$out/ir" --grid-dir "$out/grid" --out-dir "$out/records"
```

`ir/digital-switching.py` needs `iverilog` and the same `libs.ref`; its committed output
is `ir/digital-switching.json`, and the record producer re-runs it at mint time.

## Reproduce (representative, isolated output)

```bash
python3 sim/post-layout-whole-block/test_make_netlist.py # generator + committed-pair contract, no klt
python3 sim/tests/test_whole_block_reduction.py          # reducer contract, no simulator
python3 sim/tests/test_gate_model.py                     # gate-model generator, no klt/PDK/ngspice
python3 sim/tests/test_hold_setup_margins.py            # the gate model's hold/setup timer on a synthetic model
python3 sim/tests/test_fifo_probe_reduce.py             # the raw FIFO census probe's reducer
python3 sim/post-layout-whole-block/analysis/hold-setup-margins.py --point ff:-40:1.98 --libs-ref <libs.ref> --out /tmp/margins.json --md /tmp/margins.md
                                                          # the hold / setup table of one point, from the PDK
python3 sim/post-layout-whole-block/make-gate-model.py /tmp/gm --cycles 0   # the gate-level deck
python3 sim/post-layout-whole-block/make-requests.py /tmp/wb --set controls   # needs the gz netlist only
python3 sim/post-layout-whole-block/make-requests.py /tmp/wb-grid --set grid  # 12 coupled requests; needs the PDK's decks
                                                                          # (klt pdk find, or --libs-ref <libs.ref dir>)
python3 sim/tests/test_whole_block_ir.py                 # measured-load and record contracts
```

The historical `ir/run-ir.py /tmp/wb-ir` of #174 wrote `spec.pads-only.json`,
`spec.ring-loads.json`, both `response.*.json.gz` and `summary.json` under the
assumed-load model at the `af2f8dfe` GDS with klt `0.9.x`; those files are
kept byte-stable and the current script's `--stack met1-5 --no-em` run on the
current GDS (`6738c0eb`, klt `0.10.14`) differs by GDS, node counts and the
six-net `power_nets` list, so `summary.json` is no longer reproduced by it.

`klt sim` needs **absolute** `-o`/request paths (relative `-o` makes ngspice
never start; klayout-tools#2892/#2939).

## DR-0017 option (b): provenance, partition, and what is still open (issue #431 Step 2)

Level of any result produced under option (b), worded verbatim wherever it is
reported: **mixed-level (analog transistor / digital gate-level),
connectivity-only extract (no R/C)**. `program.PROVENANCE` carries it; every
`plan.json` records it and the reducer writes it at matrix and point level.
`i_vdd_*`, `i_vss_w2` and `digital_delta_i_a` are `mixed`;
`digital_dynamic_power_w_estimate` is `gate-level`. The reducer's `obligations`
section lists O1-O8; **O5d, O7, O8 are forced UNMET** and `ac3_claimable` is
`false` (#18 AC3 stays UNMET). A reduction with no recorded provenance marks
every point and every row UNMET.

Partition: `make-requests.py` splits the flat `trng_whole.sim.spice.gz` extract
at composed y = 250 um (analog macro above, digital macro below; empty band
240-260 um) and `partition_check()` asserts, before any `plan.json` is written:
25 356 instances = 264 analog transistors + 25 091 digital transistors + the
antenna diode; the flat `.SUBCKT` ports equal `trng_whole.sim.ports.json`
(123); the nets both halves touch are exactly `clk`, `rst_n`, `raw_bit`,
`raw_valid` (+ `vdd`/`vss`). `plan.json` records `flat_whole_netlist_sha256`,
`analog_partition_sha256` and `digital_gate_netlist_sha256` (the routed
gate-level `layout/trng_digital/trng_digital.routed.v`) -- true of every
`plan.json` the generator writes since #431, but **not** of the six committed
ones (`grid-m40C-1.62V`, `grid-27C-1.80V`, `grid-m40C-1.98V`,
`grid-125C-1.98V`, `startup-probe`, `startup-probe-batch`), which predate
those fields and are not regenerated (#507,
`records/20261115a-known-stale-startup-probe-requests.md`). The check is a
transistor-count and net-name correspondence, not an LVS of the gate-level
netlist against the transistor-level digital macro.

**Done: the ngspice realisation of the gate-level digital half (issue #486).**
DR-0017's open choice between event-driven co-simulation and a timed-delay
netlist is settled as a **timed-delay XSPICE netlist** (`make-gate-model.py`:
2321 routed instances -> 1808 `d_genlut` + 456 `d_dff` + 57 declared load-only
no-ops, plus 1 declared polarity inverter), and it is **feasible**: the whole
committed program (75 cycles, 7870 ns) runs at tt / 27 C / 1.8 V in 76.716 s =
**0.00975 s per simulated ns**, against a pass criterion of <= 0.3852 s/sim-ns
stated before the run (**39.5x margin**), with **311 of 311** compared digital
responses equal to the normative model's. Level of that result, worded
exactly: **gate-level digital section only**, driven by testbench sources at
its boundary -- *not* the mixed-level whole block. Record:
`records/20261114-gate-model-realisation.md`; runs
`runs/20261114-gate-model-probe/` and `runs/20261114-gate-model-full/`.
`d_cosim` co-simulation remains the documented fallback.

**Nominal coupled deck (#596).** The 264-transistor analog partition now drives
the archived routed gate model through the sampler's extracted `raw_bit` and
`raw_valid` nodes. The two partitions share one clock, reset and pair of logic
rails. Generate the 100 ns probe or full 7,870 ns request with
`make-requests.py <empty-dir> --set coupled-probe` or `--set coupled-full`.
Each produces one tt / 27 °C / 1.8 V batch unit. The full request records the
sampler at every cycle for replay by `analysis/compare-gate-model.py`.

**Measured: the coupled whole block fits the ceiling (DR-0017 option (b),
2026-11-28).** Both coupled units ran on the batch fleet from a host with the
fleet submit profile. The 100 ns probe (`klt-sim-1d857d429e5a`) took 14.291 s;
the full 7,870 ns program (`klt-sim-7d6f0e6f474f`) took **431.63 s = 0.0548 s
per simulated ns** against the 0.38119 s/ns budget fixed before any
submission (**6.9x margin**): **feasible**. 311 of 311 digital responses equal
the normative replay of the captured sampler input. Level of that result,
worded exactly: **mixed-level (analog transistor / digital gate-level),
connectivity-only extract (no R/C)** -- one nominal point, no characterisation
credit, O5d / O7 / O8 and #18 AC3 unchanged. Finding: the sampler's
`raw_valid` is high one clock after reset and stays high
(`design/sampler_core.spice` `xsv`, `design/README.md`), where the standalone
decks' testbench holds it low in every bus cycle. Once enabled, the digital
section therefore samples in those cycles too. The coupled comparator checks
the strobes against the sampler, not against that schedule; 6 of the 311
responses differ from the standalone run's, for that reason and because the
bits are the sampler's. Record: `records/20261128-coupled-rate.md`; runs
`runs/20261128-coupled-probe/` and `runs/20261128-coupled-full/`.

**Done: the boundary-load model and the per-point Liberty deck (issue #595).**
DR-0017's two remaining per-point choices are made, recorded
(`records/20261121-pvt-deck-and-boundary-load.md`) and executable: the
boundary load is **option 2** (the Liberty input-pin capacitance of the
receiving cells at the mapped deck; option 1 would have moved instances
across the `partition_check()` partition, and extracted net capacitance does
not exist -- the committed extract is connectivity-only), and every one of
the 12 matrix points maps to **one named deck, pinned by sha256**, in
`pvt_deck_map.py` -- nearest deck under a declared |dV|-first rule, with the
delay and power error direction stated per row. Canary finding on the way:
this library is *faster* warm (temperature inversion) *and* faster at high
supply, so both axes err the same way and every row's net direction is
established (`analysis/deck-axis-sensitivity.py`); the worst-served point is
ss / 125 C / 1.98 V (~+52 % delay, deck 165 K cold and 0.22 V low) and the
only strongly optimistic one is tt / -40 C / 1.62 V (~-20 %). `--set grid`
plans carry `gate_model_pvt` per request; `make-gate-model.py --point
PROC:TEMP:VDD` takes its deck from the table and fails closed on any
unmapped point.

**Measured: the slowest-expected grid point runs inside the nominal (issue
#814, 2026-11-28).** The coupled deck of ss / -40 C / 1.62 V -- `--set
grid`'s own deck for that point, `92b9f10a...` -- ran the full 7,870 ns
program on the batch fleet (`klt-sim-4ec1825cfa41`) in **403.9 s = 0.0513 s
per simulated ns**, 0.94x the nominal point's 431.63 s and well inside the
grid's 864 s unit timeout (2.14x). The step count is the same at both points
(about 394,800 rows, set by `tmax` = 20 ps), so the slow corner's cost per
step is the lower one. The 2.0x allowance is therefore kept, not lowered to the
1.25x the two measured points ask for: a unit timeout is a kill-bound, and
ten points are unmeasured. A runtime only -- no functional oracle runs at a
non-nominal point yet, no characterisation credit. Record:
`records/20261128-slow-corner-runtime.md`; run
`runs/20261128-slow-corner-ss-m40C-1.62V/`.

**Measured: the 12-point coupled matrix on the fleet (issue #307, 2026-11-30).**
`--set grid`'s twelve single-process coupled requests ran as twelve batch units
(eleven submitted that day, ss / -40 C / 1.62 V staged from its archived job
`klt-sim-4ec1825cfa41` after its deck, partition and Liberty hashes, PVT and
917 cards were shown identical): every unit completed the 7,870 ns program in
396-482 s, inside the 864 s unit timeout, with no refusal or timeout. **9 of 12
points MET** (75 strobes, 75 bits, 311 compared responses, 0 mismatches, all
917 measurements finite) and **3 UNMET**: tt / -40 C / 1.98 V, ff / -40 C /
1.98 V and ff / 125 C / 1.98 V, where every observed digital output reads
Vdd / 2 -- the `dac_bridge` `out_undef`, i.e. the XSPICE UNKNOWN state -- from a
corner-dependent cycle on, so `t_out_valid_first` has no value and klt marks the
corner `error`. The sampler's own `raw_valid` / `raw_bit` are resolved rails at
all 75 captures at all three: the X is inside the gate model. Local XSPICE
probes in the record show that a `d_genlut` gives X for any X input (AND(0, X)
included) and a `d_dff` latches X when its data is X at an edge, while X on the
clock or the clear does not corrupt it -- so one X on the sampler's pins at a
digital edge would do this, which edge and net is not established. Ring
currents for #308 are in the record per point (W1 5.4-21.5 uA per ring, largest
at tt / 125 C / 1.98 V). Level of all of it, worded exactly: **mixed-level
(analog transistor / digital gate-level), connectivity-only extract (no R/C)**.
O5d / O7 / O8 and #18 AC3 unchanged. Record:
`records/20261130-083727-8fee7093` (bytes in the artifact store,
`sim/post-layout-whole-block/artifacts/20261130-083727-8fee7093.md`).

**Measured again on the bandless raw-pin bridge (issue #823, 2026-11-30).**
Since `83c39e92` every gate model bridges the sampler's `raw_bit` / `raw_valid`
through their own `adc_bridge` with no band (`in_low = in_high = 0.5 Vdd`, a
comparator with no UNKNOWN state); the clock, reset and testbench inputs keep
the banded bridge byte for byte. All twelve coupled requests re-ran as fresh
batch units (no point staged: every deck changed; 413-534 s each, no refusal or
timeout). **The same 9 points MET with the same currents, cell for cell; the
same 3 stay UNMET, for a different reason.** At ff / -40 C / 1.98 V and ff /
125 C / 1.98 V the program now completes with all 917 measurements finite and
`t_out_valid_first` 2.1-2.2 ns after the model's edge; a residual X is first
read on `rdata` at the cycle-37 `RAW_DATA` read (ff / 125 C: bit 8 only, every
control output resolved for all 75 cycles; ff / -40 C: the whole bus from
cycle 37, and `STATUS` bits 3 / 4 / 16 -- the raw FIFO's valid / overflow
flags -- already X at the cycle-2 read). tt / -40 C / 1.98 V still errors:
`rdata` Vdd / 2 on every bit from the cycle-2 `STATUS` read and `out_valid`
from cycle 3, though its three control outputs are now resolved throughout.
The X is on the raw FIFO path at the three 1.98 V points whose digital decks
did not change in delays (tt / -40 C / 1.98 V's is the nominal MET point's
own Liberty deck), so it is a sampler-side timing property, not a deck's;
which flop and edge produce it is not established by a deck that saves no
waveforms -- the instrument is `--set x-probe` on the corrected deck out to
cycle 42, behind the probe's own cycle-7 abort. `matrix.complete` false; O5d /
O7 / O8 and #18 AC3 unchanged. Record: `records/20261130-165141-e71effa5`
(supersedes `20261130-083727-8fee7093` for the three rows; bytes in the
artifact store, `sim/post-layout-whole-block/artifacts/20261130-165141-e71effa5.md`).

**Measured again on comparator bridges at every input (issue #843, 2026-11-30).**
The residual X above is localised and gone. The probe deck's abort at cycle 7
is the 2 ps restart ngspice takes after the breakpoint the probe's `dac_bridge`
on `dn_clk` posts at the clock's X event, which does not converge in the
ring-enable-low window; the probe no longer bridges the clock tree, saves its
census nodes (under `save_mode: netlist` an unsaved `xq_*` node left every
census card without a value) and defaults to 42 cycles. Run so at the three
points on the banded deck it puts the first X in a FLOP at a clock edge --
cycle 3 at tt / -40 C, cycle 2 at ff / -40 C, cycle 38 at ff / 125 C -- with
the sampler's pins and the reset never X; a local all-nets run at tt / -40 C
puts the first X on any net on `bus_addr_1_` at its PWL edge, 230 nets stuck
at X 80 ns later and the flops latching them at edge 2: the band #823 left on
the clock, reset and testbench bridges emits a ~20 ps UNKNOWN at every edge a
solver timepoint falls inside it, and the gate model's `d_genlut` turns that
into nets stuck at X. Since `75bc0756` every `adc_bridge` is one comparator,
`in_low == in_high` at the Liberty deck's own threshold, with no UNKNOWN
state. All twelve coupled requests re-ran as fresh batch units (405-536 s
each, no refusal or timeout, every one `done`). **11 of 12 points MET**,
tt / -40 C / 1.98 V and ff / 125 C / 1.98 V among them for the first time;
**ff / -40 C / 1.98 V stays UNMET** with every measurement resolved and no
UNKNOWN anywhere: its digital half assembles the first raw word six cycles
early (`out_valid` cycles 30-35, the word `0x04011000` against the replay's
`0x00144002`, 9 of 461 checks), which the same point's probe decks do not --
a timing race at the fastest Liberty deck whose mechanism is not established.
The x-probe on the comparator deck, 42 cycles at each of the three points,
reads no UNKNOWN at any of its 57,456 census values and grades `pass` with
its `t_x_*` cards `not_reached`. The nine MET points' ring currents are the
earlier record's cell for cell (W2 moves by at most 0.004 %). `matrix.complete`
false; O5d / O7 / O8 and #18 AC3 unchanged. Record:
`records/20261130-195809-ba5306bb` (supersedes `20261130-165141-e71effa5`
for all twelve rows; bytes in the artifact store,
`sim/post-layout-whole-block/artifacts/20261130-195809-ba5306bb.md`).

**Measured: the mechanism of the one UNMET point (issue #853, 2026-11-30).**
The hold / setup table of the ff / -40 C / 1.98 V gate model
(`analysis/hold-setup-margins.py`, from the model's own delays) is race-free:
66 flop clocks within 6.7 ps, smallest clk->Q 208 ps, 22 321 register pairs
with minimum hold slack 287 ps and none negative, every `raw_bit` -> `raw_sr[i]`
path clearing its capture clock by >= 144 ps; the standalone gate-model deck
at this point reproduces the normative model's word exactly. The new
`--set fifo-probe` read the grid deck's raw FIFO at every edge on the fleet
(five units; the untouched grid deck re-ran to the record's own result) and
found **a lost `d_genlut` transition in the timed-delay realisation**: at 3
of 75 edges the `a21oi` of `raw_count[1]`'s carry, whose two inputs move 10.8
ps apart, emits its response to the first input and never to the second, so
the counter steps back by one (2 -> 1 at cycle 7) and the bits land in the
wrong `raw_sr` positions; the leaf clock never rings twice; which edges fail
depends on the solver's timepoints, which is why the #843 probe decks
assembled the word exactly and every probe perturbation here (10, 46, 457,
28 bridges) moved the failure. It needs the analog partition: the isolated
cells, an isolated slice of the counter and the standalone deck handle every
such pair correctly. **Decision: no layout / synthesis change, no threshold
relaxed; the point stays UNMET with this recorded reason until the gate
model's realisation changes (#862; the engine defect is klayout-tools#8340).**
Record: `records/20261130-223000-697d5750` (bytes in the artifact store,
`sim/post-layout-whole-block/artifacts/20261130-223000-697d5750.md`).

**Measured: the realisation changed, and the matrix is 12 of 12 (issue #862,
2026-12-01).** The ngspice-47 source gives the mechanism (DR-0022 §Context):
`EVTqueue_output` marks a primitive's pending output event `removed` when a
later-posted event of the same output is scheduled before it -- only
possible when the pending transition is the **slower** one, i.e. an
asymmetric rise/fall pair -- and a rejected analog step's
`EVTbackup_output_queue` resets the queue's `current` onto that removed event
without testing the flag, so it fires with nothing left to correct it. The
emitter (`gate_model_lib.build_gate_model`) now writes **one delay per
primitive**, the Liberty pair's maximum in both directions (`ONE_DELAY_RULE`):
a primitive's own events are then always posted in order and nothing is ever
removed. `sim/tests/test_gate_model.py` was red first and carries a
real-engine reproducer (two flops 10.8 ps apart into the record's gate, a
sine-driven diode RC forcing the rejected step: 300 / 120 ps lost, 300 / 300
kept, with quiet, reversed and premise controls). On the fleet: the
`fifo-probe` `wave` unit at ff / -40 C / 1.98 V reads `raw_count` never off
the model, pushed at cycle 36, **0 of 75 cycles with a gate of the cone
contradicting its inputs** (3 before), and the word equal to the deck's own
replay; the twelve-point re-run is **12 of 12 MET**, 311 of 311 responses at
every point, the eleven earlier MET points' ring-rail currents within
0.006 % and `vdd` W2 within 0.029 %. The modelled minimum register-to-register
hold slack rises at every point (ff / -40 C / 1.98 V: 287 -> 362 ps;
the three "by lot" sampler captures there -> none). The cost: the faster
direction of each asymmetric pair waits for the slower one, at most
326.4 ps at the fault's deck. `matrix.complete` true; O5d / O7 / O8 and
#18 AC3 unchanged. Record: `records/20261201-034131-ca14b027` (supersedes
`20261130-195809-ba5306bb` for all twelve rows; bytes in the artifact store,
`sim/post-layout-whole-block/artifacts/20261201-034131-ca14b027.md`).

**Open**

* The 12-point matrix (#307): **complete, 12 of 12 MET** on one delay per
  primitive (`records/20261201-034131-ca14b027`, DR-0022, #862), after
  `records/20261130-195809-ba5306bb` and `records/20261130-223000-697d5750`
  established the lost `d_genlut` transition in the asymmetric realisation
  (mechanism #853, engine klayout-tools#8340 -- still open upstream, with
  the reproducer this repo now carries). The archived nominal model
  (`runs/20261114-gate-model-full/`, the measured artifact of the 2026-11-14
  and 2026-11-28 records) keeps its asymmetric pair byte-stable as recorded;
  `--set controls` / `coupled-*` still reference it. O5d / O7 / O8 and
  #18 AC3 are unchanged by any of this.

* Full-block 100 ns rate probe on the re-pinned **flat** netlist (`965f1e6c...`): one batch job was
  interrupted by spot reclamation at 3279 s, no verdict (the retry below settled it). See
  `records/20261106-rate-probe-repinned-netlist.md`.
* Retry of that probe (issue #449): timed out at 3480 s on the same re-pinned netlist, 0 of 9
  measurements; infeasible verdict confirmed. That verdict is the flat deck's and stands; DR-0017
  option (b) replaced the flat route, and its coupled deck is measured above. See
  `records/20261106b-rate-probe-repinned-timeout.md`.
* **Done (issue #812, residual of #486)**: independent cross-check of the
  ngspice timed-delay gate model (`runs/20261114-gate-model-full/`) against
  Icarus 13.0 + `tt_025C_1v80` SDF on the full 75-cycle `program.build_program(75)`
  stimulus at 100 ns (`analysis/cross-check-icarus-sdf.py`, reusing
  `fv-sdf-cosim.py`'s SDF setup): **311 of 311** gate-model vs Icarus + SDF
  responses match word for word (11/11 compared 32-bit words, 300/300 per-cycle
  scalars, first `out_valid` at cycle 36 in all three of gate model, Icarus +
  SDF, and `program.model_replay()`, 0 disagreements; setup/hold checks not
  simulated because Icarus 13.0 drops SDF `TIMINGCHECK`). Record:
  `records/20261128-icarus-sdf-gate-model-cross-check.md`.
