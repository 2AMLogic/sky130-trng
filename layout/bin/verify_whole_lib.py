"""Library half of ``layout/bin/verify-whole.py`` (issue #173): mixed-level
whole-block reference generation, layout-netlist pin canonicalisation and the
independent per-port endpoint audit.

Pure text / ``klayout_tools.verilog_netlist`` work: nothing here runs ``klt``
or reads a GDS, so ``layout/test_verify_whole.py`` can exercise it without the
PDK on the PR-blocking CI path (the klt library import is the one soft
dependency; the tests skip the groups that need it when it is absent).

The ngspice ``+``-line folder is ``_pex_rewrite.join_continuations`` (issue
#638's shared home; imported since #881 rather than forked -- this module's
own copy silently swallowed a deck that opened with an orphan ``+`` line,
where the shared one refuses with a ``BuildError``), and the header-only
read behind ``top_pins`` is its ``_pex_rewrite.fold_header`` (issue #470,
which retired the private loop that lost a pin on a ``+`` line after a
comment). So importing this module by name needs ``layout/bin`` on
``sys.path``; every importer (``verify-whole.py``,
``test_verify_whole.py``) puts it there first.

Mixed-level comparison boundary (what the generated reference declares)
----------------------------------------------------------------------

* Analog ``sampler_core`` -- **transistor level**. The committed, LVS-matched
  ``layout/sampler_core/sampler_core.ref.spice`` hierarchy is flattened into
  the top circuit with every device kept (264 MOSFETs). The layout side is a
  flat extraction, so the reference must be flat there too.
* Digital ``trng_digital`` -- **standard-cell level**. Every placed cell
  (``klt extract --abstract-cells``) is an opaque pin-only black box on the
  layout side; the reference calls the same pin-only stub. Signal pins come
  from the routed as-built Verilog, ``VPWR``/``VPB`` are tied to ``vdd`` and
  ``VGND`` to ``vss`` (the macro's documented supply aliases), and cells the
  Verilog never instantiates (fill / tap) come from the routed DEF
  ``COMPONENTS`` section and may only be power-only cells.
* The digital hierarchy is flattened into the whole-block top circuit (the
  extraction is flat); the ``trng_digital`` module boundary is not a circuit
  in the comparison.

Verdict and report logic (issue #495, the seam's second pass)
-------------------------------------------------------------

The PDK-free verdict half of the entry point moved here verbatim, on the same
criterion: no ``klt`` subprocess, no GDS read, no file read or written. In the
entry point's order: ``host_path_hits`` / ``scrub_host`` (host paths never
reach committed evidence), ``write_requests``, ``summarise_endpoints`` /
``endpoint_audit``, ``lvs_pairing`` / ``coverage_matrix`` /
``coverage_markdown`` (the per-port coverage verdict and its table),
``split_label_review`` / ``warning_review`` (limitation L15), ``warn_summary``
/ ``accepted_warnings``, ``baseline_checks`` / ``dead_metal_review``,
``stable_lvs_view``, ``verify_report``, and the fault-control text helpers
``terminals``, ``swap_reference_nets``, ``ref_neighbors``, ``error_sample``,
``pin_evidence``. ``split_label_review`` went with ``warning_review``, which
cannot run without it; ``scrub``, which nothing called, was dropped. The entry
point defines none of them and calls each through its ``V.`` alias.

``endpoint_audit``, ``coverage_matrix``, ``baseline_checks``,
``dead_metal_review`` and ``terminals`` take the entry point's ``Inputs``,
which reads the committed files and stays there: they are typed
``InputsLike`` -- the attributes they touch (``ports``, ``port_class()``,
``iface``, ``report172``, ``hashes``) and nothing more -- so ``Inputs`` is
never imported here and ``layout/test_verify_whole.py`` can pass a stand-in. ``TOP``, ``NOT_SIGNOFF``, ``AUDIT_JSON`` and ``AUDIT_MD`` are
defined here and bound by name in the entry point, so one string reaches the
artifacts from both files.
"""

from __future__ import annotations

import json
import os
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Protocol, runtime_checkable

from _hashing import sha256_text
from _pex_rewrite import fold_header, join_continuations

REPO_ROOT = Path(__file__).resolve().parents[2]
TOP = "trng_whole"
AUDIT_JSON = "drc_coverage_audit.json"
AUDIT_MD = "drc_coverage_audit.md"
#: Where the composition under verification lives, repo-relative. The entry
#: point re-points these for a sibling composition (issue #703:
#: ``layout/trng_whole_depth2``); every committed path string and the
#: host-path scrub below are derived from them, so the four-word evidence
#: (the defaults) keeps its exact bytes.
SPEC_REL = "layout/trng_whole"
VERIFY_REL = SPEC_REL + "/verify"
NOT_SIGNOFF = (
    "Whole-block project verification on klt's curated sky130 decks and the open_pdks "
    "install pinned in layout/pdk.json. NOT foundry sign-off: no foundry DRC/LVS/antenna/"
    "density runset, no parasitic extraction, no electrical or entropy characterisation. "
    "Provisional until silicon."
)
POWER_PINS = {"VPWR": "vdd", "VPB": "vdd", "VGND": "vss"}
def not_signoff(pins: dict | None = None) -> str:
    """:data:`NOT_SIGNOFF`, naming the run's own tools when *pins* records them.

    ``open_pdks_commit_installed`` is what ran; ``open_pdks_commit_expected``
    is the ``layout/pdk.json`` pin. They can differ (issue #314), so the text
    must not call the install the pinned one. Evidence minted before the
    installed commit was recorded keeps the constant.
    """
    if not pins or "open_pdks_commit_installed" not in pins:
        return NOT_SIGNOFF
    return NOT_SIGNOFF.replace(
        "decks and the open_pdks install pinned in layout/pdk.json.",
        f"decks (klt {pins['klt_version']}) and open_pdks {pins['open_pdks_commit_installed']} "
        f"(layout/pdk.json pins {pins['open_pdks_commit_expected']}).",
    )


#: Pins neither side of the comparison carries. klt 0.6.0 dropped ``VNB`` from
#: the layout-side stubs; klt 0.8.0 keeps it (merged from the LEF ``pwell`` pin
#: and bound by probing the LEF box centre, so a measured minority of instances
#: land on unrelated signal/supply nets). ``strip_substrate_pins`` removes it
#: from the extracted netlist so both sides stay VNB-free (limitation L2).
DROPPED_STUB_PINS = {"VNB"}
POWER_ONLY = {"VPWR", "VGND", "VPB", "VNB"}


class VerifyError(RuntimeError):
    pass


# --------------------------------------------------------------------------
# SPICE helpers
# --------------------------------------------------------------------------


#: whitespace-split that keeps single-quoted xschem expressions whole
_TOKEN = re.compile(r"(?:[^\s']|'[^']*')+")


def parse_subckts(text: str) -> dict[str, dict]:
    """``{name: {"ports": [...], "cards": [token lists]}}`` (case-preserving)."""
    subckts: dict[str, dict] = {}
    current = None
    for line in join_continuations(text):
        stripped = line.strip()
        if not stripped or stripped.startswith("*"):
            continue
        low = stripped.lower()
        if low.startswith(".subckt"):
            tok = stripped.split()
            current = {"ports": tok[2:], "cards": []}
            subckts[tok[1]] = current
        elif low.startswith(".ends"):
            current = None
        elif current is not None and not stripped.startswith("."):
            current["cards"].append(_TOKEN.findall(stripped))
    return subckts


