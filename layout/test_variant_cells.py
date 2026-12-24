#!/usr/bin/env python3
"""Unit tests for the issue #921 G+X candidate cells and their derivations.

Standalone script, following ``layout/test_compose_cell.py``'s "run it directly"
convention -- there is no pytest suite in this repository:

    python3 layout/test_variant_cells.py

Pure Python: no ``klt``, no KLayout, no PDK install, no GDS read -- except that
the one klayout-dependent extent check (``xor2_min.gds`` against ``xor2.gds``)
skips itself, reported as ``skip``, where python ``klayout`` is not importable
(a bare PR runner). The real composition, DRC, extraction and LVS run under the
pinned build in the PDK nightly (``compose-cell.py --check`` over every
``layout/*/cell.json``, the candidate directories included); what runs here is
everything that can rot without any of those noticing.

The candidate is built beside the committed cells precisely so that nothing
committed moves. That only holds if the candidate files really are "the base
plus the stated change", and each of them is a hand-maintained-looking file a
later edit could drift:

* ``design/candidates/xor2-min/*.spice`` must be the committed netlists with
  the eight ``.subckt xor2`` main-structure cards halved and nothing else --
  ``make.py`` derives them; a hand edit, or a committed-netlist change the
  candidate did not follow, is drift.
* ``layout/xor2_min``, ``layout/ro_array_core_min``, ``layout/sampler_core_min``
  and ``layout/pex-sampler-core-min`` must each be their base descriptor plus
  the counted substitutions ``layout/bin/variant-cells.py`` names. The JSON
  trees are diffed here path by path, so a substitution that silently stopped
  matching (or matched one occurrence too many) fails rather than producing a
  candidate that looks derived.
* ``xor2_min`` must keep every source/drain pad where ``xor2`` has it. Its
  parents declare ports on those pads by coordinate (``y`` at xor2-local
  (1.55, 13.0), the ``vdd``/``vss`` stubs) and route to them without looking
  inside the cell, so a pad that moved would leave a route landing on bare
  substrate while every count still matched. Checked from the committed
  ``klt gen`` responses and the two descriptors' origins.
* the candidate's extracted library must be the committed extraction with
  exactly the 24 XOR main-structure device cards halved and every wire kept
  in count, and its cards must carry the geometry the sizing study's
  ``gatex`` projection assumed -- except the interior-node perimeter, which
  the extraction shows sheds one width where the projection's rewrite shed
  two. That is what makes the measurement a measurement OF the projection,
  and it names the one device difference between them.
* the committed evidence must say what the README says: DRC clean, LVS
  matching with no errors, footprints identical to the base cells, the
  candidate's port aliases in agreement with its own LVS record, and the leaf
  LVS match shown non-vacuous by its negative controls.
"""

from __future__ import annotations

import collections
import functools
import json
import re
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_REPO_ROOT = _HERE.parent
sys.path.insert(0, str(_REPO_ROOT / "design"))
sys.path.insert(0, str(_REPO_ROOT / "sim" / "bin"))
sys.path.insert(0, str(_HERE / "bin"))
from _klt_common import BuildError  # noqa: E402
import _klt_common  # noqa: E402
from _test_check import Checker, load_entry_point  # noqa: E402
from loadmod import load_module  # noqa: E402
import _pex_aliases  # noqa: E402

_checker = Checker()
_check = _checker.check

variant_cells = load_entry_point(_HERE / "bin" / "variant-cells.py", "variant_cells")
candidate_make = load_entry_point(
    _REPO_ROOT / "design" / "candidates" / "xor2-min" / "make.py", "candidate_make")
study_gen = load_module("make_ts20u_requests", _REPO_ROOT / "sim" / "sampler-core-sizing-study" / "make-ts20u-requests.py")

_CANDIDATES = _REPO_ROOT / "design" / "candidates" / "xor2-min"


def _json(path: Path):
    return json.loads(path.read_text())


