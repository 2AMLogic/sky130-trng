# `--check` fails under the producing klt build: the GDS moved after the netlist was produced (#976)

**Finding.** `make-netlist.py --check` does not print `check OK` under the
build it names as its producer (`0.9.1.dev102+gef1ec19c95f6`), as PR #975's
Builder reported and its Judge reproduced at the parent commit. The cause is
not klt, the PDK or the host: `layout/trng_whole/trng_whole.gds` was
regenerated on 2026-12-10 (`78ce5a3c`, the klayout-tools 0.8.0 layout
regeneration, merged in PR #951 as `f69cdf6d`) and the committed
`trng_whole.sim.spice.gz` -- last written 2026-11-05 (`561c8828`) -- was not
re-derived. Under the producing build the producing GDS still reproduces the
committed bytes exactly, and the netlist re-derived from the current GDS is
the committed one up to numbering: a verified isomorphism of the device/net
graph fixes every port and preserves every device's model, parameters, pin
order and pin nets.

Nothing here regenerates or re-pins `trng_whole.sim.spice.gz`,
`trng_whole.sim.ports.json` or any record. This change makes `--check` say
that its input moved, and records what moved.

The Curator's measurements in #976 (as of `7f1c719b`) are reproduced in
section 1 and extended in section 3.

## Measurements

All on 2026-12-24, in the issue-976 worktree (`7f1c719b` plus this
change's `make-netlist.py`), host `loom-crew-5`, under the producing build.
Of the candidates the issue lists to determine, this is what that
environment is:

* `klt version --format json`: `0.9.1.dev102+gef1ec19c95f6`, git commit
  `ef1ec19c95f67c1e8294b6dc249c8bb4764172cb`, clean, on KLayout `0.30.14`
  where the build names `0.30.12` as expected.
* `klt pdk find --pdk sky130A`: `~/.ciel/sky130A`, reported as
  `open_pdks f6eeac7dad085ffcc829ccfd721f7b4ce39edcf7`, with `~/.volare`
  an ambiguous second root. `layout/pdk.json` pins `c6d73a35f524…`.

Neither shows in the bytes: on the producing GDS this environment
reproduces the committed netlist exactly (section 1). The input is the
variable.

### 1. The GDS is the variable

| GDS input | sha256 | `--check` under `ef1ec19c95f6` |
|---|---|---|
| current tree (`78ce5a3c`) | `6738c0eb87057caf19bc6b14420a390dcce437f2a218aaf2199db4f420df6ff5` | exit 1 in 35 s: names the GDS change |
| `f69cdf6d^1` (the GDS at `561c8828`) | `af2f8dfe2800599e97d769bdedd14924c9fa3f24fc7e1c4f43ccd72ac5572ddd` | `check OK: byte-identical, 123 ports, 25356 devices`, exit 0 in 27 s |

First row: the issue's reproduce command on the current tree, as this
change's message prints it:

```
$ uvx --from "klayout-tools @ git+https://github.com/2AMLogic/klayout-tools@ef1ec19c95f6" \
    python3 sim/post-layout-whole-block/make-netlist.py --check
error: re-derived netlist differs from the committed sim/post-layout-whole-block/trng_whole.sim.spice.gz.
  this run used klt:                 0.9.1.dev102+gef1ec19c95f6
  GDS this run extracted:            layout/trng_whole/trng_whole.gds
    sha256                           6738c0eb87057caf19bc6b14420a390dcce437f2a218aaf2199db4f420df6ff5
  GDS the committed netlist was extracted from
    sha256                           af2f8dfe2800599e97d769bdedd14924c9fa3f24fc7e1c4f43ccd72ac5572ddd
Why this differs: the layout changed after the committed netlist
was produced -- the GDS on disk is not the one it was extracted
from. That alone makes a byte compare differ (anonymous-net
numbering belongs to one extraction, klayout-tools#1063), so this
is expected under the producing klt build too, and the result
says nothing about this run's build. It is not a pass either -- a
byte compare cannot tell whether the committed netlist still
describes the current layout.
What was measured about the difference:
  records/20261224-netlist-check-gds-moved.md
```

Second row: the same `check()`, with only the module's `GDS` pointed at
`git show f69cdf6d^1:layout/trng_whole/trng_whole.gds`. The worktree's own
GDS hashed `6738c0eb…` before and after.

### 2. What differs on the current GDS, byte level

`-o` under the producing build on the current tree (29 s):

```
{
  "klt_version": "0.9.1.dev102+gef1ec19c95f6",
  "gds_sha256": "6738c0eb87057caf19bc6b14420a390dcce437f2a218aaf2199db4f420df6ff5",
  "netlist_sha256": "82f7803b1c28e7e4a645bd918987a0cbefb90649e02086fec1bc9ae8e7453a59",
  "device_count": 25356,
  "port_count": 123
}
```

The committed plain-text sha256 is `965f1e6c29d771d5b8e18a3ea66ccabf93f0a5eb14c3f0c23810f39ae1052c36`.
Read against it:

* 4 134 405 vs 4 134 395 bytes; 131 410 vs 131 409 lines (the 131 411 and
  131 410 in the issue count the empty field after the last newline). First
  difference at line 2603: `+ \z659 A0|A1|Qz1` becomes `+ \z660 A0|A1|Qz1`.
* 50 715 logical cards each (`+` continuations joined to their card): the
  `.SUBCKT` header, 25 356 `* device instance` comments, 25 356 `X` cards
  and `.ENDS`. Header and `.ENDS` are identical, and `-o`'s port map is
  byte-identical to the committed `trng_whole.sim.ports.json`.
* One device card wraps onto four lines instead of three (cards of 3 lines:
  6 454 -> 6 453; of 4 lines: 9 270 -> 9 271). That is the extra line.
* 174 of the 25 356 `* device instance $N r0 *1 x,y <type>` comments
  differ, and only in `x,y`: instance number, orientation and type are the
  same on every one.

### 3. What differs, graph level

Cards read as `X<name> <nets…> <model> <parameters…>`:

* **Devices.** The same 25 356 names in the same order, and the same
  multiset of (model, parameters): `nfet_01v8` 10 910, `special_nfet_01v8`
  1 760, `pfet_01v8` 12 685, `diode_pw2nd_05v5` 1. At 41 positions the
  (model, parameters) differ: devices renumbered within a group (below).
* **Nets.** 12 649 in both: 10 189 anonymous (`\zN`), 2 366 named internal,
  94 ports in the body (the other 29 declared ports reach no device,
  `UNUSED_BY_DESIGN`). The name sets of named nets are equal; 476 anonymous
  numbers occur on one side only.
* **Weisfeiler-Lehman (the Curator's measurement, reproduced).** Twelve
  rounds, ports fixed by name, MOS source/drain interchangeable, devices
  starting from (model, parameters), give the same (device colours, net
  colours) in both netlists at every round, and every colour class has the
  same size:

  ```
  (811, 1237) (5523, 3824) (9583, 6478) (16015, 10055) (21946, 12011) (24162, 12493)
  (24726, 12595) (24847, 12637) (24902, 12646) (24911, 12649) (24914, 12649) (24914, 12649)
  ```
* **From evidence to a checked certificate.** From round 10 on, every one of
  the 12 649 nets is alone in its colour class, in both netlists. "Same
  colour" is then a candidate bijection of the nets, and a candidate can be
  checked directly. It was, by name, with no reliance on what WL can tell
  apart: devices paired within equal (model, parameters, ordered pin colours)
  classes form a bijection too (24 914 classes of one device, 200 of two, 4
  of three, 2 of seven, 2 of eight -- inside a class the pairing is
  arbitrary, as the devices are interchangeable by construction of the key),
  and for every device pair the model, the parameters, the pin order and the
  net on every pin correspond through the net bijection. The 94 body ports
  map to themselves. **The two netlists are the same device/net graph**, ports
  fixed and pin order kept.

What that bijection says moved:

| | count | moved |
|---|---|---|
| anonymous nets | 10 189 | 3 755 renumbered |
| named internal nets | 2 366 | 66 renamed |
| ports | 94 in the body, 123 declared | 0 |
| device instance numbers | 25 356 | 93 take another number (distance 1 to 11) |
| device positions | 25 356 | 84 shifted, every one by at most 0.45 um |

* 90 devices are renumbered without moving, 81 move without being
  renumbered, 3 do both; with those, 174 position comments differ (section
  2). A position comment belongs to an instance number, so renumbering
  alone changes which device it describes.
* The 66 renamed internal nets are all multi-label cluster names (2 to 9
  labels) whose `$N`-suffixed label took another suffix: `A|A1|B|Q` <->
  `A|A1|B|Qz1`, `A0|A1|Yz8 -> A0|A1|Yz10 -> A0|A1|Yz9 -> A0|A1|Yz8`,
  `D|Yz76 -> D|Yz77 -> D|Yz78 -> D|Yz79 -> D|Yz76`. None of the 95
  single-label names moved. These are the leaf cells' own pin labels, which
  the extractor joins into cluster names (`make-netlist.py`, transform 1);
  the suffix is the extractor's numbering, not a label, and it moved with
  the layout as the anonymous numbers did. Nothing outside the netlist body
  names them: decks are assembled on the ports of `trng_whole.sim.ports.json`,
  and `sim/post-layout-whole-block/*.py`, `analysis/*.py` and
  `sim/tests/*.py` contain cluster names only in a docstring example and in
  test fixtures.

So the difference is numbering -- anonymous net numbers, label suffixes,
instance numbers -- plus 84 sub-micron shifts of device position, which the
netlist records in comments only.

### 4. Limits of this finding

* It covers the connectivity netlist, which carries no parasitics by
  construction. The current layout is not the old one: 84 devices sit up to
  0.45 um elsewhere, and any change to wires is invisible here. Whether the
  committed evidence built on this layout (IR, PEX, the signoff items) still
  describes the current one is not a question #976 asks.
* With named internal nets fixed by name, the two graphs are **not**
  isomorphic (the 66 renamed nets): same circuit, not same file. A consumer
  that named internal nets would see a difference.
* Related, and not fixed here: `make-requests.py` stamps
  `trng_whole_gds_sha256` in the `plan` it writes from the current GDS,
  while inlining the netlist derived from the old one, so a request
  generated today pairs one GDS hash with another GDS's netlist.

## Why no `klayout-tools` issue

The issue asks for a generic tool issue if this were an extractor gap. It is
not one: the input changed. `klt extract` reproduced the committed bytes
exactly from the producing GDS on this host, and the differences on the
current GDS are those of a different layout. Anonymous `$N` numbering is
already documented as non-contract (klayout-tools#1063, #1072), and the
layout side already gates its own check on the raw extract for that reason
(`ba6a58fe`, `layout/bin/verify-whole.py`).

## What changed in the tooling (this change)

1. **`make-netlist.py` records the producing GDS.** `PRODUCING_GDS_SHA256`
   sits next to `PRODUCING_KLT_VERSION`: the committed netlist and port map
   were extracted from GDS `af2f8dfe…` by klt `0.9.1.dev102+gef1ec19c95f6`.
2. **`--check` diagnoses a differing netlist by the GDS on disk**
   (`mismatch_diagnosis`). A GDS sha other than the recorded one is the
   layout change: the message names both hashes and the GDS path, exits 1,
   and neither blames the klt build nor sends the reader to re-run `-o` and
   re-pin (the text is in section 1). The recorded sha keeps the klt-build
   diagnosis of `records/20261113-ports-order-klt-build.md` unchanged. A GDS
   that cannot be read is not a GDS shown to have moved, so it takes the
   klt-build diagnosis too.
3. **The docstring, the `PRODUCING_*` comment and `README.md` no longer say
   `--check` passes under the producing build.** It does so only on that
   GDS; on the current tree it exits 1 naming the GDS change.
4. **`test_make_netlist.py`** covers both diagnoses with the extractor
   stubbed: `test_check_names_moved_gds` (exit 1, both hashes, the GDS
   named, none of the klt-build wording) and
   `test_check_keeps_klt_build_diagnosis_on_producing_gds` (the #478 text
   unchanged, also for an unreadable GDS). `test_check_uses_committed_archive`
   now pins the producing GDS, so it no longer depends on which GDS the
   runner has on disk.

## Not performed

* No `klt sim`, no ngspice, no batch submission. Four local single-unit
  `klt extract` runs under the producing build, 27 to 35 s each (the current
  GDS twice: before and after the message's last wording change).
* `trng_whole.sim.spice.gz`, `trng_whole.sim.ports.json` and every existing
  record are unedited.
* No klt pin moved (#366, #372); no campaign (#307, #431) was re-run.
