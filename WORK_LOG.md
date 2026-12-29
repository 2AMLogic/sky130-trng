# Work Log

Chronological record of recently merged pull requests and closed issues.

## Archives

- [2026-10](work_log/WORK_LOG_2026-10.md)
- [2026-09](work_log/WORK_LOG_2026-09.md)

## Entries

### 2026-12-28

- **PR #1016**: Place estimated per-instance digital loads in the whole-block static IR and solve the full stack (Part of #308)
- **PR #1015**: Measure whole-block active power over full Ts = 20 µs periods on the batch fleet (#308)
- **PR #1014**: Upload the checked tier report from its render directory
- **PR #1013**: Remove the fixed-string milestone dispatch test
- **PR #1007**: sim(whole-block): characterize measured supply loads and static IR/EM (#308)
- **Issue #906** (closed): Fleet roll-up under-grades the tracked attest rows: envelope-internal repo-relative paths do not resolve from the reader's cwd
- **Issue #308** (closed): Whole-block static IR and digital dynamic power: replace assumed loads with measured per-supply currents (follow-up of #174)
- **Issue #1011** (closed): Upload the checked tier report from its render directory
- **Issue #1012** (closed): Remove the fixed-string milestone dispatch test

### 2026-12-27

- **PR #1010**: refactor(layout): share klt_env and pdk_root in the digital LVS producer and whole-block verifier
- **PR #772**: fix(sim): print the observed RTL-cosim outcome, not a fixed equivalence claim
- **Issue #1006** (closed): Use the shared PDK environment and root lookup in layout verification
- **Issue #767** (closed): Remove the unconditional equivalence claim from RTL-cosim reports
- **PR #1004**: fix(digital): keep a health flag raised on the edge of an ALARM clear (#1003)
- **PR #1005**: fix(digital): no conditioned stream transfer on the edge that trips a health test
- **Issue #1003** (closed): ALARM write-1-to-clear on the edge that trips a health test erases that failure
- **Issue #1002** (closed): Conditioned stream: a waiting word transfers on the edge that trips a health test (DR-0004 §2.5 accepts it; change it)

### 2026-12-26

- **PR #999**: refactor(sim): share the probe runners' saved-report decision
- **PR #997**: sim: record the 2026-12-26 fleet jitter campaign (issue #600)
- **Issue #998** (closed): Share the local probe runners’ saved-report policy
- **Issue #600** (closed): Raw rate row (> 1 Mbps): evidence study of sample-before-combine and higher-jitter ring options against the rate, power and area rows
- **Issue #307** (closed): Run and record the 12-point coupled whole-block PVT matrix on the klt batch fleet

### 2026-12-25

- **PR #996**: fix(digital): qualify the stream pop by the port seen before the edge (#909, two-word FIFO)
- **PR #995**: docs(layout): drop ro_array_core's stale rebuild-failure banner
- **Issue #909** (closed): Always-ready streaming receiver loses words when the selected FIFO starts empty
- **Issue #749** (closed): ro_array_core recipe no longer rebuilds: 0.8.0 leaf regens moved the taps its declared ports name (compose-cell --check red)
- **PR #993**: sim: fleet jitter campaign reducer and failed-attempt note (part of #600)
- **Issue #771** (closed): 7.digital SDF evidence re-mint is blocked: empty-artifact staging and the post-#347 citation scheme
- **PR #878**: fix(gate-model): emit one delay per primitive so a gate cannot lose a transition under the coupled solver
- **PR #620**: feat(sim): raw-rate row options evidence -- sample-before-combine and 3-inversion ring study
- **Issue #862** (closed): Re-realise the gate model so a d_genlut cannot lose a transition under the coupled solver (follow-up of #853)

### 2026-12-24

- **PR #990**: feat(layout): fold sampler_core's sampler bank into two rows (F1), issue #609
- **Issue #609** (closed): Fold sampler_core's sampler bank into two rows of three (F1) and re-verify the cell
- **PR #987**: docs(signoff): quote the two-word 3.digital DRC coverage from its own envelope
- **PR #986**: fix(sim): stamp whole-block plans with the netlist's producing GDS
- **PR #983**: feat(signoff): run ERC and VNB-free signoff LVS on the two-word macro
- **Issue #985** (closed): signoff/README.md: the two-word 3.digital row discloses the four-word macro's DRC coverage
- **Issue #982** (closed): make-requests.py stamps the current GDS hash beside a netlist derived from a different GDS
- **Issue #979** (closed): Digital signoff: re-run ERC on the two-word macro and resolve the 4.digital VNB LVS finding
- **PR #981**: fix(sim): report a moved GDS in the whole-block netlist --check
- **Issue #976** (closed): make-netlist.py --check fails under its recorded producing klt build (anonymous-net numbering)
- **PR #978**: feat: route and verify the two-word digital macro, gate and SDF replay
- **Issue #702** (closed): Route and electrically verify the production depth-2 digital macro, including functional and SDF replay
- **PR #975**: fix: share one SPICE + fold and keep tokens after comments
- **PR #974**: docs(ci): move ci.yml per-suite header into test docstrings
- **PR #972**: refactor(layout): move PDK-free verdict logic into verify_whole_lib
- **Issue #470** (closed): Move the remaining SPICE continuation folders onto join_continuations and fix its comment-line token loss
- **Issue #969** (closed): Move ci.yml's 506-line per-suite comment header into test docstrings, keeping a short policy header
- **Issue #495** (closed): Continue the #173 seam: move ~500 lines of PDK-free verdict logic out of verify-whole.py into verify_whole_lib.py
- **Issue #366** (closed): Regenerate layout cells under klayout-tools 0.8.0 and move the layout pin
- **Issue #381** (closed): verify-whole: adapt the whole-block harness to klayout-tools 0.8.0 VNB handling
- **Issue #371** (closed): Regenerate composite layout cells, trng_digital/trng_whole and pex libraries under klayout-tools 0.8.0
- **PR #967**: docs(signoff): re-cite 7.analog on the 0.8.0 sampler_core PEX run
- **Issue #952** (closed): signoff: reconcile README citation prose with the 0.8.0 manifest pins, and re-cite 7.analog against the 0.8.0 sampler_core PEX

### 2026-12-23

- **PR #963**: Bump Repo Skills 0.29.20 -> 0.29.29

### 2026-12-22

- **PR #950**: refactor(signoff): rely on milestone producer for strict item-7 checks
- **PR #903**: feat(signoff): make routine item-7 freshness drift advisory between milestones
- **Issue #939** (closed): Run the strict item-7 milestone checks once in the record producer

### 2026-12-21

- **PR #961**: docs: refresh the roadmap to 2026-12-21
- **PR #960**: feat(sim): record the non-nominal PVT transistor raw-bit cross-check
- **PR #924**: fix: require all three netlist digests to agree in Vth-drift replay
- **Issue #289** (closed): Extend seeded transistor raw-bit model cross-checks beyond nominal PVT
- **Issue #692** (closed): corner-run repo_state() reports dirty: false when git status cannot run, and mint_record has no working-tree disclosure
- **Issue #360** (closed): T1 item 1 (Design sources, analog partition): attest schematic-to-netlist freshness with klt signoff --attest 1 where xschem runs
- **Issue #865** (closed): sim: x_snap_valid reads logic LOW at ff/+125C/1.98V extracted in Ts=20us sampler_core run (root cause)
- **Issue #857** (closed): Resolve scoped netlist paths in synthesize-and-verify.py with the host klt
- **Issue #796** (closed): Remove the Vth-drift replay fallback that masks a mismatched response digest

