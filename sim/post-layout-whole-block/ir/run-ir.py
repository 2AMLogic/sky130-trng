#!/usr/bin/env python3
"""Whole-block power-grid extraction / static IR / EM evidence (issues #174, #308).

Runs ``klt power`` over the committed composed ``layout/trng_whole/trng_whole.gds``
(top ``trng_whole``) with a spec derived from declared sources:

* stackup / via resistances: the sky130A magic tech file (``extract``
  section: li 12.8, met1/met2 0.125, met3/met4 0.047, met5 0.029 ohm/sq;
  mcon 9.3, via 4.5, via2 3.41, via3 3.41, via4 0.38 ohm);
* supply pads: the boundary pad table in ``layout/trng_whole/interface.json``,
  held at the load case's own supply voltage;
* EM limits: ``DCCURRENTDENSITY AVERAGE`` per layer of the installed
  sky130A ``sky130_fd_sc_hd__nom.tlef`` (mA/um for metal, mA per via for
  cuts, each stated at Tj = 90 C), converted to A/um and A, with the file's
  sha256 and the 90 C applicability carried into the summary;
* loads: the 12-point coupled matrix's MEASURED delivered currents
  (``measured-currents.json``, written by ``collect-currents.py`` from the
  fleet reports of record ``20261201-034131-ca14b027``): one load per ring
  rail at that rail island's node centroid, the sampler's ``vdd`` current
  spread over the ``vdd`` nodes inside the analog macro's bounding box (or
  concentrated at the macro's ``vdd`` port with ``--sampler-placement port``).
  With ``--digital-loads`` the per-instance ESTIMATE currents of
  ``digital-loads.py`` (``ir/digital-loads.json``) are placed beside them, at
  every routed instance's DEF position in whole-block coordinates on
  ``vdd`` / ``vss`` (the macro's VPWR / VGND, mapped once by that producer; a
  row still naming VPWR or VGND is refused). ``--digital-mode leakage`` is the
  consistent W1 digital load (the clock is stopped in W1);
  ``leakage+switching`` adds the quiet-bus period's time-averaged switching as
  a labelled superposition bound. The digital current is never a measurement
  and never enters a measured sum. Without the flag no digital load is placed
  (#308: no transistor-level digital current exists).

Two stack scopes: ``met1-5`` (the historical model: li1/mcon omitted, so
cell-internal straps are not in the network and the sampler's met1 tie
pieces come back as pad-less islands) and ``full`` (li1 + mcon declared with
``--max-decomposition-cells`` raised; since klayout-tools#3124 closed the
build decomposes the whole-block li1 polygons). Both are labelled partial:
neither is a foundry sign-off stack (no via cut counting, no device bodies).
``--max-ir-iterations`` bounds the solve per island (klayout-tools#11561): an
island that runs out is reported ``not_converged`` instead of running until
it is killed; the bound is in iterations so the outcome does not depend on
the host.

Usage: run-ir.py OUTDIR [--point PROC:T_C:V] [--window w1|w2]
                       [--sampler-placement distributed|port]
                       [--digital-loads FILE [--digital-mode leakage|leakage+switching]]
                       [--stack met1-5|full|both] [--max-decomposition-cells N]
                       [--max-ir-iterations N] [--lef PATH] [--no-em]
Writes OUTDIR/spec.<case>.json, OUTDIR/response.<case>.json.gz and
OUTDIR/summary.<case>.json for case in pads-only, measured-loads.
An EM violation exits 3 after the requested cases and their summaries are written.
"""
from __future__ import annotations

import argparse
import glob
import gzip
import importlib.util
import json
import math
import re
import subprocess
import sys
from collections import Counter, deque
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "layout" / "bin"))
sys.path.insert(0, str(REPO / "sim/bin"))
sys.path.insert(0, str(REPO / "sim/post-layout-whole-block"))
from _hashing import sha256_bytes, sha256_file  # noqa: E402
from evidence_paths import redact_sim_metadata  # noqa: E402
from pvt_deck_map import deck_corner, deck_row, format_point, parse_point  # noqa: E402


def _sibling(name: str):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


DIGITAL = _sibling("digital-loads")
GDS = REPO / "layout" / "trng_whole" / "trng_whole.gds"
IFACE = REPO / "layout" / "trng_whole" / "interface.json"
MEASURED = Path(__file__).resolve().parent / "measured-currents.json"
LEF_GLOB = "ciel/sky130/versions/*/sky130A/libs.ref/sky130_fd_sc_hd/techlef/sky130_fd_sc_hd__nom.tlef"

VDD_NOM = 1.8
SUPPLIES = ("vdd", "vddr1", "vddr2", "vddr3", "vddr4")
NETS = SUPPLIES + ("vss",)
# VPWR / VGND are the digital macro's own labels on the SAME conductor the
# pad labels `vdd` / `vss` name (interface.json supply_aliases; klt power
# matches a net by any label it carries, so the archived runs reported the
# identical island twice, once per name). They are not requested here.
ALIASES = {"VPWR": "vdd", "VGND": "vss"}
ANALOG_BBOX_UM = {"x0": 0.0, "x1": 328.77, "y0": 268.64, "y1": 313.0}
STACK_MET = [
    {"name": "met1", "layer": "68/20", "label_layer": "68/5", "sheet_resistance_ohm_per_sq": 0.125},
    {"name": "met2", "layer": "69/20", "label_layer": "69/5", "sheet_resistance_ohm_per_sq": 0.125},
    {"name": "met3", "layer": "70/20", "label_layer": "70/5", "sheet_resistance_ohm_per_sq": 0.047},
    {"name": "met4", "layer": "71/20", "label_layer": "71/5", "sheet_resistance_ohm_per_sq": 0.047},
    {"name": "met5", "layer": "72/20", "label_layer": "72/5", "sheet_resistance_ohm_per_sq": 0.029},
]
STACK_LI1 = {"name": "li1", "layer": "67/20", "label_layer": "67/5", "sheet_resistance_ohm_per_sq": 12.8}
VIAS_MET = [
    {"name": "via", "layer": "68/44", "between": ["met1", "met2"], "resistance_ohm": 4.5},
    {"name": "via2", "layer": "69/44", "between": ["met2", "met3"], "resistance_ohm": 3.41},
    {"name": "via3", "layer": "70/44", "between": ["met3", "met4"], "resistance_ohm": 3.41},
    {"name": "via4", "layer": "71/44", "between": ["met4", "met5"], "resistance_ohm": 0.38},
]
VIA_MCON = {"name": "mcon", "layer": "67/44", "between": ["li1", "met1"], "resistance_ohm": 9.3}
TECH_SOURCE = "sky130A magic tech file, extract section (sheet resistance ohm/sq; via ohm per cut)"
DIGITAL_MODES = DIGITAL.MODES


