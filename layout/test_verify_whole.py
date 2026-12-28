#!/usr/bin/env python3
"""Contract tests for ``layout/bin/verify-whole.py`` / ``verify_whole_lib.py``
(issue #173).

Standalone script, following ``layout/test_compose_whole.py``'s "run it
directly" convention:

    python3 layout/test_verify_whole.py

No ``klt``, no PDK and no GDS read on the PR-blocking CI path: the library
logic is exercised on small synthetic SPICE, and the committed evidence under
``layout/trng_whole/verify/`` is checked for self-consistency (hashes, verdict
fields, coverage matrix, fault-control results). Groups that need the
``klayout_tools`` package skip themselves where it is not importable.

What these guard, because a verdict string alone is not evidence:

- the pin canonicaliser must NEVER repair a net that carries zero or several
  whole-block port names (a short between two ports must stay visible);
- the endpoint audit must flag a single moved standard-cell pin;
- the whole-block verdict logic (issue #495) lives in the library and must
  stay there: the four per-port coverage columns each flip on their own
  defect, the baseline gate names each one it catches, and the committed
  coverage.json / coverage.md / verify.json are exactly what the library
  computes from the committed reports -- no klt, no PDK, no GDS read;
- the committed reports must still describe the committed inputs and the
  committed canonical layout netlist, and every fault control must have reached
  the LVS comparison and failed naming its nets;
- the DRC coverage audit (issue #281) must classify every rule klt did not run
  and every unruled stream layer, pinned to drc.json's deck hash; its verdict
  logic is exercised here on stubbed counts (controls 1-5), and the committed
  markdown must be exactly what the committed JSON renders to;
- the physical estimates (issue #283) must compute density windows and naive
  antenna ratios the same way their committed artifact says they do: exact
  window grids (clipped denominators, refused invalid grids), cumulative
  ratios over per-level areas, label-subset net attribution that counts
  ambiguous/zero-gate/unmatched nets instead of guessing, and a drift gate
  that catches value, parameter and staleness changes but ignores tool
  provenance. That pure half is the library ``physical_estimates_lib.py``
  (issue #818): it must import with ``klayout``, ``_gds_geometry`` and
  ``_hashing`` refused, and ``physical_estimates`` must re-export all of it
  so its ``PE.*`` callers stay unchanged. The klayout-dependent geometry
  controls skip themselves where klayout is absent (they run for real under
  pdk-nightly).
"""

from __future__ import annotations

import ast
import contextlib
import gzip
import importlib.util
import io
import json
import math
import os
import re
import stat
import sys
import tempfile
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

_HERE = Path(__file__).resolve().parent
_REPO_ROOT = _HERE.parent
sys.path.insert(0, str(_REPO_ROOT / "design"))
sys.path.insert(0, str(_HERE / "bin"))
from _hashing import sha256_file, sha256_text  # noqa: E402
from _test_check import Checker, public_names  # noqa: E402
import drc_coverage_audit as A  # noqa: E402
import physical_estimates as PE  # noqa: E402
import physical_estimates_lib as PEL  # noqa: E402
import _pex_rewrite as rw  # noqa: E402
import area_record_lib  # noqa: E402
import verify_whole_lib as V  # noqa: E402

#: Every committed whole-block verification, checked against the same
#: contract: the four-word block (issue #173) and the two-word one (issue
#: #703, composed from the #702 macro). The committed-evidence groups run
#: once per variant; the library-logic groups are variant-independent.
VARIANTS = (("trng_whole", _HERE / "trng_whole"),
            ("trng_whole_depth2", _HERE / "trng_whole_depth2"))


class _VariantChecker(Checker):
    """The shared harness with the composition's name prefixed to each label.

    No harness logic lives here: every result still goes through
    ``Checker.check`` / ``Checker.raises`` (issue #845's no-fork rule).
    """

    def check(self, label: str, condition: bool, detail: object = "") -> None:
        super().check(f"[{_VARIANT}] {label}" if _VARIANT else label, condition, detail)


_VARIANT: str | None = None
VERIFY = VARIANTS[0][1] / "verify"
GDS_REL = "layout/trng_whole/trng_whole.gds"

_checker = _VariantChecker()
_check = _checker.check
_raises = _checker.raises


@contextlib.contextmanager
def _use_variant(name: str, spec_dir: Path):
    """Point VERIFY / GDS_REL at one composition's verification evidence."""
    global _VARIANT, VERIFY, GDS_REL
    saved = _VARIANT, VERIFY, GDS_REL
    _VARIANT = name
    VERIFY = spec_dir / "verify"
    GDS_REL = f"layout/{spec_dir.name}/trng_whole.gds"
    try:
        yield
    finally:
        _VARIANT, VERIFY, GDS_REL = saved


sha = sha256_file


# --------------------------------------------------------------------------
# library: reference building blocks
# --------------------------------------------------------------------------

ANALOG = """\
.subckt inner a y vdd vss
XMp y a vdd vdd sky130_fd_pr__pfet_01v8 L=0.15u W='int((1 + 1)/2) * w'
XMn y a vss vss sky130_fd_pr__nfet_01v8 L=0.15u W=0.42u
.ends

.subckt top a y vdd vss
Xi1 a m vdd vss inner
Xi2 m y vdd vss inner
.ends
"""


def check_flatten() -> None:
    subs = V.parse_subckts(ANALOG)
    _check("parse_subckts keeps a quoted expression as one token",
           any("W='int((1 + 1)/2) * w'" in c for c in subs["inner"]["cards"][0]), subs["inner"]["cards"][0])
    cards, n = V.flatten_analog(subs, "top", {p: p for p in subs["top"]["ports"]}, "a_")
    _check("flatten_analog expands 2 instances x 2 devices", n == 4, n)
    names = {c[0] for c in cards}
    _check("flattened instance names are unique and path-prefixed", len(names) == 4 and all(x.startswith("Xa_") for x in names), names)
    # i1.y and i2.a are the same internal net m
    nets = Counter(t for c in cards for t in c[1:5])
    _check("the internal net m joins the two instances", nets["a_m"] == 4, dict(nets))


def check_parse_subckts_folds_continuations() -> None:
    """The ``+``-line folder behind parse_subckts is _pex_rewrite's (issue
    #881), not this library's retired fork: a continuation joins its card
    before tokenising, and a deck that opens with an orphan ``+`` refuses as a
    BuildError instead of the line being silently dropped."""
    folded = ANALOG.replace(
        "XMn y a vss vss sky130_fd_pr__nfet_01v8 L=0.15u W=0.42u",
        "XMn y a vss vss sky130_fd_pr__nfet_01v8\n+ L=0.15u W=0.42u")
    subs = V.parse_subckts(folded)
    _check("parse_subckts folds a `+` line into its card before tokenising",
           subs["inner"]["cards"][1] == ["XMn", "y", "a", "vss", "vss",
                                         "sky130_fd_pr__nfet_01v8", "L=0.15u", "W=0.42u"],
           subs["inner"]["cards"])
    _check("a deck split over `+` lines parses to the cards of the flat one",
           {k: v["cards"] for k, v in subs.items()}
           == {k: v["cards"] for k, v in V.parse_subckts(ANALOG).items()})
    _raises("parse_subckts refuses a deck that opens with an orphan `+` line",
            lambda: V.parse_subckts("+ orphan\n.subckt top a\n.ends\n"),
            "starts with a continuation line", exc_type=rw.BuildError)
    _check("parse_subckts' folder is _pex_rewrite's, not a fork",
           V.join_continuations is rw.join_continuations)


def check_canonicalise() -> None:
    ports = ["vdd", "vss", "a", "b"]
    text = "\n".join([
        "* extracted",
        ".SUBCKT top",
        "+ VGND|vss|junk",
        "+ VPWR|vdd",
        "+ a|internal_a",
        "+ b|a2",           # carries port b only
        "+ lonely",         # no port name
        ".ENDS top",
    ])
    out, info = V.canonicalise_pins(text, "top", ports)
    _check("a net with exactly one port name is renamed to it", info["renamed"] == 4 and "VGND|vss|junk" not in out, info)
    _check("the renamed pin list is the port names", V.top_pins(out, "top")[:4] == ["vss", "vdd", "a", "b"], V.top_pins(out, "top"))
    _check("a pin with no port name stays unnamed and is reported", info["unnamed_pins"] == ["lonely"], info)
    bad = text.replace("+ VGND|vss|junk", "+ VGND|vss|vdd")
    out2, info2 = V.canonicalise_pins(bad, "top", ports)
    _check("a net joining two ports is never repaired (short stays visible)", len(info2["joined_pins"]) == 1 and "VGND|vss|vdd" in V.top_pins(out2, "top"), info2)
    _check("a port that only exists on a joined net is reported missing as a pin", "vss" in info2["ports_missing"], info2)
    dup = text.replace("+ lonely", "+ vss|again")
    _, info3 = V.canonicalise_pins(dup, "top", ports)
    _check("two nets claiming one port are reported as duplicated", info3["ports_duplicated"] == ["vss"], info3)


LAYOUT = """\
.SUBCKT trng_whole vss vdd x y
Xc1 x y vdd vss cellA
Xc2 y vdd vss cellB
M$1 y x vss vss nfet L=0.15U W=0.42U
.ENDS trng_whole
.SUBCKT cellA A B VPWR VGND
.ENDS cellA
.SUBCKT cellB A VPWR VGND
.ENDS cellB
"""


def check_substrate_strip_serialization() -> None:
    raw = LAYOUT.replace("cellA A B VPWR VGND", "cellA A B VPWR VGND VNB")
    raw = raw.replace("Xc1 x y vdd vss cellA", "Xc1 x y vdd vss vss cellA")
    canonical, facts = V.strip_substrate_pins(raw, "trng_whole")
    _check("stripping VNB reproduces the LVS netlist bytes, including its final blank line",
           canonical == LAYOUT + "\n" and facts["same_net_as_vgnd"] == 1)


def check_endpoints() -> None:
    ep = V.endpoints(LAYOUT, "trng_whole", set())
    _check("endpoint audit maps stub pins to nets", ep["x"]["cellA.A"] == 1 and ep["y"]["cellA.B"] == 1, dict(ep["x"]))
    _check("MOSFET terminals are counted by role", ep["y"]["nfet.ds"] == 1 and ep["x"]["nfet.g"] == 1 and ep["vss"]["nfet.b"] == 1, dict(ep["vss"]))
    moved = LAYOUT.replace("Xc1 x y vdd vss cellA", "Xc1 y x vdd vss cellA")
    ep2 = V.endpoints(moved, "trng_whole", set())
    _check("a single moved cell pin changes both nets' endpoint multisets", ep2["x"] != ep["x"] and ep2["y"] != ep["y"])
    wrong = LAYOUT.replace("Xc2 y vdd vss cellB", "Xc2 y vdd cellB")
    _raises("a wrong pin count is an error, not a silent skip",
            lambda: V.endpoints(wrong, "trng_whole", set()), exc_type=V.VerifyError)
    _check("stub_pin_sets lists only body-less subckts", V.stub_pin_sets(LAYOUT) == {"cellA": ["A", "B", "VPWR", "VGND"], "cellB": ["A", "VPWR", "VGND"]}, V.stub_pin_sets(LAYOUT))


