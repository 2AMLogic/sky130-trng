#!/usr/bin/env python3
"""Unit test for ``layout/bin/pex-netlist.py``'s netlist rewrite.

Standalone script, following ``design/test_pdk_search.py``'s and
``design/test_netlist_erc.py``'s "run it directly" convention -- there is no
pytest suite in this repository:

    python3 layout/test_pex_netlist.py

Pure Python: no ``klt``, no KLayout, no PDK install, no ngspice, no GDS.
Everything here runs in any environment, which is why it is on this repo's
PR-blocking CI path while the real extraction is not.

Why this exists. ``layout/bin/pex-netlist.py`` turns an extracted netlist
into something ngspice will run, and every step it takes could silently
produce a *plausible but wrong* netlist -- a merged pair of nets, a device
scaled by 1e-6, a terminal on the wrong node -- whose simulation would
converge and report numbers with no error anywhere. ``--check``'s
byte-for-byte rebuild proves the committed library matches what the script
produces today; it cannot prove the script produces the right thing. This
test covers that half:

- the device-card CONTRACT is asserted, not assumed: `klt extract --pdk`
  already writes subcircuit calls on the PDK's own devices with unitless
  geometry, and the build must reject an ``M`` card, an undeclared model, or
  a unit-suffixed geometry value rather than pass any of them through (the
  "silently 1e-6 off" and "bound to the wrong device" cases)
- the joined-net rename is applied to the hub node AND to the per-terminal
  ``__tN`` leg nodes' prefixes, and is rejected if it would merge two nets
  (the "two nets became one" case)
- an extractor-joined name with no declared alias is an error, never a
  pass-through (the "new cell shape silently ships unrenamed" case)
- the wrapper's port order is the design's, its inner instance's port order
  is the extractor's, and a declared port the extraction does not have is an
  error (the "terminals on the wrong node" case)
- R and C element values are passed through untouched
- the ``+``-line fold shared by every SPICE reader (issue #470) keeps a
  continuation that follows a comment or a blank line, accepts an indented
  ``+`` and refuses one with no card before it, and the header-only readers
  (``fold_header``) follow the same rules
- ``--check``'s report comparison canonicalizes the extractor's OWN net
  numbering (issue #93) -- an anonymous net relabelled ``\\$3`` -> ``\\$4``
  by a different ``klt`` build, or a permuted ``net_id``, is not verdict
  drift, while any change to an R, a C, a count, a terminal or a connection
  still is (the "a cosmetic upstream relabel reads as a failed
  reproducibility gate" case, and its far more dangerous inverse, "a real
  parasitic change hides inside a canonicalization that is too eager")
- the COMMITTED descriptors' port aliases agree with the LVS record beside
  each cell's GDS (issue #942) -- ``--check`` proves the library matches the
  descriptor and nothing proved the descriptor was right, so after the #181
  regeneration four of sampler_core's six sampler-output aliases went stale
  and the stale library reproduced itself byte for byte, green, with
  ``raw_bit``/``raw_valid``/``ring_bit1``/``ring_bit2`` wired to the wrong
  samplers. Every committed ``layout/**/pex.json`` is compared through
  ``layout/bin/_pex_aliases.py`` (the same function ``pex-netlist.py`` now
  refuses on before extracting anything), with in-memory negative controls
  for each failure shape and a drive through the real ``main()`` proving a
  disagreeing descriptor is refused before ``klt`` is ever invoked

Where the code under test lives. The rewrite helpers ``pex-netlist.py``
calls (``rewrite_cell`` and friends) are ``layout/bin/_pex_rewrite.py``
(issue #638), and its ``klt``-free pure half (``canonical_parasitics``,
``wrapper_lines``, ``library_header``, ``descriptor_path``,
``compare_report``, ``anonymous_base``) is the library
``layout/bin/pex_netlist_lib.py`` (issue #834), both imported by name here
-- no top-level ``importlib.util`` loader executes the hyphenated entry
point. The last group is the library seam itself: it pins that the library
imports nothing but the stdlib plus ``BuildError`` and ``REPO_ROOT`` from
``_klt_common`` (no ``klayout``, no ``klt`` driver, no ``subprocess`` of
its own), and that ``pex-netlist.py`` imports exactly the four functions it
calls, each as the *same object* -- a copied-back fork would pass every
behavioural check above and still drift. The one remaining loader in this
file loads the entry point for exactly that identity check and nothing
else.
"""

from __future__ import annotations

import contextlib
import copy
import functools
import io
import json
import re
import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_REPO_ROOT = _HERE.parent
sys.path.insert(0, str(_REPO_ROOT / "design"))
sys.path.insert(0, str(_HERE / "bin"))
from _klt_common import REPO_ROOT, BuildError  # noqa: E402
from _test_check import Checker, imports_of, load_entry_point  # noqa: E402
import _pex_aliases as pa  # noqa: E402
import _pex_rewrite as rw  # noqa: E402
import compose_whole_lib as cw  # noqa: E402
import pex_netlist_lib as pex  # noqa: E402
import verify_whole_lib as V  # noqa: E402

_ENTRY_POINT = _HERE / "bin" / "pex-netlist.py"

_checker = Checker()
_check = _checker.check
_raises = functools.partial(_checker.raises, exc_type=BuildError)

MODELS = ["sky130_fd_pr__nfet_01v8", "sky130_fd_pr__pfet_01v8"]

#: A minimal stand-in for a two-pass-composed cell's extracted netlist: one
#: joined net (pin label + net label on one physical net), one $-indexed
#: unnamed net, a continuation line, a star of leg resistors and a
#: net-to-substrate capacitor. Shaped exactly like layout/pex/raw/*.pex.spice.
SAMPLE = r"""* extracted by klt extract --deck sky130
* parasitic model (--parasitics):
* - resistance: single lumped series resistance per net

* cell demo
* pin a
* pin mnt_g,vddr
* pin y
.SUBCKT demo a mnt_g|vddr y
* device instance $1 r0 *1 1.42,0.21 nfet
X$1 y__t0 a__t0 \$3__t0 mnt_g\x7cvddr__t2 sky130_fd_pr__nfet_01v8 L=2
+ W=0.42 AS=0.1764 AD=0.1764 PS=1.68 PD=1.68
* device instance a_t0 r0 *1 0,0
Ra_t0 a__t0 a 244.0639
* device instance mnt_g_vddr_t2 r0 *1 0,0
Rmnt_g_vddr_t2 mnt_g\x7cvddr__t2 mnt_g|vddr 51.1138625327
* device instance y r0 *1 0,0
Cy y vsubs 6.03733e-16
* device instance vsubs_dctie r0 *1 0,0
Rvsubs_dctie vsubs 0 1e+12
.ENDS demo
"""

ALIASES = {"mnt_g|vddr": "vddr"}


