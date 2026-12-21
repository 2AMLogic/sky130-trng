#!/usr/bin/env python3
"""Reduce the scoped local EE probes for PR #620 from archived klt responses."""
from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import statistics
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "layout" / "bin"))
sys.path.insert(0, str(HERE.parent / "bin"))
from _hashing import sha256_file  # noqa: E402
from evidence_record import (mint_record, new_record_id, read_corner_bundle, write_corner_bundle)  # noqa: E402
from loadmod import load_module  # noqa: E402
from replay_equal import replay_diff  # noqa: E402

RD = load_module("raw_rate_reducer", HERE / "reduce.py")
JITTER = load_module("ee_jitter_requests", HERE / "make-ee-jitter-requests.py")
BUFFER = load_module("ee_buffer_requests", HERE / "make-ee-buffer-requests.py")
RUNS = ("short-1", "short-2", "short-3", "short-4", "short-off", "long-1", "long-off")
BUFFER_SLOTS = {
    "ring5-p1-n1-cld0.5f", "ring3-p1-n1-cld0.25f", "ring3-p1-n1-cld1f",
    "ring3-p1-n1-cld2f", *(f"ring3-p{p}-n{n}-cld0.5f"
                          for p, n in ((1, 1), (1, 2), (2, 1), (1, 4), (4, 1), (2, 2), (4, 4))),
}
SLOTS = {"baseline-ctrl5", "baseline-sc5", *(f"jitter-{run}" for run in RUNS),
         *(f"buffer-{slot}" for slot in BUFFER_SLOTS)}
TYPE = "ee_local_probes"
JITTER_SEEDS = {"short-1": 1, "short-2": 2, "short-3": 3, "short-4": 4,
                "short-off": 1, "long-1": 5, "long-off": 5}
# The 20261221-055902-16d5a0f9 record predates execution notes; its published
# body carries this sentence and replay must keep reproducing it byte for byte.
LEGACY_RID = "20261221-055902-16d5a0f9"
LEGACY_NOTE = ("The multi-corner baseline batch submit failed before upload because the AWS CLI was unavailable; "
               "an isolated AWS CLI credential probe also reported no credentials. "
               "These are scoped single-corner characterization runs.")
CLAIM = "Single-corner electrical diagnostics of the raw-rate options; fleet PVT and loaded jitter remain open."


def require(condition, message):
    if not condition:
        raise RD.ReductionError(message)


def check_slot_geometry(name, plan, deck_text):
    """Tie the named slot, its saved plan and the executed deck together."""
    if name.startswith("jitter-"):
        run = name[len("jitter-"):]
        seed = re.findall(r"^\.option\s+seed=(\d+)", deck_text, re.M)
        require(plan["seed_card"] == JITTER_SEEDS[run] and seed == [str(JITTER_SEEDS[run])],
                f"{name}: jitter seed does not match the named draw")
        require(bool(re.search(r"^V\S+\s.*\btrnoise\(", deck_text, re.M | re.I)) == (not run.endswith("-off")),
                f"{name}: deck noise sources do not match the named draw")
    elif name.startswith("buffer-ring"):
        m = re.fullmatch(r"buffer-ring(\d+)-p(\d+)-n(\d+)-cld(\S+)f", name)
        require(m is not None, f"{name}: unparseable buffer slot")
        stages, p_count, n_count = (int(m[i]) for i in (1, 2, 3))
        cld = float(m[4])
        require((plan["stages"], plan["p_count"], plan["n_count"], plan["cld_ff"]) ==
                (stages, p_count, n_count, cld), f"{name}: plan does not match the named geometry")
        ring = [ln for ln in deck_text.splitlines() if re.match(r"x(?:g|\d+)A\s", ln)]
        require(len(ring) == stages and all(f"cld={cld:g}f" in ln.split() for ln in ring),
                f"{name}: executed ring stages/load do not match the named geometry")
        probe = re.search(r"^\.subckt ro_probe_buf\b.*?^\.ends\b", deck_text, re.M | re.S)
        require(probe is not None, f"{name}: missing probe buffer")
        require(len(re.findall(r"^XMp\d+\s", probe.group(), re.M)) == p_count and
                len(re.findall(r"^XMn\d+\s", probe.group(), re.M)) == n_count,
                f"{name}: executed buffer devices do not match the named geometry")
        ic = re.search(r"^\.ic\s+(.*)$", deck_text, re.M)
        require(ic is not None and len(re.findall(r"v\(", ic.group(1))) == stages,
                f"{name}: initial conditions do not match the named stage count")