def check_build_reference() -> None:
    try:
        from klayout_tools import verilog_netlist as vn  # noqa: PLC0415
    except ImportError:
        print("skip   build_reference (klayout_tools not importable)")
        return
    verilog = """\
module dig (a, y);
 input a; output y;
 wire n1;
 sky130_fd_sc_hd__inv_1 u1 (.A(a), .Y(n1));
 sky130_fd_sc_hd__inv_1 u2 (.A(n1), .Y(y));
endmodule
"""
    deff = """COMPONENTS 4 ;
    - u1 sky130_fd_sc_hd__inv_1 + PLACED ( 0 0 ) N ;
    - u2 sky130_fd_sc_hd__inv_1 + PLACED ( 0 0 ) N ;
    - TAP_1 sky130_fd_sc_hd__tapvpwrvgnd_1 + PLACED ( 0 0 ) N ;
    - FILL_1 sky130_fd_sc_hd__fill_1 + PLACED ( 0 0 ) N ;
END COMPONENTS
"""
    orders = {
        "sky130_fd_sc_hd__inv_1": ["A", "VGND", "VNB", "VPB", "VPWR", "Y"],
        "sky130_fd_sc_hd__tapvpwrvgnd_1": ["VGND", "VPWR"],
        "sky130_fd_sc_hd__fill_1": ["VGND", "VNB", "VPB", "VPWR"],
    }
    analog = ".subckt sampler_core en vdd vss\nXMn en vdd vss vss sky130_fd_pr__nfet_01v8 L=0.15u W=0.42u\n.ends\n"
    text, facts = V.build_reference(
        analog_ref_text=analog, analog_top="sampler_core", whole_ports=["vdd", "vss", "en", "a", "y"],
        verilog_text=verilog, def_text=deff, lib_pin_orders=orders, digital_module="dig",
        digital_to_whole={"a": "a", "y": "y"}, header=["* t"], verilog_parser=vn.parse_gate_level_verilog)
    _check("reference carries the transistor and every placed cell", facts["analog_devices"] == 1 and facts["digital_cell_instances"] == 4, facts)
    _check("fill/tap come from the DEF as power-only instances", facts["power_only_instances"] == 2, facts)
    _check("VNB is not a stub pin", ".subckt sky130_fd_sc_hd__inv_1 A VGND VPB VPWR Y" in text, text)
    _check("VPB and VPWR are tied to vdd, VGND to vss", "Xu1 a vss vdd vdd d_n1 sky130_fd_sc_hd__inv_1" in text, text)
    ep = V.endpoints(text, "trng_whole", set())
    _check("every placed cell's power pin is on vdd/vss", ep["vdd"]["sky130_fd_sc_hd__inv_1.VPB"] == 2 and ep["vss"]["sky130_fd_sc_hd__tapvpwrvgnd_1.VGND"] == 1, dict(ep["vdd"]))
    for label, bad_def in (
        ("a DEF component with signal pins missing from the Verilog is an error",
         deff.replace("COMPONENTS 4", "COMPONENTS 5").replace("END COMPONENTS", "    - u9 sky130_fd_sc_hd__inv_1 + PLACED ( 0 0 ) N ;\nEND COMPONENTS")),
    ):
        _raises(label, lambda bad_def=bad_def: V.build_reference(
            analog_ref_text=analog, analog_top="sampler_core", whole_ports=["vdd", "vss", "en", "a", "y"],
            verilog_text=verilog, def_text=bad_def, lib_pin_orders=orders, digital_module="dig",
            digital_to_whole={"a": "a", "y": "y"}, header=[], verilog_parser=vn.parse_gate_level_verilog),
            exc_type=V.VerifyError)


# --------------------------------------------------------------------------
# library: whole-block verdict logic (issue #495)
# --------------------------------------------------------------------------

_VERDICT_FUNCTIONS = (
    "host_path_hits", "write_requests", "summarise_endpoints", "endpoint_audit", "lvs_pairing",
    "coverage_matrix", "split_label_review", "warning_review", "coverage_markdown", "warn_summary",
    "accepted_warnings", "baseline_checks", "dead_metal_review", "stable_lvs_view", "verify_report",
    "scrub_host", "terminals", "swap_reference_nets", "ref_neighbors", "error_sample", "pin_evidence",
)
_VERDICT = LAYOUT.replace("vss vdd x y", "vss vdd x y z")
_VERDICT_PORTS = ["vss", "vdd", "x", "y", "z"]
_VERDICT_CLASSES = {
    "vdd": {"class": "logic_supply", "direction": "external_to_both"},
    "vss": {"class": "logic_ground", "direction": "external_to_both"},
    "x": {"class": "analog_external", "direction": "input"},
    "y": {"class": "analog_external", "direction": "output"},
    "z": {"class": "digital_external", "direction": "input"},
}
_DIGITAL_BBOX = {"macros": {"dig": {"bbox_um": {"x0": 0.0, "y0": 0.0, "x1": 100.0, "y1": 100.0}}},
                 # the composition report's area verdict (coverage limitation L12 reads it)
                 "area": {"area_mm2": 0.01, "target_mm2": 0.05}}
_CLEAN_DRC = {"coverage": {"rules_checked": [], "rules_skipped": [], "layers_checked": [],
                           "layers_in_stream_without_rules": []}}
_CLEAN = ("extracted_pin_unique", "lvs_paired_by_name", "endpoint_multiset_equal")


class _Inputs:
    """A stand-in shaped like the entry point's ``Inputs``
    (``V.InputsLike``): only ``ports``, ``port_class()``, ``iface``,
    ``report172`` and ``hashes``, none of the committed-file reads."""

    def __init__(self, ports: list[str], classes: dict[str, dict] | None = None,
                 iface: dict | None = None, report172: dict | None = None) -> None:
        self.ports = ports
        self.iface = {} if iface is None else iface
        self.report172 = _DIGITAL_BBOX if report172 is None else report172
        self.hashes: dict[str, str] = {}
        self._classes = {} if classes is None else classes

    def port_class(self) -> dict[str, dict]:
        return self._classes


def _clean_run(ports: list[str]) -> dict:
    """An LVS match, a clean canonicalisation and a 264-device extraction over
    *ports*: what ``run_pass`` hands the verdict functions."""
    return {
        "lvs": {"status": "match", "error_count": 0, "category_counts": {},
                "counts": {"pins": {"layout": len(ports), "reference": len(ports)}},
                "net_correspondence": [{"layout": p.upper(), "reference": p.upper(), "pin": True} for p in ports]},
        "canon": {"ports_missing": [], "ports_duplicated": [], "joined_pins": {}},
        "extract": {"device_count": 264, "dead_metal": []},
    }


def _matrix(run: dict, endpoint: dict | None = None) -> dict:
    inp = _Inputs(_VERDICT_PORTS, _VERDICT_CLASSES)
    if endpoint is None:
        endpoint = V.endpoint_audit(inp, _VERDICT, _VERDICT)
    return V.coverage_matrix(inp, run, endpoint, {"power_only_instances": 0}, _CLEAN_DRC)


def _unpaired(run: dict, port: str) -> dict:
    return {**run, "lvs": {**run["lvs"], "net_correspondence": [
        e for e in run["lvs"]["net_correspondence"] if e["layout"] != port.upper()]}}


def _rows(cov: dict) -> dict[str, dict]:
    return {r["port"]: r for r in cov["rows"]}


def check_verdict_functions_live_in_the_library() -> None:
    """Issue #495's seam: each verdict function is defined once, in the
    library this file imports by name, never re-forked into the entry point."""
    bin_dir = _HERE / "bin"
    defined = sorted(n.name for n in ast.parse((bin_dir / "verify-whole.py").read_text()).body
                     if isinstance(n, ast.FunctionDef))
    _check("the entry point defines no verdict function the library owns",
           not set(defined) & set(_VERDICT_FUNCTIONS), sorted(set(defined) & set(_VERDICT_FUNCTIONS)))
    _check("the entry point no longer carries the caller-less scrub()",
           "scrub" not in defined, [n for n in defined if n.startswith("scrub")])
    defined = sorted(n.name for n in ast.parse((bin_dir / "verify_whole_lib.py").read_text()).body
                     if isinstance(n, ast.FunctionDef))
    _check(f"the library defines all {len(_VERDICT_FUNCTIONS)} verdict functions",
           set(_VERDICT_FUNCTIONS) <= set(defined), sorted(set(_VERDICT_FUNCTIONS) - set(defined)))
    vw = _load_verify_whole()
    _check("every verdict function is the library's object",
           all(getattr(V, n).__module__ == V.__name__ for n in _VERDICT_FUNCTIONS))
    _check("the entry point binds the library's TOP, NOT_SIGNOFF and audit artifact names",
           all(getattr(vw, n, None) is getattr(V, n) for n in ("TOP", "NOT_SIGNOFF", "AUDIT_JSON", "AUDIT_MD")),
           [n for n in ("TOP", "NOT_SIGNOFF", "AUDIT_JSON", "AUDIT_MD") if getattr(vw, n, None) is not getattr(V, n)])
    real = vw.Inputs()

    class _PortsOnly:
        ports: list[str] = []
        iface: dict = {}
        report172: dict = {}
        hashes: dict[str, str] = {}

    _check("the entry point's Inputs and the test stand-in satisfy InputsLike; the same attributes without port_class() do not",
           isinstance(real, V.InputsLike) and isinstance(_Inputs([], {}), V.InputsLike)
           and not isinstance(_PortsOnly(), V.InputsLike) and not isinstance(object(), V.InputsLike))


def check_endpoint_audit() -> None:
    """The per-port endpoint audit: one level above ``V.endpoints``, it decides
    per-port equality and names what differs, on both the layout and the
    reference side."""
    inp = _Inputs(_VERDICT_PORTS, _VERDICT_CLASSES)
    clean = V.endpoint_audit(inp, _VERDICT, _VERDICT)
    rows = _rows(clean)
    _check("endpoint audit rows follow the port list and carry class and direction",
           [r["port"] for r in clean["rows"]] == _VERDICT_PORTS
           and all(r["class"] == _VERDICT_CLASSES[r["port"]]["class"]
                   and r["direction"] == _VERDICT_CLASSES[r["port"]]["direction"] for r in clean["rows"]), clean["rows"])
    _check("endpoint counts are the cell pins and transistor terminals on each net",
           [r["layout_endpoints"] for r in clean["rows"]] == [4, 2, 2, 3, 0]
           and all(r["layout_endpoints"] == r["reference_endpoints"] for r in clean["rows"]), clean["rows"])
    _check("identical multisets on every port: nothing mismatched, no stub difference",
           clean["mismatched_ports"] == [] and clean["stub_pin_differences"] == {}
           and clean["stub_pin_order_only_differences"] == [], clean)
    _check("only the port with nothing attached is unloaded",
           [r["port"] for r in clean["rows"] if r["unloaded"]] == ["z"]
           and rows["z"]["top_endpoints"] == [] and "layout_only" not in rows["vss"], rows["z"])
    _check("top endpoints are ranked by count then name",
           rows["vss"]["top_endpoints"] == [["cellA.VGND", 1], ["cellB.VGND", 1], ["nfet.b", 1], ["nfet.ds", 1]],
           rows["vss"]["top_endpoints"])
    moved = V.endpoint_audit(inp, _VERDICT, _VERDICT.replace("Xc1 x y vdd vss cellA", "Xc1 y x vdd vss cellA"))
    rows = _rows(moved)
    _check("a single moved cell pin in the reference flags exactly its two nets",
           moved["mismatched_ports"] == ["x", "y"] and not rows["x"]["endpoint_multiset_equal"]
           and rows["vss"]["endpoint_multiset_equal"], moved["mismatched_ports"])
    _check("each mismatched port names the endpoints only its own side has",
           rows["x"]["layout_only"] == [["cellA.A", 1]] and rows["x"]["reference_only"] == [["cellA.B", 1]]
           and rows["y"]["layout_only"] == [["cellA.B", 1]] and rows["y"]["reference_only"] == [["cellA.A", 1]], rows["x"])
    stubs = V.endpoint_audit(inp, _VERDICT, _VERDICT.replace("cellB A VPWR VGND", "cellB A VPWR VGND D")
                             .replace("Xc2 y vdd vss cellB", "Xc2 y vdd vss d_int cellB"))
    _check("a stub declared with another pin set is a stub pin-set difference that mismatches no port",
           stubs["stub_pin_differences"] == {"cellB": {"layout": ["A", "VPWR", "VGND"],
                                                        "reference": ["A", "VPWR", "VGND", "D"]}}
           and stubs["stub_pin_order_only_differences"] == [] and stubs["mismatched_ports"] == [], stubs)
    order = V.endpoint_audit(inp, _VERDICT, _VERDICT.replace("cellA A B VPWR VGND", "cellA B A VPWR VGND")
                             .replace("Xc1 x y vdd vss cellA", "Xc1 y x vdd vss cellA"))
    _check("the same pins in another order, with the X cards following it, is order-only",
           order["stub_pin_order_only_differences"] == ["cellA"] and order["stub_pin_differences"] == {}
           and order["mismatched_ports"] == [], order)


