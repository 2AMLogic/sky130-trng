#!/usr/bin/env python3
"""Mint the #308 record: whole-block measured currents, active power, static IR, EM.

Assembles an append-only record and Markdown companion from the selected
IR inputs. Verified copies of those inputs accompany the record in
``<record-id>.inputs/``, including the distributed W1 response:

* the 12-point coupled matrix's measured supply currents
  (``ir/measured-currents.json``, from record ``20261201-034131-ca14b027``'s
  fleet reports) and complete Ts = 20 us measurements when available;
* the gate-model supply-current check (``ir/bridge-check.json``);
* the routed digital netlist's Liberty leakage (``ir/digital-leakage.py``);
* the ``klt power`` results: ``summary.measured-loads.json`` (met1-met5,
  distributed sampler), ``summary.measured-loads.port.json``,
  ``summary.pads-only.measured.json``, and the full-stack
  (li1 + mcon) pads-only census and optional loaded solution;
* the GDS contacts of the pad-less ``vdd`` islands (``ir/island-contacts.json``).

Usage: record-308.py [--out-dir DIR]   (writes nothing if a required input is missing)
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "layout" / "bin"))
from _hashing import sha256_bytes, sha256_file, sha256_text  # noqa: E402

BLOCK = REPO / "sim" / "post-layout-whole-block"
IR = BLOCK / "ir"
sys.path.insert(0, str(BLOCK))
sys.path.insert(0, str(REPO / "sim/bin"))
from active_power import COUPLED_MATRIX_RECORD, grade
from evidence_paths import redact_sim_metadata
from evidence_record import RESERVED_RECORD_KEYS, mint_record
from pvt_deck_map import deck_row, matrix_points
from replay_equal import replay_equal

SUPERSEDES = "20261228-111010-0ed194c7"
SOURCE_RECORD = BLOCK / "records" / COUPLED_MATRIX_RECORD
TARGET_UW = 500.0
# Only scenarios consumed by this reduction can become record artifacts.
# ``digital`` names the per-instance ESTIMATE digital load placed beside the
# analog ones (None = no digital load); ``optional`` scenarios may be absent.
SCENARIOS = {
    "measured-loads": {"stack": "met1-5", "window": "w1", "placement": "distributed", "digital": None},
    "measured-loads.port": {"stack": "met1-5", "window": "w1", "placement": "port", "digital": None},
    "measured-loads.w2": {"stack": "met1-5", "window": "w2", "placement": "distributed", "digital": None},
    "measured-loads.digital-leakage": {"stack": "met1-5", "window": "w1", "placement": "distributed", "digital": "leakage"},
    "measured-loads.digital-leakage-switching": {"stack": "met1-5", "window": "w1", "placement": "distributed",
                                                  "digital": "leakage+switching"},
    "pads-only.measured": {"stack": "met1-5", "window": None, "placement": None, "digital": None},
    "pads-only.full-stack": {"stack": "full", "window": None, "placement": None, "digital": None},
    "measured-loads.full-stack": {"stack": "full", "window": "w1", "placement": "distributed", "digital": None,
                                  "optional": True},
    "measured-loads.digital-leakage.full-stack": {"stack": "full", "window": "w1", "placement": "distributed",
                                                  "digital": "leakage", "optional": True},
    "measured-loads.digital-leakage-switching.full-stack": {"stack": "full", "window": "w1", "placement": "distributed",
                                                            "digital": "leakage+switching", "optional": True},
}
DIGITAL_FILE = "digital-loads.json"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, IR / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def check_scenario(R, table: dict, summary: dict, ir_dir: Path, case: str, stack: str,
                   window: str | None = None, placement: str | None = None, digital: str | None = None) -> None:
    """Refuse a solver result that is not the scenario its record field names.

    Hash checks alone accept one genuine summary copied over another. Pads-only
    cases carry no load window or placement (both ``None``).
    """
    def require(ok: bool, what: str) -> None:
        if not ok:
            raise ValueError(f"expected the {case} solver result: {what} differs")

    load = summary["load_case"]
    require(summary["case"] == case, "case")
    require(summary["stack_scope"] == stack, "stack scope")
    require(summary["spec"]["path"] == f"spec.{case}.json", "spec path")
    row = R.select_point(table, None, window or "w1")
    require(load["point"] == row["point"], "load point")
    spec = json.loads((ir_dir / summary["spec"]["path"]).read_text())
    if window is None:
        require("loads" not in summary and "current_model" not in spec, "pads-only load model")
        return
    require(load["window"] == window, "window")
    limits = summary["em_limits"]
    declared = limits["limits"] if limits else {}
    missing = []
    for role in (*spec["stackup"], *spec["vias"]):
        name = role["name"]
        current_limit = role.get("current_limit_a_per_um", role.get("current_limit_a"))
        require(current_limit == declared.get(name, {}).get("limit"), f"{name} EM limit")
        if current_limit is None:
            missing.append(name)
    if limits:
        require(set(missing) == set(limits["roles_without_limit"]), "unchecked EM roles")
    em = summary["em_verdict"]
    layers = em.get("coverage_by_layer")
    if layers:
        require(sum(v["checked"] for v in layers.values()) == em["checked_edge_count"], "EM checked edges")
        skipped = {}
        for layer in layers.values():
            for reason, count in layer["skipped"].items():
                skipped[reason] = skipped.get(reason, 0) + count
        require(skipped == em["unchecked_reasons"] and sum(skipped.values()) == em["unchecked_edge_count"],
                "EM skipped edges")
    loads = summary["loads"]
    require(loads["sampler_placement"] == placement, "sampler placement")
    taps = ["port"] if placement == "port" else [f"{j:02d}" for j in range(16)]
    sampler = [f"sampler_{window}_{t}" for t in taps]
    cur = R.validate_load_row(row)
    want = [cur[f"vddr{k}_{window}_a"] for k in (1, 2, 3, 4)]
    want += [cur[f"vdd_{window}_a"] / len(sampler)] * len(sampler)
    analog = [f"ring{k}_{window}" for k in (1, 2, 3, 4)] + sampler
    model = spec["current_model"]["instances"]
    if digital is None:
        require(model == loads["instances"], "spec load instances")
        require([i["name"] for i in loads["instances"]] == analog, "load instance names")
        require(loads["digital"]["modelled"] is False, "no digital load")
        require(replay_equal([i["current_a"] for i in loads["instances"]], want), "load currents")
        return
    rows, doc = digital_rows(ir_dir, R, digital, row)
    placed = model[len(analog):]
    require(model[:len(analog)] == loads["instances"], "spec load instances")
    require(len(model) == len(analog) + loads["digital"]["instance_count"], "digital instance count")
    require([i["name"] for i in model] == analog + [r["name"] for r in rows], "load instance names")
    require(loads["digital"]["modelled"] is True and loads["digital"]["mode"] == digital, "digital load mode")
    require(loads["digital"]["source"]["sha256"] == sha256_file(ir_dir / DIGITAL_FILE), "digital loads source hash")
    require(loads["digital"]["measured"] is False and loads["digital"]["enters_measured_sum"] is False, "digital level")
    require(replay_equal([i["current_a"] for i in model[:len(analog)]], want), "analog load currents")
    require(replay_equal([i["current_a"] for i in placed], [r["current_a"] for r in rows]), "digital load currents")
    require([{"name": i["name"], "x_um": i["x_um"], "y_um": i["y_um"], "current_a": i["current_a"],
              "supply_net": i["supply_net"], "ground_net": i["ground_net"]} for i in placed] == rows, "digital rows")
    require(replay_equal(loads["digital"]["current_a"], sum(r["current_a"] for r in rows)), "digital total")
    require(loads["digital"]["level"] == doc["level"], "digital level text")
    require(replay_equal(loads["digital"]["correspondence"], doc["correspondence"]), "digital correspondence")


def contact_file(ir_dir: Path) -> Path:
    path = ir_dir / "island-contacts.json"
    return path if path.exists() else ir_dir / "island-classification.json"


def digital_rows(ir_dir: Path, R, mode: str, point: dict) -> tuple[list[dict], dict]:
    """The per-instance digital rows of the committed ``digital-loads.json``
    for ``mode`` at ``point`` (the producer's own validation), with the file."""
    doc = json.loads((ir_dir / DIGITAL_FILE).read_text())
    return R.digital_load_rows(doc, mode, point), doc


def input_files(ir_dir: Path):
    yield contact_file(ir_dir)
    for name in ("measured-currents.json", "bridge-check.json", DIGITAL_FILE):
        if name == DIGITAL_FILE and not (ir_dir / name).exists():
            continue
        yield ir_dir / name
    period = ir_dir / "active-period.json"
    if period.exists():
        yield period
    for case, scenario in SCENARIOS.items():
        summary = ir_dir / f"summary.{case}.json"
        if scenario.get("optional") and not summary.exists():
            continue
        yield summary
        yield ir_dir / f"spec.{case}.json"
        response = ir_dir / f"response.{case}.json.gz"
        if case == "measured-loads" or response.exists():
            yield response


def verify_period_circuits(periods: list, source_record: dict, grid_dir: Path | None) -> None:
    if not periods:
        return
    matrix = source_record["reduction"]
    corners = {(p["process"], p["temperature_c"], p["vdd_v"]): p for p in matrix["points"]}
    grid_hashes = {s["dir"]: s["netlist_sha256"] for s in matrix["sources"]}
    active = _load("active-period")
    with tempfile.TemporaryDirectory() as tmp:
        if grid_dir is None:
            grid_dir = Path(tmp)
            subprocess.run([sys.executable, str(BLOCK / "make-requests.py"), str(grid_dir),
                            "--set", "grid", "--libs-ref", str(_load("digital-leakage").DEFAULT_LIBS)],
                           check=True, stdout=subprocess.DEVNULL)
        for point in periods:
            corner = corners[point["process"], point["temp_c"], point["vdd_v"]]
            name = corner["source"]
            grid = active.read_grid(grid_dir / name, matrix, point.get("active_deck_sha256"))
            if grid.coupled_sha256 != grid_hashes[name]:
                raise ValueError(f"{name}: grid differs from the coupled deck recorded by #307")
            if (point.get("source") != name
                    or point.get("regenerated_grid_deck_sha256") != sha256_bytes(grid.source)
                    or point.get("active_deck_sha256") != sha256_text(active.active_deck(grid.source))):
                raise ValueError(f"{name}: full-period circuit differs from the expected coupled deck")
            evidence = point.get("run_evidence")
            if not isinstance(evidence, dict) or not point.get("attempt_id"):
                raise ValueError(f"{name}: missing completed-run evidence")
            request = active.period_request(grid, point.get("step_ps"), point["attempt_id"],
                                            json.loads(evidence["request"]).get("backend", "local"))
            observed = active.observation(grid, request, evidence, matrix)
            for field, value in observed.items():
                if field in ("phase_power_uw", "w1_power_uw", "w1_power_uw_307") and replay_equal(point.get(field), value):
                    continue
                if point.get(field) != value:
                    raise ValueError(f"{name}: {field} differs from the completed run")
            if point.keys() != observed.keys() | {"run_evidence"}:
                raise ValueError(f"{name}: unexpected fields in the full-period observation")


def check_current_matrix(R, table: dict, source: dict) -> None:
    """Verify the report export before ranking loads or claiming matrix coverage."""
    matrix = source["reduction"]
    corners = {p["source"]: p for p in matrix["points"]}
    sources = {s["dir"]: s for s in matrix["sources"]}
    rows = table["points"]
    if (table["record_id"] != source["record_id"] or len(rows) != len(corners)
            or {row["source"] for row in rows} != corners.keys()):
        raise ValueError("measured currents must cover every #307 point exactly once")

    # #307 retains all ten supply currents. Its reduction omits the ground
    # return and charge integrals. For those, use the report-verified export
    # pinned in the first append-only #308 record.
    original = json.loads((BLOCK / "records/20261227-184643-c40df406.json").read_text())
    capture = R.MEASURED.read_bytes()
    if sha256_bytes(capture) != original["reduction"]["inputs"]["measured_currents_json_sha256"]:
        raise ValueError("original #307 report export digest differs from its record")
    reference = json.loads(capture)
    measured = {r["source"]: r for r in reference["points"]}
    if {k: v for k, v in table.items() if k != "points"} != {
            k: v for k, v in reference.items() if k != "points"}:
        raise ValueError("measured current table metadata differs from the #307 export")

    for row in rows:
        name = row["source"]
        point, archive, exported = corners[name], sources[name], measured[name]
        if (any(row[k] != point[k] for k in ("point", "process", "temperature_c", "vdd_v", "status"))
                or row["report_sha256"] != archive["report_sha256"]
                or row["netlist_sha256"] != archive["netlist_sha256"]
                or row["remote_job_id"] != exported["remote_job_id"]):
            raise ValueError(f"{name}: measured row differs from #307 corner or source")
        cur = R.validate_load_row(row)
        for window in ("w1", "w2"):
            values = [cur[f"{rail}_{window}_a"] for rail in R.SUPPLIES]
            expected = [point["power"]["currents_a"][rail][window + "_a"] for rail in R.SUPPLIES]
            total = sum(values)
            if (values != expected or not replay_equal(row[f"sum_{window}_a"], total)
                    or not replay_equal(row[f"p_{window}_w"], total * point["vdd_v"])):
                raise ValueError(f"{name}: {window} rail measurements or totals differ from #307")
        if (cur["vss_w2_return_a"] != exported["currents"]["vss_w2_return_a"]
                or row["charge_w2_c"] != exported["charge_w2_c"]
                or row["return_minus_sum_w2_a"] != cur["vss_w2_return_a"] - row["sum_w2_a"]):
            raise ValueError(f"{name}: return or charge differs from the #307 report export")


def read_scenarios(R, table: dict, ir_dir: Path, digests: dict, gds_sha: str) -> dict:
    summaries = {}
    for case, scenario in SCENARIOS.items():
        path = ir_dir / f"summary.{case}.json"
        if scenario.get("optional") and not path.exists():
            continue
        summary = json.loads(path.read_text())
        check_scenario(R, table, summary, ir_dir, case, scenario["stack"], scenario["window"], scenario["placement"],
                       scenario["digital"])
        if window := scenario["window"]:
            if summary["measured_table"]["sha256"] != digests["measured-currents.json"]:
                raise ValueError(f"{case}: solver used a different current table")
            # Archived summaries can predate the measured/modelled residual split.
            # Reduce the solver's attached currents against the validated loads.
            cur = R.validate_load_row(R.select_point(table, summary["load_case"]["point"], window))
            digital_a = summary["loads"]["digital"]["current_a"] if scenario["digital"] else 0.0
            summary["reconciliation"] = R.reconcile(summary, cur, window, digital_a)
        spec_sha = digests[summary["spec"]["path"]]
        if spec_sha != summary["spec"]["sha256"]:
            raise ValueError(f"{case}: solver spec hash mismatch")
        if (summary["gds_sha256"] != gds_sha or summary["input_content_hash"] != "sha256:" + gds_sha
                or summary["top"] != "trng_whole"):
            raise ValueError(f"{case}: solver layout mismatch")
        response = ir_dir / f"response.{case}.json.gz"
        if "response_sha256" in summary and summary["response_sha256"] != digests.get(response.name):
            raise ValueError(f"{case}: retained response differs from the solve")
        if response.name in digests:
            with gzip.open(response, "rt") as f:
                raw = json.load(f)
            R.check_response(raw, spec_sha, gds_sha)
            if raw.get("file") != str(R.GDS.relative_to(REPO)) or raw.get("spec") != summary["spec"]["path"]:
                raise ValueError(f"{case}: response must use public GDS and spec paths")
            if (raw["worst_case_droop_mv"] != summary["worst_case_droop_mv"]
                    or raw["provenance"]["klt_version"] != summary["klt_version"]
                    or raw["provenance"]["klayout_version"] != summary["klayout_version"]):
                raise ValueError(f"{case}: solver response differs from summary")
            # Earlier summaries lack the reason histogram and the full list
            # of failures. Check their previews against the retained response.
            replayed_em = R.em_summary(raw)
            saved_em = summary["em_verdict"]
            for saved, actual in zip(saved_em["nets"], replayed_em["nets"]):
                saved.setdefault("failing_edges", actual["failing_edges"])
            if (sum(replayed_em["unchecked_reasons"].values()) != replayed_em["unchecked_edge_count"]
                    or not replay_equal(R.em_utilization(raw), summary["em_utilization"])
                    or not all(replayed_em[k] == v for k, v in saved_em.items())):
                raise ValueError(f"{case}: EM verdict differs from retained response")
            summary["em_verdict"] = replayed_em
            del raw
        summaries[case] = summary
    check_comparable_specs(summaries, ir_dir)
    return summaries


def check_comparable_specs(summaries: dict, ir_dir: Path) -> None:
    """A digital delta is attributed to the digital load only, so each loaded
    spec must otherwise be its baseline's: same stack, vias, pads, and analog
    instance positions, nets and currents. Solver budgets may differ (an
    unconverged side is withheld by ``compare``)."""
    keys = ("stack", "window", "placement")
    for case, config in SCENARIOS.items():
        if config["digital"] is None or case not in summaries:
            continue
        base = next((c for c, b in SCENARIOS.items() if c in summaries and b["digital"] is None
                     and all(b[k] == config[k] for k in keys)), None)
        if base is None:
            continue
        specs = [json.loads((ir_dir / f"spec.{c}.json").read_text()) for c in (base, case)]
        count = len(specs[0]["current_model"]["instances"])
        for spec in specs:
            spec.pop("max_ir_iterations", None)
            spec.pop("max_decomposition_cells", None)
            spec["current_model"]["instances"] = spec["current_model"]["instances"][:count]
        differs = sorted(k for k in specs[0].keys() | specs[1].keys()
                         if not replay_equal(specs[0].get(k), specs[1].get(k)))
        if differs:
            raise ValueError(f"{case}: {', '.join(differs)} differ from the baseline {base}; "
                             "the difference would not be the digital load's effect")


def full_stack_em_note(summary: dict) -> str:
    """Describe this solve's checked and skipped edges, including partial convergence."""
    em = summary["em_verdict"]
    counts = em.get("coverage_by_layer", {})
    notes = [f"`{summary['case']}` reported **{em['status']}** with {em['checked_edge_count']} edges checked, "
             f"{em['fail_count']} failed and {em['unchecked_edge_count']} unchecked."]
    for role in ("li1", "mcon"):
        if role not in counts:
            notes.append(f"Edge counts for {role} are unavailable.")
            continue
        layer = counts[role]
        skipped = layer["skipped"]
        reasons = ", ".join(f"{n} {reason.replace('_', ' ')}" for reason, n in sorted(skipped.items()))
        detail = f"{role} had {layer['checked']} checked and {sum(skipped.values())} skipped"
        if reasons:
            detail += f" ({reasons})"
        if layer["checked"]:
            limit = summary["em_limits"]["limits"][role]
            unit = limit["unit"].replace("_per_via", " per via")
            detail += f" using the {limit['average']:g} {unit} limit at Tj = {limit['tj_c']:g} C"
        notes.append(detail + ".")
    return " ".join(notes)


def scenario_em(summary: dict) -> dict:
    """Keep solver coverage and every failing edge even without the raw response."""
    em = summary["em_verdict"]
    failures = [edge for net in em["nets"] for edge in net.get("failing_edges", [])]
    if len(failures) != em["fail_count"]:
        raise ValueError(f"{summary['case']}: incomplete EM failure list")
    return {"status": em["status"], "checked_edge_count": em["checked_edge_count"],
            "unchecked_edge_count": em["unchecked_edge_count"], "fail_count": em["fail_count"],
            "unchecked_reasons": em.get("unchecked_reasons"), "coverage_by_layer": em.get("coverage_by_layer"),
            "failing_edges": failures,
            "worst_edge": em["worst_case"], "utilization_by_net": summary["em_utilization"]}


def short_git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True).stdout.strip()


