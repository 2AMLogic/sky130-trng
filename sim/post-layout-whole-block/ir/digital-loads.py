#!/usr/bin/env python3
"""Per-instance digital supply loads for the whole-block static IR (#308).

Decides whether the routed logic supports defensible instance loads and, when
it does, derives them at every routed instance's own location:

* **Placement.** Every ``sky130_fd_sc_hd__*`` instance of the routed digital
  netlist (``layout/trng_digital/trng_digital.routed.v``) is matched BY NAME
  against the placed ``COMPONENTS`` of ``layout/trng_digital/trng_digital.def``
  (cell type checked); fill and tap cells carry no logic load and are reported
  as omitted; one unmatched instance or type mismatch refuses the file. The
  macro-local DEF position (``UNITS DISTANCE MICRONS 1000``) is mapped into
  whole-block coordinates with the composition recipe of
  ``layout/trng_whole/floorplan.json`` (``mirror_x``: ``(x, y) -> (origin.x -
  x, origin.y + y)``). That formula is verified twice before any load is
  written: against ``interface.json``'s audited ``digital_port_composed_um``
  for ``clk``, ``rst_n``, ``VPWR`` and ``VGND`` (each read back from the DEF
  ``PINS``), and, when Python can import ``klayout.db``, against
  the ``trng_whole.gds`` instance transform itself (KLayout).
* **Supply mapping, once.** ``interface.json`` ``supply_aliases`` maps the
  digital macro's ``VPWR`` / ``VGND`` to the physical nets ``vdd`` / ``vss``
  (labels on the same conductors). The loads are written already mapped; the
  consumer (``run-ir.py``) refuses a digital row naming ``VPWR`` or ``VGND``.
* **Leakage (static).** Liberty ``cell_leakage_power`` of each instance's cell
  at the point's MAPPED view (``pvt_deck_map.deck_row``: ff/125C/1.98V ->
  ``ff_100C_1v95``) divided by the view's own Vdd: a per-instance DC current,
  state-independent, at the view's (T, V). The cooler, lower-voltage view is
  expected to underestimate leakage. The offsets and deck-pair sensitivity
  indicate the direction of the PVT bias. The cell scalar cannot establish
  a minimum current in the W1 reset state.
* **Switching (time-averaged).** ``digital-switching.py``'s Liberty pin-energy
  pricing of the Icarus Verilog activity over one quiet-bus Ts = 20 us period,
  attributed per instance (pin charging and output arcs to the driver, input
  internal energy to each receiver) and divided by the period and the view's
  Vdd. In the W1 window the clock is stopped, so leakage alone is the
  consistent W1 digital load; the switching term is offered as a labelled
  time-average for a superposition bound. Pin charging of a net no routed
  instance drives (``clk``, ``raw_valid`` from the analog side) is reported
  unattributed and never placed.

Level: ESTIMATE (Liberty at the mapped view x gate-level activity x DEF
placement). Not a measurement, not transistor level, never in a measured sum.

Usage: digital-loads.py [--point PROC:T_C:V] [--libs-ref DIR] [--out FILE] [--check FILE]
                        [--require-gds-check] [--format json|text]
"""
from __future__ import annotations

import argparse
import collections
import importlib.util
import json
import math
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "layout" / "bin"))
sys.path.insert(0, str(REPO / "sim/bin"))
sys.path.insert(0, str(REPO / "sim/post-layout-whole-block"))
import pvt_deck_map as pvt
from _hashing import sha256_file, sha256_text
from pvt_deck_map import DeckMapError
from replay_equal import replay_equal

DEF = REPO / "layout" / "trng_digital" / "trng_digital.def"
ROUTED_V = REPO / "layout" / "trng_digital" / "trng_digital.routed.v"
SWITCHING_JSON = Path(__file__).resolve().parent / "digital-switching.json"
GDS = REPO / "layout" / "trng_whole" / "trng_whole.gds"
IFACE = REPO / "layout" / "trng_whole" / "interface.json"
FLOORPLAN = REPO / "layout/trng_whole/floorplan.json"
DEFAULT_LIBS = Path.home() / ".ciel/sky130A/libs.ref"
DEFAULT_POINT = ("ff", 125.0, 1.98)
# The DEF signal pins whose composed centre interface.json audited against the
# DEF/GDS geometry (compose-whole.py); the transform must reproduce each, and
# the two supply taps floorplan.json records on the met5 stripes.
CHECK_SIGNAL_PINS = ("clk", "rst_n")
PHYSICAL_CELLS = ("sky130_fd_sc_hd__fill_", "sky130_fd_sc_hd__decap_", "sky130_fd_sc_hd__tapvpwrvgnd")
SUPPLY, GROUND = "vdd", "vss"
MODES = ("leakage", "leakage+switching")
LEVEL = ("ESTIMATE: per-instance Liberty cell_leakage_power (static, state-independent) and Liberty pin "
         "energy x Icarus gate-level activity at the mapped view, placed at the DEF instance locations; "
         "not a measurement, not transistor level")