def tree_diff(base, candidate, path: str = "") -> dict[str, tuple]:
    """``path -> (base value, candidate value)`` for every leaf that differs."""
    if isinstance(base, dict) and isinstance(candidate, dict):
        out: dict[str, tuple] = {}
        for key in sorted(set(base) | set(candidate)):
            out.update(tree_diff(base.get(key), candidate.get(key), f"{path}/{key}"))
        return out
    if isinstance(base, list) and isinstance(candidate, list):
        if len(base) != len(candidate):
            return {path: (f"len {len(base)}", f"len {len(candidate)}")}
        out = {}
        for index, (a, b) in enumerate(zip(base, candidate)):
            out.update(tree_diff(a, b, f"{path}[{index}]"))
        return out
    return {} if base == candidate else {path: (base, candidate)}


def block_paths(spec: dict, block_id: str) -> dict[str, object]:
    """``{path: value}`` of every field of the stages' block *block_id*."""
    out: dict[str, object] = {}
    for s_index, stage in enumerate(spec["stages"]):
        for b_index, block in enumerate(stage["blocks"]):
            if block["id"] == block_id:
                for field in ("generator", "orientation"):
                    if field in block:
                        out[f"/stages[{s_index}]/blocks[{b_index}]/{field}"] = block[field]
                for key, value in (block.get("params") or {}).items():
                    out[f"/stages[{s_index}]/blocks[{b_index}]/params/{key}"] = value
                for key, value in (block.get("cell") or {}).items():
                    if key != "ports":
                        out[f"/stages[{s_index}]/blocks[{b_index}]/cell/{key}"] = value
    return out


def port_positions(cell_dir: Path, array: str) -> dict[str, tuple[float, float]]:
    """Global (x, y) of one array's ports, from its committed ``klt gen`` response and origin.

    ``klt gen-compose`` places a block by its origin and its orientation about
    that origin: ``none`` keeps local coordinates, ``mirror_y`` negates y,
    ``rotate_180`` negates both.
    """
    spec = _json(cell_dir / "cell.json")
    stage = spec["stages"][0]
    block = next(b for b in stage["blocks"] if b["id"] == array)
    origin = stage["placement"]["origins_um"][array]
    sign_y = -1.0 if block.get("orientation") in ("mirror_y", "rotate_180") else 1.0
    sign_x = -1.0 if block.get("orientation") == "rotate_180" else 1.0
    gen = _json(cell_dir / "gen" / f"{array}.gen.json")
    return {p["name"]: (round(origin["x"] + sign_x * p["x_um"], 6),
                        round(origin["y"] + sign_y * p["y_um"], 6))
            for p in gen["ports"]}


# ---------------------------------------------------------------- candidate libraries

