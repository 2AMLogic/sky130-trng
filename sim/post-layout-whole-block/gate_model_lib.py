#!/usr/bin/env python3
"""The importable library half of the gate-level digital model generator
(issues #776, #815).

Everything the gate-level generator needs to READ its inputs, split out of
the hyphenated CLI script verbatim: the structural post-route Verilog parser
(``parse_verilog``), the targeted streaming Liberty ``.lib`` parser
(``extract_cell_blocks``), the recursive-descent Liberty Boolean-function
compiler (``compile_function`` / ``truth_table``) and the 2-D NLDM bilinear
interpolator (``NldmTable`` / ``CellModel``).

Since #815 it also hosts the XSPICE **emitter** (``build_gate_model`` and its
helpers): the 12-point coupled grid (``make-requests.py --set grid``) builds
one gate model per matrix point in process, and shares that code by import
-- never by executing the sibling CLI (#804). Since #862 every primitive the
emitter writes carries ONE delay, the Liberty rise/fall pair's maximum, in
both directions (``ONE_DELAY_RULE``): with an asymmetric pair the XSPICE event
kernel can remove a primitive's pending, slower transition and revive it after
a rejected analog step, and the gate then sits at a value its inputs do not
imply (``records/20261130-223000-697d5750.md``). The directed testbench deck
assembly, the ``klt``/``ngspice`` environment probes and the CLI entry point
stay in ``make-gate-model.py``, which imports and re-exports these symbols so
its ``load_module`` callers are unchanged, while the unit tests and the
analysis tools import the frontend directly from here instead of executing
the CLI module.

Pure text work, stdlib only plus this repo's own stdlib-only modules (``re``,
``pathlib.Path``, ``layout/bin/_hashing`` and ``program.boundary_signals``,
the DR-0017 boundary the emitter asserts the netlist against): no ``klt``, no
PDK, no ``ngspice``, no ``subprocess``, no ``pvt_deck_map`` -- the same
library seam ``layout/bin/verify_whole_lib.py`` cut for ``verify-whole.py``
(#173, #495).
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "layout" / "bin"))
sys.path.insert(0, str(HERE))
from _hashing import sha256_file  # noqa: E402
import program as P  # noqa: E402

CELL_PREFIX = "sky130_fd_sc_hd__"

#: XSPICE refuses any delay parameter below 1 ps ("Value 0 below limit 1e-12 for
#: parameter 'clk_delay'"), so that floor -- not 0 -- is the generator's "no
#: delay". It is three orders of magnitude below the smallest cell delay in this
#: deck (the fastest cell_rise here is ~60 ps), so it is not a modelling choice.
MIN_DELAY_S = 1e-12


# --------------------------------------------------------------------------
# Verilog (structural, post-route) parsing
# --------------------------------------------------------------------------

_COMMENT_RE = re.compile(r"//[^\n]*|/\*.*?\*/", re.S)
_MODULE_RE = re.compile(r"\bmodule\s+(\w+)\s*\((.*?)\)\s*;", re.S)
_PORTDIR_RE = re.compile(r"^\s*(input|output|inout)\s+(?:\[(\d+)\s*:\s*(\d+)\]\s+)?(\w+)\s*;",
                         re.M)
_INST_RE = re.compile(r"\b(" + CELL_PREFIX + r"[A-Za-z0-9_]+)\s+(\S+)\s*\((.*?)\)\s*;", re.S)
_CONN_RE = re.compile(r"\.(\w+)\s*\(\s*([^)]*?)\s*\)")
_ASSIGN_RE = re.compile(r"\bassign\s+([^=;]+?)\s*=\s*([^;]+?)\s*;")


def netname(token: str) -> str:
    """A routed-netlist net/instance token as a flat, bracket-free SPICE name.

    Agrees with ``make-netlist.py:_normalise_name`` (the live owner of the
    committed ``trng_whole.sim.spice.gz`` names) on every plain ``name[i]``
    token, and additionally handles the two forms it does not: Yosys
    **escaped identifiers** (``\raw_mem[3] [30]``, where the escape ends at
    the space and ``[30]`` is a bit-select on it) and the resulting
    multi-dimensional names (``raw_mem[3][30]`` -> ``raw_mem_3__30_``).
    576 connections in the committed netlist use the escaped form, so this
    is load-bearing, not defensive.
    """
    t = token.strip()
    if t.startswith("\\"):
        t = t[1:]
    t = re.sub(r"\s+", "", t)
    return t.replace("$", "z").replace("[", "_").replace("]", "_")


def register_of(net: str) -> str:
    """The RTL register a ``dn_`` net belongs to: ``dn_raw_count_5_`` ->
    ``raw_count``, ``dn_raw_mem_0__30_`` -> ``raw_mem``; an internal net
    (``dn__0015__0_``) keeps its own name (#853: the raw-FIFO census probe
    and the hold / setup table name registers through it)."""
    body = net[3:] if net.startswith("dn_") else net
    stripped = re.sub(r"(?:_+\d+)+_$", "", body)
    return stripped if stripped else body


class Design:
    """The parsed routed netlist: ports, instances, assign aliases."""

    def __init__(self, module: str, ports: list[tuple[str, str, int | None, int | None]],
                 instances: list[tuple[str, str, dict[str, str]]],
                 aliases: dict[str, str]):
        self.module = module
        #: [(name, direction, msb, lsb)] in module-header order
        self.ports = ports
        #: [(cell_type, instance_name, {pin: raw_net})]
        self.instances = instances
        #: {lhs_net: rhs_net} from ``assign`` statements
        self.aliases = aliases

    # -- port expansion ----------------------------------------------------
    def port_bits(self, direction: str | None = None) -> list[str]:
        """Scrubbed, bit-expanded port names, in declaration order."""
        out: list[str] = []
        for name, d, msb, lsb in self.ports:
            if direction is not None and d != direction:
                continue
            if msb is None:
                out.append(name)
            else:
                step = 1 if lsb <= msb else -1
                for i in range(msb, lsb - step, -step):
                    out.append(netname(f"{name}[{i}]"))
        return out

    def canon(self, net: str) -> str:
        """Follow ``assign`` aliases to the net that is actually driven."""
        seen = set()
        cur = net
        while cur in self.aliases:
            if cur in seen:
                raise GateModelError(f"assign alias cycle at net {net!r}")
            seen.add(cur)
            cur = self.aliases[cur]
        return cur

    def cell_histogram(self) -> dict[str, int]:
        h: dict[str, int] = {}
        for cell, _, _ in self.instances:
            h[cell] = h.get(cell, 0) + 1
        return h


class GateModelError(RuntimeError):
    """Any condition on which the generator must fail closed."""


def parse_verilog(path: Path) -> Design:
    text = _COMMENT_RE.sub(" ", path.read_text())
    m = _MODULE_RE.search(text)
    if not m:
        raise GateModelError(f"{path}: no module header found")
    module = m.group(1)
    header_order = [t.strip() for t in m.group(2).replace("\n", " ").split(",") if t.strip()]
    decls: dict[str, tuple[str, int | None, int | None]] = {}
    for d, msb, lsb, name in _PORTDIR_RE.findall(text):
        decls[name] = (d, int(msb) if msb else None, int(lsb) if lsb else None)
    missing = [p for p in header_order if p not in decls]
    if missing:
        raise GateModelError(f"{path}: ports with no direction declaration: {missing}")
    ports = [(p, *decls[p]) for p in header_order]

    instances: list[tuple[str, str, dict[str, str]]] = []
    for cell, inst, conns in _INST_RE.findall(text):
        pins: dict[str, str] = {}
        for pin, net in _CONN_RE.findall(conns):
            flat = netname(net)
            if not flat:
                # `.Y()` -- an explicitly unconnected pin. The router writes
                # CTS dummy loads either way (omitting .Y entirely in the
                # committed netlist), and both forms must mean the same thing:
                # the pin is not connected, so it gets no net at all.
                continue
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", flat):
                raise GateModelError(
                    f"{path}: instance {inst} ({cell}) pin .{pin} connects to "
                    f"{net.strip()!r}, which is not a usable SPICE net name")
            pins[pin] = flat
        if not pins:
            raise GateModelError(f"{path}: instance {inst} of {cell} has no connections")
        instances.append((cell, netname(inst), pins))
    if not instances:
        raise GateModelError(f"{path}: no {CELL_PREFIX}* instances found")

    # collision guard (make-netlist.py has the analogous one for its own
    # token transforms): netname() must stay injective over the netlist's
    # distinct raw tokens, or two different nets would merge silently.
    raw_tokens: dict[str, str] = {}
    for cell, inst, conns in _INST_RE.findall(text):
        for _, net in _CONN_RE.findall(conns):
            flat = netname(net)
            if not flat:
                continue
            prev = raw_tokens.setdefault(flat, net.strip())
            if prev != net.strip():
                raise GateModelError(
                    f"{path}: net name collision -- {prev!r} and {net.strip()!r} "
                    f"both flatten to {flat!r}")

    aliases: dict[str, str] = {}
    for lhs, rhs in _ASSIGN_RE.findall(text):
        l, r = netname(lhs), netname(rhs)
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", r):
            raise GateModelError(f"{path}: unsupported assign right-hand side {rhs!r}")
        if l in aliases:
            raise GateModelError(f"{path}: net {l!r} assigned twice")
        aliases[l] = r
    return Design(module, ports, instances, aliases)


# --------------------------------------------------------------------------
# Liberty parsing (targeted: only the cells the netlist actually uses)
# --------------------------------------------------------------------------

_GROUP_RE = re.compile(r"^(\w+)\s*\((.*)\)\s*\{$")
_ATTR_RE = re.compile(r"^(\w+)\s*:\s*(.*?)\s*;$")
_CALL_RE = re.compile(r"^(\w+)\s*\((.*)\)\s*;$")
#: delay arcs this generator reduces; constraint arcs (setup/hold/recovery/
#: removal/min_pulse_width) carry no cell_rise/cell_fall and are ignored.
DELAY_ARC_TYPES = {"combinational", "combinational_rise", "combinational_fall",
                   "rising_edge", "falling_edge", "clear", "preset",
                   "three_state_enable", "three_state_disable"}


def _logical_lines(text: str):
    """Liberty logical lines: backslash continuations joined, blanks dropped."""
    buf = ""
    for raw in text.splitlines():
        s = raw.strip()
        if not s or s.startswith("//"):
            continue
        if s.endswith("\\"):
            buf += s[:-1]
            continue
        yield buf + s
        buf = ""
    if buf:
        yield buf


class LibGroup:
    """A Liberty group: its ``(args)``, scalar attributes and child groups."""

    __slots__ = ("kind", "args", "attrs", "calls", "groups")

    def __init__(self, kind: str, args: str):
        self.kind = kind
        self.args = [a.strip().strip('"') for a in args.split(",")] if args.strip() else []
        self.attrs: dict[str, str] = {}
        self.calls: dict[str, str] = {}
        self.groups: list[LibGroup] = []

    def first(self, kind: str, arg0: str | None = None) -> "LibGroup | None":
        for g in self.groups:
            if g.kind == kind and (arg0 is None or (g.args and g.args[0] == arg0)):
                return g
        return None

    def all(self, kind: str) -> list["LibGroup"]:
        return [g for g in self.groups if g.kind == kind]


def parse_liberty_group(lines: list[str]) -> LibGroup:
    """Parse one balanced ``kind (args) { ... }`` from ``lines[0]``."""
    g = _GROUP_RE.match(lines[0])
    if not g:
        raise GateModelError(f"not a Liberty group opener: {lines[0]!r}")
    root = LibGroup(g.group(1), g.group(2))
    stack = [root]
    for ln in lines[1:]:
        if ln == "}" or ln.startswith("}"):
            stack.pop()
            if not stack:
                break
            continue
        m = _GROUP_RE.match(ln)
        if m:
            child = LibGroup(m.group(1), m.group(2))
            stack[-1].groups.append(child)
            stack.append(child)
            continue
        m = _ATTR_RE.match(ln)
        if m:
            stack[-1].attrs[m.group(1)] = m.group(2).strip().strip('"')
            continue
        m = _CALL_RE.match(ln)
        if m:
            stack[-1].calls[m.group(1)] = m.group(2)
            continue
        # anything else (e.g. a bare `define(...)` variant) is not needed here
    return root


def extract_cell_blocks(
    lib_path: Path, wanted: set[str]
) -> tuple[dict[str, LibGroup], dict[str, str], dict[str, LibGroup]]:
    """Return ({cell_name: parsed group}, library attributes, lut templates).

    Streams the deck (13 MB for ``tt_025C_1v80``) and parses only the wanted
    ``cell`` blocks, so the whole library is never materialised as an AST.

    The library-level ``lu_table_template`` groups are collected **by name**.
    They cannot be read from the flat ``header`` dict: ``header`` folds every
    library-level attribute line in with ``setdefault``, so a template's
    ``variable_1`` lands there from whichever template appears first in the
    deck -- for the pinned deck that is ``power_inputs_1``'s
    ``input_transition_time``, 13 lines before ``del_1_7_7``. NldmTable reads
    each table's own template by the name in the table group's arg.
    """
    header: dict[str, str] = {}
    blocks: dict[str, LibGroup] = {}
    templates: dict[str, LibGroup] = {}
    collecting: list[str] | None = None
    collect_kind = ""                 # "cell" | "lu_table_template"
    depth = 0
    name = ""
    in_library = False
    for ln in _logical_lines(lib_path.read_text()):
        if collecting is None:
            g = _GROUP_RE.match(ln)
            if g and g.group(1) == "cell":
                # the library-level attribute block ends at the first cell
                in_library = False
                cand = g.group(2).strip().strip('"')
                if cand in wanted:
                    collecting = [ln]
                    depth = 1
                    name = cand
                    collect_kind = "cell"
                continue
            if g and g.group(1) == "lu_table_template":
                cand = g.group(2).strip().strip('"')
                collecting = [ln]
                depth = 1
                name = cand
                collect_kind = "lu_table_template"
                continue
            if g and g.group(1) == "library":
                in_library = True
                continue
            if in_library:
                a = _ATTR_RE.match(ln)
                if a:
                    header.setdefault(a.group(1), a.group(2).strip().strip('"'))
                c = _CALL_RE.match(ln)
                if c:
                    header.setdefault(c.group(1), c.group(2))
            continue
        collecting.append(ln)
        if _GROUP_RE.match(ln):
            depth += 1          # a group-opener line opens exactly one group
        depth -= ln.count("}")
        if depth <= 0:
            parsed = parse_liberty_group(collecting)
            if collect_kind == "cell":
                blocks[name] = parsed
            else:
                templates[name] = parsed
            collecting = None
    if collecting is not None:
        raise GateModelError(f"{lib_path}: unterminated {collect_kind} block for {name!r}")
    return blocks, header, templates


# --------------------------------------------------------------------------
# Liberty boolean function -> truth table
# --------------------------------------------------------------------------

_TOK_RE = re.compile(r"\s*(?:(?P<id>[A-Za-z_][A-Za-z0-9_]*)|(?P<num>[01])|(?P<op>[!~&*|+^()']))")


def _tokenize(expr: str) -> list[tuple[str, str]]:
    toks: list[tuple[str, str]] = []
    i = 0
    while i < len(expr):
        if expr[i].isspace():
            i += 1
            continue
        m = _TOK_RE.match(expr, i)
        if not m or m.end() == i:
            raise GateModelError(f"unparseable Liberty function at {expr[i:]!r} in {expr!r}")
        kind = "id" if m.group("id") else ("num" if m.group("num") else "op")
        toks.append((kind, m.group(kind)))
        i = m.end()
    return toks


class _FuncParser:
    """Recursive-descent parser for a Liberty ``function`` expression.

    Grammar (precedence low to high; Liberty binds ``^`` TIGHTER than
    ``&``/``*`/juxtaposition, so ``A ^ B & C`` is ``(A ^ B) & C``)::

        or    := and (('|' | '+') and)*
        and   := xor (('&' | '*')? xor)*       # juxtaposition is AND
        xor   := not ('^' not)*
        not   := ('!' | '~') not | atom ("'")*
        atom  := ident | '0' | '1' | '(' or ')'
    """

    def __init__(self, toks: list[tuple[str, str]], pins: set[str], expr: str):
        self.toks = toks
        self.i = 0
        self.pins = pins
        self.expr = expr

    def peek(self):
        return self.toks[self.i] if self.i < len(self.toks) else (None, None)

    def parse(self):
        node = self.p_or()
        if self.i != len(self.toks):
            raise GateModelError(f"trailing tokens in Liberty function {self.expr!r}")
        return node

    def p_or(self):
        node = self.p_and()
        while self.peek() in (("op", "|"), ("op", "+")):
            self.i += 1
            node = ("or", node, self.p_and())
        return node

    def p_and(self):
        node = self.p_xor()
        while True:
            k, v = self.peek()
            if (k, v) in (("op", "&"), ("op", "*")):
                self.i += 1
                node = ("and", node, self.p_xor())
            elif k == "id" or k == "num" or (k, v) in (("op", "("), ("op", "!"), ("op", "~")):
                node = ("and", node, self.p_xor())  # juxtaposition
            else:
                return node

    def p_xor(self):
        node = self.p_not()
        while self.peek() == ("op", "^"):
            self.i += 1
            node = ("xor", node, self.p_not())
        return node

    def p_not(self):
        k, v = self.peek()
        if (k, v) in (("op", "!"), ("op", "~")):
            self.i += 1
            return ("not", self.p_not())
        node = self.p_atom()
        while self.peek() == ("op", "'"):
            self.i += 1
            node = ("not", node)
        return node

    def p_atom(self):
        k, v = self.peek()
        if k == "id":
            if v not in self.pins:
                raise GateModelError(
                    f"Liberty function {self.expr!r} references {v!r}, not an input pin")
            self.i += 1
            return ("pin", v)
        if k == "num":
            self.i += 1
            return ("const", int(v))
        if (k, v) == ("op", "("):
            self.i += 1
            node = self.p_or()
            if self.peek() != ("op", ")"):
                raise GateModelError(f"unbalanced parentheses in {self.expr!r}")
            self.i += 1
            return node
        raise GateModelError(f"unexpected token {v!r} in Liberty function {self.expr!r}")


def compile_function(expr: str, pins: set[str]):
    """Return ``f(bits: dict[pin, int]) -> int`` for a Liberty function."""
    ast = _FuncParser(_tokenize(expr), pins, expr).parse()

    def ev(node, bits):
        op = node[0]
        if op == "pin":
            return bits[node[1]]
        if op == "const":
            return node[1]
        if op == "not":
            return 1 - ev(node[1], bits)
        a = ev(node[1], bits)
        b = ev(node[2], bits)
        if op == "and":
            return a & b
        if op == "or":
            return a | b
        return a ^ b

    return lambda bits: ev(ast, bits)


def truth_table(expr: str, in_pins: list[str]) -> str:
    """``d_genlut`` ``table_values`` for ``expr`` over ``in_pins``.

    MEASURED ordering (ngspice-47 on the dispatch host, 4 one-hot
    ``table_values`` against all four input combinations): the table index is
    ``sum(bit_k << k)`` where ``bit_k`` is the **k-th node of the A-device's
    input vector**, i.e. the FIRST connected input is the least significant
    bit. ``in_pins`` is emitted in this same order.
    """
    f = compile_function(expr, set(in_pins))
    n = len(in_pins)
    out = []
    for idx in range(1 << n):
        bits = {p: (idx >> k) & 1 for k, p in enumerate(in_pins)}
        out.append("1" if f(bits) else "0")
    return "".join(out)


# --------------------------------------------------------------------------
# NLDM table -> scalar delay
# --------------------------------------------------------------------------

def _numbers(s: str) -> list[float]:
    return [float(x) for x in re.findall(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", s)]


class NldmTable:
    """A Liberty 2-D ``cell_rise``/``cell_fall`` table with bilinear lookup."""

    #: the only axis spellings ``at(slew, load)`` is validated for: the row
    #: index must be the input transition (slew), the column the output load.
    #: These are the axes of the pinned deck's ``del_1_7_7`` and its siblings;
    #: a template that swaps them would be read transposed, silently.
    SLEW_AXIS = "input_net_transition"
    LOAD_AXIS = "total_output_net_capacitance"

    def __init__(self, group: LibGroup, where: str,
                 templates: dict[str, LibGroup]):
        self.where = where
        tname = group.args[0] if group.args else ""
        tmpl = templates.get(tname)
        if tmpl is None:
            raise GateModelError(
                f"{where}: table references lu_table_template {tname!r}, "
                f"which the deck does not define")
        v1, v2 = tmpl.attrs.get("variable_1"), tmpl.attrs.get("variable_2")
        if v1 != self.SLEW_AXIS or v2 != self.LOAD_AXIS:
            raise GateModelError(
                f"{where}: lu_table_template {tname!r} indexes "
                f"({v1!r}, {v2!r}), not ({self.SLEW_AXIS!r}, "
                f"{self.LOAD_AXIS!r}); at(slew, load) would read it "
                f"transposed -- refusing")
        i1 = group.calls.get("index_1")
        i2 = group.calls.get("index_2")
        vals = group.calls.get("values")
        if i1 is None or vals is None:
            raise GateModelError(f"{where}: table without index_1/values")
        self.index_1 = _numbers(i1)
        self.index_2 = _numbers(i2) if i2 is not None else [0.0]
        flat = _numbers(vals)
        n1, n2 = len(self.index_1), len(self.index_2)
        if len(flat) != n1 * n2:
            raise GateModelError(
                f"{where}: {len(flat)} values for a {n1}x{n2} table")
        self.values = [flat[r * n2:(r + 1) * n2] for r in range(n1)]

    @staticmethod
    def _bracket(axis: list[float], x: float) -> tuple[int, int, float]:
        """(lo, hi, frac) for ``x`` on ``axis``, CLAMPED (never extrapolated)."""
        if len(axis) == 1 or x <= axis[0]:
            return 0, 0, 0.0
        if x >= axis[-1]:
            n = len(axis) - 1
            return n, n, 0.0
        hi = next(i for i in range(1, len(axis)) if axis[i] >= x)
        lo = hi - 1
        span = axis[hi] - axis[lo]
        return lo, hi, 0.0 if span == 0 else (x - axis[lo]) / span

    def at(self, slew: float, load: float) -> float:
        r0, r1, fr = self._bracket(self.index_1, slew)
        c0, c1, fc = self._bracket(self.index_2, load)
        v00, v01 = self.values[r0][c0], self.values[r0][c1]
        v10, v11 = self.values[r1][c0], self.values[r1][c1]
        top = v00 + (v01 - v00) * fc
        bot = v10 + (v11 - v10) * fc
        return top + (bot - top) * fr


class CellModel:
    """One Liberty cell reduced to what the generator needs."""

    def __init__(self, name: str, group: LibGroup,
                 templates: dict[str, LibGroup]):
        self.name = name
        self.inputs: list[str] = []
        self.outputs: list[str] = []
        self.capacitance: dict[str, float] = {}
        self.function: dict[str, str] = {}
        #: {out_pin: [(related_pin, timing_type, NldmTable|None rise, fall)]}
        self.arcs: dict[str, list[tuple[str, str, NldmTable | None, NldmTable | None]]] = {}
        for pin in group.all("pin"):
            pname = pin.args[0] if pin.args else ""
            direction = pin.attrs.get("direction")
            if direction == "input":
                self.inputs.append(pname)
                cap = pin.attrs.get("capacitance")
                self.capacitance[pname] = float(cap) if cap is not None else 0.0
            elif direction == "output":
                self.outputs.append(pname)
                if "function" in pin.attrs:
                    self.function[pname] = pin.attrs["function"]
                arcs = []
                for t in pin.all("timing"):
                    ttype = t.attrs.get("timing_type", "combinational")
                    if ttype not in DELAY_ARC_TYPES:
                        continue
                    rise = t.first("cell_rise")
                    fall = t.first("cell_fall")
                    arcs.append((
                        t.attrs.get("related_pin", "?"), ttype,
                        NldmTable(rise, f"{name}/{pname}/cell_rise",
                                  templates) if rise else None,
                        NldmTable(fall, f"{name}/{pname}/cell_fall",
                                  templates) if fall else None,
                    ))
                self.arcs[pname] = arcs
        self.inputs.sort()
        self.outputs.sort()
        #: the ``ff`` group, when this is a sequential cell
        self.ff = group.first("ff")

    def is_sequential(self) -> bool:
        return self.ff is not None

    def delays(self, slew: float, load: float, out_pin: str) -> tuple[float, float]:
        """(rise_s, fall_s): the Liberty pair, max over every delay arc
        reaching ``out_pin``."""
        arcs = self.arcs.get(out_pin) or []
        rises = [a[2].at(slew, load) for a in arcs if a[2] is not None]
        falls = [a[3].at(slew, load) for a in arcs if a[3] is not None]
        if not rises or not falls:
            raise GateModelError(
                f"{self.name}/{out_pin}: no cell_rise/cell_fall delay arc "
                f"(arcs: {[(a[0], a[1]) for a in arcs]})")
        # Liberty time_unit is 1 ns; XSPICE floors any delay at MIN_DELAY_S
        return (max(max(rises) * 1e-9, MIN_DELAY_S),
                max(max(falls) * 1e-9, MIN_DELAY_S))

    def delay(self, slew: float, load: float, out_pin: str) -> float:
        """The ONE delay both directions of ``out_pin`` are emitted with: the
        Liberty pair's maximum (issue #862, ``ONE_DELAY_RULE``). The pair
        itself is still ``delays()`` -- reported, not emitted."""
        return max(self.delays(slew, load, out_pin))


def load_liberty_cells(liberty_path: Path, wanted: set[str],
                       expected_threshold_pct: float = P.EXPECTED_THRESHOLD_PCT,
                       ) -> tuple[dict[str, CellModel], float]:
    """The wanted cells of one Liberty deck, reduced, and the deck's input
    threshold (``(cells, threshold_pct)``).

    One deck serves several matrix points (``pvt_deck_map`` maps 12 points
    onto 8 decks), so the caller caches this per deck. Fails closed -- the
    same three refusals ``make-gate-model.py`` always raised -- on a cell the
    deck does not define, a deck without ``input_threshold_pct_rise/_fall``,
    asymmetric thresholds (one ``adc_bridge`` band cannot represent them) or
    a threshold other than ``expected_threshold_pct`` (the bridge band is
    derived for that one).
    """
    blocks, header, templates = extract_cell_blocks(liberty_path, wanted)
    absent = sorted(wanted - set(blocks))
    if absent:
        raise GateModelError(
            f"{liberty_path.name} has no cell block for {absent} -- refusing to write")
    thr_rise = header.get("input_threshold_pct_rise")
    thr_fall = header.get("input_threshold_pct_fall")
    if thr_rise is None or thr_fall is None:
        raise GateModelError(f"{liberty_path.name}: no input_threshold_pct_rise/_fall")
    if float(thr_rise) != float(thr_fall):
        raise GateModelError(
            f"{liberty_path.name}: asymmetric input thresholds {thr_rise}/{thr_fall}; "
            f"a single adc_bridge band cannot represent them")
    threshold_pct = float(thr_rise)
    if threshold_pct != expected_threshold_pct:
        raise GateModelError(
            f"{liberty_path.name}: input_threshold_pct is {threshold_pct}, not "
            f"{expected_threshold_pct}; the bridge band assumption needs re-deriving")
    return {name: CellModel(name, g, templates) for name, g in blocks.items()}, threshold_pct


# --------------------------------------------------------------------------
# Gate model construction (the XSPICE emitter; issue #486, here since #815)
# --------------------------------------------------------------------------

#: input slew operating point (ns) -- reduction 3 in make-gate-model.py's
#: module docstring
DEFAULT_SLEW_NS = 0.1
#: output-port load (pF) -- the deck's "outputs are unloaded" assumption
DEFAULT_PORT_LOAD_PF = 0.0
#: bridge transition times (s) for dac_bridge; 100 ps, the deck's own PULSE edge
DAC_EDGE_S = 100e-12
#: the routed structural netlist every gate model is emitted from
ROUTED_V = P.ROUTED_V

#: issue #862 -- every primitive is emitted with ONE delay, the maximum of its
#: Liberty rise/fall pair, in both directions. records/20261130-223000-697d5750:
#: under the coupled deck an a21oi (rise 113 ps, fall 44 ps) whose two inputs
#: moved 10.8 ps apart answered the first input and never the second. In
#: ngspice-47's event kernel a new output event scheduled BEFORE a pending one
#: on the same output splices in ahead of it and marks it ``removed``
#: (EVTqueue_output); that is only possible when the pending transition is the
#: slower one. The remover is then consumed ahead of a projected timepoint
#: (dctran.c), and a rejected analog step backed out between the remover's
#: and the removed event's times resets the queue's ``current`` onto the
#: removed event without testing the flag (EVTbackup_output_queue): it fires,
#: its input events are already consumed, and the gate sits at a value its
#: inputs do not imply until the next clock. With one delay per primitive its
#: own events are always posted in chronological order, nothing is ever
#: spliced before anything, and no backup can revive anything. The cost is
#: that the faster direction of every asymmetric pair waits for the slower
#: one (never more than the pair's difference, recorded per deck in the
#: manifest); the real-engine reproducer is in sim/tests/test_gate_model.py.
ONE_DELAY_RULE = ("one delay per primitive in both directions, the Liberty rise/fall "
                  "pair's maximum at the operating point (#862): an asymmetric pair "
                  "lets the XSPICE event kernel schedule a primitive's response to a "
                  "later input before a pending, slower response to an earlier one "
                  "(EVTqueue_output marks the pending event removed), and a rejected "
                  "analog step backed out between the remover's and the removed "
                  "event's times revives it (EVTbackup_output_queue, ngspice-47) -- the "
                  "gate then sits at a value its inputs do not imply. With one delay "
                  "the primitive's own events are always posted in order and nothing "
                  "is ever removed")


def _eng(x: float) -> str:
    return f"{x:.6g}"


#: ngspice's card reader is line-oriented; the vector-valued bridge cards would
#: otherwise be single lines of several thousand characters. Wrap them with the
#: standard SPICE ``+`` continuation instead of relying on an unbounded reader.
WRAP_COLS = 110


def wrap_card(card: str) -> list[str]:
    """Split a long SPICE card into ``+``-continued lines at token boundaries."""
    toks = card.split(" ")
    lines: list[str] = []
    cur = toks[0]
    for tok in toks[1:]:
        if len(cur) + 1 + len(tok) > WRAP_COLS and len(cur.strip()) > 1:
            lines.append(cur)
            cur = "+ " + tok
        else:
            cur += " " + tok
    lines.append(cur)
    return lines


class GateModel:
    def __init__(self, body: list[str], manifest: dict):
        self.body = body
        self.manifest = manifest

    def text(self) -> str:
        return "\n".join(self.body) + "\n"


def _ff_pin(expr: str, pins: set[str], where: str) -> tuple[str, bool]:
    """Parse an ``ff`` group expression that must be ``PIN`` or ``!PIN``."""
    e = expr.strip()
    inverted = False
    if e.startswith("!") or e.startswith("~"):
        inverted = True
        e = e[1:].strip()
    if e.endswith("'"):
        inverted = not inverted
        e = e[:-1].strip()
    if e not in pins:
        raise GateModelError(f"{where}: {expr!r} is not a bare input pin")
    return e, inverted


def build_gate_model(design: Design, lib: dict[str, CellModel], *, supply_v: float,
                     slew_ns: float, port_load_pf: float, liberty_path: Path,
                     liberty_sha256: str, threshold_pct: float) -> GateModel:
    """Emit the gate-level body. Raises on anything that must fail closed."""
    # -- 1. resolve nets, find drivers, check the structure -----------------
    in_ports = set(design.port_bits("input")) | set(design.port_bits("inout"))
    out_ports = design.port_bits("output")
    drivers: dict[str, str] = {}      # net -> "port" | instance name
    receivers: dict[str, list[tuple[str, str]]] = {}  # net -> [(cell, pin)]
    for net in in_ports:
        drivers[design.canon(net)] = "port"

    for cell, inst, pins in design.instances:
        cm = lib.get(cell)
        if cm is None:
            raise GateModelError(
                f"instance {inst}: cell {cell} is not in {liberty_path.name} "
                f"(no primitive mapping; refusing to write a partial model)")
        unknown = sorted(set(pins) - set(cm.inputs) - set(cm.outputs))
        if unknown:
            raise GateModelError(
                f"instance {inst} ({cell}): connected pins {unknown} are not "
                f"input/output pins of the Liberty cell")
        for pin, net in pins.items():
            cnet = design.canon(net)
            if pin in cm.outputs:
                if cnet in drivers:
                    raise GateModelError(
                        f"net {cnet!r} driven by both {drivers[cnet]} and {inst}")
                drivers[cnet] = inst
            else:
                receivers.setdefault(cnet, []).append((cell, pin))

    undriven = sorted({n for n in receivers if n not in drivers} |
                      {design.canon(p) for p in out_ports if design.canon(p) not in drivers})
    if undriven:
        raise GateModelError(f"nets read or exported but never driven: {undriven[:10]}")

    # -- 2. per-net capacitive load (reduction 2) ---------------------------
    load_pf: dict[str, float] = {}
    for net, rs in receivers.items():
        load_pf[net] = sum(lib[c].capacitance.get(p, 0.0) for c, p in rs)
    for p in out_ports:
        cnet = design.canon(p)
        load_pf[cnet] = load_pf.get(cnet, 0.0) + port_load_pf

    # -- 3. emit ------------------------------------------------------------
    dn = lambda net: f"dn_{net}"  # noqa: E731  digital node namespace
    # issue #843: every adc_bridge is one comparator -- in_low == in_high at
    # the Liberty deck's own threshold (read from the deck and asserted to be
    # 50 %), no UNKNOWN state -- so the bridged event time is still the deck's
    # delay reference point. The +-5 % band the first realisation put around
    # it read X for ~20 ps whenever a solver timepoint fell inside (the clock
    # at 0.9 V, 9 mV inside the band at 1.98 V; each PWL testbench input at
    # its 100 ps edge by lot), and d_genlut -- X for any X input, no inertial
    # cancellation, the recovery timed with the fall delay and the X with the
    # rise delay -- left nets stuck at X on the fast decks for a flop to
    # latch. #823 took the band off the sampler's raw pins alone; #843 takes
    # it off the clock, reset and testbench inputs too.
    in_low = in_high = supply_v * threshold_pct / 100.0

    bs = P.boundary_signals()
    raw_sorted = sorted(n for n, v in bs.items() if v["dir"] == "analog->digital")
    analog_boundary = sorted(n for n, v in bs.items()
                             if v["dir"] in ("analog->digital", "tb->both"))
    boundary_in = [p for p in design.port_bits("input") if p in analog_boundary]
    raw_in = [p for p in design.port_bits("input") if p in raw_sorted]
    shared_in = [p for p in boundary_in if p not in raw_sorted]
    tb_in = [p for p in design.port_bits("input") if p not in analog_boundary]
    if sorted(boundary_in) != analog_boundary:
        raise GateModelError(
            f"analog/digital boundary mismatch: netlist inputs {sorted(boundary_in)} "
            f"!= program.boundary_signals() {analog_boundary}")
    if sorted(raw_in) != raw_sorted:
        raise GateModelError(
            f"sampler raw pins {raw_sorted} are not all netlist inputs: {sorted(raw_in)}")

    body: list[str] = [
        f"* gate-level model of {design.module} -- DR-0017 option (b), digital half",
        f"* generated by make-gate-model.py from {ROUTED_V.relative_to(REPO)}",
        f"* Liberty deck: {liberty_path}",
        f"*   sha256 {liberty_sha256}",
        f"* realisation: timed-delay XSPICE netlist (d_genlut / d_dff + adc/dac bridges); "
        "one delay per primitive since #862",
        f"* operating point: slew {slew_ns} ns, port load {port_load_pf} pF, supply {supply_v} V",
        f"* bridge threshold: {in_low:.4f} V ({threshold_pct:.0f} % of supply, the deck's own): "
        "every adc_bridge a comparator with no UNKNOWN state (issues #823, #843)",
        "* one delay per primitive, the Liberty rise/fall pair's maximum in both directions "
        "(issue #862: a d_genlut cannot then lose a transition under the coupled solver)",
        "",
        "* ---- supplies: boundary nets by name. At gate level the supply enters",
        "* ---- only through the bridge levels and the Liberty deck (see record).",
        f"Vvdd vdd 0 dc {supply_v}",
        "Vvss vss 0 dc 0",
        "",
        "* ---- DR-0017 analog/digital boundary (adc_bridge) ----",
        *wrap_card(f"Aadc_boundary [{' '.join(shared_in)}] "
                   f"[{' '.join(dn(n) for n in shared_in)}] adc_b"),
        "* ---- sampler raw pins (their own card since #823; the same comparator as every bridge) ----",
        *wrap_card(f"Aadc_raw [{' '.join(raw_in)}] "
                   f"[{' '.join(dn(n) for n in raw_in)}] adc_b"),
        "* ---- testbench-driven digital inputs (adc_bridge) ----",
        *wrap_card(f"Aadc_tb [{' '.join(tb_in)}] [{' '.join(dn(n) for n in tb_in)}] adc_b"),
        f".model adc_b adc_bridge(in_low={_eng(in_low)} in_high={_eng(in_high)})",
        "",
    ]

    cards: list[str] = []
    models: list[str] = []
    n_genlut = n_dff = 0
    noops: list[dict] = []
    widest = 0
    inverter_for: dict[str, str] = {}
    inv_cards: list[str] = []
    # issue #862: the cost of one delay per primitive, per deck -- which
    # instances had an asymmetric Liberty pair and by how much the faster
    # direction waited
    asymmetric_cells: dict[str, int] = {}
    max_pair_difference = 0.0

    def polarity_inverter(net: str) -> str:
        """Shared zero-delay d_inverter giving the active-high form of ``net``."""
        if net not in inverter_for:
            idx = len(inverter_for)
            out = f"dn_pol{idx}_{net}"
            inverter_for[net] = out
            inv_cards.append(f"Apol{idx} {dn(net)} {out} pol_inv")
        return inverter_for[net]

    for cell, inst, pins in design.instances:
        cm = lib[cell]
        if not cm.outputs:
            if cm.is_sequential() or cm.function:
                raise GateModelError(f"{cell}: no output pin but carries logic")
            # reduction 5: a declared load-only instance (the antenna tie)
            noops.append({"instance": inst, "cell": cell,
                          "pins": {p: n for p, n in sorted(pins.items())},
                          "reason": "no output pin in the Liberty cell (antenna tie): "
                                    "contributes input capacitance only"})
            continue
        if len(cm.outputs) != 1:
            raise GateModelError(
                f"{cell}: {len(cm.outputs)} output pins; only single-output cells map")
        out_pin = cm.outputs[0]
        if out_pin not in pins:
            # reduction 5: a declared load-only instance (a CTS dummy load whose
            # output the router left open). Nothing can read it, so omitting the
            # primitive is exact for an event-driven model; its own input
            # capacitance is still counted in its driver's C_load above.
            noops.append({"instance": inst, "cell": cell,
                          "pins": {p: n for p, n in sorted(pins.items())},
                          "reason": f"output pin {out_pin} unconnected in the routed "
                                    f"netlist (load-only instance): no reader, so no "
                                    f"primitive; input capacitance still loads its driver"})
            continue
        out_net = design.canon(pins[out_pin])
        load = load_pf.get(out_net, 0.0)
        rise, fall = cm.delays(slew_ns, load, out_pin)
        # issue #862: one delay per primitive, the pair's maximum (ONE_DELAY_RULE)
        delay = max(rise, fall)
        if rise != fall:
            asymmetric_cells[cell] = asymmetric_cells.get(cell, 0) + 1
            max_pair_difference = max(max_pair_difference, abs(rise - fall))

        if cm.is_sequential():
            ffg = cm.ff
            pinset = set(cm.inputs)
            where = f"{cell}/ff"
            clk_pin, clk_inv = _ff_pin(ffg.attrs.get("clocked_on", ""), pinset, where)
            if clk_inv:
                raise GateModelError(
                    f"{where}: clocked_on is negated (falling-edge flop); d_dff is "
                    f"rising-edge only -- no mapping, refusing to write")
            d_pin, d_inv = _ff_pin(ffg.attrs.get("next_state", ""), pinset, where)
            if d_inv:
                raise GateModelError(f"{where}: next_state is negated; no d_dff mapping")
            iq, iqn = (ffg.args + ["", ""])[:2]
            fn = cm.function.get(out_pin, "")
            if fn == iq:
                q_slot, nq_slot = "q", "null"
            elif fn == iqn:
                q_slot, nq_slot = "null", "q"
            else:
                raise GateModelError(
                    f"{cell}/{out_pin}: function {fn!r} is neither {iq!r} nor {iqn!r}")

            def async_node(attr: str) -> str:
                expr = ffg.attrs.get(attr)
                if not expr:
                    return "null"
                pin, inverted = _ff_pin(expr, pinset, f"{where}/{attr}")
                if pin not in pins:
                    raise GateModelError(f"instance {inst} ({cell}): {attr} pin {pin} unconnected")
                net = design.canon(pins[pin])
                # measured: XSPICE d_dff set/reset are active HIGH (reduction 6)
                return polarity_inverter(net) if inverted else dn(net)

            set_node = async_node("preset")
            reset_node = async_node("clear")
            for required in (clk_pin, d_pin):
                if required not in pins:
                    raise GateModelError(f"instance {inst} ({cell}): pin {required} unconnected")
            q_node = dn(out_net)
            nodes = [dn(design.canon(pins[d_pin])), dn(design.canon(pins[clk_pin])),
                     set_node, reset_node,
                     q_node if q_slot == "q" else "null",
                     q_node if nq_slot == "q" else "null"]
            cards.append(f"A{inst} {' '.join(nodes)} m{inst}")
            models.append(
                f".model m{inst} d_dff(rise_delay={_eng(delay)} fall_delay={_eng(delay)} "
                f"clk_delay={_eng(MIN_DELAY_S)} set_delay={_eng(MIN_DELAY_S)} "
                f"reset_delay={_eng(MIN_DELAY_S)} ic=0)")
            n_dff += 1
            continue

        if out_pin not in cm.function:
            raise GateModelError(
                f"{cell}/{out_pin}: no Liberty function and no ff group -- "
                f"no primitive mapping, refusing to write a partial model")
        in_pins = [p for p in cm.inputs if p in pins]
        missing = sorted(set(cm.inputs) - set(in_pins))
        if missing:
            raise GateModelError(f"instance {inst} ({cell}): input pins {missing} unconnected")
        table = truth_table(cm.function[out_pin], in_pins)
        widest = max(widest, len(in_pins))
        in_nodes = [dn(design.canon(pins[p])) for p in in_pins]
        caps = [cm.capacitance[p] * 1e-12 for p in in_pins]  # pF -> F
        cards.append(f"A{inst} [{' '.join(in_nodes)}] [{dn(out_net)}] m{inst}")
        models.append(
            f'.model m{inst} d_genlut(table_values="{table}" rise_delay=[{_eng(delay)}] '
            f"fall_delay=[{_eng(delay)}] input_load=[{' '.join(_eng(c) for c in caps)}])")
        n_genlut += 1

    if inv_cards:
        body += ["* ---- declared polarity inverters for active-low clear/preset ----",
                 *inv_cards,
                 f".model pol_inv d_inverter(rise_delay={_eng(MIN_DELAY_S)} "
                 f"fall_delay={_eng(MIN_DELAY_S)} input_load=0)",
                 ""]
    body += ["* ---- cells ----"]
    for card, model in zip(cards, models):
        body += wrap_card(card) + wrap_card(model)

    obs_out = [p for p in out_ports]
    body += [
        "",
        "* ---- observed digital outputs (dac_bridge) ----",
        *wrap_card(f"Adac_obs [{' '.join(dn(design.canon(p)) for p in obs_out)}] "
                   f"[{' '.join(obs_out)}] dac_b"),
        f".model dac_b dac_bridge(out_low=0 out_high={_eng(supply_v)} "
        f"out_undef={_eng(supply_v / 2)} t_rise={_eng(DAC_EDGE_S)} t_fall={_eng(DAC_EDGE_S)})",
    ]

    total = n_genlut + n_dff + len(noops)
    if total != len(design.instances):
        raise GateModelError(
            f"instance accounting: {n_genlut} genlut + {n_dff} dff + {len(noops)} "
            f"declared no-ops = {total} != {len(design.instances)} routed instances")

    manifest = {
        "realisation": "timed-delay XSPICE netlist (d_genlut / d_dff + adc/dac bridges); "
                       "one delay per primitive since #862",
        "dr_0017_option": "b",
        "module": design.module,
        "source_netlist": str(ROUTED_V.relative_to(REPO)),
        "source_netlist_sha256": sha256_file(ROUTED_V),
        "liberty_deck": str(liberty_path),
        "liberty_sha256": liberty_sha256,
        "routed_instances": len(design.instances),
        "primitives": {"d_genlut": n_genlut, "d_dff": n_dff},
        "polarity_inverters": len(inv_cards),
        "declared_no_op_instances": noops,
        "cell_histogram": design.cell_histogram(),
        "widest_genlut_inputs": widest,
        "ports": {
            "all": design.port_bits(),
            "inputs": design.port_bits("input"),
            "outputs": out_ports,
        },
        "boundary": {
            "analog_digital": boundary_in,
            "raw_pins": raw_in,
            "testbench_driven": tb_in,
            "observed": obs_out,
            "supplies": ["vdd", "vss"],
            "source": "program.boundary_signals()",
        },
        "reductions": {
            "slew_ns": slew_ns,
            "port_load_pf": port_load_pf,
            "supply_v": supply_v,
            "liberty_threshold_pct": threshold_pct,
            "adc_bridge_in_low_v": in_low,
            "adc_bridge_in_high_v": in_high,
            "dac_bridge_out_high_v": supply_v,
            "nldm_reduction": "bilinear interpolation at (slew, C_load), clamped to the "
                              "table index range, max over every delay arc to the pin -- "
                              "the Liberty rise/fall pair, which the emitter then replaces "
                              "by one delay (cell_delay)",
            "cell_delay": ONE_DELAY_RULE,
            "asymmetric_liberty_pairs": {
                "instances": sum(asymmetric_cells.values()),
                "cell_types": sorted(asymmetric_cells),
                "max_difference_s": max_pair_difference,
            },
            "c_load": "sum of Liberty input-pin capacitance of the receivers on the net, "
                      "plus port_load_pf on a net that reaches a module output port",
            "input_load": "Liberty input-pin capacitance per d_genlut input -- NOT the "
                          "DR-0017 boundary-load choice (option 1 vs 2 is open, #431)",
            "dff": f"clk_delay/set_delay/reset_delay = {MIN_DELAY_S} s (XSPICE's own "
                   f"floor; it refuses 0), ic = 0; one delay per flop (the Liberty "
                   f"pair's maximum, see cell_delay) covers the CLK->Q and async "
                   f"clear/preset arcs",
            "min_delay_s": MIN_DELAY_S,
            "supply_axis": "corners.supply_v alone does NOT re-corner the digital half; "
                           "the Liberty deck must move with the (T, Vdd) point",
        },
        "genlut_index_order": "index = sum(bit_k << k), k = position in the A-device "
                              "input vector (first input is the LSB); measured on "
                              "ngspice-47 with four one-hot table_values",
        "provenance": P.PROVENANCE,
    }
    return GateModel(body, manifest)


# --------------------------------------------------------------------------
# The X probe of the analog/digital boundary (issue #823)
# --------------------------------------------------------------------------
# Three 1.98 V points of the coupled matrix latched the XSPICE UNKNOWN state
# in the gate model (records/20261130-083727-8fee7093.md) and the reports
# could not say which net went X first: a d_genlut gives X for any X input and
# a d_dff latches X as its state, so by the first `.meas` capture the X has
# spread through half the flops. A digital node cannot be read off the
# waveform directly (ngspice-47's `print` of an event-driven node shows the
# node's own bookkeeping, not its state: a local probe read 0.5/1 on a node
# its dac_bridge reported as 0), so the probe reads every digital net of
# interest through a SECOND dac_bridge whose `out_undef` sits outside the
# 0..1 swing: 0 V is 0, 1 V is 1, 5 V is UNKNOWN, and nothing a driven net
# does can be mistaken for X.

#: the probe dac_bridge's levels (V): 0 / 1 / UNKNOWN
X_PROBE_OUT_HIGH_V = 1.0
X_PROBE_UNDEF_V = 5.0
#: a level only an UNKNOWN reaches: a 0 -> 1 transition never crosses it, so
#: ``WHEN v(x)=X_PROBE_MID_V RISE=1`` is "the first time this net went X"
X_PROBE_MID_V = X_PROBE_UNDEF_V / 2.0
#: the probe dac_bridge's edge (s): short, so the observed event time is the
#: digital event's (the deck's own observed outputs use 100 ps). MEASURED for
#: #843 on ngspice-47, the fleet's engine: a 100 ps edge does NOT cure the
#: probe deck's abort (see ``XProbe``), so the edge stays what the first
#: probe ran.
X_PROBE_EDGE_S = 10e-12
X_PROBE_DAC = "x_probe_dac"
#: nodes per probe dac_bridge card. MEASURED on ngspice-47 (local, no PDK): a
#: dac_bridge with 129 or 144 output nodes runs, 150 / 160-163 / 165-166 fail
#: with "realloc: can't allocate 18446744071562067968 bytes" and 400+ dies with
#: SIGSEGV -- a heap overflow whose outcome depends on the allocation layout,
#: not a clean width limit. 64 is half the widest width that ran and 6 below
#: the deck's own 68-wide observed-output bridge, which the matrix ran at
#: every point.
X_PROBE_DAC_WIDTH = 64
#: analog node names the probe DACs drive: ``xp_<net>`` is waveform-saved,
#: ``xq_<flop>`` is read by the census cards only
X_PROBE_PREFIX = "xp_"
X_PROBE_Q_PREFIX = "xq_"
#: fan-out depth from the sampler's pins the probe saves waveforms for
X_PROBE_CONE_DEPTH = 2
#: the clock-tree net prefix make-gate-model.py's source netlist carries
#: (``clknet_0_clk``, ``clknet_3_0__leaf_clk``, ``clknet_leaf_N_clk``)
X_PROBE_CLOCK_PREFIX = "dn_clknet_"

_GENLUT_RE = re.compile(r"^A\S+ \[([^\]]*)\] \[(\S+)\] m\S+$")
_DFF_RE = re.compile(r"^A\S+ (\S+) (\S+) (\S+) (\S+) (\S+) (\S+) m\S+$")
_BRIDGE_RE = re.compile(r"^A(adc|dac)_(\S+) \[([^\]]*)\] \[([^\]]*)\] \S+$")


def _unwrap_cards(text: str) -> list[str]:
    """The A-cards of an emitted gate model, ``+`` continuations joined (a
    ``.model`` line's continuation must not be glued onto the A-card before it)."""
    lines: list[str] = []
    for ln in text.splitlines():
        if ln.startswith("+") and lines:
            lines[-1] += " " + ln[1:].strip()
        else:
            lines.append(ln)
    return [ln for ln in lines if ln.startswith("A")]


class GateModelNets:
    """An emitted gate model read back as a graph: who drives each digital net.

    ``flops`` maps a ``d_dff`` instance to its non-``null`` output nets,
    ``flop_clk`` to its clock net, ``genlut_inputs`` a ``d_genlut`` instance
    to its input nets, ``driver`` a net to the instance driving it. The
    boundary bridges' outputs, the clock tree and the observed outputs are
    listed by role.
    """

    def __init__(self, text: str):
        self.flops: dict[str, list[str]] = {}
        #: instance -> its CLK net (#853: the raw-FIFO census probe finds the
        #: leaf that clocks a given register through it)
        self.flop_clk: dict[str, str] = {}
        self.genlut_inputs: dict[str, list[str]] = {}
        self.genlut_out: dict[str, str] = {}
        self.driver: dict[str, str] = {}
        self.boundary: list[str] = []
        self.tb_inputs: list[str] = []
        self.observed: list[str] = []
        for card in _unwrap_cards(text):
            m = _BRIDGE_RE.match(card)
            if m:
                outs = m.group(4).split()
                if m.group(1) == "adc":
                    # every adc bridge but the testbench's is a boundary one
                    # (the clock / reset card and, since #823, the sampler's
                    # raw pins' own card); listed in a fixed order so the probe
                    # does not depend on how the emitter groups them
                    (self.boundary if m.group(2) != "tb" else self.tb_inputs).extend(outs)
                else:
                    self.observed.extend(m.group(3).split())
                continue
            m = _GENLUT_RE.match(card)
            if m:
                ins, out = m.group(1).split(), m.group(2)
                inst = card.split()[0][1:]
                self.genlut_inputs[inst] = ins
                self.genlut_out[inst] = out
                self.driver[out] = inst
                continue
            m = _DFF_RE.match(card)
            if m:
                inst = card.split()[0][1:]
                outs = [n for n in m.groups()[4:] if n != "null"]
                self.flops[inst] = outs
                self.flop_clk[inst] = m.group(2)
                for n in outs:
                    self.driver[n] = inst
        self.boundary.sort()
        self.clock_tree = sorted((n for n in self.driver if n.startswith(X_PROBE_CLOCK_PREFIX)),
                                 key=_clock_tree_order)

    def fanout_cone(self, roots: list[str], depth: int) -> list[list[str]]:
        """The nets ``depth`` genlut levels downstream of ``roots``, one list
        per level (a net already reached at an earlier level is not repeated)."""
        readers: dict[str, list[str]] = {}
        for inst, ins in self.genlut_inputs.items():
            for n in ins:
                readers.setdefault(n, []).append(inst)
        seen = set(roots)
        levels: list[list[str]] = []
        frontier = list(roots)
        for _ in range(depth):
            nxt: list[str] = []
            for n in frontier:
                for inst in readers.get(n, ()):
                    out = self.genlut_out[inst]
                    if out not in seen:
                        seen.add(out)
                        nxt.append(out)
            levels.append(sorted(nxt))
            frontier = nxt
        return levels


def _clock_tree_order(net: str) -> tuple[int, int]:
    """Root first, then the intermediate buffers, then the leaves."""
    body = net[len(X_PROBE_CLOCK_PREFIX):-len("_clk")]
    if "__leaf" in body:
        return (1, int(body.split("_")[1]))
    if body.startswith("leaf_"):
        return (2, int(body[len("leaf_"):]))
    return (0, 0)


class XProbe:
    """The probe's cards, its waveform-saved nets and its census cards.

    Bridged: the boundary's data and reset nets and the sampler pins' cone,
    as waveforms, and every flop output, read by the census cards. NOT
    bridged: the clock tree and ``dn_clk`` (#843). A dac_bridge posts a
    permanent breakpoint at every digital event on its input, and the clock's
    event at each edge lands on the solver's own 20 ps grid (the adc_bridge
    delay after the PULSE's own breakpoint), so ngspice stops exactly there and
    restarts with a 2 ps step; in the ring-enable-low windows (the enables'
    1 us pulse ends at 1005 ns, so the first such edge is cycle 7's fall) that
    restart does not converge at any cut: ``timestep_too_small``,
    ``vclk#branch``, at 1.07095 us at all three UNMET points
    (records/20261130-141500-823-x-probe.md), reproduced and localised on
    ngspice-47 for #843 -- a 100 ps probe edge, ``itl4``, ``abstol`` and
    ``gshunt`` change nothing; taking ``dn_clk`` (or the whole clock tree)
    out of the bridges runs past it, and so does a breakpoint 10 ps earlier
    that keeps the solver off the exact landing. The first probe settled what
    the clock tree does (UNKNOWN at every falling edge, benign, no X at a
    rising edge), so nothing the census needs is lost.

    The census nodes are SAVED (#843): under ``save_mode: netlist`` a
    ``.meas`` reads only the vectors the deck's own ``.save`` cards retain,
    so an unsaved ``xq_*`` node makes every census card come back without a
    value (the first probe never saw it: all three runs aborted first).
    """

    def __init__(self, nets: GateModelNets, depth: int = X_PROBE_CONE_DEPTH):
        self.nets = nets
        sampler_pins = [n for n in nets.boundary
                        if n.endswith("_raw_bit") or n.endswith("_raw_valid")]
        self.cone_levels = nets.fanout_cone(sampler_pins, depth)
        self.sampler_pins = sampler_pins
        #: the boundary nets bridged: everything but the clock
        self.data_pins = [n for n in nets.boundary
                          if n != "dn_clk" and not n.startswith(X_PROBE_CLOCK_PREFIX)]
        #: waveform-saved: the bridged boundary and the cone, every one a
        #: distinct net (the observed outputs the deck already saves itself)
        self.waveform_nets = list(dict.fromkeys(
            self.data_pins + [n for lv in self.cone_levels for n in lv]))
        #: census: every flop output, read at every cycle's mid-point
        self.census_nets = sorted({n for outs in nets.flops.values() for n in outs})

    @staticmethod
    def _dac_cards(name: str, nets: list[str], prefix: str) -> list[str]:
        """One ``dac_bridge`` card per ``X_PROBE_DAC_WIDTH`` nets, each
        ``A<name>_<i> [<digital nets>] [<prefix><net> ...] <model>``."""
        cards: list[str] = []
        for i in range(0, len(nets), X_PROBE_DAC_WIDTH):
            chunk = nets[i:i + X_PROBE_DAC_WIDTH]
            cards += wrap_card(f"A{name}_{i // X_PROBE_DAC_WIDTH} [{' '.join(chunk)}] "
                               f"[{' '.join(prefix + n for n in chunk)}] {X_PROBE_DAC}")
        return cards

    def cards(self) -> list[str]:
        """The probe's ``dac_bridge`` A-cards and model, to append to the gate model."""
        return [
            "* ---- X probe (issue #823): digital nets through a dac_bridge whose ----",
            "* ---- out_undef is outside the 0/1 swing: 0 V = 0, 1 V = 1, 5 V = X ----",
            "* ---- (the clock tree is not bridged, issue #843) ----",
            *self._dac_cards("xdac_wave", self.waveform_nets, X_PROBE_PREFIX),
            *self._dac_cards("xdac_q", self.census_nets, X_PROBE_Q_PREFIX),
            f".model {X_PROBE_DAC} dac_bridge(out_low=0 out_high={_eng(X_PROBE_OUT_HIGH_V)} "
            f"out_undef={_eng(X_PROBE_UNDEF_V)} t_rise={_eng(X_PROBE_EDGE_S)} "
            f"t_fall={_eng(X_PROBE_EDGE_S)})",
        ]

    def waveform_save(self) -> list[str]:
        """The analog nodes to ``.save`` for the probe's waveforms."""
        return [X_PROBE_PREFIX + n for n in self.waveform_nets]

    def census_save(self) -> list[str]:
        """The analog nodes to ``.save`` for the census cards to read (#843:
        under ``save_mode: netlist`` a ``.meas`` sees only saved vectors)."""
        return [X_PROBE_Q_PREFIX + n for n in self.census_nets]

    def first_x_cards(self) -> list[dict]:
        """``t_x_<net>``: the first time each bridged boundary net reads UNKNOWN.
        A net that never does is the finding the probe is after, so each card
        declares its miss as data (#843: klt's ``on_unreached: "null"`` grades
        it ``not_reached`` with a null value instead of erroring the corner)."""
        return [{"name": f"t_x_{n[3:]}", "spice": f".meas tran t_x_{n[3:]} WHEN "
                 f"v({X_PROBE_PREFIX}{n})={_eng(X_PROBE_MID_V)} RISE=1", "on_unreached": "null"}
                for n in self.data_pins]

    def census(self, n_cycles: int, t_edge, at_ns: float) -> list[dict]:
        """``xq_<flop output>_k<k>``: every flop output at ``t_edge(k) + at_ns``,
        for ``k < n_cycles`` -- which flops hold X at which cycle."""
        out: list[dict] = []
        for net in self.census_nets:
            for k in range(n_cycles):
                name = f"{X_PROBE_Q_PREFIX}{net[3:]}_k{k}"
                out.append({"name": name, "spice": f".meas tran {name} FIND "
                             f"v({X_PROBE_Q_PREFIX}{net}) AT={t_edge(k) + at_ns:.1f}n"})
        return out

    def describe(self) -> dict:
        """What the probe observes, for ``plan.json``."""
        return {"dac": {k: v for k, v in (("out_low", 0.0), ("out_high", X_PROBE_OUT_HIGH_V),
                                          ("out_undef", X_PROBE_UNDEF_V), ("edge_s", X_PROBE_EDGE_S))},
                "levels": "0 V = 0, 1 V = 1, 5 V = UNKNOWN (XSPICE dac_bridge out_undef)",
                "sampler_pins": self.sampler_pins, "cone_depth": len(self.cone_levels),
                "cone_nets_per_level": [len(lv) for lv in self.cone_levels],
                "clock_tree_nets": len(self.nets.clock_tree), "clock_tree_bridged": False,
                "waveform_nets": self.waveform_nets, "waveform_node_prefix": X_PROBE_PREFIX,
                "census_flop_outputs": len(self.census_nets), "census_node_prefix": X_PROBE_Q_PREFIX,
                "census_nodes_saved": True,
                "dac_nodes_per_card": X_PROBE_DAC_WIDTH}


# --------------------------------------------------------------------------
# The raw-FIFO census probe (issue #853)
# --------------------------------------------------------------------------
# ff / -40 C / 1.98 V assembled its first raw word six cycles early on the
# grid deck while the same point's X probe decks assembled it exactly
# (records/20261130-195809-ba5306bb.md). The hold / setup table of that deck
# (analysis/hold-setup-margins.py) gives every register-to-register path of
# the raw FIFO at least 287 ps of hold slack -- a synchronous counter cannot
# over-count on those delays -- so what the grid deck did is not visible to a
# static timing of the model and has to be READ at the edges where it ran
# ahead. This probe is that reading: the point's own GRID deck, the full
# program and the grid's own 917 cards untouched, with the raw FIFO's
# registers censused every cycle and ONE leaf clock watched for extra rising
# edges -- the only way a race-free counter counts twice in a cycle.
#
# Why a leaf and not ``dn_clk``: the #843 abort. A ``dac_bridge`` posts a
# permanent breakpoint at every event on its input, and ``dn_clk``'s events
# land on the solver's own 20 ps grid (the adc_bridge's 1 ns default delay
# after the PULSE's breakpoint), so ngspice stops exactly there and restarts
# with a 2 ps step that does not converge in the ring-enable-low windows. A
# leaf's events sit the tree's delay (302.7 .. 309.4 ps at ff_n40C_1v95) off
# that grid, and the leaf buffer is a ``d_genlut`` with no inertial
# cancellation: every edge ``dn_clk`` has -- a clean one, or a 0 -> 1 -> 0 -> 1
# from a bridge transition the solver later takes back -- reaches it intact.
# The census bridges read flop outputs, whose events are off the grid the same
# way (the #843 X probe censused all 456 of them through 42 cycles).

#: the RTL registers each census mode covers (``register_of`` of a flop output).
#: ``raw_tap_valid`` is not here: synthesis folded it away (no net of that
#: name survives in the routed netlist)
FIFO_PROBE_CENSUSES = {
    "count": ("raw_count", "raw_level"),
    "fifo": ("raw_count", "raw_sr", "raw_level", "raw_ovf", "ctrl"),
}
#: the leaf clock the edge detector reads unless one is named: the one
#: clocking ``raw_count[0]``, which toggles at every count
FIFO_PROBE_DEFAULT_REGISTER = "raw_count"
FIFO_PROBE_DEFAULT_BIT = "dn_raw_count_0_"
#: the edge detector's cards start this long after each edge (ns): past the
#: adc_bridge's 1 ns default delay and the tree, before the rise it times
FIFO_PROBE_CLOCK_TD_NS = 0.9
#: the probe dac's 0 -> 1 crossing (half of X_PROBE_OUT_HIGH_V)
FIFO_PROBE_CLOCK_LEVEL_V = X_PROBE_OUT_HIGH_V / 2.0
#: a leaf clock's fall lands ~51.2 ns after its edge and the next edge's rise
#: ~101.4 ns after it; a card whose answer would sit past t_stop is not emitted
FIFO_PROBE_FALL_AFTER_NS = 52.0
FIFO_PROBE_NEXT_RISE_AFTER_NS = 2.0
#: the leaf nets of the clock tree (``_clock_tree_order``'s third tier)
FIFO_PROBE_LEAF_PREFIX = X_PROBE_CLOCK_PREFIX + "leaf_"
#: bridged nodes ``--waveforms`` allows: the deck saves ~84 of its own and
#: the runner brings a rawfile home under 1 GiB (the #843 X probe's 584 +
#: 128 nodes over 42 cycles was 3.04 GB and lost its waveforms)
FIFO_PROBE_WAVEFORM_MAX_NODES = 64


class FifoProbe:
    """The raw-FIFO census probe's cards, saved nodes and measurement cards.

    Bridged: the chosen registers' flop outputs and one leaf clock, through
    the X probe's ``dac_bridge`` (0 V = 0, 1 V = 1, 5 V = UNKNOWN) under the
    ``xq_`` prefix, at most ``X_PROBE_DAC_WIDTH`` nets per card. NOT bridged:
    ``dn_clk`` and the clock tree's root and intermediate nets (#843).
    """

    def __init__(self, nets: GateModelNets, census: str = "fifo",
                 clock_leaf: str | None = None, wave_nets=(), edge_times: bool = False,
                 waveforms: bool = False):
        if census not in (*FIFO_PROBE_CENSUSES, "all"):
            raise GateModelError(f"census {census!r} is not one of {(*FIFO_PROBE_CENSUSES, 'all')}")
        self.nets = nets
        self.census = census
        #: extra digital nets bridged and saved as ``xp_`` waveforms only (a
        #: data cone, a second leaf): read off the rawfile, not by a card
        self.wave_nets = list(dict.fromkeys(wave_nets))
        for n in self.wave_nets:
            if n == "dn_clk" or (n in nets.clock_tree and not n.startswith(FIFO_PROBE_LEAF_PREFIX)):
                raise GateModelError(f"--bridge {n!r}: dn_clk and the root / intermediate clock nets "
                                     "are not bridged (#843); a leaf is")
            if n not in nets.driver and n not in nets.boundary and n not in nets.tb_inputs:
                raise GateModelError(f"--bridge {n!r} is not a net of this model")
        #: per-cycle rise / fall times of every censused flop output (cards
        #: with ``on_unreached``: a flop output need not move every cycle)
        self.edge_times = edge_times
        #: bring the rawfile home (klt ``options.waveforms``): only with few
        #: enough saved nodes to stay under the runner's ``waveform_max_bytes``
        self.waveforms = waveforms
        flop_outs = sorted({n for outs in nets.flops.values() for n in outs})
        if census == "all":
            self.census_nets = flop_outs
        else:
            regs = FIFO_PROBE_CENSUSES[census]
            self.census_nets = [n for n in flop_outs if register_of(n) in regs]
            found = {register_of(n) for n in self.census_nets}
            if found != set(regs):
                raise GateModelError(f"census {census!r}: registers {sorted(set(regs) - found)} "
                                     "have no flop in the routed netlist")
        if clock_leaf is None:
            driver = nets.driver.get(FIFO_PROBE_DEFAULT_BIT)
            if driver not in nets.flop_clk:
                raise GateModelError(f"{FIFO_PROBE_DEFAULT_BIT} is not a flop output of this model")
            clock_leaf = nets.flop_clk[driver]
        if clock_leaf not in nets.clock_tree:
            raise GateModelError(f"--clock-leaf {clock_leaf!r} is not a clock-tree net")
        if not clock_leaf.startswith(FIFO_PROBE_LEAF_PREFIX):
            raise GateModelError(
                f"--clock-leaf {clock_leaf!r} is not a leaf: a dac_bridge on the root or an "
                "intermediate clock net posts its breakpoint on the solver's 20 ps grid and "
                "aborts the run (#843)")
        self.clock_leaf = clock_leaf
        #: every net through a probe dac_bridge, in one card order
        self.bridged = sorted(set(self.census_nets) | {clock_leaf})
        self.clock_node = X_PROBE_Q_PREFIX + clock_leaf
        if waveforms and (len(self.bridged) + len(self.wave_nets)) > FIFO_PROBE_WAVEFORM_MAX_NODES:
            raise GateModelError(
                f"--waveforms with {len(self.bridged) + len(self.wave_nets)} bridged nodes: the "
                f"rawfile would exceed the runner's waveform cap (keep it under "
                f"{FIFO_PROBE_WAVEFORM_MAX_NODES}; the #843 X probe's 584 lost its waveforms)")

    def cards(self) -> list[str]:
        """The probe's ``dac_bridge`` A-cards and model, to append to the gate model."""
        return [
            "* ---- raw FIFO census probe (issue #853): flop outputs and one leaf clock ----",
            "* ---- through the X probe's dac_bridge: 0 V = 0, 1 V = 1, 5 V = X ----",
            f"* ---- (the leaf {self.clock_leaf[len('dn_'):]} only; dn_clk and the tree are not bridged, #843) ----",
            *XProbe._dac_cards("xdac_fifo", self.bridged, X_PROBE_Q_PREFIX),
            *(XProbe._dac_cards("xdac_wave", self.wave_nets, X_PROBE_PREFIX) if self.wave_nets else []),
            f".model {X_PROBE_DAC} dac_bridge(out_low=0 out_high={_eng(X_PROBE_OUT_HIGH_V)} "
            f"out_undef={_eng(X_PROBE_UNDEF_V)} t_rise={_eng(X_PROBE_EDGE_S)} "
            f"t_fall={_eng(X_PROBE_EDGE_S)})",
        ]

    def save(self) -> list[str]:
        """The analog nodes the census and edge cards read (under ``save_mode:
        netlist`` a ``.meas`` sees only saved vectors, #843)."""
        return [X_PROBE_Q_PREFIX + n for n in self.bridged] + [X_PROBE_PREFIX + n for n in self.wave_nets]

    def edge_cards(self, n_cycles: int, t_edge) -> list[dict]:
        """``xq_<flop output>_{rise,fall}_k<k>``: the first rise and the first
        fall of every censused flop output after ``t_edge(k) +
        FIFO_PROBE_CLOCK_TD_NS`` -- when each bit actually moved, so a bit
        that moved late (or twice) is read off the cards. A bit that did not
        move is ``not_reached`` (``on_unreached: "null"``), not an error."""
        out: list[dict] = []
        for net in self.census_nets:
            for k in range(n_cycles):
                td = t_edge(k) + FIFO_PROBE_CLOCK_TD_NS
                for sense in ("rise", "fall"):
                    name = f"{X_PROBE_Q_PREFIX}{net[3:]}_{sense}_k{k}"
                    out.append({"name": name,
                                "spice": f".meas tran {name} WHEN v({X_PROBE_Q_PREFIX}{net})"
                                         f"={_eng(FIFO_PROBE_CLOCK_LEVEL_V)} {sense.upper()}=1 TD={td:.1f}n",
                                "on_unreached": "null"})
        return out

    def census_cards(self, n_cycles: int, t_edge, at_ns: float) -> list[dict]:
        """``xq_<flop output>_k<k>``: every censused flop output at
        ``t_edge(k) + at_ns``, the deck's own scalar observables' instant."""
        return [{"name": f"{X_PROBE_Q_PREFIX}{net[3:]}_k{k}",
                 "spice": f".meas tran {X_PROBE_Q_PREFIX}{net[3:]}_k{k} FIND "
                          f"v({X_PROBE_Q_PREFIX}{net}) AT={t_edge(k) + at_ns:.1f}n"}
                for net in self.census_nets for k in range(n_cycles)]

    def clock_cards(self, n_cycles: int, t_edge, t_stop_ns: float) -> list[dict]:
        """The edge detector: per cycle, the leaf clock's first rise, first
        fall and second rise after ``t_edge(k) + FIFO_PROBE_CLOCK_TD_NS``.

        On a clean clock ``clk_rise1_k<k>`` is the edge's own rise (~ +1.37 ns),
        ``clk_fall1_k<k>`` the edge's fall (~ +51.2 ns) and ``clk_rise2_k<k>``
        the next edge's rise (~ +101.4 ns). A 0 -> 1 -> 0 -> 1 glitch at the
        edge moves ``clk_fall1_k<k>`` to ~ +1.4 .. +2.5 ns and ``clk_rise2_k<k>``
        with it: the fall card is the tell. Cards whose clean answer would sit
        past ``t_stop_ns`` are not emitted.
        """
        out: list[dict] = []
        for k in range(n_cycles):
            td = t_edge(k) + FIFO_PROBE_CLOCK_TD_NS
            out.append({"name": f"clk_rise1_k{k}",
                        "spice": f".meas tran clk_rise1_k{k} WHEN v({self.clock_node})"
                                 f"={_eng(FIFO_PROBE_CLOCK_LEVEL_V)} RISE=1 TD={td:.1f}n"})
            if td + FIFO_PROBE_FALL_AFTER_NS < t_stop_ns:
                out.append({"name": f"clk_fall1_k{k}",
                            "spice": f".meas tran clk_fall1_k{k} WHEN v({self.clock_node})"
                                     f"={_eng(FIFO_PROBE_CLOCK_LEVEL_V)} FALL=1 TD={td:.1f}n"})
            if t_edge(k + 1) + FIFO_PROBE_NEXT_RISE_AFTER_NS < t_stop_ns:
                out.append({"name": f"clk_rise2_k{k}",
                            "spice": f".meas tran clk_rise2_k{k} WHEN v({self.clock_node})"
                                     f"={_eng(FIFO_PROBE_CLOCK_LEVEL_V)} RISE=2 TD={td:.1f}n"})
        return out

    def describe(self) -> dict:
        """What the probe observes, for ``plan.json``."""
        return {"census": self.census,
                "census_registers": list(FIFO_PROBE_CENSUSES.get(self.census, ())) or "every flop",
                "census_flop_outputs": list(self.census_nets),
                "clock_leaf": self.clock_leaf, "clock_node": self.clock_node,
                "clock_cards": "clk_rise1_k<k>, clk_fall1_k<k>, clk_rise2_k<k>: WHEN v(clock_node)=0.5 "
                               f"RISE=1|FALL=1|RISE=2 TD=t_edge(k)+{FIFO_PROBE_CLOCK_TD_NS}n",
                "dac": {"out_low": 0.0, "out_high": X_PROBE_OUT_HIGH_V,
                        "out_undef": X_PROBE_UNDEF_V, "edge_s": X_PROBE_EDGE_S},
                "levels": "0 V = 0, 1 V = 1, 5 V = UNKNOWN (XSPICE dac_bridge out_undef)",
                "census_node_prefix": X_PROBE_Q_PREFIX, "census_nodes_saved": True,
                "waveform_nets": self.wave_nets, "waveform_node_prefix": X_PROBE_PREFIX,
                "edge_times": self.edge_times, "waveforms": self.waveforms,
                "dac_nodes_per_card": X_PROBE_DAC_WIDTH,
                "clock_tree_nets": len(self.nets.clock_tree), "clock_tree_bridged": "one leaf only (#843)",
                "credit": "none: a localisation deck, not a matrix point"}