### 2026-12-20

- **Issue #596** (closed): Whole-block PVT (DR-0017 option b): build the coupled analog + gate-model deck and measure one fleet run to size the 12-point matrix

### 2026-12-19

- **PR #959**: feat: measure the G+X sampler core on its own extracted layout
- **Issue #773** (closed): Infra: host defaults.json (208 KB) breaks loom_resolve_config's jq merge with E2BIG

### 2026-12-17

- **PR #956**: Bump Repo Skills 0.27.8 -> 0.29.20

### 2026-12-16

- **PR #955**: fix: pin both FV harnesses to klt 0.8.0 via the shared readers
- **Issue #502** (closed): Migrate both FV harnesses to shared klt readers and pin the simulator to 0.8.0

### 2026-12-12

- **Issue #372** (closed): Move the layout klt pin (pdk-nightly.yml, pdk.json, REPRODUCE.md) to klayout-tools 0.8.0

### 2026-12-11

- **PR #953**: docs(signoff): reconcile analog citation status and provenance

### 2026-12-10

- **PR #951**: fix(layout): complete klayout-tools 0.8.0 layout regeneration and nightly pin move
- **PR #941**: chore(loom): drop the repo-owned generate-agents-md.sh fork
- **Issue #383** (closed): pdk-nightly is red
- **Issue #927** (closed): Drop the repo-owned generate-agents-md.sh generator: resync now delivers .loom/AGENTS.md in a format the fork cannot reproduce

### 2026-12-08

- **PR #931**: ci: update the nightly grader reference and simplify the characterization gate
- **Issue #679** (closed): Two more stale klt-pin/verb-availability prose claims survive #674 (pdk-nightly.yml comment, signoff/README.md attest note)
- **Issue #929** (closed): Drop the duplicate scratch render from the characterization CI gate

### 2026-12-07

- **PR #948**: feat(loom): Guide docs-PR hook re-pins signoff item 10
- **PR #943**: sim: trace the hot extracted raw_valid LOW to a PEX port rename and grade snap_valid on the rail
- **PR #940**: refactor(sim): mint_record owns the JSON provenance keys; the 23 call sites drop their hand-assembled tails
- **PR #945**: fix(layout,sim): rebuild sampler_core PEX output aliases from lvs.json, refuse stale tables, re-read affected records
- **PR #937**: docs(signoff): drop the grader-pin value from the layout/ and friction-ledger cross-references
- **PR #944**: fix(sim): sizing study reads its job ids via fleet_job_ids
- **PR #925**: docs: add sim evidence rule to omit instance IDs and client paths
- **PR #933**: refactor(sim): consolidate the fleet job-id readers
- **PR #926**: feat(sim): sampler-core sizing study, finalists measured at ff/1.98 V
- **PR #932**: refactor(test): consolidate the sim-side library-seam probes into design/_test_check.py
- **Issue #947** (closed): Add .loom/docs-post-stage.sh so a Guide docs PR that edits README.md re-pins signoff item 10 instead of landing red
- **Issue #935** (closed): Let mint_record own the JSON provenance keys (as mint_behavioral_record does) and drop the 22 hand-assembled metadata tails -- 4 reducers already omit repo_sha from the JSON
- **Issue #946** (closed): CI flake: workflow runs end startup_failure with zero jobs (CI + PDK nightly, head 003e74b)
- **Issue #942** (closed): layout: sampler_core PEX descriptor misnames four sampler output ports (pex.json aliases stale against lvs.json since the #181 regeneration)
- **Issue #936** (closed): Drop the grader-pin value from cross-references outside ci.yml and signoff/README.md: three layout/ prose copies still say 0.6.0 against the 0.8.0 ci.yml installs
- **Issue #938** (closed): Fix main CI failure from sampler sizing-study job ID readers
- **Issue #708** (closed): Committed sim evidence records carry AWS instance/AMI identifiers; two EE-key ratification passes paused on an unnamed 'disclosure issue' in simulation metadata
- **Issue #930** (closed): Consolidate the fleet job-id readers: write_corner_bundle labels a 9-shard fleet run "local (single-unit reference run)", so 6 of its 7 callers discard its return and re-derive
- **Issue #928** (closed): Consolidate the sim-side library-seam probes onto design/_test_check.py: five hand-rolled import collectors and three by-path needle lists that disagree on the same re-fork
- **Issue #899** (closed): Remove the npm alias for the retired worktree return helper

### 2026-12-06

- **PR #628**: sim: measured sampler_core active-power budget at Ts=20us; DR-0021 corrected to measured values
- **PR #923**: chore: remove the dangling worktree:return npm script
- **Issue #604** (closed): Design iteration: sampler_core analog active power exceeds the 500 uW target at ff/high-Vdd corners (pre-layout already; post-layout adds +6-13%)
- **Issue #719** (closed): attest-main: an uncaught git error leaves the SHA 'pending' forever instead of 'failure'
- **Issue #718** (closed): Migrate the 6 open PRs that still carry item-9 attestation diffs (post-DR-0021)
- **Issue #697** (closed): Committed signoff attestation artifacts serialize every concurrent sim/ PR into a merge-conflict treadmill

### 2026-12-05

- **PR #919**: docs: correct FIFO depth to 2 in digital-section campaign docstring
- **PR #711**: feat(digital): two-word FIFOs with RTL and mapped-netlist equivalence evidence
- **PR #918**: docs(signoff): drop the stale re-mint date from the item-10 note
- **PR #524**: docs(signoff): pin the t1-report regeneration command to klayout-tools 0.8.0
- **PR #917**: refactor(sim): pass lag-count synthesis parameters through klt synthesize
- **Issue #854** (closed): Residual depth-4 artifacts after the two-word FIFO change: RTL reset-loop bound, a stale harness docstring, and the klt-version gap in the synthesis harness
- **Issue #714** (closed): Follow-up from #711: fix 'single-word-FIFO' wording in retired 7.digital notes and consider reset-loop bound cleanup
- **Issue #701** (closed): Adopt two-word raw and conditioned FIFOs in DR-0004 and prove the production RTL and mapped netlists
- **Issue #636** (closed): signoff/README.md CI paragraph: orphaned close-paren and a re-mint date that is not when the committed bytes were minted
- **Issue #514** (closed): signoff/README.md's t1-report regeneration command carries no klt version pin, so a host klt silently renders a wrong build block
- **Issue #916** (closed): Retire the regex-specialised RTL copies in synthesize-lagcount-prototype.py (klt 0.8.0 has a parameters override)

### 2026-12-04

- **PR #915**: Install Repo Skills 0.27.8
- **PR #914**: fix(sim): look up the Liberty deck map exactly in pvt_deck_map
- **Issue #913** (closed): Remove PVT lookup rounding that aliases off-grid probes to a mapped request name

### 2026-12-03