def verified_measurements(name, plan, resp, deck, request_path):
    request = json.loads(request_path.read_text())
    env = resp["environment"]
    proc, temp, vdd = ("ff", 125.0, 1.98) if name.startswith(("buffer-", "baseline-sc5")) else ("ss", -40.0, 1.62)
    require((plan["process"], plan["temp_c"], plan["vdd_v"]) == (proc, temp, vdd),
            f"{name}: unexpected planned PVT")
    require(request["netlist"] == "netlist.cir" and request["corners"] ==
            {"process": [proc], "temperature_c": [temp]}, f"{name}: request corner mismatch")
    require(env["netlist_sha256"] == sha256_file(deck), f"{name}: netlist digest mismatch")
    check_slot_geometry(name, plan, deck.read_text())
    supply = re.search(r"^Vddr(?:A)?\s+\S+\s+0\s+dc\s+(\S+)", deck.read_text(), re.M | re.I)
    require(supply is not None and float(supply.group(1)) == vdd, f"{name}: applied supply mismatch")
    if name.startswith("jitter-"):
        noise_on = not name.endswith("-off")
        sources = (env.get("transient_noise") or {}).get("sources", [])
        require(plan["noise_on"] == noise_on and
                (len(sources) == 5 and all(src["kind"] == "trnoise" for src in sources)
                 if noise_on else not sources), f"{name}: noise provenance mismatch")
        stop = "25u" if name.startswith("jitter-long") else "160n"
        require(plan["config"] == "ctrl5" and plan["settle"] == JITTER.SETTLE and plan["stop"] == stop,
                f"{name}: conflicting jitter plan")
        expected = JITTER.request_for("ctrl5", proc, stop)
    elif name.startswith("buffer-"):
        expected = BUFFER.request()
    else:
        expected, _ = RD.MR.request_for(name.removeprefix("baseline-"), temp, vdd)
    for field in ("analysis", "measurements"):
        require(request.get(field) == expected[field], f"{name}: request {field} mismatch for this slot")
    require(env["backend"]["resolved"] == "local" and env["netlist_source"] == "schematic"
            and env["models_lib_sha256_scope"] == "local", f"{name}: execution provenance mismatch")
    require(resp["status"] == "pass" and len(resp["corners"]) == 1,
            f"{name}: incomplete response")
    corner = resp["corners"][0]
    require(corner["status"] == "pass" and corner["process"] == proc
            and corner["temperature_c"] == temp, f"{name}: executed corner mismatch")
    ms = {m["name"]: m for m in corner["measurements"]}
    require(len(ms) == len(corner["measurements"]) and set(ms) ==
            {m["name"] for m in request["measurements"]}, f"{name}: measurement inventory mismatch")
    for m in ms.values():
        require(m["status"] == "pass" and RD._finite_number(m["value"]), f"{name}: bad {m['name']}")
    prov = resp["provenance"]
    require(prov["pdk"]["name"] == "sky130A" and prov["pdk"]["version"],
            f"{name}: missing PDK version")
    provenance = {
        "pdk": prov["pdk"]["version"], "models_lib_sha256": env["models_lib_sha256"],
        "engine": env["engine_version"], "engine_sha256": env["engine_build"]["binary_sha256"],
        "klt": prov["klt_version"], "backend": env["backend"]["resolved"],
    }
    return ms, provenance


def crossings(measurement):
    c = measurement["crossings"]
    t = c["times"]
    require(not c["truncated"] and measurement["value"] == len(t) and
            c["edges"] == ["rise"] * len(t) and all(RD._finite_number(x) for x in t) and
            all(a < b for a, b in zip(t, t[1:])), "invalid or truncated rising crossings")
    return t