def sanitize(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_\[\]]", "_", name)


def flatten_analog(subckts: dict[str, dict], top: str, net_map: dict[str, str], prefix: str):
    """Flatten *top* (ports bound through *net_map*) into primitive-device cards.

    Returns ``(cards, device_count)``; a card is ``[name, n1.., model, k=v..]``
    with every internal net and instance name prefixed by its instance path.
    """
    cards: list[list[str]] = []

    def recurse(sub: str, binding: dict[str, str], path: str):
        for card in subckts[sub]["cards"]:
            name = card[0]
            if not name[0] in "Xx":
                raise VerifyError(f"analog reference card {name!r} in {sub!r} is not an X card")
            params = [t for t in card if "=" in t]
            body = [t for t in card[1:] if "=" not in t]
            model = body[-1]
            nets = body[:-1]
            bound = [binding.get(n, f"{prefix}{path}{n}") for n in nets]
            if model in subckts:
                child_ports = subckts[model]["ports"]
                if len(child_ports) != len(bound):
                    raise VerifyError(f"{sub}.{name}: {len(bound)} nets for {model} with {len(child_ports)} ports")
                recurse(model, dict(zip(child_ports, bound)), f"{path}{name[1:]}_")
            else:
                cards.append([f"X{prefix}{path}{name[1:]}", *bound, model, *params])

    top_ports = subckts[top]["ports"]
    recurse(top, {p: net_map[p] for p in top_ports}, "")
    return cards, len(cards)


# --------------------------------------------------------------------------
# reference generation
# --------------------------------------------------------------------------


def parse_def_components(def_text: str) -> list[tuple[str, str]]:
    m = re.search(r"^COMPONENTS\s+\d+\s*;(.*?)^END COMPONENTS", def_text, re.S | re.M)
    if not m:
        raise VerifyError("no COMPONENTS section in the routed DEF")
    return re.findall(r"^\s*-\s+(\S+)\s+(\S+)", m.group(1), re.M)


def stub_pins(order: list[str]) -> list[str]:
    return [p for p in order if p not in DROPPED_STUB_PINS]


def build_reference(
    *,
    analog_ref_text: str,
    analog_top: str,
    whole_ports: list[str],
    verilog_text: str,
    def_text: str,
    lib_pin_orders: dict[str, list[str]],
    digital_module: str,
    digital_to_whole: dict[str, str],
    header: list[str],
    verilog_parser,
) -> tuple[str, dict]:
    """Return ``(reference spice text, build facts)``."""
    asub = parse_subckts(analog_ref_text)
    if analog_top not in asub:
        raise VerifyError(f"analog top subckt {analog_top!r} not in the analog reference")
    ports = set(whole_ports)
    # analog macro ports are named like the whole-block nets; raw_bit/raw_valid
    # are the two inter-macro nets (not whole-block ports).
    analog_ports = asub[analog_top]["ports"]
    net_map = {p: p for p in analog_ports}
    unknown = [p for p in analog_ports if p not in ports and p not in ("raw_bit", "raw_valid")]
    if unknown:
        raise VerifyError(f"analog ports not in the whole-block port list: {unknown}")
    analog_cards, n_analog = flatten_analog(asub, analog_top, net_map, "a_")

    modules = verilog_parser(verilog_text)
    mods = [m for m in modules if m["name"] == digital_module]
    if len(mods) != 1:
        raise VerifyError(f"expected one module {digital_module!r} in the routed Verilog")
    mod = mods[0]
    # digital module port -> whole-block net name
    port_net = {}
    for p in mod["ports"]:
        if p not in digital_to_whole:
            raise VerifyError(f"digital module port {p!r} has no whole-block mapping")
        port_net[p] = digital_to_whole[p]
    canon_to_port: dict[str, str] = {}
    for p, canon in mod["port_aliases"].items():
        if canon in canon_to_port and canon_to_port[canon] != p:
            raise VerifyError(f"two ports alias the same net {canon!r}")
        canon_to_port[canon] = p
    internal: dict[str, str] = {}
    used: dict[str, str] = {}

    def net_of(n: str) -> str:
        if n in canon_to_port:
            return port_net[canon_to_port[n]]
        if n in port_net:
            return port_net[n]
        if n not in internal:
            nm = "d_" + sanitize(n)
            if nm in used and used[nm] != n:
                raise VerifyError(f"internal net name collision on {nm!r}")
            used[nm] = n
            internal[n] = nm
        return internal[n]

    insts = mod["instances"]
    verilog_names = {i["name"] for i in insts}
    def_comps = parse_def_components(def_text)
    used_cells = {i["cell"] for i in insts} | {c for _, c in def_comps}
    missing = sorted(c for c in used_cells if c not in lib_pin_orders)
    if missing:
        raise VerifyError(f"cells with no PDK pin order: {missing}")
    stubs = {c: stub_pins(lib_pin_orders[c]) for c in sorted(used_cells)}

    lines = list(header)
    lines.append("")
    lines.append(f".subckt trng_whole {' '.join(whole_ports)}")
    lines.append("* ---- analog sampler_core: transistor level (flattened, every device kept)")
    for c in analog_cards:
        lines.append(" ".join(c))
    lines.append("* ---- digital trng_digital: standard-cell level (pin-only black boxes)")
    n_signal_pins = 0
    n_dig = 0
    for inst in insts:
        cell = inst["cell"]
        conn = inst["connections"]
        nets = []
        for pin in stubs[cell]:
            if pin in POWER_PINS:
                nets.append(POWER_PINS[pin])
            elif pin in conn:
                v = conn[pin]
                if not isinstance(v, str):
                    raise VerifyError(f"{inst['name']}.{pin}: vector connection")
                nets.append(net_of(v))
                n_signal_pins += 1
            else:
                nets.append(f"NC_{sanitize(inst['name'])}_{pin}")
        bad = sorted(set(conn) - set(stubs[cell]))
        if bad:
            raise VerifyError(f"{inst['name']}: connections to non-pins {bad}")
        lines.append(f"X{sanitize(inst['name'])} {' '.join(nets)} {cell}")
        n_dig += 1
    power_only_cells = Counter()
    for name, cell in def_comps:
        if name in verilog_names:
            continue
        sig = [p for p in stubs[cell] if p not in POWER_ONLY]
        if sig:
            raise VerifyError(f"DEF component {name} ({cell}) is not in the Verilog and has signal pins {sig}")
        lines.append(f"X{sanitize(name)} {' '.join(POWER_PINS[p] for p in stubs[cell])} {cell}")
        power_only_cells[cell] += 1
        n_dig += 1
    def_names = {n for n, _ in def_comps}
    if not verilog_names <= def_names:
        raise VerifyError(f"Verilog instances absent from the DEF: {sorted(verilog_names - def_names)[:5]}")
    lines.append(".ends trng_whole")
    lines.append("")
    lines.append("* ---- pin-only standard-cell stubs (PDK pin order; VNB omitted, see header)")
    for cell, pins in stubs.items():
        lines.append(f".subckt {cell} {' '.join(pins)}")
        lines.append(f".ends {cell}")
    facts = {
        "analog_devices": n_analog,
        "digital_cell_instances": n_dig,
        "verilog_instances": len(insts),
        "power_only_instances": sum(power_only_cells.values()),
        "power_only_cells": dict(sorted(power_only_cells.items())),
        "signal_pin_connections": n_signal_pins,
        "internal_digital_nets": len(internal),
        "stub_cell_types": len(stubs),
        "whole_ports": len(whole_ports),
    }
    return "\n".join(lines) + "\n", facts