- **PR #895**: fix(signoff): publish verifiable SDF evidence for the digital tier grade
- **PR #907**: feat(signoff): generate the item-9 aggregate instead of committing it
- **PR #905**: refactor(sim): pin each mapped Liberty deck sha256 once in pvt_deck_map
- **PR #901**: feat(signoff): render item-9 evidence into an effective manifest
- **PR #897**: feat: gate the item-7 signoff record behind strict milestone checks
- **Issue #900** (closed): Stop committing the item-9 signoff aggregate; compute it instead of a bot push to main
- **Issue #904** (closed): Store and verify each mapped Liberty deck pin once per verification pass
- **PR #810**: docs: record generate-agents-md.sh pin as permanent, repo-owned
- **PR #763**: docs: drop rotted no-tagged-release claim about pinned klt commit
- **Issue #808** (closed): Loom pin for generate-agents-md.sh now describes an unreachable exit condition (retired upstream)
- **Issue #762** (closed): pdk-nightly.yml's klt install comment still claims no tagged release contains commit 5edb557f91d0 — four releases now do

### 2026-12-02

- **PR #892**: fix: check whole-block netlist freshness against the committed archive
- **PR #896**: refactor(sim): extract cross_check_lib and defer sibling-CLI loads
- **PR #893**: refactor(sim): share parse_point from pvt_deck_map across CLIs
- **Issue #780** (closed): Remove the local netlist override that masks stale whole-block archives in --check
- **Issue #894** (closed): Split ~430 lines of pure extraction and comparison logic out of cross-check-icarus-sdf.py into cross_check_lib.py and defer its eager sibling-CLI loads
- **Issue #891** (closed): Consolidate three parse_point copies into pvt_deck_map.py (closing unmapped-point drift in hold-setup-margins.py)
- **PR #888**: refactor(sim): trim unread re-exports from four campaign CLIs
- **Issue #884** (closed): Trim identity-only library re-exports in four campaign CLIs (operating-point, array-sizing, behavioral_raw_bit, raw-bit-battery)

### 2026-12-01

- **PR #886**: chore: prune two retired command paths from install-metadata manifest
- **PR #885**: refactor(layout): import verify_whole_lib's continuation folder from _pex_rewrite
- **PR #883**: docs(sim): correct ROUTED_V comment in make-gate-model.py and regenerate T1 item-9 attestation
- **PR #880**: refactor(sim): trim make-gate-model.py's gate_model_lib re-exports to the names callers read
- **PR #877**: test(sim): pin a dual-output capture flop's FIFO register attribution
- **PR #876**: docs(ci): replace the 0.6.0 byte-identical tiers-doc claim with the measured 0.8.0 divergence
- **PR #872**: fix(sim): keep edge-time cards out of the FIFO census and time QN launches and worst-case sampler setup
- **PR #868**: chore: resync installed Loom surfaces to 0.20.62, adding the docs-only fast-path siblings
- **Issue #882** (closed): make-gate-model.py's ROUTED_V comment still claims a load_module re-export no caller reads
- **Issue #881** (closed): Remove verify_whole_lib.join_continuations: fork of _pex_rewrite.join_continuations (#638 consolidation missed it)
- **Issue #879** (closed): Trim make-gate-model.py's gate_model_lib re-export surface: 23 of 38 names reach no load_module caller, and the comment says they are for those callers
- **Issue #875** (closed): ci.yml:326-328 still describes the 0.6.0 wheel's bundled tiers doc in the present tense; the job installs 0.8.0
- **Issue #874** (closed): Pin the dual-output flop's capture-side FIFO register attribution in test_hold_setup_margins.py
- **Issue #869** (closed): install-metadata.json manifest still over-claims two retired command-surface paths after the 0.20.62 resync
- **Issue #866** (closed): Fix minor edge-case bugs in analysis/fifo-probe.py and analysis/hold-setup-margins.py
- **Issue #860** (closed): Installed Loom surfaces missing judge-docs-only-fast-path.md and champion-docs-only-fast-path.md, so the docs-only fast path is unreachable
- **PR #870**: docs(friction-ledger): mark 36 rows closed upstream and place their fixes against the pins
- **PR #863**: analysis: establish the ff/-40C/1.98V mechanism -- a lost d_genlut transition in the gate model's realisation, the design race-free
- **PR #861**: refactor(sim): move raw-bit record and Ts20us stream loaders into sim/bin/raw_bit_volume.py
- **Issue #864** (closed): friction-ledger: 37 of 38 rows marked "open" are closed upstream, hiding retirable workarounds
- **Issue #855** (closed): Move raw-bit record and Ts20us stream loaders into sim/bin/raw_bit_volume.py to retire three cross-campaign load_module calls
- **Issue #853** (closed): ff / -40 C / 1.98 V stays UNMET on the comparator deck: the first raw word is assembled six cycles early -- a timing race at the fastest Liberty deck, mechanism not established

### 2026-11-30

- **PR #858**: fix: resolve scoped netlist_path envelopes in the synthesis harness
- **PR #856**: fix: make every adc_bridge a comparator, fix the x probe, and record the twelve-point re-run (11 of 12 MET)
- **PR #851**: refactor(sim): extract shared RO-array sizing, operating-point and combining math into sim/bin/ro_array_math.py
- **PR #850**: refactor: consolidate the standalone test harness onto Checker.raises and a shared library-seam check
- **Issue #852** (closed): Decide the fourth 48-edge xo-frequency copy in ro-array-supply-perturbation/ripple.py: share or document as deliberate
- **Issue #849** (closed): Extract shared RO-array sizing, operating-point and combining library from three campaign CLIs
- **Issue #845** (closed): Finish the design/_test_check.py consolidation: retire regrown _check/_raises forks and triplicated *_lib.py seam checks
- **Issue #843** (closed): Coupled whole-block deck: a residual UNKNOWN on the raw FIFO path keeps tt/-40C, ff/-40C and ff/125C at 1.98 V UNMET after the bandless raw-pin bridge -- fix the x-probe abort and localise it
- **PR #844**: fix: bridge the sampler's raw pins with no adc_bridge band and record the twelve-point re-run
- **Issue #823** (closed): Coupled whole-block deck: the digital gate model latches X at tt/-40C/1.98V, ff/-40C/1.98V and ff/125C/1.98V -- localise the first X edge, fix the deck, re-run the three points
- **PR #841**: fix(first-x): keep the xp_ prefix on first-UNKNOWN net names (name[2:-1] of v(xp_<net>))
- **PR #840**: refactor: split pure PEX-library logic out of pex-netlist.py into pex_netlist_lib.py
- **PR #838**: test(first-x): extract the census reduction into census_from_measurements and pin it
- **Issue #837** (closed): first-x.py: first_unknown net names drop one character (name[3:-1] of v(xp_<net>))
- **Issue #836** (closed): test(post-layout-whole-block): pin analysis/first-x.py's census reduction with a minimal case
- **Issue #834** (closed): Split ~245 lines of pure PEX-library logic out of pex-netlist.py into pex_netlist_lib.py and deduplicate _import_with_refused
- **PR #835**: feat(post-layout-whole-block): add --set x-probe and localise the gate model's UNKNOWN to dn_raw_bit
- **PR #833**: refactor: split pure reference-rewrite logic out of compose-cell.py
- **PR #832**: test(sim): consolidate six per-reducer ReplayTolerance suites into one test_replay_equal.py with a repo-wide no-fork guard
- **PR #829**: ci: run the unwired block-level cross-check suite and widen the suite-coverage guard to sim/post-layout-whole-block
- **PR #827**: refactor(sim): consolidate the whole-block raw_bit schedule, word decoder and 3-way check into program.py
- **PR #824**: sim: run and record the 12-point coupled whole-block PVT matrix on the fleet (9 of 12 MET)
- **Issue #831** (closed): Split ~310 lines of PDK-free reference-rewrite and block-resolution logic out of compose-cell.py into compose_cell_lib.py
- **Issue #830** (closed): Consolidate six duplicated ReplayTolerance test suites into one dedicated replay_equal test + no-fork guard
- **Issue #828** (closed): CI never runs sim/post-layout-whole-block/test_cross_check_icarus_sdf.py, and the #717 coverage guard cannot see it
- **Issue #826** (closed): Consolidate duplicated stimulus-vector building, word decoding, and 3-way comparison in post-layout-whole-block (#812 follow-up to #804)