def accumulation(times, lags):
    """Use the historical end-to-end detrending/divisor for an N-period span."""
    n = len(times) - 1
    require(n >= 20, "fewer than 20 measured periods")
    period = (times[-1] - times[0]) / n
    result = {"period_s": period, "span_s": times[-1] - times[0], "period_count": n, "lags": {}}
    for k in lags:
        require(0 < k < n, f"lag {k} outside measured span of {n} periods")
        residuals = [(times[i + k] - times[i]) - k * period for i in range(n + 1 - k)]
        sigma = math.sqrt(statistics.fmean(x * x for x in residuals) / (1 - k / n))
        result["lags"][str(k)] = {"sigma_s": sigma, "mean_span_s": k * period,
                                  "overlapping_intervals": len(residuals)}
    return result


def jitter_summary(measured):
    times = {run: crossings(measured[f"jitter-{run}"]["ro_rises"]) for run in RUNS}
    short = {run: accumulation(times[run][:21], (1, 2, 4, 8)) for run in RUNS[:5]}
    # Select an integer lag at least 20 us using the measured noise-on period.
    mean_period = (times["long-1"][-1] - times["long-1"][0]) / (len(times["long-1"]) - 1)
    lag20 = math.ceil(20e-6 / mean_period)
    lags = (1, 2, 4, 8, 16, 64, 256, 1024, lag20)
    long = {run: accumulation(times[run], lags) for run in RUNS[5:]}
    require(all(row["span_s"] >= 20e-6 for row in long.values()),
            "long pair did not span the historical 20 us operating interval")
    on, off = (long[run]["lags"] for run in RUNS[5:])
    for key, row in on.items():
        k = int(key)
        require(on["1"]["sigma_s"] > 0, "long noise-on jitter is zero")
        row["raw_variance_ratio"] = row["sigma_s"] ** 2 / (k * on["1"]["sigma_s"] ** 2)
        variance = row["sigma_s"] ** 2 - off[key]["sigma_s"] ** 2
        row["quadrature_sigma_s"] = math.sqrt(variance) if variance > 0 else None
    sigma1 = [short[run]["lags"]["1"]["sigma_s"] for run in RUNS[:4]]
    return {"short": short, "long": long, "lag20": lag20,
            "short_noise_sigma1_mean_s": statistics.mean(sigma1),
            "short_noise_sigma1_stdev_s": statistics.stdev(sigma1)}


def buffer_summary(ms, vdd):
    val = lambda name: ms[name]["value"]
    rise = crossings(ms["roA_rises"])
    d_level_counts = {"low": 0, "high": 0, "ambiguous": 0}
    correct = 0
    for i in range(10):
        d_min, d_max = val(f"robA_{i}_min"), val(f"robA_{i}_max")
        q_min, q_max = val(f"q_{i}_min"), val(f"q_{i}_max")
        if d_max <= 0.1 * vdd:
            d_level_counts["low"] += 1
            correct += q_max <= 0.1 * vdd
        elif d_min >= 0.9 * vdd:
            d_level_counts["high"] += 1
            correct += q_min >= 0.9 * vdd
        else:
            d_level_counts["ambiguous"] += 1
    p = {rail: -val(f"i_{rail}") * vdd * 1e6 for rail in ("VddrA", "Vbuf", "Vdff")}
    qualified = d_level_counts["low"] + d_level_counts["high"]
    return {
        "ro_rises": len(rise), "period_s": (rise[-1] - rise[0]) / (len(rise) - 1) if len(rise) >= 2 else None,
        "ring_vmin": val("roA_min"), "ring_vmax": val("roA_max"),
        "buffer_vmin": val("robA_min"), "buffer_vmax": val("robA_max"),
        "buffer_rises": len(crossings(ms["robA_rises"])), "q_rises": len(crossings(ms["q_rises"])),
        "rail_capture_counts": d_level_counts, "qualified_captures_correct": correct,
        "both_rail_captures": d_level_counts["low"] > 0 and d_level_counts["high"] > 0 and correct == qualified,
        "power_uw": p, "ring_buffer_power_uw": p["VddrA"] + p["Vbuf"],
    }