# --------------------------------------------------------------------------
# layout netlist pin canonicalisation
# --------------------------------------------------------------------------


def strip_substrate_pins(text: str, top: str) -> tuple[str, dict]:
    """Remove ``DROPPED_STUB_PINS`` from every pin-only stub ``.SUBCKT`` and
    from every instance of such a stub in *text* (klt >= 0.8.0 layout side).

    Only pins of device-free stubs are touched; the top circuit's own pins and
    every MOSFET are left alone. Returns the rewritten text and facts
    recording what was removed and where each removed pin had landed
    (``same_net_as_vgnd`` vs ``other_net``), so the disclosure is measured,
    not asserted.
    """
    stubs = {k: v["ports"] for k, v in parse_subckts(text).items() if k != top and not v["cards"]}
    drop_idx = {k: [i for i, p in enumerate(v) if p in DROPPED_STUB_PINS] for k, v in stubs.items()}
    drop_idx = {k: v for k, v in drop_idx.items() if v}
    facts = {"stub_types_with_substrate_pin": len(drop_idx), "instances_stripped": 0,
             "same_net_as_vgnd": 0, "other_net": 0, "other_net_examples": {}}
    out: list[str] = []
    for line in join_continuations(text):
        tok = _TOKEN.findall(line.strip())
        if tok and tok[0].upper() == ".SUBCKT" and len(tok) > 1 and tok[1] in drop_idx:
            keep = [t for i, t in enumerate(tok[2:]) if i not in drop_idx[tok[1]]]
            out.append(" ".join(tok[:2] + keep))
        elif tok and tok[0][0] in "Xx" and not line.startswith("*") and len(tok) > 2 and tok[-1] in drop_idx:
            cell, conns = tok[-1], tok[1:-1]
            ports = stubs[cell]
            if len(conns) != len(ports):
                raise VerifyError(f"{tok[0]}: {len(conns)} nets for stub {cell} ({len(ports)} pins)")
            vgnd = conns[ports.index("VGND")] if "VGND" in ports else None
            for i in drop_idx[cell]:
                facts["instances_stripped"] += 1
                if conns[i] == vgnd:
                    facts["same_net_as_vgnd"] += 1
                else:
                    facts["other_net"] += 1
                    ex = facts["other_net_examples"]
                    key = conns[i][:40]
                    ex[key] = ex.get(key, 0) + 1
            keep = [t for i, t in enumerate(conns) if i not in drop_idx[cell]]
            out.append(" ".join([tok[0], *keep, cell]))
        else:
            out.append(line)
    facts["other_net_examples"] = dict(sorted(facts["other_net_examples"].items(), key=lambda kv: -kv[1])[:6])
    # The committed LVS input ends with a blank line after the final .ENDS.
    # Spell that terminator explicitly, independent of continuation folding.
    return "\n".join(out).rstrip("\n") + "\n\n", facts


def top_pins(text: str, top: str) -> list[str]:
    """Pin names of ``.SUBCKT <top>`` in a klt-extracted netlist."""
    lines = text.split("\n")
    for i, l in enumerate(lines):
        if re.match(rf"^\.SUBCKT\s+{re.escape(top)}\s*$", l, re.I) or re.match(
            rf"^\.SUBCKT\s+{re.escape(top)}\s", l, re.I
        ):
            return fold_header(lines, i)[0][2:]
    raise VerifyError(f".SUBCKT {top} not found in the extracted netlist")


def canonicalise_pins(text: str, top: str, ports: list[str]) -> tuple[str, dict]:
    """Rename each top pin net whose ``|``-joined label components contain
    exactly one whole-block port name to that port name.

    A net with zero or several port names keeps its composite name and is
    recorded (``unnamed`` / ``joined``) -- never silently repaired, so a short
    between two ports shows up both here and as an LVS failure.
    """
    portset = set(ports)
    pins = top_pins(text, top)
    rename: dict[str, str] = {}
    joined: dict[str, list[str]] = {}
    unnamed: list[str] = []
    for pin in pins:
        comps = [c for c in pin.split("|")]
        # strip a "$N" duplicate-name suffix from the last component only
        hits = []
        for c in comps:
            base = re.sub(r"\$\d+$", "", c)
            if base in portset:
                hits.append(base)
        hits = sorted(set(hits))
        if len(hits) == 1:
            rename[pin] = hits[0]
        elif len(hits) > 1:
            joined[pin] = hits
        else:
            unnamed.append(pin)
    targets = Counter(rename.values())
    dup = sorted(t for t, n in targets.items() if n > 1)
    out_lines = []
    for line in text.split("\n"):
        if line.startswith("* pin "):
            # klt's per-pin comment: comma-separated pin names
            out_lines.append("* pin " + ",".join(rename.get(t, t) for t in line[6:].split(",")))
            continue
        if line.startswith("*"):
            out_lines.append(line)
            continue
        # net names contain no spaces, so token-wise replacement is exact
        out_lines.append(" ".join(rename.get(t, t) for t in line.split(" ")))
    renamed_text = "\n".join(out_lines)
    pin_after = top_pins(renamed_text, top)
    missing = sorted(portset - set(pin_after))
    return renamed_text, {
        "pins_before": len(pins),
        "pins_after": len(pin_after),
        "renamed": len(rename),
        "ports_missing": missing,
        "ports_duplicated": dup,
        "joined_pins": {k[:80]: v for k, v in joined.items()},
        "unnamed_pins": [p[:80] for p in unnamed],
    }


# --------------------------------------------------------------------------
# endpoint audit (independent of the LVS comparer)
# --------------------------------------------------------------------------


def endpoints(text: str, top: str, stub_cells: set[str]) -> dict[str, Counter]:
    """``{net: Counter({(kind, terminal): n})}`` for the top circuit of *text*.

    ``kind`` is ``nfet``/``pfet`` (terminals ``ds``/``g``/``b``) or the
    standard-cell type (terminal = its pin name). Pin names of a stub come
    from the stub's own ``.SUBCKT`` line in the same file.
    """
    subs = parse_subckts(text) if "\n.subckt" in text.lower() or text.lower().startswith(".subckt") else {}
    # parse_subckts is case-insensitive on directives, case-preserving on names
    if top not in subs:
        up = {k.upper(): k for k in subs}
        if top.upper() not in up:
            raise VerifyError(f"top {top!r} not found")
        top = up[top.upper()]
    stubs = {k: v["ports"] for k, v in subs.items() if k != top}
    nets: dict[str, Counter] = defaultdict(Counter)
    for card in subs[top]["cards"]:
        name = card[0]
        if name[0] in "Mm":
            d, g, s, b = card[1:5]
            model = card[5]
            kind = "pfet" if "pfet" in model.lower() or "pmos" in model.lower() else "nfet"
            nets[d]["%s.ds" % kind] += 1
            nets[s]["%s.ds" % kind] += 1
            nets[g]["%s.g" % kind] += 1
            nets[b]["%s.b" % kind] += 1
            continue
        body = [t for t in card[1:] if "=" not in t]
        model = body[-1]
        conns = body[:-1]
        if model in stubs:
            if len(stubs[model]) != len(conns):
                raise VerifyError(f"{name}: {len(conns)} nets for stub {model} ({len(stubs[model])} pins)")
            for pin, net in zip(stubs[model], conns):
                nets[net][f"{model}.{pin}"] += 1
        elif "nfet" in model or "pfet" in model:
            kind = "pfet" if "pfet" in model else "nfet"
            d, g, s, b = conns
            nets[d][f"{kind}.ds"] += 1
            nets[s][f"{kind}.ds"] += 1
            nets[g][f"{kind}.g"] += 1
            nets[b][f"{kind}.b"] += 1
        else:
            raise VerifyError(f"{name}: unrecognised model {model!r}")
    return nets


