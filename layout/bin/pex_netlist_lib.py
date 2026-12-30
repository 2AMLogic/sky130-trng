"""Library half of ``layout/bin/pex-netlist.py`` (issue #834): the
PDK-free, ``klt``-free pure-Python half of the post-layout netlist library
build.

Everything here is stdlib work over an extraction report, a cell's
descriptor entry and a descriptor path -- ``canonical_parasitics`` /
``anonymous_base`` (the structural rewrite of the extractor's own net
numbering that ``--check`` compares through, issue #93), ``wrapper_lines``
(the design-port-order wrapper), ``library_header`` (the generated
library's banner), ``descriptor_path`` (the repo-relative descriptor string
that banner names) and ``compare_report`` (the verdict-bearing field diff
behind ``--check``) -- so ``layout/test_pex_netlist.py`` exercises it on
the PR-blocking CI path with no ``klt``, no ``klayout``, no PDK and no GDS.
Nothing here imports ``klayout.db`` and nothing runs ``klt``: the
``klt extract --parasitics`` driver (``build_library`` / ``check_library`` /
``main``, with ``klt_version_pin``, ``_tool_stamp`` and ``_mirror_dir``)
stays in the CLI entry point ``layout/bin/pex-netlist.py``, which imports
this module by name, taking only the four functions it calls
(``compare_report``, ``descriptor_path``, ``library_header``,
``wrapper_lines``; issue #1017) -- the same seam
``verify_whole_lib.py`` (issue #173, extended by #495),
``compose_whole_lib.py`` (issue #775), ``physical_estimates_lib.py``
(issue #818) and ``compose_cell_lib.py`` (issue #831) already cut.

The 7 definitions and their 2 module constants moved verbatim out of
``pex-netlist.py``: a structural move only -- generated library bytes,
error messages and the CLI contract are unchanged. The narrative the
docstrings below point at ("What ``--check`` does NOT treat as drift",
"The wrapper") stays in the entry point's docstring, so those references
name ``pex-netlist.py``. ``BuildError`` and ``REPO_ROOT`` come from
``_klt_common``; no local fork of either.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _klt_common import REPO_ROOT, BuildError  # noqa: E402

#: Verdict-bearing fields --check compares in each cell's extraction report.
CHECK_FIELDS = (
    "status",
    "device_count",
    "net_count",
    "pin_count",
    "device_counts",
    "parasitics",
)

#: An extractor-anonymous net, optionally with its per-terminal leg suffix:
#: `\$3` (the hub) and `\$3__t0` (one leg). The digits are KLayout's own
#: net counter, which is not stable across klt/KLayout builds -- see
#: ``pex-netlist.py``'s module docstring and klayout-tools#1063/#1072.
_ANON_NET = re.compile(r"^(\\?\$\d+)(__t\d+)?$")


# --------------------------------------------------------------------------
# Canonicalizing the extractor's own net numbering (issue #93)
# --------------------------------------------------------------------------


def anonymous_base(name: str) -> str | None:
    """Return *name*'s anonymous-net hub, or ``None`` if it is not one.

    ``\\$3`` -> ``\\$3``; ``\\$3__t0`` -> ``\\$3``; ``a``/``a__t0`` -> None.
    """
    match = _ANON_NET.match(name)
    return match.group(1) if match else None


def _structural_key(net: dict) -> str:
    """A name for one anonymous net that does not use the extractor's counter.

    Derived from the net's own device attachments -- the sorted
    ``<device>.<terminal>`` list -- so two extractions of the same GDS agree
    on it regardless of what order KLayout happened to number its nets in.
    """
    terminals = sorted(
        f"{t.get('device')}.{t.get('terminal')}" for t in net.get("terminals", [])
    )
    if not terminals:
        raise BuildError(
            f"anonymous net {net.get('net')!r} has no device terminals, so it "
            "has no structural identity to canonicalize against"
        )
    return "\\$anon(" + ",".join(terminals) + ")"


def canonical_parasitics(parasitics: dict) -> dict:
    """Rewrite extractor-internal net identifiers to structural ones.

    Returns a copy of a report's ``parasitics`` block in which

    - every anonymous net (``\\$N``, and the ``\\$N__tK`` leg nodes derived
      from it) is renamed to :func:`_structural_key`'s device-terminal key,
      wherever it appears (``net``, ``hub_net``, ``terminals[].leg_net``,
      ``coupled[].net``);
    - every ``net_id`` -- the raw counter value -- is dropped;
    - ``nets`` and each net's ``coupled`` list are sorted by (canonical) name,
      since their order follows the same counter.

    **Nothing else is touched.** Every R, C, coupling value, count, device,
    terminal and connection is passed through unchanged, so a real
    electrical or topological difference still compares unequal. This exists
    only so that the identifiers upstream explicitly declines to make a
    contract (klayout-tools#1063/#1072) stop being reported as verdict drift
    -- see ``pex-netlist.py``'s module docstring, and issue #93 for the
    measurement that motivated it.
    """
    nets = parasitics.get("nets")
    if not isinstance(nets, list):
        return parasitics

    mapping: dict[str, str] = {}
    claimed: dict[str, str] = {}
    for net in nets:
        base = anonymous_base(str(net.get("net", "")))
        if base is None:
            continue
        key = _structural_key(net)
        previous = claimed.setdefault(key, base)
        if previous != base:
            raise BuildError(
                f"anonymous nets {previous!r} and {base!r} share the structural "
                f"key {key!r} -- canonicalizing them would merge two distinct "
                "nets, so this report cannot be compared this way"
            )
        mapping[base] = key

    def rename(name: str) -> str:
        base = anonymous_base(name)
        if base is None or base not in mapping:
            return name
        return mapping[base] + name[len(base) :]

    out = dict(parasitics)
    canonical_nets = []
    for net in nets:
        entry = {k: v for k, v in net.items() if k != "net_id"}
        entry["net"] = rename(str(net.get("net", "")))
        if "hub_net" in entry:
            entry["hub_net"] = rename(str(entry["hub_net"]))
        entry["terminals"] = [
            {
                **t,
                **({"leg_net": rename(str(t["leg_net"]))} if "leg_net" in t else {}),
            }
            for t in net.get("terminals", [])
        ]
        entry["coupled"] = sorted(
            ({**c, "net": rename(str(c.get("net", "")))} for c in net.get("coupled", [])),
            key=lambda c: c["net"],
        )
        canonical_nets.append(entry)
    out["nets"] = sorted(canonical_nets, key=lambda n: n["net"])
    return out


# --------------------------------------------------------------------------
# Netlist rewriting
# --------------------------------------------------------------------------


def wrapper_lines(cell: dict, core_name: str, core_ports: list[str]) -> list[str]:
    """The design-port-order wrapper described in ``pex-netlist.py``'s
    module docstring."""
    ports = cell["ports"]
    unknown = [p for p in ports if p not in core_ports]
    if unknown:
        raise BuildError(
            f"{cell['name']}: declared ports {unknown} are not pins of the "
            f"extracted cell (extracted pins: {core_ports})"
        )
    internal = [p for p in core_ports if p not in ports]
    return [
        f"* {cell['name']} -- design-port-order wrapper over {core_name}.",
        f"* Promoted-internal layout pins kept local here: "
        f"{', '.join(internal) if internal else '(none)'}",
        f".subckt {cell['name']} {' '.join(ports)}",
        f"xpex {' '.join(core_ports)} {core_name}",
        f".ends {cell['name']}",
    ]


def library_header(substrate: str, descriptor: str) -> list[str]:
    """The generated library's banner, naming the descriptor that built it.

    *descriptor* is the repo-relative descriptor path actually invoked (e.g.
    ``layout/pex/pex.json`` or ``layout/pex/pex-sampler.json``) -- see issue
    #94: a header that hardcodes one descriptor regardless of which one ran
    is a false-reassurance failure, since the quoted ``--check`` command
    would re-verify the *wrong* library.

    Split out of ``build_library`` in ``pex-netlist.py`` so a unit test can
    assert the header text for a given descriptor without running ``klt``
    (:mod:`test_pex_netlist`).
    """
    return [
        "* Post-layout (parasitic) subcircuit library -- GENERATED by",
        f"* layout/bin/pex-netlist.py from {descriptor}. Do not edit by",
        f"* hand: `python3 layout/bin/pex-netlist.py {descriptor} --check`",
        "* re-extracts every cell from its committed GDS and fails if this file",
        "* and that extraction disagree.",
        "*",
        "* Each cell below is `klt extract --pdk <variant> --parasitics` output",
        "* over a composed, DRC-clean and LVS-clean cell under layout/. --pdk is",
        "* what makes its device cards subcircuit calls on the PDK's own devices",
        "* with unitless geometry (this repo's decks run at .option scale=1u), so",
        "* NO device card, geometry value, R value, C value or connection is",
        "* rewritten here. Two things are: extractor-joined net names are renamed",
        "* to their design-level names, and a design-port-order wrapper is added",
        "* per cell. See layout/bin/pex-netlist.py's module docstring for why,",
        "* and layout/pex/README.md for what the parasitic model does and does",
        "* not contain.",
        "*",
        f"* Substrate return node: `{substrate}`, declared .global below --",
        "* klayout-tools#1503 (the extractor scopes it per-instance, which",
        "* isolates every ground capacitance behind a 1 TOhm tie once the cell",
        "* is instantiated rather than simulated flat). A deck including this",
        "* library MUST tie the node itself; every sim/ record minted from it",
        "* states which tie it used.",
        "",
        f".global {substrate}",
        "",
    ]


def descriptor_path(spec_path: Path, repo_root: Path = REPO_ROOT) -> str:
    """The repo-relative descriptor path *spec_path* should be named as.

    Used for :func:`library_header`'s banner and its quoted ``--check``
    command. Issue #94 fixed that banner to name the *invoked* descriptor
    instead of a hardcoded ``layout/pex/pex.json`` string, but its fix
    (``main``'s old ``f"layout/pex/{spec_path.name}"``) only ever varied the
    *filename*, not the directory -- so every descriptor living outside
    ``layout/pex/`` (``layout/pex-ring/pex.json``, ``layout/pex-array/pex.json``,
    and any future sibling) got a header naming the wrong directory, silently:
    the quoted ``--check`` command in that header re-verifies a *different*
    descriptor (or none at all) than the one that actually produced the
    library. This derives the descriptor string from the real path instead,
    so it is correct for any directory under the repo root, not just
    ``layout/pex/``.
    """
    return spec_path.resolve().relative_to(repo_root).as_posix()


def compare_report(committed: dict, rebuilt: dict, label: str) -> list[str]:
    """Diff one extraction report's verdict-bearing fields, compactly.

    ``parasitics`` is compared through :func:`canonical_parasitics` on both
    sides, so the extractor's own net numbering (which upstream declines to
    make a contract -- klayout-tools#1063/#1072) is not reported as drift
    while every R, C, count, terminal and connection still is. The parasitics
    diff is reported per *net* rather than by printing the whole block, which
    on this repo's nine cells is the difference between a readable failure
    and ~99 kB of JSON (issue #93).
    """
    drift: list[str] = []
    for field in CHECK_FIELDS:
        if field == "parasitics":
            continue
        if committed.get(field) != rebuilt.get(field):
            drift.append(
                f"{label}.{field}: committed={committed.get(field)!r} "
                f"rebuilt={rebuilt.get(field)!r}"
            )
    left = canonical_parasitics(committed.get("parasitics") or {})
    right = canonical_parasitics(rebuilt.get("parasitics") or {})
    for key in sorted(set(left) | set(right)):
        if key == "nets":
            continue
        if left.get(key) != right.get(key):
            drift.append(
                f"{label}.parasitics.{key}: committed={left.get(key)!r} "
                f"rebuilt={right.get(key)!r}"
            )
    by_name_left = {n["net"]: n for n in left.get("nets", [])}
    by_name_right = {n["net"]: n for n in right.get("nets", [])}
    for name in sorted(set(by_name_left) - set(by_name_right)):
        drift.append(f"{label}.parasitics: net {name!r} is committed but not rebuilt")
    for name in sorted(set(by_name_right) - set(by_name_left)):
        drift.append(f"{label}.parasitics: net {name!r} is rebuilt but not committed")
    for name in sorted(set(by_name_left) & set(by_name_right)):
        if by_name_left[name] != by_name_right[name]:
            drift.append(
                f"{label}.parasitics: net {name!r} differs "
                f"(committed={by_name_left[name]!r} rebuilt={by_name_right[name]!r})"
            )
    return drift