def period_method(point):
    transient = point["transient"]
    return f"{point['backend']} ({transient['kind']} {transient['args']})"


def island_coverage(nets: list[dict]) -> str:
    islands = [i for net in nets for i in net["islands"]]
    reasons = sorted({i["unsolved_reason"] or "unknown" for i in islands
                      if not i["solved"] or i["unsolved_reason"]})
    solved = sum(i["solved"] is True and not i["unsolved_reason"] for i in islands)
    detail = f" ({', '.join(reasons)})" if reasons else ""
    return f"{solved}/{len(islands)} islands solved{detail}"


def loaded_coverage(summaries: dict) -> str:
    """Report each W1 distributed load case, including absent optional solves."""
    stacks = []
    for stack, title in (("met1-5", "met1-met5"), ("full", "li1+mcon")):
        cases = []
        for case, config in SCENARIOS.items():
            if (config["stack"], config["window"], config["placement"]) != (stack, "w1", "distributed"):
                continue
            status = island_coverage(summaries[case]["ir_drop_nets"]) if case in summaries else "not run"
            cases.append(f"{config['digital'] or 'analog only'} {status}")
        stacks.append(f"{title} ({', '.join(cases)})")
    return ". ".join(stacks)


def build(record_id: str | None = None, ts: str | None = None, ir_dir: Path = IR,
          grid_dir: Path | None = None) -> dict:
    R = _load("run-ir")
    table = json.loads((ir_dir / "measured-currents.json").read_text())
    src = json.loads(SOURCE_RECORD.read_text())
    period_file = ir_dir / "active-period.json"
    periods = json.loads(period_file.read_text()) if period_file.exists() else []
    if not isinstance(periods, list):
        raise ValueError("expected a list of full-period power measurements")
    verify_period_circuits(periods, src, grid_dir)
    verdict, detail, covered = grade(periods, TARGET_UW)
    if len(covered) != len(periods):
        raise ValueError("invalid full-period power measurement")

    # The public measurement evidence is preserved in the active-period.json input.
    for point in periods:
        point.pop("run_evidence")

    check_current_matrix(R, table, src)
    bridge = json.loads((ir_dir / "bridge-check.json").read_text())
    _load("bridge-check").check_output_probe(bridge)
    contacts = contact_file(ir_dir)
    islands = json.loads(contacts.read_text())
    if any("mcon_centers_um" not in tie for tie in islands["islands"]):
        raise ValueError("window-only contact census: rerun island-classify.py for this GDS")
    digests = {p.name: sha256_file(p) for p in input_files(ir_dir)}
    gds_sha = sha256_file(R.GDS)
    summaries = read_scenarios(R, table, ir_dir, digests, gds_sha)
    dist = summaries["measured-loads"]
    port = summaries["measured-loads.port"]
    w2 = summaries["measured-loads.w2"]
    pads = summaries["pads-only.measured"]
    full_pads = summaries["pads-only.full-stack"]
    _load("island-classify").verify_saved(islands, pads, full_pads, digests)
    full_loads = summaries.get("measured-loads.full-stack")
    full_digital = {mode: summaries.get(f"measured-loads.digital-{mode}.full-stack") for mode in ("leakage", "leakage-switching")}
    full_coverage = [full_stack_em_note(s) for s in (full_loads, *full_digital.values()) if s is not None]
    limits = dist["em_limits"]

    leak = json.loads(subprocess.run([sys.executable, str(IR / "digital-leakage.py")], capture_output=True, text=True, check=True).stdout)
    switching = json.loads(subprocess.run([sys.executable, str(IR / "digital-switching.py")], capture_output=True, text=True, check=True).stdout)
    if switching["netlist_sha256"] != leak["netlist_sha256"]:
        raise ValueError("digital leakage and switching estimates read different routed netlists")
    with gzip.open(BLOCK / "trng_whole.sim.spice.gz", "rb") as f:
        flat_sha = sha256_bytes(f.read())

    # The per-instance digital loads are re-derived at mint time and must equal
    # the file every digital scenario placed; their per-view totals must equal
    # the two estimates above (leakage summed per cell, switching priced per net).
    digital_doc = json.loads((ir_dir / DIGITAL_FILE).read_text())
    rebuilt = subprocess.run([sys.executable, str(IR / "digital-loads.py"), "--require-gds-check"],
                             capture_output=True, text=True, check=True).stdout
    if not replay_equal(json.loads(rebuilt), digital_doc):
        raise ValueError("digital-loads.json differs from a fresh digital-loads.py run; regenerate it")
    worst = R.select_point(table, None, "w1")
    if digital_doc["point"] != worst["point"]:
        raise ValueError("digital loads were not derived for the worst-current point")
    view = digital_doc["view"]["liberty_corner"]
    lib = leak["views"][view]
    views_agree = all(replay_equal({k: digital_doc["leakage"]["views"][v][k] for k in ("liberty_sha256", "leakage_nw",
                                                                                        "temperature_c", "vdd_v")},
                                   {k: leak["views"][v][k] for k in ("liberty_sha256", "leakage_nw", "temperature_c", "vdd_v")})
                      for v in leak["views"]) and set(digital_doc["leakage"]["views"]) == set(leak["views"])
    if (not views_agree
            or not replay_equal(digital_doc["totals_a"]["leakage"], lib["leakage_nw"] * 1e-9 / lib["vdd_v"])
            or not replay_equal(digital_doc["switching"]["selected_view"]["power_uw"], switching["views"][view]["power_uw"])
            or digital_doc["switching"]["testbench_sha256"] != switching["testbench_sha256"]
            or digital_doc["sources"]["routed_netlist"]["sha256"] != leak["netlist_sha256"]
            or digital_doc["placement"]["verification"]["gds"]["status"] != "verified"
            or digital_doc["sources"]["gds"]["sha256"] != gds_sha
            or any(digital_doc["sources"][k]["sha256"] != sha256_file(REPO / digital_doc["sources"][k]["path"])
                   for k in ("def", "interface", "floorplan"))):
        raise ValueError("digital-loads.json does not agree with the leakage and switching estimates, the GDS or its sources")
    for s in summaries.values():
        if s.get("loads", {}).get("digital", {}).get("modelled"):
            d = s["loads"]["digital"]
            if (d["source"]["sha256"] != digests[DIGITAL_FILE] or d["level"] != digital_doc["level"]
                    or d["view"] != digital_doc["view"] or d["instances"] != digital_doc["instances"]
                    or d["supply_mapping"] != digital_doc["supply_mapping"]
                    or d["placement"]["verification"] != digital_doc["placement"]["verification"]):
                raise ValueError(f"{s['case']}: digital loads differ from digital-loads.json")
            R.check_unsolved_current(s["ir_drop_nets"], s.get("unsolved_current_a"))
    digital = summaries.get("measured-loads.digital-leakage")
    digital_sw = summaries.get("measured-loads.digital-leakage-switching")

    def nets(s):
        return [{k: v for k, v in n.items() if k != "islands"} | {
            "islands": [{kk: i.get(kk) for kk in ("island_id", "solved", "unsolved_reason", "current_a", "pad_current_a",
                                                  "worst_case_droop_mv", "worst_case_node_id")} for i in n["islands"]]}
                for n in s["ir_drop_nets"]]

    points = []
    for row in table["points"]:
        cur = R.validate_load_row(row)
        mapping = deck_row(row["process"], row["temperature_c"], row["vdd_v"])
        view = mapping["liberty_corner"]
        lib = leak["views"][view]
        points.append({
            "point": row["point"], "source": row["source"], "process": row["process"],
            "temperature_c": row["temperature_c"], "temp_c": row["temperature_c"], "vdd_v": row["vdd_v"],
            "status": row["status"], "report_sha256": row["report_sha256"], "coupled_grid_deck_sha256": row["netlist_sha256"], "remote_job_id": row["remote_job_id"],
            "currents_a": {k: v for k, v in cur.items()},
            "sum_w1_a": row["sum_w1_a"], "sum_w2_a": row["sum_w2_a"],
            "return_minus_sum_w2_a": row["return_minus_sum_w2_a"],
            "p_w1_w": row["p_w1_w"], "p_w2_w": row["p_w2_w"],
            "digital_leakage_estimate": {"view": view, "temperature_c": lib["temperature_c"],
                                         "vdd_v": lib["vdd_v"], "leakage_uw": lib["leakage_nw"] * 1e-3,
                                         "dT_K": mapping["dT_K"], "dV_V": mapping["dV_V"]},
        })
    now = dt.datetime.fromisoformat(ts) if ts else dt.datetime.now(dt.timezone.utc)
    # Digital terms per full-period corner: Liberty ESTIMATES at the mapped view's
    # own (T, V); neither is a measurement and neither enters a measured sum.
    digital_terms = []
    for point in periods:
        mapping = deck_row(point["process"], point["temp_c"], point["vdd_v"])
        view = mapping["liberty_corner"]
        digital_terms.append({"point": f"{point['process']}/{point['temp_c']:g}C/{point['vdd_v']:g}V", "source": point["source"],
                              "view": view, "liberty_sha256": leak["views"][view]["liberty_sha256"],
                              "temperature_c": leak["views"][view]["temperature_c"], "vdd_v": leak["views"][view]["vdd_v"],
                              "leakage_uw": leak["views"][view]["leakage_nw"] * 1e-3,
                              "switching_uw": switching["views"][view]["power_uw"],
                              "switching_supply_a_at_view_v": switching["views"][view]["power_uw"] * 1e-6 / leak["views"][view]["vdd_v"],
                              "level": "ESTIMATE (Liberty cell_leakage_power sum; Liberty pin energy x Icarus gate-level activity)",
                              "measured": False, "enters_measured_sum": False})
    rid = record_id or f"{now:%Y%m%d-%H%M%S}-{short_git('rev-parse', '--short=8', 'HEAD')}"
    bundle = Path(f"{rid}.inputs")
    artifact_sha256 = {str(bundle / name): digest for name, digest in sorted(digests.items())}
    for summary in summaries.values():
        summary["spec"]["path"] = str(bundle / summary["spec"]["path"])
    composition = json.loads((REPO / "layout/trng_whole/report.json").read_text())["inputs_sha256"]
    run_methods = ", ".join(sorted({period_method(p) for p in periods}))
    period_level = f"Ts = 20 us full-period analog currents using {run_methods}, " if periods else ""
    rec = {
        "record_id": rid, "slug": "post-layout-whole-block",
        "level": ("mixed-level (analog transistor / digital gate-level), connectivity-only extract (no R/C): W1/W2 "
                  f"currents reused from 20261201-034131-ca14b027, {period_level}klt power static IR / EM on the "
                  "composed GDS; "
                  "the digital loads placed in static IR are Liberty ESTIMATES at the mapped view (gate-level "
                  "activity x DEF placement), not measured"),
        "claim": ("Measured reset-held W1 and directed-program W2 rail currents, scenario-based "
                  "static IR and EM coverage on the composed four-word layout. W1 coverage with measured analog "
                  f"and estimated per-instance digital loads: {loaded_coverage(summaries)}. "
                  f"Whole-block active power at Ts = 20 us: {verdict}."),
        "seeds": {},
        "supersedes": SUPERSEDES,
        "supplements": src["record_id"],
        "author": "loom-doctor@sky130-trng",
        "timestamp_utc": now.isoformat(),
        "repo_sha": short_git("rev-parse", "--short=8", "HEAD"),
        "tools": {"klt": dist["klt_version"], "klayout": dist["klayout_version"], "ngspice_local": bridge["engine"],
                  "iverilog": digital_doc["switching"]["iverilog"], "python": sys.version.split()[0],
                  "scripts": ["ir/collect-currents.py", "ir/run-ir.py", "ir/bridge-check.py", "ir/digital-leakage.py",
                              "ir/digital-switching.py", "ir/digital-loads.py", "ir/island-classify.py", "ir/record-308.py",
                              "ir/active-period.py"]},
        "artifact_path_base": "record directory",
        "artifacts": list(artifact_sha256),
        "artifact_sha256": artifact_sha256,
        "reduction": {
            "source_record": {"record_id": src["record_id"], "path": str(SOURCE_RECORD.relative_to(REPO)),
                              "artifact_manifest": src.get("artifact_manifest"),
                              "sha256": sha256_file(SOURCE_RECORD), "status": "12 of 12 points MET",
                              "reused": "every rail current of every point (report sha256 re-verified by collect-currents.py)"},
            "inputs": {
                "trng_whole_gds_sha256": gds_sha,
                "interface_json_sha256": sha256_file(REPO / "layout/trng_whole/interface.json"),
                "trng_digital_routed_v_sha256": leak["netlist_sha256"],
                "flat_whole_netlist_sha256": flat_sha,
                "active_period_json_sha256": digests.get(period_file.name),
                "program_py_sha256": sha256_file(BLOCK / "program.py"),
                "reduce_whole_block_py_sha256": sha256_file(BLOCK / "analysis/reduce-whole-block.py"),
                "measured_currents_json_sha256": digests["measured-currents.json"],
                "summary_measured_loads_sha256": digests["summary.measured-loads.json"],
                "summary_measured_loads_port_sha256": digests["summary.measured-loads.port.json"],
                "summary_measured_loads_w2_sha256": digests["summary.measured-loads.w2.json"],
                "summary_pads_only_measured_sha256": digests["summary.pads-only.measured.json"],
                "summary_pads_only_full_stack_sha256": digests["summary.pads-only.full-stack.json"],
                "summary_measured_loads_full_stack_sha256": digests.get("summary.measured-loads.full-stack.json"),
                "digital_loads_json_sha256": digests[DIGITAL_FILE],
                "trng_digital_def_sha256": digital_doc["sources"]["def"]["sha256"],
                "floorplan_json_sha256": digital_doc["sources"]["floorplan"]["sha256"],
                "summary_digital_leakage_sha256": digests.get("summary.measured-loads.digital-leakage.json"),
                "summary_digital_leakage_switching_sha256": digests.get("summary.measured-loads.digital-leakage-switching.json"),
                "summary_digital_leakage_full_stack_sha256": digests.get("summary.measured-loads.digital-leakage.full-stack.json"),
                "summary_digital_leakage_switching_full_stack_sha256": digests.get(
                    "summary.measured-loads.digital-leakage-switching.full-stack.json"),
                "island_classification_sha256": digests[contacts.name],
                "bridge_check_sha256": digests["bridge-check.json"],
                "spec_measured_loads_sha256": dist["spec"]["sha256"],
                "response_measured_loads_sha256": digests["response.measured-loads.json.gz"],
                "lef_sha256": limits["sha256"] if limits else None,
            },
            "program": {
                "deck": "DR-0017 option (b) coupled deck: extracted analog partition (264 transistors, connectivity-only "
                        "extract, no R/C) driving the point's gate model (2 264 primitives, one delay each); analog "
                        "transistor / digital gate-level",
                "pvt": "3 process x 4 (T, Vdd): tt/ss/ff x (-40 C, 1.62 V), (27 C, 1.80 V), (-40 C, 1.98 V), (125 C, 1.98 V); "
                       "all five rails at the point's supply (klt sim corner alter)",
                "clock": "clk 1.8 V PULSE from T0 = 320 ns, period Ts = 100 ns (10 MHz), 49.8 ns wide; rst_n released at 300 ns",
                "stimulus": "the one directed bus program (75 cycles): ID/HT_STARTUP/STATUS reads, CTRL.EN write, 32 raw "
                            "samples, STATUS/RAW_DATA/DATA/ALARM reads, 32 samples with out_ready, final STATUS; digital "
                            "inputs 1.8 V PWL, 0.1 ns edges, 20 ns after each edge",
                "ring_enable": "en1..en4 1.8 V PULSE from 5 ns, 1 us high every 2 us: duty 100 % in W1, 48.07 % in W2",
                "windows": {"w1_ns": [50.0, 250.0], "w2_ns": [520.0, 7770.0],
                            "w1": "rings enabled, rst_n low, clk not started", "w2": "every program cycle at Ts = 100 ns"},
                "sign_convention": table["sign_convention"], "units": table["units"],
                "rail_voltages": "Vvdd = Vvddr1..4 = the point's supply (1.62 / 1.80 / 1.98 V); Vvss = 0",
                "tool_pdk": {"client_klt": src["reduction"]["sources"][0]["remote"]["client_klt_version"],
                             "runner_klt": src["reduction"]["sources"][0]["remote"]["runner_klt_version"],
                             "open_pdks": src["reduction"]["sources"][0]["remote"]["worker_environment"]["pdk"]["stamp_text"],
                             "ngspice": "ngspice-47 (runner binary sha256 "
                                        + src["reduction"]["sources"][0]["remote"]["worker_environment"]["simulator"]["binary_sha256"][:16] + ")",
                             "fifo_depth_and_rtl": {
                                 "composed_digital_macro": "the four-word route (FIFO_DEPTH = 4, pre-#701): routed netlist "
                                     "layout/trng_digital/trng_digital.routed.v sha256 " + leak["netlist_sha256"][:16]
                                     + ", the gate model's source (2 264 primitives) and the digital half of trng_whole",
                                 "macro_gds_sha256": composition["layout/trng_digital/trng_digital.gds"],
                                 "rtl_file_pinned_by_the_composition": "digital/rtl/trng_digital.v sha256 "
                                     + sha256_file(REPO / "digital/rtl/trng_digital.v")[:16]
                                     + " -- the post-#701 two-word source (FIFO_DEPTH = 2 in digital/model/params.py); the "
                                       "composition read only its port list (records/20261123-fifo-depth-rtl-repin.md)",
                                 "rtl_git_revision": short_git("log", "-1", "--format=%h", "--", "digital/rtl/trng_digital.v"),
                                 "route_git_revision": short_git("log", "-1", "--format=%h", "--", "layout/trng_digital/trng_digital.routed.v"),
                                 "flat_whole_netlist_sha256": flat_sha}},
            },
            "points": points,
            "worst_current_point": {"w1": R.select_point(table, None, "w1")["point"], "w2": R.select_point(table, None, "w2")["point"]},
            "ground_return": {"measured": "i_vss_w2 = +i(Vvss) over W2 at every point",
                              "return_minus_rail_sum_w2_a_range": [min(p["return_minus_sum_w2_a"] for p in points),
                                                                   max(p["return_minus_sum_w2_a"] for p in points)],
                              "relative": "0.001 to 0.006 % of the W2 rail sum at every point (-2.0 to -3.1 nA); the W1 return was not measured"},
            "sampler_vs_digital": {
                "vdd_current_is": "the sampler's transistor-level current: the gate model has no supply terminal",
                "bridge_check": bridge,
                "digital_delta_i_a_is_not_switching": "I_vdd[W2] - I_vdd[W1] is negative at every point because the sampler "
                                                       "follows the ring duty (rings' W2/W1 = 0.4806..0.4858) and its "
                                                       "clocked DFFs run at 10 MHz only in W2",
                "digital_leakage_liberty": leak,
                "digital_switching_power": {"measured": False, "value_w": None, "estimate_uw_by_view": {
                    v: r["power_uw"] for v, r in switching["views"].items()},
                    "estimate": switching,
                    "reason": "no transistor-level digital transient exists (flat whole-block probe timed out, "
                              "records/20261106b-rate-probe-repinned-timeout.md) and the gate model draws no supply "
                              "current; the figure above is a Liberty pin-energy ESTIMATE over Icarus gate-level "
                              "activity under the full-period stimulus: gate-level evidence, never a measurement, "
                              "never in a measured sum"},
            },
            "active_power": {
                "target_uw": TARGET_UW, "verdict": verdict, "detail": detail, "points": periods,
                "basis": "Released reset, continuous ring enable, both phases of a full 20 us clock "
                         "period. The gate model draws no digital supply current. A corner reaching the "
                         "target on its five measured analog rails alone is a measured failure; a pass needs "
                         "all twelve corners and measured digital leakage and switching.",
                "digital_terms": digital_terms,
                "digital_terms_note": "Liberty estimates use each mapped view's own temperature and voltage. "
                                      "The activity trace covers the quiet-bus clock period with CTRL.EN = 0. "
                                      "Measured rail sums exclude both digital estimates.",
                "uncovered_corners": sorted(f"{p}/{t:g}C/{v:g}V" for p, t, v in set(matrix_points()) - {
                    (q["process"], q["temp_c"], q["vdd_v"]) for q in periods}),
                "missing_terms": ["measured digital leakage and switching power at 50 kHz (estimates only)"],
            },
            "ir": {
                "scope": "klt power on layout/trng_whole/trng_whole.gds (sha256 above), top trng_whole; PARTIAL: no via cut "
                         "counting, no device bodies, static loads; met1-met5 model omits li1/mcon",
                "load_case": dist["load_case"],
                "measured_loads_met1_5": {"spec": dist["spec"], "klt_version": dist["klt_version"], "klt_status": dist["klt_status"],
                                          "node_count": dist["node_count"], "edge_count": dist["edge_count"], "island_count": dist["island_count"],
                                          "worst_case_droop_mv": dist["worst_case_droop_mv"], "nets": nets(dist),
                                          "em": scenario_em(dist), "reconciliation": dist["reconciliation"], "independent_checks": dist["independent_checks"],
                                          "loads": dist["loads"], "unsolved": dist["warnings_unsolved"]},
                "measured_loads_port_placement": {"spec": port["spec"], "worst_case_droop_mv": port["worst_case_droop_mv"],
                                                  "nets": nets(port), "em": scenario_em(port)},
                "pads_only_met1_5": {"spec": pads["spec"], "islands": pads["islands"], "unsolved": pads["warnings_unsolved"]},
                "measured_loads_w2_program": ({"spec": w2["spec"], "load_case": w2["load_case"], "worst_case_droop_mv": w2["worst_case_droop_mv"],
                                               "nets": nets(w2), "em": scenario_em(w2), "reconciliation": w2["reconciliation"],
                                               "note": "the 100 ns program window with 48.07 % ring duty"}
                                              ),
                "full_stack_pads_only": ({"spec": full_pads["spec"], "node_count": full_pads["node_count"], "edge_count": full_pads["edge_count"],
                                          "island_count": full_pads["island_count"], "islands": full_pads["islands"],
                                          "max_decomposition_cells": full_pads["max_decomposition_cells"], "klt_version": full_pads["klt_version"]}
                                         ),
                "full_stack_measured_loads": (scenario(full_loads) if full_loads else
                                              "not run: reproduce with run-ir.py --stack full"),
                "digital_loads": {
                    "level": digital_doc["level"], "measured": False, "enters_measured_sum": False,
                    "source": {"path": "sim/post-layout-whole-block/ir/digital-loads.json", "sha256": digests[DIGITAL_FILE]},
                    "point": digital_doc["point"], "analog_case": {"point": dist["load_case"]["point"], "window": "w1",
                                                                    "process": dist["load_case"]["process"],
                                                                    "temperature_c": dist["load_case"]["temperature_c"],
                                                                    "supply_v": dist["load_case"]["supply_v"]},
                    "sources": digital_doc["sources"], "view": digital_doc["view"],
                    "leakage": {"method": digital_doc["leakage"]["method"], "unit": "A per instance",
                                "window": "static (state-independent); the only digital term in the clock-stopped W1 window",
                                "activity": "none (static cell_leakage_power)", "pvt_voltage": "the view's own (T, V), see view",
                                "views": digital_doc["leakage"]["views"], "total_a": digital_doc["totals_a"]["leakage"],
                                "instance_range_a": digital_doc["leakage"]["instance_range_a"]},
                    "switching": {"method": digital_doc["switching"]["method"], "unit": "A per instance, time-averaged",
                                  "window_ns": digital_doc["switching"]["window_ns"], "period_ns": digital_doc["switching"]["period_ns"],
                                  "activity": digital_doc["switching"]["activity"], "attribution": digital_doc["switching"]["attribution"],
                                  "pvt_voltage": "the view's own (T, V), see view; energies priced at the view's Vdd",
                                  "slew_index": digital_doc["switching"]["slew_index"],
                                  "testbench_sha256": digital_doc["switching"]["testbench_sha256"],
                                  "cell_models_sha256": digital_doc["switching"]["cell_models_sha256"],
                                  "iverilog": digital_doc["switching"]["iverilog"],
                                  "selected_view": digital_doc["switching"]["selected_view"],
                                  "total_a": digital_doc["totals_a"]["switching"], "omitted": digital_doc["switching"]["omitted"]},
                    "correspondence_to_analog_case": digital_doc["correspondence"],
                    "placement": digital_doc["placement"], "supply_mapping": digital_doc["supply_mapping"],
                    "instances": digital_doc["instances"],
                    "totals_a": digital_doc["totals_a"],
                    "deficiencies": [
                        "The cooler, lower-voltage view is expected to underestimate leakage. The cell scalars "
                        "leave reset-state leakage at ff/125C/1.98V undetermined",
                        "switching is a time average over one quiet-bus period with no wire capacitance, one slew index "
                        "and the sampler-side drivers omitted; peak instantaneous current at a clock edge is not bounded",
                        "the leakage+switching scenario adds the period's average digital switching to W1 analog "
                        "currents for a sensitivity check with the W1 clock stopped",
                        "klt power snaps each instance to the nearest extracted node (row rails are one resistor with two "
                        "end nodes); the snap resolution and the per-node injection check are recorded per scenario"]},
                "digital_loaded_met1_5_leakage": scenario(digital) if digital else "not run",
                "digital_loaded_met1_5_leakage_switching": scenario(digital_sw) if digital_sw else "not run",
                "digital_loaded_full_stack_leakage": scenario(full_digital["leakage"]) if full_digital["leakage"] else "not run",
                "digital_loaded_full_stack_leakage_switching": (scenario(full_digital["leakage-switching"])
                                                                if full_digital["leakage-switching"] else "not run"),
                "digital_comparison": {
                    "baseline": "the same analog loads, stack, pads and sampler placement without a digital load",
                    "met1_5": compare(dist, digital, digital_sw),
                    "full_stack": compare(full_loads, full_digital["leakage"], full_digital["leakage-switching"])},
                "digital_pin_mapping": "the digital macro's VPWR / VGND are labels on the SAME conductors the pads name vdd / vss "
                                       "(interface.json supply_aliases; klt power matches by any label carried, so the archived "
                                       "runs reported the identical island under both names); digital-loads.py maps them to "
                                       "vdd / vss once and run-ir.py refuses a row still naming VPWR / VGND; the estimated "
                                       "digital loads are placed on vdd / vss at every routed instance's DEF position in "
                                       "whole-block coordinates -- no measured digital current exists",
                "independent_check": "The per-net checks give KCL residuals and compare the pad-to-worst-node path I*R "
                                     "sum with the solved voltage difference. Each digital scenario compares node "
                                     "injections with snapped loads, each supply with its measured and estimated loads, "
                                     "and the ground return with the sum of all modelled loads.",
            },
            "island_classification": islands,
            "em": {"limits": limits, "verdict_met1_5": dist["em_verdict"]["status"],
                   "verdict_port": port["em_verdict"]["status"],
                   "verdict_full_stack": full_loads["em_verdict"]["status"] if full_loads else None,
                   "verdict_digital_met1_5": digital["em_verdict"]["status"] if digital else None,
                   "verdict_digital_full_stack": full_digital["leakage"]["em_verdict"]["status"] if full_digital["leakage"] else None,
                   "applicability": limits["applicability"] if limits else "No EM limits were applied.",
                   "worst_edges": {"distributed": dist["em_utilization"], "port": port["em_utilization"],
                                   "digital_leakage": digital["em_utilization"] if digital else None,
                                   "full_stack": full_loads["em_utilization"] if full_loads else None},
                   "caveats": ["one merged via polygon = one via's limit (klt power's per-shape model): a via array is "
                               "judged pessimistically"],
                   "full_stack_coverage": "\n\n".join(full_coverage)},
            "obligations": [
                {"id": "O5a", "status": "MET", "reason": "ring currents transistor-level at 12 points (unchanged)"},
                {"id": "O5d", "status": "UNMET", "reason": "sampler's own vdd current is transistor-level (bridge check) and "
                                                            "digital switching now has a labelled Liberty activity estimate "
                                                            f"({switching['views']['ff_100C_1v95']['power_uw']:.2f} uW at "
                                                            "ff_100C_1v95), but no digital current is measured; the sampler's own "
                                                            "vss return is derived, not measured"},
                {"id": "O7", "status": "UNMET", "reason": "The static IR scenarios use Liberty estimates for "
                                                          "per-instance digital load. Digital current remains unmeasured."},
                {"id": "O8", "status": "UNMET", "reason": "entropy statistics at the ratified Ts: unchanged"},
            ],
            "ac3_claimable": False,
        },
    }
    return rec