def check_coverage_matrix() -> None:
    """The per-port coverage verdict: four independent columns, each flipped by
    its own defect, and the clean count that sums them."""
    clean = _matrix(_clean_run(_VERDICT_PORTS))
    rows = _rows(clean)
    _check("a clean run is 5 of 5 ports clean on all four columns",
           clean["ports"] == clean["ports_clean"] == 5 and [r["port"] for r in clean["rows"]] == _VERDICT_PORTS
           and all(all(r[k] for k in _CLEAN) and not r["joined_with_other_port"] for r in clean["rows"]), clean)
    _check("the endpoint columns are the endpoint audit's",
           [r["endpoints_layout"] for r in clean["rows"]] == [4, 2, 2, 3, 0]
           and [r["endpoints_reference"] for r in clean["rows"]] == [4, 2, 2, 3, 0]
           and rows["y"]["top_endpoints"] == [["cellA.B", 1], ["cellB.A", 1], ["nfet.ds", 1]], rows["y"])
    limits = {l["id"]: l for l in clean["limitations"]}
    _check("limitations are L1-L15, with L15 reviewed and L14's order-only list empty",
           [l["id"] for l in clean["limitations"]]
           == ["L1", "L2", "L3", "L4", "L5", "L6", "L7", "L8", "L9", "L10", "L11", "L13", "L14", "L15", "L12"]
           and limits["L15"] == V.warning_review({}) and limits["L15"]["status"] == "reviewed"
           and "pin order ()" in limits["L14"]["detail"], [l["id"] for l in clean["limitations"]])
    _check("L13 names the unloaded ports and the supply notes attach to vss and vdd only",
           clean["unloaded_ports"] == ["z"] and "(z .. z)" in limits["L13"]["detail"]
           and [r["port"] for r in clean["rows"] if "supply_note" in r] == ["vss", "vdd"]
           and [r["port"] for r in clean["rows"] if r["no_cell_or_device_loads"]] == ["z"], clean["unloaded_ports"])
    _check("L9 names both audit artifacts and the stub tables are carried",
           "drc_coverage_audit.md / drc_coverage_audit.json" in limits["L9"]["detail"]
           and clean["stub_pin_differences"] == {} and clean["stub_pin_order_only_differences"] == []
           and "NOT foundry sign-off" in clean["not_signoff"], limits["L9"]["detail"])
    md = V.coverage_markdown(clean)
    _check("coverage markdown renders the headline, every port row and the fifteen limitations",
           "**5 of 5 whole-block ports are clean**" in md
           and "| `z` | digital_external | input | yes | yes | yes | 0/0 | yes |" in md
           and md.count("\n| L") == 15 and "## Stub pin-set differences" not in md, md)

    run = _unpaired(_clean_run(_VERDICT_PORTS), "z")
    run["canon"]["joined_pins"] = {"x|y": ["x", "y"]}
    joined = _matrix(run)
    rows = _rows(joined)
    _check("a joined pin flips joined_with_other_port on both of its ports and nothing else",
           rows["x"]["joined_with_other_port"] and rows["y"]["joined_with_other_port"]
           and all(rows[p][k] for p in ("x", "y") for k in _CLEAN)
           and not any(r["joined_with_other_port"] for r in joined["rows"] if r["port"] not in ("x", "y")), joined["rows"])
    _check("a port missing from the LVS pin correspondence flips lvs_paired_by_name on exactly that port",
           [r["port"] for r in joined["rows"] if not r["lvs_paired_by_name"]] == ["z"], joined["rows"])
    _check("the clean count drops by exactly the three verdicts that flipped",
           joined["ports"] == 5 and joined["ports_clean"] == 2, (joined["ports"], joined["ports_clean"]))
    md = V.coverage_markdown(joined)
    _check("coverage markdown marks a failed column in bold and counts the clean ports",
           "**2 of 5 whole-block ports are clean**" in md
           and "| `x` | analog_external | input | yes | **NO** | yes | 2/2 | yes |" in md
           and "| `z` | digital_external | input | yes | yes | **NO** | 0/0 | yes |" in md, md)

    run = _clean_run(_VERDICT_PORTS)
    run["canon"]["ports_missing"] = ["vss"]
    run["canon"]["ports_duplicated"] = ["vdd"]
    rows = _rows(_matrix(run))
    _check("a missing and a duplicated pin each flip extracted_pin_unique on their own port",
           not rows["vss"]["extracted_pin_unique"] and not rows["vdd"]["extracted_pin_unique"]
           and all(rows[p]["extracted_pin_unique"] for p in ("x", "y", "z")), rows["vss"])
    moved = V.endpoint_audit(_Inputs(_VERDICT_PORTS, _VERDICT_CLASSES), _VERDICT,
                             _VERDICT.replace("Xc1 x y vdd vss cellA", "Xc1 y x vdd vss cellA"))
    cov = _matrix(_clean_run(_VERDICT_PORTS), moved)
    _check("an endpoint mismatch flips endpoint_multiset_equal on its ports and carries the stub tables",
           [r["port"] for r in cov["rows"] if not r["endpoint_multiset_equal"]] == ["x", "y"]
           and cov["ports_clean"] == 3 and cov["stub_pin_differences"] == moved["stub_pin_differences"], cov["rows"])
    order = V.endpoint_audit(_Inputs(_VERDICT_PORTS, _VERDICT_CLASSES), _VERDICT,
                             _VERDICT.replace("cellA A B VPWR VGND", "cellA B A VPWR VGND")
                             .replace("Xc1 x y vdd vss cellA", "Xc1 y x vdd vss cellA"))
    cov = _matrix(_clean_run(_VERDICT_PORTS), order)
    _check("an order-only stub difference is listed, not counted against a port",
           cov["stub_pin_order_only_differences"] == ["cellA"] and cov["ports_clean"] == 5
           and "pin order (cellA)" in next(l for l in cov["limitations"] if l["id"] == "L14")["detail"], cov)


def check_baseline_checks() -> None:
    """The gate behind ``verify-whole.py run``: silent on a clean run, and one
    message per defect it watches."""
    inp = _Inputs(_VERDICT_PORTS, _VERDICT_CLASSES)
    clean = _clean_run(_VERDICT_PORTS)
    endpoint = V.endpoint_audit(inp, _VERDICT, _VERDICT)
    _check("a clean run raises no baseline complaint", V.baseline_checks(inp, clean, endpoint) == [],
           V.baseline_checks(inp, clean, endpoint))

    def messages(run: dict, ep: dict = endpoint) -> list[str]:
        return V.baseline_checks(inp, {**clean, **run}, ep)

    anchored = {"topology.top_level_pins_anchored": 1}
    _check("the anchored-pins warning has a recorded explanation and is accepted",
           messages({"lvs": {**clean["lvs"], "category_counts": anchored}}) == [],
           messages({"lvs": {**clean["lvs"], "category_counts": anchored}}))
    lvs = {**clean["lvs"], "status": "mismatch", "error_count": 1, "category_counts": {"net.other": 1},
           "counts": {"pins": {"layout": 4, "reference": 5}}}
    _check("LVS status, an unexplained warning category and the pin count are three separate complaints",
           messages({"lvs": lvs}) == ["LVS status 'mismatch', error_count 1",
                                      "LVS reports a warning category with no recorded explanation",
                                      "LVS pin counts {'layout': 4, 'reference': 5} != 5 ports"], messages({"lvs": lvs}))
    canon = {"ports_missing": ["vss"], "ports_duplicated": [], "joined_pins": {}}
    _check("a missing pin is a canonicalisation complaint", messages({"canon": canon}) == [f"pin canonicalisation: {canon}"],
           messages({"canon": canon}))
    canon = {"ports_missing": [], "ports_duplicated": ["vdd"], "joined_pins": {}}
    _check("a duplicated pin is a canonicalisation complaint", messages({"canon": canon}) == [f"pin canonicalisation: {canon}"],
           messages({"canon": canon}))
    canon = {"ports_missing": [], "ports_duplicated": [], "joined_pins": {"x|y": ["x", "y"]}}
    _check("a joined pin is a canonicalisation complaint", messages({"canon": canon}) == [f"pin canonicalisation: {canon}"],
           messages({"canon": canon}))
    moved = V.endpoint_audit(inp, _VERDICT, _VERDICT.replace("Xc1 x y vdd vss cellA", "Xc1 y x vdd vss cellA"))
    _check("an endpoint mismatch names its ports", messages({}, moved) == ["endpoint audit mismatches on ports ['x', 'y']"],
           messages({}, moved))
    stubs = V.endpoint_audit(inp, _VERDICT, _VERDICT.replace("cellB A VPWR VGND", "cellB A VPWR VGND D")
                             .replace("Xc2 y vdd vss cellB", "Xc2 y vdd vss d_int cellB"))
    _check("a stub pin-set difference is its own complaint",
           messages({}, stubs) == ["stub pin lists differ: {'cellB': {'layout': ['A', 'VPWR', 'VGND'], "
                                             "'reference': ['A', 'VPWR', 'VGND', 'D']}}"], messages({}, stubs))
    _check("a device count other than 264 is a complaint",
           messages({"extract": {"device_count": 263, "dead_metal": []}}) == ["extract device_count 263 != 264"],
           messages({"extract": {"device_count": 263, "dead_metal": []}}))

    def cluster(layer: int, left: float) -> dict:
        return {"layer": layer, "datatype": 20,
                "bbox_um": {"left": left, "bottom": 1.0, "right": left + 1.0, "top": 2.0}}

    inside, outside, above = cluster(67, 1.0), cluster(68, -5.0), cluster(72, 1.0)
    dead = V.dead_metal_review(inp, {"dead_metal": [inside, outside, above]})
    _check("dead metal is sorted into the digital macro's bbox and by layer",
           dead["clusters"] == 3 and dead["by_layer"] == {"67/20": 1, "68/20": 1, "72/20": 1}
           and dead["inside_digital_macro_bbox"] == 2 and dead["outside_digital_macro"] == [outside]
           and dead["on_layers_above_met1"] == [above], dead)
    counts = [len(messages({"extract": {"device_count": 264, "dead_metal": [e]}})) for e in (inside, outside, above)]
    _check("dead metal inside the digital macro on li1/mcon/met1 is accepted; outside it or above met1 is not",
           counts == [0, 1, 1], counts)


_REFERENCE = """\
* head
.subckt trng_whole a y vdd vss
* ---- analog sampler_core: transistor level (flattened, every device kept)
Xa_sr1_Misp raw_bit raw_valid vdd vss sky130_fd_pr__nfet_01v8 L=0.15u W=1.0u
* ---- digital trng_digital: standard-cell level (pin-only black boxes)
Xu1 a raw_bit vss vdd vdd d_n1 sky130_fd_sc_hd__inv_1
Xu2 raw_valid raw_bitx vss vdd vdd d_n2 sky130_fd_sc_hd__buf_1
.ends trng_whole
* ---- pin-only standard-cell stubs (PDK pin order; VNB omitted, see header)
.subckt sky130_fd_sc_hd__inv_1 A VGND VPB VPWR Y
.ends sky130_fd_sc_hd__inv_1
"""