def stub_pin_sets(text: str) -> dict[str, list[str]]:
    return {k: v["ports"] for k, v in parse_subckts(text).items() if not v["cards"]}


# --------------------------------------------------------------------------
# whole-block verdict and report logic (issue #495)
# --------------------------------------------------------------------------


@runtime_checkable
class InputsLike(Protocol):
    """What the verdict functions read of the entry point's ``Inputs``, which
    reads the committed files and stays there: the whole-block port list, its
    classes, the interface, the #172 report and the input digests. Anything
    carrying these is accepted, a test stand-in included."""

    ports: list[str]
    iface: dict
    report172: dict
    hashes: dict[str, str]

    def port_class(self) -> dict[str, dict]: ...


#: Limitation L12's text for the four-word block, as its committed
#: coverage.json carries it. It names 0.126116 mm2, the four-word
#: composition's area before its klt 0.8.0 regeneration; the live
#: layout/trng_whole/report.json has read 0.126141 mm2 since (378.235 x
#: 333.5 um). Kept verbatim so that evidence keeps reproducing unchanged
#: -- re-minting it, and refreshing the four-word README / ROADMAP figures,
#: is a deliberate regeneration, not a side effect of another block.
FOUR_WORD_AREA_DETAIL = (
    "0.126116 mm2 against the unchanged < 0.05 mm2 target (layout/trng_whole/README.md). Not "
    "touched by this increment."
)


def area_limitation_detail(inp: InputsLike) -> str:
    """L12's text: the composition's own area verdict against the target.

    Read from the composition report (``report172['area']``) for every
    composition but the four-word one, whose committed text is the
    :data:`FOUR_WORD_AREA_DETAIL` literal (see there for why).
    """
    if getattr(inp, "spec_dir_rel", SPEC_REL) == "layout/trng_whole":
        return FOUR_WORD_AREA_DETAIL
    area = inp.report172["area"]
    return (
        f"{area['area_mm2']} mm2 against the unchanged < {area['target_mm2']} mm2 target "
        f"({inp.spec_dir_rel}/README.md). Not touched by this increment."
    )


def host_path_hits(text: str) -> list[str]:
    home = str(Path.home())
    hits = []
    for pat in (re.escape(home), r"/tmp/[A-Za-z0-9_.-]+", r"/var/folders/", r"/private/"):
        hits += re.findall(pat + r"[^\"\s,]*", text)
    return hits


def write_requests(workdir: Path, gds: Path, ref: Path, ports: list[str], lef: str, *, layout_name: str = "trng_whole.layout.spice") -> dict:
    """Write extract/LVS request documents into *workdir*; paths relative to it."""

    def r(p: Path) -> str:
        return os.path.relpath(p, workdir)

    extract_req = {
        "schema": "klt.extract.request/1",
        "file": r(gds),
        "deck": "sky130",
        "top": TOP,
        "pins": ",".join(ports),
        "abstract_cells": "sky130_fd_sc_hd__*",
        "abstract_cell_lef": lef,
        "output": "trng_whole.layout.raw.spice",
    }
    lvs_req = {
        "layout": {"netlist": layout_name, "top": TOP},
        "reference": {"netlist": r(ref), "form": "subckt-call", "deck": "sky130", "top": TOP},
        "options": {"anchor_top_level_pins": True},
    }
    return {"extract": extract_req, "lvs": lvs_req}


def summarise_endpoints(counter: Counter, limit: int = 6) -> list[list]:
    return [[k, n] for k, n in sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]]


def endpoint_audit(inp: InputsLike, layout_text: str, ref_text: str) -> dict:
    """Per-port connection multisets, layout vs reference, independent of the
    LVS comparer. Equality means: the net carrying each whole-block port has
    exactly the same standard-cell pins and transistor terminals attached on
    both sides -- a defect at a black box's pin cannot hide behind the box.
    """
    lay = endpoints(layout_text, TOP, set())
    ref = endpoints(ref_text, TOP, set())
    lay_stubs = stub_pin_sets(layout_text)
    ref_stubs = stub_pin_sets(ref_text)
    stub_diff = {}
    order_only = []
    for cell in sorted(set(lay_stubs) | set(ref_stubs)):
        a, b = lay_stubs.get(cell), ref_stubs.get(cell)
        if a is None or b is None or sorted(a) != sorted(b):
            stub_diff[cell] = {"layout": a, "reference": b}
        elif a != b:
            order_only.append(cell)
    classes = inp.port_class()
    rows = []
    bad = []
    for port in inp.ports:
        a, b = lay.get(port, Counter()), ref.get(port, Counter())
        equal = a == b
        row = {
            "unloaded": sum(a.values()) == 0 and sum(b.values()) == 0,
            "port": port,
            "class": classes.get(port, {}).get("class", "unclassified"),
            "direction": classes.get(port, {}).get("direction"),
            "layout_endpoints": sum(a.values()),
            "reference_endpoints": sum(b.values()),
            "endpoint_multiset_equal": equal,
            "top_endpoints": summarise_endpoints(a),
        }
        if not equal:
            row["layout_only"] = summarise_endpoints(a - b)
            row["reference_only"] = summarise_endpoints(b - a)
            bad.append(port)
        rows.append(row)
    return {"rows": rows, "mismatched_ports": bad, "stub_pin_differences": stub_diff,
            "stub_pin_order_only_differences": order_only}


def lvs_pairing(lvs: dict, ports: list[str]) -> dict:
    """Which ports the comparer paired layout<->reference by name as pins."""
    pairs = {(e["layout"], e["reference"]) for e in lvs.get("net_correspondence", []) if e.get("pin")}
    paired = [p for p in ports if (p.upper(), p.upper()) in pairs]
    return {"ports_paired_by_name": len(paired), "ports_not_paired": sorted(set(ports) - set(paired))}


def ongrid_resolution_detail(inp: InputsLike, pins: dict | None) -> str:
    """L10's text. #181 is the historical grid fix; the placed ``sampler_core``
    is attributed from its own committed provenance. The four-word block keeps
    its committed wording."""
    if getattr(inp, "spec_dir_rel", SPEC_REL) == "layout/trng_whole" or not pins:
        build = (
            "(klt 0.6.0+g5edb557f91d0) with new provenance; this run re-verifies the composed stream on that build "
        )
    else:
        macro = json.loads((REPO_ROOT / "layout/sampler_core/compose.response.json").read_text())
        build = (
            "(klt 0.6.0+g5edb557f91d0). The sampler_core placed here is a later regeneration, whose committed "
            f"layout/sampler_core/compose.response.json records klt {macro['provenance']['klt_version']}; this run "
            f"(klt {pins['klt_version']}) re-verifies the composed stream containing it "
        )
    return (
        "The 5664 licon1.ongrid.1 findings #172 reported on sampler_core came from klayout-tools#2648 "
        "(cut centres off the 0.005 um grid). Issue #181 regenerated sampler_core on the fixed generator "
        + build
        + "with the rule still enabled (licon1.ongrid.1 is in rules_checked) and finds 0 violations. No rule was "
        "waived, relaxed or removed."
    )