def _rewrite(text: str = SAMPLE, aliases: dict | None = None):
    return rw.rewrite_cell(
        text,
        core_name="demo__core",
        aliases=ALIASES if aliases is None else aliases,
        expected_models=MODELS,
    )


# --------------------------------------------------------------------------
# geometry: unit suffixes vs. .option scale=1u
# --------------------------------------------------------------------------


def check_device_card_contract() -> None:
    """`klt extract --pdk`'s written form is asserted, never assumed."""
    good = (
        "X$1 d g s b sky130_fd_pr__nfet_01v8 L=2 W=0.42 AS=0.1764 AD=0.1764 "
        "PS=1.68 PD=1.68"
    )
    _check(
        "check_device_card: a conforming X card passes through unchanged",
        rw.check_device_card(good, MODELS) == good,
    )
    _raises(
        "check_device_card: a deck-native M card is an error",
        lambda: rw.check_device_card(
            "M$1 d g s b nfet L=2U W=0.42U", MODELS
        ),
        "is not a subcircuit call",
    )
    _raises(
        "check_device_card: a card too short to carry a model is an error, "
        "not an IndexError",
        lambda: rw.check_device_card("X$1 d g", MODELS),
        "has 3 tokens",
    )
    _raises(
        "check_device_card: an undeclared device model is an error",
        lambda: rw.check_device_card(
            "X$1 d g s b sky130_fd_pr__nfet_01v8_lvt L=2 W=0.42", MODELS
        ),
        "is not in the descriptor's expect_device_models",
    )
    _raises(
        "check_device_card: a unit-suffixed geometry value is an error",
        lambda: rw.check_device_card(
            "X$1 d g s b sky130_fd_pr__nfet_01v8 L=2U W=0.42", MODELS
        ),
        "not a bare unitless number",
    )
    _raises(
        "check_device_card: an unexpected device parameter is an error",
        lambda: rw.check_device_card(
            "X$1 d g s b sky130_fd_pr__nfet_01v8 L=2 SA=0.3", MODELS
        ),
        "unexpected device parameter",
    )


# --------------------------------------------------------------------------
# net renaming
# --------------------------------------------------------------------------


def check_joined_net_rename() -> None:
    lines, ports = _rewrite()
    body = "\n".join(lines)
    _check("rewrite_cell: joined name gone from the port list", ports[1] == "vddr", str(ports))
    _check(
        "rewrite_cell: no '|' or '\\x7c' survives anywhere outside comments",
        not any(
            ("|" in ln or "\\x7c" in ln) for ln in lines if not ln.startswith("*")
        ),
        body,
    )
    _check(
        "rewrite_cell: the escaped leg-node prefix is renamed with its hub",
        "vddr__t2" in body and "mnt_g\\x7cvddr" not in body,
        body,
    )
    _check(
        "rewrite_cell: leg node stays distinct from its hub node",
        "Rmnt_g_vddr_t2 vddr__t2 vddr 51.1138625327" in body,
        body,
    )
    _check(
        "rewrite_cell: '$' never reaches an emitted node or element name",
        not any("$" in ln for ln in lines if not ln.startswith("*")),
        body,
    )


def check_missing_alias_is_an_error() -> None:
    """An unrenamed joined name must never reach the library."""
    _raises(
        "rewrite_cell: joined name with no alias is an error",
        lambda: _rewrite(aliases={}),
        "no net_aliases entry",
    )


def check_prefix_overlapping_aliases_match_longest_key_first() -> None:
    """Issue #638's prefix-order gap: alias keys where one is a strict
    prefix of another must match LONGEST first, whatever order the alias
    map's keys arrive in.

    In sampler_core, ``a|inv_q_y|...|q|y`` (raw_bit) is a strict prefix of
    ``...|q|y$1``..``y$5`` (raw_valid, ring_bit1..4). The pre-#638 library
    builder matched keys in JSON dict order, so an alphabetically sorted
    alias map (``y`` sorts before ``y$1`` -- e.g. after a
    ``json.dumps(..., sort_keys=True)`` regeneration) silently rewrote five
    ports onto ``raw_bitn1``..``raw_bitn5`` with no injectivity collision
    to catch it. The shared renamer is key-order independent."""
    short_key = "a|inv_q_y|q|y"
    long_key = "a|inv_q_y|q|y$1"
    # json.dumps(..., sort_keys=True) order: "y" < "y$1", short key first.
    sorted_order = {short_key: "raw_bit", long_key: "raw_valid"}
    # The order layout/pex-sampler-core/pex.json happens to list: y$5..y$1
    # before y, long key first.
    insertion_order = {long_key: "raw_valid", short_key: "raw_bit"}
    for label, aliases in (("sorted", sorted_order), ("insertion", insertion_order)):
        _check(
            f"canonicalize({label} key order): `...|q|y$1` maps to its own "
            "alias, not the prefix-sharing `...|q|y` entry",
            rw.canonicalize(long_key, aliases) == "raw_valid",
            rw.canonicalize(long_key, aliases),
        )
        _check(
            f"canonicalize({label} key order): a `...|y$1__tN` leg node "
            "rides its own hub",
            rw.canonicalize(long_key + "__t0", aliases) == "raw_valid__t0",
            rw.canonicalize(long_key + "__t0", aliases),
        )
        _check(
            f"canonicalize({label} key order): the shorter `...|q|y` still "
            "maps to its own alias",
            rw.canonicalize(short_key, aliases) == "raw_bit",
            rw.canonicalize(short_key, aliases),
        )
    _check(
        "Renamer: key order never changes a token's rewrite",
        rw.Renamer(sorted_order).token(long_key + "__t2")
        == rw.Renamer(insertion_order).token(long_key + "__t2")
        == "raw_valid__t2",
        "raw_valid__t2",
    )


def check_rename_cannot_merge_two_nets() -> None:
    """Two DISTINCT extractor names must never collapse onto one node.

    The dangerous shape is a cell that carries both a joined name
    (``mnt_g|vddr``) and a separate net already literally called ``vddr``:
    the declared rename would silently make them one node, shorting a gate
    to a rail with no error anywhere downstream. The guard rejects it.
    """
    colliding = SAMPLE.replace("Cy y vsubs", "Cy vddr vsubs")
    _raises(
        "rewrite_cell: a rename that would merge two nets is an error",
        lambda: rw.rewrite_cell(
            colliding, core_name="demo__core", aliases=ALIASES,
            expected_models=MODELS,
        ),
        "renaming would merge two distinct nets",
    )
    # The same source name appearing many times is of course fine -- the
    # guard keys on (rewritten name -> source name), not on occurrences.
    repeated = SAMPLE.replace(
        "Cy y vsubs 6.03733e-16",
        "Cy y vsubs 6.03733e-16\nCv mnt_g|vddr vsubs 1.77e-15",
    )
    lines, _ = rw.rewrite_cell(
        repeated, core_name="demo__core", aliases=ALIASES, expected_models=MODELS
    )
    _check(
        "rewrite_cell: repeated occurrences of one source name are fine",
        "Cv vddr vsubs 1.77e-15" in "\n".join(lines),
        "\n".join(lines),
    )