def controls(measured):
    def vals(name):
        return {k: v["value"] for k, v in measured[name].items()}
    jitter = RD.estimator([vals("baseline-ctrl5")[n] for n in RD.TC_NAMES])
    jt = RD.load_control_targets()["ss"]
    jd = {"tbar": jitter["tbar"] / jt["tbar"] - 1,
          "sigma_1": jitter["sigma_1"] / jt["sigma_1_raw"] - 1}
    require(abs(jd["tbar"]) <= RD.TOL_TBAR_JITTER and abs(jd["sigma_1"]) <= RD.TOL_SIGMA_BINDING,
            "ss jitter baseline failed committed tolerance")
    sc = RD.sc_derive(vals("baseline-sc5"), 1.98)
    st = RD.load_ring5_loaded()[RD.key_of(125, 1.98, "ff")]
    tolerances = {"t0_loaded_s": RD.TOL_TBAR_SC, "swing_frac_ring": RD.TOL_SWING_SC,
                  "swing_frac_buf": RD.TOL_SWING_SC, "i_ring_run_a": RD.TOL_CURRENT_SC,
                  "i_buf_a": RD.TOL_CURRENT_SC}
    sd = {k: sc[k] / st[k] - 1 for k in tolerances}
    require(all(abs(sd[k]) <= tol for k, tol in tolerances.items()), "ff swing/current baseline failed")
    return {"ctrl5_ss": {"measured": jitter, "deviation": jd}, "sc5_ff": {"measured": sc, "deviation": sd}}


def reduce(chunks, netlist_path, request_path):
    require({name for name, _, _ in chunks} == SLOTS and len(chunks) == len(SLOTS),
            "missing or duplicate local-probe slots")
    measured, inputs = {}, {}
    common = None
    for name, plan, resp in sorted(chunks):
        deck, request = netlist_path(name), request_path(name)
        measured[name], provenance = verified_measurements(name, plan, resp, deck, request)
        if common is None:
            common = provenance
        require(common == provenance, f"{name}: mixed executed provenance")
        inputs[name] = {"plan": plan, "netlist_sha256": sha256_file(deck), "request_sha256": sha256_file(request)}
    short_decks = [inputs[f"jitter-short-{i}"]["netlist_sha256"] for i in (1, 2, 3, 4)]
    require(len(set(short_decks)) == 4, "short noise draws are not four distinct executed decks")
    return {"provenance": common, "inputs": inputs, "controls": controls(measured),
            "jitter": jitter_summary(measured),
            "buffer": {slot: buffer_summary(measured[f"buffer-{slot}"], 1.98) for slot in sorted(BUFFER_SLOTS)}}


def period_ns(value):
    return "unresolved" if value is None else f"{value * 1e9:.3f}"