def _load(name: str, path: Path | None = None):
    spec = importlib.util.spec_from_file_location(name, path or Path(__file__).with_name(f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------- DEF parsing
def parse_def(text: str) -> dict:
    """Components, die bounds, units and design name of a DEF 5.8 file.

    Each component line ``- NAME CELL + SOURCE ... + FIXED|PLACED ( X Y ) ORIENT ;``
    becomes ``components[NAME] = {cell, x_um, y_um, orientation, status}`` in
    micrometres; a component without a placement is refused (it could not be
    loaded anywhere)."""
    units = re.search(r"^UNITS DISTANCE MICRONS (\d+) ;", text, re.M)
    design = re.search(r"^DESIGN (\S+) ;", text, re.M)
    die = re.search(r"^DIEAREA \( (-?\d+) (-?\d+) \) \( (-?\d+) (-?\d+) \) ;", text, re.M)
    block = re.search(r"^COMPONENTS (\d+) ;\n(.*?)^END COMPONENTS", text, re.M | re.S)
    if not (units and design and die and block):
        raise ValueError("not a DEF with UNITS, DESIGN, DIEAREA and COMPONENTS")
    declared = int(block[1])
    components = {}
    for line in block[2].splitlines():
        line = line.strip()
        if not line.startswith("-"):
            continue
        toks = line.rstrip(";").split()
        name, cell = toks[1], toks[2]
        status = next((t for t in toks if t in ("FIXED", "PLACED", "COVER", "UNPLACED")), None)
        k = toks.index(status)
        nums = re.findall(r"-?\d+", " ".join(toks[k + 1:]))
        if status == "UNPLACED" or len(nums) < 2:
            raise ValueError(f"{name}: component without a placement ({status})")
        orient = toks[-1] if toks[-1] != ";" else None
        components[name] = {"cell": cell, "x_um": int(nums[0]) / int(units[1]),
                            "y_um": int(nums[1]) / int(units[1]), "orientation": orient, "status": status}
    if len(components) != declared:
        raise ValueError(f"COMPONENTS declares {declared} components, parsed {len(components)}")
    return {"design": design[1], "units_per_um": int(units[1]), "declared_components": declared,
            "die_um": [int(coord) / int(units[1]) for coord in die.groups()], "components": components}


def parse_def_pins(text: str) -> dict:
    """``pins[NAME] = {"x_um", "y_um", "use"}`` of the DEF ``PINS`` block."""
    block = re.search(r"^PINS (\d+) ;\n(.*?)^END PINS", text, re.M | re.S)
    if not block:
        raise ValueError("not a DEF with a PINS block")
    units = int(re.search(r"^UNITS DISTANCE MICRONS (\d+) ;", text, re.M)[1])
    pins = {}
    for entry in re.split(r"\n\s*-\s+", "\n" + block[2].strip())[1:]:
        toks = entry.rstrip(";").split()
        use = toks[toks.index("USE") + 1] if "USE" in toks else None
        status = next((t for t in toks if t in ("FIXED", "PLACED", "COVER")), None)
        k = toks.index(status)
        nums = re.findall(r"-?\d+", " ".join(toks[k + 1:]))
        pins[toks[0]] = {"x_um": int(nums[0]) / units, "y_um": int(nums[1]) / units, "use": use}
    if len(pins) != int(block[1]):
        raise ValueError(f"PINS declares {block[1]} pins, parsed {len(pins)}")
    return pins


# ------------------------------------------------------------------- placement map
def composition(floorplan: dict, macro: str = "digital") -> dict:
    """The macro's placement recipe: orientation and origin, as composed."""
    m = floorplan["macros"][macro]
    if m["orientation"] not in ("mirror_x", "none"):
        raise ValueError(f"unsupported composition orientation {m['orientation']!r}")
    return {"cell_name": m["cell_name"], "orientation": m["orientation"],
            "origin_um": dict(m["origin_um"]), "def": m["def"], "gds": m["gds"]}


def to_whole(x: float, y: float, comp: dict) -> tuple[float, float]:
    """Macro-local (x, y) in um -> composed whole-block (x, y) in um."""
    ox, oy = comp["origin_um"]["x"], comp["origin_um"]["y"]
    return (ox - x, oy + y) if comp["orientation"] == "mirror_x" else (ox + x, oy + y)


def placement_inputs() -> tuple[str, dict, dict]:
    def_text = DEF.read_text()
    floorplan = json.loads(FLOORPLAN.read_text())
    comp = composition(floorplan)
    if (FLOORPLAN.parent / comp["def"]).resolve() != DEF.resolve():
        raise ValueError(f"floorplan.json composes {comp['def']}, expected {DEF.name}")
    return def_text, floorplan, comp


def composed_position(x: float, y: float, comp: dict) -> tuple[float, float]:
    """Whole-block coordinates at the load file's 0.001 µm resolution."""
    x, y = to_whole(x, y, comp)
    return round(x, 3), round(y, 3)


def composed_bbox(def_doc: dict, comp: dict) -> dict:
    x0, y0, x1, y1 = def_doc["die_um"]
    x0, y0 = composed_position(x0, y0, comp)
    x1, y1 = composed_position(x1, y1, comp)
    return {"x0": min(x0, x1), "x1": max(x0, x1), "y0": min(y0, y1), "y1": max(y0, y1)}


def klt_python() -> Path | None:
    """Prefer the klt environment, including relocatable shell launchers."""
    launcher = shutil.which("klt")
    candidates = []
    if launcher:
        script = Path(launcher).resolve()
        candidates.append(script.with_name("python"))
        with script.open("rb") as stream:
            first = stream.readline(4096)
        if first.startswith(b"#!"):
            interpreter = Path(first[2:].decode(errors="replace").strip())
            if interpreter.is_absolute() and re.fullmatch(r"python[\d.]*", interpreter.name):
                candidates.append(interpreter)
    candidates.append(Path(sys.executable))
    for python in dict.fromkeys(candidates):
        if not python.is_file() or not os.access(python, os.X_OK):
            continue
        probe = subprocess.run([str(python), "-c", "import klayout.db"], capture_output=True)
        if probe.returncode == 0:
            return python
    return None


GDS_PROBE = """import json, sys
import klayout.db as db
ly = db.Layout(); ly.read(sys.argv[1]); top = ly.top_cell()
macro = sys.argv[2]
hits = [i for i in top.each_inst() if i.cell.name == macro or i.cell.name.endswith("__" + macro)]
if len(hits) != 1:
    raise SystemExit(f"expected exactly one {macro} instance under {top.name}, found {len(hits)}")
t = hits[0].trans
def compose(x, y):
    p = (t * db.DPoint(x, y).to_itype(ly.dbu)).to_dtype(ly.dbu)
    return [p.x, p.y]
print(json.dumps({"top": top.name, "cell": hits[0].cell.name, "disp_um": [t.disp.x * ly.dbu, t.disp.y * ly.dbu],
                  "mirror": t.is_mirror(), "rot": t.angle, "dbu_um": ly.dbu,
                  "points": [compose(*p) for p in json.loads(sys.argv[3])]}))
"""


def gds_transform(gds: Path, macro: str, points: list[tuple[float, float]]) -> dict:
    """Compose ``points`` through the macro's actual GDS instance transform
    with KLayout's Python bindings."""
    python = klt_python()
    if python is None:
        raise RuntimeError("no Python with klayout.db found: cannot read the GDS instance transform")
    out = subprocess.run([str(python), "-c", GDS_PROBE, str(gds), macro, json.dumps(points)],
                         capture_output=True, text=True)
    if out.returncode != 0:
        raise RuntimeError(f"GDS transform probe failed: {out.stderr.strip()[-300:]}")
    return json.loads(out.stdout)


def verify_placement(comp: dict, def_pins: dict, iface: dict, floorplan: dict, gds: Path) -> dict:
    """Check the composition formula against interface.json and the GDS.

    The signal pins ``clk`` / ``rst_n`` are DEF ``PINS`` whose centre
    interface.json audited; ``VPWR`` / ``VGND`` are taps on the DEF's met5
    stripes recorded in floorplan.json's ``digital_supply_ports`` (their DEF
    PIN centre sits mid-stripe, not at the tap). Each must compose to
    interface.json's ``digital_port_composed_um``. Returns the evidence;
    raises when either check disagrees by more than the GDS grid (0.001 um):
    a transform error would place every load in the wrong spot with no other
    symptom."""
    rows, local = [], []
    wanted = {n["digital_pin"]: n["digital_port_composed_um"] for n in iface["whole_block_nets"] if n.get("digital_pin")}
    sources = [(pin, def_pins[pin]["x_um"], def_pins[pin]["y_um"], "DEF PINS") for pin in CHECK_SIGNAL_PINS]
    sources += [(pin, p["x_um"], p["y_um"], "floorplan.json digital_supply_ports (met5 stripe tap)")
                for pin, p in floorplan["digital_supply_ports"].items()]
    for pin, xl, yl, origin in sources:
        want = wanted[pin]
        x, y = to_whole(xl, yl, comp)
        local.append((xl, yl))
        rows.append({"pin": pin, "local_um": [xl, yl], "local_source": origin, "composed_um": [x, y],
                     "interface_um": [want["x"], want["y"]],
                     "difference_um": round(math.hypot(x - want["x"], y - want["y"]), 6)})
    worst = max(r["difference_um"] for r in rows)
    if worst > 0.0011:
        raise ValueError(f"composition formula misses interface.json's audited digital ports by {worst:.4f} um")
    gds_check = {"status": "not run"}
    probe = None
    try:
        probe = gds_transform(gds, comp["cell_name"], local + [(0.0, 0.0)])
    except RuntimeError as exc:
        gds_check = {"status": "skipped", "reason": str(exc)}
    if probe:
        diffs = [math.hypot(a[0] - b[0], a[1] - b[1])
                 for a, b in zip(probe["points"], [to_whole(*p, comp) for p in local + [(0.0, 0.0)]])]
        gds_check = {"status": "verified", "top_cell": probe["top"], "instance_cell": probe["cell"],
                     "instance_disp_um": probe["disp_um"], "mirror": probe["mirror"], "rot": probe["rot"],
                     "dbu_um": probe["dbu_um"], "max_difference_um": round(max(diffs), 6)}
        if max(diffs) > 0.0011:
            raise ValueError(f"composition formula differs from the GDS instance transform by {max(diffs):.4f} um")
    return {"ports": rows, "max_interface_difference_um": worst, "gds": gds_check}


# ----------------------------------------------------------------- instance matching
def match_instances(components: dict, instances: list, physical: tuple[str, ...] = PHYSICAL_CELLS) -> dict:
    """Name-match routed-netlist instances to DEF components.

    Returns the matched ``{name: component}`` and a report: omitted physical
    cells (fill/decap/tap), unmatched netlist instances and placed logic
    components the netlist does not contain. Any of the last two, or a cell
    type mismatch, refuses: a load the placement cannot name is not placed
    silently, and a placed cell the netlist lacks would be un-loaded."""
    matched, mismatched = {}, []
    for cell, name, _ in instances:
        comp = components.get(name)
        if comp is None:
            continue
        if comp["cell"] != cell:
            mismatched.append(name)
        matched[name] = comp
    unmatched = [name for _, name, _ in instances if name not in matched]
    omitted = collections.Counter(c["cell"] for c in components.values() if c["cell"].startswith(physical))
    stray = sorted(n for n, c in components.items()
                   if n not in matched and not c["cell"].startswith(physical))
    report = {"routed_netlist_instances": len(instances), "def_components": len(components),
              "matched": len(matched), "type_mismatch": sorted(mismatched), "unmatched_netlist": sorted(unmatched),
              "omitted_physical_cells": dict(sorted(omitted.items())), "placed_logic_not_in_netlist": stray}
    if mismatched or unmatched or stray:
        raise ValueError(f"routed netlist and DEF placement disagree: {report}")
    return matched, report


def supply_mapping(iface: dict) -> dict:
    """``interface.json`` ``supply_aliases`` restricted to the two physical
    nets the whole-block grid solves; any other alias target is refused."""
    aliases = iface["supply_aliases"]
    mapping = {k: aliases[k] for k in ("VPWR", "VGND")}
    if mapping != {"VPWR": SUPPLY, "VGND": GROUND}:
        raise ValueError(f"interface.json supply_aliases do not map VPWR/VGND to {SUPPLY}/{GROUND}: {mapping}")
    return {"VPWR": SUPPLY, "VGND": GROUND, "source": "layout/trng_whole/interface.json supply_aliases",
            "applied": "once, here; the load rows name vdd / vss and run-ir.py refuses VPWR / VGND"}


# ----------------------------------------------------------------------- load rows
def _current(value, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise ValueError(f"{what}: {value!r} is not a finite non-negative current")
    return float(value)


def load_rows(doc: dict, mode: str, bbox: dict | None = None) -> list[dict]:
    """``current_model.instances`` rows of the digital loads in ``mode``.

    Each row: the instance's whole-block position, one non-negative current,
    ``supply_net`` vdd and ``ground_net`` vss. A row naming a net the mapping
    did not resolve, a non-finite or negative current, or a position outside
    the digital macro's composed bbox is refused rather than dropped."""
    if mode not in MODES:
        raise ValueError(f"unknown digital load mode {mode!r}; expected one of {MODES}")
    rows = []
    for inst in doc["loads"]:
        # Each component is validated on its own: a boolean or NaN switching
        # term would otherwise hide inside the sum.
        leakage = _current(inst["leakage_a"], f"{inst['name']} leakage")
        switching = _current(inst["switching_a"], f"{inst['name']} switching")
        current = leakage if mode == "leakage" else leakage + switching
        row = {"name": inst["name"], "x_um": _current_free(inst["x_um"], "x_um"), "y_um": _current_free(inst["y_um"], "y_um"),
               "current_a": _current(current, f"{inst['name']} current"),
               "supply_net": inst["supply_net"], "ground_net": inst["ground_net"]}
        if row["supply_net"] != SUPPLY or row["ground_net"] != GROUND:
            raise ValueError(f"{inst['name']}: supply nets {row['supply_net']!r}/{row['ground_net']!r} are not mapped to "
                             f"{SUPPLY}/{GROUND} (VPWR/VGND map once in digital-loads.py)")
        if bbox and not (bbox["x0"] <= row["x_um"] <= bbox["x1"] and bbox["y0"] <= row["y_um"] <= bbox["y1"]):
            raise ValueError(f"{inst['name']}: position ({row['x_um']}, {row['y_um']}) is outside the digital macro")
        rows.append(row)
    if not rows:
        raise ValueError("no digital load rows")
    return rows


def _current_free(value, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{what}: {value!r} is not a finite coordinate")
    return float(value)


def digital_total(doc: dict, mode: str) -> float:
    return sum(r["current_a"] for r in load_rows(doc, mode))


def validated_load_rows(doc: dict, mode: str) -> list[dict]:
    """Bind the load inventory, placement and current totals to the routed design."""
    def_text, _, comp = placement_inputs()
    def_doc = parse_def(def_text)
    instances, _ = _load("digital-switching").parse_netlist(ROUTED_V.read_text())
    matched, report = match_instances(def_doc["components"], instances)
    bbox = composed_bbox(def_doc, comp)
    rows = load_rows(doc, mode, bbox)
    if doc["placement"]["bbox_whole_um"] != bbox:
        raise ValueError("digital load bounding box differs from the composed DEF die area")
    loads = doc["loads"]
    cells = {r["name"]: r["cell"] for r in loads}
    if len(cells) != len(loads):
        raise ValueError("duplicate digital load instance")
    if cells != {name: component["cell"] for name, component in matched.items()}:
        raise ValueError("digital load names or cell types differ from the routed instances")
    if doc["instances"] != report:
        raise ValueError("digital instance inventory differs from the routed netlist and DEF")
    for row in loads:
        component = matched[row["name"]]
        expected = composed_position(component["x_um"], component["y_um"], comp)
        if (row["x_um"], row["y_um"]) != expected:
            raise ValueError(f"{row['name']}: whole-block position differs from composed DEF position {expected}")
        local = row["x_local_um"], row["y_local_um"], row["orientation"]
        if local != (component["x_um"], component["y_um"], component["orientation"]):
            raise ValueError(f"{row['name']}: local placement differs from DEF")
    leakage = math.fsum(r["leakage_a"] for r in loads)
    switching = math.fsum(r["switching_a"] for r in loads)
    if not replay_equal(doc["totals_a"], {"leakage": leakage, "switching": switching,
                                          "leakage+switching": leakage + switching}):
        raise ValueError("digital current totals differ from the load rows")
    check_view_evidence(doc)
    return rows


def check_view_evidence(doc: dict) -> None:
    """Bind the row totals to the leakage and switching evidence of the view the
    file claims: matching point and view headers alone do not make another
    view's currents this view's load."""
    view, totals = doc["view"], doc["totals_a"]
    corner = view["liberty_corner"]
    leak = doc["leakage"]["views"].get(corner)
    if not leak or any(leak[k] != view[v] for k, v in
                       (("liberty", "liberty_deck"), ("liberty_sha256", "liberty_sha256"), ("vdd_v", "vdd_v"))):
        raise ValueError(f"digital loads carry no leakage evidence for their view {corner!r}")
    if not replay_equal(totals["leakage"], leak["leakage_nw"] * 1e-9 / leak["vdd_v"]):
        raise ValueError(f"digital leakage rows do not sum to the {corner} leakage evidence")
    selected = doc["switching"]["selected_view"]
    if selected["liberty_corner"] != corner:
        raise ValueError(f"digital switching rows were priced at {selected['liberty_corner']!r}, not the view {corner!r}")
    priced = (selected["attributed_total_a"] + selected["unattributed_external_driver_a"]
              - selected["held_at_zero_total_a"])
    if (not replay_equal(totals["switching"], selected["attributed_total_a"])
            or not replay_equal(selected["power_uw"] * 1e-6 / view["vdd_v"], priced)):
        raise ValueError(f"digital switching rows do not sum to the {corner} switching evidence")
    committed = json.loads(SWITCHING_JSON.read_text())
    if (doc["switching"]["testbench_sha256"] == committed["testbench_sha256"]
            and not replay_equal(selected["power_uw"], committed["views"][corner]["power_uw"])):
        raise ValueError(f"digital switching power differs from {SWITCHING_JSON.name} at {corner}")


# ------------------------------------------------------------------------- assembly
def leakage_views(libs_ref: Path, counts: collections.Counter, leak_module) -> dict:
    views = {}
    for deck, pin in pvt.DECK_SHA256.items():
        path = libs_ref / pvt.LIB_SUBDIR / deck
        digest = sha256_file(path)
        if digest != pin:
            raise ValueError(f"{deck}: expected {pin}, found {digest}")
        _, temp, voltage = pvt.deck_corner(deck)
        leak, _ = leak_module.parse_cell_leakage_nw(path)
        total, missing = leak_module.total_leakage_nw(counts, leak)
        if missing:
            raise SystemExit(f"{deck}: no Liberty leakage entry for {missing}")
        views[path.stem.split("__")[1]] = {"liberty": deck, "liberty_sha256": digest, "temperature_c": temp,
                                           "vdd_v": voltage, "leakage_nw": total, "current_a": total * 1e-9 / voltage}
    return views


def sensitivity(views: dict, corner: str, d_t: float) -> dict:
    """Direction evidence for a view cooler than its point: the same-process
    temperature pair at the view's voltage, as a per-kelvin factor."""
    proc, temp, vdd = pvt.deck_corner(f"sky130_fd_sc_hd__{corner}.lib")
    same_v = [v for v in views.values() if v["liberty"].split("__")[1].startswith(proc + "_")
              and v["vdd_v"] == vdd and v["temperature_c"] != temp]
    if d_t >= 0 or len(same_v) != 1:
        return None
    cold = same_v[0]
    span = temp - cold["temperature_c"]
    ratio = views[corner]["leakage_nw"] / cold["leakage_nw"]
    per_k = ratio ** (1.0 / span)
    return {"pair": [cold["liberty"], views[corner]["liberty"]], "span_k": span, "ratio": ratio,
            "factor_per_k": per_k, "extrapolated_factor_over_dT": per_k ** (-d_t),
            "extrapolated_current_a": views[corner]["current_a"] * per_k ** (-d_t),
            "level": "one-axis ln-linear extrapolation of the deck pair: direction evidence, not a corrected value"}


def leakage_correspondence(point: tuple[str, float, float], row: dict) -> str:
    process, temp, voltage = pvt.deck_corner(row["liberty_deck"])
    _, case_temp, case_voltage = point
    dt, dv = row["dT_K"], row["dV_V"]
    temp_offset = f"{abs(dt):g} K {'cooler' if dt < 0 else 'warmer'}" if dt else "at the same temperature"
    voltage_offset = f"{abs(dv):g} V {'lower' if dv < 0 else 'higher'}" if dv else "at the same voltage"
    if dt >= 0 and dv >= 0 and (dt or dv):
        direction = ", so the view is expected to overestimate leakage at the analog case"
    elif dt <= 0 and dv <= 0 and (dt or dv):
        direction = ", so the view is expected to underestimate leakage at the analog case"
    elif dt or dv:
        direction = ", with opposing temperature and voltage offsets that leave the leakage direction undetermined"
    else:
        direction = ", with both axes matching the analog case"
    return (f"cell_leakage_power at the view's own {temp:g} C / {voltage:g} V, "
            f"a static current at the analog case's {process} corner; the view is {temp_offset} and "
            f"{voltage_offset} {'than' if dt and dv else 'relative to'} {case_temp:g} C / {case_voltage:g} V"
            f"{direction} (power_direction {row['power_direction']!r} in pvt_deck_map.py). "
            "The state-independent cell values give no guaranteed minimum for reset-held W1. No interpolation is applied")


def load_correspondence(point: tuple[str, float, float], row: dict, window_ns) -> dict[str, str]:
    _, _, voltage = pvt.deck_corner(row["liberty_deck"])
    pricing = f"{voltage:g} V"
    if voltage != point[2]:
        pricing += f" (not the case's {point[2]:g} V)"
    return {
        "leakage": leakage_correspondence(point, row),
        "switching": (f"Liberty pin energies priced at the view's {pricing} over the quiet-bus Ts = 20 us period "
                      f"({window_ns[0]}-{window_ns[1]} ns), time-averaged; the W1 analog window has the clock "
                      "stopped, so only leakage is the consistent W1 digital load and the switching term is a "
                      "labelled superposition bound, never an operating point"),
    }


def build(point: tuple[str, float, float], libs_ref: Path, gds: Path = GDS, raw_bit: int = 0) -> dict:
    switching_mod = _load("digital-switching")
    leak_mod = _load("liberty_leakage", REPO / "sim/digital-synthesis/harness/liberty_leakage.py")
    row = pvt.deck_row(*point)
    view = row["liberty_corner"]
    def_text, floorplan, comp = placement_inputs()
    def_doc = parse_def(def_text)
    pins = parse_def_pins(def_text)
    iface = json.loads(IFACE.read_text())
    placement = verify_placement(comp, pins, iface, floorplan, gds)
    v_text = ROUTED_V.read_text()
    instances, aliases = switching_mod.parse_netlist(v_text)
    matched, report = match_instances(def_doc["components"], instances)
    counts = collections.Counter(cell for cell, _, _ in instances)
    views = leakage_views(libs_ref, counts, leak_mod)
    if view not in views:
        raise DeckMapError(f"{point}: no Liberty view {view!r}")
    activity = switching_mod.run_activity(ROUTED_V, libs_ref, raw_bit, switching_mod.DEFAULT_WINDOW_NS)
    lib = switching_mod.parse_liberty((libs_ref / pvt.LIB_SUBDIR / row["liberty_deck"]).read_text())
    est = switching_mod.estimate(instances, aliases, activity, lib, views[view]["vdd_v"], per_instance=True)
    by_inst = est["by_instance_pj"]
    period_ns = switching_mod.PERIOD_NS
    v_view = views[view]["vdd_v"]
    cell_leak = leak_mod.parse_cell_leakage_nw(libs_ref / pvt.LIB_SUBDIR / row["liberty_deck"])[0]
    loads = []
    clamped = []
    for cell, name, _ in instances:
        comp_i = matched[name]
        x, y = composed_position(comp_i["x_um"], comp_i["y_um"], comp)
        pj = by_inst.get(name, {})
        # A Liberty arc may price below zero (charge recovered); a static
        # load cannot source current, so a negative instance is held at 0.
        raw = sum(pj.values()) / period_ns * 1e-3 / v_view
        if raw < 0:
            clamped.append({"name": name, "current_a": raw})
        loads.append({"name": name, "cell": cell, "x_um": x, "y_um": y,
                      "x_local_um": comp_i["x_um"], "y_local_um": comp_i["y_um"], "orientation": comp_i["orientation"],
                      "supply_net": SUPPLY, "ground_net": GROUND,
                      "leakage_a": cell_leak[cell] * 1e-9 / v_view, "switching_a": max(0.0, raw)})
    loads.sort(key=lambda r: r["name"])
    clamped_total = -sum(c["current_a"] for c in clamped)
    bbox = composed_bbox(def_doc, comp)
    x_sign = "-" if comp["orientation"] == "mirror_x" else "+"
    iverilog = subprocess.run(["iverilog", "-V"], capture_output=True, text=True, check=True).stdout.splitlines()[0]
    verilog = libs_ref / "sky130_fd_sc_hd/verilog"
    leakage_total = sum(r["leakage_a"] for r in loads)
    switching_total = sum(r["switching_a"] for r in loads)
    unattributed_a = sum(est["external_driver_pj"].values()) / period_ns * 1e-3 / v_view
    if not replay_equal(leakage_total, views[view]["current_a"]):
        raise ValueError("per-instance leakage does not sum to the view total")
    if not replay_equal(switching_total + unattributed_a - clamped_total, est["power_uw"] * 1e-6 / v_view):
        raise ValueError("per-instance switching does not sum to the view total")
    return {
        "level": LEVEL,
        "point": pvt.format_point(*point), "process": point[0], "temperature_c": point[1],
        "supply_v": point[2],
        "view": {"liberty_corner": view, "liberty_deck": row["liberty_deck"], "liberty_sha256": row["liberty_sha256"],
                 "temperature_c": views[view]["temperature_c"], "vdd_v": views[view]["vdd_v"],
                 "dT_K": row["dT_K"], "dV_V": row["dV_V"], "power_direction": row["power_direction"], "note": row["note"]},
        "correspondence": load_correspondence(point, row, switching_mod.DEFAULT_WINDOW_NS) | {
            "temperature_sensitivity": sensitivity(views, view, row["dT_K"])},
        "sources": {"def": {"path": str(DEF.relative_to(REPO)), "sha256": sha256_file(DEF)},
                    "routed_netlist": {"path": str(ROUTED_V.relative_to(REPO)), "sha256": sha256_file(ROUTED_V)},
                    "interface": {"path": str(IFACE.relative_to(REPO)), "sha256": sha256_file(IFACE)},
                    "floorplan": {"path": str(FLOORPLAN.relative_to(REPO)), "sha256": sha256_file(FLOORPLAN)},
                    "gds": {"path": str(gds.relative_to(REPO)), "sha256": sha256_file(gds)}},
        "placement": {"recipe": f"floorplan.json: {comp['orientation']} at origin ({comp['origin_um']['x']:g}, "
                                f"{comp['origin_um']['y']:g}) um: whole = (origin.x {x_sign} x_local, origin.y + y_local)",
                      "def_units_per_um": def_doc["units_per_um"], "def_design": def_doc["design"],
                      "frame": "whole-block (trng_whole) coordinates in um", "verification": placement,
                      "bbox_whole_um": bbox},
        "supply_mapping": supply_mapping(iface),
        "instances": report,
        "leakage": {"method": "A = Liberty cell_leakage_power [nW] x 1e-9 / view Vdd, per instance, state-independent",
                    "views": views, "selected_view_total_a": leakage_total,
                    "instance_range_a": [min(r["leakage_a"] for r in loads), max(r["leakage_a"] for r in loads)]},
        "switching": {"method": "A = attributed pin energy [pJ] / 20000 ns x 1e-3 / view Vdd (time average over one period)",
                      "attribution": est["attribution"], "window_ns": list(switching_mod.DEFAULT_WINDOW_NS),
                      "period_ns": period_ns, "activity": {
                          "clock_tree_net_toggles": sum(sum(edges.values()) for net, edges in activity.items()
                                                        if net == "clk" or net.startswith("clknet_")),
                          "raw_valid_edges": dict(activity.get("raw_valid", {})),
                          "total_net_toggles": sum(sum(edges.values()) for edges in activity.values()),
                          "nets_toggling": len(activity), "raw_bit": raw_bit,
                          "bus": "quiet (re = we = 0, CTRL.EN stays 0 after reset)"},
                      "testbench_sha256": sha256_text(switching_mod.TESTBENCH.replace("RAW_BIT_VALUE", str(raw_bit))),
                      "cell_models_sha256": {n: sha256_file(verilog / n) for n in ("primitives.v", "sky130_fd_sc_hd.v")},
                      "iverilog": iverilog, "slew_index": switching_mod.SLEW_INDEX,
                      "selected_view": {"liberty_corner": view, "by_kind_pj": est["by_kind_pj"],
                                        "external_driver_pj": est["external_driver_pj"], "power_uw": est["power_uw"],
                                        "attributed_instance_count": len(by_inst), "attributed_total_a": switching_total,
                                        "unattributed_external_driver_a": unattributed_a,
                                        "held_at_zero_instances": clamped, "held_at_zero_total_a": clamped_total},
                      "other_views": "digital-switching.json carries every mapped view's total",
                      "omitted": switching_mod.OMITTED},
        "totals_a": {"leakage": leakage_total, "switching": switching_total, "leakage+switching": leakage_total + switching_total},
        "loads": loads,
    }


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--point", default="ff:125:1.98", help="PROC:T_C:V of the analog load case (default ff:125:1.98)")
    ap.add_argument("--libs-ref", type=Path, default=DEFAULT_LIBS)
    ap.add_argument("--gds", type=Path, default=GDS)
    ap.add_argument("--raw-bit", type=int, choices=(0, 1), default=0)
    ap.add_argument("--require-gds-check", action="store_true", help="fail unless the GDS instance transform was read")
    ap.add_argument("--out", type=Path, help="write the JSON output to this file (default: stdout)")
    ap.add_argument("--check", type=Path, help="require the result to reproduce this load file under the replay rule")
    ap.add_argument("--format", choices=("text", "json"), default="json")
    a = ap.parse_args(argv)
    a.gds = a.gds.resolve()  # recorded relative to the repository root
    proc, temp, supply = pvt.parse_point(a.point)
    doc = build((proc, temp, supply), a.libs_ref, a.gds, a.raw_bit)
    if a.require_gds_check and doc["placement"]["verification"]["gds"]["status"] != "verified":
        raise SystemExit("GDS instance transform was not verified")
    if a.check and not replay_equal(doc, json.loads(a.check.read_text())):
        raise SystemExit(f"digital loads differ from {a.check}")
    if a.format == "json":
        text = json.dumps(doc, indent=2) + "\n"
        if a.out:
            a.out.write_text(text)
        else:
            print(text, end="")
    else:
        v = doc["view"]
        print(f"{doc['point']} -> {v['liberty_corner']} ({v['temperature_c']:g} C / {v['vdd_v']:g} V)")
        print(f"instances matched {doc['instances']['matched']} of {doc['instances']['routed_netlist_instances']}; "
              f"omitted {doc['instances']['omitted_physical_cells']}")
        print(f"leakage {doc['totals_a']['leakage']*1e6:.4f} uA, switching {doc['totals_a']['switching']*1e6:.4f} uA")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