def check_passthrough_of_parasitic_values() -> None:
    lines, _ = _rewrite()
    body = "\n".join(lines)
    for element in (
        "Ra_t0 a__t0 a 244.0639",
        "Cy y vsubs 6.03733e-16",
        "Rvsubs_dctie vsubs 0 1e+12",
    ):
        _check(f"rewrite_cell: passes through `{element}` untouched", element in body, body)


def check_continuation_lines_are_folded() -> None:
    lines = rw.join_continuations("M$1 a b\n+ c d\nRx 1 2 3\n")
    _check(
        "join_continuations: folds a `+` line into its logical line",
        lines == ["M$1 a b c d", "Rx 1 2 3"],
        str(lines),
    )
    _raises(
        "join_continuations: leading continuation is an error",
        lambda: rw.join_continuations("+ orphan\n"),
        "starts with a continuation line",
    )


#: Issue #470's edge shapes, as physical lines. Before #470 the shared folder
#: folded a `+` line onto a comment above it (``p3`` lost) or onto a blank
#: one, and left an indented ``+`` as a line of its own; every header-only
#: reader carried a private loop that lost the tokens outright. None of the
#: 163 tracked ``*.spice`` files has one of these shapes (awk pass over
#: ``git ls-files '*.spice'`` at ``773f548b``, 2026-12-24), so nothing
#: recorded is wrong; this is a forward-looking guard.
_CONTINUATION_EDGE_CASES = (
    ("a `+` line after a comment folds onto the card before it; the comment stays",
     ".subckt a p1 p2\n* note\n+ p3\n", [".subckt a p1 p2 p3", "* note"]),
    ("a `+` line after a blank line folds onto the card before it; the blank stays",
     ".subckt a p1\n\n+ p2\n", [".subckt a p1 p2", ""]),
    ("an indented `+` line folds onto the card before it",
     ".subckt a p1\n  + p2\n", [".subckt a p1 p2"]),
    ("a `+` chain folds onto one card, indented or not",
     "X1 a b\n+ c d\n  + e f\nR1 a b 1\n", ["X1 a b c d e f", "R1 a b 1"]),
)

#: The production readers #470 moved onto the shared fold, each with the
#: names it must take from ``_pex_rewrite``: a whole-text fold is
#: ``join_continuations``, a ``.subckt`` header read is ``fold_header``.
_FOLD_CONSUMERS = {
    "layout/bin/compose_whole_lib.py": {"join_continuations", "fold_header"},
    "layout/bin/verify_whole_lib.py": {"join_continuations", "fold_header"},
    "sim/post-layout-whole-block/check-bin-coverage.py": {"join_continuations"},
    "sim/post-layout-whole-block/make-netlist.py": {"fold_header"},
    "sim/post-layout-whole-block/make-requests.py": {"fold_header"},
}

#: a ``.subckt`` header whose port list continues on a ``+`` line after a
#: comment: the shape every private header loop lost a port on
_COMMENT_SPLIT_XSCHEM = (
    ".subckt s a b\n* note\n+ c\n*.ipin a\n*.ipin b\n*.ipin c\n.ends s\n")
_COMMENT_SPLIT_KLT = ".SUBCKT top a b\n* note\n+ c\n.ends top\n"


def check_continuation_edge_cases() -> None:
    """Issue #470: the three rules every ``+`` fold in the repo now shares --
    a ``+`` line joins the last card before it that is neither blank nor a
    ``*`` comment, a ``+`` line with no such card is an error, and leading
    whitespace before the ``+`` is accepted -- plus the header-only read
    ``fold_header`` that follows them for the callers which rewrite only a
    ``.subckt`` header and need the index where it ends."""
    for label, text, expected in _CONTINUATION_EDGE_CASES:
        lines = rw.join_continuations(text)
        _check(f"join_continuations: {label}", lines == expected, str(lines))
    for label, text in (
        ("leading", "+ orphan\n"),
        ("comment-separated", "* note\n+ p3\n"),
        ("blank-separated", "\n\n+ p2\n"),
    ):
        _raises(f"join_continuations: a {label} `+` line has no card to fold onto and is an error",
                lambda text=text: rw.join_continuations(text), "no card before it")

    header = [".subckt a p1 p2", "* note", "+ p3", "X1 a p1 p2 p3 d"]
    tokens, end = rw.fold_header(header, 0)
    _check("fold_header: a header whose `+` line follows a comment reads whole, and ends after that line",
           (tokens, end) == ([".subckt", "a", "p1", "p2", "p3"], 3), (tokens, end))
    _check("fold_header: the caller's lines are left as they were",
           header == [".subckt a p1 p2", "* note", "+ p3", "X1 a p1 p2 p3 d"], header)
    tokens, end = rw.fold_header(["* preamble", "", ".subckt a p1", "  + p2", ".ends a"], 2)
    _check("fold_header: leading whitespace before the `+` is accepted; the end index is into the caller's lines",
           (tokens, end) == ([".subckt", "a", "p1", "p2"], 4), (tokens, end))
    tokens, end = rw.fold_header([".subckt a p1 p2", "", ".ends a"], 0)
    _check("fold_header: a header with no `+` line ends at the next line, blank or not",
           (tokens, end) == ([".subckt", "a", "p1", "p2"], 1), (tokens, end))
    _raises("fold_header: a `+` line with no card before it is an error",
            lambda: rw.fold_header(["+ p3"], 0), "no card before it")
    _raises("fold_header: a continuation line is not where a card starts",
            lambda: rw.fold_header([".subckt a", "+ b"], 1), "no card before it")
    _raises("fold_header: a comment line is not a header, `+` line after it or not",
            lambda: rw.fold_header(["* note", "+ p3"], 0), "not the start of a card")
    _raises("fold_header: a blank line is not a header",
            lambda: rw.fold_header([".subckt a", "", "+ b"], 1), "not the start of a card")