def check_fault_control_helpers() -> None:
    """The text side of a fault control: the reference swap, the cards an LVS
    error may name instead of a net, and the evidence records."""
    swapped, count = V.swap_reference_nets(_REFERENCE, "raw_bit", "raw_valid")
    _check("swap_reference_nets exchanges two nets on the digital cell cards only, pin by pin",
           count == 2 and "Xu1 a raw_valid vss vdd vdd d_n1 sky130_fd_sc_hd__inv_1" in swapped
           and "Xu2 raw_bit raw_bitx vss vdd vdd d_n2 sky130_fd_sc_hd__buf_1" in swapped, swapped)
    _check("the analog cards and the stubs are left alone and a net that is only a prefix of another stays",
           swapped.split("* ---- digital")[0] == _REFERENCE.split("* ---- digital")[0]
           and swapped.split(".ends trng_whole")[1] == _REFERENCE.split(".ends trng_whole")[1]
           and swapped.count("\n") == _REFERENCE.count("\n"), swapped)
    _check("swapping the same pair back restores the reference byte for byte",
           V.swap_reference_nets(swapped, "raw_bit", "raw_valid") == (_REFERENCE, 2), V.swap_reference_nets(swapped, "raw_bit", "raw_valid")[1])
    _check("two nets the reference does not carry leave it untouched",
           V.swap_reference_nets(_REFERENCE, "nope_a", "nope_b") == (_REFERENCE, 0), V.swap_reference_nets(_REFERENCE, "nope_a", "nope_b")[1])
    _check("ref_neighbors names the reference cards on a net and the path prefix of its analog ones",
           V.ref_neighbors(_REFERENCE, ["raw_bit"]) == ({"A_SR1_MISP", "U1"}, {"A_SR1_"}), V.ref_neighbors(_REFERENCE, ["raw_bit"]))
    _check("ref_neighbors stays empty on a net no card carries",
           V.ref_neighbors(_REFERENCE, ["nope"]) == (set(), set()), V.ref_neighbors(_REFERENCE, ["nope"]))
    ev = V.pin_evidence({"ports_missing": ["vss", "z"], "joined_pins": {"x|y": ["x", "y"], "a|b": ["a", "b"]}}, ["y", "z"])
    _check("pin_evidence keeps only the entries naming the control's nets",
           ev == {"ports_missing": ["z"], "joined_pins": {"x|y": ["x", "y"]}}, ev)
    mismatches = [{"severity": "warning", "category": "w"}] + [
        {"severity": "error", "category": f"e{i}", "net": f"n{i}", "stray": i} for i in range(5)]
    sample = V.error_sample({"mismatches": mismatches}, 3)
    _check("error_sample keeps error-severity mismatches only, up to the limit, with the recorded keys",
           [m["category"] for m in sample] == ["e0", "e1", "e2"]
           and set(sample[0]) == {"category", "description", "side", "net", "device", "property", "instance", "subcircuit", "details"}, sample)
    lvs = {"status": "match", "mismatch_count": 0, "error_count": 0, "category_counts": {"topology.top_level_pins_anchored": 1},
           "counts": {"pins": {"layout": 5, "reference": 5}}, "mismatches": [{"severity": "error"}],
           "environment": {"layout_sha256": "sha256:layout", "reference_sha256": "sha256:reference"}}
    _check("stable_lvs_view is the report slice that must not move between two runs of one design",
           V.stable_lvs_view(lvs) == {"status": "match", "mismatch_count": 0, "error_count": 0,
                                      "category_counts": {"topology.top_level_pins_anchored": 1},
                                      "counts": {"pins": {"layout": 5, "reference": 5}},
                                      "layout_sha256": "sha256:layout", "reference_sha256": "sha256:reference"}, V.stable_lvs_view(lvs))
    inp = _Inputs(["a", "b"], iface={
        "whole_block_nets": [
            {"whole_block_pin": "a", "analog_port_composed_um": {"x": 1.0, "y": 2.0}, "analog_port_layer": [69, 20],
             "digital_port_composed_um": {"x": 3.0, "y": 4.0}, "digital_port_layer": [70, 20],
             "boundary_pad": {"x_um": 5.0, "y_um": 6.0}},
            {"whole_block_pin": "b", "analog_port_composed_um": {"x": 7.0, "y": 8.0}, "analog_port_layer": [69, 20]}],
        "digital_pins": [{"pin": "clk", "composed_um": {"x": 9.0, "y": 9.0}, "layer": [72, 20]}]})
    _check("terminals maps a shared net's analog, digital and pad points onto their metal levels",
           V.terminals(inp, "a") == {"analog_port": (1.0, 2.0, "m2"), "digital_port": (3.0, 4.0, "m3"), "pad": (5.0, 6.0, "m5")},
           V.terminals(inp, "a"))
    _check("terminals leaves out the ends a net does not have and takes a digital-only pin from digital_pins",
           V.terminals(inp, "b") == {"analog_port": (7.0, 8.0, "m2")}
           and V.terminals(inp, "clk") == {"digital_port": (9.0, 9.0, "m5")}, (V.terminals(inp, "b"), V.terminals(inp, "clk")))


def check_report_text_helpers() -> None:
    """Request documents, warning bookkeeping and the host-path hygiene that
    keeps scratch and home directories out of committed evidence."""
    work = Path("/scratch/trng_whole/verify")
    reqs = V.write_requests(work, Path("/scratch/trng_whole/trng_whole.gds"), work / "lvs.ref.spice", ["vdd", "vss"], "/pdk/lib.lef")
    _check("write_requests writes the committed relative paths, the declared pins and the pin anchor",
           reqs == {"extract": {"schema": "klt.extract.request/1", "file": "../trng_whole.gds", "deck": "sky130",
                                "top": "trng_whole", "pins": "vdd,vss", "abstract_cells": "sky130_fd_sc_hd__*",
                                "abstract_cell_lef": "/pdk/lib.lef", "output": "trng_whole.layout.raw.spice"},
                    "lvs": {"layout": {"netlist": "trng_whole.layout.spice", "top": "trng_whole"},
                            "reference": {"netlist": "lvs.ref.spice", "form": "subckt-call", "deck": "sky130", "top": "trng_whole"},
                            "options": {"anchor_top_level_pins": True}}}, reqs)
    pairing = V.lvs_pairing({"net_correspondence": [{"layout": "X", "reference": "X", "pin": True},
                                                    {"layout": "y", "reference": "Y", "pin": True},
                                                    {"layout": "Z", "reference": "Z", "pin": False},
                                                    {"layout": "a", "reference": "a"}]}, ["x", "y", "z"])
    _check("lvs_pairing counts a port as paired only for a same-named, pin-flagged correspondence, either case",
           pairing == {"ports_paired_by_name": 1, "ports_not_paired": ["y", "z"]}, pairing)
    lvs = {"category_counts": {"net.a": 2, "topology.top_level_pins_anchored": 1}, "category_error_counts": {"net.a": 1}}
    _check("warn_summary lists each category with its count and error count",
           V.warn_summary(lvs) == [{"category": "net.a", "count": 2, "error_count": 1},
                                   {"category": "topology.top_level_pins_anchored", "count": 1, "error_count": 0}], V.warn_summary(lvs))
    review = V.accepted_warnings(lvs)
    _check("accepted_warnings explains the anchored-pins disclosure and marks every other category UNEXPLAINED",
           [w["explanation"] == "UNEXPLAINED" for w in review] == [True, False]
           and "anchor_top_level_pins" in review[1]["explanation"], review)
    _check("summarise_endpoints ranks by count then name and truncates",
           V.summarise_endpoints(Counter({"b": 2, "a": 2, "c": 1, "d": 1, "e": 1}), 3) == [["a", 2], ["b", 2], ["c", 1]],
           V.summarise_endpoints(Counter({"b": 2, "a": 2, "c": 1, "d": 1, "e": 1}), 3))
    home = str(Path.home())
    text = f'{{"lef": "{home}/pdk/x.lef", "lvs": "/tmp/verify-whole-abc/x/trng_whole/verify/lvs.json", "gds": "/private/var/x.gds"}}'
    _check("host_path_hits finds the home directory, the scratch tree and macOS-private paths",
           V.host_path_hits(text) == [f"{home}/pdk/x.lef", "/tmp/verify-whole-abc/x/trng_whole/verify/lvs.json", "/private/var/x.gds"],
           V.host_path_hits(text))
    _check("host_path_hits stays silent on repo-relative and placeholder paths",
           V.host_path_hits('{"lef": "${PDK_ROOT}/lib.lef", "gds": "../trng_whole.gds", "x": "~/.klt/x"}') == [],
           V.host_path_hits('{"lef": "${PDK_ROOT}/lib.lef", "gds": "../trng_whole.gds", "x": "~/.klt/x"}'))
    pdk = f"{home}/pdk/sky130A"
    root = str(V.REPO_ROOT)
    text = (f'{{"a": "/tmp/verify-whole-abc/x/trng_whole/verify/lvs.json", "b": "/tmp/verify-whole-abc/x/trng_whole/trng_whole.gds", '
            f'"c": "{root}/layout/trng_whole/verify/drc.json", "d": "{root}/layout/trng_whole/README.md", "e": "{root}/tools/x.py", '
            f'"pdk": "{pdk}", "h": "{home}/x"}}')
    scrubbed = V.scrub_host(text, pdk)
    _check("scrub_host turns scratch paths into the committed relative ones, repo paths repo-relative, the PDK root a placeholder and home ~",
           scrubbed == ('{"a": "lvs.json", "b": "../trng_whole.gds", "c": "drc.json", "d": "../README.md", '
                        '"e": "tools/x.py", "pdk": "${PDK_ROOT}", "h": "~/x"}'), scrubbed)
    _check("scrub_host leaves nothing host_path_hits can find", V.host_path_hits(scrubbed) == [], V.host_path_hits(scrubbed))


# --------------------------------------------------------------------------
# committed evidence
# --------------------------------------------------------------------------


def check_committed_evidence() -> None:
    if not (VERIFY / "verify.json").is_file():
        print("skip   committed evidence (layout/trng_whole/verify/verify.json absent)")
        return
    rep = json.loads((VERIFY / "verify.json").read_text())
    _check("verify.json states it is not sign-off", "NOT foundry sign-off" in rep["not_signoff"] and rep["provisional"] is True)
    for path, digest in rep["inputs_sha256"].items():
        _check(f"input hash current: {path}", sha(_REPO_ROOT / path) == digest, path)
    _check("reference hash current", sha(VERIFY / "lvs.ref.spice") == rep["reference"]["sha256"])
    lvs = json.loads((VERIFY / "lvs.json").read_text())
    drc = json.loads((VERIFY / "drc.json").read_text())
    _check("DRC is clean with zero violations", drc["status"] == "clean" and drc["violation_count"] == 0 and rep["drc"]["violation_count"] == 0)
    _check("the licon1.ongrid.1 rule that failed in #172 is enforced", "licon1.ongrid.1" in drc["coverage"]["rules_checked"])
    _check("DRC ran on the committed composed GDS",
           drc["provenance"]["input"]["content_hash"].split(":")[-1] == rep["inputs_sha256"][GDS_REL] or
           drc["provenance"]["input"]["content_hash"] == rep["drc"]["input_content_hash"])
    _check("LVS is a match with zero error mismatches", lvs["status"] == "match" and lvs["error_count"] == 0 and rep["lvs"]["error_count"] == 0)
    _check("the LVS report pins the committed canonical netlist and reference",
           lvs["environment"]["layout_sha256"] == rep["lvs"]["layout_netlist_sha256"] and lvs["environment"]["reference_sha256"] == rep["lvs"]["reference_sha256"])
    _check("every LVS warning category has a recorded explanation", all(w["explanation"] != "UNEXPLAINED" for w in rep["lvs"]["warnings_reviewed"]), rep["lvs"]["warnings_reviewed"])
    _check("anchoring covered all 123 whole-block ports", lvs["counts"]["pins"]["layout"] == 123 and lvs["counts"]["pins"]["reference"] == 123, lvs["counts"]["pins"])
    _check("power_connectivity / body_verification are disclosed as unchecked", rep["lvs"]["power_connectivity"] == "unchecked" and rep["lvs"]["body_verification"] == "unchecked")
    req = json.loads((VERIFY / "lvs.request.json").read_text())
    _check("the LVS request anchors top-level pins by name", req["options"].get("anchor_top_level_pins") is True)
    cov = json.loads((VERIFY / "coverage.json").read_text())
    _check("coverage matrix: all 123 ports clean on all four checks", cov["ports"] == 123 and cov["ports_clean"] == 123, (cov["ports"], cov["ports_clean"]))
    classes = Counter(r["class"] for r in cov["rows"])
    _check("coverage matrix names the four ring supplies and both supplies", all(any(r["port"] == p for r in cov["rows"]) for p in ("vddr1", "vddr2", "vddr3", "vddr4", "vdd", "vss")))
    _check("coverage matrix has every interface class", {"ring_supply", "logic_supply", "logic_ground", "shared_input", "analog_external", "digital_external"} <= set(classes), dict(classes))
    ids = {l["id"] for l in cov["limitations"]}
    _check("limitations name substrate/VNB, bodies, hierarchy, filler/tap and power checks", {"L1", "L2", "L3", "L5", "L6", "L7"} <= ids, ids)
    _check("no stub pin-list difference between layout and reference", cov["stub_pin_differences"] == {}, cov["stub_pin_differences"])
    ext = json.loads(gzip.decompress((VERIFY / "extract.json.gz").read_bytes()))
    _check("extract report: 264 devices, abstraction applied", ext["device_count"] == 264 and len(ext["abstracted_cells"]) == rep["extract"]["abstracted_cell_types"] > 0)
    # no host paths in any committed text
    for name in ("verify.json", "lvs.json", "drc.json", "extract.request.json", "lvs.request.json", "coverage.json"):
        text = (VERIFY / name).read_text()
        _check(f"no home-directory path in {name}", "/home/" not in text and "/Users/" not in text)