def scenario(s: dict) -> dict:
    """One loaded ``klt power`` scenario as the record cites it."""
    out = {"case": s["case"], "spec": s["spec"], "stack_scope": s["stack_scope"], "partial": s["partial"],
           "scope_limit": s["scope_limit"],
           "klt_version": s["klt_version"], "klt_status": s["klt_status"], "max_ir_iterations": s.get("max_ir_iterations"),
           "max_decomposition_cells": s.get("max_decomposition_cells"),
           "node_count": s["node_count"], "edge_count": s["edge_count"], "island_count": s["island_count"],
           "worst_case_droop_mv": s["worst_case_droop_mv"], "nets": [
               {k: v for k, v in n.items() if k != "islands"} | {
                   "islands": [{kk: i.get(kk) for kk in ("island_id", "solved", "unsolved_reason", "current_a", "pad_current_a",
                                                         "worst_case_droop_mv", "worst_case_node_id", "iterations", "residual")}
                                for i in n["islands"]]}
               for n in s["ir_drop_nets"]],
           "em": scenario_em(s),
           "reconciliation": s["reconciliation"], "independent_checks": s["independent_checks"],
           "injection_check": s.get("injection_check"), "unsolved_current_a": s.get("unsolved_current_a"),
           "unsolved": s["warnings_unsolved"]}
    out["digital"] = {k: v for k, v in s["loads"]["digital"].items() if k != "rows"}
    out["analog_loads"] = {k: v for k, v in s["loads"].items() if k not in ("instances", "digital")} | {
        "instances": s["loads"]["instances"][:s["loads"]["analog_instance_count"]]}
    return out