def check_spice_readers_take_the_shared_fold() -> None:
    """Issue #470's regression guard on the consumers: each reader that used
    to carry a private ``+`` loop reaches the shared fold instead, and the
    layout/bin pair keep the tokens theirs dropped. #881's guard
    (``test_klt_common.py``) only catches a ``def join_continuations`` fork;
    none of these sites was one, which is how they outlived it."""
    for rel, needed in _FOLD_CONSUMERS.items():
        _, taken = imports_of(_REPO_ROOT / rel)
        _check(f"{rel} takes its `+` fold from _pex_rewrite, not a loop of its own",
               needed <= taken.get("_pex_rewrite", set()),
               sorted(taken.get("_pex_rewrite", set())))
    pins = cw.parse_spice_pins(_COMMENT_SPLIT_XSCHEM, "s")
    _check("parse_spice_pins: a port on a `+` line after a comment is kept",
           [p["name"] for p in pins] == ["a", "b", "c"], pins)
    pins = V.top_pins(_COMMENT_SPLIT_KLT, "top")
    _check("top_pins: a pin on a `+` line after a comment is kept",
           pins == ["a", "b", "c"], pins)
    _raises("top_pins: a missing .SUBCKT is still the caller's own VerifyError",
            lambda: V.top_pins(".SUBCKT other a\n.ends other\n", "top"),
            ".SUBCKT top not found", exc_type=V.VerifyError)
    circuits = cw.parse_spice_hierarchy(_COMMENT_SPLIT_XSCHEM)
    _check("parse_spice_hierarchy: a port on a `+` line after a comment is kept",
           circuits["s"]["ports"] == ["a", "b", "c"], circuits)
    _raises("parse_spice_hierarchy: a `+` line with no card before it is an error",
            lambda: cw.parse_spice_hierarchy("+ orphan\n.subckt s a\n.ends s\n"),
            "no card before it")


def check_unknown_element_card_is_an_error() -> None:
    """Silently dropping an element the extractor emitted is unacceptable."""
    with_diode = SAMPLE.replace("Cy y vsubs 6.03733e-16", "Dpar y vsubs dmodel")
    _raises(
        "rewrite_cell: an unhandled element card is an error",
        lambda: _rewrite(with_diode),
        "unhandled element card",
    )


# --------------------------------------------------------------------------
# the design-port-order wrapper
# --------------------------------------------------------------------------


def check_wrapper_port_order() -> None:
    core_ports = ["a", "vddr", "vss", "ny", "py", "y"]
    cell = {"name": "demo_pex", "ports": ["a", "y", "vddr", "vss"]}
    out = pex.wrapper_lines(cell, "demo_pex__core", core_ports)
    _check(
        "wrapper: .subckt line carries the DESIGN port order",
        ".subckt demo_pex a y vddr vss" in out,
        str(out),
    )
    _check(
        "wrapper: inner instance carries the EXTRACTOR port order",
        "xpex a vddr vss ny py y demo_pex__core" in out,
        str(out),
    )
    _check(
        "wrapper: promoted-internal pins are named in a comment",
        any("ny, py" in line for line in out),
        str(out),
    )
    _raises(
        "wrapper: a declared port the layout does not have is an error",
        lambda: pex.wrapper_lines(
            {"name": "demo_pex", "ports": ["a", "y", "vddr", "vss", "nope"]},
            "demo_pex__core",
            core_ports,
        ),
        "are not pins of the extracted cell",
    )


# --------------------------------------------------------------------------
# canonicalizing the extractor's own net numbering (issue #93)
# --------------------------------------------------------------------------

#: An extraction report's `parasitics` block for a two-device cell with one
#: named net (`y`) and one extractor-anonymous net (`\$3`), shaped exactly
#: like layout/pex/reports/*.extract.json's. `_renumbered()` below produces
#: the SAME cell as a different klt build spells it: the anonymous net is
#: `\$4`, and every net_id is permuted. That is the whole of the drift
#: measured on this repo's ro_nand2 cells in issue #93.
PARASITICS = {
    "r_count": 4,
    "c_count": 2,
    "total_resistance_ohm": 100.0,
    "total_capacitance_ff": 1.5,
    "substrate_dc_tie": {"resistance_ohm": 1e12},
    "nets": [
        {
            "net": "\\$3",
            "net_id": 3,
            "resistance_ohm": 25.6,
            "capacitance_ff": 0.115618,
            "hub_net": "\\$3",
            "rc_model": "lumped",
            "terminals": [
                {"device": "$2", "terminal": "D", "leg_net": "\\$3__t0",
                 "resistance_ohm": 12.8},
                {"device": "$3", "terminal": "S", "leg_net": "\\$3__t1",
                 "resistance_ohm": 12.8},
            ],
            "segments": [],
            "coupled": [],
        },
        {
            "net": "y",
            "net_id": 6,
            "resistance_ohm": 74.4,
            "capacitance_ff": 1.384382,
            "hub_net": "y",
            "rc_model": "lumped",
            "terminals": [
                {"device": "$2", "terminal": "S", "leg_net": "y__t0",
                 "resistance_ohm": 74.4},
            ],
            "segments": [],
            "coupled": [{"net": "\\$3", "capacitance_ff": 0.0159, "levels": [[0, 1]]}],
        },
    ],
}


def _renumbered() -> dict:
    """The same cell as a different klt build numbers it."""
    other = copy.deepcopy(PARASITICS)
    anon, named = other["nets"]
    anon["net"] = anon["hub_net"] = "\\$4"
    anon["net_id"] = 4
    for index, terminal in enumerate(anon["terminals"]):
        terminal["leg_net"] = f"\\$4__t{index}"
    named["net_id"] = 2
    named["coupled"][0]["net"] = "\\$4"
    # ...and emits the nets in the new counter's order, not the old one's.
    other["nets"] = [named, anon]
    return other


def check_canonicalization_absorbs_pure_renumbering() -> None:
    left = pex.canonical_parasitics(PARASITICS)
    right = pex.canonical_parasitics(_renumbered())
    _check(
        "canonical_parasitics: a pure \\$3->\\$4 relabel + net_id permutation "
        "compares equal",
        left == right,
        f"{left!r}\n!=\n{right!r}",
    )
    _check(
        "canonical_parasitics: the anonymous net is keyed on its own device "
        "terminals, not on the extractor's counter",
        left["nets"][0]["net"] == "\\$anon($2.D,$3.S)",
        str([n["net"] for n in left["nets"]]),
    )
    _check(
        "canonical_parasitics: net_id is dropped on both sides",
        not any("net_id" in n for n in left["nets"]),
        str(left["nets"]),
    )
    _check(
        "canonical_parasitics: a named net keeps its own name",
        any(n["net"] == "y" for n in left["nets"]),
        str([n["net"] for n in left["nets"]]),
    )
    for field in ("r_count", "c_count", "total_resistance_ohm",
                  "total_capacitance_ff", "substrate_dc_tie"):
        _check(
            f"canonical_parasitics: passes `{field}` through untouched",
            left[field] == PARASITICS[field],
            f"{left[field]!r}",
        )
    _check(
        "compare_report: a pure relabel is not reported as drift",
        pex.compare_report(
            {"parasitics": PARASITICS}, {"parasitics": _renumbered()}, "demo"
        )
        == [],
    )


