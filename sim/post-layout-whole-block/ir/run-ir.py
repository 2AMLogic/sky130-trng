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
  No digital load is placed: the coupled deck's gate model draws no supply
  current, so no transistor-level digital current exists to place (#308).

Two stack scopes: ``met1-5`` (the historical model: li1/mcon omitted, so
cell-internal straps are not in the network and the sampler's met1 tie
pieces come back as pad-less islands) and ``full`` (li1 + mcon declared with
``--max-decomposition-cells`` raised; since klayout-tools#3124 closed the
build decomposes the whole-block li1 polygons). Both are labelled partial:
neither is a foundry sign-off stack (no via cut counting, no device bodies).

Usage: run-ir.py OUTDIR [--point PROC:T_C:V] [--window w1|w2]
                      [--sampler-placement distributed|port]
                      [--stack met1-5|full|both] [--max-decomposition-cells N]
                      [--lef PATH] [--no-em]
Writes OUTDIR/spec.<case>.json, OUTDIR/response.<case>.json.gz and
OUTDIR/summary.<case>.json for case in pads-only, measured-loads.
"""
from __future__ import annotations

import argparse
import glob
import gzip
import json
import math
import subprocess
import sys
from collections import deque
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "layout" / "bin"))
from _hashing import sha256_file  # noqa: E402

GDS = REPO / "layout" / "trng_whole" / "trng_whole.gds"
IFACE = REPO / "layout" / "trng_whole" / "interface.json"
MEASURED = Path(__file__).resolve().parent / "measured-currents.json"
LEF_GLOB = "ciel/sky130/versions/*/sky130A/libs.ref/sky130_fd_sc_hd/techlef/sky130_fd_sc_hd__nom.tlef"
OPEN_PDKS_PIN = "f6eeac7dad085ffcc829ccfd721f7b4ce39edcf7"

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
        for row in table["points"]:
            if row["point"] == point:
                return row
        raise ValueError(f"point {point!r} not in the measured table")
    return max(table["points"], key=lambda r: r[f"sum_{window}_a"])


ACTIVE_TARGET_W = 500e-6
TS_TARGET_NS = 20_000.0
CLOCK_TERM_BOUND_DUTY = 0.4807   # ring enable duty over W2 (3485 of 7250 ns)


def ts20us_terms(row: dict, cur: dict | None = None, target_w: float = ACTIVE_TARGET_W) -> dict:
    """The whole-block active-power terms at the Ts = 20 us operating point,
    from one measured point's W1 / W2 currents.

    * ``analog_and_digital_idle_w``: the W1 window summed over the five rails
      at the point's supply -- rings enabled, sampler following them, digital
      reset-held with the clock stopped. This is the only whole-block term
      the coupled deck measures at the 20 us cadence.
    * ``sampler_clock_term_bound_w``: an upper bound on the sampler's own
      clock-following current re-scaled from 10 MHz (the 100 ns program) to
      50 kHz: (I_vdd[W2] - duty x I_vdd[W1]) x (Ts_program / Ts_target) x Vdd,
      under the allocation assumption that the sampler's enable-following
      part scales with the ring duty as the ring rails themselves do
      (W2/W1 = 0.4806..0.4858 at the twelve points). Clamped at 0.
    * ``digital_switching_w``: ``None`` -- not measured (the coupled deck's
      gate model has no supply connection).
    * ``verdict``: ``fail`` when the measured terms alone exceed the target
      (a measured failure is a result); ``pass_measured_terms_only`` when they
      do not, which is NOT a whole-block pass while the digital switching term
      is missing; ``open`` if nothing is measured."""
    cur = cur or validate_load_row(row)
    v = float(row["vdd_v"])
    p_w1 = v * sum(cur[f"{r}_w1_a"] for r in SUPPLIES)
    p_w2 = v * sum(cur[f"{r}_w2_a"] for r in SUPPLIES)
    i_clk_10mhz = max(0.0, cur["vdd_w2_a"] - CLOCK_TERM_BOUND_DUTY * cur["vdd_w1_a"])
    clk_bound = i_clk_10mhz * (100.0 / TS_TARGET_NS) * v
    measured_total = p_w1 + clk_bound
    if not math.isfinite(measured_total):
        verdict = "open"
    elif measured_total >= target_w:
        verdict = "fail"
    else:
        verdict = "pass_measured_terms_only"
    return {"supply_v": v, "p_w1_w": p_w1, "p_w2_w": p_w2,
            "analog_and_digital_idle_w": p_w1,
            "sampler_clock_current_10mhz_a": i_clk_10mhz,
            "sampler_clock_term_bound_w": clk_bound,
            "digital_switching_w": None, "digital_leakage_w": None,
            "measured_total_w": measured_total, "target_w": target_w, "verdict": verdict,
            "basis": ("W1 = rings enabled, rst_n low, clk stopped (50-250 ns); the digital switching term at "
                      "50 kHz is NOT in the coupled deck; the clock bound assumes duty-linear scaling")}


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
    p = Path(hits[0])
    if OPEN_PDKS_PIN not in p.parts:
        raise SystemExit(f"{p} is not the pinned open_pdks {OPEN_PDKS_PIN}")
    return p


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
def base_spec(stackup: list[dict], vias: list[dict], supply_v: float, max_cells: int | None) -> dict:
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


# ------------------------------------------------------------------------------ klt
def klt_power(spec_path: Path, gds: Path = GDS) -> dict:
    out = subprocess.run(["klt", "power", str(gds), str(spec_path), "--top", "trng_whole",
                          "--format", "json"], capture_output=True, text=True)
    # exit 4 = EM verdict not "pass" (not_checked / pass_partial / fail): the
    # report on stdout is complete; every other non-zero code is a failure.
    if out.returncode not in (0, 4):
        raise SystemExit(f"klt power failed rc={out.returncode}: {out.stderr[-500:]}")
    return json.loads(out.stdout)


def reconcile(resp: dict, cur: dict, window: str) -> dict:
    """Per-rail: the current the solver attached vs. the measured one; the
    ground return attached to ``vss`` vs. the measured ``i(Vvss)``."""
    nets = {n["net"]: n for n in resp["ir_drop_map"]["nets"]}
    out = {"rails": {}, "vss": {}}
    for r in NETS:
        attached = nets[r]["current_a"]
        measured = cur[f"vss_w2_return_a"] if r == "vss" and window == "w2" else cur[f"{r}_{window}_a"] if r != "vss" else None
        out["rails"][r] = {"attached_a": attached, "measured_a": measured,
                           "attached_minus_measured_a": None if measured is None else attached - measured}
    ring_sum = sum(cur[f"vddr{k}_{window}_a"] for k in (1, 2, 3, 4))
    ring_sum_w2 = sum(cur[f"vddr{k}_w2_a"] for k in (1, 2, 3, 4))
    out["vss"] = {"attached_a": nets["vss"]["current_a"],
                  "expected_return_a": cur[f"vdd_{window}_a"] + ring_sum,
                  "measured_return_w2_a": cur["vss_w2_return_a"],
                  "measured_minus_rail_sum_w2_a": cur["vss_w2_return_a"] - (cur["vdd_w2_a"] + ring_sum_w2),
                  "note": "attached/expected use the load window; the measured return exists for W2 only"}
    return out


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


def em_summary(resp: dict) -> dict:
    ev = resp.get("em_verdict") or {}
    return {
        "status": ev.get("status"), "checked_edge_count": ev.get("checked_edge_count"),
        "unchecked_edge_count": ev.get("unchecked_edge_count"), "fail_count": ev.get("fail_count"),
        "worst_case": ev.get("worst_case"),
        "nets": [{k: v for k, v in n.items() if k != "failing_edges"}
                 | {"failing_edge_count": len(n.get("failing_edges", [])),
                    "failing_edges_first5": n.get("failing_edges", [])[:5]} for n in ev.get("nets", [])],
    }


def droop_summary(resp: dict) -> dict:
    return [{k: v for k, v in n.items() if k != "islands"} | {
        "islands": [{k: i.get(k) for k in ("island_id", "solved", "unsolved_reason", "worst_case_droop_mv",
                                            "worst_case_node_id", "current_a", "pad_current_a", "instance_count",
                                            "iterations", "residual")} for i in n.get("islands", [])]}
            for n in (resp.get("ir_drop_map") or {}).get("nets", [])]


def run_case(outdir: Path, case: str, spec: dict, keep_response: bool = True) -> tuple[dict, dict, Path]:
    p = outdir / f"spec.{case}.json"
    p.write_text(json.dumps(spec, indent=2) + "\n")
    resp = klt_power(p)
    if keep_response:
        with gzip.GzipFile(outdir / f"response.{case}.json.gz", "wb", mtime=0) as fh:
            fh.write((json.dumps(resp, indent=1) + "\n").encode())
    return resp, {"path": p.name, "sha256": sha256_file(p)}, p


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


def summarize(case: str, resp: dict, spec_file: dict, extra: dict) -> dict:
    pads = resp.get("ir_drop_map", {}).get("pads", [])
    return {
        "case": case, "gds": str(GDS.relative_to(REPO)), "gds_sha256": sha256_file(GDS), "top": "trng_whole",
        "spec": spec_file, "max_decomposition_cells": resp.get("max_decomposition_cells"),
        "klt_version": resp.get("provenance", {}).get("klt_version"),
        "klayout_version": resp.get("provenance", {}).get("klayout_version"),
        "input_content_hash": resp.get("provenance", {}).get("input", {}).get("content_hash"),
        "node_count": resp["node_count"], "edge_count": resp["edge_count"], "island_count": resp["island_count"],
        "pads": pads, "islands": census(resp), "worst_case_droop_mv": resp.get("worst_case_droop_mv"),
        "ir_drop_nets": droop_summary(resp), "em_verdict": em_summary(resp), "em_utilization": em_utilization(resp),
        "klt_status": resp.get("status"),
        "warnings_unsolved": [w for w in resp.get("warnings", []) if "unsolved" in w],
        "warnings_count": len(resp.get("warnings", [])),
    } | extra


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--point", help="PROC:T_C:V of the measured point (default: worst summed current)")
    ap.add_argument("--window", choices=("w1", "w2"), default="w1",
                    help="w1 = rings enabled, clk stopped (the Ts = 20 us analog term); w2 = the 100 ns program")
    ap.add_argument("--sampler-placement", choices=("distributed", "port"), default="distributed")
    ap.add_argument("--stack", choices=("met1-5", "full", "both"), default="met1-5")
    ap.add_argument("--max-decomposition-cells", type=int, default=200000)
    ap.add_argument("--lef", help="sky130_fd_sc_hd__nom.tlef to read DCCURRENTDENSITY from")
    ap.add_argument("--no-em", action="store_true", help="declare no EM limits (verdict stays not_checked)")
    ap.add_argument("--measured", type=Path, default=MEASURED)
    ap.add_argument("--no-response", action="store_true",
                    help="do not write response.*.json.gz (the full stack's is ~0.5 GB plain)")
    a = ap.parse_args(argv)
    outdir = a.outdir.resolve()
    outdir.mkdir(parents=True, exist_ok=True)
    table = json.loads(a.measured.read_text())
    row = select_point(table, a.point, a.window)
    cur = validate_load_row(row)
    supply_v = _finite(row.get("vdd_v"), "vdd_v")
    lef = None if a.no_em else resolve_lef(a.lef)
    limits = {} if lef is None else parse_em_limits(lef)
    stacks = {"met1-5": (list(STACK_MET), list(VIAS_MET))}
    if a.stack in ("full", "both"):
        stacks["full"] = ([dict(STACK_LI1)] + STACK_MET, [dict(VIA_MCON)] + VIAS_MET)
    summaries = {}
    for name, (stack, vias) in stacks.items():
        max_cells = a.max_decomposition_cells if name == "full" else None
        lef_sha = None if lef is None else sha256_file(lef)
        s0 = base_spec([dict(x) for x in stack], [dict(x) for x in vias], supply_v, max_cells)
        unchecked = apply_em(s0["stackup"], s0["vias"], limits, lef_sha) if lef is not None \
            else [r["name"] for r in (*stack, *vias)]
        suffix = "" if name == "met1-5" else ".full-stack"
        # 1. pads only: degenerate check (every strapped island at its pad voltage, zero droop)
        r0, f0, _ = run_case(outdir, f"pads-only{suffix}", s0, keep_response=not a.no_response)
        base = {"load_case": {"point": row["point"], "source": row["source"], "window": a.window,
                              "supply_v": supply_v, "status": "pads only, no loads"},
                "stack_scope": name, "partial": True,
                "scope_limit": ("li1/mcon omitted: cell-internal straps not in the network; met1-met5 grid only"
                                if name == "met1-5" else
                                "li1/mcon declared; no via cut counting, no device bodies, no R/C of the transistors")}
        summaries[f"pads-only{suffix}"] = summarize(f"pads-only{suffix}", r0, f0, base)
        (outdir / f"summary.pads-only{suffix}.json").write_text(json.dumps(summaries[f"pads-only{suffix}"], indent=2) + "\n")
        print(json.dumps({"case": f"pads-only{suffix}", "islands": r0["island_count"],
                          "unsolved": len(summaries[f"pads-only{suffix}"]["warnings_unsolved"]),
                          "nodes": r0["node_count"]}), flush=True)
        # 2. measured loads
        model, inst = build_loads(s0, r0, cur, a.window, a.sampler_placement)
        s1 = json.loads(json.dumps(s0))
        s1["current_model"] = model
        r1, f1, _ = run_case(outdir, f"measured-loads{suffix}", s1, keep_response=not a.no_response)
        rec = reconcile(r1, cur, a.window)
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
        extra = base | {
            "load_case": {"point": row["point"], "source": row["source"], "process": row["process"],
                          "temperature_c": row["temperature_c"], "supply_v": supply_v, "window": a.window,
                          "window_definition": table["windows"][a.window], "status": "measured loads, no digital load",
                          "report_sha256": row["report_sha256"], "netlist_sha256": row["netlist_sha256"],
                          "remote_job_id": row["remote_job_id"], "record_id": table["record_id"]},
            "measured_table": {"path": str(a.measured), "sha256": sha256_file(a.measured)},
            "loads": {"instances": inst, "sampler_placement": a.sampler_placement,
                      "ring_total_a": sum(cur[f"vddr{k}_{a.window}_a"] for k in (1, 2, 3, 4)),
                      "sampler_vdd_a": cur[f"vdd_{a.window}_a"],
                      "digital": {"modelled": False, "current_a": None,
                                  "reason": "no transistor-level digital current exists: the coupled deck's gate model "
                                            "has no supply connection (adc_bridge input current 0 A, dac_bridge driver "
                                            "charge 0 C); the W2 - W1 delta is the sampler's own duty/clock dependence"},
                      "ground_return": "every instance returns its current to vss"},
            "reconciliation": rec, "independent_checks": checks,
            "em_limits": None if lef is None else {
                "source": str(lef), "sha256": lef_sha, "open_pdks_pin": OPEN_PDKS_PIN,
                "pin_verified": OPEN_PDKS_PIN in lef.parts, "limits": limits,
                "conversion": "mA/um -> A/um and mA per via -> A, x 1e-3",
                "applicability": f"DCCURRENTDENSITY AVERAGE = Iavg_max at Tj = {next(iter(limits.values()))['tj_c']} C; "
                                 "conservative for Tj below that, NOT a pass at Tj = 125 C (no 125 C limit is published "
                                 "in the installed PDK)",
                "roles_without_limit": unchecked},
            "vdd_alias_note": f"VPWR/VGND are labels on the same conductors as vdd/vss ({ALIASES}); not requested",
        }
        summaries[f"measured-loads{suffix}"] = summarize(f"measured-loads{suffix}", r1, f1, extra)
        (outdir / f"summary.pads-only{suffix}.json").write_text(json.dumps(summaries[f"pads-only{suffix}"], indent=2) + "\n")
        (outdir / f"summary.measured-loads{suffix}.json").write_text(json.dumps(summaries[f"measured-loads{suffix}"], indent=2) + "\n")
        print(json.dumps({"case": f"measured-loads{suffix}", "point": row["point"], "window": a.window,
                          "worst_case_droop_mv": summaries[f"measured-loads{suffix}"]["worst_case_droop_mv"],
                          "em": summaries[f"measured-loads{suffix}"]["em_verdict"]["status"],
                          "islands": r1["island_count"],
                          "unsolved": len(summaries[f"measured-loads{suffix}"]["warnings_unsolved"])}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
