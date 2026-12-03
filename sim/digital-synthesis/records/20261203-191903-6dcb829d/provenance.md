# Provenance note for synthesis run 20261203-191903-6dcb829d

The [run record](../20261203-191903-6dcb829d.json) names open_pdks
`f6eeac7dad085ffcc829ccfd721f7b4ce39edcf7`.
The project pins `c6d73a35f524070e85faff4a6a9eef49553ebc2b` in
`sim/pdk.json`. The off-pin run used klt
`0.10.1.dev21+g7f17a3e6f2cf` and yosys `0.67+post`.
Both configurations passed sequential equivalence and gate cosimulation
at `tt_025C_1v80`. The September mapping used the project PDK pin,
klt 0.4.0 and yosys 0.69+post. Both runs record the same TT Liberty
digest. Their different mapping environments prevent attribution of
area and leakage differences to the stream fix.