def check_candidate_libraries() -> None:
    for name in candidate_make.SOURCES:
        committed = (_REPO_ROOT / "design" / f"{name}.spice").read_text()
        here = _CANDIDATES / f"{name}.spice"
        _check(f"{here.name}: the committed candidate library reproduces from design/{name}.spice",
               here.read_text() == candidate_make.render(name))
        body = "\n".join(committed.splitlines()[3:]) + "\n"
        halved, n = candidate_make.halve_xor2_main(body)
        _check(f"{name}.spice: exactly eight main-structure cards are rewritten", n == 8, n)
        old, new = body.splitlines(), halved.splitlines()
        _check(f"{name}.spice: the rewrite changes no line count", len(old) == len(new))
        changed = [(a, b) for a, b in zip(old, new) if a != b]
        _check(f"{name}.spice: exactly the 16 lines of those eight cards differ",
               len(changed) == 16, len(changed))
        start = next(i for i, line in enumerate(old) if line.startswith(".subckt xor2 "))
        end = next(i for i in range(start, len(old)) if old[i].lower().startswith(".ends"))
        _check(f"{name}.spice: every changed line lies inside .subckt xor2",
               all(a in old[start:end] for a, _ in changed))
        # each halved device is the committed minimum-width inverter, token for token
        # (make.py reads only the iA inverter of each flavour; both must agree here)
        cards = {m["inst"]: m for m in
                 (re.match(candidate_make._CARD.pattern.replace("(?:[1-4]|iA)", "(?:[1-4]|i[AB])"), line)
                  for line in new[start:end]) if m}
        _check(f"{name}.spice: carries 12 devices inside .subckt xor2", len(cards) == 12, sorted(cards))
        for dev, inverters in (("p", ("XMpiA", "XMpiB")), ("n", ("XMniA", "XMniB"))):
            for main in (f"XM{dev}1", f"XM{dev}2", f"XM{dev}3", f"XM{dev}4"):
                for inverter in inverters:
                    same = all(cards[main][k] == cards[inverter][k]
                               for k in candidate_make._GEOM + ("l",))
                    _check(f"{name}.spice: {main} carries {inverter}'s {dev}fet geometry", same,
                           {k: (cards[main][k], cards[inverter][k]) for k in candidate_make._GEOM})
                _check(f"{name}.spice: {main}'s card is the single-width minimum",
                       float(cards[main]["w"]) == candidate_make.XOR_MAIN[dev][1], cards[main]["w"])
    # refusal paths, each on a copy of the committed text
    body = "\n".join((_REPO_ROOT / "design" / "sampler_core.spice").read_text().splitlines()[3:]) + "\n"
    already = body.replace("XMp1 mid a vdd vdd sky130_fd_pr__pfet_01v8 L=0.15 W=1.68",
                           "XMp1 mid a vdd vdd sky130_fd_pr__pfet_01v8 L=0.15 W=0.84", 1)
    _checker.raises("a main-structure device not at its committed width is refused",
                    functools.partial(candidate_make.halve_xor2_main, already), "is not the 1.68",
                    exc_type=ValueError)
    missing = body.replace(".subckt xor2 ", ".subckt xor2x ", 1)
    _checker.raises("a netlist without .subckt xor2 is refused",
                    functools.partial(candidate_make.halve_xor2_main, missing), "found 0",
                    exc_type=ValueError)
    short = body.replace("XMp2 mid b vdd vdd", "XMp9 mid b vdd vdd", 1)
    _checker.raises("seven main-structure devices are refused",
                    functools.partial(candidate_make.halve_xor2_main, short), "rewrote 7",
                    exc_type=ValueError)
    # the inverter tokens are checked against the arithmetic, not trusted
    lines = body.splitlines()
    i = next(k for k, line in enumerate(lines) if line.startswith("XMniA "))
    lines[i] = lines[i].replace("pd=1.42", "pd=1.43")
    _checker.raises("an inverter card that disagrees with the halving is refused",
                    functools.partial(candidate_make.halve_xor2_main, "\n".join(lines) + "\n"),
                    "PD", exc_type=ValueError)
    _checker.raises("a committed netlist without design/netlist.py's header is refused",
                    functools.partial(candidate_make.candidate, "sampler_core", body),
                    "three-line header", exc_type=ValueError)
    _check("make.py --check passes on the committed tree", candidate_make.main(["--check"]) == 0)


# ---------------------------------------------------------------- descriptors

_XOR2_WIDTHS = {"mp13": (1.68, 0.84), "mp24": (1.68, 0.84), "mn34": (0.84, 0.42), "mn12": (0.84, 0.42)}
_XOR2_ORIGINS = {"mp13": (13.84, 13.42), "mp24": (13.84, 13.42), "mn34": (2.58, 2.79), "mn12": (2.58, 2.79)}


