# Provenance note for synthesis run 20261204-043746-04e5087c

The [run record](../20261204-043746-04e5087c.json) names open_pdks
`f6eeac7dad085ffcc829ccfd721f7b4ce39edcf7`.
The project pins `c6d73a35f524070e85faff4a6a9eef49553ebc2b` in
`sim/pdk.json`. This off-pin run used klt `0.10.1.dev112+g995164d46fa5`
and yosys `0.67+post`. Both configurations passed sequential equivalence
and gate cosimulation at `tt_025C_1v80`.

It re-maps the RTL after the register-ownership change (a register read of
the selected FIFO owns that word; `out_valid` is low on that edge). It
supersedes the mapping in `20261203-191903-6dcb829d`, which used klt
`0.10.1.dev21+g7f17a3e6f2cf` and yosys `0.67+post`. The September mapping
used the project PDK pin, klt 0.4.0 and yosys 0.69+post. All three records
pin the same TT Liberty digest, but the klt and PDK revisions differ between
them, so area and leakage differences cannot be attributed to the RTL change
alone.