def coverage_matrix(
    inp: InputsLike, run: dict, endpoint: dict, ref_facts: dict, drc: dict, pins: dict | None = None
) -> dict:
    lvs = run["lvs"]
    pairing = lvs_pairing(lvs, inp.ports)
    unpaired = set(pairing["ports_not_paired"])
    canon = run["canon"]
    rows = []
    for row in endpoint["rows"]:
        port = row["port"]
        rows.append(
            {
                "port": port,
                "class": row["class"],
                "direction": row["direction"],
                "extracted_pin_unique": port not in canon["ports_missing"] and port not in canon["ports_duplicated"],
                "joined_with_other_port": any(port in v for v in canon["joined_pins"].values()),
                "lvs_paired_by_name": port not in unpaired,
                "endpoints_layout": row["layout_endpoints"],
                "endpoints_reference": row["reference_endpoints"],
                "endpoint_multiset_equal": row["endpoint_multiset_equal"],
                "no_cell_or_device_loads": row["unloaded"],
                "top_endpoints": row["top_endpoints"],
            }
        )
    supplies = {
        "vdd": "digital VPWR + VPB of every placed cell + analog vdd; tap/fill VPWR",
        "vss": "digital VGND of every placed cell + analog vss; tap/fill VGND",
        "vddr1": "ring 1 supply only (analog); never merged with vdd/vss or another vddr",
        "vddr2": "ring 2 supply only (analog)",
        "vddr3": "ring 3 supply only (analog)",
        "vddr4": "ring 4 supply only (analog)",
    }
    for r in rows:
        if r["port"] in supplies:
            r["supply_note"] = supplies[r["port"]]
    layers = drc["coverage"]
    unloaded = [r["port"] for r in endpoint["rows"] if r["unloaded"]]
    limitations = [
        {
            "id": "L1",
            "item": "digital standard-cell internals",
            "status": "not checked",
            "detail": "Every sky130_fd_sc_hd cell is an opaque pin-only black box on both sides "
            "(klt extract --abstract-cells). Transistor-level LVS of the cell internals is not done; the cells "
            f"are the PDK's own, and the macro-level digital LVS ({getattr(inp, 'digital_dir_rel', 'layout/trng_digital')}/lvs.json) is cell level too. "
            "What IS checked: every cell's signal and power pin lands on the same net as in the as-built netlist.",
        },
        {
            "id": "L2",
            "item": "digital substrate / VNB and well-body ties",
            "status": "not checked",
            "detail": "VNB is substrate-only and carried by neither side: the reference omits it and the extracted layout "
            "netlist has it stripped (klt 0.8.0 binds it by a LEF-box access-point probe that lands on unrelated nets "
            "for a minority of instances; see README 'VNB under klt 0.8.0'), so nothing here verifies digital "
            "substrate or p-well connectivity. "
            "VPB (n-well) IS carried as a stub pin and tied to vdd on the reference; the endpoint audit proves "
            "every VPB sits on the same net as VPWR.",
        },
        {
            "id": "L3",
            "item": "analog device bodies and well/substrate-tap convention",
            "status": "not checked",
            "detail": "lvs.json body_verification.status is 'unchecked': the pre-extracted-netlist request form "
            "gives klt no layout.deck to establish a tap convention. The four MOSFET terminals (including bulk) "
            "are compared topologically against the reference, nothing more.",
        },
        {
            "id": "L4",
            "item": "device parameters",
            "status": "klt default only",
            "detail": "lvs.json device_parameter_coverage is [] (same as layout/sampler_core/lvs.json); the "
            "comparer's own parameter handling applies and no tolerance or compare_parameters option was set. "
            "No claim beyond 'klt lvs reports no device.property mismatch'.",
        },
        {
            "id": "L5",
            "item": "filler / tap / diode cells",
            "status": "compared as power-only / signal cells, not pruned",
            "detail": f"{ref_facts['power_only_instances']} fill/tap instances (from the routed DEF) are carried as "
            "power-pin-only stubs and compared, not pruned (the subckt-call form has no power-only pruning). The one "
            "antenna diode (sky130_fd_sc_hd__diode_2) is a signal cell from the as-built Verilog. Fill/tap counts "
            "come from the DEF, not from the layout extraction, so a missing tap would mismatch.",
        },
        {
            "id": "L6",
            "item": "power connectivity check (klt power_connectivity)",
            "status": "not applicable to this form",
            "detail": "power_connectivity.status is 'unchecked' for reference.form 'subckt-call'. Power is "
            "instead part of the ordinary compare: every cell's VPWR/VPB/VGND pin is an explicit stub pin on both "
            "sides, tied to vdd/vss in the reference, and the endpoint audit compares the vdd/vss endpoint "
            "multisets in full.",
        },
        {
            "id": "L7",
            "item": "hierarchy",
            "status": "flattened",
            "detail": "Reference and layout are flat: sampler_core's subcircuit hierarchy is expanded in the "
            "reference, the digital module boundary does not exist in the comparison. Which macro a net lives in "
            "is not part of the verdict.",
        },
        {
            "id": "L8",
            "item": "pin names",
            "status": "canonicalised",
            "detail": "klt names an extracted net by all its labels joined with '|'. Each top pin whose label set "
            "contains exactly one whole-block port name is renamed to that port name (verify-whole.py; 123 of 123); "
            "pins with zero or several port names are never repaired (they stay composite and fail the compare). "
            "Pin identity is then anchored by name through options.anchor_top_level_pins.",
        },
        {
            "id": "L9",
            "item": "curated DRC deck",
            "status": "partial rule coverage, audited",
            "detail": f"klt's curated sky130 deck checks {len(layers['rules_checked'])} rules on "
            f"{len(layers['layers_checked'])} layers. It reports {len(layers['rules_skipped'])} deck rules as not run "
            "(coverage.inapplicable, reason no_applicable_geometry; legacy list rules_skipped), and "
            f"{len(layers['layers_in_stream_without_rules'])} layer/datatype pairs in the stream have no rules. "
            f"{AUDIT_MD} / {AUDIT_JSON} (issue #281) check both lists against the flattened stream on the pinned "
            "deck. Table 1 gives each not-run rule's check kind, deck layers, per-layer shape counts, klt's reason and "
            "a verdict (vacuous-confirmed / residual / unresolved). Table 2 gives each unruled layer's shape and text "
            "counts and a verdict (present-unruled / text-or-marker-only); present-unruled layers are a residual gap, "
            "drawn and unchecked. verify-whole.py check fails if either table drifts from the stream, the layer map or "
            "the deck hash. Clean here is not foundry DRC clean: no foundry sign-off runset, and no antenna, density, "
            "seal-ring, latch-up or foundry-only rules.",
        },
        {
            "id": "L10",
            "item": "analog-origin DRC history",
            "status": "resolved upstream, re-verified",
            "detail": ongrid_resolution_detail(inp, pins),
        },
        {
            "id": "L11",
            "item": "extraction is not parasitic / electrical",
            "status": "out of scope",
            "detail": "Schematic-equivalent connectivity only. Coupling between the vdd/vddr routes, IR drop, period "
            "scatter and every DR-0003 section 8 / DR-0009 measurement obligation stay open for #174 and #170.",
        },
        {
            "id": "L13",
            "item": "unloaded boundary pins",
            "status": "endpoint audit vacuous for these ports",
            "detail": f"{len(unloaded)} digital input ports ({unloaded[0]} .. {unloaded[-1]}) have no standard-cell "
            "load in the as-built netlist (the RTL does not use bus_wdata[31:3]), so their endpoint multisets are "
            "empty on both sides and prove nothing. Their identity is covered only by: exactly one extracted pin carries "
            "the name, it is not joined with another port, and options.anchor_top_level_pins pairs it by name with the "
            "reference pin. A short from one of them to a loaded net is still caught (joined pin / net mismatch). "
            "Exchanging the names of two UNLOADED pins is electrically a no-op and is undetectable by construction "
            "(a trial swap of bus_wdata[3]/[4] compared 'match'); the digital swap control therefore uses two loaded bits.",
        },
        {
            "id": "L14",
            "item": "stub pin order",
            "status": "differs, compared by name",
            "detail": "klt extract lists an abstracted stub's pins alphabetically, the reference uses the PDK's pin "
            "order (" + ", ".join(endpoint["stub_pin_order_only_differences"]) + "); the pin sets are identical "
            "and each file's X cards follow its own order, so the endpoint audit (by pin name) is unaffected.",
        },
        warning_review(run["extract"]),
        {
            "id": "L12",
            "item": "area target",
            "status": "Unmet (unchanged)",
            "detail": area_limitation_detail(inp),
        },
    ]
    return {
        "schema_version": 1,
        "not_signoff": not_signoff(pins),
        "ports": len(rows),
        "ports_clean": sum(
            1
            for r in rows
            if r["extracted_pin_unique"] and not r["joined_with_other_port"] and r["lvs_paired_by_name"] and r["endpoint_multiset_equal"]
        ),
        "rows": rows,
        "stub_pin_differences": endpoint["stub_pin_differences"],
        "stub_pin_order_only_differences": endpoint["stub_pin_order_only_differences"],
        "unloaded_ports": unloaded,
        "limitations": limitations,
    }