def check_xor2_min() -> None:
    base = _json(_HERE / "xor2" / "cell.json")
    cand = _json(_HERE / "xor2_min" / "cell.json")
    diff = tree_diff(base, cand)
    paths = {p for p in diff if not p.startswith("/_comment")}
    expected = {"/cell", "/lvs/reference"}
    expected |= {f"/stages[0]/blocks[{i}]/params/w_um" for i in range(4)}
    expected |= {f"/stages[0]/placement/origins_um/{block}/y" for block in _XOR2_WIDTHS}
    _check("xor2_min differs from xor2 only in its name, LVS reference, four widths and four origins",
           paths == expected, sorted(paths ^ expected))
    _check("xor2_min is named xor2_min", diff["/cell"] == ("xor2", "xor2_min"))
    _check("xor2_min's LVS reference is the candidate library",
           diff["/lvs/reference"] == ("design/ro_array_core.spice",
                                      "design/candidates/xor2-min/ro_array_core.spice"))
    for index, (block, (w_old, w_new)) in enumerate(_XOR2_WIDTHS.items()):
        _check(f"{block}: only its width changes, {w_old} -> {w_new}",
               diff[f"/stages[0]/blocks[{index}]/params/w_um"] == (w_old, w_new)
               and base["stages"][0]["blocks"][index]["id"] == block,
               diff[f"/stages[0]/blocks[{index}]/params/w_um"])
        y = diff[f"/stages[0]/placement/origins_um/{block}/y"]
        _check(f"{block}: its origin moves by the half-width it lost",
               y == _XOR2_ORIGINS[block] and abs(abs(y[0] - y[1]) - (w_old - w_new) / 2) < 1e-9, y)
    _check("every route, pin, block list and placement order is the committed one",
           all(tree_diff(a, b) == {} for a, b in (
               (s["connectivity"], t["connectivity"]) for s, t in zip(base["stages"], cand["stages"])))
           and all(s["pins"] == t["pins"] for s, t in zip(base["stages"], cand["stages"])))
    for block, _ in _XOR2_WIDTHS.items():
        a, b = block_paths(base, block), block_paths(cand, block)
        _check(f"{block}: flavour, length, fingers, orientation and cell name are unchanged",
               {k: v for k, v in a.items() if not k.endswith("/w_um")}
               == {k: v for k, v in b.items() if not k.endswith("/w_um")})
    # the note is prepended to the base comment, which survives whole
    note = cand["_comment"][:len(cand["_comment"]) - len(base["_comment"])]
    _check("the candidate note is prepended and the base comment follows unchanged",
           cand["_comment"][len(note):] == base["_comment"]
           and note[:2] == variant_cells._NOTE and note[2] == "layout/xor2/cell.json --")
    # pad invariance, from the committed klt gen responses
    for block, (w_old, w_new) in _XOR2_WIDTHS.items():
        a = port_positions(_HERE / "xor2", block)
        b = port_positions(_HERE / "xor2_min", block)
        _check(f"{block}: U0_S0, U0_D0 and U0_S1 keep their committed coordinates",
               all(a[p] == b[p] for p in ("U0_S0", "U0_D0", "U0_S1")),
               {p: (a[p], b[p]) for p in ("U0_S0", "U0_D0", "U0_S1")})
        lost = (w_old - w_new) / 2
        shift = -lost if block.startswith("mn") else lost   # the PMOS row is mirrored
        _check(f"{block}: each gate keeps its column and moves by the half-width lost",
               all(a[g][0] == b[g][0] and abs((b[g][1] - a[g][1]) - shift) < 1e-9
                   for g in ("U0_G0", "U0_G1")),
               {g: (a[g], b[g]) for g in ("U0_G0", "U0_G1")})


def _check_repoint(base: dict, cand: dict, label: str, cell: Path, *, block: str,
                   old: tuple[str, str], new: tuple[str, str], reference: tuple[str, str]) -> None:
    diff = tree_diff(base, cand)
    paths = {p for p in diff if not p.startswith("/_comment")}
    bp = {p for p in paths if "/cell/" in p}
    _check(f"{label}: differs from its base in its name, the {block} instance and the LVS reference",
           paths == {"/cell", "/lvs/reference"} | {p for p in bp}, sorted(paths))
    _check(f"{label}: is named {cell.name}", diff["/cell"] == (base["cell"], cell.name))
    _check(f"{label}: the LVS reference is the candidate library",
           diff["/lvs/reference"] == reference)
    _check(f"{label}: every {block} instance points at the candidate cell",
           {v for p, v in diff.items() if p.endswith("/gds_path")} == {(old[0], new[0])}
           and {v for p, v in diff.items() if p.endswith("/cell_name")} == {(old[1], new[1])}
           and all(p.endswith(("/gds_path", "/cell_name")) for p in bp)
           and sum(1 for p in bp if p.endswith("/gds_path"))
           == sum(1 for p in bp if p.endswith("/cell_name")), bp)
    note = cand["_comment"][:len(cand["_comment"]) - len(base["_comment"])]
    _check(f"{label}: the candidate note is prepended and the base comment follows unchanged",
           cand["_comment"][len(note):] == base["_comment"]
           and note[:2] == variant_cells._NOTE)