def compare(base: dict | None, *loaded: dict) -> dict:
    """Per rail: droop, solved islands, EM and coverage of each digital-loaded
    scenario against the same case without a digital load."""
    def delta(value, baseline):
        return value - baseline if value is not None and baseline is not None else None

    def incomparable_islands(before: dict, after: dict) -> list[str]:
        pair = [{i["island_id"]: i for i in net["islands"]} for net in (before, after)]
        missing = []
        for island_id in sorted(pair[0].keys() | pair[1].keys()):
            islands = [side.get(island_id) for side in pair]
            if any(i and i["current_a"] for i in islands) and not all(
                    i and i["solved"] and not i["unsolved_reason"] and i["worst_case_droop_mv"] is not None
                    for i in islands):
                missing.append(island_id)
        return missing

    if base is None:
        return {"baseline": "not run"}
    out = {"baseline": {"case": base["case"], "worst_case_droop_mv": base["worst_case_droop_mv"]}, "scenarios": {}}
    b = {n["net"]: n for n in base["ir_drop_nets"]}
    for s in loaded:
        if s is None:
            continue
        rows = {}
        comparable = not (s.get("unsolved_current_a") or base.get("unsolved_current_a"))
        for n in s["ir_drop_nets"]:
            bn = b[n["net"]]
            missing = incomparable_islands(bn, n)
            row = {"droop_mv": n["worst_case_droop_mv"], "baseline_droop_mv": bn["worst_case_droop_mv"],
                   "delta_mv": None if missing else delta(n["worst_case_droop_mv"], bn["worst_case_droop_mv"]),
                   "attached_a": n["current_a"], "baseline_attached_a": bn["current_a"],
                   "delta_attached_a": n["current_a"] - bn["current_a"],
                   "worst_node": n["worst_case_node"]["node_id"] if n.get("worst_case_node") else None,
                   "baseline_worst_node": bn["worst_case_node"]["node_id"] if bn.get("worst_case_node") else None,
                   "solved_islands": n["solved_island_count"], "unsolved_islands": n["unsolved_island_count"],
                   "baseline_unsolved_islands": bn["unsolved_island_count"]}
            if missing:
                row["incomparable_loaded_islands"] = missing
                comparable = False
            rows[n["net"]] = row
        ev, bev = s["em_verdict"], base["em_verdict"]
        util = {net: {"metal": (s["em_utilization"][net]["metal"] or {}).get("utilization"),
                      "via": (s["em_utilization"][net]["via"] or {}).get("utilization")} for net in s["em_utilization"]}
        out["scenarios"][s["case"]] = {
            "worst_case_droop_mv": s["worst_case_droop_mv"],
            "delta_worst_mv": delta(s["worst_case_droop_mv"], base["worst_case_droop_mv"]) if comparable else None,
            "digital_current_a": s["loads"]["digital"]["current_a"],
            "digital_fraction_of_vdd": s["loads"]["digital"]["fraction_of_vdd_attached"],
            "per_rail": rows,
            "em": {"status": ev["status"], "baseline_status": bev["status"], "fail_count": ev["fail_count"],
                   "checked_edge_count": ev["checked_edge_count"], "unchecked_edge_count": ev["unchecked_edge_count"],
                   "unchecked_reasons": ev["unchecked_reasons"], "worst_edge": ev["worst_case"],
                   "utilization_by_net": util},
            "snap_resolution": s["loads"]["digital"]["snap_resolution"],
            "injection_check": s.get("injection_check"), "unsolved_current_a": s.get("unsolved_current_a"),
            "independent_checks": s["independent_checks"]}
    return out