SUPPLY_LABEL = re.compile(r"^(vdd|vss|gnd|vpwr|vgnd|vpb|vnb|vddr\d*)$", re.IGNORECASE)
RING_PORTS = {"vddr1", "vddr2", "vddr3", "vddr4"}
RING_SUPPLY_LABELS = {"vddr", "g_vddr_m1", "mnt_g", "s1_vddr_m1", "s2_vddr_m1", "s3_vddr_m1", "s4_vddr_m1"}


def split_label_review(ext: dict) -> dict:
    """Check split warnings against the labelled nets and their declared ring pins."""
    warns = [w for w in ext.get("warnings") or [] if w.startswith("label '") and " separate nets" in w]
    pins = set(ext.get("declared_pins") or [])
    nets_by_label = defaultdict(set)
    rail_ports = {}
    for net in ext.get("nets") or []:
        names = set(net["name"].split("|"))
        for name in names:
            nets_by_label[name].add(net["net_id"])
        top_pins = names & pins
        if net["pin"] and len(top_pins) == 1 and top_pins <= RING_PORTS:
            rail_ports[net["net_id"]] = top_pins.pop()

    four_distinct_ports = len(rail_ports) == len(RING_PORTS) and set(rail_ports.values()) == RING_PORTS
    rails, expected, unclassified = [], [], []
    prefixes = []
    for split in ext.get("split_net_labels") or []:
        label, count, ids = split["label"], split["count"], split["nets"]
        prefixes.append(f"label '{label}' is drawn on {count} separate nets (net_id {', '.join(map(str, ids))})")
        net_ids = set(ids)
        if count != len(ids) or len(net_ids) != count or net_ids != nets_by_label[label]:
            unclassified.append(f"{label} (split IDs disagree with distinct labelled nets)")
        elif label in pins:
            unclassified.append(f"{label} (also a top-level pin)")
        elif label in RING_SUPPLY_LABELS:
            if four_distinct_ports and net_ids == rail_ports.keys():
                rails.append(label)
            else:
                unclassified.append(f"{label} (split nets do not map one-to-one to vddr1 through vddr4)")
        elif SUPPLY_LABEL.fullmatch(label) or net_ids & rail_ports.keys():
            unclassified.append(f"{label} (unrecognized split supply label)")
        else:
            expected.append(label)
    if Counter(w.partition(" -- ")[0] for w in warns) != Counter(prefixes):
        unclassified.append("warning text and split_net_labels[] disagree")
    return {"total": len(warns), "rails": sorted(rails), "expected": expected, "unclassified": unclassified}


def warning_review(ext: dict) -> dict:
    """The L15 coverage entry, including its verdict on the extraction warnings."""
    warns = ext.get("warnings") or []
    merged = sum(1 for w in warns if w.startswith("net ") and " merges " in w)
    ignored = ext.get("ignored_layers") or []
    same = [w for w in warns if "onto the same net" in w and "VPB, VPWR" in w]
    n_same = int(same[0].split()[0]) if same else 0
    split = split_label_review(ext)
    individual = sum(
        1
        for w in warns
        if "onto the same net" in w
        or w.startswith("promoted ")
        or w.startswith("kept ")
        or "routing-stack clusters" in w
        or "outside" in w and "connectivity graph" in w
    )
    accounted = merged + split["total"] + individual
    complete = accounted == len(warns) and not split["unclassified"]
    head = f"{len(warns)} klt extract warnings"
    if complete:
        head += ", all classified"
    else:
        head += f", UNCLASSIFIED ({len(warns) - accounted} unrecognized warnings)"
        if split["unclassified"]:
            head += ": " + ", ".join(split["unclassified"])
    detail = (
        f"{head}: {merged} 'net merges N distinct labels' (the analog "
        "macro labels its internal nodes; harmless to connectivity, and the reason pin names need canonicalising, L8); "
        f"{split['total']} \"label 'X' is drawn on N separate nets\" (split labels, "
        "the opposite of a merge: the same label drawn on N nets that are NOT connected, which klt names 'X', 'X$1', ...; "
        f"{len(split['expected'])} are recurring sub-cell labels such as clkb, ctrl, mnab_y and inv_q_y. "
        f"{len(split['rails'])} labels map to the four independent ring supply pins vddr1 through vddr4 "
        f"({', '.join(split['rails']) or 'none'}). See split_net_labels[] and nets[] in extract.json.gz); "
        f"one 'abstract-cells instances resolved two or more pins onto the same net' ({n_same} instance-level groupings: "
        "the VPB=VPWR well tie is the documented one, confirmed rather than hidden; every other grouping involves the "
        "substrate pin VNB, which klt 0.8.0 binds by a LEF-box access-point probe, and is removed by "
        "strip_substrate_pins before comparison, L2 and README 'VNB under klt 0.8.0'); one 'promoted nets from labels below the top cell' (three "
        "analog internal nodes, demoted by the declared pin set - the extracted top has exactly 123 pins); one 'kept N nets "
        "internal: not in the declared pin set'; one dead-metal notice (see verify.json extract.dead_metal: all li1/mcon/met1 "
        "inside the digital macro's hidden cell artwork, none on met2..met5 or in the analog macro or the composition "
        f"routing); one 'layers outside the deck's connectivity graph' ({len(ignored)} layer/datatype pairs listed in "
        "extract.json.gz ignored_layers[]: geometry the curated deck does not treat as conductors; it is invisible to "
        "extraction and therefore NOT examined by this verification)."
    )
    return {"id": "L15", "item": "extraction warnings", "status": "reviewed" if complete else "UNREVIEWED", "detail": detail}