def check_committed_verdict_reproduces() -> None:
    """The committed verdict artifacts are what the library computes from the
    committed reports: no klt, no PDK, no GDS read. The entry point's own
    ``Inputs`` supplies the port list and classes, so the attributes the moved
    functions are duck-typed on are read from the real object."""
    if not (VERIFY / "verify.json").is_file():
        print("skip   committed verdict reproduction (layout/trng_whole/verify/verify.json absent)")
        return
    rep = json.loads((VERIFY / "verify.json").read_text())
    inp = _load_verify_whole(VERIFY.parent).Inputs()
    ref_text = (VERIFY / "lvs.ref.spice").read_text()
    endpoint = V.endpoint_audit(inp, (VERIFY / "trng_whole.layout.spice").read_text(), ref_text)
    run = {"lvs": json.loads((VERIFY / "lvs.json").read_text()), "canon": rep["pin_canonicalisation"],
           "extract": json.loads(gzip.decompress((VERIFY / "extract.json.gz").read_bytes())),
           "raw_netlist_sha256": rep["extract"]["raw_netlist_sha256"]}
    drc = json.loads((VERIFY / "drc.json").read_text())
    cov = V.coverage_matrix(inp, run, endpoint, rep["reference"]["facts"], drc, rep["tool_pins"])
    committed = json.loads((VERIFY / "coverage.json").read_text())
    _check("committed coverage.json is what the library computes from the committed reports",
           cov == committed, [k for k in cov if cov[k] != committed.get(k)])
    _check("committed coverage.md is exactly what the committed coverage JSON renders to",
           (VERIFY / "coverage.md").read_text() == V.coverage_markdown(committed))
    b = {"inp": inp, "run": run, "drc": drc, "pins": rep["tool_pins"], "ref_text": ref_text,
         "ref_facts": rep["reference"]["facts"], "endpoint": endpoint, "coverage": cov}
    fresh = V.verify_report(b)
    _check("committed verify.json is what the library computes from the committed reports",
           fresh == rep, [k for k in fresh if fresh[k] != rep.get(k)])
    joined = {**run["canon"], "joined_pins": {"bus_wdata[0]|bus_wdata[1]": ["bus_wdata[0]", "bus_wdata[1]"]}}
    unpaired = _unpaired(run, "bus_wdata[2]")
    dirty = V.coverage_matrix(inp, {**unpaired, "canon": joined}, endpoint, rep["reference"]["facts"], drc, rep["tool_pins"])
    _check("a joined pair flips joined_with_other_port on both of its ports",
           [r["port"] for r in dirty["rows"] if r["joined_with_other_port"]] == ["bus_wdata[0]", "bus_wdata[1]"],
           [r["port"] for r in dirty["rows"] if r["joined_with_other_port"]])
    _check("a dropped pin correspondence flips lvs_paired_by_name on exactly that port",
           [r["port"] for r in dirty["rows"] if not r["lvs_paired_by_name"]] == ["bus_wdata[2]"],
           [r["port"] for r in dirty["rows"] if not r["lvs_paired_by_name"]])
    _check("the clean count falls by exactly the three flipped verdicts and nothing else in the matrix moves",
           dirty["ports_clean"] == committed["ports_clean"] - 3
           and [k for k in dirty if dirty[k] != committed[k]] == ["ports_clean", "rows"],
           (committed["ports_clean"], dirty["ports_clean"], [k for k in dirty if dirty[k] != committed[k]]))


def check_committed_controls() -> None:
    path = VERIFY / "controls" / "controls.json"
    if not path.is_file():
        print("skip   committed controls (controls.json absent)")
        return
    c = json.loads(path.read_text())
    rep = json.loads((VERIFY / "verify.json").read_text())
    _check("controls ran against the committed golden GDS", c["golden_gds_sha256"] == rep["inputs_sha256"][GDS_REL])
    _check("golden inputs were unchanged by the controls", c["golden_gds_unchanged"] is True and c["reference_sha256"] == rep["reference"]["sha256"])
    kinds = {r["kind"] for r in c["controls"]}
    _check("swapped signal, disconnected interface and supply short are all covered", {"swap_labels", "swap_reference", "disconnect", "supply_short"} <= kinds, kinds)
    for r in c["controls"]:
        _check(f"{r['id']}: reached the LVS comparison", r["reached_lvs_comparison"] is True)
        _check(f"{r['id']}: LVS mismatch with error-severity evidence naming the nets", r["lvs"]["status"] == "mismatch" and r["lvs"]["error_count"] > 0 and r["lvs"]["evidence"]["errors_naming_them"] > 0, r["lvs"]["evidence"])
        _check(f"{r['id']}: detected", r["detected"] is True)
        _check(f"{r['id']}: the defect was proven present before verification", bool(r["defect"].get("pre_verification_proof")))
        _check(f"{r['id']}: golden inputs unchanged", r["golden_unchanged"] is True)
    _check("every control detected", c["all_detected"] is True)
    _check("controls' baseline re-run pins the same canonical netlist and reference as verify.json",
           c["baseline_rerun_after_controls"]["stable_view"]["layout_sha256"] == rep["lvs"]["layout_netlist_sha256"]
           and c["baseline_rerun_after_controls"]["stable_view"]["reference_sha256"] == rep["lvs"]["reference_sha256"])
    rr = c["baseline_rerun_after_controls"]
    _check("the untouched baseline still matches after the controls", rr["status"] == "match" and rr["error_count"] == 0 and rr["stable_fields_equal_to_first_baseline"] is True, rr)


def check_committed_control_replays() -> None:
    """The text side of the committed fault controls replays from the
    committed inputs with no GDS read: the reference swap, the disconnect
    control's probe points and the stable view of the baseline re-run."""
    path = VERIFY / "controls" / "controls.json"
    if not path.is_file():
        print("skip   committed control replays (controls.json absent)")
        return
    c = json.loads(path.read_text())
    inp = _load_verify_whole(VERIFY.parent).Inputs()
    ref_text = (VERIFY / "lvs.ref.spice").read_text()
    by = {r["id"]: r for r in c["controls"]}
    swap = by["swap-interface-reference"]
    new_ref, count = V.swap_reference_nets(ref_text, "raw_bit", "raw_valid")
    changed = sum(1 for x, y in zip(ref_text.split("\n"), new_ref.split("\n")) if x != y)
    _check("the reference-swap control's variant reference replays byte for byte: four cards, four pins, analog cards untouched",
           changed == swap["defect"]["edit"]["reference_cards_changed"] == 4
           and count == swap["defect"]["edit"]["net_pins_exchanged"] == 4
           and new_ref.split("* ---- digital")[0] == ref_text.split("* ---- digital")[0]
           and sha256_text(new_ref) == swap["variant_reference_sha256"]
           == swap["defect"]["pre_verification_proof"]["reference_sha256_after"], (changed, count))
    proof = by["disconnect-raw-bit"]["defect"]["pre_verification_proof"]
    _check("the disconnect control's probe points are the ones terminals() reads off the interface",
           {k: list(v) for k, v in V.terminals(inp, "raw_bit").items()} == proof["terminals"], proof["terminals"])
    _check("the controls' baseline re-run has the stable view of the committed LVS report",
           V.stable_lvs_view(json.loads((VERIFY / "lvs.json").read_text())) == c["baseline_rerun_after_controls"]["stable_view"],
           c["baseline_rerun_after_controls"]["stable_view"])


# --------------------------------------------------------------------------
# DRC coverage audit (issue #281)
# --------------------------------------------------------------------------

_STUB_TABLE_NAMES = {
    (64, 18): "dnwell.drawing", (89, 44): "capm.drawing", (97, 44): "capm2.drawing",
    (70, 44): "via3.drawing", (70, 20): "met3.drawing", (68, 20): "met1.drawing",
}
_STUB_RULES = [
    {"id": "dnwell.angle.1", "check": "angle", "layers": ["dnwell.drawing"]},
    {"id": "capm.enclosing.via3.1", "check": "enclosing", "layers": ["capm.drawing", "via3.drawing"]},
    {"id": "met3.enclosing.capm.1", "check": "enclosing", "layers": ["met3.drawing", "capm.drawing"]},
]


def check_coverage_audit_logic() -> None:
    """Controls 1-5 with counts derived from the fixture spec (no klt, no GDS).
    The deck rules and layer table are a small stub carrying the committed pin:
    this exercises the verdict logic and the drift / hash gates, not the deck."""
    drc = json.loads((VERIFY / "drc.json").read_text())
    pin = A.pinned_deck_hash(drc)
    rules = {"content_hash": pin, "rules": _STUB_RULES}
    summary = A.run_controls(real_drc=drc, real_rules=rules, table=(pin, dict(_STUB_TABLE_NAMES)),
                             count_fn=lambda spec, extra: A.stub_layers_doc(spec, extra))
    for r in summary["controls"]:
        _check(f"audit control {r['id']} (stubbed counts)", r["passed"], r.get("observed") or r.get("cases"))
    ids = {r["id"].split("-")[0] for r in summary["controls"]}
    _check("audit controls cover 1 absent, 2 residual, 3 unresolved, 4 two-layer, 5 drift",
           {"1", "2", "3a", "3b", "3c", "4a", "4b", "5"} <= ids, ids)
    # a check kind the audit does not know never becomes vacuous on a shape count alone
    row = A.classify_rule({"rule": "x", "reason": None, "lists": []}, {"x": {"check": "isolated", "layers": ["dnwell.drawing"]}},
                          {"dnwell.drawing": ["64/18"]}, {"64/18"}, {})
    _check("unknown check kind with an empty layer stays unresolved", row["verdict"] == "unresolved", row)
    row = A.classify_rule({"rule": "x", "reason": None, "lists": []}, {"x": {"check": "angle", "layers": ["dnwell.drawing"]}},
                          {"dnwell.drawing": ["64/18"]}, set(), {})
    _check("a layer the pinned DRC run did not read stays unresolved", row["verdict"] == "unresolved", row)


def check_committed_coverage_audit() -> None:
    path = VERIFY / "drc_coverage_audit.json"
    if not path.is_file():
        print("skip   committed coverage audit (drc_coverage_audit.json absent)")
        return
    doc = json.loads(path.read_text())
    drc = json.loads((VERIFY / "drc.json").read_text())
    rep = json.loads((VERIFY / "verify.json").read_text())
    cov = drc["coverage"]
    _check("audit is labelled evidence, not sign-off", "not sign-off" in doc["not_signoff"] and "antenna" in doc["not_signoff"])
    _check("audit is pinned to drc.json's deck hash", doc["inputs"]["deck"]["content_hash"] == drc["provenance"]["deck"]["content_hash"])
    _check("audit describes the committed composed GDS",
           doc["inputs"]["gds_sha256"] == rep["inputs_sha256"][GDS_REL] and doc["inputs"]["drc_report_input_matches_gds"])
    want = {e["id"] for e in cov["inapplicable"]} | set(cov["rules_skipped"]) | {e["id"] if isinstance(e, dict) else e for e in cov["skipped"]}
    got = [r["rule"] for r in doc["rules"]]
    _check(f"every not-run rule is classified exactly once ({len(want)})", sorted(got) == sorted(want), sorted(want ^ set(got)))
    _check("every rule verdict is one of the three", all(r["verdict"] in ("vacuous-confirmed", "residual", "unresolved") for r in doc["rules"]))
    for r in doc["rules"]:
        if r["verdict"] != "vacuous-confirmed":
            continue
        empty = [lay for lay in r["deck_layers"] if lay["gds"] and lay["geometry"] == 0]
        _check(f"{r['rule']}: vacuous verdict backed by a mapped zero-geometry layer and a known kind",
               bool(empty) and r["check"] in A.SINGLE_LAYER_KINDS + A.TWO_LAYER_KINDS
               and len(r["deck_layers"]) == (1 if r["check"] in A.SINGLE_LAYER_KINDS else 2), r)
    _check("every unruled stream layer is listed in order",
           [u["gds"] for u in doc["unruled_layers"]] == cov["layers_in_stream_without_rules"])
    _check("no unruled layer is labelled absent", all(u["verdict"] in ("present-unruled", "text-or-marker-only") for u in doc["unruled_layers"]),
           [u for u in doc["unruled_layers"] if u["verdict"] not in ("present-unruled", "text-or-marker-only")])
    for u in doc["unruled_layers"]:
        _check(f"unruled {u['gds']}: verdict follows its counts",
               u["geometry"] == u["flattened_shapes"] - u["text_count"]
               and (u["verdict"] == "text-or-marker-only") == (u["geometry"] == 0 or u["annotation"]), u)
    _check("stream fully accounted (checked + unruled)", doc["summary"]["stream_layers_unaccounted"] == [], doc["summary"])
    md = (VERIFY / "drc_coverage_audit.md").read_text()
    _check("committed audit markdown is exactly what the JSON renders to", md == A.markdown(doc))
    _check("no home-directory path in the audit", "/home/" not in path.read_text() + md and "/Users/" not in path.read_text() + md)
    covj = json.loads((VERIFY / "coverage.json").read_text())
    l9 = next(item for item in covj["limitations"] if item["id"] == "L9")
    _check("coverage L9 cites both audit tables", "drc_coverage_audit.md" in l9["detail"] and "Table 1" in l9["detail"] and "Table 2" in l9["detail"], l9)
    _check("coverage L9 keeps the foundry/antenna/density/seal-ring/latch-up limitations",
           all(w in l9["detail"] for w in ("not foundry DRC clean", "antenna", "density", "seal-ring", "latch-up")), l9)
    ctl = VERIFY / "controls" / "drc_coverage_audit_controls.json"
    if ctl.is_file():
        c = json.loads(ctl.read_text())
        _check("committed audit controls (real klt counts) all passed", c["all_passed"] is True and len(c["controls"]) >= 9)
        _check("audit controls ran on the pinned deck", c["deck_content_hash"] == drc["provenance"]["deck"]["content_hash"])
    else:
        _check("committed audit controls present", False, str(ctl))


