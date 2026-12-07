"""Cross-check a PEX descriptor's port aliases against its cell's LVS record.

Issue #942. ``layout/pex-sampler-core/pex.json`` names the six sampler outputs
of the extracted ``sampler_core`` through explicit aliases on the extractor's
``$N``-disambiguated net names, and its own comment says the table was built
from ``layout/sampler_core/lvs.json``'s ``net_correspondence``. When the analog
chain was regenerated (#181) the extractor renumbered those nets and four of
the six aliases went stale -- yet ``layout/bin/pex-netlist.py --check`` stayed
green, because ``--check`` re-derives the library *from the same descriptor*:
a stale alias table reproduces itself byte for byte. Nothing compared the
descriptor with the LVS record it claims to derive from.

This module is that missing comparison, and it needs no ``klt``, no KLayout,
no PDK and no GDS: it reads a descriptor and the LVS record that sits next to
the descriptor's GDS (``<gds dir>/lvs.json``, the ``klt lvs`` evidence every
composed cell under ``layout/`` commits) and checks the two port assignments
against each other in both directions:

- every ``net_aliases`` entry whose value is one of the cell's declared
  ``ports`` must map to the net the LVS record assigns to that same port
  (the #942 failure: ``...|q|y -> raw_bit`` while ``lvs.json`` says
  ``...|q|y -> RING_BIT2``);
- every ``|``-bearing LVS *pin* whose reference is a declared port must have
  that alias in the descriptor (the regenerated-layout failure: a new joined
  output net with no entry at all).

Aliases to nets that are *not* ports are deliberately not checked: the
descriptors give several internal nets testbench-friendly names of their own
(``sig_n1`` for the schematic's ``n1``, ``py_g`` for ``py``), which is a naming
choice, not a wiring claim. Port names are wiring claims -- a testbench reads
``v(raw_bit)`` and must get the sampler ``design/sampler_core.spice`` calls
``raw_bit``.

``klt lvs`` upper-cases both sides of its correspondence, so the comparison is
case-insensitive. Nothing here imports ``klayout`` or runs ``klt``; the two
consumers are ``layout/bin/pex-netlist.py`` (which refuses a disagreeing
descriptor before extracting anything) and ``layout/test_pex_netlist.py``
(which runs the same function over every committed descriptor on the
PR-blocking CI path).
"""

from __future__ import annotations

import json
from pathlib import Path


def lvs_record_for(spec_path: Path, gds: str) -> Path:
    """The LVS record committed next to the GDS *gds* names from *spec_path*.

    A descriptor names each GDS relative to its own directory
    (``../sampler_core/sampler_core.gds``); the ``klt lvs`` evidence for that
    GDS is the ``lvs.json`` beside it.
    """
    return (spec_path.resolve().parent / gds).resolve().parent / "lvs.json"


def _upper_map(pairs) -> dict[str, str]:
    return {str(k).upper(): str(v).upper() for k, v in pairs}


def output_alias_disagreements(cell: dict, lvs: dict | None, *, label: str,
                               record: str = "lvs.json") -> list[str]:
    """Why *cell*'s port aliases disagree with the LVS record *lvs*.

    Returns one human-readable line per disagreement, or an empty list when
    the descriptor and the LVS record assign every port to the same net.
    *lvs* is the parsed ``lvs.json`` (``None`` when the record is missing);
    *record* names that file in the missing-record message.
    """
    ports = {str(p).upper() for p in cell.get("ports", [])}
    raw_aliases = {str(k): str(v) for k, v in (cell.get("net_aliases") or {}).items()}
    aliases = _upper_map(raw_aliases.items())
    if lvs is None:
        return [f"{label}: no {record} beside the cell's GDS to verify the "
                "port aliases against"]
    status = lvs.get("status")
    if status != "match":
        return [f"{label}: LVS status {status!r}, not 'match' -- its "
                "net_correspondence is not a verified net map"]
    correspondence = lvs.get("net_correspondence")
    if not isinstance(correspondence, list) or not correspondence:
        return [f"{label}: LVS record carries no net_correspondence"]
    entries = [(e.get("layout"), e.get("reference"), e.get("pin")) for e in correspondence]
    reference = _upper_map((layout, ref) for layout, ref, _ in entries)
    shown = {str(layout).upper(): str(ref) for layout, ref, _ in entries}
    pin_nets = {str(layout).upper() for layout, _, pin in entries if pin}

    problems: list[str] = []
    for net, alias in raw_aliases.items():
        key, port = net.upper(), alias.upper()
        if port not in ports:
            continue
        assigned = reference.get(key)
        if assigned is None:
            problems.append(f"{label}: aliases {net!r} to port {alias!r}, but the "
                            "LVS record has no net by that name")
        elif assigned != port:
            problems.append(f"{label}: aliases {net!r} to port {alias!r}, but the "
                            f"LVS record assigns that net to {shown[key]!r}")
    for key in sorted(pin_nets):
        port = reference[key]
        if "|" in key and port in ports and aliases.get(key) != port:
            problems.append(f"{label}: LVS pin {key!r} is port {shown[key]!r}, which "
                            "the descriptor does not alias to it")
    return problems


def descriptor_disagreements(spec_path: Path) -> list[str]:
    """:func:`output_alias_disagreements` over every cell of a descriptor.

    *spec_path* is resolved so the result does not depend on the caller's
    working directory; each line is labelled with the cell's name.
    """
    spec_path = Path(spec_path).resolve()
    spec = json.loads(spec_path.read_text())
    problems: list[str] = []
    for cell in spec.get("cells", []):
        record = lvs_record_for(spec_path, cell["gds"])
        lvs = json.loads(record.read_text()) if record.is_file() else None
        problems.extend(output_alias_disagreements(
            cell, lvs, label=cell["name"],
            record=f"{record.parent.name}/{record.name}"))
    return problems