def check_repointed_cells() -> None:
    array_base, array_cand = _json(_HERE / "ro_array_core" / "cell.json"), _json(_HERE / "ro_array_core_min" / "cell.json")
    _check_repoint(
        array_base, array_cand, "ro_array_core_min", _HERE / "ro_array_core_min", block="xor2",
        old=("../xor2/xor2.gds", "xor2"), new=("../xor2_min/xor2_min.gds", "xor2_min"),
        reference=("design/ro_array_core.spice", "design/candidates/xor2-min/ro_array_core.spice"))
    _check("ro_array_core_min: all three xor2 instances are re-pointed",
           sum(1 for p in tree_diff(array_base, array_cand) if p.endswith("/gds_path")) == 3)
    core_base, core_cand = _json(_HERE / "sampler_core" / "cell.json"), _json(_HERE / "sampler_core_min" / "cell.json")
    _check_repoint(
        core_base, core_cand, "sampler_core_min", _HERE / "sampler_core_min", block="array",
        old=("../ro_array_core/ro_array_core.gds", "ro_array_core"),
        new=("../ro_array_core_min/ro_array_core_min.gds", "ro_array_core_min"),
        reference=("design/sampler_core.spice", "design/candidates/xor2-min/sampler_core.spice"))
    # every port the parents declare on the candidate cells is the committed declaration
    for stage in array_base["stages"]:
        for block in stage["blocks"]:
            if block["id"] in ("xa1", "xa2", "xa3"):
                twin = next(b for s in array_cand["stages"] for b in s["blocks"] if b["id"] == block["id"])
                _check(f"ro_array_core_min: {block['id']}'s declared xor2 ports are the committed ones",
                       block["cell"]["ports"] == twin["cell"]["ports"] and block["cell"]["ports"])
    for stage in core_base["stages"]:
        for block in stage["blocks"]:
            if block["id"] == "array":
                twin = next(b for s in core_cand["stages"] for b in s["blocks"] if b["id"] == "array")
                _check("sampler_core_min: the array instance is placed where the committed one is",
                       block["cell"]["ports"] == twin["cell"]["ports"])
    # the ports the array declares on xor2 sit where they always did: xor2_min's
    # footprint is xor2's -- in the compose responses, and in the GDS itself
    # where klayout is importable (the PDK nightly; skipped on a bare runner)
    frame = _json(_HERE / "xor2" / "compose.response.json")["bbox_um"]
    twin_frame = _json(_HERE / "xor2_min" / "compose.response.json")["bbox_um"]
    _check("xor2_min's composed frame equals xor2's", frame == twin_frame, (frame, twin_frame))
    try:
        db = _klt_common.klayout_db()
    except _klt_common.BuildError as exc:
        print(f"skip   xor2_min.gds / xor2.gds top-cell extents (no python klayout: {exc})")
    else:
        extents = []
        for cell in ("xor2", "xor2_min"):
            layout = db.Layout()
            layout.read(str(_HERE / cell / f"{cell}.gds"))
            box = layout.top_cell().bbox()
            extents.append((box.left, box.bottom, box.right, box.top))
        _check("xor2_min.gds's top-cell extent equals xor2.gds's, database unit for database unit",
               extents[0] == extents[1], extents)

    # the committed evidence says what the README says
    for cell, devices, nets in (("xor2_min", 12, 10), ("ro_array_core_min", 132, 96), ("sampler_core_min", 264, 152)):
        d = _HERE / cell
        drc, lvs, ext = _json(d / "drc.json"), _json(d / "lvs.json"), _json(d / "extract.json")
        _check(f"{cell}: klt drc clean, 0 violations", drc["status"] == "clean" and drc["violation_count"] == 0)
        _check(f"{cell}: klt lvs matches with no error",
               lvs["status"] == "match" and lvs["error_count"] == 0
               and lvs["counts"]["devices"] == {"layout": devices, "reference": devices, "matched": devices}
               and lvs["counts"]["nets"] == {"layout": nets, "reference": nets, "matched": nets},
               (lvs["status"], lvs["error_count"], lvs["counts"]))
        _check(f"{cell}: klt extract finds the design's {devices} devices on {nets} nets",
               ext["status"] == "extracted" and ext["device_count"] == devices and ext["net_count"] == nets)
        _check(f"{cell}: the only LVS mismatch is the documented flattening notice",
               lvs["mismatch_count"] == 1 and lvs["category_counts"] == {"topology.flattened": 1}
               or (cell == "xor2_min" and lvs["mismatch_count"] == 0), lvs.get("category_counts"))
        _check(f"{cell}: the LVS reference is the candidate library",
               f"Source: design/candidates/xor2-min/" in (d / f"{cell}.ref.spice").read_text().splitlines()[1])
    for base_cell, cell in (("xor2", "xor2_min"), ("ro_array_core", "ro_array_core_min"),
                            ("sampler_core", "sampler_core_min")):
        a = _json(_HERE / base_cell / "compose.response.json")["bbox_um"]
        b = _json(_HERE / cell / "compose.response.json")["bbox_um"]
        _check(f"{cell}: its composed footprint equals {base_cell}'s", a == b, (a, b))
    ctl = _json(_HERE / "xor2_min" / "lvs-negative-control.json")
    _check("xor2_min: the leaf LVS match is shown non-vacuous (both controls mismatch, positive reproduces)",
           ctl["all_controls_detected"] and ctl["positive_control_reproduces_baseline"]
           and all(c["detected"] and c["status"] == "mismatch" for c in ctl["controls"].values())
           and set(ctl["controls"]) == {"width", "topology"})
    width = ctl["controls"]["width"]
    _check("xor2_min: the committed unhalved library mismatches on device count (widths are compared)",
           width["counts"]["devices"]["matched"] == 0 and "device.unmatched" in width["mismatch_categories"],
           width)