def render(result, execution_note=None):
    j, b, c, prov = (result[key] for key in ("jitter", "buffer", "controls", "provenance"))
    lines = [
        "## Executed single-corner diagnostics", "",
        f"Executed locally through klt {prov['klt']} / ngspice {prov['engine']} on {prov['pdk']}.",
        *([execution_note] if execution_note else []),
        "All measurements are simulation-derived and provisional until silicon.", "",
        "### Baseline controls", "",
        f"The original ss / −40 °C / 1.62 V jitter vehicle reproduced period to {c['ctrl5_ss']['deviation']['tbar']:+.3%} and raw σ₁ to {c['ctrl5_ss']['deviation']['sigma_1']:+.2%}.",
        f"The original ff / 125 °C / 1.98 V open-output five-stage control reproduced its deterministic measurements within {max(abs(x) for x in c['sc5_ff']['deviation'].values()):.5%}. Both pass their existing per-corner tolerances.", "",
        "### F4 — bare five-stage ring at ss / −40 °C / 1.62 V", "",
        "The 20-period estimator starts after 20 ns. Four separate noise draws and one noise-off control use the same ring and analysis window. Full-resolution klt crossing extraction retains picosecond timing at long offsets.", "",
        "| Draw | Observed span (ns) | Raw σ₁ (ps) | Raw σ₈ (ps) | σ₈²/(8σ₁²) |",
        "|---|---:|---:|---:|---:|",
    ]
    for run, row in j["short"].items():
        one, eight = (row["lags"][str(k)]["sigma_s"] for k in (1, 8))
        ratio = eight ** 2 / (8 * one ** 2) if one else None
        ratio_text = "unresolved" if ratio is None else f"{ratio:.3f}"
        lines.append(f"| {run} | {row['span_s'] * 1e9:.3f} | {one * 1e12:.3f} | {eight * 1e12:.3f} | {ratio_text} |")
    lines += ["", f"Noise-on σ₁ mean {j['short_noise_sigma1_mean_s'] * 1e12:.3f} ps, draw-to-draw sample SD {j['short_noise_sigma1_stdev_s'] * 1e12:.3f} ps.",
              "", "The long pair reports the entire observed span, the lag from the measured period and the matched numerical floor. End-to-end detrending and the historical (1−k/N) divisor are applied to each trajectory. Overlapping intervals are correlated; the near-20 µs lag provides only one essentially independent interval.",
              "", "| Long run | Periods | Observed span (µs) |", "|---|---:|---:|"]
    for run, row in j["long"].items():
        lines.append(f"| {run} | {row['period_count']} | {row['span_s'] * 1e6:.3f} |")
    lines += ["", "| Lag (periods) | On span (µs) | Off span (µs) | Raw on σ (ps) | Off σ (ps) | Quadrature σ (ps) | Raw ratio |",
              "|---:|---:|---:|---:|---:|---:|---:|"]
    for k, on in j["long"]["long-1"]["lags"].items():
        off = j["long"]["long-off"]["lags"][k]
        corrected = on["quadrature_sigma_s"]
        corrected_text = "unresolved" if corrected is None else f"{corrected * 1e12:.3f}"
        lines.append(f"| {k} | {on['mean_span_s'] * 1e6:.5f} | {off['mean_span_s'] * 1e6:.5f} | {on['sigma_s'] * 1e12:.3f} | {off['sigma_s'] * 1e12:.3f} | {corrected_text} | {on['raw_variance_ratio']:.3f} |")
    lines += ["", "The quadrature subtraction is a numerical-floor diagnostic. A single long trajectory per arm cannot establish a 20 µs ensemble accumulation law. The matched tt and ring3 ss fleet measurements and loaded jitter remain outstanding.", "",
              "### F3 — loaded buffer at ff / 125 °C / 1.98 V", "",
              "One DFF is driven by the ring buffer. The diagnostic clock has a 5.37 ns period. An eligible D sample stays inside the upper or lower 10% rail band for ±50 ps about the rising clock edge. Q must stay in the corresponding band from 0.75 ns to 1.25 ns after that edge. Both logic states must be captured correctly to pass this diagnostic. DFF supply power is shown separately; the external clock/reset driver power is excluded.", "",
              "| Geometry | Ring min/max (V) | Buffer min/max (V) | Period (ns) | D low/high/ambig. | Correct qualified | Ring+buffer (µW) | DFF (µW) | Both rails |",
              "|---|---|---|---:|---|---:|---:|---:|---|"]
    for slot, row in b.items():
        counts = row["rail_capture_counts"]
        lines.append(f"| {slot} | {row['ring_vmin']:.3f}/{row['ring_vmax']:.3f} | {row['buffer_vmin']:.3f}/{row['buffer_vmax']:.3f} | {period_ns(row['period_s'])} | {counts['low']}/{counts['high']}/{counts['ambiguous']} | {row['qualified_captures_correct']} | {row['ring_buffer_power_uw']:.2f} | {row['power_uw']['Vdff']:.2f} | {'pass' if row['both_rail_captures'] else 'fail'} |")
    passing = [slot for slot, row in b.items() if slot.startswith("ring3") and row["both_rail_captures"]]
    lines += ["", f"Three-stage geometries passing both rail captures: {', '.join(passing) if passing else 'none'}.",
              "The capture and load-sweep results apply to these geometries at one required hot corner. Direct small-signal feedback-loop gain, the remaining PVT points, and loaded transient-noise characterization remain unmeasured. No usable S+J rate ceiling or raw entropy follows from these local probes.", ""]
    return "\n".join(lines) + "\n"


def check_record(path, *, corners_dir=None):
    rec = json.loads(Path(path).read_text())
    rid = rec["record_id"]
    cdir = Path(corners_dir) if corners_dir is not None else HERE / "corners" / rid
    require(rec["record_type"] == TYPE and rec["raw_bundle"] == f"sim/{RD.SLUG}/corners/{rid}/",
            "invalid EE local-probe citation")
    result = reduce(read_corner_bundle(cdir), lambda n: cdir / f"{n}.netlist.cir",
                    lambda n: cdir / f"{n}.request.json")
    differences = replay_diff(result, rec["ee_probes"], strict_types=True)
    require(not differences, "EE probe replay: " + "\n".join(differences))
    md = Path(path).with_suffix(".md").read_text()
    body = md.split("---\n", 1)[1].rsplit("\n---\n", 1)[0]
    note = rec.get("execution_note", LEGACY_NOTE if rid == LEGACY_RID else None)
    require(body == render(result, note), "EE probe Markdown replay mismatch")
    print(f"record {rid} replays clean (local EE probes)")
    return 0


