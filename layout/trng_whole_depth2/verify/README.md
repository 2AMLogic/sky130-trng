# layout/trng_whole_depth2/verify

**Whole-block physical verification of the composed TWO-WORD TRNG (issue
#703, parent #610; the verification set is issue #173's, re-run on this
block).** Provisional until silicon.

> **Whole-block project verification on klt's curated sky130 deck. NOT foundry
> sign-off.** No foundry DRC/LVS/antenna/density runset, no parasitic
> extraction, no electrical or entropy characterisation. Completion of this
> increment does **not** close #170, #18 AC3, DR-0003 section 8 or DR-0009.

The method, the mixed-level comparison boundary, the coverage matrix and the
limitation catalogue are those of the four-word block
([`layout/trng_whole/verify/README.md`](../../trng_whole/verify/README.md));
this file records only what is specific to the two-word block. The producer
is the same `layout/bin/verify-whole.py`, pointed at this composition with
`--spec-dir layout/trng_whole_depth2`.

**Verdict.** On the composed stream `layout/trng_whole_depth2/trng_whole.gds`
(`sha256:a6dc0f476a1f9e338a687865b1f78d42c3b94eba18cec37839feaf34500c4410`)
under klt 0.8.0:

| Check | Result | Evidence |
|---|---|---|
| `klt drc --deck sky130` (curated deck `sha256:ba0f9788…`, 102 rules on 20 layers, `licon1.ongrid.1` enforced) | **clean, 0 violations** | `drc.request.json`, `drc.json` |
| `klt extract` with standard cells abstracted | extracted: 264 MOSFETs (132 nfet / 132 pfet), 6390 abstracted cell instances (67 cell types), 123 declared pins | `extract.request.json`, `extract.json.gz` |
| Mixed-level `klt lvs` (`options.anchor_top_level_pins`) | **match, 0 error mismatches**; 264/264 devices, 1983/1983 nets, 123/123 pins | `lvs.request.json`, `lvs.json` |
| Independent per-port endpoint audit | 123/123 ports: the standard-cell pins and transistor terminals on each port's layout net equal those on its reference net | `coverage.json`, `coverage.md` |
| Fault controls (swapped analog outputs, swapped digital inputs, swapped interface reference, disconnected interface, distinct-supply short) | **5/5 reach LVS and fail for the intended reason** (14, 7, 6, 5 and 37 error mismatches); each defect proven present before verification, the golden inputs unchanged throughout; the untouched baseline re-run afterwards matches with identical stable fields | `controls/controls.json`, `controls/controls.md` |
| Informational density and antenna estimates (issue #283's calculator) | 12 windows x 7 layers; 33 antenna nets rated (4 gate nets without conductor geometry). Estimates, not a density-rule or antenna verdict | `physical_estimates.json`, `physical_estimates.md` |

## What differs from the four-word verification

- **The digital partition.** 6390 abstracted instances of 67 cell types (the
  four-word block: 8605 of 69), 1983 nets (2511). Every cell is still an
  opaque pin-only black box on both sides; the cells are the PDK's own and
  their macro-level LVS is `layout/trng_digital_depth2/lvs.json`.
- **`VNB` under klt 0.8.0.** The substrate-only pin is stripped from 5865
  instances after extraction (5410 of them had it on `VGND`, 455 on another
  net: `rst_n` 317, `vdd` 95 and a handful of others), so substrate
  continuity of the digital cells is checked by neither side here, exactly as
  on the four-word block. The macro's supply ERC
  (`layout/trng_digital_depth2/erc.json`) verifies only the declared ties:
  `substrate_vgnd` checks that the 525 declared p-tap boxes (a caller-asserted
  region) reach `VGND`. It models no `VNB` pin labels or per-cell internal
  rails, so per-cell `VNB` continuity remains unverified.
- **The disconnect control's cut** is on this block's `raw_bit` row
  (composed y = 51.655; 69.7 on the four-word block). The point is read from
  the interface table, not typed in.
- **Limitation L12** carries this block's area verdict: 0.10314 mm2 against
  the unchanged < 0.05 mm2 target.

Everything else -- the analog half at transistor level (264 devices, the
same `sampler_core` as the four-word block), the unloaded `bus_wdata[31:3]`
pins, the split/merged label review, the DRC coverage audit (48 not-run rules
classified: 46 vacuous-confirmed, 2 unresolved: `nwell.enclosed.hvi.1`,
`urpm.width.1`; 19 stream layers without rules) -- reads as it does there.

## The open_pdks install

This evidence was produced on open_pdks `f6eeac7dad085ffcc829ccfd721f7b4ce39edcf7`,
the install the #702 macro was routed on, while `layout/pdk.json` pins
`c6d73a35f524070e85faff4a6a9eef49553ebc2b` (re-pin tracked in #314).
`verify.json` `tool_pins` records the pin and the digests of the standard-cell
LEF and SPICE actually read; both digests equal the four-word evidence's, so
the standard-cell side of this comparison read the same files.

`verify.json` `tool_pins.open_pdks_commit_installed` and the descriptions in
`verify.json`, `coverage.*` and `controls/` name the install that ran, with the
pin stated separately. The `controls/` results come from the earlier run on the
same install and klt 0.8.0, on the same GDS and LVS reference; only their
`not_signoff` sentence was rewritten to match, and the controls were not re-run.

## Reproducing

```bash
python3 layout/bin/verify-whole.py all --spec-dir layout/trng_whole_depth2       # this evidence, ~30 min
python3 layout/bin/verify-whole.py check --spec-dir layout/trng_whole_depth2     # reproduce it, ~6 min
python3 layout/test_verify_whole.py        # evidence contract, both blocks, no klt
```

`check` is on the nightly next to the four-word one
(`.github/workflows/pdk-nightly.yml`). Run it with `TMPDIR` unset or under
`/tmp`: the host-path scrub recognises the scratch tree by its
`/tmp/verify-whole-*/` location and refuses to publish evidence that still
carries an absolute scratch path.

## Files

The same names as `layout/trng_whole/verify/`: `verify.json` (verdict, input
digests, tool pins), `drc.*`, `extract.*`, `trng_whole.layout.spice`,
`lvs.*`, `coverage.*`, `drc_coverage_audit.*`, `physical_estimates.*`, and
`controls/` (fault controls and the audit / estimate calculator controls).