# --------------------------------------------------------------------------
# physical estimates (issue #283): pure calculator logic, committed contract
# --------------------------------------------------------------------------

_PURE_SURFACE = (
    "SCHEMA_VERSION", "ISSUE", "LEVELS", "DENSITY_LAYERS", "FLAT_KEYS", "DECK_LAYER_NAMES",
    "WINDOW_UM", "STRIDE_UM", "JSON_NAME", "MD_NAME", "CONTROLS_JSON", "CONTROLS_MD",
    "CONTROL_TOP", "NOT_SIGNOFF", "DEFINITIONS",
    "EstimateError",
    "validate_grid", "window_grid", "window_density", "cumulative_areas", "antenna_ratios",
    "split_labels", "match_gate_components", "gate_areas_from_extract", "layer_map_from_table",
    "build_document", "drift", "markdown",
)

_ENTRY_POINT_ONLY_IMPORTS = ("klayout", "_gds_geometry", "_hashing", "_klt_common")


def check_physical_estimates_library_seam() -> None:
    """Issue #818: the klayout-free half of the estimates is the library
    ``physical_estimates_lib.py``. The shared seam check pins that it
    imports with nothing but the stdlib -- imported in a fresh interpreter
    that refuses the entry point's other dependencies (``klayout``,
    ``_gds_geometry``, ``_hashing``, ``_klt_common``) -- and that
    ``physical_estimates`` re-exports its whole public surface as the same
    objects: one ``EstimateError`` class in particular, or the ``except``
    clauses in the entry point and in ``verify-whole.py`` would stop
    catching. ``_PURE_SURFACE`` is the contracted surface, so a public
    symbol added to the library but not re-exported, or not listed, fails
    here. The refusal control loads the entry point itself: it does import
    the geometry stack, so it must be refused naming it."""
    _checker.library_seam(
        lib_path=_HERE / "bin" / "physical_estimates_lib.py",
        lib=PEL,
        surface=_PURE_SURFACE,
        surface_of=public_names,
        reexporter=PE,
        roots={"__future__", "math"},
        refused=_ENTRY_POINT_ONLY_IMPORTS,
        refusal_target=PE.__name__,
        refusal_names=_ENTRY_POINT_ONLY_IMPORTS,
    )


def check_physical_estimate_logic() -> None:
    window_grid, window_density = PE.window_grid, PE.window_density
    cumulative_areas, antenna_ratios, split_labels = PE.cumulative_areas, PE.antenna_ratios, PE.split_labels
    match_gate_components, gate_areas_from_extract = PE.match_gate_components, PE.gate_areas_from_extract
    build_document, drift, LEVELS = PE.build_document, PE.drift, PE.LEVELS
    _check("window grid tiles row-major with clipped edge windows",
           [(w["ix"], w["iy"], round(w["area"], 9)) for w in window_grid((0, 0, 250, 150), 100, 100)[0]]
           == [(0, 0, 10000.0), (1, 0, 10000.0), (2, 0, 5000.0),
               (0, 1, 5000.0), (1, 1, 5000.0), (2, 1, 2500.0)],
           window_grid((0, 0, 250, 150), 100, 100)[0])
    n, skipped = window_grid((0, 0, 250, 150), 100, 40)
    _check("overlapping strides tile ceil(dim/stride) per axis", (len(n), skipped) == (7 * 4, 0), (len(n), skipped))
    n, skipped = window_grid((0, 0, 0, 0), 100, 100)
    _check("a zero-area boundary yields no windows and nothing skipped", (n, skipped) == ([], 0), (n, skipped))
    for window, stride in ((0, 1), (1, 0), (1, 2), (-3, 1)):
        _raises(f"invalid grid (window={window}, stride={stride}) is refused",
                lambda window=window, stride=stride: window_grid((0, 0, 10, 10), window, stride),
                exc_type=PE.EstimateError)
    _check("a zero-area window is never divided by", window_density(5.0, 0.0) is None and window_density(5.0, -1.0) is None)
    _check("window density is geometry / window area", window_density(5.0, 100.0) == 0.05)
    cum = cumulative_areas({"li1": 1.0, "met2": 2.0})
    _check("cumulative areas run bottom-up and carry forward",
           cum == {"li1": 1.0, "met1": 1.0, "met2": 3.0, "met3": 3.0, "met4": 3.0, "met5": 3.0}, cum)
    r = antenna_ratios({"li1": 1.0, "met1": 2.0}, 1.0)
    _check("ratios are cumulative area / gate area per level", r["li1"] == 1.0 and r["met1"] == 3.0 and r["met5"] == 3.0, r)
    _check("a zero-gate net produces no ratio (never infinity)", antenna_ratios({"li1": 1.0}, 0.0) == {})
    _check("anonymous $N escapes and empty tokens are dropped",
           split_labels("\\$12,a,,$x,b", ",") == {"a", "b"} and split_labels("n1|n2", "|") == {"n1", "n2"})
    gate_sets = {"n1": {"n1", "x"}, "n2": {"n2", "x"}}
    m, amb, unm = match_gate_components([{"x"}, {"n1"}, {"n3"}, set()], gate_sets)
    _check("label-subset matching: shared-only labels ambiguous, unique labels match, foreign labels unmatched",
           (len(m), amb, unm) == (1, 1, 1), (m, amb, unm))
    m, amb, unm = match_gate_components([{"n1", "x"}], {"n1": {"n1", "x"}})
    _check("a full label set still matches its own net", (len(m), amb, unm) == (1, 0, 0), (m, amb, unm))
    gate = gate_areas_from_extract({
        "devices": [
            {"nets": {"g": "n1"}, "params": {"w_um": 2.0, "l_um": 0.1}},
            {"nets": {"g": "n1"}, "params": {"w_um": 1.0, "l_um": 0.1}},
            {"nets": {"g": "n2"}, "params": {"w_um": 0.0, "l_um": 0.1}},
            {"nets": {"g": "n3"}, "params": {}},
        ],
        "abstracted_cells": [{"instance_count": 5}, {"instance_count": 7}],
    })
    _check("gate W*L sums per net and counts devices",
           abs(gate["gate_area_um2"]["n1"] - 0.3) < 1e-12 and gate["gate_area_um2"]["n2"] == 0.0
           and gate["analog_devices"] == 3 and gate["devices_missing_params"] == 1, gate)
    _check("a gate net whose only device lacked params is registered with zero known area",
           "n3" in gate["gate_area_um2"] and gate["gate_area_um2"]["n3"] == 0.0
           and gate["devices_missing_params"] == 1 and gate["devices_per_gate_net"]["n3"] == 1, gate)
    _check("abstracted instances sum with their type count",
           (gate["abstracted_instances"], gate["abstracted_cell_types"]) == (12, 2), gate)

    density = {
        "top": "t", "windows_total": 2, "windows_skipped": 0,
        "drawn_area_um2_by_level": {"li1": 4.0, "met1": 8.0, "met2": 0.0, "met3": 0.0, "met4": 0.0, "met5": 0.0},
        "layers": [
            {"name": "li1", "gds": "67/20", "empty_layer": False, "drawn_area_um2": 4.0,
             "whole_block_density": 0.04, "windows_counted": 2, "window_densities": [0.1, 0.0],
             "density_min": 0.0, "density_max": 0.1, "density_mean": 0.05},
            {"name": "met1", "gds": "68/20", "empty_layer": False, "drawn_area_um2": 8.0,
             "whole_block_density": 0.08, "windows_counted": 2, "window_densities": [0.1, 0.1],
             "density_min": 0.1, "density_max": 0.1, "density_mean": 0.1},
        ],
    }
    components = {
        "components": [
            {"labels": ["n1", "x"], "area_um2": {lvl: (1.0 if lvl == "li1" else 2.0 if lvl == "met1" else 0.0)
                                                 for lvl in LEVELS}, "gate_net": "n1"},
            {"labels": ["n2"], "area_um2": {lvl: (1.0 if lvl == "li1" else 0.0) for lvl in LEVELS},
             "gate_net": "n2"},
            {"labels": ["solo"], "area_um2": {lvl: 0.5 for lvl in LEVELS}, "gate_net": None},
        ],
        "component_tokens": [{"n1", "x"}, {"n2"}, {"solo"}],
        "flat_nets_total": 4, "labeled": 3, "unlabeled": 1, "matched": 2, "ambiguous": 0, "unmatched": 1,
    }
    doc = build_document(
        gds_rel="g.gds", gds_sha256="sha256:g", geometry_sha256="sha256:gg", geometry_counts={"polygons": 1},
        extract_rel="e.json.gz", extract_sha256="sha256:e", extract_matches_gds=True,
        layer_map={"li1": (67, 20), "met1": (68, 20), "met2": (69, 20), "met3": (70, 20), "met4": (71, 20),
                   "met5": (72, 20), "poly": (66, 20)},
        layer_table_hash="sha256:t", klayout_version="test", bbox=(0.0, 0.0, 100.0, 100.0),
        gate=gate, components=components, density=density)
    nets = {e["net"]: e for e in doc["antenna"]["nets"]}
    _check("a gate net with components is rated with aggregated per-level areas",
           nets["n1"]["area_um2"]["li1"] == 1.0 and nets["n1"]["cumulative_ratio"]["met1"] == 3.0 / 0.3, nets["n1"])
    _check("a zero-gate-area net with conductor geometry is listed, unrated, and never infinite",
           nets["n2"]["cumulative_ratio"] == {} and nets["n2"]["gate_area_um2"] == 0.0
           and nets["n2"]["components"] == 1, nets["n2"])
    _check("worst-per-level tables exclude unratable nets",
           all(w["nets_rated"] == 1 for w in doc["antenna"]["ratios_by_level"]), doc["antenna"]["ratios_by_level"])
    _check("a gate net without conductor geometry is listed and counted",
           doc["antenna"]["gate_nets_without_conductor_geometry"] == ["n3"]
           and doc["coverage"]["gate_area"]["gate_nets_without_conductor_geometry"] == 1)
    gac = doc["coverage"]["gate_area"]
    _check("gate-net accounting covers every distinct gate net",
           gac["gate_nets_rated"] + gac["gate_nets_listed_zero_known_area"]
           + gac["gate_nets_without_conductor_geometry"] == gac["distinct_gate_nets"], gac)
    _check("labeled components matching no gate net are counted, not guessed",
           doc["coverage"]["conductor_components"]["labeled_matching_no_gate_net"] == 1)
    frac = doc["coverage"]["conductor_components"]["attributed_area_fraction_by_level"]
    _check("attributed-area fractions compare matched area with drawn area per level",
           frac["li1"] == 0.5 and frac["met1"] == 0.25 and frac["met5"] is None, frac)
    _check("all committed ratios are finite", all(math.isfinite(v) for e in doc["antenna"]["nets"]
                                                  for v in e["cumulative_ratio"].values()))
    _check("markdown renders from the same document", PE.markdown(doc) == PE.markdown(json.loads(PE.dumps(doc))))
    _check("drift: unchanged reproduces", drift(doc, json.loads(PE.dumps(doc))) == [])
    for label, mutate in (
        ("a density value", lambda d: d["density"]["layers"][0].__setitem__("density_max", 0.2)),
        ("a window-densities entry", lambda d: d["density"]["layers"][1].__setitem__("window_densities", [0.2, 0.1])),
        ("the window parameter", lambda d: d["definitions"]["density"].__setitem__("window_um", 50.0)),
        ("a net's gate area", lambda d: d["antenna"]["nets"][0].__setitem__("gate_area_um2", 0.4)),
        ("an input hash", lambda d: d["inputs"].__setitem__("gds_sha256", "sha256:other")),
        ("a coverage count", lambda d: d["coverage"]["gate_area"].__setitem__("analog_devices", 9)),
    ):
        edited = json.loads(PE.dumps(doc))
        mutate(edited)
        _check(f"drift: {label} changed is caught", bool(drift(doc, edited)), drift(doc, edited))
    edited = json.loads(PE.dumps(doc))
    edited["provenance"]["klayout_version"] = "other"
    _check("drift: a provenance-only change does not drift (by design)", drift(doc, edited) == [], drift(doc, edited))


