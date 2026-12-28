#!/usr/bin/env python3
"""Build a local klt power-measurement request from one verified #307 grid deck.

The coupled model retains its grid corner and fixed 1.8 V input levels.
Reset releases at 300 ns and all rings stay on. The bus
is quiet throughout. Average both clock phases and their edges over exactly
one 20 us period starting at the first rising edge (320 ns).
"""
import argparse
import json
import math
import re
import sys
import uuid
from pathlib import Path
from typing import NamedTuple

BLOCK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BLOCK))
sys.path.insert(0, str(BLOCK.parents[1] / "layout/bin"))
sys.path.insert(0, str(BLOCK.parents[0] / "bin"))
from active_power import COUPLED_MATRIX_RECORD, SUPPLIES, nonnegative
from evidence_paths import redact_sim_metadata
from _hashing import sha256_bytes, sha256_file, sha256_text
from replay_equal import replay_equal

RAILS = (*SUPPLIES, "vss")
WINDOWS_NS = {"cycle": (320, 20320), "high": (320, 10280), "low": (10280, 20320), "w1": (50, 250)}
STEPS_PS = (20, 50, 100)
# W1 (50-250 ns) is re-measured by the full-period run on #307's own deck,
# models and stimulus: the engine build is the one input that may have moved.
W1_ENGINE_TOLERANCE = 0.02
# A batch unit must fit the fleet's 3,600 s whole-job ceiling (timeout + 120 s).
TIMEOUTS_S = {"local": {"timeout_s": 7200}, "batch": {"timeout_s": 3000, "poll_timeout_s": 3500}}


def active_deck(source: bytes) -> str:
    """Apply the full-period stimulus to a grid netlist, preserving the circuit."""
    template = source.decode().splitlines()
    cards = {
        "Vclk clk 0 PULSE(0 1.8 320n 100p 100p 49.8n 100n)": "Vclk clk 0 PULSE(0 1.8 320n 100p 100p 9959.9n 20u)",
        "Vrstn rst_n 0 PULSE(0 1.8 300n 100p 100p 10u 20u)": "Vrstn rst_n 0 PULSE(0 1.8 300n 100p 100p 30u 60u)",
    }
    for idx in range(1, 5):
        prefix = f"Ven{idx} en{idx} 0 PULSE(0 1.8 5n 100p 100p "
        cards[prefix + "1u 2u)"] = prefix + "30u 60u)"
    if any(template.count(src) != 1 for src in cards):
        raise ValueError("grid clock, reset or ring stimulus changed")
    lines = []
    for line in template:
        if line == ".option scale=1u":
            line += " KLU"
        elif line in cards:
            line = cards[line]
        elif line.startswith(("Vbus_", "Vout_ready ")):
            line = " ".join(line.split()[:3]) + " DC 0"
        elif line.startswith(".save "):
            continue
        lines.append(line)
    lines.append(".save " + " ".join(f"i(V{rail})" for rail in RAILS) + " v(clk) v(rst_n) v(en1)")
    return "\n".join(lines) + "\n"


class GridPoint(NamedTuple):
    name: str
    request: dict
    corners: dict
    source: bytes
    coupled_sha256: str


def coupled_matrix():
    return json.loads((BLOCK / "records" / COUPLED_MATRIX_RECORD).read_text())["reduction"]