def _net(parasitics: dict, name: str) -> dict:
    """The net entry called *name*, whatever order the block lists nets in."""
    return next(n for n in parasitics["nets"] if n["net"] == name)


def check_canonicalization_still_sees_real_change() -> None:
    """The dangerous inverse: a real parasitic change must NOT be absorbed."""
    for label, mutate in (
        ("a per-net resistance",
         lambda p: _net(p, "y").update(resistance_ohm=99.9)),
        ("a per-net capacitance",
         lambda p: _net(p, "\\$4").update(capacitance_ff=0.9)),
        ("a total", lambda p: p.update(total_resistance_ohm=101.0)),
        ("a count", lambda p: p.update(r_count=5)),
        ("a coupling value",
         lambda p: _net(p, "y")["coupled"][0].update(capacitance_ff=0.5)),
        ("a coupling partner",
         lambda p: _net(p, "y")["coupled"][0].update(net="vss")),
        ("a terminal's device",
         lambda p: _net(p, "y")["terminals"][0].update(device="$9")),
        ("a terminal's leg resistance",
         lambda p: _net(p, "\\$4")["terminals"][0].update(resistance_ohm=1.0)),
        ("the substrate tie",
         lambda p: p.update(substrate_dc_tie={"resistance_ohm": 1.0})),
        ("a dropped net", lambda p: p["nets"].remove(_net(p, "y"))),
    ):
        changed = _renumbered()
        mutate(changed)
        drift = pex.compare_report(
            {"parasitics": PARASITICS}, {"parasitics": changed}, "demo"
        )
        _check(
            f"compare_report: canonicalization does NOT hide a change to {label}",
            drift != [],
            "no drift reported",
        )
    _check(
        "compare_report: a non-parasitic verdict field is still compared",
        pex.compare_report(
            {"device_count": 6, "parasitics": PARASITICS},
            {"device_count": 7, "parasitics": _renumbered()},
            "demo",
        )
        != [],
    )


def check_canonicalization_cannot_merge_two_nets() -> None:
    """Two anonymous nets that share a structural key must be an error.

    A collision would make two distinct nets compare as one, which is the
    same class of silent failure `rewrite_cell`'s injectivity guard exists
    to prevent -- so it is loud here too rather than "close enough".
    """
    colliding = copy.deepcopy(PARASITICS)
    twin = copy.deepcopy(colliding["nets"][0])
    twin["net"] = twin["hub_net"] = "\\$7"
    colliding["nets"].append(twin)
    _raises(
        "canonical_parasitics: two anonymous nets sharing a structural key is "
        "an error",
        lambda: pex.canonical_parasitics(colliding),
        "share the structural key",
    )
    detached = copy.deepcopy(PARASITICS)
    detached["nets"][0]["terminals"] = []
    _raises(
        "canonical_parasitics: an anonymous net with no terminals is an error",
        lambda: pex.canonical_parasitics(detached),
        "no device terminals",
    )


def check_library_header_names_its_own_descriptor() -> None:
    """The generated banner names the descriptor that was actually invoked.

    Issue #94: ``build_library``'s header used to hardcode the literal
    string ``layout/pex/pex.json`` regardless of which descriptor produced
    the library, so ``layout/pex/sampler_dff_pex.spice`` (built from
    ``pex-sampler.json``) opened with a banner naming the wrong descriptor
    and the wrong ``--check`` command. Covers two distinct descriptor paths
    so a fix that hardcodes a second wrong filename (special-casing one
    path instead of threading the real one through) is caught too.
    """
    for descriptor in ("layout/pex/pex.json", "layout/pex/pex-sampler.json"):
        header = pex.library_header("vsubs", descriptor)
        body = "\n".join(header)
        _check(
            f"library_header({descriptor!r}): names itself in the "
            "'GENERATED by ... from' line",
            f"from {descriptor}." in body,
            body,
        )
        _check(
            f"library_header({descriptor!r}): the quoted --check command "
            "re-checks itself, not a different descriptor",
            f"python3 layout/bin/pex-netlist.py {descriptor} --check" in body,
            body,
        )
        others = {"layout/pex/pex.json", "layout/pex/pex-sampler.json"} - {descriptor}
        for other in others:
            _check(
                f"library_header({descriptor!r}): does not also name {other!r}",
                other not in body,
                body,
            )


def check_descriptor_path_is_not_hardcoded_to_layout_pex() -> None:
    """``main``'s descriptor string is derived from the real path, issue #22.

    ``check_library_header_names_its_own_descriptor`` above covers
    ``library_header`` itself; this covers the caller that used to compute
    the string it passes in. The old ``main`` did
    ``f"layout/pex/{spec_path.name}"`` -- varying only the filename -- so a
    descriptor living in a sibling directory (``layout/pex-ring/pex.json``,
    ``layout/pex-array/pex.json``, or any future ``layout/pex-*/`` directory)
    got a header naming the WRONG directory, silently: the banner's own
    quoted ``--check`` command would re-verify a different descriptor (or
    none at all) than the one that actually built the library.
    """
    repo_root = Path("/repo")
    cases = (
        (repo_root / "layout" / "pex" / "pex.json", "layout/pex/pex.json"),
        (repo_root / "layout" / "pex" / "pex-sampler.json", "layout/pex/pex-sampler.json"),
        (repo_root / "layout" / "pex-ring" / "pex.json", "layout/pex-ring/pex.json"),
        (repo_root / "layout" / "pex-array" / "pex.json", "layout/pex-array/pex.json"),
        (
            repo_root / "layout" / "pex-sampler-dff-assembled" / "pex.json",
            "layout/pex-sampler-dff-assembled/pex.json",
        ),
    )
    for spec_path, expected in cases:
        got = pex.descriptor_path(spec_path, repo_root=repo_root)
        _check(
            f"descriptor_path({spec_path}) -> {expected!r}",
            got == expected,
            got,
        )


def check_anonymous_base() -> None:
    for name, expected in (
        ("\\$3", "\\$3"),
        ("\\$3__t0", "\\$3"),
        ("$12", "$12"),
        ("$12__t7", "$12"),
        ("a", None),
        ("a__t0", None),
        ("vsubs", None),
        ("mnab_y|mpa_y|mpb_y|y", None),
        ("n3", None),
    ):
        _check(
            f"anonymous_base({name!r}) -> {expected!r}",
            pex.anonymous_base(name) == expected,
            repr(pex.anonymous_base(name)),
        )