def check_committed_physical_estimates() -> None:
    path = VERIFY / "physical_estimates.json"
    if not path.is_file():
        print("skip   committed physical estimates (physical_estimates.json absent)")
        return
    doc = json.loads(path.read_text())
    md = (VERIFY / "physical_estimates.md").read_text()
    _check("estimates are labelled estimate, not foundry sign-off",
           "NOT foundry sign-off" in doc["not_signoff"] and "not a density-rule verdict" in md)
    _check("definitions are in the artifact header",
           {"quantity", "window_um", "stride_um", "denominator"} <= set(doc["definitions"]["density"])
           and {"quantity", "conductor_source", "gate_source", "digital_exclusion", "zero_gate_nets",
                "not_modelled", "verdict"} <= set(doc["definitions"]["antenna"])
           and "ARBITRARY" in doc["definitions"]["density"]["window_provenance"])
    _check("the window grid is validated by definition",
           "window_um <= 0" in doc["definitions"]["density"]["grid_validation"])
    gds = _REPO_ROOT / GDS_REL
    ext = VERIFY / "extract.json.gz"
    _check("committed hashes still describe the committed inputs",
           doc["inputs"]["gds_sha256"] == sha(gds) and doc["inputs"]["gate_source_sha256"] == sha(ext))
    _check("the gate source is pinned to the committed GDS", doc["inputs"]["gate_source_matches_gds"] is True)
    _check("no home-directory path in the estimates", "/home/" not in path.read_text() + md and "/Users/" not in path.read_text() + md)
    ga = doc["coverage"]["gate_area"]
    _check("gate-side coverage accounts for every gate net",
           ga["gate_nets_rated"] + ga["gate_nets_listed_zero_known_area"]
           + ga["gate_nets_without_conductor_geometry"] == ga["distinct_gate_nets"]
           and len(doc["antenna"]["nets"]) == ga["gate_nets_rated"] + ga["gate_nets_listed_zero_known_area"])
    de = ga["digital_exclusion"]
    _check("digital exclusion uses the defined instance denominator",
           de["device_bearing_instances"] == ga["analog_devices"] + de["abstracted_instances"]
           and de["abstracted_instances"] > 0 and 0 < de["known_gate_area_fraction_of_instances"] < 1, de)
    nets = doc["antenna"]["nets"]
    _check("every committed ratio is finite and positive",
           all(math.isfinite(v) and v > 0 for e in nets for v in e["cumulative_ratio"].values()))
    for w in doc["antenna"]["ratios_by_level"]:
        rated = [e["cumulative_ratio"][w["level"]] for e in nets if w["level"] in e["cumulative_ratio"]]
        _check(f"worst {w['level']} ratio is the max over the rated nets",
               w["nets_rated"] == len(rated) and (w["worst_ratio"] == max(rated) if rated else w["worst_ratio"] is None), w)
    d = doc["density"]
    _check("density rows cover exactly the counted windows",
           all(len(lay["window_densities"]) == lay["windows_counted"]
               and lay["density_max"] == max(lay["window_densities"] or [0.0])
               and lay["density_min"] == min(lay["window_densities"] or [0.0]) for lay in d["layers"]))
    _check("whole-block densities are the drawn area over the boundary",
           all(abs(lay["whole_block_density"] - lay["drawn_area_um2"] / d["boundary"]["area_um2"]) < 1e-6
               for lay in d["layers"] if not lay["empty_layer"]))
    _check("committed markdown is exactly what the JSON renders to", md == PE.markdown(doc))
    _check("markdown has no unsubstituted template fields", not re.search(r"\{[a-zA-Z_]+\[", md), md)
    ctl = VERIFY / "controls" / "physical_estimates_controls.json"
    if ctl.is_file():
        c = json.loads(ctl.read_text())
        _check("committed estimate controls (real klayout) all passed", c["all_passed"] is True and len(c["controls"]) >= 9)
    else:
        _check("committed estimate controls present", False, str(ctl))


def check_physical_estimate_geometry() -> None:
    """klayout-gated: the real-geometry calculator controls and the
    verify-whole.py estimates_check glue on a redirected scratch copy."""
    try:
        import klayout.db  # noqa: F401, PLC0415
    except ImportError:
        print("skip   physical-estimate geometry controls (klayout not importable; pdk-nightly runs them)")
        return
    summary = PE.run_controls()
    for r in summary["controls"]:
        _check(f"estimate control {r['id']} (real klayout)", r["passed"], r.get("observed"))
    _check("real-geometry estimate controls all passed", summary["all_passed"])

    try:
        vw = _load_verify_whole()
    except Exception as exc:  # noqa: BLE001 -- optional deps of the entry point
        print(f"skip   estimates_check glue (cannot import verify-whole.py: {exc})")
        return
    import shutil  # noqa: PLC0415
    import tempfile  # noqa: PLC0415

    def snapshot(d: Path) -> dict:
        return {str(f.relative_to(d)): sha(f) for f in sorted(d.rglob("*")) if f.is_file()} if d.is_dir() else {}

    repo_before = snapshot(VERIFY)
    with tempfile.TemporaryDirectory(prefix="test-estimates-check-") as t:
        # a fake repo root mirroring layout/trng_whole: the whole block is
        # symlinked in (the GDS is read-only input), while the two committed
        # estimate artifacts are real copies that the negative controls edit.
        # rel() then yields the same repo-relative strings as the real run, so
        # an unchanged check can reproduce byte-for-byte.
        root = Path(t)
        whole = root / "layout" / "trng_whole"
        whole.mkdir(parents=True)
        (whole / "trng_whole.gds").symlink_to(_REPO_ROOT / "layout" / "trng_whole" / "trng_whole.gds")
        live = root / "live"
        live.mkdir()
        (live / "extract.json.gz").symlink_to(_REPO_ROOT / "layout" / "trng_whole" / "verify" / "extract.json.gz")
        (live / "physical_estimates.json").write_text((VERIFY / PE.JSON_NAME).read_text())
        (live / "physical_estimates.md").write_text((VERIFY / PE.MD_NAME).read_text())
        (whole / "verify").symlink_to(live)
        committed = json.loads((live / PE.JSON_NAME).read_text())
        vw.REPO_ROOT = root
        vw.SPEC_DIR = whole
        vw.VERIFY_DIR = whole / "verify"
        # the real rel() resolves symlinks (Path.resolve), which would leak the
        # temp absolute path into the inputs; scope a non-resolving rel to this
        # fake root instead -- same repo-relative strings as the real run
        vw.rel = lambda p: str(Path(p).relative_to(root))
        _check("estimates_check: unchanged committed estimates reproduce", vw.estimates_check() == [],
               vw.estimates_check())
        (live / PE.JSON_NAME).unlink()
        _check("estimates_check: a missing artifact is an explicit failure, not a pass",
               len(vw.estimates_check()) == 1 and "missing" in vw.estimates_check()[0], vw.estimates_check())
        doc = json.loads(json.dumps(committed))
        doc["density"]["layers"][0]["density_max"] += 0.01
        (live / PE.JSON_NAME).write_text(PE.dumps(doc))
        out = vw.estimates_check()
        _check("estimates_check: a perturbed density value drifts", bool(out) and "density" in out[0], out)
        (live / PE.JSON_NAME).write_text(PE.dumps(committed))
        doc = json.loads(json.dumps(committed))
        doc["definitions"]["density"]["window_um"] = 42.0
        (live / PE.JSON_NAME).write_text(PE.dumps(doc))
        _check("estimates_check: a changed window parameter drifts", bool(vw.estimates_check()))
        (live / PE.JSON_NAME).write_text(PE.dumps(committed))
        md = live / PE.MD_NAME
        md.write_text(md.read_text().replace("## Density", "## Density EDITED"))
        _check("estimates_check: an edited markdown drifts",
               any(PE.MD_NAME in line for line in vw.estimates_check()), vw.estimates_check())
        _check("estimates_check: the check republishes nothing",
               snapshot(live) == {PE.JSON_NAME: sha(live / PE.JSON_NAME), PE.MD_NAME: sha(md),
                                  "extract.json.gz": sha(live / "extract.json.gz")}
               and md.read_text() != PE.markdown(committed))
    _check("estimates_check tests left the committed estimates untouched", snapshot(VERIFY) == repo_before)


# --------------------------------------------------------------------------
# dispatcher: publication guards for `controls` / `all`
# --------------------------------------------------------------------------