def read_grid(grid, matrix, measured_deck_sha=None):
    request = json.loads((grid / "request.json").read_text())
    source = (grid / request["netlist"]).read_bytes()
    plan = json.loads((grid / "plan.json").read_text())
    if sha256_bytes(source) != plan["netlist_sha256"]:
        raise ValueError(f"{grid.name}: grid differs from its generated plan")
    reference = next(p for p in matrix["points"] if p["source"] == grid.name)
    # One SPICE comment contains the generator's absolute Liberty path. Use
    # the measured #307 directory when preparing, reducing and replaying a full-period run.
    # The filename and every circuit card are still covered by the deck hash.
    directory = Path(reference["digital_deck"]["liberty_deck"]).parent.as_posix().encode()
    archived = re.sub(rb"(?m)^(\* Liberty deck: )[^\r\n]*/",
                      lambda match: match[1] + directory + b"/", source, count=1)
    # Earlier runs could retain the measurement host's directory instead.
    # With their original grid, use those bytes only on an exact digest match.
    measured = archived
    if measured_deck_sha and source != archived and sha256_text(active_deck(source)) == measured_deck_sha:
        measured = source
    return GridPoint(grid.name, request, plan["corners"], measured, sha256_bytes(archived))


def period_request(grid, step_ps, attempt, backend):
    if step_ps not in STEPS_PS:
        raise ValueError("unsupported transient step")
    if backend not in TIMEOUTS_S:
        raise ValueError("unsupported backend")
    attempt = attempt if attempt is not None else uuid.uuid4().hex
    if not isinstance(attempt, str) or not re.fullmatch("[0-9a-f]{32}", attempt):
        raise ValueError("invalid active-period attempt identifier")
    measures = []
    for name, (start, stop) in WINDOWS_NS.items():
        for rail in RAILS:
            key = f"i_{rail}_{name}"
            measures.append({"name": key, "spice": f".meas tran {key} AVG i(V{rail}) FROM={start}n TO={stop}n"})
    for node in ("rst_n", "en1"):
        key = f"min_{node}"
        measures.append({"name": key, "spice": f".meas tran {key} MIN v({node}) FROM=320n TO=20320n"})
    # klt carries measurement names into both the corner deck and the report.
    # ngspice emits this name only after it reaches the end of this attempt.
    key = f"completed_{attempt}"
    measures.append({"name": key, "spice": f".meas tran {key} FIND v(rst_n) AT=20320n"})
    request = grid.request.copy()
    request["options"] = request["options"].copy()
    request.pop("batch")
    if backend == "batch":
        request["batch"] = {"poll_timeout_s": TIMEOUTS_S["batch"]["poll_timeout_s"]}
    request.update(backend=backend, measurements=measures, analysis={"kind": "tran", "args": f"{step_ps}p 20321n"})
    request["options"].update(timeout_s=TIMEOUTS_S[backend]["timeout_s"],
                              ngspice_init=["set num_threads=1", "set ng_nomodcheck"])
    return request


def prepare(grid, step_ps, attempt=None, backend="local", measured_deck_sha=None):
    point = read_grid(grid, coupled_matrix(), measured_deck_sha)
    return period_request(point, step_ps, attempt, backend), active_deck(point.source)


def attempt_id(request):
    names = [m["name"].removeprefix("completed_") for m in request["measurements"] if m["name"].startswith("completed_")]
    if len(names) != 1 or not re.fullmatch("[0-9a-f]{32}", names[0]):
        raise ValueError("request has no unique completion measurement")
    return names[0]


def check_engine_measurements(log, values, step_ps):
    """Match the report to ngspice's completed measurements and actual intervals."""
    matches = {}
    for line in log.splitlines():
        fields = line.split("=", 1)
        name = fields[0].strip()
        if len(fields) == 2 and name in values:
            if name in matches:
                raise ValueError(f"duplicate ngspice measurement: {name}")
            matches[name] = fields[1].strip()
    if set(matches) != set(values):
        raise ValueError("ngspice log lacks this attempt's completed measurements")
    for name, result in matches.items():
        if not result or float(result.split()[0]) != values[name]:
            raise ValueError(f"{name}: report value differs from the ngspice log")
        if name.startswith("i_"):
            interval = re.fullmatch(r".+?\s+from=\s*(\S+)\s+to=\s*(\S+)", result)
            start, stop = WINDOWS_NS[name.rsplit("_", 1)[1]]
            # ngspice prints the actual endpoint on its integration mesh and
            # rounds timestamps to six significant digits.
            tolerance = step_ps * 1e-12 + 0.05e-9
            if not interval or not all(abs(float(actual) - expected * 1e-9) <= tolerance
                                       for actual, expected in zip(interval.groups(), (start, stop))):
                raise ValueError(f"{name}: ngspice measurement window differs from request")