### 2026-11-29

- **PR #807**: chore: resync installed Loom surfaces

### 2026-11-28

- **PR #820**: feat: measure the slow-corner coupled runtime, keep the grid margin
- **PR #819**: refactor: split pure estimate logic out of physical_estimates.py
- **Issue #818** (closed): Split ~530 lines of klayout-free estimate logic out of physical_estimates.py into physical_estimates_lib.py
- **PR #817**: feat(sim): emit the coupled grid per matrix point and reduce sampler strobes
- **PR #816**: feat(sim): cross-check ngspice gate model against Icarus + SDF at tt_025C_1v80
- **Issue #815** (closed): Generate per-point coupled grid decks and reduce captured sampler strobes
- **Issue #814** (closed): Grid unit timeout uses a 2.0x declared margin where 2.69x fits: measure or widen before submitting the 12-point matrix
- **PR #813**: feat(sim): measure the coupled whole block, size the grid timeouts
- **Issue #812** (closed): Cross-check one gate-model digital response against the Icarus + SDF timed run at tt_025C_1v80 (residual of #486)
- **PR #811**: docs: record permanent, repo-owned pin in generate-agents-md.sh header
- **Issue #809** (closed): generate-agents-md.sh header still says its pin ends when upstream lands a fix
- **Issue #806** (closed): Dedupe MCV estimator: wakeup.py mcv() duplicates bitstream_stats.mcv_estimate
- **PR #805**: refactor(sim): consolidate whole-block measurement builders and oracle checks into program.py
- **Issue #804** (closed): Consolidate whole-block measurement builders and oracle checks into program.py
- **PR #802**: fix(sim): name the shared raw-bit model library in minted tools.model
- **Issue #800** (closed): behavioral_replay.py mints tools.model naming a file it no longer imports
- **Issue #431** (closed): DR-0017 follow-up: analog-chain-only feasibility probe, then gate-level co-simulation generator and reducer for the whole-block PVT matrix

### 2026-11-27

- **PR #803**: fix(sim): attribute minted stats and MCV prose to raw_bit_model and bitstream_stats
- **Issue #801** (closed): Correct stats and MCV attribution in behavioral record prose and campaign README
- **Issue #799** (closed): create-pr.sh exits 126 when a Loom config tier exceeds the 128 KiB per-argument limit (jq: Argument list too long)
- **PR #798**: refactor(sim): extract the behavioral raw-bit model into a shared sim/bin library
- **Issue #797** (closed): Extract shared behavioral raw-bit model and calibration library from behavioral_raw_bit.py

### 2026-11-26

- **PR #795**: refactor(sim): extract a shared bitstream statistics library
- **Issue #794** (closed): Extract shared SP 800-22/90B bitstream stats library from raw-bit-battery.py and raw-bit-entropy.py
- **PR #793**: refactor(sim): share whole-block bus read measurements
- **Issue #792** (closed): Share the bus-read measurement loop between whole-block deck generators
- **PR #791**: refactor(sim): share the verified raw-bit volume reader
- **Issue #790** (closed): Extract the verified volume-stream reader from the raw-bit battery CLI
- **PR #789**: test: discover layout/bin scripts in the no-fork guards
- **PR #788**: refactor(sim): run wake_stream and wake_ring_bits through one shared four-ring phase core
- **Issue #787** (closed): Strip pre-DR-0021 item-9 diffs from the 5 open PRs that carry them
- **Issue #785** (closed): Share the four-ring phase update between the wake-up margin study and noisy cross-check
- **Issue #784** (closed): Extend the #535/#613 no-fork guards to the *_lib.py sibling libraries in layout/bin
- **PR #783**: refactor: split PDK-free composition logic out of compose-whole.py into compose_whole_lib.py
- **PR #782**: refactor(sim): split the Verilog/Liberty/NLDM frontend into gate_model_lib.py
- **PR #781**: test: dispose whole-block reducer temp dirs via addCleanup
- **Issue #779** (closed): Clean up temporary reports after whole-block reducer tests
- **PR #778**: fix: allocate synthesis fallback workdir only when --keep is omitted
- **Issue #777** (closed): Avoid allocating an unused synthesis scratch directory when --keep is supplied
- **Issue #776** (closed): Split ~580 lines of stdlib-only Verilog/Liberty/NLDM parsing out of make-gate-model.py into gate_model_lib.py
- **Issue #775** (closed): Split ~980 lines of PDK-free composition logic out of compose-whole.py into compose_whole_lib.py
- **PR #774**: docs: write the 2026-10-15 #262 aging ruling into ROADMAP and sim docs
- **PR #770**: refactor: share one serial pair evaluation between both battery rows
- **Issue #769** (closed): Write the 2026-10-15 aging ruling (#262) into ROADMAP and the sim README
- **PR #768**: fix(sim): report observed synthesis outcomes, not a fixed equivalence claim
- **Issue #766** (closed): Remove the unconditional equivalence claim from synthesis reports
- **Issue #765** (closed): Compute both serial-test p-values once per battery segment
- **Issue #262** (closed): Operator decision request: end-of-life Vth-drift sensitivity vs DR-0003 Q margin and DR-0004 health cutoffs (from #254)

### 2026-11-24

