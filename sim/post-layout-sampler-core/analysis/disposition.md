## 5. Proposed disposition

At Ts = 20 us the two ff / 1.98 V corners exceed 500 uW on both legs
using the sky130A open_pdks revision recorded in both reports (`f6eeac7d`).
Extending that finding to the harness pin (`c6d73a35`) requires verifying
model equivalence or rerunning both corners at that pin.
The excess is 19.1 / 77.2 uW at -40 C and 69.1 / 99.6 uW at +125 C
(schematic / extracted). The historical 100 ns records and the 20 us
reports used different parasitic extractions and simulator settings.
Their 0.02–0.54% reset-window agreement applies only with reset held.
Section 3 uses the short 100 ns controls for clock-rate deltas. Each
leg measures four ring rails and one shared VDD for the buffers, XOR
tree and six samplers. This split leaves sampler-bank power unresolved.

No supported design iteration is identified that recovers the excess inside
the Ts = 20 us, N = 4 operating point used here (ring gating destroys
DR-0003's accumulation basis; N = 4 is entropy-minimal; ff/1.98 V is
inside DR-0010 row 9's recorded envelope; the array-only figure is 473.9
uW at the hot corner, leaving 26.1 uW before the remaining loads; these
numbers do not rule out a periphery-only redesign). DR-0003 and DR-0010
are both `status: Proposed`. At longer sampling periods the sizing law
permits fewer rings (DR-0003 §2). **DR-0021 (Proposed)** retains the
whole-block target for grading. P-A would allocate < 650 uW to the analog
partition. Its 47.4 uW of headroom is relative to #597's 100 ns
extracted maximum of 602.6 uW at ff / +125 C / 1.98 V. The cold
ff / 1.98 V corner also fails at 585.3 uW. The other ten extracted
active-power rows pass.
[Formal PEX report, run 20261121-001303-7330672](../../pex-sampler-core/runs/20261121-001303-7330672/pex-report.json)

The formal run used extracted netlist `6caa0363…` with quasi-static
lumped RC and vertical-overlap coupling only. Every device body had
a DC path (zero unbiased bodies) without a synthesized body tie.
The 20 us runs used extracted netlist `2aad0267…`.
[Extraction and body-bias disclosures](../../pex-sampler-core/records/20261121-001303-7330672.md)

The 20 us maximum across the envelope and the basis for that
allowance are still open. The operator can also consider P-B (per-corner
exceptions to 500 uW) or P-C (a sizing re-derivation campaign).

**Open item: `x_snap_valid` reads logic LOW in the hot extracted leg.**
`raw_valid` is the one sampler output with a deterministic expected
value (`design/sampler_core.spice` ties the `d` pin of `xsv` to `vdd`,
reset is released for the whole run, and the capture edge at 20.32 us
precedes the 35.3 us snapshot by 15 us). In the committed 20 us reports
`s_snap_valid` and `x_snap_valid` read 1.98 V (VDD) at -40 C (schematic
and extracted) and for the +125 C schematic leg, but `x_snap_valid` reads
0.000397 V at ff / +125 C / 1.98 V extracted. This 20 us deck drew
599.616 uW, 50.384 uW below P-A's proposed 650 uW allocation. The
47.4 uW figure above uses #597's separate 100 ns extracted maximum.
The cause is **unverified and uninstrumented**: candidates are state
loss across the 15 us hold at the maximum-leakage corner, or a defect in
the extracted deck for this leg (deck and tools are suspected before the
circuit). The measurement has no limits (`characterization_without_limits`),
so its `pass` status checks nothing and CI cannot flag it. The other
`*_snap_bit*` readings are free-running ring taps with no deterministic
expected value and are not part of this concern. Implications: if real,
Ts = 20 us is not functionally viable at ff / +125 C extracted, a larger
finding than the power excess; if a deck artifact, the 599.6 uW figure
itself is in question. Until a probe resolves it, 599.6 uW is a recorded
measurement of that deck, not a validated worst case, and P-A/P-B/P-C
should be weighed with this open. No new fleet campaign is requested
here; root cause is tracked in #865 alongside AC2.

Whole-block power remains #174's row and is not claimable from these
numbers; the formal 12-corner PEX table is #597's.