def most_utilized_via(em: dict) -> str:
    candidates = ((net, u["via"]) for net, u in em["utilization_by_net"].items() if u["via"])
    worst = max(candidates, key=lambda item: item[1]["utilization"], default=None)
    if worst is None:
        return "No via had a checked current limit."
    net, via = worst
    return (f"The highest via utilization is on {net} role `{via['layer']}`: "
            f"{via['current_a']*1e6:.1f} uA of {via['current_limit_a']*1e6:g} uA "
            f"({via['utilization']:.1%}).")


def render_md(rec: dict) -> str:
    r = rec["reduction"]
    bridge = r["sampler_vs_digital"]["bridge_check"]
    d = r["ir"]["measured_loads_met1_5"]
    p = r["ir"]["measured_loads_port_placement"]
    rows = []
    for q in r["points"]:
        leakage = q["digital_leakage_estimate"]
        c = q["currents_a"]
        rows.append(f"| {q['point']} | " + " | ".join(f"{c[f'{rail}_w1_a']*1e6:.3f}"
                    for rail in ("vddr1", "vddr2", "vddr3", "vddr4", "vdd")) +
                    f" | {q['p_w1_w']*1e6:.2f} | {q['p_w2_w']*1e6:.2f} | {c['vss_w2_return_a']*1e6:.3f} | "
                    f"{leakage['leakage_uw']:.4f} ({leakage['view']}) |")
    nets = "\n".join(f"| {n['net']} | {n['instance_count']} | {n['current_a']*1e6:.3f} | {n['pad_count']} | {n['solved_island_count']} / {n['unsolved_island_count']} | "
                     f"{_fmt_mv(n['worst_case_droop_mv'])} | {n['worst_case_node']['node_id'] if n.get('worst_case_node') else '-'} |"
                     for n in d["nets"])
    checks = d["independent_checks"]
    residuals = [check["kcl_max_residual_a"] for check in checks.values()]
    check_text = (f"The largest KCL residual on the checked nets is {max(residuals):.2e} A."
                  if residuals else "No net has an independent KCL check.")
    path = checks.get("vss", {}).get("path")
    if path:
        check_text += (f" The {path['edges']}-edge `vss` path gives {path['sum_ir_v']*1e3:.6f} mV "
                       f"against {path['delta_v']*1e3:.6f} mV from the solved voltages.")
    em = d["em"]
    util = em["utilization_by_net"]
    limits = r["em"]["limits"]
    limit_text = "No EM limits were applied."
    if limits:
        installed = limits["installed_open_pdks"] or "unverified"
        values = ", ".join(f"{role} {v['average']:g} {v['unit'].replace('_per_via', ' per via')}"
                           for role, v in limits["limits"].items())
        missing = ", ".join(limits["roles_without_limit"]) or "none"
        limit_text = (f"LEF `{limits['source']}` (sha256 `{limits['sha256']}`, installed open_pdks "
                      f"`{installed}`, repository pin `{limits['repository_open_pdks']['layout']}`). "
                      f"DCCURRENTDENSITY AVERAGE limits: {values}. Roles without a limit in this stack: {missing}. "
                      f"{limits['applicability']}.")
    skipped = ", ".join(f"{reason.replace('_', ' ')}: {count}"
                        for reason, count in sorted(em["unchecked_reasons"].items())) or "none"
    edge = em["worst_edge"]
    worst = "No edge had a checked current limit."
    if edge:
        current, limit = abs(edge["current_a"]), edge["current_limit_a"]
        worst = (f"The smallest current margin is on {edge['net']} {edge['kind']} edge "
                 f"`{edge['edge_id']}` ({edge['island_id']}, role `{edge['layer']}`): "
                 f"{current*1e6:.1f} uA of {limit*1e6:g} uA ({current/limit:.1%}).")
    emrows = "\n".join(f"| {net} | " + " | ".join(
        (f"{u['utilization']*100:.1f} % ({u['layer']}, {u['current_a']*1e6:.1f} uA / {u['current_limit_a']*1e6:.0f} uA)" if u else "unchecked")
        for u in (util[net]["metal"], util[net]["via"])) + " |" for net in util)
    digital_block = render_digital(rec)
    full_stack_sentence, full_stack_block = render_full_stack(rec)
    isl = "\n".join(f"| {i['island_id']} | {i['bbox_um']} | {i['mcon_count']} / {i['via_m1m2_count']} | "
                    f"{', '.join(i['met1_labels'])} | {', '.join(i['li1_labels'])} | {i['merged_into_padded_vdd_in_full_stack']} | **{i['classification']}** |"
                    for i in r["island_classification"]["islands"])
    fs = r["ir"]["full_stack_pads_only"]
    active = r["active_power"]
    period_rows, digital_rows = [], []
    for point in active["points"]:
        power = point["phase_power_uw"]
        currents = point["delivered_cycle_a"]
        period_rows.append(f"| {point['process']} / {point['temp_c']:g} C / {point['vdd_v']:g} V | "
                           f"{power['high']:.2f} | {power['low']:.2f} | {power['cycle']:.2f} | "
                           f"{currents['vddr1']*1e6:.3f} / {currents['vddr2']*1e6:.3f} / {currents['vddr3']*1e6:.3f} / {currents['vddr4']*1e6:.3f} | "
                           f"{currents['vdd']*1e6:.3f} | {point['return_cycle_a']*1e6:.3f} | {period_method(point)} |")
    for digital in active.get("digital_terms", []):
        digital_rows.append(f"| {digital['point']} | {digital['view']} | {digital['temperature_c']:g} / {digital['vdd_v']:g} | "
                            f"{digital['leakage_uw']:.4f} | {digital['switching_uw']:.3f} | estimate, not measured |")
    switching_block = ""
    if "estimate" in r["sampler_vs_digital"]["digital_switching_power"]:
        switching = r["sampler_vs_digital"]["digital_switching_power"]["estimate"]
        activity = switching["activity"]
        switching_block = f"""
**Digital switching power: ESTIMATE, not measured.** {switching['level']}.
Activity: Icarus Verilog on the routed netlist ({switching['instance_count']} cells,
{switching['flop_count']} flops) under the same period -- {switching['clock']};
{activity['total_net_toggles']} toggles on {activity['nets_toggling']} nets in the window, {activity['bus']}.
{switching['method']['input_pin']}; {switching['method']['combinational_output']};
{switching['method']['flop_output']}. Omitted: {'; '.join(switching['omitted'])}.
It does not enter any measured sum, cannot meet the target and does not close O5d.

| full-period corner | Liberty view | view T (C) / V (V) | digital leakage estimate (µW) | digital switching estimate (µW) | level |
|---|---|---|---:|---:|---|
{chr(10).join(digital_rows) or '| — | — | — | — | — | — |'}
"""
    else:
        switching_open = "Digital switching and digital-loaded IR remain open under #308."
    if switching_block:
        switching_open = ("Digital switching power is a labelled ESTIMATE (below), not a measurement; the digital-loaded "
                          "static IR below places ESTIMATED per-instance digital currents, never a measured sum.")
    uncovered = ", ".join(active.get("uncovered_corners", [])) or "none"
    run_details = ""
    if active["points"]:
        w1_check = ", ".join(f"{q['process']} / {q['temp_c']:g} C: {q['w1_power_uw']:.2f} vs "
                             f"{q['w1_power_uw_307']:.2f} µW ({(q['w1_power_uw']/q['w1_power_uw_307']-1)*100:+.2f} %)"
                             for q in active["points"])
        engines = sorted({(q["ngspice"], q["ngspice_binary_sha256"][:16], q["engine_binary_same_as_307"])
                          for q in active["points"]})
        engine_list = ", ".join(f"{v} binary {digest}… ({'same build as' if same else 'different build from'} #307)"
                                for v, digest, same in engines)
        run_details = f"""
Each full-period run covers 320–20320 ns on its verified #307 circuit with rings enabled,
reset released at 300 ns and the bus quiet. The clock is high for 49.8 % of the period.
Each run uses the corresponding #307 model library and PDK. The 50–250 ns W1 check
compares the run with #307 on the same circuit: {w1_check}. Engine: {engine_list}.
"""
    return f"""# {rec['record_id']} — whole-block supply currents and static IR

{rec['claim']} The JSON companion includes each input digest, the coupled grid deck at
each corner, and the uncompressed flat netlist hash. The [IR input files]({rec['record_id']}.inputs/)
are stored beside this record. Supersedes `{rec['supersedes']}` for #308.

**Active power at Ts = 20 µs: {active['verdict']}.** {active['detail'][0].upper() + active['detail'][1:]}.
The coupled deck measures the rings and sampler at transistor level. Its digital gate
model has no supply pin. The ADC input probe measured {bridge['adc_bridge_input_current_a']:g} A.
The DAC output probe measured {bridge['dac_bridge_open_output_charge_c'] * 1e12:g} pC into the open port
and {bridge['dac_bridge_loaded_output_charge_c'] * 1e12:.1f} pC into the {bridge['dac_bridge_load_ohm']:g} Ω control
load. Digital leakage estimates below use the mapped Liberty view's
own temperature and voltage. {switching_open}

| Full-period corner | clock high (µW) | clock low (µW) | full cycle, five analog rails (µW) | vddr1 / vddr2 / vddr3 / vddr4 (µA) | sampler vdd (µA) | vss return (µA) | backend (transient) |
|---|---:|---:|---:|---|---:|---:|---|
{chr(10).join(period_rows) or '| No complete full-period measurement | — | — | — | — | — | — | — |'}

{run_details}
Uncovered corners: {uncovered}.
A corner at or above 500 µW on the five analog rails alone is a measured failure.

{switching_block}

**#307 windows.** W1 is reset-held and clock-stopped, 50–250 ns with the rings on.
W2 is the 100 ns directed program, 520–7770 ns at 48.07% ring duty. Power sums the
five delivered currents times the point's supply. The VSS return is measured separately.

| point | vddr1 W1 (µA) | vddr2 | vddr3 | vddr4 | sampler vdd | W1 (µW) | W2 (µW) | W2 return (µA) | digital leakage estimate (µW, view) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
{chr(10).join(rows)}

**Static IR with the measured loads** (`klt power` {d['klt_version']}, KLayout {rec['tools']['klayout']}, GDS
`{r['inputs']['trng_whole_gds_sha256'][:16]}`, top `trng_whole`, pads at {r['ir']['load_case']['supply_v']} V; **partial**:
no via cut counting, no device bodies, static loads). Load case: the worst-current point
**{r['ir']['load_case']['point']}**, W1 -- four ring loads at their rail islands' node centroids
({r['ir']['measured_loads_met1_5']['loads']['ring_total_a']*1e6:.3f} uA), the sampler's {r['ir']['measured_loads_met1_5']['loads']['sampler_vdd_a']*1e6:.3f} uA over 16 equal taps on the padded `vdd`
island inside the analog macro, every instance returning to `vss`; **no digital load** (the digital-loaded
scenarios follow below). The attached `vss` return is {d['reconciliation']['vss']['attached_a']*1e6:.4f} uA
against {d['reconciliation']['vss']['expected_return_a']*1e6:.4f} uA derived from the W1 supply loads.

| net | instances | attached (uA) | pads | islands solved / unsolved | worst droop (mV) | worst node |
|---|---:|---:|---:|---:|---:|---|
{nets}

{check_text} With the sampler load concentrated at the
macro's `vdd` port (`summary.measured-loads.port.json`) the `vdd` droop is {_fmt_mv(p['nets'][0]['worst_case_droop_mv'])} mV and the worst
droop {_fmt_mv(p['worst_case_droop_mv'])} mV. These are two assumed allocations of the same measured load. Other placements can produce greater droop.
The 100 ns program's own window (W2, {r['ir']['measured_loads_w2_program']['load_case']['point']}, `summary.measured-loads.w2.json`)
reports worst droop {_fmt_mv(r['ir']['measured_loads_w2_program']['worst_case_droop_mv'])} mV, `vss` attached
{r['ir']['measured_loads_w2_program']['reconciliation']['vss']['attached_a']*1e6:.4f} uA against the measured return
{r['ir']['measured_loads_w2_program']['reconciliation']['vss']['measured_return_w2_a']*1e6:.4f} uA.
{most_utilized_via(r['ir']['measured_loads_w2_program']['em'])}

**Pad-less VDD islands.** {r['island_classification']['counts_by_classification']}.
The full-stack pads-only census has {fs['island_count']} islands and {fs['node_count']} nodes.
The contact counts are distinct GDS cuts touching both the island conductor and li1 or met2.
The JSON gives their center coordinates and the labels on the connected conductors.
{full_stack_sentence}

| island | bbox (um) | mcon / via | met1 labels | li1 labels | merged in full stack | classification |
|---|---|---|---|---|---|---|
{isl}

**EM.** {limit_text}

Distributed W1 at {r['ir']['load_case']['point']} (met1-met5): **{em['status']}**.
{em['checked_edge_count']} edges checked, {em['fail_count']} failed, {em['unchecked_edge_count']} unchecked ({skipped}).
{worst} {most_utilized_via(em)} One merged via polygon is judged against one via's limit.

| net | worst metal edge | worst via edge |
|---|---|---|
{emrows}

{digital_block}

{full_stack_block}
## Reproduce

Follow the [measured-load reproduction commands](../README.md#reproduce-measured-loads)
to restore and unpack the source reports, regenerate the current table and run each scenario.

## Obligations (DR-0017)

| id | obligation | status | reason |
|---|---|---|---|
{chr(10).join(f"| {o['id']} | {o['obligation'] if 'obligation' in o else ''} | {o['status']} | {o['reason']} |" for o in r['obligations'])}
"""