def check_the_extracted_netlist_rewriters_live_in_one_place() -> None:
    """Issue #638's regression guard: the extracted-netlist rewrite helpers
    live in ``layout/bin/_pex_rewrite.py`` and must not grow back as
    per-script forks in ``layout/bin/pex-netlist.py``,
    ``layout/bin/pex_netlist_lib.py`` or
    ``sim/pex-sampler-core/harness/pex-measure.py`` -- the two copies #638
    consolidated had each silently dropped one of the other's corruption
    guards. A docstring may name the helpers; a ``def`` or ``class`` may
    not, and the re-export ``import`` in pex-netlist.py is not a fork."""
    bin_dir = Path(__file__).resolve().parent / "bin"
    shared = (bin_dir / "_pex_rewrite.py").read_text()
    for name in ("join_continuations", "canonicalize", "sanitize",
                 "check_device_card", "rename_card", "rewrite_cell",
                 "rewrite_standalone"):
        _check(f"_pex_rewrite.py defines {name}()",
               re.search(rf"^def {name}\(", shared, re.M) is not None)
    _check("_pex_rewrite.py defines the Renamer class",
           re.search(r"^class Renamer\b", shared, re.M) is not None)
    fork = re.compile(
        r"^(?:def (?:join_continuations|canonicalize|sanitize|check_device_card"
        r"|rename_card|rewrite_cell|rewrite_standalone)\b|class Renamer\b)",
        re.M,
    )
    harness = (_REPO_ROOT / "sim" / "pex-sampler-core" / "harness"
               / "pex-measure.py").read_text()
    for label, text in (
        ("pex-netlist.py", (bin_dir / "pex-netlist.py").read_text()),
        ("pex_netlist_lib.py", (bin_dir / "pex_netlist_lib.py").read_text()),
        ("pex-measure.py", harness),
    ):
        hit = fork.search(text)
        _check(f"{label} carries no local fork of the rewrite helpers",
               hit is None, hit.group(0) if hit else None)
    # Negative controls, so the regex is shown able to fail: the caught
    # shapes are the forks #638 deleted; prose and re-export imports must
    # stay silent.
    _check("the fork regex catches a copied helper def",
           fork.search("def sanitize(name: str) -> str:\n"
                       "    return name.replace('\\\\', '')\n") is not None)
    _check("the fork regex catches a copied Renamer class",
           fork.search("class Renamer:\n    pass\n") is not None)
    _check("the fork regex stays silent on a prose mention",
           fork.search("# join_continuations and sanitize live in "
                       "_pex_rewrite.py\n") is None)
    _check("the fork regex stays silent on the re-export import",
           fork.search("from _pex_rewrite import sanitize, canonicalize"
                       "  # noqa: F401\n") is None)


# --------------------------------------------------------------------------
# port aliases vs. the LVS record (issue #942)
# --------------------------------------------------------------------------

#: A minimal stand-in for sampler_core's own shape, the one #942 is about: a
#: repeated leaf cell whose output net carries the identical joined label in
#: every instance, so the extractor disambiguates it with ``$N`` and only the
#: LVS record can say which ``$N`` is which port. Two outputs suffice to show
#: a swap; the committed descriptor is exercised by the scan below.
_CELL = {
    "name": "demo_pex",
    "gds": "../demo/demo.gds",
    "ports": ["d", "out_a", "out_b", "vdd", "vss"],
    "net_aliases": {
        "a|b|inv_q_y|q|y": "out_a",
        "a|b|inv_q_y|q|y$1": "out_b",
        "a|d|tg_d_a": "d",
        # an internal net given a testbench-friendly name of the descriptor's
        # own choosing -- not a port, so not a wiring claim, so not checked
        "a|g_y|n1|y": "sig_n1",
    },
}
_LVS = {
    "status": "match",
    "net_correspondence": [
        {"layout": "A|B|INV_Q_Y|Q|Y", "reference": "OUT_A", "pin": True},
        {"layout": "A|B|INV_Q_Y|Q|Y$1", "reference": "OUT_B", "pin": True},
        {"layout": "A|D|TG_D_A", "reference": "D", "pin": True},
        {"layout": "A|G_Y|N1|Y", "reference": "N1", "pin": False},
        {"layout": "VDD", "reference": "VDD", "pin": True},
        {"layout": "VSS", "reference": "VSS", "pin": True},
    ],
}

OUTPUTS = ("raw_bit", "raw_valid", "ring_bit1", "ring_bit2", "ring_bit3", "ring_bit4")


def _disagreements(cell: dict, lvs) -> list[str]:
    return pa.output_alias_disagreements(cell, lvs, label="demo_pex")


def check_port_aliases_agree_with_the_lvs_record() -> None:
    """Issue #942: the committed descriptors assign every port to the net the
    LVS record beside its GDS assigns to that port -- in both directions."""
    descriptors = sorted((_REPO_ROOT / "layout").rglob("pex.json"),
                         key=lambda d: d.relative_to(_REPO_ROOT).as_posix())
    # five committed descriptors, plus the issue #921 G+X candidate's (derived
    # from pex-sampler-core's by layout/bin/variant-cells.py; its LVS record is
    # layout/sampler_core_min/lvs.json, so the same both-directions check applies)
    _check("port aliases: the descriptor set this check covers is the six committed ones",
           [d.relative_to(_REPO_ROOT).as_posix() for d in descriptors] == [
               "layout/pex-array/pex.json", "layout/pex-ring/pex.json",
               "layout/pex-sampler-core-min/pex.json",
               "layout/pex-sampler-core/pex.json",
               "layout/pex-sampler-dff-assembled/pex.json", "layout/pex/pex.json"],
           str(descriptors))
    for spec in descriptors:
        problems = pa.descriptor_disagreements(spec)
        _check(f"port aliases: {spec.relative_to(_REPO_ROOT).as_posix()} agrees with the "
               "LVS record beside each cell's GDS", problems == [], "\n".join(problems))
    # The scan is not vacuous: sampler_core's six outputs are the aliases the
    # issue is about, and the record they are checked against is the match.
    core = json.loads((_REPO_ROOT / "layout/pex-sampler-core/pex.json").read_text())
    aliases = core["cells"][0]["net_aliases"]
    ports = core["cells"][0]["ports"]
    outputs = {v: k for k, v in aliases.items() if v in ports and v in OUTPUTS}
    _check("port aliases: sampler_core aliases all six sampler outputs",
           sorted(outputs) == sorted(OUTPUTS), str(sorted(outputs)))
    _check("port aliases: the six differ only by the extractor's $N suffix",
           len({k.rsplit("$", 1)[0] for k in outputs.values()}) == 1, str(outputs.values()))
    lvs = json.loads(pa.lvs_record_for(
        _REPO_ROOT / "layout/pex-sampler-core/pex.json", core["cells"][0]["gds"]).read_text())
    _check("port aliases: sampler_core's LVS record is a 152/152-net match",
           lvs["status"] == "match" and lvs["counts"]["nets"]["matched"] == 152,
           f"{lvs['status']} {lvs['counts']['nets']}")