def coverage_markdown(cov: dict) -> str:
    lines = [
        "# Whole-block verification coverage matrix",
        "",
        "Generated by `layout/bin/verify-whole.py` (issue #173). " + cov.get("not_signoff", NOT_SIGNOFF),
        "",
        f"**{cov['ports_clean']} of {cov['ports']} whole-block ports are clean** on all four per-port checks: "
        "exactly one extracted pin carries the port name (not joined with another port), the LVS comparer paired it by "
        "name with the reference pin, and the independent endpoint audit finds the identical multiset of "
        "standard-cell pins / transistor terminals on its layout and reference nets.",
        "",
        "## Per-port",
        "",
        "| port | class | dir | pin unique | not joined | LVS paired | endpoints L/R | equal |",
        "|---|---|---|---|---|---|---|---|",
    ]
    yes = lambda b: "yes" if b else "**NO**"  # noqa: E731
    for r in cov["rows"]:
        lines.append(
            f"| `{r['port']}` | {r['class']} | {r['direction']} | {yes(r['extracted_pin_unique'])} | "
            f"{yes(not r['joined_with_other_port'])} | {yes(r['lvs_paired_by_name'])} | "
            f"{r['endpoints_layout']}/{r['endpoints_reference']} | {yes(r['endpoint_multiset_equal'])} |"
        )
    lines += ["", "## Named limitations (carried into #174 and #170)", "", "| id | item | status | detail |", "|---|---|---|---|"]
    for l in cov["limitations"]:
        lines.append(f"| {l['id']} | {l['item']} | {l['status']} | {l['detail']} |")
    if cov["stub_pin_differences"]:
        lines += ["", "## Stub pin-set differences (layout vs reference)", ""]
        for cell, d in cov["stub_pin_differences"].items():
            lines.append(f"- `{cell}`: layout {d['layout']}, reference {d['reference']}")
    return "\n".join(lines) + "\n"


def warn_summary(lvs: dict) -> list[dict]:
    out = []
    for cat, n in sorted(lvs.get("category_counts", {}).items()):
        errors = lvs.get("category_error_counts", {}).get(cat, 0)
        out.append({"category": cat, "count": n, "error_count": errors})
    return out


def accepted_warnings(lvs: dict) -> list[dict]:
    explained = {
        "topology.top_level_pins_anchored": "intended: options.anchor_top_level_pins asserts each of the 123 top "
        "pins by name; reported as a warning-severity disclosure, not a defect.",
    }
    return [{**w, "explanation": explained.get(w["category"], "UNEXPLAINED")} for w in warn_summary(lvs)]


def baseline_checks(inp: InputsLike, run: dict, endpoint: dict) -> list[str]:
    lvs, ext, canon = run["lvs"], run["extract"], run["canon"]
    errs = []
    if lvs["status"] != "match" or lvs["error_count"] != 0:
        errs.append(f"LVS status {lvs['status']!r}, error_count {lvs['error_count']}")
    if any(w["explanation"] == "UNEXPLAINED" for w in accepted_warnings(lvs)):
        errs.append("LVS reports a warning category with no recorded explanation")
    if canon["ports_missing"] or canon["ports_duplicated"] or canon["joined_pins"]:
        errs.append(f"pin canonicalisation: {canon}")
    if endpoint["mismatched_ports"]:
        errs.append(f"endpoint audit mismatches on ports {endpoint['mismatched_ports']}")
    if endpoint["stub_pin_differences"]:
        errs.append(f"stub pin lists differ: {endpoint['stub_pin_differences']}")
    if lvs["counts"]["pins"]["layout"] != len(inp.ports) or lvs["counts"]["pins"]["reference"] != len(inp.ports):
        errs.append(f"LVS pin counts {lvs['counts']['pins']} != {len(inp.ports)} ports")
    if ext.get("device_count") != 264:
        errs.append(f"extract device_count {ext.get('device_count')} != 264")
    dead = dead_metal_review(inp, ext)
    if dead["outside_digital_macro"] or dead["on_layers_above_met1"]:
        errs.append(f"dead metal outside the digital macro's standard-cell artwork: {dead}")
    return errs


def dead_metal_review(inp: InputsLike, ext: dict) -> dict:
    """klt reports routing-stack clusters that join no extracted net. Inside the
    abstracted digital cells that is the hidden artwork (li1/mcon/met1 of cells
    that are black boxes); anywhere else it would mean an intended connection is
    missing (a stub of composition routing, an unconnected pad), so it is an error."""
    dig = inp.report172["macros"]["dig"]["bbox_um"]
    entries = ext.get("dead_metal") or []
    outside = []
    above = []
    for e in entries:
        bb = e["bbox_um"]
        if not (dig["x0"] <= bb["left"] and bb["right"] <= dig["x1"] and dig["y0"] <= bb["bottom"] and bb["top"] <= dig["y1"]):
            outside.append(e)
        if e["layer"] > 68:
            above.append(e)
    return {
        "clusters": len(entries),
        "by_layer": dict(sorted(Counter(f"{e['layer']}/{e['datatype']}" for e in entries).items())),
        "inside_digital_macro_bbox": len(entries) - len(outside),
        "outside_digital_macro": outside[:5],
        "on_layers_above_met1": above[:5],
        "reading": "all inside the digital macro and all li1/mcon/met1: standard-cell internal artwork hidden by the "
        "abstraction (L1); none on met2..met5 and none in the analog macro or the composition routing",
    }


def stable_lvs_view(lvs: dict) -> dict:
    return {
        "status": lvs["status"],
        "mismatch_count": lvs["mismatch_count"],
        "error_count": lvs["error_count"],
        "category_counts": lvs["category_counts"],
        "counts": lvs["counts"],
        "layout_sha256": lvs["environment"]["layout_sha256"],
        "reference_sha256": lvs["environment"]["reference_sha256"],
    }


