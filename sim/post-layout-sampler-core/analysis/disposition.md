## 5. Decision and redesign baseline

On 2026-12-06 the operator accepted P-C in DR-0021. The strict
`< 500 uW` whole-block active-power target applies at both ff / 1.98 V
corners. The sizing study will compare redesign candidates with the
assembled `sampler_core` measurements in section 2.
[DR-0021](../../../spec/decision-records/DR-0021-analog-active-power-budget.md) ·
[Sizing study #921](https://github.com/2AMLogic/sky130-trng/issues/921)

At Ts = 20 us the two ff / 1.98 V corners exceed 500 uW on both legs
using the sky130A open_pdks revision recorded in both reports (`f6eeac7d`).
Extending that finding to the harness pin (`c6d73a35`) requires verifying
model equivalence or rerunning both corners at that pin.
The excess is 19.1 / 77.2 uW at -40 C and 69.1 / 99.6 uW at +125 C
(schematic / extracted). The historical 100 ns records and the 20 us
reports used different open_pdks revisions (`c6d73a35` and `f6eeac7d`,
respectively), parasitic extractions, ngspice builds and transient steps.
Their 0.02–0.54% reset-window agreement applies only with reset held.
Issue #604 owns the two matched 100 ns controls needed for the
clock-rate deltas in section 3. Each
leg measures four ring rails and one shared VDD for the buffers, XOR
tree and six samplers. This split leaves sampler-bank power unresolved.

At ff / +125 C / 1.98 V, the standalone array averaged 473.9 uW over
60–200 ns, or 26.1 uW below 500 uW. The assembled core has different
loads. Its five schematic rails averaged 569.072 uW over 20.32–40.32 us,
giving a margin of −69.072 uW before digital power.

The assembled core also points to a candidate for #921. At +125 C its
schematic shared VDD averaged 319.1 uW in the first half of the active
window (mostly clock high) and 470.8 uW in the second (clock low).
At −40 C the corresponding values were 269.1 and 422.2 uW. If a
periphery change brought the second half down to the first-half mean
with the first half unchanged, average shared-VDD power over the full
period would drop by about 76 uW at either temperature.
Actual savings require a candidate measurement. DR-0003's entropy basis
assumes four continuously running rings at 20 us. A change to their duty
cycle or count requires rechecking that basis.

The operator declined both P-A (an analog allocation) and P-B
(exceptions for the two in-envelope corners). P-A's proposed 650 uW for
the analog partition would leave 47.4 uW above #597's 100 ns
extracted maximum of 602.6 uW at ff / +125 C / 1.98 V. The cold
ff / 1.98 V corner also fails at 585.3 uW. The other ten extracted
active-power rows pass.
[Formal PEX report, run 20261121-001303-7330672](../../pex-sampler-core/runs/20261121-001303-7330672/pex-report.json)

The formal run used extracted netlist `6caa0363…` with quasi-static
lumped RC and vertical-overlap coupling only. Every device body had
a DC path (zero unbiased bodies) without a synthesized body tie.
The 20 us runs used extracted netlist `2aad0267…`.
[Extraction and body-bias disclosures](../../pex-sampler-core/records/20261121-001303-7330672.md)

The two 20 us runs establish neither a functioning maximum across the
envelope nor a basis for P-A's allowance.

**Resolved 2026-12-07 (#865): `x_snap_valid` reads the wrong sampler.**
`raw_valid` is the one sampler output with a deterministic expected
value (`design/sampler_core.spice` ties the `d` pin of `xsv` to `vdd`).
In the committed 20 us reports `s_snap_valid` and `x_snap_valid` read
1.98 V at -40 C and for the +125 C schematic leg, but `x_snap_valid`
reads 0.000397 V at ff / +125 C / 1.98 V extracted. The LOW is not a
capture or hold failure and not the deck. The committed PEX library
(`2aad0267...`) wires the port named `raw_valid` to the sampler whose
input is `xo`: four of the six sampler-output aliases in
`layout/pex-sampler-core/pex.json` have disagreed with
`layout/sampler_core/lvs.json` since the cell chain was regenerated
(`3588d770`), and the re-extraction of #184 carried the stale table. The
`vdd`-tied sampler drives the port named `ring_bit1`, and that port read
1.98 V in both extracted reports (`x_snap_bit1`).

A single-corner probe of PR #628's own hot deck
([`corners/ts20u-125C-1.98V-probe`](../corners/ts20u-125C-1.98V-probe/README.md))
ran locally on the same open_pdks revision (`f6eeac7d`) and reproduced
all 74 archived cards to the last digit, including the 599.616 uW total.
Its trace shows reset released at 300 ns and never re-asserted at either
latch, the `vdd`-tied sampler capturing VDD at the 320 ns edge and holding
it to the 35.3 us snapshot, and the `xo` sampler capturing `xo` LOW at
the 20.32 us edge and holding it unchanged to the snapshot. Nothing is
lost across the 15 us hold at the maximum-leakage corner.

599.616 uW therefore characterizes a functioning hot-corner extracted
circuit and remains a recorded failure against `< 500 uW`. The two
`*_snap_valid` snapshots now carry VDD +/- 50 mV limits in the 20 us
request generator; the archived LOW fails them and the three near-rail
readings pass. The archived reports passed only because no card carried a
limit. Extracted-leg readings of `raw_bit`, `raw_valid`, `ring_bit1` and
`ring_bit2` from that library stay misnamed until the descriptor is
corrected (#942); the tool-side need is klayout-tools#9334.

Whole-block power remains #174's row and is not claimable from these
numbers; the formal 12-corner PEX table is #597's.