def check_port_alias_disagreements_negative_controls() -> None:
    """Each way a descriptor can drift from its LVS record is one named line."""
    _check("port aliases: a consistent descriptor and record disagree nowhere",
           _disagreements(_CELL, _LVS) == [], str(_disagreements(_CELL, _LVS)))
    swapped = copy.deepcopy(_CELL)
    swapped["net_aliases"]["a|b|inv_q_y|q|y"], swapped["net_aliases"]["a|b|inv_q_y|q|y$1"] = (
        "out_b", "out_a")
    lines = _disagreements(swapped, _LVS)
    _check("port aliases: two outputs aliased to swapped nets is an error (the #942 shape)",
           len(lines) == 4, "\n".join(lines))
    _check("port aliases: the error names the alias, the port and the record's own answer",
           any("'a|b|inv_q_y|q|y'" in ln and "to port 'out_b'" in ln and "'OUT_A'" in ln
               for ln in lines), "\n".join(lines))
    _check("port aliases: the reverse direction names the LVS pin the descriptor mis-assigns",
           any("LVS pin 'A|B|INV_Q_Y|Q|Y' is port 'OUT_A'" in ln for ln in lines),
           "\n".join(lines))
    missing = copy.deepcopy(_CELL)
    del missing["net_aliases"]["a|b|inv_q_y|q|y$1"]
    lines = _disagreements(missing, _LVS)
    _check("port aliases: a joined LVS pin with no alias entry is an error",
           lines == ["demo_pex: LVS pin 'A|B|INV_Q_Y|Q|Y$1' is port 'OUT_B', which the "
                     "descriptor does not alias to it"], "\n".join(lines))
    renamed = copy.deepcopy(_CELL)
    del renamed["net_aliases"]["a|b|inv_q_y|q|y$1"]
    renamed["net_aliases"]["a|b|inv_q_y|q|y$7"] = "out_b"
    lines = _disagreements(renamed, _LVS)
    _check("port aliases: an alias keyed on a net the record does not have is an error, "
           "and the pin it orphaned is named too",
           lines == ["demo_pex: aliases 'a|b|inv_q_y|q|y$7' to port 'out_b', but the LVS "
                     "record has no net by that name",
                     "demo_pex: LVS pin 'A|B|INV_Q_Y|Q|Y$1' is port 'OUT_B', which the "
                     "descriptor does not alias to it"], "\n".join(lines))
    unaliased = copy.deepcopy(_CELL)
    unaliased["net_aliases"]["a|d|tg_d_a"] = "d_alias"
    lines = _disagreements(unaliased, _LVS)
    _check("port aliases: a joined pin aliased to a name that is not its port is an error",
           lines == ["demo_pex: LVS pin 'A|D|TG_D_A' is port 'D', which the descriptor "
                     "does not alias to it"], "\n".join(lines))
    # What must NOT be flagged: the descriptor's own names for internal nets
    # (every committed descriptor has them), and the record's upper-casing.
    _check("port aliases: an internal net's chosen name is not a wiring claim",
           not any("sig_n1" in ln or "N1" in ln for ln in _disagreements(_CELL, _LVS)),
           str(_disagreements(_CELL, _LVS)))
    _check("port aliases: an unjoined pin (vdd, vss) needs no alias -- the extractor "
           "already names it",
           not any("VDD" in ln or "VSS" in ln for ln in _disagreements(_CELL, _LVS)),
           str(_disagreements(_CELL, _LVS)))
    _check("port aliases: comparison is case-insensitive, as klt lvs upper-cases both sides",
           _disagreements(_CELL, {**_LVS, "net_correspondence": [
               {**e, "layout": e["layout"].lower(), "reference": e["reference"].lower()}
               for e in _LVS["net_correspondence"]]}) == [])
    for label, lvs in (
        ("a missing LVS record", None),
        ("a non-matching LVS record", {**_LVS, "status": "mismatch"}),
        ("an LVS record with no correspondence", {"status": "match"}),
        ("an LVS record whose correspondence is empty", {"status": "match", "net_correspondence": []}),
    ):
        lines = _disagreements(_CELL, lvs)
        _check(f"port aliases: {label} refuses rather than passing vacuously",
               len(lines) == 1, str(lines))
    # the scan resolves the record next to each cell's own GDS, per cell
    _check("port aliases: lvs_record_for resolves beside the cell's GDS, not the descriptor",
           pa.lvs_record_for(Path("/r/layout/pex-x/pex.json"), "../demo/demo.gds")
           == Path("/r/layout/demo/lvs.json"))


def _tmp_descriptor(root: Path, *, stale: bool) -> Path:
    """A descriptor under *root* whose sibling LVS record it agrees or disagrees with."""
    (root / "pex-x").mkdir()
    (root / "demo").mkdir()
    cell = copy.deepcopy(_CELL)
    if stale:
        cell["net_aliases"]["a|b|inv_q_y|q|y"], cell["net_aliases"]["a|b|inv_q_y|q|y$1"] = (
            "out_b", "out_a")
    spec = {"pdk": {"variant": "sky130A", "deck": "sky130"}, "library": "demo_pex.spice",
            "deck_scale": "1u", "expect_device_models": ["sky130_fd_pr__nfet_01v8"],
            "substrate_net": "vsubs", "cells": [cell]}
    (root / "pex-x" / "pex.json").write_text(json.dumps(spec, indent=2) + "\n")
    (root / "demo" / "lvs.json").write_text(json.dumps(_LVS, indent=2) + "\n")
    return root / "pex-x" / "pex.json"


class _KltReached(Exception):
    """Raised by the stand-in run_klt: the alias gate let the descriptor through."""