- **PR #756**: docs(layout): align sampler_core README latest-increment stats with committed evidence
- **Issue #755** (closed): layout/sampler_core/README.md's latest-increment paragraph quotes 8399 polygons and the 0.3.0 klt pin; committed GDS measures 8408 on 0.6.0+g5edb557f91d0
- **PR #753**: docs(layout): align xor2 and ro_array_core README stats with committed evidence
- **PR #750**: docs(layout): pin ro_array_core and PoC compose evidence to the leaf regens it predates
- **PR #747**: docs(erc): state the per-entry id in the prune table coverage rows
- **PR #744**: docs(erc): attribute antenna_verdict to the gate records in the prune table
- **PR #742**: layout: regenerate xor2 y-escape-scan JSON and refresh README windows
- **PR #741**: docs(erc): correct the committed-prune record's account of the discarded gates[] data
- **PR #737**: layout: prune the inert antenna arrays from trng_digital erc.json (-98.6%)
- **PR #736**: refactor: consolidate the three merged() copies into layout/bin/_geom_common.py
- **PR #734**: chore(sim): untrack regenerated 15 MB netlist.cir decks under runs/ and widen the corners ignore glob
- **PR #733**: refactor: deduplicate stream-battery reduction, detail tables, and hex codec forks
- **PR #730**: docs: name ratification as item 6's sole gate in mismatch README and ROADMAP
- **PR #727**: docs: mark klayout-tools#5490 closed in the friction ledger
- **PR #725**: refactor: drop dead pre-#435 body-rename workaround from whole-block request assembly
- **Issue #751** (closed): Stale extent/klt-pin prose in layout/xor2/README.md and layout/ro_array_core/README.md survives the 0.8.0 leaf regens
- **Issue #746** (closed): layout/trng_digital/ERC.md: the prune table's coverage rows present an incomplete object as the whole discarded entry (id omitted)
- **Issue #745** (closed): Committed PoC compose responses still carry xor2's pre-93d026cc block bbox (17.585 µm, now 17.710 µm)
- **Issue #743** (closed): layout/trng_digital/ERC.md: the prune record attributes the per-gate antenna_verdict field to the level records
- **Issue #739** (closed): layout/trng_digital/ERC.md: the committed-prune record says gates[] areas are null, but the native report carries 5,624 real gate areas
- **Issue #735** (closed): xor2-y-escape-scan.json is stale against the regenerated xor2.gds (93d026cc missed it)
- **Issue #738** (closed): One netlist.cir under sim/post-layout-whole-block/runs/ is now tracked-but-ignored by the widened #491 glob
- **Issue #732** (closed): Consolidate duplicated stream-battery reduction, detail tables, and hex-codec forks across raw-bit-battery, conditioned-output, and behavioral_raw_bit
- **Issue #729** (closed): docs: align remaining item-6 row-coverage prose in local-mismatch README and ROADMAP
- **Issue #724** (closed): Remove dead pre-#435 body-rename workaround and duplicate scrub helpers in sim/post-layout-whole-block/
- **Issue #713** (closed): friction-ledger: klayout-tools#5490 row says "open" but the issue closed 2026-11-22
- **Issue #494** (closed): Stop committing 11 MB of all-null antenna skeleton in layout/trng_digital/erc.json
- **Issue #491** (closed): Remove the two byte-identical 15 MB netlist.cir copies under sim/post-layout-whole-block/runs/
- **Issue #490** (closed): Consolidate the three copies of merged(): the cross-directory carve-out rationale is measurably false
- **PR #728**: docs(signoff): state ratification as item 6's sole gate; row is covered
- **PR #723**: refactor: share sim/bin duplicate_measurement_names in whole-block
- **PR #722**: ci: run unwired sim/tests suites and guard suite coverage
- **PR #721**: test(sim): keep RunStudySh self-test run dirs out of the checkout
- **PR #644**: fix(sim): score whole-block corners through the shared gate-model comparator
- **Issue #726** (closed): signoff: item 6 comments say klayout-tools#5490 withholds row coverage; the committed report shows the row covered
- **Issue #717** (closed): Two sim/tests/ suites are never run by CI (test_yield_reports.py, test_corner_run_repo_state.py)
- **Issue #698** (closed): RunStudySh self-test writes a fake run directory into the tracked, append-only sim/*/runs/ evidence trees
- **Issue #690** (closed): signoff of #670/#642: two copies of duplicate_measurement_names() once PR #644 and #673 both land
- **Issue #642** (closed): Consolidate parallel whole-block digital-oracle comparator out of reduce-whole-block.py onto compare-gate-model.py
- **PR #614**: feat(sim,signoff): reduce local-mismatch Monte Carlo into klt yield reports for T1 item 6
- **Issue #598** (closed): T1 item 6: reduce the committed local-mismatch Monte Carlo into klt yield reports and record the item-6 verdict (6.analog)
- **PR #707**: feat: disclose working-tree state in mint_record records
- **Issue #676** (closed): evidence_record: mint_record / record_footer still emit an unqualified repo_sha pin, so most sim records keep the #666 defect

### 2026-11-23

- **PR #710**: docs: reframe signoff item-1 prose around minting tool and released --attest
- **Issue #705** (closed): signoff/README.md: item-1 attestation provenance phrasing — stale "once a release carries --attest" paragraph, and the generic-envelope contrast
- **PR #704**: docs: version-qualify the no-verb claim for signoff items 1/2/9/10
- **PR #699**: fix: record settled DR-0017 option 2 in newly generated coupled plans
- **PR #695**: fix: report corner-run repo dirty state as tri-state when git status fails
- **PR #694**: docs: retire superseded 7/22 count and 0.7.0 grader claims in signoff README
- **PR #689**: docs(signoff): restate T1 summary against the committed 0.8.0 report
- **PR #673**: fix(sim): refuse repeated measurement names in the template-lifted reducers
- **PR #667**: feat(evidence): disclose working-tree state in behavioral records
- **PR #660**: refactor(sim): deduplicate repaired-compaction runner/reducer helpers onto compaction.py and run-study.sh
- **PR #605**: feat(sim): couple the transistor sampler to the routed gate model
- **Issue #700** (closed): sim/: reconcile compare_gate_model.duplicate_measurement_names() with sim/bin/measurement_names.py once PR #644 lands
- **Issue #696** (closed): signoff/README.md: 'klayout-tools has no verb behind these four items' is stale for item 1 on the 0.8.0 grader
- **Issue #691** (closed): signoff/README.md: dated 7/22 update line and two per-item 0.7.0 render claims are stale after #687
- **Issue #687** (closed): signoff/README.md T1 summary still says the report was rendered on klt 0.7.0; the committed report records v0.8.0
- **Issue #682** (closed): Gate-model manifest still records the DR-0017 boundary-load choice as open after #595 ratified option 2
- **Issue #670** (closed): sim/: ten reducers still dedupe corner measurements into a name-keyed dict with no duplicate-name guard
- **Issue #666** (closed): evidence_record: mint_behavioral_record pins repo_sha from HEAD with no dirty-tree disclosure
- **Issue #658** (closed): Consolidate duplicated repaired-compaction runner/reducer helpers onto compaction.py and run-study.sh
- **Issue #475** (closed): Remove the 63-entry pull_request paths filter from ci.yml