def public_capture(evidence, request):
    """Keep the requested measurements replayable without publishing run paths."""
    names = {m["name"] for m in request["measurements"]}
    cards = [line for line in evidence["corner_deck"].splitlines() if line.startswith((".meas ", "tran "))]
    results = [line for line in evidence["engine_log"].splitlines() if line.partition("=")[0].strip() in names]
    report = json.loads(evidence["report"])
    redact_sim_metadata(report)
    run_request = json.loads(evidence["request"])
    if redact_sim_metadata(run_request):
        raise ValueError("expected a portable active-period request")
    capture = {
        "request": json.dumps(run_request, indent=2),
        "report": json.dumps(report, indent=2),
        "corner_deck": "\n".join(cards),
        "engine_log": "\n".join(results),
    }
    if redact_sim_metadata(capture):
        raise ValueError("client-local path in measurement evidence")
    return capture


def reduce_report(grid, output, request, deck):
    matrix = coupled_matrix()
    point = read_grid(grid, matrix, sha256_text(deck))
    executed, = (output / "run").glob("*/corner.cir")
    if deck != active_deck(point.source) or sha256_text(deck) != sha256_file(output / request["netlist"]):
        raise ValueError("active-period deck hash mismatch")
    files = {"request": output / "request.json", "report": output / "report.json",
             "corner_deck": executed, "engine_log": executed.parent / "ngspice.log"}
    evidence = public_capture({key: path.read_text() for key, path in files.items()}, request)
    return observation(point, request, evidence, matrix) | {"run_evidence": evidence}


def executed_identity(report, backend):
    """The model library, PDK and engine the run actually executed, per backend.

    A local report digests the model library it executed itself. A batch report
    digests the library the client staged; the executed identity is the
    runner's, which the report carries under ``environment.remote`` together
    with the client/runner comparison.
    """
    env = report["environment"]
    if env.get("backend", {}).get("resolved", "local") != backend:
        raise ValueError(f"report backend is not {backend}")
    pdk = report["provenance"].get("pdk") or {}
    engine = (env.get("engine_build") or {}).get("binary_sha256")
    if backend == "local":
        return {"library": env.get("models_lib_sha256") if env.get("models_lib_sha256_scope") == "local" else None,
                "pdk": (pdk.get("name"), pdk.get("version")), "engine": engine}
    remote = env.get("remote") or {}
    worker = remote.get("worker_environment") or {}
    wpdk = worker.get("pdk") or {}
    wengine = (worker.get("simulator") or {}).get("binary_sha256")
    # The client/worker engine comparison moved under worker_environment.
    engine_comparison = worker.get("engine_build_comparison", remote.get("engine_build_comparison"))
    if (env.get("engine_host") != "worker" or remote.get("state") != "done"
            or str(remote.get("exit_code")) != "0" or remote.get("runner_compatibility") != "match"
            or (remote.get("models_lib_comparison") or {}).get("status") != "match"
            or not isinstance(engine_comparison, dict) or not engine_comparison.get("status")
            or wpdk.get("stamp_scope") != "executed"
            or (worker.get("pdk_stamp_comparison") or {}).get("status") != "match"
            or not wengine or engine != wengine):
        raise ValueError("fleet report lacks a matched, executed runner identity")
    return {"library": remote.get("runner_models_lib_sha256"),
            "pdk": (wpdk.get("variant"), wpdk.get("stamp_text")), "engine": engine,
            "engine_comparison": engine_comparison["status"]}


