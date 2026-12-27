# digital-sdf-timed-verification

SDF-annotated, routed-netlist verification of the digital section
(`trng_digital`) through the native `klt functional-verification` interface
(klayout-tools 0.8.0, cocotb 2.0.1, Icarus 13.0), issue #227. Records are
append-only (`records/`, raw artifacts in `runs/<id>/`). The functional /
unit-delay baseline (`sim/digital-functional-verification`, #222) is untouched.

* DUT: `layout/trng_digital/trng_digital.routed.v` with the sky130_fd_sc_hd
  **timing** (`specify`) cell models -- no `FUNCTIONAL`, no `UNIT_DELAY` -- and
  `layout/trng_digital/trng_digital.sdf.gz` back-annotated via `options.sdf`.
* Oracle/stimulus: the same directed program and independent model as #222;
  testbench `digital/tb/cocotb/test_trng_digital_fv.py` (clock period via
  `TRNG_FV_CLK_NS`, default 10 ns = #222 behaviour; optional output-latency probe
  via `TRNG_FV_TIMING_OUT`).
* Harness: `harness/fv-sdf-cosim.py` runs the declared-timing baseline
  (20000 ns, the P&R clock), an 8 ns stress baseline and the controls
  (SDF removed, SDF mistargeted, exact +137 ps arc shift, +15000 ns arc shift,
  5 ns clock vs the same run unannotated); it refuses to mint unless every
  baseline is a clean annotated pass and every control is detected.
* Scope: ONE SDF corner (`tt_025C_1v80`), not a PVT sweep; Icarus 13.0 does not
  implement SDF `TIMINGCHECK` (setup/hold not simulated, `sdf.partial: true`);
  39 zero-delay bit-selected-input `INTERCONNECT` entries are removed before
  annotation (Icarus cannot resolve them as intermodpath sources; disclosed and
  hashed in each record). Timing results are simulation-derived and provisional;
  DR-0004 is still `Proposed`.

### Running the current harness

The harness pins its simulator to klt 0.8.0 and exits 2 before the PDK lookup
on any other version. Use Icarus 13.0 on PATH and pass an absolute `--klt`;
the harness runs each request from its own directory.

```
uv venv .venv
uv pip install --python .venv/bin/python "klayout-tools==0.8.0" "cocotb==2.0.1"
sim_klt="$PWD/.venv/bin/klt"
"$sim_klt" pdk find --pdk sky130A --format json
libs_ref=$("$sim_klt" pdk find --pdk sky130A --format json | jq -r .assets.libs_ref)
sha256sum "$libs_ref/sky130_fd_sc_hd/verilog/"{primitives,sky130_fd_sc_hd}.v
stdbuf -oL -eL python3 sim/digital-sdf-timed-verification/harness/fv-sdf-cosim.py --klt "$sim_klt"
```

Two `klt` executables take part in a minted record. The simulator is the
`--klt` selected above; it runs every request. The artifact writer is the
artifact-capable `klt` the ambient PATH resolves: `artifact_store.preflight()`
and the publication both run that default, so it is a separate executable
from the simulator and may carry another version. The record names each by
its own version: `pins.artifact_writer` is the PATH writer, while
`pins.klt_version_reported` and `tools.klt` are the simulator. The artifact
manifest records the writer's exact producer version.

To mint on the fleet, set `KLT_ARTIFACT_BROKER` and keep that writer on PATH.
Line-buffered output preserves the Icarus diagnostics alongside cocotb logs.

```sh
stdbuf -oL -eL python3 sim/digital-sdf-timed-verification/harness/fv-sdf-cosim.py --klt "$sim_klt" --emit-record
```

### Reproducing the cited run

Historical recipe. The committed records were minted with simulation klt
0.7.0, before the harness's pin moved to 0.8.0, so run it from the source
revision the record names (`repo_sha` in `records/<id>.json`; `cf660393` for
`20261203-173259-cf660393`); on current `main` the harness refuses 0.7.0 at
its version gate. The signoff tier report uses klt 0.8.0. The measured PDK is
sky130A at open_pdks `f6eeac7dad085ffcc829ccfd721f7b4ce39edcf7`. For a
separate Ciel installation set `PDK_ROOT` to the directory containing that
revision’s `sky130A/`. Compare the two SHA-256 values below with the
`$PDK_LIBS_REF` entries in the cited run’s `input-hashes.json` before
simulating.

```
uv venv .venv
uv pip install --python .venv/bin/python "klayout-tools==0.7.0" "cocotb==2.0.1"
sim_klt="$PWD/.venv/bin/klt"
"$sim_klt" pdk find --pdk sky130A --format json
libs_ref=$("$sim_klt" pdk find --pdk sky130A --format json | jq -r .assets.libs_ref)
sha256sum "$libs_ref/sky130_fd_sc_hd/verilog/"{primitives,sky130_fd_sc_hd}.v
stdbuf -oL -eL python3 sim/digital-sdf-timed-verification/harness/fv-sdf-cosim.py --klt "$sim_klt"
```