def check_pex_descriptor() -> None:
    base = _json(_HERE / "pex-sampler-core" / "pex.json")
    cand = _json(_HERE / "pex-sampler-core-min" / "pex.json")
    diff = tree_diff(base, cand)
    paths = {p for p in diff if not p.startswith("/_comment")}
    _check("the candidate PEX descriptor differs from the committed one in library, cell name and GDS only",
           paths == {"/library", "/cells[0]/name", "/cells[0]/gds"}, sorted(paths))
    _check("the candidate PEX descriptor's GDS is sampler_core_min",
           diff["/cells[0]/gds"] == ("../sampler_core/sampler_core.gds",
                                     "../sampler_core_min/sampler_core_min.gds"))
    _check("the candidate PEX descriptor keeps the committed net_aliases verbatim",
           base["cells"][0]["net_aliases"] == cand["cells"][0]["net_aliases"]
           and len(cand["cells"][0]["net_aliases"]) == 42)
    _check("the candidate PEX descriptor's library is sampler_core_min_pex.spice",
           diff["/library"] == ("sampler_core_pex.spice", "sampler_core_min_pex.spice")
           and (diff["/cells[0]/name"][1] == "sampler_core_min_pex"))
    descriptor = _HERE / "pex-sampler-core-min" / "pex.json"
    _check("every port alias agrees with layout/sampler_core_min/lvs.json",
           _pex_aliases.descriptor_disagreements(descriptor) == [],
           _pex_aliases.descriptor_disagreements(descriptor))
    # the extraction is the committed one with 24 cards halved and every wire kept in count
    base_lib = (_HERE / "pex-sampler-core" / "sampler_core_pex.spice").read_text()
    cand_lib = (_HERE / "pex-sampler-core-min" / "sampler_core_min_pex.spice").read_text()
    projected, n = study_gen.pex_resize(base_lib)
    _check("the study's projection rewrote 24 cards of the committed library", n == 24, n)

    device = re.compile(r"^(?P<inst>Xn\d+) .* sky130_fd_pr__(?P<dev>[pn])fet_01v8 L=(?P<l>\S+) W=(?P<w>\S+) "
                        r"AS=(?P<as>\S+) AD=(?P<ad>\S+) PS=(?P<ps>\S+) PD=(?P<pd>\S+)$")

    def cards(text: str) -> dict[str, tuple]:
        return {m["inst"]: (m["dev"], m["l"], float(m["w"]), float(m["as"]), float(m["ad"]),
                            float(m["ps"]), float(m["pd"]))
                for m in map(device.match, text.splitlines()) if m}

    c_base, c_cand, c_proj = cards(base_lib), cards(cand_lib), cards(projected)
    _check("both extractions and the projection name the same 264 devices in the same order",
           list(c_base) == list(c_cand) == list(c_proj) and len(c_base) == 264)
    _check("every card's flavour, length, width and both junction areas are exactly the projection's",
           all(c_cand[k][:5] == c_proj[k][:5] for k in c_cand),
           {k: (c_cand[k], c_proj[k]) for k in c_cand if c_cand[k][:5] != c_proj[k][:5]})
    rewritten = [k for k in c_base if c_base[k] != c_proj[k]]
    _check("exactly the 24 XOR main-structure cards are the rewritten ones: 12 pfet, 12 nfet",
           len(rewritten) == 24
           and collections.Counter(c_base[k][0] for k in rewritten) == {"n": 12, "p": 12}
           and {c_base[k][2] for k in rewritten} == {1.68, 0.84}
           and {c_cand[k][2] for k in rewritten} == {0.84, 0.42}, rewritten)
    # A series pair's interior (shared) node is the smaller junction. It has one
    # long side abutting a gate, which the extractor does not count, so its
    # perimeter follows ONE width: the extraction sheds W_min where the
    # projection's rewrite shed two. That is the one device difference between
    # the measured circuit and the projected one -- more interior-node sidewall.
    def sides(card: tuple) -> tuple[int, int]:
        """(interior, outer) perimeter indices: the interior node has the smaller area."""
        return (5, 6) if card[3] < card[4] else (6, 5)

    _check("every rewritten card's outer-node perimeter is the projection's",
           all(c_cand[k][sides(c_cand[k])[1]] == c_proj[k][sides(c_cand[k])[1]]
               for k in rewritten))
    _check("every rewritten card's interior-node perimeter sheds one width (the projection shed two)",
           all(abs((c_cand[k][sides(c_cand[k])[0]] - c_proj[k][sides(c_cand[k])[0]]) - c_cand[k][2]) < 1e-9
               and abs((c_base[k][sides(c_cand[k])[0]] - c_cand[k][sides(c_cand[k])[0]]) - c_cand[k][2]) < 1e-9
               for k in rewritten),
           {k: (c_base[k], c_proj[k], c_cand[k]) for k in rewritten[:2]})
    _check("the other 240 cards are identical to the committed extraction's",
           all(c_cand[k] == c_base[k] for k in c_cand if k not in rewritten))
    counts = lambda text: {  # noqa: E731
        "devices": sum(1 for l in text.splitlines() if l.startswith("X")),
        "R": sum(1 for l in text.splitlines() if re.match(r"^R\S*\s", l)),
        "C": sum(1 for l in text.splitlines() if re.match(r"^C(?!c)\S*\s", l)),
        "Cc": sum(1 for l in text.splitlines() if re.match(r"^Cc\S*\s", l)),
    }
    _check("every wire is kept in count: 264 devices, 1057 R, 146 C and 98 coupling caps in both",
           counts(base_lib) == counts(cand_lib) == {"devices": 264, "R": 1057, "C": 146, "Cc": 98},
           (counts(base_lib), counts(cand_lib)))