def _fmt_mv(v, *, signed=False) -> str:
    return "-" if v is None else format(v, "+.4f" if signed else ".4f")


def render_digital(rec: dict) -> str:
    """The digital-load section: sources and levels (AC1), placement and balance
    (AC2), comparison against the no-digital baseline (AC3)."""
    r = rec["reduction"]
    d = r["ir"].get("digital_loads")
    if not isinstance(d, dict):
        return "**Digital-loaded static IR: not run.**"
    s = d["switching"]
    v = d["view"]
    inst = d["instances"]
    corr = d["correspondence_to_analog_case"]
    sens = corr.get("temperature_sensitivity")
    sens_text = ""
    if sens:
        sens_text = (f" The ff temperature pair at 1.95 V multiplies cell_leakage_power by {sens['factor_per_k']:.4f} per K "
                     f"({sens['ratio']:.0f}x over {sens['span_k']:g} K); extended over the {abs(v['dT_K']):g} K gap that is "
                     f"x{sens['extrapolated_factor_over_dT']:.2f} ({sens['extrapolated_current_a']*1e6:.1f} uA). "
                     "This extrapolation illustrates the temperature trend at fixed voltage.")
    pl = d["placement"]["verification"]
    g = pl["gds"]
    rows = "\n".join(f"| {p['pin']} | {p['local_source']} | {p['local_um']} | {p['composed_um']} | {p['interface_um']} | "
                     f"{p['difference_um']:g} |" for p in pl["ports"])
    omitted = ", ".join(f"{k.split('__')[1]} x{n}" for k, n in inst["omitted_physical_cells"].items())
    gds_text = (f": `{g['instance_cell']}` at {g['instance_disp_um']}, mirror {g['mirror']}, rot {g['rot']}, max difference "
                f"{g['max_difference_um']:g} um" if g["status"] == "verified" else f" ({g['status']})")
    sc = r["ir"]["digital_comparison"]
    cmp_rows, checks = [], []
    incomplete_comparison = False
    for stack, key in (("met1-met5", "met1_5"), ("li1 + mcon full stack", "full_stack")):
        c = sc.get(key) or {}
        if c.get("baseline") == "not run":
            continue
        for case, q in c["scenarios"].items():
            nets = q["per_rail"]
            incomplete_comparison |= q["delta_worst_mv"] is None
            cmp_rows.append(f"| {stack} | `{case}` | {q['digital_current_a']*1e6:.4f} | {q['digital_fraction_of_vdd']:.2%} | "
                            + " | ".join(_fmt_mv(nets[n]["delta_mv"]) for n in ("vdd", "vss")) + " | "
                            f"{_fmt_mv(c['baseline']['worst_case_droop_mv'])} | {_fmt_mv(q['worst_case_droop_mv'])} | "
                            f"{_fmt_mv(q['delta_worst_mv'], signed=True)} | {q['em']['status']} / {q['em']['fail_count']} | "
                            f"{q['em']['unchecked_edge_count']} | {q['unsolved_current_a']*1e6:g} |")
            inj = (q.get("injection_check") or {}).get("nets", {})
            checks.append(f"`{case}` ({stack}): " + "; ".join(
                f"{net} {inj[net]['clusters_matching']} of {inj[net]['clusters']} node clusters match, max "
                f"{inj[net]['max_cluster_difference_a']*1e9:.2f} nA, L1 {inj[net]['l1_fraction_of_instance_current']:.3%}"
                for net in ("vdd", "vss") if net in inj))
    snap = ""
    if isinstance(r["ir"].get("digital_loaded_met1_5_leakage"), dict):
        sr = r["ir"]["digital_loaded_met1_5_leakage"]["digital"]["snap_resolution"]
        snap = (f" Snap resolution on met1-met5: vdd median {sr['vdd']['median_um']:.2f} um, max {sr['vdd']['max_um']:.2f} um "
                f"({sr['vdd']['distinct_nodes']} distinct nodes for {sr['vdd']['instances']} instances); vss median "
                f"{sr['vss']['median_um']:.2f} um, max {sr['vss']['max_um']:.2f} um ({sr['vss']['distinct_nodes']} nodes).")
    sv = s["selected_view"]
    partial_note = (" Incomplete pairs show maxima over the solved nodes and omit the whole-block delta. "
                    "The per-rail deltas require a solution for every loaded island on that rail."
                    if incomplete_comparison else "")
    return f"""
**Digital loads for static IR: ESTIMATE, placed per instance ({d['level']}).** Analog case {d['analog_case']['point']}
(W1, {d['analog_case']['supply_v']:g} V, {d['analog_case']['temperature_c']:g} C); digital view `{v['liberty_corner']}`
(sha256 `{v['liberty_sha256'][:16]}`, {v['temperature_c']:g} C / {v['vdd_v']:g} V; dT {v['dT_K']:+g} K, dV {v['dV_V']:+g} V,
power direction {v['power_direction']}). Sources: DEF `{d['sources']['def']['path']}` sha256 `{d['sources']['def']['sha256'][:16]}`,
routed netlist sha256 `{d['sources']['routed_netlist']['sha256'][:16]}`, interface sha256
`{d['sources']['interface']['sha256'][:16]}`, floorplan sha256 `{d['sources']['floorplan']['sha256'][:16]}`, GDS sha256
`{d['sources']['gds']['sha256'][:16]}`.

* **Leakage** ({d['leakage']['method']}; {d['leakage']['window']}). Total
  {d['leakage']['total_a']*1e6:.4f} uA over {inst['matched']} instances (range {d['leakage']['instance_range_a'][0]*1e9:.3f} to
  {d['leakage']['instance_range_a'][1]*1e9:.3f} nA); every mapped view's total is in the JSON.
* **Switching** ({s['method']}; {s['unit']}). Window {s['window_ns'][0]}-{s['window_ns'][1]} ns of one Ts = 20 us period,
  {s['activity']['total_net_toggles']} toggles on {s['activity']['nets_toggling']} nets ({s['activity']['clock_tree_net_toggles']} on the
  clock tree; bus {s['activity']['bus']}); {s['attribution']}. Placed total {s['total_a']*1e6:.4f} uA over
  {sv['attributed_instance_count']} instances; {sv['unattributed_external_driver_a']*1e9:.3f} nA of pin charging on nets no routed
  instance drives (external) and {sv['held_at_zero_total_a']*1e9:.3f} nA on {len(sv['held_at_zero_instances'])} instances priced
  below zero are not placed. Icarus Verilog `{s['iverilog']}`, testbench sha256 `{s['testbench_sha256'][:16]}`.
  Omitted: {'; '.join(s['omitted'])}.
* **Correspondence to the analog case.** {corr['leakage']}.{sens_text} {corr['switching'].strip()}.
* **Placement and supply mapping.** {d['placement']['recipe']}; DEF `{d['placement']['def_design']}` at
  {d['placement']['def_units_per_um']} units/um; {d['placement']['frame']}; macro bbox x {d['placement']['bbox_whole_um']['x0']:g} to
  {d['placement']['bbox_whole_um']['x1']:g}, y {d['placement']['bbox_whole_um']['y0']:g} to {d['placement']['bbox_whole_um']['y1']:g} um.
  Instances: {inst['routed_netlist_instances']} in the routed netlist, {inst['def_components']} DEF components, **{inst['matched']} matched**
  by name with {len(inst['type_mismatch'])} type mismatches, {len(inst['unmatched_netlist'])} unmatched,
  {len(inst['placed_logic_not_in_netlist'])} placed but not in the netlist; omitted physical cells: {omitted}. Transform verified
  against interface.json's audited digital ports (max difference {pl['max_interface_difference_um']:g} um) and the GDS instance
  transform{gds_text}. {d['supply_mapping']['VPWR']} / {d['supply_mapping']['VGND']} from {d['supply_mapping']['source']},
  {d['supply_mapping']['applied']}.

| pin | local source | local (um) | composed (um) | interface.json (um) | difference (um) |
|---|---|---|---|---|---:|
{rows}

**Digital-loaded static IR** (`klt power` {rec['tools']['klt']}; {sc['baseline']}). Droop deltas are against that baseline.{partial_note}
The JSON gives each supply's residual against its measured and estimated loads and the ground residual against their sum.{snap}
{"; ".join(checks)}.

| stack | scenario | digital (uA) | of vdd | vdd droop delta (mV) | vss droop delta (mV) | baseline worst (mV) | worst (mV) | delta (mV) | EM status / fails | EM unchecked | unsolved current (uA) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|
{chr(10).join(cmp_rows) or "| — | not run | — | — | — | — | — | — | — | — | — | — |"}

The digital current never enters a measured sum; the per-instance figure is a Liberty estimate at the mapped view, so
O7 stays UNMET and #18 AC3 stays open.

{chr(10).join("- " + item + "." for item in d['deficiencies'])}
"""