def emit(reqdir, execution_note=None):
    chunks = [(name, json.loads((reqdir / name / "plan.json").read_text()),
               json.loads((reqdir / name / "resp.json").read_text())) for name in sorted(SLOTS)]
    result = reduce(chunks, lambda n: reqdir / n / "netlist.cir", lambda n: reqdir / n / "request.json")
    now, sha, rid = new_record_id(REPO)
    cdir = HERE / "corners" / rid
    write_corner_bundle(cdir, reqdir, chunks, records_dir=HERE / "records", rid=rid)
    written = None
    try:
        written = mint_record(
            HERE / "records", REPO, rid,
            [f"# {rid} -- Raw-rate EE local probes", "", f"**Claim**: {CLAIM}", "",
             "**Level**: schematic-level transistor, local single-corner diagnostic", "",
             "**Status**: simulation-derived; provisional until silicon", "",
             f"**Analysis**: `sim/{RD.SLUG}/reduce-ee-probes.py`", "", "---", ""],
            render(result, execution_note), {"slug": RD.SLUG, "record_type": TYPE, "claim": CLAIM,
                             "level": "transistor", "status": "simulation-derived; provisional until silicon",
                             "analysis": f"sim/{RD.SLUG}/reduce-ee-probes.py",
                             "testbench": f"sim/{RD.SLUG}/make-ee-jitter-requests.py and make-ee-buffer-requests.py",
                             "seed": "1–4 on the short noise draws, 5 on the long noise draw, matched noise-off controls",
                             "raw_bundle": f"sim/{RD.SLUG}/corners/{rid}/", "ee_probes": result,
                             **({"execution_note": execution_note} if execution_note else {})},
            author="loom-doctor@sky130-trng", now=now, sha=sha,
        )
    finally:
        if written is None:
            shutil.rmtree(cdir)
    return 0 if written is not None else 1


def prepare_local(outdir):
    """Generate the identical study decks for the two scoped local probes."""
    outdir.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        JITTER.make_requests(tmp / "jitter")
        BUFFER.make_requests(tmp / "buffer")
        for run in RUNS:
            shutil.copytree(tmp / "jitter" / f"ctrl5-ss-{run}", outdir / f"jitter-{run}")
        for slot in BUFFER_SLOTS:
            shutil.copytree(tmp / "buffer" / slot, outdir / f"buffer-{slot}")
    for mode, process, temp, vdd in (("ctrl5", "ss", -40.0, 1.62), ("sc5", "ff", 125.0, 1.98)):
        slot = outdir / f"baseline-{mode}"
        slot.mkdir()
        req, _ = RD.MR.request_for(mode, temp, vdd)
        req["corners"]["process"] = [process]
        req["options"]["threads_per_worker"] = 1
        (slot / "netlist.cir").write_text(RD.MR.build_deck(mode, vdd))
        (slot / "request.json").write_text(json.dumps(req, indent=2) + "\n")
        (slot / "plan.json").write_text(json.dumps({"process": process, "temp_c": temp,
                                                   "vdd_v": vdd}, indent=2) + "\n")
    print(f"prepared {len(SLOTS)} single-corner local diagnostic requests in {outdir}")
    return 0


def main():
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--emit-record", type=Path)
    p.add_argument("--execution-note", help="provenance sentence for this run, recorded verbatim (only with --emit-record)")
    mode.add_argument("--check", type=Path)
    mode.add_argument("--prepare-local", type=Path)
    args = p.parse_args()
    if args.prepare_local:
        return prepare_local(args.prepare_local)
    if args.execution_note and not args.emit_record:
        p.error("--execution-note requires --emit-record")
    return emit(args.emit_record, args.execution_note) if args.emit_record else check_record(args.check)


if __name__ == "__main__":
    sys.exit(main())