- **PR #656**: refactor: route idle_leakage bundles via write_corner_bundle
- **PR #657**: refactor: route sim/ harness klt reads through _klt_common shared readers
- **PR #626**: fix(sim): re-hash 7.analog PEX run pins via the shared freshness loop
- **PR #652**: fix: raise BuildError, not IndexError, on a short device card in check_device_card
- **PR #629**: fix: score open() **kwargs splats as unestablishable write modes
- **PR #649**: fix(sim): drop the unscoreable last-cycle rdata word from whole-block requests
- **PR #645**: refactor: share one extracted-netlist renamer between pex-netlist and pex-measure
- **PR #685**: signoff: pin each harness's layout/bin and design helper closure in its own T1 inventory
- **PR #663**: docs: qualify WORK_LOG retention note for unmerged PRs #111 and #159
- **PR #688**: test: catch hashlib.new("sha256") fork shape in the no-fork guard
- **PR #686**: fix(ci): correct swapped #216/#289 suite pairings in ci.yml header
- **PR #675**: docs: add item-9 merge-conflict resolution recipe to signoff README
- **PR #681**: refactor(sim): consolidate remaining inline sha256 hexdigest sites onto _hashing
- **PR #678**: test: pin the plan-only reductions.input_load override from #595
- **PR #662**: ci: run the eight sim/tests suites ci.yml never wired
- **PR #677**: docs(signoff): correct stale 0.7.0 CI grader pin prose to 0.8.0
- **PR #664**: fix(sim): replay the five remaining --check reducers through shared replay_equal
- **PR #651**: fix(signoff): pin item 9's layout/bin import closure in its inventory
- **PR #607**: feat(sim): map the 12-point PVT matrix to Liberty decks and adopt boundary-load option 2
- **PR #665**: chore: remove stale npm test/lint/check scripts from package.json
- **Issue #655** (closed): Consolidate the last hand-rolled corner-bundle writer in idle_leakage.py onto evidence_record.write_corner_bundle
- **Issue #653** (closed): Consolidate remaining non-FV sim harness klt/path forks onto _klt_common
- **Issue #647** (closed): check_device_card: a short device card raises IndexError, not BuildError, breaking pex-measure's single documented failure mode
- **Issue #646** (closed): make-requests.py emits 32 rdata_k74_b* measurements the shared oracle cannot compare
- **Issue #638** (closed): Consolidate duplicated extracted-netlist renamer between pex-measure.py and pex-netlist.py
- **Issue #624** (closed): Record-tail guard treats open(path, **kwargs) as read-only, not as an unestablishable mode
- **Issue #619** (closed): Extend the 7.analog PEX freshness check to the report's remaining pinned repository inputs
- **Issue #650** (closed): T1 attestation still leaves two unpinned repo-local imports of attested sources (design/_pdk_search.py; items 2.* own closures)
- **Issue #637** (closed): Correct the WORK_LOG retention note for unmerged PRs #111 and #159
- **Issue #683** (closed): test_hashing.py no-fork guard: hashlib.new("sha256", ...) bypasses the AST scan
- **Issue #680** (closed): ci.yml header comment mis-pairs two of the eight #654 suites with their introducing issues (#216/#289 swapped)
- **Issue #672** (closed): T1 item-9 attestation hash makes any two concurrent sim/-touching PRs conflict on three generated files
- **Issue #669** (closed): Consolidate remaining 20 inline/helper sha256 .hexdigest() sites onto _hashing and guard against regrowth in test_hashing.py
- **Issue #668** (closed): test: pin plan.json's reductions.input_load to the settled boundary-load statement (no assertion guards the #595 fix)
- **Issue #671** (closed): Five sim/ reducer-replay unit suites are not invoked by any workflow
- **Issue #654** (closed): Eight sim/tests suites are never run by CI (ci.yml enumerates suites one by one; test_whole_block_reduction.py is one of them)
- **Issue #674** (closed): signoff/README.md prose still says the CI grader pin is 0.7.0; ci.yml installs 0.8.0
- **Issue #659** (closed): Consolidate remaining five sim/ --check reducers onto sim/bin/replay_equal.py: four fail under Python 3.11 sum(), one forks replay_diff
- **Issue #648** (closed): T1 attestation inventories pin sim/ harness source but not its layout/bin import closure
- **Issue #595** (closed): Whole-block PVT (DR-0017 option b): choose and record the boundary-load model and the Liberty deck for each (T, Vdd) point
- **Issue #463** (closed): Remove the four stale npm verification scripts from package.json

### 2026-11-22

- Note: removed 48 WORK_LOG records (42 here, 6 in the 2026-09 archive) that the 2026-10-18 Guide document-maintenance backfill (`e8b0dd38`) copied from `2AMLogic/gf180-usb2-phy`'s merged history. Each cited a number that also exists in this repo but resolved to unrelated work (wrong kind and title); the genuine records for the other 46 numbers are retained. The exceptions, #111 and #159, are PRs that closed without merging, and the log covers merged PRs and closed issues only, so they have no record of their own. Audit evidence and rationale: #633.
- **PR #643**: fix: preserve target mode when generate-agents-md.sh regenerates AGENTS.md
- **PR #635**: docs(work-log): remove 48 records backfilled from gf180-usb2-phy
- **Issue #640** (closed): generate-agents-md.sh's mktemp+mv render path tightens .loom/AGENTS.md from 644 to 600 on every regeneration
- **Issue #633** (closed): WORK_LOG.md carries three records from another repository's history (#149, #88, #87: USB UTMI PHY titles that do not match the forge)
- **PR #639**: fix: substitute {{INSTALL_DATE}} in generate-agents-md.sh for flattened installs
- **Issue #533** (closed): generate-agents-md.sh: no-arg run in a flattened install regresses {{INSTALL_DATE}} into the already-substituted .loom/AGENTS.md
- **PR #634**: docs: name klayout-tools 0.8.0 pin in attest.py docstring
- **Issue #631** (closed): signoff/attest.py:7 still names the 0.7.0 grader present-tense; CI has graded on 0.8.0 since issue #363
- **PR #529**: fix: generate-agents-md.sh doubled .loom/ path; accept PDR-0001's deferred follow-up
- **Issue #523** (closed): Finish PDR-0001's deferred follow-up: generate-agents-md.sh still fails with a doubled .loom/ path
- **PR #625**: test: guard the shared GDS geometry helpers against forks and compose-whole loaders
- **Issue #617** (closed): Guard the shared GDS geometry helpers against local copies and compose-whole loaders

### 2026-11-21

- **PR #623**: fix: classify open() mode in the record-tail guard so read-only opens pass
- **Issue #618** (closed): test_evidence_record_artifacts guard flags read-only open() of a record as a hand-rolled tail
- **PR #622**: chore: gitignore daemon-written .loom/account-ranking.codex runtime state
- **Issue #608** (closed): chore: gitignore the daemon's .loom/account-ranking.* runtime state (breaks check-main-clean for every builder)
- **PR #616**: refactor: extract the four GDS geometry helpers to _gds_geometry.py
- **Issue #613** (closed): Remove both dynamic compose-whole loaders by sharing the four GDS geometry helpers
- **PR #606**: sim(pex): cite a klt pex sampler_core delta report as 7.analog
- **Issue #597** (closed): T1 item 7 (analog): produce a klt pex schematic-vs-extracted delta report for sampler_core and cite it as 7.analog
- **PR #603**: docs: regenerate WORK_PLAN.md plan body from live labels via render_plan_body()
- **Issue #602** (closed): WORK_PLAN.md Important/Ready sections drift: hand-applied Guide deltas under-report ready work
- **Issue #615** (closed): Duplicate of #608, which tracks the missing ignore rule for Loom’s per-runtime account ranking file.

### 2026-11-20

- **Issue #580** (closed): design/netlist.py: no outer bound on the `klt netlist` subprocess, and a pre-release klt passes the floor
- **PR #591**: fix: bound klt netlisting and enforce the tagged version floor
- **Issue #460** (closed): Replace raw xschem call and duplicated post-processing in design/netlist.py with klt netlist
- **PR #464**: feat: netlist through bounded `klt netlist` instead of a raw xschem call

### 2026-11-18

- **Issue #587** (closed): Collapse the layered status preamble of challenge-4-proposal.md: ~110 lines of patched-in-place 'updated since' prose duplicate ROADMAP, layout/README and the scorecard
- **PR #588**: docs: collapse challenge-4-proposal status preamble to a summary of the recorded artifacts
- **Issue #547** (closed): sim/: replay_equal's abs_tol=1e-12 floor leaves sub-picosecond metrics (sigma_1, numerical_floor) effectively ungated — up to 155% relative change reads MATCH
- **PR #585**: fix(sim): drop the replay comparator's abs_tol floor -- gate every non-zero float at 1e-9 relative (DR-0020)