# --------------------------------------------------------------------------- loads
def _finite(x, what: str) -> float:
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x):
        raise ValueError(f"{what}: {x!r} is not a finite number")
    return float(x)


def validate_load_row(row: dict, rails: tuple[str, ...] = SUPPLIES) -> dict:
    """Return the delivered currents of one measured point in A, or raise.

    Every supply rail must carry a finite, non-negative W1 and W2 delivered
    current in A and ``vss`` a finite, non-negative W2 return; a missing,
    negative, non-finite or mis-signed value is refused rather than clamped
    (#308 test plan)."""
    if row.get("status") != "MET":
        raise ValueError(f"{row.get('point')}: point status {row.get('status')!r} is not MET")
    cur = row.get("currents")
    if not isinstance(cur, dict):
        raise ValueError(f"{row.get('point')}: no currents")
    out = {}
    for r in rails:
        for w in ("w1", "w2"):
            v = _finite(cur.get(f"{r}_{w}_a"), f"{r}_{w}_a")
            if v < 0:
                raise ValueError(f"{row.get('point')}: delivered current {r}_{w}_a = {v} is negative")
            out[f"{r}_{w}_a"] = v
    ret = _finite(cur.get("vss_w2_return_a"), "vss_w2_return_a")
    if ret < 0:
        raise ValueError(f"{row.get('point')}: vss return {ret} is negative")
    out["vss_w2_return_a"] = ret
    return out


def select_point(table: dict, point: str | None, window: str) -> dict:
    """The worst-summed-current point in ``window``, or the named one."""
    if not table.get("points"):
        raise ValueError("measured-currents table has no points")
    if point is not None:
        if ":" in point:
            point = format_point(*parse_point(point))
        for row in table["points"]:
            if row["point"] == point:
                return row
        raise ValueError(f"point {point!r} not in the measured table")
    return max(table["points"], key=lambda row: sum(
        _finite(row["currents"].get(f"{rail}_{window}_a"), f"{rail}_{window}_a") for rail in SUPPLIES))


def digital_load_rows(doc: dict, mode: str, point: dict) -> list[dict]:
    """The ``current_model`` rows of ``digital-loads.py``'s file for ``mode``.

    The file is derived for one analog point's Liberty view, so it is refused
    for another point; every row is validated by the producer's own contract
    (finite position inside the digital macro's composed bbox, finite
    non-negative current, ``vdd`` / ``vss`` after the one VPWR / VGND mapping;
    a row still naming VPWR or VGND is a mapping error and is refused)."""
    process, temp, voltage = point["process"], point["temperature_c"], point["vdd_v"]
    identity = doc.get("process"), doc.get("temperature_c"), doc.get("supply_v")
    legacy_label = f"{process}/{temp:g}C/{voltage:g}V"
    if identity != (process, temp, voltage) or doc.get("point") not in (point["point"], legacy_label):
        raise ValueError(f"digital loads were derived for {doc.get('point')!r}, not the load case {point['point']!r}")
    mapping = deck_row(process, temp, voltage)
    _, mapping_temp, mapping_voltage = deck_corner(mapping["liberty_deck"])
    mapping |= {"temperature_c": mapping_temp, "vdd_v": mapping_voltage}
    if any(doc["view"].get(field) != mapping[field] for field in
           ("liberty_corner", "liberty_deck", "liberty_sha256", "temperature_c", "vdd_v", "dT_K", "dV_V", "power_direction")):
        raise ValueError(f"digital loads do not use the mapped Liberty view for {point['point']!r}")
    return DIGITAL.validated_load_rows(doc, mode)


# ------------------------------------------------------------------------ EM limits
def parse_em_limits(lef_path: Path) -> dict:
    """``DCCURRENTDENSITY AVERAGE`` per LAYER of a sky130 tech LEF.

    Returns ``{layer: {"average": x, "unit": "mA/um" | "mA_per_via", "limit": L,
    "tj_c": T}}`` with the comment's own unit and temperature kept verbatim
    alongside the converted number: ``mA/um`` -> A/um (x 1e-3) for a metal,
    ``mA per via`` -> A per via (x 1e-3) for a cut."""
    text = lef_path.read_text()
    limits = {}
    layer = None
    body = []
    for line in text.splitlines():
        if line.startswith("LAYER ") and layer is None:
            layer = line.split()[1]
            body = []
        elif line.startswith("END " + (layer or "\0")) and layer is not None:
            for bl in body:
                if "DCCURRENTDENSITY" in bl and "AVERAGE" in bl:
                    stmt, _, comment = bl.partition("#")
                    toks = stmt.split()
                    val = float(toks[toks.index("AVERAGE") + 1].rstrip(";"))
                    comment = comment.strip()
                    if "mA/um" in comment:
                        unit = "mA/um"
                    elif "mA per via" in comment:
                        unit = "mA_per_via"
                    else:
                        raise ValueError(f"{lef_path.name}: {layer} DCCURRENTDENSITY unit not recognised: {comment!r}")
                    tj = None
                    for t in comment.replace("=", " ").split():
                        if t.endswith("oC"):
                            tj = float(t[:-2])
                    limits[layer] = {"average": val, "unit": unit, "limit": val * 1e-3, "tj_c": tj,
                                     "comment": comment}
            layer = None
        elif layer is not None:
            body.append(line)
    if not limits:
        raise ValueError(f"{lef_path.name}: no DCCURRENTDENSITY AVERAGE statements")
    return limits


def resolve_lef(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit).expanduser()
    hits = sorted(glob.glob(str(Path.home() / ".ciel" / LEF_GLOB)))
    if len(hits) != 1:
        raise SystemExit(f"expected exactly one installed sky130_fd_sc_hd__nom.tlef under ~/.ciel/{LEF_GLOB}, found {hits}; pass --lef")
    return Path(hits[0])


def lef_provenance(lef: Path) -> dict:
    pins = {area: json.loads((REPO / area / "pdk.json").read_text())["open_pdks_commit"]
            for area in ("layout", "sim")}
    # A detached copy of a LEF can supply limits, but has no verified install.
    libs_ref = next((p for p in lef.resolve().parents if p.name == "libs.ref"), None)
    sources = libs_ref.parent / "SOURCES" if libs_ref else None
    stamp = sources.read_text().strip() if sources and sources.is_file() else ""
    match = re.search(r"(?m)^open_pdks\s+([a-f0-9]{40})$", stamp)
    installed = match[1] if match else None
    return {"source": str(lef.resolve().relative_to(libs_ref.parent)) if libs_ref else lef.name,
            "installed_open_pdks": installed, "sources_stamp": stamp or None,
            "repository_open_pdks": pins,
            "pin_verified": installed is not None and all(pin == installed for pin in pins.values())}