def check_pex_netlist_refuses_a_stale_alias_table() -> None:
    """Issue #942's structural fix, driven through the real ``main()``: a
    descriptor that disagrees with its LVS record is exit 1 BEFORE any
    extraction, and a consistent one reaches ``klt``. The committed library
    was once regenerated from a stale table by this very entry point."""
    entry = load_entry_point(_ENTRY_POINT, "pex_netlist_entry_alias_gate")
    calls: list[list[str]] = []

    def fake_klt(argv, env=None, cwd=None):
        calls.append(list(argv))
        raise _KltReached

    entry.run_klt = fake_klt
    # descriptor_path() requires the descriptor under the repo root (the same
    # constraint sim/sampler-core-sizing-study/test_study.py notes for its
    # in-repo temp library); the directory is removed before this returns.
    for mode in ([], ["--check"]):
        with tempfile.TemporaryDirectory(prefix=".pex-alias-test-", dir=_REPO_ROOT) as td:
            spec = _tmp_descriptor(Path(td), stale=True)
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = entry.main([str(spec), *mode])
            _check(f"pex-netlist.py {' '.join(mode) or 'regenerate'}: a descriptor that "
                   "disagrees with its LVS record exits 1", rc == 1, f"rc={rc}\n{err.getvalue()}")
            _check(f"pex-netlist.py {' '.join(mode) or 'regenerate'}: the refusal names the "
                   "record's own assignment",
                   "to port 'out_b', but the LVS record assigns that net to 'OUT_A'" in err.getvalue(),
                   err.getvalue())
            _check(f"pex-netlist.py {' '.join(mode) or 'regenerate'}: no klt was run on a "
                   "refused descriptor", calls == [], str(calls))
    with tempfile.TemporaryDirectory(prefix=".pex-alias-test-", dir=_REPO_ROOT) as td:
        spec = _tmp_descriptor(Path(td), stale=False)
        err = io.StringIO()
        try:
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                entry.main([str(spec), "--check"])
        except _KltReached:
            reached = True
        else:
            reached = False
        _check("pex-netlist.py --check: a consistent descriptor passes the alias gate "
               "and reaches klt extract", reached and len(calls) == 1 and calls[0][0] == "extract",
               f"reached={reached} calls={calls}\n{err.getvalue()}")
    # The real run_klt is untouched for every other importer of the entry point.
    fresh = load_entry_point(_ENTRY_POINT, "pex_netlist_entry_alias_gate_fresh")
    _check("pex-netlist.py: the stand-in above patched a private copy, not the module",
           fresh.run_klt is not fake_klt and fresh.run_klt.__name__ == "run_klt")
    _, taken = imports_of(_ENTRY_POINT)
    _check("pex-netlist.py takes descriptor_disagreements from _pex_aliases (no local fork)",
           taken.get("_pex_aliases") == {"descriptor_disagreements"},
           sorted(taken.get("_pex_aliases", set())))
    roots, _ = imports_of(_HERE / "bin" / "_pex_aliases.py")
    _check("_pex_aliases.py is klt-free and PDK-free like the library half it checks for",
           roots <= {"__future__", "json", "pathlib"}, sorted(roots))


# --------------------------------------------------------------------------
# the library seam (issue #834)
# --------------------------------------------------------------------------

#: The contracted pure surface of ``pex_netlist_lib`` (issue #834): its six
#: public functions. A function added to the library but not listed here
#: fails the seam check.
_LIB_SURFACE = (
    "anonymous_base",
    "canonical_parasitics",
    "compare_report",
    "descriptor_path",
    "library_header",
    "wrapper_lines",
)

#: What ``pex-netlist.py`` takes from the library: the functions its driver
#: calls, not a mirror of the whole surface (issue #1017).
_ENTRY_TAKES = {
    "compare_report",
    "descriptor_path",
    "library_header",
    "wrapper_lines",
}

#: Every import root the pure library may have: the stdlib ``re``/``Path``
#: work plus ``BuildError`` and ``REPO_ROOT`` from ``_klt_common`` -- never
#: ``klayout``, never a ``klt`` driver, no ``subprocess`` of its own.
_LIB_IMPORT_ROOTS = {"__future__", "re", "sys", "pathlib", "_klt_common"}
_LIB_FROM_KLT_COMMON = {"BuildError", "REPO_ROOT"}

#: What a fresh interpreter refuses while the pure library must still import.
_KLT_ONLY_IMPORTS = ("klayout", "klt")


def check_pex_netlist_library_seam() -> None:
    """Issue #834: the ``klt``-free half of ``pex-netlist.py`` is the
    library ``pex_netlist_lib.py``. The shared seam check pins its import
    list (stdlib plus ``BuildError`` and ``REPO_ROOT`` -- only -- never the
    ``run_klt`` driver), that it imports with ``klayout`` and ``klt``
    refused, its contracted public surface, that each function
    ``pex-netlist.py`` calls is the *same object* there (a copied-back
    fork would pass every behavioural check above and still drift), and
    that the refusal is live. What is specific to this seam: one
    ``BuildError`` class must serve entry point, library, rewrite helpers
    and ``_klt_common`` alike, or the entry point's ``except`` clause would
    stop catching; ``REPO_ROOT`` must be the one from ``_klt_common``
    rather than a second computation of it; and the #638 re-exports of the
    rewrite helpers must not have grown back on the entry point."""
    entry = load_entry_point(_ENTRY_POINT, "pex_netlist_entry")
    _checker.library_seam(
        lib_path=_HERE / "bin" / "pex_netlist_lib.py",
        lib=pex,
        surface=_LIB_SURFACE,
        reexporter=entry,
        roots=_LIB_IMPORT_ROOTS,
        from_imports={"_klt_common": _LIB_FROM_KLT_COMMON},
        refused=_KLT_ONLY_IMPORTS,
        refusal_target=str(_ENTRY_POINT),
        refusal_names=(pex.__name__,),
        reexported=_ENTRY_TAKES,
    )
    _check("one BuildError class serves entry point, library, rewrite helpers and _klt_common",
           entry.BuildError is pex.BuildError is rw.BuildError is BuildError)
    _check("pex-netlist.py's REPO_ROOT is _klt_common's, not a second computation of it",
           entry.REPO_ROOT is REPO_ROOT)
    _, taken = imports_of(_ENTRY_POINT)
    _check("pex-netlist.py takes only the functions it calls from pex_netlist_lib",
           taken.get("pex_netlist_lib") == _ENTRY_TAKES,
           sorted(taken.get("pex_netlist_lib", set())))
    _check("pex-netlist.py takes only rewrite_cell from _pex_rewrite (the #638 re-exports are gone)",
           taken.get("_pex_rewrite") == {"rewrite_cell"}, sorted(taken.get("_pex_rewrite", set())))


def main() -> int:
    check_device_card_contract()
    check_joined_net_rename()
    check_missing_alias_is_an_error()
    check_prefix_overlapping_aliases_match_longest_key_first()
    check_rename_cannot_merge_two_nets()
    check_passthrough_of_parasitic_values()
    check_continuation_lines_are_folded()
    check_continuation_edge_cases()
    check_spice_readers_take_the_shared_fold()
    check_unknown_element_card_is_an_error()
    check_wrapper_port_order()
    check_library_header_names_its_own_descriptor()
    check_descriptor_path_is_not_hardcoded_to_layout_pex()
    check_anonymous_base()
    check_canonicalization_absorbs_pure_renumbering()
    check_canonicalization_still_sees_real_change()
    check_canonicalization_cannot_merge_two_nets()
    check_the_extracted_netlist_rewriters_live_in_one_place()
    check_port_aliases_agree_with_the_lvs_record()
    check_port_alias_disagreements_negative_controls()
    check_pex_netlist_refuses_a_stale_alias_table()
    check_pex_netlist_library_seam()

    return _checker.summary("layout/test_pex_netlist.py")


if __name__ == "__main__":
    raise SystemExit(main())