### 2026-11-17

- **Issue #583** (closed): WORK_PLAN's Ready section omits loom:issue items that also carry loom:curated

- **Issue #525** (closed): Four more reducers still hand-roll the record write tail outside mint_record/_publish_bundle
- **PR #578**: refactor(sim): mint the four remaining reducers through mint_record
- **Issue #498** (closed): ro-vth-drift-sensitivity: controls record's aging_sha256 pin invalidated by the #487 digest refactor
- **PR #517**: fix(sim): make the ro-vth-drift controls-pin refusal discriminate bytes from behaviour
- **Issue #576** (closed): Make the .meas bound-scan visit guard per-card, not per-request
- **PR #577**: test: make the .meas bound-scan visit guard per-card, not per-request
- **Issue #555** (closed): test: make the .meas bound scanner in test_make_requests.py unit-agnostic so a non-ns card cannot be silently skipped
- **PR #574**: test: fail loud on non-ns .meas bound units in the request bound scan
- **Issue #573** (closed): test_gate_model: the duplicate-name guard test does not exercise the scalar path it claims to
- **PR #575**: test: cover the scalar displacement shape the gate-model dedup guard refuses
- **PR #483**: docs: roadmap as of 2026-11-13
- **Issue #548** (closed): compare-gate-model: a DUPLICATE measurement name still shrinks the check set past the new count guard
- **PR #571**: fix: refuse duplicate measurement names the count guard cannot see

### 2026-11-16

- **PR #537**: fix: make the gate-model evidence pipeline fail closed on incomplete or unvalidated input
- **Issue #496** (closed): Harden the gate-model reduction against silent-input defects (four latent paths from #486)
- **PR #551**: ci: unfilter the pull_request trigger and add a CI Result aggregate verdict job
- **Issue #542** (closed): CI: give every PR one always-reporting verdict check, so main can require it (path-filtered ci.yml has none)
- **PR #569**: docs: reword loadmod.py docstring for its sim/bin home
- **Issue #567** (closed): sim/bin/loadmod.py docstring still tells callers to put sim/tests on sys.path
- **PR #565**: refactor(sim): move shared loadmod helper to sim/bin, drop tests-dir path inserts
- **Issue #549** (closed): Move the shared loadmod helper to sim/bin/: 20 production sim scripts now import from the tests directory
- **PR #563**: fix: apply read_corner_bundle prefix filter to missing notes too
- **Issue #560** (closed): read_corner_bundle: prefix= filters chunks but not the missing-notes list, and the docstring does not say so
- **PR #566**: refactor: write_json reuses dumps() for its JSON spelling
- **Issue #553** (closed): write_json re-implements _klt_common.dumps's spelling instead of calling it
- **PR #564**: spec: DR-0019 provenance pins report, not gate, in sensitivity.py --check
- **Issue #528** (closed): ro-vth-drift: #492's aging.py move broke the superseding record's --check replay (generator-hashes leg, rc=1) — live on main, unwired
- **PR #511**: refactor: one shared corner-bundle reader beside the bundle writer
- **Issue #497** (closed): Consolidate the seven hand-rolled corner-bundle readers in six sim studies: the writer half already lives in evidence_record.py
- **Issue #559** (closed): test_vth_drift.py fails on main: the Nov superseding record's aging_sha256 pin is stale, and CI never runs that test
- **PR #556**: test: detect hand-rolled record tails via AST path rendering
- **PR #541**: test: guard .meas AT=/TO= against the request's own .tran stop; ledger the stale startup probes
- **Issue #531** (closed): The #515 hand-rolled-tail guard's detector is spelling-sensitive: 5 of 8 plausible <rid>.md write spellings slip through
- **Issue #507** (closed): bug: committed whole-block startup-probe requests carry 9 measurements past their own t_stop and timeouts the generator no longer emits
- **PR #546**: fix: grade strict spec targets strictly in characterization report (lt/gt)
- **PR #540**: refactor: consolidate rel/load_json/klt_env/klayout_db/dumps into _klt_common
- **PR #543**: fix(sim): one shared cross-version replay equality for committed-record checks
- **PR #534**: ci: wire layout/test_hashing.py into the PR-blocking lint job; refresh the item-10 attestation chain
- **Issue #538** (closed): characterization_report.compare() has no strict `lt`/`gt`: the Power active check grades a "< 500 uW" target with `le 500`
- **Issue #535** (closed): Consolidate duplicated rel/load_json/klt_env/_klayout/dumps helpers in layout/bin
- **Issue #519** (closed): sim/: committed-record replay is not reproducible across CPython versions (ro-vth-drift-sensitivity + xor-combining-alternatives; MATCHES on 3.12, DIFFERS on CI's 3.11)
- **Issue #552** (closed): CI: revisit concurrency.cancel-in-progress once `CI Result` is a required context
- **Issue #493** (closed): Wire layout/test_hashing.py into CI: the shared digest helper's only regression guard has never run on a PR
- **PR #516**: refactor(sim): replace inline importlib loader blocks with shared loadmod helper
- **PR #510**: refactor: replace _NoExitCodes .parent shim with an exit_lookup parameter on summarize_run
- **PR #544**: docs: drop the uncheckable decision-record count from README; document oldest-first Status history
- **Issue #509** (closed): Finish the #412 deferral: ~18 inline importlib loader blocks remain in sim scripts, and the shared loadmod helper still lives under sim/tests/
- **Issue #501** (closed): Remove _NoExitCodes Path subclass: replace the .parent-lying shim with an exit_lookup parameter on compaction.summarize_run
- **Issue #532** (closed): Two residual uncheckable facts around the decision-record index: README's record count, and the undocumented oldest-first `## Status` ordering

### 2026-11-15

- **PR #526**: feat(signoff): declare the Power evidence mapping in the characterization report
- **PR #527**: fix: mint the controls record through mint_record and guard against new hand-rolled tails
- **PR #520**: refactor(idle-leakage): read request dirs through the shared request_dir walk
- **PR #503**: refactor(klt): read the klt version and pdk find through one shared contract
- **PR #499**: fix(spec): check the decision-record index against front matter, not the first history word
- **PR #492**: refactor: add sha256_text/sha256_bytes to _hashing and drop nine hand-rolled copies
- **Issue #536** (closed): test_vth_drift: superseding-record replay check fails at HEAD in a stdlib-only run
- **Issue #530** (closed): test_vth_drift.py fails on main (provenance generator-hash mismatch), and 8 sim/tests are absent from CI
- **Issue #485** (closed): Declare an evidence mapping for the Power row in the characterization report
- **Issue #521** (closed): A fifth private klt invoker remains: run-ir.py's klt_power never inspects the response for an `error` object
- **Issue #518** (closed): Remove five superseded signal routing-increment sets from layout/ro_array_core-placement-poc/: operator decision on the README's retention choice
- **Issue #515** (closed): sensitivity.py's controls record is still minted outside mint_record/_publish_bundle, with a footerless md
- **Issue #512** (closed): Finish the #469 consolidation: idle_leakage.py still hand-rolls a sixth request-directory walk
- **Issue #506** (closed): make-gate-model.py re-introduced hand-rolled sha256_text/sha256_file after #487 consolidated them
- **Issue #500** (closed): Consolidate the eleven raw `klt` call sites outside `_klt_common`
- **Issue #487** (closed): Consolidate the nine hand-rolled in-memory sha256 helpers onto _hashing
- **Issue #484** (closed): Correct stale decision-record status text in README, spec/README and the Chipalooza proposal
- **PR #513**: refactor(sim): mint the seven hand-rolled record tails through evidence_record
- **Issue #504** (closed): Finish the #392 deferral: seven reducers hand-roll the record-minting tail because record_footer cannot say Supersedes