def apply_em(stack: list[dict], vias: list[dict], limits: dict, lef_sha256: str) -> list[dict]:
    """Attach ``current_limit_*`` to every role the LEF publishes a limit for;
    return the roles left without one (unchecked by klt, reported as such)."""
    unchecked = []
    for role in (*stack, *vias):
        is_metal = role in stack
        key = "current_limit_a_per_um" if is_metal else "current_limit_a"
        lim = limits.get(role["name"])
        if lim is None:
            unchecked.append(role["name"])
            continue
        want = "mA/um" if is_metal else "mA_per_via"
        if lim["unit"] != want:
            raise ValueError(f"{role['name']}: expected {want}, LEF says {lim['unit']}")
        role[key] = lim["limit"]
        role["current_limit_source"] = (f"sky130_fd_sc_hd__nom.tlef sha256 {lef_sha256[:16]} "
                                        f"{role['name']} DCCURRENTDENSITY AVERAGE {lim['average']} {lim['unit']} "
                                        f"(Iavg_max at Tj = {lim['tj_c']} C)")
        role["sheet_resistance_source" if is_metal else "resistance_ohm_source"] = TECH_SOURCE
    return unchecked


# ------------------------------------------------------------------------- geometry
def base_spec(stackup: list[dict], vias: list[dict], supply_v: float, max_cells: int | None,
              max_ir_iterations: int | None = None) -> dict:
    iface = json.loads(IFACE.read_text())
    pads_by = {n["whole_block_pin"]: n["boundary_pad"] for n in iface["whole_block_nets"]
               if n.get("boundary_pad")}
    pads = []
    for pin in NETS:
        p = pads_by[pin]
        pads.append({"name": f"pad_{pin}", "net": pin, "x_um": p["x_um"], "y_um": p["y_um"],
                     "voltage_v": 0.0 if pin == "vss" else supply_v})
    s = {"power_nets": list(NETS), "stackup": stackup, "vias": vias, "pads": pads}
    if max_cells is not None:
        s["max_decomposition_cells"] = max_cells
    if max_ir_iterations is not None:
        s["max_ir_iterations"] = max_ir_iterations
    return s


def centroid(nodes: list[dict]) -> tuple[float, float]:
    return (sum(v["x_um"] for v in nodes) / len(nodes), sum(v["y_um"] for v in nodes) / len(nodes))


def padded_island(resp: dict, net: str) -> dict | None:
    """The network island of ``net`` that carries its pad (None without pads)."""
    for p in (resp.get("ir_drop_map") or {}).get("pads", []):
        if p["net"] == net and p.get("island_id"):
            return next(i for n in resp["networks"] if n["net"] == net
                        for i in n["islands"] if i["island_id"] == p["island_id"])
    return None


def sampler_nodes(resp: dict, bbox: dict) -> list[dict]:
    """``vdd`` nodes of the PADDED island inside the analog macro's bbox: a tap
    placed on a pad-less island would have no DC path in the met1-met5 scope."""
    isl = padded_island(resp, "vdd")
    if isl is None:
        raise SystemExit("vdd has no pad-connected island")
    return [v for v in isl["nodes"] if bbox["x0"] <= v["x_um"] <= bbox["x1"] and bbox["y0"] <= v["y_um"] <= bbox["y1"]]


def build_loads(spec: dict, resp: dict, cur: dict, window: str, placement: str,
                n_taps: int = 16) -> tuple[dict, list[dict]]:
    """The ``current_model`` for one measured point: ring loads at their rail
    island centroids, the sampler's ``vdd`` current at ``n_taps`` equally
    weighted points spread evenly over the analog macro's ``vdd`` nodes (or
    at the macro's ``vdd`` port). Returns ``(model, instances)``."""
    inst = []
    for k in (1, 2, 3, 4):
        isl = padded_island(resp, f"vddr{k}")
        if not isl or not isl["nodes"]:
            raise SystemExit(f"vddr{k} has no pad-connected island to place its load on")
        x, y = centroid(isl["nodes"])
        inst.append({"name": f"ring{k}_{window}", "x_um": round(x, 3), "y_um": round(y, 3),
                     "current_a": cur[f"vddr{k}_{window}_a"], "supply_net": f"vddr{k}", "ground_net": "vss"})
    i_s = cur[f"vdd_{window}_a"]
    if placement == "port":
        iface = json.loads(IFACE.read_text())
        port = next(n for n in iface["whole_block_nets"] if n["whole_block_pin"] == "vdd")["analog_port_composed_um"]
        inst.append({"name": f"sampler_{window}_port", "x_um": port["x"], "y_um": port["y"],
                     "current_a": i_s, "supply_net": "vdd", "ground_net": "vss"})
    else:
        cand = sampler_nodes(resp, ANALOG_BBOX_UM)
        if len(cand) < n_taps:
            raise SystemExit(f"only {len(cand)} vdd nodes in the analog bbox, need {n_taps}")
        cand = sorted(cand, key=lambda v: (v["x_um"], v["y_um"]))
        step = len(cand) / n_taps
        for j in range(n_taps):
            v = cand[int(j * step)]
            inst.append({"name": f"sampler_{window}_{j:02d}", "x_um": round(v["x_um"], 3), "y_um": round(v["y_um"], 3),
                         "current_a": i_s / n_taps, "supply_net": "vdd", "ground_net": "vss"})
    model = {"supply_net": "vdd", "ground_net": "vss", "instances": inst}
    return model, inst


