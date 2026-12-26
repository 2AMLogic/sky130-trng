#!/usr/bin/env python3
"""Reduce the fleet binding-corner jitter campaign of issue #600.

    reduce-fleet-jitter.py --emit-record REQDIR
    reduce-fleet-jitter.py --check records/<id>.json

REQDIR holds the 21 requests of make-ee-jitter-requests.py plus the exact
committed control deck in ``baseline-ctrl5/`` (``--prepare-baseline REQDIR``).
``klt sim --batch-set`` responses are located through the aggregate envelopes
saved as ``REQDIR/set-*.json`` (``requests[].report``; run from REQDIR); a
single ``klt sim`` response is ``<slot>/resp.json`` or ``<slot>/report.json``,
and a failed single run leaves its error envelope in ``<slot>/resp.stderr``.
A slot with no usable response is listed with its error; a failed baseline
control withholds every conclusion. No record is minted when a slot has neither
a response nor a recorded error, or when no slot has a usable response.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "layout" / "bin"))
sys.path.insert(0, str(HERE.parent / "bin"))
from _hashing import sha256_file  # noqa: E402
from evidence_record import (fleet_job_ids, mint_record, new_record_id, read_corner_bundle,  # noqa: E402
                             write_corner_bundle)
from loadmod import load_module  # noqa: E402
from replay_equal import replay_diff  # noqa: E402

EE = load_module("ee_probe_reducer", HERE / "reduce-ee-probes.py")
RD, JITTER, require = EE.RD, EE.JITTER, EE.require

BASELINE = "baseline-ctrl5"
VEHICLES = tuple(f"{config}-{process}" for config, process in JITTER.POINTS)
STAGES = {"ctrl5": 5, "ring3": 3}
ON_SHORT = EE.RUNS[:4]
LAGS = (1, 2, 4, 8, 16, 64, 256, 1024)
SLOTS = (BASELINE, *(f"{v}-{run}" for v in VEHICLES for run in EE.RUNS))
TYPE = "ee_fleet_jitter"
CLAIM = ("Fleet binding-corner (-40 C / 1.62 V) jitter draws for the bare five-stage ss and tt and "
         "three-stage ss vehicles; schematic level, unloaded ring, ideal rails.")


def prepare_baseline(outdir: Path) -> int:
    slot = outdir / BASELINE
    slot.mkdir(parents=True, exist_ok=False)
    request, _ = RD.MR.request_for("ctrl5", -40.0, 1.62)
    request["corners"]["process"] = ["ss"]
    request["options"]["threads_per_worker"] = 1
    request["backend"] = "batch"
    (slot / "netlist.cir").write_text(RD.MR.build_deck("ctrl5", 1.62))
    (slot / "request.json").write_text(json.dumps(request, indent=2) + "\n")
    (slot / "plan.json").write_text(json.dumps(
        {"config": "ctrl5", "process": "ss", "temp_c": -40, "vdd_v": 1.62}, indent=2) + "\n")
    return 0


def response_error(resp) -> str | None:
    """Why a response cannot be reduced, or None. Refusals and failed units land here."""
    if resp is None:
        return "no response retained"
    if resp.get("error"):
        return f"{resp['error'].get('code')}: {resp['error'].get('message')}"
    corners = resp.get("corners") or []
    if resp.get("status") != "pass" or len(corners) != 1 or corners[0].get("status") != "pass":
        bad = [f"{m['name']}={m['status']}" for c in corners for m in c.get("measurements", [])
               if m["status"] != "pass"]
        diags = sorted({d.get("code", "?") for c in corners for d in c.get("diagnostics", [])})
        return f"status {resp.get('status')}; {', '.join(bad + diags) or 'no unit detail'}"
    return None


def verify(name, plan, resp, deck: Path, request_path: Path):
    """Return ``(measurements, executed provenance, collecting client's klt version)``.

    The provenance stamp is what the fleet executed: runner, engine, PDK and
    model library. The client's own version is kept apart, because a host's klt
    can be re-provisioned while a campaign is in flight without changing any
    executed result.
    """
    request = json.loads(request_path.read_text())
    env = resp["environment"]
    process = "ss" if name == BASELINE else plan["process"]
    require((plan["process"], plan["temp_c"], plan["vdd_v"]) == (process, -40, 1.62), f"{name}: planned PVT")
    require(request["corners"] == {"process": [process], "temperature_c": [-40.0]}, f"{name}: request corner")
    require(env["netlist_sha256"] == sha256_file(deck), f"{name}: netlist digest mismatch")
    if name == BASELINE:
        config, noise_on = "ctrl5", True
        expected, _ = RD.MR.request_for("ctrl5", -40.0, 1.62)
        require(deck.read_text() == RD.MR.build_deck("ctrl5", 1.62), f"{name}: deck is not the control deck")
    else:
        vehicle = next(v for v in VEHICLES if name.startswith(f"{v}-"))
        run = name[len(vehicle) + 1:]
        config, proc = vehicle.split("-")
        noise_on = not run.endswith("-off")
        stop = "25u" if run.startswith("long") else "160n"
        require((plan["config"], proc, plan["noise_on"], plan["stop"], plan["seed_card"]) ==
                (config, process, noise_on, stop, EE.JITTER_SEEDS[run]), f"{name}: plan does not match slot")
        expected = JITTER.request_for(config, proc, stop)
        built = RD.MR.build_deck(config, 1.62).replace(".option seed=1", f".option seed={plan['seed_card']}")
        if not noise_on:
            built = built.replace(f" trnoise({RD.MR.NA} {RD.MR.NT} 0 0)", "")
        require(deck.read_text() == built, f"{name}: deck does not match the generator")
    for field in ("analysis", "measurements"):
        require(request.get(field) == expected[field], f"{name}: request {field} mismatch")
    sources = (env.get("transient_noise") or {}).get("sources", [])
    require(len(sources) == (STAGES[config] if noise_on else 0)
            and all(s["kind"] == "trnoise" for s in sources), f"{name}: noise provenance mismatch")
    require(env["backend"]["resolved"] == "batch" and fleet_job_ids(resp), f"{name}: not a fleet response")
    corner = resp["corners"][0]
    require(corner["process"] == process and corner["temperature_c"] == -40, f"{name}: executed corner")
    ms = {m["name"]: m for m in corner["measurements"]}
    require(set(ms) == {m["name"] for m in request["measurements"]}, f"{name}: measurement inventory")
    require(all(RD._finite_number(m["value"]) for m in ms.values()), f"{name}: non-finite measurement")
    remote = env.get("remote") or {}
    require(remote.get("runner_klt_version"), f"{name}: fleet response names no runner version")
    worker_pdk = (remote.get("worker_environment") or {}).get("pdk") or {}
    pdk_stamp = worker_pdk.get("stamp_text")
    require(worker_pdk.get("stamp_scope") == "executed" and isinstance(pdk_stamp, str) and pdk_stamp.strip(),
            f"{name}: missing executed worker PDK stamp")
    models_digest = remote.get("runner_models_lib_sha256")
    require(isinstance(models_digest, str) and re.fullmatch(r"[0-9a-f]{64}", models_digest),
            f"{name}: missing or invalid runner model library digest")
    stamp = {"pdk": pdk_stamp, "models_lib_sha256": models_digest,
             "engine": env["engine_version"], "klt": remote["runner_klt_version"]}
    return ms, stamp, resp["provenance"]["klt_version"]


def baseline_control(ms):
    measured = RD.estimator([ms[n]["value"] for n in RD.TC_NAMES])
    target = RD.load_control_targets()["ss"]
    tbar = measured["tbar"] / target["tbar"] - 1
    sigma = measured["sigma_1"] / target["sigma_1_raw"] - 1
    return {"tbar_s": measured["tbar"], "sigma_1_s": measured["sigma_1"],
            "committed_tbar_s": target["tbar"], "committed_sigma_1_s": target["sigma_1_raw"],
            "tbar_dev": tbar, "sigma_1_dev": sigma,
            "pass": abs(tbar) <= RD.TOL_TBAR_JITTER and abs(sigma) <= RD.TOL_SIGMA_BINDING}


def short_row(times):
    row = EE.accumulation(times[:21], (1, 8))
    one, eight = (row["lags"][k]["sigma_s"] for k in ("1", "8"))
    return {"period_s": row["period_s"], "sigma_1_s": one, "sigma_8_s": eight,
            "ratio_8": eight ** 2 / (8 * one ** 2) if one else None}


def long_pair(on_times, off_times):
    n_on = len(on_times) - 1
    lag20 = math.ceil(20e-6 / ((on_times[-1] - on_times[0]) / n_on))
    lags = sorted({*LAGS, lag20})
    on, off = EE.accumulation(on_times, lags), EE.accumulation(off_times, lags)
    require(min(on["span_s"], off["span_s"]) >= 20e-6, "long pair did not span 20 us")
    require(on["lags"]["1"]["sigma_s"] > 0, "noise-on long draw has zero sigma_1")
    var1 = on["lags"]["1"]["sigma_s"] ** 2 - off["lags"]["1"]["sigma_s"] ** 2
    rows = {}
    for k in lags:
        s_on, s_off = on["lags"][str(k)]["sigma_s"], off["lags"][str(k)]["sigma_s"]
        excess = s_on ** 2 - s_off ** 2
        rows[str(k)] = {
            "sigma_on_s": s_on, "sigma_off_s": s_off,
            "on_off_variance_ratio": s_on ** 2 / s_off ** 2 if s_off else None,
            "raw_ratio": s_on ** 2 / (k * on["lags"]["1"]["sigma_s"] ** 2),
            "floor_subtracted_ratio": excess / (k * var1) if var1 > 0 and excess > 0 else None,
            "disjoint_intervals": on["period_count"] // k,
        }
    return {"periods_on": on["period_count"], "periods_off": off["period_count"],
            "span_on_s": on["span_s"], "period_s": on["period_s"], "lag20": lag20, "lags": rows}


def vehicle_summary(vehicle, measured):
    have = lambda run: f"{vehicle}-{run}" in measured
    times = lambda run: EE.crossings(measured[f"{vehicle}-{run}"]["ro_rises"])
    draws = {run: short_row(times(run)) for run in (*ON_SHORT, "short-off") if have(run)}
    on = [draws[run] for run in ON_SHORT if run in draws]
    spread = None
    if len(on) >= 2:
        sigma = [d["sigma_1_s"] for d in on]
        ratio = [d["ratio_8"] for d in on]
        require(None not in ratio, f"{vehicle}: a noise-on short draw has zero sigma_1")
        spread = {"draws": len(on), "sigma_1_mean_s": statistics.mean(sigma),
                  "sigma_1_stdev_s": statistics.stdev(sigma), "sigma_1_min_s": min(sigma),
                  "sigma_1_max_s": max(sigma), "ratio_8_min": min(ratio), "ratio_8_max": max(ratio)}
    long = long_pair(times("long-1"), times("long-off")) if have("long-1") and have("long-off") else None
    return {"short": draws, "short_spread": spread, "long": long,
            "independent_long_noise_draws": int(have("long-1"))}


def reduce(chunks, netlist_path, request_path):
    require(sorted(name for name, _, _ in chunks) == sorted(SLOTS), "missing or duplicate slots")
    measured, inputs, missing, clients = {}, {}, {}, set()
    stamp = None
    for name, plan, resp in sorted(chunks):
        deck, request = netlist_path(name), request_path(name)
        inputs[name] = {"netlist_sha256": sha256_file(deck), "request_sha256": sha256_file(request),
                        "jobs": fleet_job_ids(resp)}
        error = response_error(resp)
        if error:
            missing[name] = error
            continue
        measured[name], executed, client = verify(name, plan, resp, deck, request)
        require(stamp is None or executed == stamp,
                f"{name}: mixed executed provenance: expected {stamp}, got {executed}")
        stamp = executed
        clients.add(client)
    control = baseline_control(measured[BASELINE]) if BASELINE in measured else None
    gate = bool(control and control["pass"])
    return {"provenance": stamp, "client_klt": sorted(clients),
            "inputs": inputs, "missing": missing, "control": control,
            "vehicles": {v: vehicle_summary(v, measured) for v in VEHICLES} if gate else None}


def num(value, scale=1.0, digits=3):
    return "unresolved" if value is None else f"{value * scale:.{digits}f}"


def render(result):
    c, prov = result["control"], result["provenance"]
    present = len(SLOTS) - 1 - sum(n != BASELINE for n in result["missing"])
    lines = ["## Fleet binding-corner jitter campaign", "",
             "All values are simulation-derived and provisional until silicon. Vehicles are bare, unloaded "
             "rings on ideal rails at -40 °C / 1.62 V; three-stage results say nothing about whether a loaded "
             "three-stage ring and buffer can drive a sampler.", "",
             f"Retained usable responses: {present} of {len(SLOTS) - 1} campaign requests, on the batch backend."]
    if prov:
        lines.append(f"Executed by the fleet runner klt {prov['klt']} / ngspice {prov['engine']} on "
                     f"{prov['pdk']} (model library sha256 `{prov['models_lib_sha256'][:16]}…`); collected "
                     f"by klt client(s) {', '.join(result['client_klt'])}.")
    if result["missing"]:
        lines += ["", "### Missing responses", "", "| Slot | Error |", "|---|---|"]
        lines += [f"| {n} | {e.replace('|', '/')} |" for n, e in sorted(result["missing"].items())]
    lines += ["", "### Baseline control", ""]
    if c is None:
        lines += ["No usable baseline control response. **No conclusion is drawn from the other draws.**", ""]
        return "\n".join(lines) + "\n"
    lines += ["The committed five-stage deck (record `20260825-060208-54f5715`, ss / -40 °C / 1.62 V):", "",
              "| Quantity | This run | Committed | Deviation | Tolerance |", "|---|---:|---:|---:|---:|",
              f"| period (ns) | {c['tbar_s'] * 1e9:.4f} | {c['committed_tbar_s'] * 1e9:.4f} | {c['tbar_dev']:+.3%} | ±{RD.TOL_TBAR_JITTER:.1%} |",
              f"| raw σ₁ (ps) | {c['sigma_1_s'] * 1e12:.3f} | {c['committed_sigma_1_s'] * 1e12:.3f} | {c['sigma_1_dev']:+.2%} | ±{RD.TOL_SIGMA_BINDING:.0%} |",
              "", f"Control **{'passes' if c['pass'] else 'fails'}**."]
    if not c["pass"]:
        lines += ["**No conclusion is drawn from the other draws.**", ""]
        return "\n".join(lines) + "\n"
    lines += ["", "### Short draws (first 20 periods after 20 ns)", "",
              "| Vehicle | Draw | Period (ns) | Raw σ₁ (ps) | Raw σ₈ (ps) | σ₈²/(8σ₁²) |",
              "|---|---|---:|---:|---:|---:|"]
    for v, row in result["vehicles"].items():
        for run, d in row["short"].items():
            lines.append(f"| {v} | {run} | {d['period_s'] * 1e9:.4f} | {d['sigma_1_s'] * 1e12:.3f} | "
                         f"{d['sigma_8_s'] * 1e12:.3f} | {num(d['ratio_8'])} |")
    lines += ["", "| Vehicle | Independent noise draws | σ₁ mean ± sample SD (ps) | σ₁ range (ps) | σ₈ ratio range |",
              "|---|---:|---:|---:|---:|"]
    for v, row in result["vehicles"].items():
        s = row["short_spread"]
        if s is None:
            lines.append(f"| {v} | fewer than 2 | unresolved | unresolved | unresolved |")
            continue
        lines.append(f"| {v} | {s['draws']} | {s['sigma_1_mean_s'] * 1e12:.3f} ± {s['sigma_1_stdev_s'] * 1e12:.3f} | "
                     f"{s['sigma_1_min_s'] * 1e12:.3f}–{s['sigma_1_max_s'] * 1e12:.3f} | "
                     f"{s['ratio_8_min']:.3f}–{s['ratio_8_max']:.3f} |")
    lines += ["", "### Long-lag variance against the matched noise-off floor", "",
              "One noise-on and one noise-off trajectory per vehicle, end-to-end detrended with the historical "
              "(1−k/N) divisor. `floor-subtracted` is (σ²on(k) − σ²off(k)) / (k·(σ²on(1) − σ²off(1))): 1 for "
              "independent accumulation. The last column counts disjoint k-period intervals in the single "
              "noise-on trajectory; overlapping intervals are correlated.", ""]
    for v, row in result["vehicles"].items():
        long = row["long"]
        lines += [f"#### {v} — {row['independent_long_noise_draws']} independent long draw(s)", ""]
        if long is None:
            lines += ["Long pair incomplete; not reduced.", ""]
            continue
        lines += [f"Period {long['period_s'] * 1e9:.4f} ns, {long['periods_on']} periods, observed span "
                  f"{long['span_on_s'] * 1e6:.3f} µs; the 20 µs lag is k = {long['lag20']}.", "",
                  "| k | σ on (ps) | σ off (ps) | on/off variance | raw ratio | floor-subtracted | disjoint intervals |",
                  "|---:|---:|---:|---:|---:|---:|---:|"]
        for k, r in long["lags"].items():
            lines.append(f"| {k} | {r['sigma_on_s'] * 1e12:.3f} | {r['sigma_off_s'] * 1e12:.3f} | "
                         f"{num(r['on_off_variance_ratio'], digits=2)} | {r['raw_ratio']:.3f} | "
                         f"{num(r['floor_subtracted_ratio'])} | {r['disjoint_intervals']} |")
        lines.append("")
    return "\n".join(lines) + "\n" + conclusion(result)


def conclusion(result):
    """The stated outcome. It names what is missing; it derives no rate ceiling."""
    at20, ratios = [], []
    for v, row in result["vehicles"].items():
        if row["long"]:
            ratio = row["long"]["lags"][str(row["long"]["lag20"])]["floor_subtracted_ratio"]
            at20.append(f"{v} {num(ratio)}")
            if ratio is not None:
                ratios.append(ratio)
        else:
            at20.append(f"{v} not measured")
    direction = ""
    if ratios:
        below = sum(r < 1 for r in ratios)
        if len(ratios) == 1:
            comparison = f"The one resolved ratio is {'below' if below else 'at or above'} 1"
        else:
            comparison = f"It is below 1 in {below} of the {len(ratios)} measured vehicles"
        direction = (f"{comparison}; below 1 means the variance in that one trajectory grew more slowly than "
                     "independent accumulation from its own one-period variance predicts. ")
    return "\n".join([
        "## Conclusion", "",
        "**The data cannot fix a raw-rate ceiling, and no candidate topology is proposed.** "
        "The floor-subtracted variance ratio at the 20 µs lag is: " + "; ".join(at20) + ". " + direction
        + "Each value comes "
        "from at most one trajectory, which holds one essentially independent 20 µs interval, so it is not an "
        "estimate of the ensemble accumulation law and no N, sample clock or ring count is re-derived from it.", "",
        "Missing measurement: the variance of the 20 µs accumulated phase across an ensemble of independent "
        "noise-on draws (with matched noise-off floors), on a ring and buffer that pass two-rail capture while "
        "loaded by the sampler DFF. Also unmeasured: loaded-buffer jitter, three-stage loop gain, the rest of "
        "the PVT grid, and sampled entropy. The `> 1 Mbps` target stays as written and unmet (operator ruling "
        "of 2026-12-20).", ""]) + "\n"


def check_record(path, *, corners_dir=None):
    rec = json.loads(Path(path).read_text())
    rid = rec["record_id"]
    cdir = Path(corners_dir) if corners_dir is not None else HERE / "corners" / rid
    require(rec["record_type"] == TYPE and rec["raw_bundle"] == f"sim/{RD.SLUG}/corners/{rid}/",
            "invalid fleet jitter citation")
    result = reduce(read_corner_bundle(cdir), lambda n: cdir / f"{n}.netlist.cir",
                    lambda n: cdir / f"{n}.request.json")
    differences = replay_diff(result, rec["fleet_jitter"], strict_types=True)
    require(not differences, "fleet jitter replay: " + "\n".join(differences))
    body = Path(path).with_suffix(".md").read_text().split("---\n", 1)[1].rsplit("\n---\n", 1)[0]
    require(body == render(result), "fleet jitter Markdown replay mismatch")
    print(f"record {rid} replays clean (fleet jitter)")
    return 0


def read_json(path: Path):
    return json.loads(path.read_text()) if path.is_file() and path.stat().st_size else None


def stderr_envelope(path: Path):
    """The ``--format json`` error envelope a failed single ``klt sim`` prints on stderr
    (after its progress lines, stdout left empty), or ``None``."""
    if not path.is_file():
        return None
    data = path.read_bytes()
    # klt starts the outer JSON object at column zero after any progress lines.
    start = data.rfind(b"\n{") + 1
    try:
        envelope = json.loads(data[start:])
    except ValueError:
        return None
    error = envelope.get("error") if isinstance(envelope, dict) else None
    if isinstance(error, dict) and any(isinstance(error.get(key), str) for key in ("code", "message")):
        return envelope
    return None


def load_responses(reqdir: Path):
    """Each slot's response, or ``None`` when REQDIR holds no trace of the slot."""
    attempts = {slot: [] for slot in SLOTS}
    for envelope in sorted(reqdir.glob("set-*.json")):
        for entry in (read_json(envelope) or {}).get("requests", []):
            slot = Path(entry["request"]).parent.name
            if slot not in attempts:
                continue
            if entry.get("report"):
                report = read_json(reqdir / entry["report"])
                require(report is not None, f"{slot}: {envelope.name} names a missing report {entry['report']}")
                attempts[slot].append(report)
            elif entry.get("error"):
                attempts[slot].append({"error": entry["error"]})

    responses = {}
    for slot, found in attempts.items():
        # Single runs follow the batch sets. Failed runs can leave stdout empty.
        for filename in ("report.json", "resp.json"):
            report = read_json(reqdir / slot / filename)
            if report is not None:
                found.append(report)
        error = stderr_envelope(reqdir / slot / "resp.stderr")
        if error is not None:
            found.append(error)
        usable = {json.dumps(r, sort_keys=True): r for r in found if response_error(r) is None}
        require(len(usable) <= 1, f"{slot}: several different usable responses")
        responses[slot] = next(iter(usable.values()), found[-1] if found else None)
    return responses


def emit(reqdir: Path):
    responses = load_responses(reqdir)
    untraced = sorted(n for n, r in responses.items() if r is None)
    require(not untraced, f"no record minted; no response or recorded error under {reqdir} for: "
                          f"{', '.join(untraced)}")
    chunks = [(n, json.loads((reqdir / n / "plan.json").read_text()), responses[n])
              for n in sorted(SLOTS)]
    result = reduce(chunks, lambda n: reqdir / n / "netlist.cir", lambda n: reqdir / n / "request.json")
    require(len(result["missing"]) < len(SLOTS), "no record minted; no slot has a usable response")
    now, sha, rid = new_record_id(REPO)
    cdir = HERE / "corners" / rid
    write_corner_bundle(cdir, reqdir, chunks, records_dir=HERE / "records", rid=rid)
    written = None
    try:
        written = mint_record(
            HERE / "records", REPO, rid,
            [f"# {rid} -- Raw-rate fleet jitter campaign", "", f"**Claim**: {CLAIM}", "",
             "**Level**: schematic-level transistor, fleet single-corner units", "",
             "**Status**: simulation-derived; provisional until silicon", "",
             f"**Analysis**: `sim/{RD.SLUG}/reduce-fleet-jitter.py`", "", "---", ""],
            render(result), {"slug": RD.SLUG, "record_type": TYPE, "claim": CLAIM, "level": "transistor",
                             "status": "simulation-derived; provisional until silicon",
                             "analysis": f"sim/{RD.SLUG}/reduce-fleet-jitter.py",
                             "testbench": f"sim/{RD.SLUG}/make-ee-jitter-requests.py",
                             "seed": "1-4 short noise draws, 5 long noise draw, matched noise-off controls",
                             "raw_bundle": f"sim/{RD.SLUG}/corners/{rid}/", "fleet_jitter": result},
            author="loom-builder@sky130-trng", now=now, sha=sha,
        )
    finally:
        if written is None:
            shutil.rmtree(cdir)
    return 0 if written is not None else 1


def main():
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--prepare-baseline", type=Path)
    mode.add_argument("--emit-record", type=Path)
    mode.add_argument("--check", type=Path)
    args = p.parse_args()
    if args.prepare_baseline:
        return prepare_baseline(args.prepare_baseline)
    return emit(args.emit_record) if args.emit_record else check_record(args.check)


if __name__ == "__main__":
    sys.exit(main())