def _load_verify_whole(spec_dir: Path | None = None):
    """The entry point as a fresh module, pointed at *spec_dir*'s composition
    when one is given (its default is the four-word layout/trng_whole)."""
    spec = importlib.util.spec_from_file_location("verify_whole_entry", _HERE / "bin" / "verify-whole.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if spec_dir is not None:
        mod.use_spec_dir(spec_dir)
    return mod


def _fake_control(cid: str) -> dict:
    return {
        "id": cid, "kind": "swap_labels", "reached_lvs_comparison": True, "detected": True,
        "lvs": {"status": "mismatch", "error_count": 1, "error_categories": {"net": 1},
                "evidence": {"errors_naming_them": 1, "named_nets": [cid]}},
    }


def check_dispatcher_publication() -> None:
    """``controls``/``all`` must honour --no-publish and must never let a
    partial ``--only`` campaign replace the canonical full-campaign evidence.
    The expensive stages are stubbed and every evidence directory is redirected
    to a temporary directory, so no repository evidence is read or written."""
    import contextlib  # noqa: PLC0415
    import io  # noqa: PLC0415
    import tempfile  # noqa: PLC0415

    try:
        vw = _load_verify_whole()
    except Exception as exc:  # noqa: BLE001 -- optional deps of the entry point
        print(f"skip   dispatcher publication guards (cannot import verify-whole.py: {exc})")
        return

    def snapshot(d: Path) -> dict:
        return {str(f.relative_to(d)): sha(f) for f in sorted(d.rglob("*")) if f.is_file()} if d.is_dir() else {}

    repo_controls_before = snapshot(VERIFY / "controls")
    repo_verify_before = snapshot(VERIFY)

    def run(argv: list[str], tmp: Path) -> tuple[int, list[str], list[str]]:
        calls: dict[str, list[str]] = {"baseline": [], "controls": []}
        vw.VERIFY_DIR = tmp / "verify"
        vw.CONTROLS_DIR = tmp / "verify" / "controls"
        vw.build_baseline = lambda args, workdir: {
            "pdk_root": "/nonexistent-pdk",
            "drc": {"status": "clean", "violation_count": 0},
            "run": {"lvs": {"status": "match", "error_count": 0}},
            "coverage": {"ports": 1, "ports_clean": 1},
        }
        vw.publish_baseline = lambda b: calls["baseline"].append("published")

        def fake_run_controls(args, b):
            ids = args.only or ["control-a", "control-b"]
            return {"controls": [_fake_control(i) for i in ids], "all_detected": True,
                    "baseline_rerun_after_controls": {"status": "match", "error_count": 0,
                                                      "stable_fields_equal_to_first_baseline": True}}

        vw.run_controls = fake_run_controls
        real_publish = vw.publish_controls

        def recording_publish(summary, pdk_root):
            calls["controls"].append(",".join(r["id"] for r in summary["controls"]))
            real_publish(summary, pdk_root)

        vw.publish_controls = recording_publish
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                rc = vw.main(argv)
        except SystemExit as exc:
            rc = exc.code if isinstance(exc.code, int) else 1
        return rc, calls["baseline"], calls["controls"]

    for cmd in ("controls", "all"):
        with tempfile.TemporaryDirectory(prefix="test-verify-whole-") as t:
            tmp = Path(t)
            rc, base, ctl = run([cmd, "--no-publish", "--only", "swap-analog-ring-bits"], tmp)
            _check(f"{cmd} --no-publish --only: runs (exit 0)", rc == 0, rc)
            _check(f"{cmd} --no-publish --only: publishes nothing", not base and not ctl and not (tmp / "verify").exists(), (base, ctl))
        with tempfile.TemporaryDirectory(prefix="test-verify-whole-") as t:
            tmp = Path(t)
            rc, base, ctl = run([cmd, "--no-publish"], tmp)
            _check(f"{cmd} --no-publish: publishes nothing", rc == 0 and not base and not ctl and not (tmp / "verify").exists(), (rc, base, ctl))
        with tempfile.TemporaryDirectory(prefix="test-verify-whole-") as t:
            tmp = Path(t)
            rc, base, ctl = run([cmd, "--only", "swap-analog-ring-bits"], tmp)
            _check(f"{cmd} --only without --no-publish: refused before any stage runs",
                   rc != 0 and not base and not ctl and not (tmp / "verify").exists(), (rc, base, ctl))
        with tempfile.TemporaryDirectory(prefix="test-verify-whole-") as t:
            tmp = Path(t)
            rc, base, ctl = run([cmd], tmp)
            published = json.loads((tmp / "verify" / "controls" / "controls.json").read_text()) if (tmp / "verify" / "controls" / "controls.json").is_file() else None
            _check(f"{cmd}: full campaign publishes the controls evidence",
                   rc == 0 and ctl == ["control-a,control-b"] and published is not None and len(published["controls"]) == 2
                   and (tmp / "verify" / "controls" / "controls.md").is_file(), (rc, ctl))
            _check(f"{cmd}: baseline published only for `all`", base == (["published"] if cmd == "all" else []), base)
    _check("dispatcher tests left the committed controls evidence untouched", snapshot(VERIFY / "controls") == repo_controls_before)
    _check("dispatcher tests left the committed verify evidence untouched", snapshot(VERIFY) == repo_verify_before)


def check_pdk_root_caller_scratch_split() -> None:
    """A relative ``PDK_ROOT`` must name the caller's install to the PDK query,
    the reference, the file hashes and the extraction, although ``klt extract``
    runs in the scratch directory. klt is a stand-in resolving ``PDK_ROOT``
    against its own directory; a second install sits where the relative root
    would land from there. The netlist stages are stubbed."""
    try:
        vw = _load_verify_whole()
    except Exception as exc:  # noqa: BLE001 -- optional deps of the entry point
        print(f"skip   PDK root caller/scratch split (cannot import verify-whole.py: {exc})")
        return

    with tempfile.TemporaryDirectory(prefix="test-verify-whole-") as t:
        tmp = Path(t).resolve()
        caller, work = tmp / "caller", tmp / "work"
        roots = {"a": caller / "pdks", "b": work / "trng_whole" / "verify" / "pdks"}
        for mark, root in roots.items():
            for rel_path in (vw.LEF_REL, vw.SPICE_REL):
                (root / rel_path).parent.mkdir(parents=True, exist_ok=True)
                (root / rel_path).write_text(f"install {mark}: {rel_path}\n")
            (root / "version").write_text("open_pdks " + mark * 40)

        klt = tmp / "klt"
        klt.write_text(f"""#!{sys.executable}
import json, os, sys
from pathlib import Path
cmd = sys.argv[1]
out = {{}}
if cmd == "version":
    out = {{"version": "0.8.0"}}
elif cmd == "pdk":
    out = {{"version": (Path(os.environ["PDK_ROOT"]) / "version").read_text()}}
elif cmd == "drc":
    out = {{"status": "clean", "violation_count": 0, "coverage": {{"rules_checked": ["licon1.ongrid.1"]}}}}
elif cmd == "extract":
    lef = Path(json.loads(Path(sys.argv[2]).read_text())["abstract_cell_lef"])
    Path("trng_whole.layout.raw.spice").write_text(".subckt trng_whole a\\n.ends\\n")
    out = {{"status": "extracted", "lef_read": lef.read_text()}}
print(json.dumps(out))
""")
        klt.chmod(klt.stat().st_mode | stat.S_IEXEC)

        for name in ("gds", "analog_ref", "verilog", "deff"):
            (tmp / name).write_text(name)
        inp = SimpleNamespace(gds=tmp / "gds", analog_ref=tmp / "analog_ref", verilog=tmp / "verilog",
                              deff=tmp / "deff", ports=["a"], digital_ports=["a"],
                              spec_dir_rel="spec", digital_dir_rel="digital")
        lib_read: list[str] = []
        fake_vn = SimpleNamespace(parse_subckt_pin_orders=lambda text: lib_read.append(text),
                                  parse_gate_level_verilog=None)
        fake_package = SimpleNamespace(verilog_netlist=fake_vn)
        vw.Inputs = lambda: inp
        args = SimpleNamespace(klt=str(klt), allow_tool_drift=True)

        saved_env, saved_cwd = dict(os.environ), os.getcwd()
        try:
            os.environ["PDK_ROOT"] = "pdks"
            os.chdir(caller)
            with mock.patch.dict(sys.modules, {"klayout_tools": fake_package,
                                               "klayout_tools.verilog_netlist": fake_vn}), \
                    mock.patch.multiple(vw.V, build_reference=lambda **kw: ("ref\n", {}),
                                        endpoint_audit=lambda *a: {}, baseline_checks=lambda *a: [],
                                        coverage_matrix=lambda *a: {}), \
                    contextlib.redirect_stderr(io.StringIO()):
                b = vw.build_baseline(args, work)
        finally:
            os.chdir(saved_cwd)
            os.environ.clear()
            os.environ.update(saved_env)

        root, pins = roots["a"], b["pins"]
        _check("a relative PDK_ROOT is resolved against the caller's directory",
               b["pdk_root"] == b["env"]["PDK_ROOT"] == str(root), (b["pdk_root"], b["env"]["PDK_ROOT"]))
        _check("...the PDK query reports the caller's install",
               pins["open_pdks_commit_installed"] == "a" * 40, pins["open_pdks_commit_installed"])
        _check("...the reference reads the caller's cell library",
               lib_read == [(root / vw.SPICE_REL).read_text()], lib_read)
        _check("...the recorded digests are the caller's files",
               (pins["std_cell_lef_sha256"], pins["std_cell_spice_sha256"])
               == (sha(root / vw.LEF_REL), sha(root / vw.SPICE_REL)), pins)
        _check("...and extraction, run in the scratch directory, reads that LEF",
               b["run"]["extract"]["lef_read"] == (root / vw.LEF_REL).read_text(), b["run"]["extract"])


def check_split_label_review() -> None:
    """L15 (warning review) accounts for every warning, split labels included."""
    ext_path = VERIFY / "extract.json.gz"
    if not ext_path.is_file():
        print("skip   split-label review (extract.json.gz absent)")
        return
    ext = json.loads(gzip.decompress(ext_path.read_bytes()))
    rev = V.split_label_review(ext)
    _check("every split-label warning is classified", rev["total"] == len(ext["split_net_labels"]) and not rev["unclassified"], rev["unclassified"])
    rail_labels = {"vddr", "g_vddr_m1", "mnt_g", "s1_vddr_m1", "s2_vddr_m1", "s3_vddr_m1", "s4_vddr_m1"}
    _check("all seven ring rail labels map one-to-one to the four ports", set(rev["rails"]) == rail_labels, rev["rails"])
    review = V.warning_review(ext)
    _check("L15 marks the committed warning set reviewed", review["status"] == "reviewed" and "all classified" in review["detail"])
    cov = json.loads((VERIFY / "coverage.json").read_text())
    _check("published L15 reproduces from the extraction", next(row for row in cov["limitations"] if row["id"] == "L15") == review)
    bad = dict(ext)
    bad["split_net_labels"] = [*ext["split_net_labels"], {"label": "vss", "nets": [1, 2], "count": 2}]
    bad["warnings"] = [*ext["warnings"], "label 'vss' is drawn on 2 separate nets (net_id 1, 2) -- x"]
    _check("a split vss with no matching ports is unreviewed", V.warning_review(bad)["status"] == "UNREVIEWED")
    bad = {**ext, "warnings": [*ext["warnings"], "label 'zz' is drawn on 2 separate nets (net_id 1, 2) -- x"]}
    _check("an unaccounted split-label warning is unreviewed", V.warning_review(bad)["status"] == "UNREVIEWED")

    # Keep the 123 declarations and split count intact. Change the ID in both
    # representations, so only looking up the physical net can catch the error.
    rail4 = next(n["net_id"] for n in ext["nets"] if "vddr4" in n["name"].split("|"))
    internal = next(n["net_id"] for n in ext["nets"] if not n["pin"] and "clkb" in n["name"].split("|"))
    for label in sorted(rail_labels):
        bad = dict(ext)
        bad["split_net_labels"] = [
            {**entry, "nets": [internal if i == rail4 else i for i in entry["nets"]]}
            if entry["label"] == label else entry for entry in ext["split_net_labels"]
        ]
        bad["warnings"] = [
            w.replace(str(rail4), str(internal)) if w.startswith(f"label '{label}' ") else w
            for w in ext["warnings"]
        ]
        _check(f"{label} on an internal net blocks L15 review", V.warning_review(bad)["status"] == "UNREVIEWED")

    _check("disagreement on just a warning net ID blocks L15 review",
           V.warning_review({**ext, "warnings": bad["warnings"]})["status"] == "UNREVIEWED")
    rail = next(n for n in ext["nets"] if n["net_id"] == rail4)
    for reason, changes in (
        ("internal net carrying a port label", {"pin": False}),
        ("two nets for the same port", {"name": rail["name"].replace("vddr4", "vddr3")}),
        ("one net joined to two ports", {"name": rail["name"] + "|vss"}),
    ):
        nets = [{**n, **changes} if n["net_id"] == rail4 else n for n in ext["nets"]]
        _check(f"{reason} blocks L15 review", V.warning_review({**ext, "nets": nets})["status"] == "UNREVIEWED")


def check_layout_netlist_drift() -> None:
    """``check`` names a committed layout netlist that is not the one the
    recorded LVS run read. The klt stages are stubbed to reproduce the
    committed evidence, so the netlist file is the only difference."""
    import contextlib  # noqa: PLC0415
    import io  # noqa: PLC0415
    import shutil  # noqa: PLC0415
    import tempfile  # noqa: PLC0415
    import types  # noqa: PLC0415

    vw = _load_verify_whole(VERIFY.parent)
    committed = json.loads((VERIFY / "verify.json").read_text())
    with tempfile.TemporaryDirectory(prefix="test-verify-whole-") as t:
        tmp = Path(t)
        for name in ("verify.json", "coverage.json", "lvs.ref.spice", "trng_whole.layout.spice"):
            shutil.copyfile(VERIFY / name, tmp / name)
        vw.VERIFY_DIR = tmp
        vw.audit_check = lambda klt, env: []
        vw.estimates_check = lambda: []
        vw.build_baseline = lambda args, workdir: {
            "coverage": json.loads((tmp / "coverage.json").read_text()),
            "ref_text": (tmp / "lvs.ref.spice").read_text(),
        }
        real_report = vw.V.verify_report
        vw.V.verify_report = lambda b: committed
        args = types.SimpleNamespace(klt="klt", audit_only=False, estimates_only=False)

        def run() -> tuple[int, str]:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = vw.check(args)
            return rc, out.getvalue()

        try:
            clean = run()
            with (tmp / "trng_whole.layout.spice").open("a") as netlist:
                netlist.write("* swapped\n")
            swapped = run()
        finally:
            vw.V.verify_report = real_report  # the library module is shared
        rc, text = clean
        _check("check accepts the committed layout netlist", rc == 0, text)
        rc, text = swapped
        _check("check reports a swapped layout netlist as drift",
               rc == 1 and "trng_whole.layout.spice" in text, text)


def check_area_record_control_ids() -> None:
    """The area record requires exactly the controls this script defines."""
    vw = _load_verify_whole(VERIFY.parent)
    ids = [spec["id"] for spec in vw.control_specs(vw.Inputs())]
    _check("area_record_lib.CONTROL_IDS matches verify-whole.py control_specs",
           ids == list(area_record_lib.CONTROL_IDS), ids)


def main() -> int:
    check_flatten()
    check_parse_subckts_folds_continuations()
    check_canonicalise()
    check_substrate_strip_serialization()
    check_endpoints()
    check_build_reference()
    check_verdict_functions_live_in_the_library()
    check_endpoint_audit()
    check_coverage_matrix()
    check_baseline_checks()
    check_fault_control_helpers()
    check_report_text_helpers()
    for variant, spec_dir in VARIANTS:
        if not (spec_dir / "verify" / "verify.json").is_file():
            _check(f"{variant}: committed verification present", False, spec_dir / "verify")
            continue
        with _use_variant(variant, spec_dir):
            check_committed_evidence()
            check_committed_verdict_reproduces()
            check_committed_controls()
            check_area_record_control_ids()
            check_layout_netlist_drift()
            check_committed_control_replays()
            check_committed_coverage_audit()
            check_committed_physical_estimates()
    check_coverage_audit_logic()
    check_physical_estimates_library_seam()
    check_physical_estimate_logic()
    check_physical_estimate_geometry()
    check_dispatcher_publication()
    check_pdk_root_caller_scratch_split()
    check_split_label_review()
    return _checker.summary("layout/test_verify_whole.py")


if __name__ == "__main__":
    raise SystemExit(main())