def verify_report(b: dict) -> dict:
    run, drc, pins = b["run"], b["drc"], b["pins"]
    ext, lvs = run["extract"], run["lvs"]
    return {
        "schema_version": 1,
        "issue": 173,
        "parent": 170,
        "provisional": True,
        "not_signoff": not_signoff(pins),
        "verdict": "DRC clean (0 violations) and LVS match (0 errors) on the declared mixed-level coverage; "
        "named limitations in coverage.md; no foundry sign-off",
        "inputs_sha256": b["inp"].hashes,
        "reference": {
            "path": f"{VERIFY_REL}/lvs.ref.spice",
            "sha256": sha256_text(b["ref_text"]),
            "facts": b["ref_facts"],
            "generator": "layout/bin/verify-whole.py (build_reference_text) + layout/bin/verify_whole_lib.py",
        },
        "tool_pins": pins,
        "drc": {
            "request": f"{VERIFY_REL}/drc.request.json",
            "report": f"{VERIFY_REL}/drc.json",
            "status": drc["status"],
            "violation_count": drc["violation_count"],
            "deck": drc["provenance"]["deck"],
            "input_content_hash": drc["provenance"]["input"]["content_hash"],
            "rules_checked": len(drc["coverage"]["rules_checked"]),
        },
        "extract": {
            "request": f"{VERIFY_REL}/extract.request.json",
            "report": f"{VERIFY_REL}/extract.json.gz",
            "status": ext["status"],
            "device_count": ext["device_count"],
            "device_counts": ext["device_counts"],
            "net_count": ext["net_count"],
            "pin_count_raw": ext["pin_count"],
            "dead_metal": {k: v for k, v in dead_metal_review(b["inp"], ext).items() if k not in ("outside_digital_macro", "on_layers_above_met1")},
            "abstracted_cell_types": len(ext.get("abstracted_cells") or []),
            "abstracted_instances": sum(c["instance_count"] for c in (ext.get("abstracted_cells") or [])),
            "warning_count": len(ext.get("warnings") or []),
            "raw_netlist_sha256": run["raw_netlist_sha256"],
            "raw_netlist_note": "anonymous $N net numbering is not a stable cross-host contract (klt extract --help); "
            "the canonical netlist hash below is what the LVS report pins",
            "deck": ext["provenance"]["deck"],
        },
        "pin_canonicalisation": run["canon"],
        "lvs": {
            "request": f"{VERIFY_REL}/lvs.request.json",
            "report": f"{VERIFY_REL}/lvs.json",
            "layout_netlist": f"{VERIFY_REL}/trng_whole.layout.spice",
            "layout_netlist_sha256": lvs["environment"]["layout_sha256"],
            "reference_sha256": lvs["environment"]["reference_sha256"],
            "status": lvs["status"],
            "mismatch_count": lvs["mismatch_count"],
            "error_count": lvs["error_count"],
            "counts": lvs["counts"],
            "warnings_reviewed": accepted_warnings(lvs),
            "power_connectivity": lvs["power_connectivity"]["status"],
            "body_verification": lvs["body_verification"]["status"],
        },
        "endpoint_audit": {
            "ports": len(b["endpoint"]["rows"]),
            "mismatched_ports": b["endpoint"]["mismatched_ports"],
            "stub_pin_differences": b["endpoint"]["stub_pin_differences"],
        },
        "coverage": {"matrix": f"{VERIFY_REL}/coverage.json", "ports_clean": b["coverage"]["ports_clean"], "ports": b["coverage"]["ports"]},
    }


def scrub_host(text: str, pdk_root: str) -> str:
    """Make a klt report host-independent: scratch-tree paths become the
    relative paths of the committed layout (files next to the report, the
    stream one level up), repo paths become repo-relative, the PDK root a
    placeholder."""
    text = re.sub(r"/tmp/verify-whole-[^/\"]+/(?:[^/\"]+/)*?trng_whole/verify/", "", text)
    text = re.sub(r"/tmp/verify-whole-[^/\"]+/(?:[^/\"]+/)*?trng_whole/", "../", text)
    text = text.replace(str(REPO_ROOT) + "/layout/trng_whole/verify/", "")
    text = text.replace(str(REPO_ROOT) + "/layout/trng_whole/", "../")
    text = text.replace(str(REPO_ROOT) + "/" + VERIFY_REL + "/", "")
    text = text.replace(str(REPO_ROOT) + "/" + SPEC_REL + "/", "../")
    text = text.replace(str(REPO_ROOT) + "/", "")
    text = text.replace(pdk_root, "${PDK_ROOT}")
    text = text.replace(str(Path.home()), "~")
    return text


_LAYER_BY_GDS = {(69, 20): "m2", (70, 20): "m3", (71, 20): "m4", (72, 20): "m5"}


def terminals(inp: InputsLike, pin: str) -> dict[str, tuple[float, float, str]]:
    nets = [n for n in inp.iface["whole_block_nets"] if n["whole_block_pin"] == pin]
    if not nets:
        dp = next(p for p in inp.iface["digital_pins"] if p["pin"] == pin)
        return {"digital_port": (dp["composed_um"]["x"], dp["composed_um"]["y"], _LAYER_BY_GDS[tuple(dp["layer"])])}
    net = nets[0]
    pts = {}
    a = net["analog_port_composed_um"]
    pts["analog_port"] = (a["x"], a["y"], _LAYER_BY_GDS[tuple(net["analog_port_layer"])])
    if net.get("digital_port_composed_um"):
        d = net["digital_port_composed_um"]
        pts["digital_port"] = (d["x"], d["y"], _LAYER_BY_GDS[tuple(net["digital_port_layer"])])
    if net.get("boundary_pad"):
        p = net["boundary_pad"]
        pts["pad"] = (p["x_um"], p["y_um"], "m5")
    return pts


def swap_reference_nets(ref_text: str, a: str, b: str) -> tuple[str, int]:
    """Swap nets *a* and *b* on every digital standard-cell card of the reference."""
    head, rest = ref_text.split("* ---- digital", 1)
    dig, tail = rest.split(".ends trng_whole", 1)
    count = 0
    out = []
    for line in dig.split("\n"):
        if line.startswith("X"):
            toks = line.split(" ")
            new = [b if t == a else a if t == b else t for t in toks]
            count += sum(1 for x, y in zip(toks, new) if x != y)
            line = " ".join(new)
        out.append(line)
    return head + "* ---- digital" + "\n".join(out) + ".ends trng_whole" + tail, count


def ref_neighbors(ref_text: str, nets: list[str]) -> tuple[set[str], set[str]]:
    """Names (as klt reports them: upper-case, leading ``X`` dropped) of the
    reference cards attached to *nets*, plus the instance-path prefixes of the
    analog ones (``Xa_sr1_Misp`` -> ``A_SR1_``). An LVS error that cannot name
    a net by label (a swapped identity makes the *devices around it* differ)
    is still about that net when it names one of these."""
    top = parse_subckts(ref_text)[TOP]
    exact: set[str] = set()
    prefixes: set[str] = set()
    for card in top["cards"]:
        body = [t for t in card[1:] if "=" not in t]
        if any(n in body[:-1] for n in nets):
            name = card[0][1:].upper()
            exact.add(name)
            if name.startswith("A_"):
                prefixes.add(name.rsplit("_", 1)[0] + "_")
    return exact, prefixes


def error_sample(lvs: dict, limit: int = 12) -> list[dict]:
    out = []
    for m in lvs.get("mismatches", []):
        if m["severity"] != "error":
            continue
        out.append({k: m.get(k) for k in ("category", "description", "side", "net", "device", "property", "instance", "subcircuit", "details")})
        if len(out) >= limit:
            break
    return out


def pin_evidence(canon: dict, nets: list[str]) -> dict:
    return {
        "ports_missing": [n for n in nets if n in canon["ports_missing"]],
        "joined_pins": {k: v for k, v in canon["joined_pins"].items() if any(n in v for n in nets)},
    }