def render_full_stack(rec: dict) -> tuple[str, str]:
    """The li1 + mcon full-stack sentence and its result block."""
    r = rec["reduction"]
    fs = r["ir"].get("full_stack_measured_loads")
    loaded = [q for q in (fs, r["ir"].get("digital_loaded_full_stack_leakage"),
                          r["ir"].get("digital_loaded_full_stack_leakage_switching")) if isinstance(q, dict)]
    if not loaded:
        return ("The full-stack evidence covers the pads-only census.", f"**Full stack with loads.** {fs or 'not run'}.")
    c = (r["ir"]["digital_comparison"].get("full_stack") or {}).get("scenarios", {})
    rows = []
    for q in loaded:
        d = q["digital"] if q["digital"].get("modelled") else None
        for n in q["nets"]:
            w = n.get("worst_case_node")
            node = f"{w['node_id']} {w['layer']} ({w['x_um']:.2f}, {w['y_um']:.2f})" if w else "-"
            delta = ""
            if d:
                dn = c.get(q["case"], {}).get("per_rail", {}).get(n["net"])
                delta = _fmt_mv(dn["delta_mv"], signed=True) if dn else "-"
            rows.append(f"| `{q['case']}` | {n['net']} | {n['current_a']*1e6:.4f} | {n['solved_island_count']} / "
                        f"{n['unsolved_island_count']} | {_fmt_mv(n['worst_case_droop_mv'])} | {node} | "
                        f"{sum(i.get('iterations') or 0 for i in n['islands'])} | "
                        f"{max((i.get('residual') or 0) for i in n['islands']):.1e} | "
                        f"{('%.4f uA estimate' % (d['current_a']*1e6)) if d else 'none'} | {delta} |")
    sentence = "Full-stack load coverage: " + "; ".join(
        f"`{q['case']}` {island_coverage(q['nets'])}" for q in loaded) + "."
    baseline_note = "" if isinstance(fs, dict) else "The full-stack analog-only baseline was not run. Droop deltas are unavailable."
    first = loaded[0]
    return sentence, f"""
**Full stack (li1 + mcon) with loads** (`klt power` {first['klt_version']}, {first['max_decomposition_cells']} decomposition cells,
iteration cap {first['max_ir_iterations']}; **partial**: no via cut counting, no device bodies, static loads). The response is
not retained (about 0.5 GB plain); the summary carries the KCL and path checks. The sampler taps are re-spread over the padded
island's full-stack nodes, so this is a third assumed allocation of the same measured load.
{baseline_note}

| scenario | net | attached (uA) | islands solved / unsolved | worst droop (mV) | worst node | iterations | residual | digital load | delta vs no digital (mV) |
|---|---|---:|---|---:|---|---:|---:|---|---:|
{chr(10).join(rows)}

{r.get('em', {}).get('full_stack_coverage', '')}
"""


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out-dir", type=Path, default=BLOCK / "records")
    ap.add_argument("--ir-dir", type=Path, default=IR, help="directory containing the IR inputs and solver outputs")
    ap.add_argument("--grid-dir", type=Path, help="original coupled grid directories (default: regenerate locally)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--record-id", help="pin the record id (otherwise now-<git sha8>)")
    ap.add_argument("--timestamp", help="ISO-8601 timestamp to record with --record-id")
    a = ap.parse_args(argv)
    if (a.record_id is None) != (a.timestamp is None):
        ap.error("--record-id and --timestamp go together")
    if a.record_id and Path(a.record_id).name != a.record_id:
        ap.error("--record-id must be a filename component")
    # Reduce and publish the same snapshot even when a solve is retried in place.
    with tempfile.TemporaryDirectory() as tmp:
        snapshot = Path(tmp)
        for source in input_files(a.ir_dir):
            dest = snapshot / source.name
            shutil.copyfile(source, dest)
            opener = gzip.open if dest.suffix == ".gz" else open
            with opener(dest, "rt") as stream:
                if redact_sim_metadata(json.load(stream)):
                    raise ValueError(f"{source.name}: private fields or client-local paths in record input")
        return publish(a, snapshot)


def publish(a, snapshot: Path) -> int:
    rec = build(a.record_id, a.timestamp, snapshot, a.grid_dir)
    for o in rec["reduction"]["obligations"]:
        o.setdefault("obligation", {"O5a": "ring-supply currents vddr1-vddr4 (transistor-level)",
                                    "O5d": "digital supply current / dynamic power; sampler's own vdd/vss current",
                                    "O7": "static IR with a digital load", "O8": "entropy statistics at the ratified Ts"}[o["id"]])
    md = render_md(rec)
    if a.dry_run:
        print(md[:4000])
        return 0
    result = mint_record(a.out_dir.resolve(), REPO, rec["record_id"], [], md,
                         {k: v for k, v in rec.items() if k not in RESERVED_RECORD_KEYS},
                         author=rec["author"], now=dt.datetime.fromisoformat(rec["timestamp_utc"]),
                         sha=rec["repo_sha"], supersedes=SUPERSEDES,
                         input_files={snapshot / Path(name).name: digest
                                      for name, digest in rec["artifact_sha256"].items()})
    if result is None:
        return 1
    print(rec["record_id"])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