def check_model_provenance(report, matrix, point, corner, backend="local"):
    """Match the executed model library and PDK to the #307 worker."""
    reference = next((p for p in matrix["points"] if p["source"] == point), None)
    if reference is None or corner != (reference["process"], reference["temperature_c"], reference["vdd_v"]):
        raise ValueError(f"{point}: report corner is not the corresponding #307 point")
    source = next(s for s in matrix["sources"] if s["dir"] == reference["source"])
    remote = source["remote"]
    library = remote.get("runner_models_lib_sha256")
    executed = executed_identity(report, backend)
    if not library or executed["library"] != library:
        raise ValueError(f"{point}: executed model library differs from #307 (expected {library}, "
                         f"reported {executed['library']})")
    expected = remote["worker_environment"]["pdk"]
    if not expected.get("stamp_text") or executed["pdk"] != (expected["variant"], expected["stamp_text"]):
        raise ValueError(f"{point}: executed PDK differs from #307 (expected {expected['variant']} "
                         f"{expected.get('stamp_text')}, reported {executed['pdk'][0]} {executed['pdk'][1]})")
    return executed


def observation(grid, request, evidence, matrix):
    """Reduce the public report, measurement cards and engine output lines."""
    report = json.loads(evidence["report"])
    corner, = report["corners"]
    env = report["environment"]
    if (report["status"] != "pass" or corner["status"] != "pass"
            or corner["engine_exit_code"] != 0 or corner["engine_killed_by_signal"] is not None):
        raise ValueError(f"{grid.name}: incomplete transient")
    digest = sha256_text(active_deck(grid.source))
    if digest != env["netlist_sha256"]:
        raise ValueError("active-period deck hash mismatch")
    if json.loads(evidence["request"]) != request:
        raise ValueError("active-period request mismatch")
    cards = evidence["corner_deck"].splitlines()
    expected = [m["spice"] for m in request["measurements"]]
    if ([line for line in cards if line.startswith(".meas ")] != expected
            or [line for line in cards if line.startswith("tran ")] != ["tran " + request["analysis"]["args"]]):
        raise ValueError("executed transient or measurement windows differ from request")
    pvt = grid.corners
    voltages = {k: v[0] for k, v in pvt["supply_v"].items()}
    if ([corner["process"]] != pvt["process"] or [corner["temperature_c"]] != pvt["temperature_c"]
            or corner["supply_v"] != voltages or len(set(voltages.values())) != 1):
        raise ValueError("report corner differs from grid point")
    volts = voltages["Vvdd"]
    backend = request["backend"]
    executed = check_model_provenance(report, matrix, grid.name, (corner["process"], corner["temperature_c"], volts), backend)
    if backend == "batch":
        # This self-contained netlist is the sole staged circuit. On batch
        # the top-level digest was collected on the client after the run.
        remote = env["remote"]
        closure = remote.get("runner_netlist_closure")
        if (remote.get("netlist_closure_verified_by") != "worker"
                or not isinstance(closure, list) or len(closure) != 1
                or not isinstance(closure[0], dict) or closure[0].get("sha256") != digest):
            raise ValueError(f"{grid.name}: worker-verified netlist closure differs from the active-period deck")
    reference = next(p for p in matrix["points"] if p["source"] == grid.name)
    worker_engine = next(s for s in matrix["sources"] if s["dir"] == grid.name)["remote"]["worker_environment"]["simulator"]["binary_sha256"]
    values = {m["name"]: m["value"] for m in corner["measurements"] if m["status"] == "pass"}
    if (len(values) != len(corner["measurements"])
            or set(values) != {m["name"] for m in request["measurements"]}):
        raise ValueError("report lacks this attempt's full-period measurements")
    attempt = attempt_id(request)
    completion = "completed_" + attempt
    step_ps = int(request["analysis"]["args"].split("p ", 1)[0])
    check_engine_measurements(evidence["engine_log"], values, step_ps)
    if evidence != public_capture(evidence, request):
        raise ValueError("expected public measurement evidence; rerun active-period.py --reduce")
    if (not all(math.isfinite(v) for v in values.values())
            or min(values["min_rst_n"], values["min_en1"], values[completion]) < 1.75):
        raise ValueError("unresolved reset/enable or non-finite measurements")
    currents, powers = {}, {}
    for window in ("high", "low", "cycle", "w1"):
        rails = {rail: -values[f"i_{rail}_{window}"] for rail in SUPPLIES}
        if not all(nonnegative(v) for v in rails.values()):
            raise ValueError(f"{window}: invalid delivered current")
        powers[window] = volts * sum(rails.values()) * 1e6
        currents[window] = rails
    # ngspice rounds its measurement text; allow for the last integration step.
    if not replay_equal(powers["cycle"], .498 * powers["high"] + .502 * powers["low"], rel=1e-4):
        raise ValueError("full-cycle power disagrees with the two phase integrals")
    w1_307 = volts * sum(reference["power"]["currents_a"][r]["w1_a"] for r in SUPPLIES) * 1e6
    if abs(powers["w1"] / w1_307 - 1) > W1_ENGINE_TOLERANCE:
        raise ValueError(f"{grid.name}: W1 power {powers['w1']:.2f} uW differs from #307's {w1_307:.2f} uW "
                         "beyond the engine-rebuild tolerance")
    return {"process": corner["process"], "temp_c": corner["temperature_c"], "vdd_v": volts,
            "source": grid.name, "clock_period_ns": 20000, "window_ns": [320, 20320],
            "clock_high_ns": 9960, "rings_on": True, "reset_released": True, "bus": "quiet",
            "backend": backend, "transient": request["analysis"], "ngspice_init": request["options"]["ngspice_init"],
            "delivered_cycle_a": currents["cycle"], "delivered_high_a": currents["high"],
            "delivered_low_a": currents["low"], "return_cycle_a": values["i_vss_cycle"],
            "phase_power_uw": powers, "measured_digital_leakage_uw": None, "measured_digital_switching_uw": None,
            "regenerated_grid_deck_sha256": sha256_bytes(grid.source), "active_deck_sha256": digest,
            "attempt_id": attempt, "step_ps": step_ps,
            "request_sha256": sha256_text(evidence["request"]), "report_sha256": sha256_text(evidence["report"]),
            "measurement_cards_sha256": sha256_text(evidence["corner_deck"]),
            "measurement_log_sha256": sha256_text(evidence["engine_log"]),
            "klt": report["provenance"]["klt_version"], "pdk": report["provenance"]["pdk"]["version"],
            "model_library_sha256": executed["library"], "ngspice": env["engine_version"],
            "ngspice_binary_sha256": env["engine_build"]["binary_sha256"],
            # The same deck, models and stimulus govern W1 here and in #307; the
            # engine build is the one input that may have moved since.
            "engine_binary_same_as_307": executed["engine"] == worker_engine,
            "engine_comparison": executed.get("engine_comparison", "local"),
            "w1_power_uw": powers["w1"],
            "w1_power_uw_307": w1_307}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("grid", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--step-ps", type=int, choices=STEPS_PS, default=50)
    parser.add_argument("--backend", choices=TIMEOUTS_S, default="local")
    parser.add_argument("--reduce", action="store_true", help="read report.json and print verified cycle data")
    args = parser.parse_args()
    saved = json.loads((args.output / "request.json").read_text()) if args.reduce else {}
    attempt = attempt_id(saved) if args.reduce else None
    backend = saved.get("backend", "local") if args.reduce else args.backend
    measured_sha = sha256_file(args.output / saved["netlist"]) if args.reduce else None
    req, deck = prepare(args.grid, args.step_ps, attempt, backend, measured_sha)
    if args.reduce:
        print(json.dumps(reduce_report(args.grid, args.output, req, deck), indent=2))
    else:
        args.output.mkdir(parents=True, exist_ok=True)
        (args.output / req["netlist"]).write_text(deck)
        (args.output / "request.json").write_text(json.dumps(req, indent=2) + "\n")