class _Grid:
    """Cell index over ``(x, y)`` points for nearest-node queries: the exact
    nearest point and its first index on a tie (the solver's extraction
    order), found by expanding square rings until the ring radius bounds the
    best distance found."""

    def __init__(self, pts: list[tuple], cell: float = 5.0):
        self.cell, self.pts = cell, pts
        self.bucket = {}
        for j, p in enumerate(pts):
            self.bucket.setdefault((int(p[0] // cell), int(p[1] // cell)), []).append((j, p))

    def nearest(self, x: float, y: float) -> tuple[float, int]:
        cx, cy = int(x // self.cell), int(y // self.cell)
        best, ring = None, 0
        while True:
            for dx in range(-ring, ring + 1):
                for dy in ({-ring, ring} if abs(dx) != ring else range(-ring, ring + 1)):
                    for j, p in self.bucket.get((cx + dx, cy + dy), ()):
                        d = math.hypot(x - p[0], y - p[1])
                        if best is None or (d, j) < best:
                            best = (d, j)
            if best is not None and best[0] <= ring * self.cell:
                return best
            ring += 1
            if ring > 1000:
                raise ValueError("no extracted node near the instance")


def snap_resolution(resp: dict, rows: list[dict]) -> dict:
    """How far each placed instance is from the nearest extracted node of its
    supply and return nets -- the coarseness ``klt power``'s snap-to-nearest
    model adds to the DEF positions (a row rail is one resistor with two end
    nodes, so a cell mid-row attaches to an end). Read off the solver's own
    ``networks[]``; a digital instance far from any node would mean the
    placement or the transform is wrong."""
    nodes = _net_nodes(resp)
    out = {}
    for net in ("vdd", "vss"):
        pts = nodes.get(net, [])
        grid = _Grid(pts)
        dists, shared = [], Counter()
        for r in rows:
            if (net == "vdd" and r["supply_net"] != "vdd") or (net == "vss" and r["ground_net"] != "vss"):
                continue
            d, j = grid.nearest(r["x_um"], r["y_um"])
            x, y, isl, _ = pts[j]
            dists.append(d)
            shared[(isl, x, y)] += 1
        dists.sort()
        busiest = shared.most_common(1)[0] if shared else None
        out[net] = {"instances": len(dists), "max_um": round(dists[-1], 3), "median_um": round(dists[len(dists) // 2], 3),
                    "over_5um": sum(d > 5.0 for d in dists), "over_20um": sum(d > 20.0 for d in dists),
                    "distinct_nodes": len(shared),
                    "busiest_node": {"island_id": busiest[0][0], "x_um": busiest[0][1], "y_um": busiest[0][2],
                                     "instances": busiest[1]} if busiest else None,
                    "islands": dict(Counter(k[0] for k in shared))}
    return out


def _net_nodes(resp: dict) -> dict:
    """Per net, its extracted nodes in ``networks[]`` order: (x, y, island_id, id)."""
    nodes = {}
    for n in resp["networks"]:
        for isl in n["islands"]:
            for v in isl["nodes"]:
                nodes.setdefault(n["net"], []).append((v["x_um"], v["y_um"], isl["island_id"], v["id"]))
    return nodes


def injection_check(resp: dict, instances: list[dict]) -> dict:
    """Where the placed current landed against where each position snaps to.

    Re-derives the solver's snap (nearest node per net, first in extraction
    order on a tie) for every instance of the current model and compares the
    sum per CO-LOCATED node cluster (nodes of one island within 0.1 um of each
    other: a met2 landing pad and the met3 node its via reaches) with
    ``injected_current_a``, which klt also reports for islands that fail to
    converge. Per node the solver's exact integer geometry
    can pick either of two nodes 0.02 um apart; per cluster the two must agree.
    A digital instance that landed on a pad-less island shows up as
    ``unsolved_current_a``; one far from any node as a large snap distance."""
    nodes = _net_nodes(resp)
    injections = {
        n["net"]: {(isl["island_id"], v["id"]): v["injected_current_a"]
                   for isl in n["islands"] for v in isl["nodes"] if v["injected_current_a"]}
        for n in resp["ir_drop_map"]["nets"]
    }
    out = {"unsolved_current_a": resp["ir_drop_map"]["unsolved_current_a"], "nets": {}}
    for net in sorted({i["supply_net"] for i in instances} | {i["ground_net"] for i in instances}):
        pts = nodes.get(net, [])
        grid = _Grid(pts)
        sign = -1.0 if any(i["supply_net"] == net for i in instances) else 1.0
        expected = {}
        for i in instances:
            if net not in (i["supply_net"], i["ground_net"]):
                continue
            _, j = grid.nearest(i["x_um"], i["y_um"])
            expected[(pts[j][2], pts[j][3])] = expected.get((pts[j][2], pts[j][3]), 0.0) + i["current_a"]
        got = {key: sign * current for key, current in injections.get(net, {}).items()}
        # cluster co-located nodes of one island (nodes within 0.1 um: a met2
        # landing pad and the met3 node its via reaches); indexed by 0.1 um cell
        cluster, clusters = {}, {}
        for p in pts:
            cell = (int(p[0] / 0.1), int(p[1] / 0.1))
            near = clusters.setdefault(p[2], {})
            hit = next((c for dx in (-1, 0, 1) for dy in (-1, 0, 1)
                        for c in near.get((cell[0] + dx, cell[1] + dy), ()) if math.hypot(c[0] - p[0], c[1] - p[1]) <= 0.1), None)
            if hit is None:
                hit = (p[0], p[1])
                near.setdefault(cell, []).append(hit)
            cluster[(p[2], p[3])] = (p[2], hit[0], hit[1])
        exp_c, got_c = {}, {}
        for (isl, nid), v in expected.items():
            exp_c[cluster[(isl, nid)]] = exp_c.get(cluster[(isl, nid)], 0.0) + v
        for (isl, nid), v in got.items():
            got_c[cluster[(isl, nid)]] = got_c.get(cluster[(isl, nid)], 0.0) + v
        keys = set(exp_c) | set(got_c)
        diffs = {k: abs(exp_c.get(k, 0.0) - got_c.get(k, 0.0)) for k in keys}
        total = sum(exp_c.values())
        l1 = sum(diffs.values())
        worst = max(diffs, key=diffs.get) if diffs else None
        out["nets"][net] = {"instance_current_a": total, "solver_injection_a": sum(got_c.values()),
                            "clusters": len(keys), "clusters_matching": sum(d <= 1e-9 for d in diffs.values()),
                            "max_cluster_difference_a": diffs[worst] if worst else 0.0,
                            "l1_difference_a": l1, "l1_fraction_of_instance_current": l1 / total if total else 0.0}
    return out


def check_unsolved_current(nets: list[dict], unsolved_a: float | None) -> None:
    """Allow unsolved current on nonconverged islands with attached loads."""
    if not unsolved_a:
        return
    failed = [i for n in nets for i in n["islands"] if i["unsolved_reason"] and i["current_a"]]
    bounded = [i["current_a"] for i in failed if i["unsolved_reason"] == "not_converged"]
    # klt rounds both the total and each island's current to the nearest pA.
    rounding_a = (len(bounded) + 1) * 0.5e-12
    if len(bounded) != len(failed) or not bounded or abs(unsolved_a - math.fsum(bounded)) > rounding_a:
        reasons = ", ".join(f"{i['island_id']} ({i['unsolved_reason']})" for i in failed)
        raise ValueError(f"{unsolved_a:g} A of unsolved model current is not accounted for by nonconvergence"
                         + (f": {reasons}" if reasons else " on any island"))


# ------------------------------------------------------------------------------ klt
def klt_power(spec_path: Path, gds: Path = GDS) -> dict:
    out = subprocess.run(["klt", "power", str(gds), str(spec_path), "--top", "trng_whole",
                          "--format", "json"], capture_output=True, text=True)
    # klt emits a complete report for findings (3) and unchecked runs (4).
    if out.returncode not in (0, 3, 4):
        raise SystemExit(f"klt power failed rc={out.returncode}: {out.stderr[-500:]}")
    resp = json.loads(out.stdout)
    verdict = resp["em_verdict"]
    status = resp["status"]
    if (status != verdict["status"] or
            {"pass": 0, "pass_partial": 0, "fail": 3, "not_checked": 4}.get(status) != out.returncode):
        raise ValueError(f"klt power exit {out.returncode} disagrees with EM status {status!r}")
    failures = 0
    for net in verdict["nets"]:
        count = len(net["failing_edges"])
        if count != net["fail_count"] or (count > 0) != (net["status"] == "fail"):
            raise ValueError(f"inconsistent EM failures on {net['net']}")
        failures += count
    if failures != verdict["fail_count"] or (failures > 0) != (status == "fail"):
        raise ValueError("inconsistent EM failure count")
    return resp


def reconcile(resp: dict, cur: dict, window: str, digital_a: float = 0.0) -> dict:
    """Per-rail: the current the solver attached vs. the measured one (plus
    the ESTIMATED digital current on ``vdd``, kept separate); the ground
    return attached to ``vss`` vs. the measured ``i(Vvss)``."""
    # A saved summary retains the same attached net currents as the response.
    net_rows = resp["ir_drop_nets"] if "ir_drop_nets" in resp else resp["ir_drop_map"]["nets"]
    nets = {n["net"]: n for n in net_rows}
    # Each modelled load draws from a supply and returns the same current to
    # ground. The independent W2 ground measurement is a comparison to this sum.
    analog = {r: cur[f"{r}_{window}_a"] for r in SUPPLIES}
    expected_return = math.fsum(analog.values()) + digital_a
    rails = {}
    for r in NETS:
        attached = nets[r]["current_a"]
        digital = digital_a if r in ("vdd", "vss") else 0.0
        if r == "vss":
            measured = cur["vss_w2_return_a"] if window == "w2" else None
            expected = expected_return
        else:
            measured = analog[r]
            expected = measured + digital
        rails[r] = {"attached_a": attached, "measured_a": measured, "digital_estimate_a": digital,
                    "expected_a": expected, "attached_minus_expected_a": attached - expected,
                    "attached_minus_measured_a": None if measured is None else attached - measured}
    w2_sum = math.fsum(cur[f"{r}_w2_a"] for r in SUPPLIES)
    return {"rails": rails, "vss": {
        "attached_a": nets["vss"]["current_a"], "expected_return_a": expected_return,
        "measured_return_w2_a": cur["vss_w2_return_a"],
        "measured_minus_rail_sum_w2_a": cur["vss_w2_return_a"] - w2_sum,
        "digital_estimate_a": digital_a,
        "note": "attached/expected use the load window; the measured return exists for W2 only; "
                "the digital estimate enters vdd and the vss return only"}}


def solved_islands(resp: dict) -> list[tuple[str, dict]]:
    return [(n["net"], i) for n in resp["ir_drop_map"]["nets"] for i in n["islands"] if i["solved"]]


def kcl_residual(net_island: dict, solved: dict, pad_nodes: tuple[str, ...] = ()) -> float:
    """Largest |sum of branch currents + injection| over the solved nodes
    (the topology comes from ``networks[]``, the currents from ``ir_drop_map``).
    The pad nodes are excluded: their KCL balance IS the pad current."""
    inj = {v["id"]: v["injected_current_a"] for v in solved["nodes"]}
    acc = dict(inj)
    cur = {e["id"]: e["current_a"] for e in solved["edges"]}
    for e in net_island["edges"]:
        i = cur.get(e["id"])
        if i is None:
            continue
        acc[e["from"]] = acc.get(e["from"], 0.0) - i
        acc[e["to"]] = acc.get(e["to"], 0.0) + i
    return max(abs(v) for k, v in acc.items() if k not in pad_nodes)


def path_ir_check(net_island: dict, solved: dict, pad_node: str, target_node: str) -> dict | None:
    """Sum I*R along the edge path from the pad node to ``target_node`` using
    the solver's own branch currents, against the solved node voltages."""
    adj: dict[str, list[tuple[str, str]]] = {}
    for e in net_island["edges"]:
        adj.setdefault(e["from"], []).append((e["to"], e["id"]))
        adj.setdefault(e["to"], []).append((e["from"], e["id"]))
    prev: dict[str, tuple[str, str] | None] = {pad_node: None}
    q = deque([pad_node])
    while q:
        u = q.popleft()
        if u == target_node:
            break
        for v, eid in adj.get(u, ()):
            if v not in prev:
                prev[v] = (u, eid)
                q.append(v)
    if target_node not in prev:
        return None
    edges = {e["id"]: e for e in net_island["edges"]}
    cur = {e["id"]: e for e in solved["edges"]}
    path, node = [], target_node
    while prev[node] is not None:
        u, eid = prev[node]
        path.append((u, node, eid))
        node = u
    path.reverse()
    ir = 0.0
    for u, v, eid in path:
        e, s = edges[eid], cur[eid]
        if s["current_a"] is None:
            return None
        sign = 1.0 if e["from"] == u else -1.0
        ir += sign * s["current_a"] * e["resistance_ohm"]
    volt = {v["id"]: v["voltage_v"] for v in solved["nodes"]}
    dv = volt[pad_node] - volt[target_node]
    return {"pad_node": pad_node, "target_node": target_node, "edges": len(path),
            "sum_ir_v": ir, "delta_v": dv, "difference_v": dv - ir}


def census(resp: dict) -> dict:
    out = {}
    for n in resp["networks"]:
        out[n["net"]] = []
        for i in n["islands"]:
            xs = [v["x_um"] for v in i["nodes"]]
            ys = [v["y_um"] for v in i["nodes"]]
            out[n["net"]].append({
                "island_id": i["island_id"], "node_count": i["node_count"], "edge_count": i["edge_count"],
                "unsolved_reason": i["unsolved_reason"],
                "bbox_um": [min(xs), min(ys), max(xs), max(ys)] if xs else None})
    return out


def em_coverage_by_layer(resp: dict) -> dict:
    """Join klt's coverage IDs to extracted edges. Edge IDs restart on each island."""
    coverage = resp["coverage"]
    checked = set(coverage["checked"])
    skipped = {edge["id"]: edge["reason"] for edge in coverage["skipped"]}
    ev = resp["em_verdict"]
    if (len(checked) != len(coverage["checked"]) or len(skipped) != len(coverage["skipped"])
            or len(checked) != ev["checked_edge_count"] or len(skipped) != ev["unchecked_edge_count"]):
        raise ValueError("EM coverage counts disagree with the verdict")
    layers = {}
    for net in resp["networks"]:
        for island in net["islands"]:
            for edge in island["edges"]:
                key = "em:" + json.dumps([net["net"], island["island_id"], edge["id"]], separators=(",", ":"))
                layer = layers.setdefault(edge["layer"], {"checked": 0, "skipped": {}})
                if key in checked:
                    checked.remove(key)
                    layer["checked"] += 1
                elif key in skipped:
                    reason = skipped.pop(key)
                    layer["skipped"][reason] = layer["skipped"].get(reason, 0) + 1
                else:
                    raise ValueError(f"missing or duplicate EM coverage for {key}")
    if checked or skipped:
        raise ValueError("EM coverage references edges outside the extracted networks")
    return layers


def em_summary(resp: dict) -> dict:
    ev = resp.get("em_verdict") or {}
    return {
        "status": ev.get("status"), "checked_edge_count": ev.get("checked_edge_count"),
        "unchecked_edge_count": ev.get("unchecked_edge_count"), "fail_count": ev.get("fail_count"),
        "coverage_by_layer": em_coverage_by_layer(resp) if ev and "networks" in resp else {},
        "unchecked_reasons": dict(Counter(edge["reason"] for edge in resp.get("coverage", {}).get("skipped", []))),
        "worst_case": ev.get("worst_case"),
        "nets": [n | {"failing_edge_count": len(n.get("failing_edges", [])),
                    "failing_edges_first5": n.get("failing_edges", [])[:5]} for n in ev.get("nets", [])],
    }


def droop_summary(resp: dict) -> dict:
    return [{k: v for k, v in n.items() if k != "islands"} | {
        "islands": [{k: i.get(k) for k in ("island_id", "solved", "unsolved_reason", "worst_case_droop_mv",
                                            "worst_case_node_id", "current_a", "pad_current_a", "instance_count",
                                            "iterations", "residual")} for i in n.get("islands", [])]}
            for n in (resp.get("ir_drop_map") or {}).get("nets", [])]


def check_response(resp: dict, spec_sha: str, gds_sha: str) -> None:
    """Check the solver's own input fingerprints before using its results."""
    provenance = resp.get("provenance", {})
    for field, expected in (("spec", spec_sha), ("input", gds_sha)):
        if provenance.get(field, {}).get("content_hash") != "sha256:" + expected:
            raise ValueError(f"solver response {field} hash mismatch")
    if provenance.get("top_cell") != "trng_whole":
        raise ValueError("solver response top cell mismatch")


def run_case(outdir: Path, case: str, spec: dict, keep_response: bool = True) -> tuple[dict, dict, str | None]:
    p = outdir / f"spec.{case}.json"
    p.write_text(json.dumps(spec, indent=2) + "\n")
    spec_sha = sha256_file(p)
    resp = klt_power(p)
    check_response(resp, spec_sha, sha256_file(GDS))
    response = outdir / f"response.{case}.json.gz"
    if keep_response:
        # Portable references in the archived response, including for scratch solves.
        resp["file"] = str(GDS.relative_to(REPO))
        resp["spec"] = p.name
        redact_sim_metadata(resp)
        with gzip.GzipFile(response, "wb", mtime=0) as fh:
            fh.write((json.dumps(resp, indent=1) + "\n").encode())
    else:
        response.unlink(missing_ok=True)
    return resp, {"path": p.name, "sha256": spec_sha}, sha256_file(response) if keep_response else None


def em_utilization(resp: dict) -> dict:
    """Per net, the most utilised solved metal and via edge (|I| / limit) with
    its layer, width and margins -- read off the solved branch currents, so a
    0.8 means 80 % of the 90 C LEF limit."""
    out = {}
    for n in resp["networks"]:
        solved = {i["island_id"]: i for i in next((x for x in resp["ir_drop_map"]["nets"] if x["net"] == n["net"]), {"islands": []})["islands"]}
        best = {"metal": None, "via": None}
        for isl in n["islands"]:
            si = solved.get(isl["island_id"])
            if not si or not si.get("solved"):
                continue
            cur = {e["id"]: e["current_a"] for e in si["edges"]}
            for e in isl["edges"]:
                i = cur.get(e["id"])
                if i is None or e.get("current_limit_a") is None:
                    continue
                u = abs(i) / e["current_limit_a"]
                rec = {"utilization": u, "edge_id": e["id"], "island_id": isl["island_id"], "layer": e["layer"],
                       "current_a": abs(i), "current_limit_a": e["current_limit_a"],
                       "margin_a": e["current_limit_a"] - abs(i),
                       "cross_um": e.get("cross_um"), "area_um2": e.get("area_um2"), "n_cuts": e.get("n_cuts"),
                       "from": e["from"], "to": e["to"]}
                if best[e["kind"]] is None or u > best[e["kind"]]["utilization"]:
                    best[e["kind"]] = rec
        out[n["net"]] = best
    return out


def summarize(case: str, resp: dict, spec_file: dict, response_sha: str | None, extra: dict) -> dict:
    pads = resp.get("ir_drop_map", {}).get("pads", [])
    return {
        "case": case, "gds": str(GDS.relative_to(REPO)), "gds_sha256": sha256_file(GDS), "top": "trng_whole",
        "spec": spec_file, "response_sha256": response_sha, "max_decomposition_cells": resp.get("max_decomposition_cells"),
        "klt_version": resp.get("provenance", {}).get("klt_version"),
        "klayout_version": resp.get("provenance", {}).get("klayout_version"),
        "input_content_hash": resp.get("provenance", {}).get("input", {}).get("content_hash"),
        "node_count": resp["node_count"], "edge_count": resp["edge_count"], "island_count": resp["island_count"],
        "pads": pads, "islands": census(resp), "worst_case_droop_mv": resp.get("worst_case_droop_mv"),
        "ir_drop_nets": droop_summary(resp), "em_verdict": em_summary(resp), "em_utilization": em_utilization(resp),
        "klt_status": resp.get("status"),
        "warnings_unsolved": [w for w in resp.get("warnings", []) if "unsolved" in w or "not_converged" in w],
        "warnings_count": len(resp.get("warnings", [])),
    } | extra


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--point", help="PROC:T_C:V of the measured point (default: worst summed current)")
    ap.add_argument("--window", choices=("w1", "w2"), default="w1",
                    help="w1 = rings enabled, reset held, clock stopped; w2 = the 100 ns program")
    ap.add_argument("--sampler-placement", choices=("distributed", "port"), default="distributed")
    ap.add_argument("--digital-loads", type=Path,
                    help="digital-loads.py output (per-instance ESTIMATE currents at DEF positions)")
    ap.add_argument("--digital-mode", choices=DIGITAL_MODES, default="leakage",
                    help="leakage = the W1-consistent static digital load; leakage+switching adds the period's "
                         "time-averaged switching as a labelled superposition bound")
    ap.add_argument("--stack", choices=("met1-5", "full", "both"), default="met1-5")
    ap.add_argument("--max-decomposition-cells", type=int, default=200000)
    ap.add_argument("--max-ir-iterations", type=int, default=4000,
                    help="IR solve iteration cap per island (spec max_ir_iterations; an island that runs out is "
                         "reported not_converged)")
    ap.add_argument("--lef", help="sky130_fd_sc_hd__nom.tlef to read DCCURRENTDENSITY from")
    ap.add_argument("--no-em", action="store_true", help="declare no EM limits (verdict stays not_checked)")
    ap.add_argument("--measured", type=Path, default=MEASURED)
    ap.add_argument("--pads-only", action="store_true", help="stop after the pad connectivity census")
    ap.add_argument("--no-response", action="store_true",
                    help="do not write response.*.json.gz (the full stack's is ~0.5 GB plain)")
    a = ap.parse_args(argv)
    outdir = a.outdir.resolve()
    outdir.mkdir(parents=True, exist_ok=True)
    table_bytes = a.measured.read_bytes()
    table = json.loads(table_bytes)
    measured_table = {"sha256": sha256_bytes(table_bytes)}
    if a.measured.resolve().parent == outdir:
        measured_table["path"] = a.measured.name
    row = select_point(table, a.point, a.window)
    cur = validate_load_row(row)
    supply_v = _finite(row.get("vdd_v"), "vdd_v")
    digital = None
    if a.digital_loads is not None:
        digital_bytes = a.digital_loads.read_bytes()
        digital_doc = json.loads(digital_bytes)
        digital_rows = digital_load_rows(digital_doc, a.digital_mode, row)
        digital = {"rows": digital_rows, "sha256": sha256_bytes(digital_bytes), "doc": digital_doc}
    if a.max_ir_iterations < 1:
        ap.error("--max-ir-iterations must be positive")
    lef = None if a.no_em else resolve_lef(a.lef)
    limits = {} if lef is None else parse_em_limits(lef)
    stacks = {}
    if a.stack in ("met1-5", "both"):
        stacks["met1-5"] = (STACK_MET, VIAS_MET)
    if a.stack in ("full", "both"):
        stacks["full"] = ([dict(STACK_LI1)] + STACK_MET, [dict(VIA_MCON)] + VIAS_MET)
    summaries = {}
    for name, (stack, vias) in stacks.items():
        max_cells = a.max_decomposition_cells if name == "full" else None
        lef_sha = None if lef is None else sha256_file(lef)
        s0 = base_spec([dict(x) for x in stack], [dict(x) for x in vias], supply_v, max_cells, a.max_ir_iterations)
        unchecked = apply_em(s0["stackup"], s0["vias"], limits, lef_sha) if lef is not None \
            else [r["name"] for r in (*stack, *vias)]
        suffix = "" if name == "met1-5" else ".full-stack"
        pads_case = "pads-only" + (suffix or ".measured")
        placement = ".port" if a.sampler_placement == "port" else ""
        window = ".w2" if a.window == "w2" else ""
        digital_suffix = ""
        if digital is not None:
            if a.window != "w1" or a.sampler_placement != "distributed":
                raise SystemExit("digital loads are placed on the W1 distributed case only")
            digital_suffix = ".digital-leakage" + ("-switching" if a.digital_mode == "leakage+switching" else "")
        loads_case = f"measured-loads{placement}{window}{digital_suffix}{suffix}"
        # 1. pads only: degenerate check (every strapped island at its pad voltage, zero droop)
        r0, f0, pads_response_sha = run_case(outdir, pads_case, s0, keep_response=not a.no_response)
        base = {"load_case": {"point": row["point"], "source": row["source"], "window": a.window,
                              "supply_v": supply_v, "status": "pads only, no loads"},
                "stack_scope": name, "partial": True,
                "scope_limit": ("li1/mcon omitted: cell-internal straps not in the network; met1-met5 grid only"
                                if name == "met1-5" else
                                "li1/mcon declared; no via cut counting, no device bodies, no R/C of the transistors"),
                "max_ir_iterations": a.max_ir_iterations}
        summaries[pads_case] = summarize(pads_case, r0, f0, pads_response_sha, base)
        (outdir / f"summary.{pads_case}.json").write_text(json.dumps(summaries[pads_case], indent=2) + "\n")
        print(json.dumps({"case": pads_case, "islands": r0["island_count"],
                          "unsolved": len(summaries[pads_case]["warnings_unsolved"]),
                          "nodes": r0["node_count"]}), flush=True)
        if a.pads_only:
            continue
        # 2. measured loads (+ optional estimated digital loads)
        model, inst = build_loads(s0, r0, cur, a.window, a.sampler_placement)
        if digital is not None:
            names = {i["name"] for i in inst}
            clash = sorted(names & {r["name"] for r in digital["rows"]})
            if clash:
                raise SystemExit(f"digital load names collide with the analog instances: {clash[:5]}")
            inst = inst + digital["rows"]
            model = {"supply_net": "vdd", "ground_net": "vss", "instances": inst}
        s1 = json.loads(json.dumps(s0))
        s1["current_model"] = model
        r1, f1, loads_response_sha = run_case(outdir, loads_case, s1, keep_response=not a.no_response)
        ir_map = r1["ir_drop_map"]
        if digital is not None:
            check_unsolved_current(ir_map["nets"], ir_map["unsolved_current_a"])
        injection = injection_check(r1, inst)
        digital_a = sum(r["current_a"] for r in digital["rows"]) if digital is not None else 0.0
        rec = reconcile(r1, cur, a.window, digital_a)
        isl = dict((f"{n}:{i['island_id']}", i) for n, i in solved_islands(r1))
        nets = {n["net"]: n for n in r1["networks"]}
        checks = {}
        for net, pad in ((p["net"], p) for p in r1["ir_drop_map"]["pads"]):
            si = isl.get(f"{net}:{pad['island_id']}")
            if si is None or si.get("worst_case_node_id") is None:
                continue
            ni = next(i for i in nets[net]["islands"] if i["island_id"] == pad["island_id"])
            checks[net] = {"kcl_max_residual_a": kcl_residual(ni, si, tuple(p["node_id"] for p in r1["ir_drop_map"]["pads"] if p["net"] == net)),
                           "path": path_ir_check(ni, si, pad["node_id"], si["worst_case_node_id"]),
                           "pad_current_a": si.get("pad_current_a"), "residual": si.get("residual"),
                           "iterations": si.get("iterations")}
        if digital is None:
            digital_block = {"modelled": False, "current_a": None,
                             "reason": "no transistor-level digital current exists: the coupled deck's gate model "
                                       "has no supply connection (adc_bridge input current 0 A, dac_bridge driver "
                                       "charge 0 C); the W2 - W1 delta is the sampler's own duty/clock dependence"}
        else:
            doc, mode = digital["doc"], a.digital_mode
            point = row["process"], row["temperature_c"], supply_v
            correspondence = doc["correspondence"] | DIGITAL.load_correspondence(
                point, doc["view"], doc["switching"]["window_ns"])
            snap = snap_resolution(r1, digital["rows"])
            far = max(snap[net]["max_um"] for net in ("vdd", "vss"))
            if far > 25.0:
                raise SystemExit(f"digital instance {far:.1f} um from its nearest supply/return node: the DEF -> "
                                 "whole-block placement or the VPWR/VGND mapping is wrong")
            stray = max(injection["nets"][net]["l1_fraction_of_instance_current"] for net in ("vdd", "vss"))
            if stray > 0.01:
                raise SystemExit(f"{stray:.1%} of the placed current did not land where the positions snap to: the "
                                 "placement is wrong")
            digital_block = {
                "modelled": True, "mode": mode, "measured": False, "enters_measured_sum": False,
                "level": doc["level"], "source": {"path": str(a.digital_loads.resolve().relative_to(REPO))
                                                   if a.digital_loads.resolve().is_relative_to(REPO) else a.digital_loads.name,
                                                   "sha256": digital["sha256"]},
                "point": row["point"], "view": doc["view"], "correspondence": correspondence,
                "supply_mapping": doc["supply_mapping"], "placement": doc["placement"],
                "instances": doc["instances"], "instance_count": len(digital["rows"]),
                "current_a": digital_a, "leakage_a": doc["totals_a"]["leakage"],
                "switching_a": doc["totals_a"]["switching"] if mode == "leakage+switching" else 0.0,
                "switching_window": doc["switching"]["window_ns"], "switching_period_ns": doc["switching"]["period_ns"],
                "instance_current_range_a": [min(r["current_a"] for r in digital["rows"]),
                                             max(r["current_a"] for r in digital["rows"])],
                "bbox_whole_um": doc["placement"]["bbox_whole_um"],
                "snap_resolution": snap, "injection_check": injection,
                "fraction_of_vdd_attached": digital_a / rec["rails"]["vdd"]["attached_a"],
                "reason": "per-instance Liberty ESTIMATE at the mapped view placed at DEF positions; the W1 clock is "
                          "stopped, so leakage is the consistent W1 digital load"
                          + (" and the switching term is the period's time-averaged superposition bound"
                             if mode == "leakage+switching" else "")}
        extra = base | {
            "load_case": {"point": row["point"], "source": row["source"], "process": row["process"],
                          "temperature_c": row["temperature_c"], "supply_v": supply_v, "window": a.window,
                          "window_definition": table["windows"][a.window],
                          "status": "measured analog loads" + (" + ESTIMATED digital loads" if digital is not None else ", no digital load"),
                          "report_sha256": row["report_sha256"], "netlist_sha256": row["netlist_sha256"],
                          "remote_job_id": row["remote_job_id"], "record_id": table["record_id"]},
            "measured_table": measured_table,
            # The analog instances are listed here; the digital rows (one per
            # routed instance) live in the spec the solver read, which the
            # record checks against digital-loads.json row by row.
            "loads": {"instances": inst[:len(inst) - (len(digital["rows"]) if digital is not None else 0)],
                      "sampler_placement": a.sampler_placement,
                      "ring_total_a": sum(cur[f"vddr{k}_{a.window}_a"] for k in (1, 2, 3, 4)),
                      "sampler_vdd_a": cur[f"vdd_{a.window}_a"],
                      "analog_instance_count": len(inst) - (len(digital["rows"]) if digital is not None else 0),
                      "digital": digital_block,
                      "ground_return": "every instance returns its current to vss"},
            "reconciliation": rec, "independent_checks": checks,
            "injection_check": injection,
            "unsolved_current_a": ir_map["unsolved_current_a"],
            "em_limits": None if lef is None else {
                "sha256": lef_sha, **lef_provenance(lef), "limits": limits,
                "conversion": "mA/um -> A/um and mA per via -> A, x 1e-3",
                "applicability": f"DCCURRENTDENSITY AVERAGE = Iavg_max at Tj = {next(iter(limits.values()))['tj_c']} C; "
                                 "conservative for Tj below that, NOT a pass at Tj = 125 C (no 125 C limit is published "
                                 "in the installed PDK)",
                "roles_without_limit": unchecked},
            "vdd_alias_note": f"VPWR/VGND are labels on the same conductors as vdd/vss ({ALIASES}); not requested",
        }
        summaries[loads_case] = summarize(loads_case, r1, f1, loads_response_sha, extra)
        (outdir / f"summary.{loads_case}.json").write_text(json.dumps(summaries[loads_case], indent=2) + "\n")
        result = {"case": loads_case, "point": row["point"], "window": a.window,
                  "worst_case_droop_mv": summaries[loads_case]["worst_case_droop_mv"],
                  "em": summaries[loads_case]["em_verdict"]["status"], "islands": r1["island_count"],
                  "unsolved": len(summaries[loads_case]["warnings_unsolved"])}
        if ir_map["unsolved_current_a"]:
            result["unsolved_current_a"] = ir_map["unsolved_current_a"]
            result["unsolved_loaded_islands"] = {i["island_id"]: i["unsolved_reason"] for n in ir_map["nets"]
                                                 for i in n["islands"] if i["current_a"] and i["unsolved_reason"]}
        print(json.dumps(result), flush=True)
    return 3 if any(s["em_verdict"]["status"] == "fail" for s in summaries.values()) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