def check_drift_and_cli() -> None:
    for candidate in variant_cells.DERIVED:
        _check(f"{candidate.as_posix()}: the committed candidate descriptor reproduces from its base",
               ( _REPO_ROOT / candidate).read_text() == variant_cells.derive(candidate))
    _check("variant-cells.py --check passes on the committed tree", variant_cells.main(["--check"]) == 0)
    base = (_REPO_ROOT / "layout" / "xor2" / "cell.json").read_text()
    _checker.raises("a base descriptor that no longer carries a counted substitution is refused",
                    functools.partial(variant_cells.xor2_min, base.replace('"w_um": 1.68', '"w_um": 1.5')),
                    "expected 2 occurrence(s) of '\"w_um\": 1.68', found 0", exc_type=ValueError)
    _checker.raises("a base descriptor that carries one substitution too many is refused",
                    functools.partial(variant_cells.xor2_min, base + '"w_um": 1.68'),
                    "found 3", exc_type=ValueError)
    _checker.raises("a base descriptor with no top-level _comment is refused",
                    functools.partial(variant_cells.sampler_core_min,
                                      base.replace('\n  "_comment": [\n', '\n', 1)),
                    "found 0", exc_type=ValueError)


def main() -> int:
    check_candidate_libraries()
    check_xor2_min()
    check_repointed_cells()
    check_pex_descriptor()
    check_drift_and_cli()
    return _checker.summary("layout/test_variant_cells.py")


if __name__ == "__main__":
    sys.exit(main())