### 2026-11-14

- **PR #508**: fix(whole-block): hold each driven input's PWL value, then switch over 100 ps
- **Issue #488** (closed): bug: whole-block deck PWL stimulus ramps between cycles instead of holding, so bus inputs never switch cleanly

- **PR #489**: feat: generate the digital half's gate-level ngspice model as a timed-delay XSPICE netlist
- **Issue #486** (closed): Choose and evidence the ngspice realisation of the gate-level digital half (first slice of #431 step 2)

### 2026-11-13

- **PR #479**: fix(post-layout-whole-block): write the port map next to -o, and name both klt builds when --check differs
- **Issue #478** (closed): make-netlist.py rewrites committed ports.json as a side effect, and its order + --check both diverge from the committed evidence
- **PR #477**: fix: fail spec-index check on unknown status word; drop 7 dead defs
- **Issue #471** (closed): Wire the unused STATUS_WORDS into check_spec_index (index status typos pass CI) and remove seven other never-referenced definitions
- **PR #473**: refactor(sim): one shared request-directory walk; stop the mismatch reducer dropping refused requests
- **Issue #469** (closed): Consolidate the five load_reqdir request-directory loaders: the mismatch reducer silently drops refused requests and still reports a full sample count
- **PR #474**: refactor(sim): one shared DR-0005 lock-proximity rule, and correct the two order-dependent reducers
- **Issue #467** (closed): Consolidate the five DR-0005 lock-proximity implementations in the sim reducers into one shared helper and correct the two order-dependent ones
- **PR #466**: refactor: one shared evidence path-hygiene rule for both digital harnesses
- **Issue #465** (closed): Consolidate the two drifted evidence path sanitizers in the digital synthesis and P&R harnesses into one shared helper
- **PR #458**: docs(spec): DR-0018 adopt <=200 uW worst-corner idle power envelope
- **Issue #446** (closed): Decision record: adopt (or not) an idle-power target for sampler_core from the #201 leakage survey

### 2026-11-07

- **PR #456**: refactor: use shared sha256_file in remaining sim/ scripts
- **Issue #455** (closed): Consolidate remaining sim/ file-digest helpers onto _hashing.sha256_file

### 2026-11-06

- **PR #453**: refactor: use shared sha256_file helper in sim/ scripts
- **Issue #452** (closed): Consolidate 12 duplicate sha256 file helpers in sim/ onto layout/bin/_hashing.py
- **PR #450**: sim: record whole-block 100 ns rate-probe timeout on re-pinned netlist
- **PR #448**: sim: record interrupted whole-block rate probe on re-pinned netlist
- **PR #444**: sim: add idle/leakage survey of the gated-off sampler_core across the PVT grid
- **Issue #449** (closed): Re-run the interrupted 100 ns whole-block rate probe on the re-pinned netlist
- **Issue #441** (closed): Re-run the 100 ns whole-block rate probe on the re-pinned netlist (965f1e6c) and record it
- **Issue #201** (closed): Gated-off analog block idle/leakage across the full PVT envelope incl. +125 C, with combined digital standby estimate
- **PR #443**: refactor(sim): share corner-bundle writer across sim reducers
- **PR #442**: refactor: share one sha256_file helper across layout/ and signoff/
- **Issue #392** (closed): Consolidate hand-rolled corner-bundle record minting in four sim reducers into evidence_record
- **Issue #326** (closed): Consolidate ~18 duplicated sha256 file-hash helpers into one shared helper

### 2026-11-05

- **PR #438**: sim: add DR-0017 provenance, partition check and obligations to whole-block tooling
- **PR #436**: fix(sim): rename whole-block netlist body nodes to canonical port names
- **Issue #435** (closed): make-netlist.py renames only the .SUBCKT port list; whole-block body keeps cluster names (94/123 ports unconnected)
- **PR #434**: sim: analog-chain-only feasibility probe (DR-0017 Step 1) and port-connectivity finding
- **PR #432**: docs(spec): accept DR-0017 with the claim-level condition (operator r6-q26)
- **PR #429**: docs(sim): mark superseded wake-up-transient not-run paragraphs historical
- **Issue #428** (closed): wake-up-transient README: 'What was and was not run' still says the grid is unrun
- **PR #427**: feat(sim): wake-up transient PVT envelope and noisy transistor leg from the batch fleet
- **Issue #216** (closed): Analog wake-up transient: time-to-steady-oscillation and first-window raw-bit bias vs the DR-0004 start-up window
- **PR #424**: feat(sim): shard wake-up batch requests under the fleet job ceiling
- **PR #423**: fix(sim): emit pw2nd diode as PDK subckt, scan all card models, re-pin netlist
- **PR #420**: fix(sim): make whole-block $-scrub guard linear and collision-only, re-pin netlist
- **Issue #422** (closed): Assess whether results citing old whole-block netlist hash bd694f2f need re-running after #420 re-pin
- **Issue #419** (closed): make-netlist.py --check: quadratic and false-positive $-scrub collision guard
- **PR #418**: docs: record whole-block klt extract rerun on Spot with stage timings
- **Issue #417** (closed): Bump klayout-tools pin 0.3.0 → 0.8.0
- **Issue #395** (closed): Measure the whole-block klt extract on current klt with --progress (on Spot) and report to klayout-tools#4594

### 2026-11-04

- **PR #405**: docs(spec): DR-0017 whole-block PVT reduction via gate-level digital behind a boundary
- **Issue #404** (closed): Decision record: reduced-work approach for the whole-block PVT matrix (prerequisite of #307)
- **PR #413**: refactor(sim): use shared load_module in five scripts instead of local _load
- **Issue #412** (closed): Consolidate duplicated importlib _load helpers in sim scripts onto shared load_module
- **Issue #415** (closed): Bump klayout-tools pin 0.3.0 → 0.5.0

### 2026-11-03

- **PR #410**: refactor(tests): use shared load_module in 13 sim tests
- **Issue #409** (closed): Use shared load_module in 16 remaining inline test loaders (follow-up to #342)
- **PR #407**: sim: add 100 ns rate-probe variant; record that it still times out
- **Issue #403** (closed): Whole-block fleet probe that finishes and reports simulated time reached (rate measurement; prerequisite of #307)

### 2026-10-31

- **PR #399**: feat: commit klt-minted 1.analog attestation and make netlist-check --check blocking
- **PR #361**: feat(signoff): wire klt signoff --attest 1 for analog netlist freshness

### 2026-10-30

- **PR #393**: docs(sim): record fleet probe of bin-fixed whole-block netlist (past parse, timeout in analysis)
- **Issue #386** (closed): Flat netlist fails ngspice model binning (sky130_fd_pr__nfet_01v8 L=0.15 W=0.36): blocks #307
- **PR #391**: feat(sim): all-cards bin-coverage scan for whole-block netlist with pre-fix control

