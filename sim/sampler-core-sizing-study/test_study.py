#!/usr/bin/env python3
"""stdlib-only unit test of the issue #921 sizing-study generators and reducer.

Covers the arithmetic and the deck rewrites that would silently lie if they
rotted:

* `pex_resize` rewrites exactly the 24 XOR main-structure cards of the
  committed extracted library and nothing else, with W and AS/AD halved and
  PS/PD reduced by twice the width lost; a text without exactly 24 refuses;
* `xor2_min_subckt` turns the eight main-structure devices of the committed
  `xor2` into the committed minimum-width geometry, token for token, and
  refuses a committed width it does not key on;
* the `base` Ts = 20 us deck is PR #628's byte for byte; `gate` differs from
  it only in the clk cards, the header and the graded helper; `gatex`
  additionally in the XOR cards;
* the probe deck's supply keys are the voltage-source names, and the w_90
  sweep uses the committed pulse rule;
* per-leg power is the signed rail sum times VDD; the verdict is strict;
* `load_ts20u` refuses a non-done job, an errored measurement, a helper that
  disagrees with the rail sum, and a deck whose hashes disagree; a job that
  ended in klt's verdict exit (3) loads and names the graded card that
  missed its limit, because a failing candidate is evidence, not an error;
* `check_matched` refuses a fleet mismatched in runner, engine, models, PDK
  or PEX library, and a baseline that is not PR #628's deck;
* the generators and runners never rewrite a directory that holds evidence
  with different inputs (the whole batch is refused before any write), the
  probe runner reuses a report only for the same deck and keeps the old report
  when a forced re-run fails, and `collect` takes the job named in
  `submit.json`, archives an infrastructure error instead of publishing it, and
  still publishes a klt-exit-3 (`fail`) report;
* `sampler_output_aliases` compares the PEX descriptor's six sampler-output
  aliases with the LVS record and refuses a missing alias or a non-match;
* `entropy_margin` is the cube of the period ratio; `min_h` reads the Ts =
  20 us rows and refuses their absence; `w90_of` is the committed
  interpolation and refuses a sweep that never crosses 0.90;
* the full reduction over the COMMITTED probes runs, marks the fleet section
  pending, and reproduces the committed 121.99 ps w_90 control;
* the full reduction over the COMMITTED fleet reports pins the baseline to
  PR #628's figures, pins both finalists, grades the core-only bound, and
  replays the committed record.

No klt, no PDK, no ngspice: synthetic reports exercise the fleet paths; the
committed reports and probes are read as files.
"""
from __future__ import annotations

import copy
from contextlib import redirect_stderr
import hashlib
import importlib.util
import io
import json
import math
import re
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "sim" / "bin"))
from replay_equal import replay_equal  # noqa: E402  (DR-0020: the one float rule, never a private one)

close = replay_equal


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


R = _load("study", HERE / "analysis" / "study.py")
G = _load("make_ts20u_requests", HERE / "make-ts20u-requests.py")
P = _load("make_probe_requests", HERE / "make-probe-requests.py")
RP = _load("run_probes", HERE / "run-probes.py")
SB = _load("submit_ts20u", HERE / "submit-ts20u.py")

FAILURES: list[str] = []


def check(cond: bool, msg: str) -> None:
    print(f"  {'ok' if cond else 'FAIL'}: {msg}")
    if not cond:
        FAILURES.append(msg)


def raises(fn, exc, *a, **k) -> bool:
    try:
        fn(*a, **k)
    except exc:
        return True
    except Exception as e:  # noqa: BLE001
        print(f"      (wrong exception {type(e).__name__}: {e})")
        return False
    return False


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


# --------------------------------------------------------------- PEX resize
def test_pex_resize() -> None:
    print("pex_resize")
    text = G.PEX_LIB.read_text()
    out, n = G.pex_resize(text)
    a, b = text.splitlines(), out.splitlines()
    check(n == 24 and len(a) == len(b), "rewrites exactly 24 cards, line count unchanged")
    changed = [(x, y) for x, y in zip(a, b) if x != y]
    check(len(changed) == 24, "exactly 24 lines differ")
    new_re = re.compile(r"^Xn\d+ (\S+ \S+ \S+ \S+) sky130_fd_pr__([pn])fet_01v8 L=0\.15"
                        r" W=([0-9.]+) AS=([0-9.]+) AD=([0-9.]+) PS=([0-9.]+) PD=([0-9.]+)$")
    ok_geom = True
    for x, y in changed:
        mx, my = G._PEX_MAIN.match(x), new_re.match(y)
        if not mx or not my or my.group(3) not in ("0.84", "0.42"):
            ok_geom = False
            continue
        dw = float(mx["w"]) - float(my.group(3))
        ok_geom &= (float(my.group(3)) * 2 == float(mx["w"])
                    and close(float(my.group(4)) * 2, float(mx["as"]))
                    and close(float(my.group(5)) * 2, float(mx["ad"]))
                    and close(float(my.group(6)), float(mx["ps"]) - 2 * dw)
                    and close(float(my.group(7)), float(mx["pd"]) - 2 * dw)
                    and my.group(1) == mx.group("nodes") and my.group(2) == mx["dev"])
    check(ok_geom, "every rewritten card: W, AS, AD halve; PS, PD lose 2 dW; nodes and type kept")
    p = sum(1 for x, _ in changed if "pfet" in x and "W=1.68" in x)
    nn = sum(1 for x, _ in changed if "nfet" in x and "W=0.84" in x)
    check(p == 12 and nn == 12, "12 pfet (W = 1.68) and 12 nfet (W = 0.84) cards, the three gates' eight each")
    gates = {x.split()[2].split("__")[0].rstrip("0123456789") for x, _ in changed}
    check(gates == {"ro", "t", "xor_an", "xor_bn"}, f"gate nodes are combining nets only: {sorted(gates)}")
    # a W=1.68 pfet whose gate is not a combining net is NOT rewritten
    lines = text.splitlines()
    idx = next(i for i, l in enumerate(lines) if "W=1.68" in l)
    lines[idx] = lines[idx].replace(" ro1__t0 ", " someothernet__t0 ", 1)
    check(raises(G.pex_resize, ValueError, "\n".join(lines) + "\n"),
          "a library with only 23 selectable cards refuses (ValueError)")


# ------------------------------------------------------------ xor2_min_subckt
def test_xor2_min_subckt() -> None:
    print("xor2_min_subckt")
    out = P.xor2_min_subckt()
    lines = out.splitlines()
    check(lines[0].startswith(".subckt xor2_min a b y vdd vss"), "subckt renamed to xor2_min, same ports")
    main_p = [l for l in lines if l.startswith(("XMp1 ", "XMp2 ", "XMp3 ", "XMp4 "))]
    main_n = [l for l in lines if l.startswith(("XMn1 ", "XMn2 ", "XMn3 ", "XMn4 "))]
    check(len(main_p) == 4 and len(main_n) == 4, "eight main-structure devices present")
    ptxt = P.DESIGN_LIB.read_text()
    inv_p = next(l for l in ptxt.splitlines() if l.startswith("XMpiA "))
    inv_n = next(l for l in ptxt.splitlines() if l.startswith("XMniA "))
    geom = lambda l: l.split("sky130_fd_pr__")[1].split(" ", 1)[1]  # noqa: E731
    check(all(geom(l) == geom(inv_p) for l in main_p), "halved PMOS carry the committed minimum PMOS geometry")
    check(all(geom(l) == geom(inv_n) for l in main_n), "halved NMOS carry the committed minimum NMOS geometry")
    inv_out = [l for l in lines if l.startswith(("XMpiA ", "XMniA ", "XMpiB ", "XMniB "))]
    inv_src = [l for l in ptxt.splitlines() if l.startswith(("XMpiA ", "XMniA ", "XMpiB ", "XMniB "))]
    check(inv_out == inv_src, "the four input inverters are byte-identical to the committed ones")
    check(sum(1 for l in lines if l.startswith("+ nrs=")) == 12, "twelve continuation cards")
    # a committed xor2 whose main width changed refuses
    bad = ptxt.replace("L=0.15 W=1.68 nf=1 ad=0.4872", "L=0.15 W=2.0 nf=1 ad=0.4872", 1)
    with tempfile.TemporaryDirectory() as tmp:
        lib = Path(tmp) / "sampler_core.spice"
        lib.write_text(bad)
        saved = P.DESIGN_LIB
        P.DESIGN_LIB = lib
        try:
            check(raises(P.xor2_min_subckt, ValueError), "a committed main width this rewrite does not key on refuses")
        finally:
            P.DESIGN_LIB = saved


# ------------------------------------------------------------ Ts = 20 us decks
def test_ts20u_decks() -> None:
    print("Ts = 20 us decks")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        dirs = G.emit(root, "m40")
        by = {d.name.split("-ts20u")[0]: d for d in dirs}
        base = (by["base"] / "netlist.cir").read_text()
        live_lib = sha(G.PEX_LIB.read_text())
        check(G.baseline_problem(base) is None,
              "base deck is PR #628's: byte for byte, or outside the inlined PEX library (#942)")
        check((sha(base) == G.PR628_NETLIST_SHA256) == (live_lib == G.PR628_PEX_LIB_SHA256),
              "base hashes to PR #628's deck exactly when the live PEX library is PR #628's")
        check(sha(base) == json.loads((by["base"] / "plan.json").read_text())["netlist_sha256"],
              "base plan.json records that hash")
        # The library block is the ONE thing that may differ from PR #628's deck.
        pex = G.PEX_LIB.read_text()
        check(base.count(pex) == 1 and sha(base.replace(pex, "", 1)) == G.PR628_SANS_PEX_SHA256,
              "base minus its PEX library block hashes to PR #628's deck minus that block")
        check(live_lib == json.loads((by["base"] / "plan.json").read_text())["pex_lib"]["sha256"],
              "base plan.json pins the live PEX library it inlined")
        edited = base.replace("* #604's", "* #604 X", 1)
        check("differs from PR #628's outside the inlined PEX library" in (G.baseline_problem(edited) or ""),
              "a base deck edited outside the library block refuses")
        check("not inlined verbatim exactly once" in (G.baseline_problem(base + pex) or ""),
              "a base deck carrying the library block twice refuses")
        check(G.baseline_problem(pex) is not None, "a deck that is only a library block refuses")
        with patch.object(G, "PR628_PEX_LIB_SHA256", live_lib):
            # a library that claims to be PR #628's buys no leeway: byte for byte or refuse
            check("byte for byte although the PEX library is PR #628's own"
                  in (G.baseline_problem(edited) or ""),
                  "with PR #628's library pinned, an edited base deck refuses as not byte for byte")
            check(G.baseline_problem(base) is None
                  or "byte for byte although" in G.baseline_problem(base),
                  "with PR #628's library pinned, the live base deck is byte for byte or refuses")
        gate = (by["gate"] / "netlist.cir").read_text()
        gatex = (by["gatex"] / "netlist.cir").read_text()
        bl, gl, xl = base.splitlines(), gate.splitlines(), gatex.splitlines()
        removed = [l for l in gl if l not in bl and not l.startswith("Vclk")]
        check(all(l.startswith(("*", "Bxpw ", "Bspw ", ".save v(xpwr)")) for l in removed),
              "gate adds only header comments, the two helpers and their .save (beyond the clk cards)")
        check(all(l in gl for l in bl if not l.startswith("*") and not l.startswith("Vclk")),
              "every non-comment, non-clk base card is in gate unchanged")
        clk = [l for l in gl if l.startswith("Vclk")]
        check(clk == ["Vclkp pclk 0 PULSE(0 1.98 320n 100p 100p 19.8u 20u)",
                      "Vclk clk 0 PULSE(0 1.98 320n 100p 100p 19.8u 20u)"],
              "gate clock: same first rising edge, 19.8 us high / 200 ns low")
        xdiff = [l for l in xl if l not in gl and not l.startswith("*")]
        xgone = [l for l in gl if l not in xl and not l.startswith("*")]
        # 24 extracted cards + 8 schematic device lines; the schematic cards' nrs
        # continuation lines coincide with lines the input inverters already carry,
        # so only set membership (not a count) is asserted for them
        check(len(xdiff) == 24 + 8 and sum(l.startswith("Xn") for l in xdiff) == 24
              and sum(l.startswith("XM") for l in xdiff) == 8 and len(xgone) >= 32
              and all(l.startswith(("Xn", "XM", "+ nrs=")) for l in xgone),
              "gatex changes exactly the 24 extracted and 8 schematic XOR main-structure cards")
        check(all(" W=0.42 " in l or "W=0.84 " in l for l in xdiff if l.startswith("Xn")),
              "every extracted replacement is a minimum-width card")
        check(all("W=0.84 " in l for l in xdiff if l.startswith("XMp"))
              and all("W=0.42 " in l for l in xdiff if l.startswith("XMn")),
              "every schematic replacement is a minimum-width card")
        req = json.loads((by["gate"] / "request.json").read_text())
        names = {m["name"] for m in req["measurements"]}
        bnames = {m["name"] for m in json.loads((by["base"] / "request.json").read_text())["measurements"]}
        check(bnames <= names and names - bnames == {"x_ib_gate", "x_ib_pregate", "s_ib_gate",
                                                     "s_ib_pregate", "x_pwr_act", "s_pwr_act"},
              "gate measures everything base does, plus the gate window and the two graded totals")
        pw = [m for m in req["measurements"] if m["name"].endswith("_pwr_act")]
        check(len(pw) == 2 and all(m["limits"] == {"max": 500e-6} for m in pw),
              "two graded whole-core power cards, inclusive 500 uW bound")
        check(all(m["spice"].endswith("FROM=20.32u TO=40.32u") for m in pw), "graded over W_ACT")
        valid = [m for m in req["measurements"] if m["name"].endswith("_snap_valid")]
        check(len(valid) == 2 and all(m["limits"] == {"min": 0.9 * 1.98} for m in valid),
              "raw_valid snapshots carry a logic-high limit")
        breq = json.loads((by["base"] / "request.json").read_text())
        check(not any("limits" in m and m["name"].endswith("_pwr_act") for m in breq["measurements"]),
              "base carries no graded power card (PR #628's deck, graded by the reducer)")


# ---------------------------------------------------------------- probe deck
def test_probe_deck() -> None:
    print("probe deck")
    body = P.deck_body("gate", "min", 1.98)
    check(".subckt xor2_min a b y vdd vss" in body and "xa3 t1 t2 xo vddx3 vss xor2_min" in body,
          "xor=min defines xor2_min and instantiates it in all three tree gates")
    check("Vclk clk 0 PULSE(0 1.98 320n 100p 100p 99n 100n)" in body, "clk=gate: 1 ns low per 100 ns, first edge 320 ns")
    check("Vclk clk 0 dc 1.98" in P.deck_body("hold", "std", 1.98), "clk=hold pins clk high")
    check("Vclk clk 0 PULSE(0 1.98 320n 100p 100p 49.8n 100n)" in P.deck_body("base", "std", 1.98),
          "clk=base is the committed control clock")
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp) / "x"
        req = P.make_request(d, corner="ff", temp_c=-40.0, vdd=1.98, clk="base", xor="std")
        keys = set(req["corners"]["supply_v"])
        body_src = {l.split()[0] for l in (d / "netlist.cir").read_text().splitlines()
                    if l.startswith("V") and l.split()[0] in {s for s, _ in P.RAILS}}
        check(keys == body_src == {s for s, _ in P.RAILS}, "supply_v keys are exactly the deck's voltage-source names")
        check(req["backend"] == "local" and len(req["corners"]["process"]) == 1, "single-corner, local backend")
        P.make_w90_request(Path(tmp) / "w", corner="ff", temp_c=-40.0, vdd=1.98, xor="min")
    wtext = P.w90_body("std", 1.98).splitlines()
    va = [l for l in wtext if l.startswith("Va")]
    check(va[0] == "Va1 a1 0 PULSE(0 1.98 2n 8p 8p 492p 1000p)" and va[-1] == "Va9 a9 0 PULSE(0 1.98 2n 8p 8p 17p 50p)",
          "w_90 sweep: committed pulse rule (high = w - 8 ps, period = 2w) at both ends")


# ------------------------------------------------------------- reducer pieces
def synth_meas(i_rings=( -1e-5,) * 4, i_block=-2e-5, extra=None) -> dict:
    m = {}
    for i, v in enumerate(i_rings, 1):
        m[f"i_vddr{i}_act"] = v
    m["i_vddb_act"] = i_block
    for r in ("vddx12", "vddx3", "vddsb", "vddsr", "vddsv"):
        m[f"i_{r}_act"] = 0.0
    m.update(extra or {})
    return m


def test_arithmetic() -> None:
    print("reducer arithmetic")
    m = synth_meas((-1e-5,) * 4, -2e-5, {"i_vddx12_act": -1e-5, "i_vddx3_act": -3e-6,
                                           "i_vddsb_act": -4e-6, "i_vddsr_act": -2e-6, "i_vddsv_act": -1e-7})
    g = R.group_uw(m)
    check(close(g["rings"], 4 * 10e-6 * 1.98 * 1e6), "rings = 4 rails x VDD")
    check(close(g["buffers"], 20e-6 * 1.98 * 1e6), "buffers = their rail x VDD")
    check(close(g["xor12"], 10e-6 * 1.98 * 1e6) and close(g["xor3"], 3e-6 * 1.98 * 1e6),
          "each XOR level on its own rail")
    check(close(g["samplers"], (4e-6 + 2e-6 + 1e-7) * 1.98 * 1e6), "samplers = sb + sr + sv")
    check(close(g["shared"], sum(g[k] for k in ("buffers", "xor12", "xor3", "samplers"))),
          "shared VDD = buffers + both XOR levels + samplers")
    check(close(g["total"], g["rings"] + g["shared"]), "total = rings + shared")
    check(R.verdict(499.999999) == "PASS" and R.verdict(500.0) == "FAIL" and R.verdict(500.000001) == "FAIL",
          "verdict is strict: exactly 500 uW fails")
    e = R.entropy_margin(5.0, 5.0, 6.0e-3, 5.946e-3, 19.31e-6)
    check(e["q_ratio"] == 6.0e-3 / 5.946e-3 and e["t0_shift_pct"] == 0.0, "margin: identical period, identical Q")
    e = R.entropy_margin(5.0, 5.5, 6.0e-3, 5.946e-3, 19.31e-6)
    check(close(e["q_array"], 6.0e-3 * (5.0 / 5.5) ** 3), "Q scales with the cube of the period ratio")
    check(close(e["t_s_min_us"], 19.31 / ((5.0 / 5.5) ** 3)), "a slower ring needs a longer T_s")
    check(close(R.n_max_combine(1.6e-9, 122e-12), 1.6e-9 / 2 / 122e-12), "N_max_combine = T_0 / (2 w_90)")
    sw = {R.ram.SWING_KEY[w]: s for w, s in zip(R.ram.WIDTHS_DESC, (1.04, 1.03, 1.0, 0.95, 0.85, 0.6, 0.4, 0.2, 0.1))}
    check(close(R.w90_of(sw) * 1e12, 140 + (0.95 - 0.9) / (0.95 - 0.85) * (100 - 140)),
          "w_90 is the committed interpolation between the bracketing widths")
    sw2 = dict(sw, **{R.ram.SWING_KEY[w]: 0.95 for w in R.ram.WIDTHS_DESC})
    check(raises(R.w90_of, R.EvidenceError, sw2), "a sweep that never reaches 0.90 refuses")
    bat = {"ts20us_min_entropy": [{"h_min_bits": 0.9}, {"h_min_bits": 0.4}, {"h_min_bits": 0.7}]}
    check(R.min_h(bat) == 0.4, "min_h is the minimum over the Ts = 20 us rows")
    check(raises(R.min_h, R.EvidenceError, {"ts20us_min_entropy": []}), "no rows refuses")
    check(raises(R.min_h, R.EvidenceError, {"ts20us_min_entropy": [{"h_min_bits": float("nan")}]}),
          "a non-finite H refuses")


def synth_report(vals: dict, status="pass", temp_c=-40.0) -> dict:
    return {"status": status, "environment": {"netlist_sha256": "d" * 64, "engine_version": "47",
            "models_lib_sha256": "m" * 64,
            "remote": {"state": "done", "exit_code": "0", "job_id": "klt-sim-0",
                       "runner_klt_version": "0.9.0", "elapsed_seconds": 1}},
            "provenance": {"pdk": {"version": "open_pdks x"}},
            "corners": [{"process": "ff", "temperature_c": temp_c, "supply_v": dict.fromkeys(G.SUPPLY_RAILS, 1.98),
                         "measurements": [{"name": k, "value": v, "status": status} for k, v in vals.items()]}]}


def synth_vals(p: str, i_rings=-1e-5, i_block=-2e-4, helper=None) -> dict:
    v = {}
    for i in (1, 2, 3, 4):
        v[f"{p}_ir{i}_act"] = i_rings
        v[f"{p}_ir{i}_rst"] = i_rings
        v[f"{p}_r{i}a"] = 10e-9
        v[f"{p}_r{i}b"] = 10e-9 + 50e-9
    v[f"{p}_ib_act"] = i_block
    v[f"{p}_ib_rst"] = i_block
    v[f"{p}_ib_gate"] = i_block
    v[f"{p}_ib_pregate"] = 0.0
    for t in ("max", "min", "avg"):
        v[f"{p}_xo_{t}"] = 1.0
    v[f"{p}_snap_valid"] = 1.98
    v[f"{p}_snap_bit"] = 0.0
    for i in (1, 2, 3, 4):
        v[f"{p}_snap_bit{i}"] = 1.0
    if helper is not None:
        v[f"{p}_pwr_act"] = helper
    return v


def write_ts20u_dir(d: Path, variant: str, tag: str, vals: dict, deck_sha: str, report=None) -> None:
    d.mkdir(parents=True)
    (d / "netlist.cir").write_text("* deck\n")
    plan = {"variant": variant, "level": "measured (extracted circuit)",
            "netlist_sha256": deck_sha, "pex_lib": {"sha256": "p" * 64}}
    (d / "plan.json").write_text(json.dumps(plan))
    rep = report or synth_report(vals)
    rep["environment"]["netlist_sha256"] = deck_sha
    (d / "report.json").write_text(json.dumps(rep))


def test_load_ts20u() -> None:
    print("load_ts20u")
    with tempfile.TemporaryDirectory() as tmp:
        saved = R.CORNERS
        R.CORNERS = Path(tmp)
        try:
            vals = {**synth_vals("x", i_block=-2.2e-4, helper=(4 * 1e-5 + 2.2e-4) * 1.98),
                    **synth_vals("s", i_rings=-1e-5, i_block=-1e-4, helper=(4 * 1e-5 + 1e-4) * 1.98)}
            d = Path(tmp) / "gate-ts20u-m40C-1.98V"
            write_ts20u_dir(d, "gate", "m40C", vals, "d" * 64)
            r = R.load_ts20u("gate", "m40C")
            x = r["legs"]["x"]
            check(close(x["rings_uw"], 4 * 10e-6 * 1.98 * 1e6) and close(x["block_uw"], 220e-6 * 1.98 * 1e6),
                  "legs: rails and block from the .meas cards, signed, times VDD")
            check(close(x["total_uw"], x["helper_uw"]), "a helper that agrees loads")
            check(all(close(t, 5.0) for t in x["periods_ns"]), "ring periods = (rise13 - rise3) / 10")
            check(R.verdict(x["total_uw"]) == "FAIL" and R.verdict(r["legs"]["s"]["total_uw"]) == "PASS",
                  "514.8 uW fails, 277.2 uW passes")
            # helper disagrees
            R.CORNERS = Path(tmp)
            d2 = Path(tmp) / "gatex-ts20u-m40C-1.98V"
            bad = {**synth_vals("x", helper=-1.0), **synth_vals("s", helper=-1.0)}
            write_ts20u_dir(d2, "gatex", "m40C", bad, "d" * 64)
            check(raises(R.load_ts20u, R.EvidenceError, "gatex", "m40C"),
                  "a helper card that disagrees with the rail sum refuses")
            # deck hash mismatch
            d3 = Path(tmp) / "base-ts20u-m40C-1.98V"
            write_ts20u_dir(d3, "base", "m40C", vals, "e" * 64, report=synth_report(vals))
            rep = json.loads((d3 / "report.json").read_text())
            rep["environment"]["netlist_sha256"] = "f" * 64
            (d3 / "report.json").write_text(json.dumps(rep))
            check(raises(R.load_ts20u, R.EvidenceError, "base", "m40C"), "report deck != planned deck refuses")
            # job not done
            rep["environment"]["netlist_sha256"] = "e" * 64
            rep["environment"]["remote"]["state"] = "running"
            (d3 / "report.json").write_text(json.dumps(rep))
            check(raises(R.load_ts20u, R.EvidenceError, "base", "m40C"), "a job that is not done refuses")
            # errored measurement / report status
            rep["environment"]["remote"]["state"] = "done"
            rep["corners"][0]["measurements"][0]["status"] = "error"
            (d3 / "report.json").write_text(json.dumps(rep))
            check(raises(R.load_ts20u, R.EvidenceError, "base", "m40C"), "an errored measurement refuses")
            rep["corners"][0]["measurements"][0]["status"] = "pass"
            rep["status"] = "error"
            (d3 / "report.json").write_text(json.dumps(rep))
            check(raises(R.load_ts20u, R.EvidenceError, "base", "m40C"), "an error report refuses")
            rep["status"] = "fail"
            rep["corners"][0]["measurements"][0]["value"] = None
            (d3 / "report.json").write_text(json.dumps(rep))
            check(raises(R.load_ts20u, R.EvidenceError, "base", "m40C"), "a measurement without a value refuses")
        finally:
            R.CORNERS = saved


def verdict_failed_report(vals: dict, failed=("x_snap_valid",), state="failed", code="3",
                          status="fail", engine_exit=0, signal=None) -> dict:
    rep = synth_report(vals, status="pass", temp_c=125.0)
    for m in rep["corners"][0]["measurements"]:
        if m["name"] in failed:
            m["status"] = "fail"
    rep["status"] = status
    rep["corners"][0]["engine_exit_code"] = engine_exit
    rep["corners"][0]["engine_killed_by_signal"] = signal
    rep["environment"]["remote"].update(state=state, exit_code=code)
    return rep


def test_verdict_failed_job() -> None:
    print("verdict-failed job")
    with tempfile.TemporaryDirectory() as tmp:
        saved = R.CORNERS
        R.CORNERS = Path(tmp)
        try:
            vals = {**synth_vals("x", i_block=-2.2e-4), **synth_vals("s")}
            d = Path(tmp) / "base-ts20u-125C-1.98V"
            write_ts20u_dir(d, "base", "125C", vals, "d" * 64,
                            report=verdict_failed_report(vals))
            r = R.load_ts20u("base", "125C")
            check(r["job_outcome"] == "completed; verdict fail (klt exit 3)"
                  and r["failed_limits"] == ["x_snap_valid"],
                  "a job that ended in klt's verdict exit loads, and names the card that missed its limit")
            check(close(r["legs"]["x"]["total_uw"], (4 * 1e-5 + 2.2e-4) * 1.98 * 1e6),
                  "its measurements are reduced, not discarded")
            rep = verdict_failed_report(vals, state="failed", code="3", status="fail", engine_exit=1)
            (d / "report.json").write_text(json.dumps(rep))
            check(raises(R.load_ts20u, R.EvidenceError, "base", "125C"), "exit 3 with a non-zero engine exit refuses")
            rep = verdict_failed_report(vals, signal="KILL")
            (d / "report.json").write_text(json.dumps(rep))
            check(raises(R.load_ts20u, R.EvidenceError, "base", "125C"), "exit 3 with an engine signal refuses")
            rep = verdict_failed_report(vals, state="timeout", code="124", status="fail")
            (d / "report.json").write_text(json.dumps(rep))
            check(raises(R.load_ts20u, R.EvidenceError, "base", "125C"), "a ceiling kill (exit 124) refuses")
            rep = verdict_failed_report(vals, state="failed", code="3", status="pass")
            (d / "report.json").write_text(json.dumps(rep))
            check(raises(R.load_ts20u, R.EvidenceError, "base", "125C"), "a failed job whose report says pass refuses")
        finally:
            R.CORNERS = saved


def test_sampler_output_aliases() -> None:
    print("sampler output aliases")
    wiring = R.read_json(R.FLEET_WIRING)
    al = R.sampler_output_aliases(wiring)
    check(sum(not row["agrees"] for row in al.values()) == 4
          and al["raw_valid"]["lvs_reference"] == "raw_bit",
          "four aliases disagree for the library in the jobs")
    del wiring["net_aliases"][next(iter(wiring["net_aliases"]))]
    check(raises(R.sampler_output_aliases, R.EvidenceError, wiring), "missing output alias refuses")

    read = R.read_json
    def corrected_descriptor(p):
        doc = read(p)
        if p == R.FLEET_WIRING:
            doc["net_aliases"] = {row["layout"].lower(): row["reference"].lower()
                                  for row in doc["net_correspondence"]}
        return doc
    with patch.object(R, "read_json", side_effect=corrected_descriptor):
        check(raises(R.build, R.EvidenceError), "a substituted wiring snapshot cannot re-grade the jobs")


def test_check_matched() -> None:
    print("check_matched")
    def one(v, tag, **over):
        r = {"name": f"{v}-{tag}", "runner_klt_version": "0.9.0", "engine_version": "47",
             "models_lib_sha256": "m", "pdk_version": "open_pdks x",
             "plan": {"pex_lib": {"sha256": "p"}}, "netlist_sha256": "n"}
        r.update(over)
        return r
    fleet = {"base": {"m40C": one("base", "m40C", netlist_sha256=G.PR628_NETLIST_SHA256),
                      "125C": one("base", "125C", netlist_sha256=G.PR628_NETLIST_SHA256)},
             "gate": {t: one("gate", t, netlist_sha256="g") for t in ("m40C", "125C")},
             "gatex": {t: one("gatex", t, netlist_sha256="x") for t in ("m40C", "125C")}}
    wiring = {"pex_lib_sha256": "p", "deck_sha256": {"base": G.PR628_NETLIST_SHA256, "gate": "g", "gatex": "x"}}
    R.check_matched(fleet, wiring)
    check(True, "a matched fleet passes")
    for key, val in (("runner_klt_version", "0.10.1"), ("engine_version", "46"),
                     ("models_lib_sha256", "other"), ("pdk_version", "open_pdks y")):
        f = copy.deepcopy(fleet)
        f["gate"]["125C"][key] = val
        check(raises(R.check_matched, R.EvidenceError, f, wiring), f"a {key} mismatch refuses")
    f = copy.deepcopy(fleet)
    f["gatex"]["m40C"]["plan"]["pex_lib"]["sha256"] = "q"
    check(raises(R.check_matched, R.EvidenceError, f, wiring), "a PEX library mismatch refuses")
    f = copy.deepcopy(fleet)
    f["base"]["m40C"]["netlist_sha256"] = "0" * 64
    check(raises(R.check_matched, R.EvidenceError, f, wiring), "a baseline that is not PR #628's deck refuses")


def test_committed_probes() -> None:
    print("committed probes")
    summary, body = R.build(probes_only=True)
    check("**Pending**" in body and "## 6. Raw-bit entropy" in body,
          "probes-only render marks the fleet pending and still carries sections 5-6")
    cb = summary["combining_bound"]
    check(abs(cb["std"]["w90_ps"] - 121.99) / 121.99 < 0.05, f"committed-gate w_90 control {cb['std']['w90_ps']:.2f} ps")
    check(cb["min"]["w90_ps"] > cb["std"]["w90_ps"], "the halved gate is slower to resolve a pulse")
    check(all(math.floor(cb[x]["n_max_fastest"]) >= 4 for x in ("std", "min")), "N = 4 clears both XOR variants")
    ec = summary["entropy_corner"]
    check(ec["gate-std"]["t0_ns"] == ec["base-std"]["t0_ns"], "the pre-clock control periods agree at the entropy corner")
    cd = summary["candidates_projected_schematic_uw"]
    for tag in ("m40C", "125C"):
        check(cd["G"][tag]["total_uw"] > 0 and cd["X"][tag]["total_uw"] > 0 and cd["GX"][tag]["total_uw"] > 0,
              f"{tag}: G, X and G+X all save power")
        check(cd["GX"][tag]["total_uw"] <= cd["G"][tag]["total_uw"] + cd["X"][tag]["total_uw"] + 1e-9,
              f"{tag}: the combination saves no more than the sum of its parts")
        rf = summary["refuted_by_dr0003"]
        check(rf["ring_gate_max_save_uw"][tag] < 0.04 * summary["probes"][f"split-base-std-{tag}"]["total"]
              and rf["bias_fixed_sigma_max_save_uw"][tag] < 3.0,
              f"{tag}: ring gating and bias are bounded under 4 % / 3 uW by the DR-0003 margin")
    check(close(summary["refuted_by_dr0003"]["duty_floor"],
                       1 / summary["dr0003_inputs"]["margin_ratio"]), "duty floor is the reciprocal of the margin")
    check(summary.get("ts20u") is None, "probes-only summary carries no fleet block")
    check("sampler_output_aliases" not in summary and "pr628_agreement_uw" not in summary,
          "probes-only summary carries nothing that needs a fleet report")


def test_report_corners() -> None:
    print("simulated PVT")
    read = R.read_json
    cold = R.CORNERS / "gate-ts20u-m40C-1.98V" / "report.json"
    hot = cold.parents[1] / "gate-ts20u-125C-1.98V" / "report.json"
    with patch.object(R, "read_json", side_effect=lambda p: read(hot if p == cold else p)):
        check(raises(R.build, R.EvidenceError), "a hot fleet report under the cold plan refuses")

    for name, field, wrong in (
        ("split-base-std-m40C-1.98V", "temperature_c", 125.0),
        ("entropycorner-gate-std-m40C-1.62V", "process", "ff"),
        ("w90-min-m40C-1.62V", "supply_v", {"vdd": 1.98}),
        ("gatex-ts20u-125C-1.98V", "supply_v", {"Vdd": 1.98}),
    ):
        path = R.CORNERS / name / "report.json"
        def changed(p):
            doc = read(p)
            if p == path:
                doc["corners"][0][field] = wrong
            return doc
        with patch.object(R, "read_json", side_effect=changed):
            check(raises(R.build, R.EvidenceError), f"{name}: wrong {field} refuses")


def _copy_committed(dst: Path) -> Path:
    shutil.copytree(R.CORNERS, dst, ignore=shutil.ignore_patterns(
        "netlist.cir", ".klt", "__pycache__", "*.log", "error-*"))
    return dst


def _snapshot(root: Path) -> dict[str, bytes]:
    return {str(f.relative_to(root)): f.read_bytes() for f in sorted(root.rglob("*")) if f.is_file()}


def test_rerun_preserves_evidence() -> None:
    print("reruns preserve evidence")
    with tempfile.TemporaryDirectory() as tmp:
        c = _copy_committed(Path(tmp) / "corners")
        before = _snapshot(c)
        # same inputs: regenerating the probe set is a no-op on every committed file
        P.emit(c, "all")
        after = _snapshot(c)
        check(all(after[k] == v for k, v in before.items()),
              "regenerating the probe set from unchanged inputs leaves every committed file byte-identical")
        # The fleet set inlines layout/pex-sampler-core's PEX library. The committed
        # fleet reports were measured on PR #628's library; while the live library
        # is that one, regenerating is a no-op here too.
        live_lib = sha(G.PEX_LIB.read_text())
        if live_lib == G.PR628_PEX_LIB_SHA256:
            G.emit(c, "both")
            check(_snapshot(c) == after,
                  "regenerating the fleet set from unchanged inputs leaves every committed file byte-identical")
        else:
            # Since #942 it is not: the live tree renders different decks, and a
            # directory holding a report must never have its inputs moved out from
            # under it -- the whole batch is refused and nothing is written.
            for variants in (("base", "gate", "gatex"), ("gate", "gatex")):
                check(raises(G.emit, G._publish.EvidenceConflict, c, "both", variants),
                      f"fleet generator {','.join(variants)} refuses to rewrite plans next to "
                      "saved reports when the PEX library is not the measured one (#942)")
            check(_snapshot(c) == after, "a refused fleet batch writes nothing, not even one directory")
            # With no report to protect, the same render is written: the .meas cards
            # are the committed ones and every plan field but the two that bind the
            # deck to its library is the committed text.
            fresh_fleet = Path(tmp) / "fleet_fresh"
            fresh_fleet.mkdir()
            for d in sorted(R.CORNERS.glob("*-ts20u-*")):
                (fresh_fleet / d.name).mkdir()
                for name in ("plan.json", "request.json"):
                    shutil.copyfile(d / name, fresh_fleet / d.name / name)
            G.emit(fresh_fleet, "both")
            for d in sorted(fresh_fleet.glob("*-ts20u-*")):
                committed = R.CORNERS / d.name
                check((d / "request.json").read_bytes() == (committed / "request.json").read_bytes(),
                      f"{d.name}: request.json (the .meas cards) is the committed one")
                old = json.loads((committed / "plan.json").read_text())
                new = json.loads((d / "plan.json").read_text())
                binding = ("pex_lib", "netlist_sha256")
                check(old["pex_lib"]["sha256"] == G.PR628_PEX_LIB_SHA256
                      and new["pex_lib"]["sha256"] == live_lib
                      and new["netlist_sha256"] == sha((d / "netlist.cir").read_text()),
                      f"{d.name}: plan.json re-binds the deck to the live PEX library")
                check({k: v for k, v in old.items() if k not in binding}
                      == {k: v for k, v in new.items() if k not in binding},
                      f"{d.name}: every plan field but the library binding is the committed one")
        # a comment-only change to the design library changes the plan hash:
        # the committed reports no longer match, so the whole batch is refused
        # (the library must sit inside the repo: plans record repo-relative paths)
        lib = HERE / f"_test_tmp_{Path(tmp).name}.spice"
        lib.write_text(P.DESIGN_LIB.read_text() + "\n* comment only\n")
        saved = (P.DESIGN_LIB, G.DESIGN_LIB)
        P.DESIGN_LIB = G.DESIGN_LIB = lib
        try:
            check(raises(P.emit, P._publish.EvidenceConflict, c, "split"),
                  "probe generator refuses to rewrite plans next to saved reports")
            check(raises(G.emit, G._publish.EvidenceConflict, c, "both", ("gate", "gatex")),
                  "fleet generator refuses to rewrite plans next to saved reports")
            check(raises(G.emit, G.BaselineMismatch, c, "both"),
                  "a design library change that moves the base deck refuses before any write")
        finally:
            P.DESIGN_LIB, G.DESIGN_LIB = saved
            lib.unlink(missing_ok=True)
        check(_snapshot(c) == after, "a refused batch writes nothing, not even one directory")
        # a baseline that is not PR #628's refuses before any write. The pin that
        # is operative depends on whether the live library is PR #628's: with it,
        # the deck must hash to PR628_NETLIST_SHA256 outright; without it, to
        # PR #628's deck minus the library block.
        operative = ("PR628_NETLIST_SHA256" if live_lib == G.PR628_PEX_LIB_SHA256
                     else "PR628_SANS_PEX_SHA256")
        saved_h = getattr(G, operative)
        setattr(G, operative, "0" * 64)
        try:
            check(raises(G.emit, G.BaselineMismatch, c, "both"), f"a changed baseline pin ({operative}) refuses")
        finally:
            setattr(G, operative, saved_h)
        check(_snapshot(c) == after, "a refused baseline writes no plan, request or deck")
        # an empty directory is written normally
        fresh = Path(tmp) / "fresh"
        check(len(P.emit(fresh, "split")) == 10, "an empty directory takes the whole set")

        # probe runner: a report is reused only for the same deck
        d = c / "split-base-std-m40C-1.98V"
        deck_sha = json.loads((d / "plan.json").read_text())["netlist_sha256"]
        check(RP.report_state(d, deck_sha) == "match", "committed report matches its deck")
        check(RP.report_state(d, "0" * 64) == "stale", "a report of another deck is stale, not reusable")
        # a forced re-run whose launch fails keeps the previous report
        report = (d / "report.json").read_bytes()
        class Boom:
            stdout, stderr, returncode = "not json", "boom", 2
        with patch.object(RP.subprocess, "run", return_value=Boom()):
            ok, _ = RP.run_one(d)
        check(not ok and (d / "report.json").read_bytes() == report and (d / "error.json").is_file(),
              "a failed forced launch keeps the previous report and records error.json")
        rc = RP.main([str(c), "--set", "split"])
        check(rc == 0, "the runner reuses matching reports without launching anything")


def test_collect() -> None:
    print("collect")
    with tempfile.TemporaryDirectory() as tmp:
        c = _copy_committed(Path(tmp) / "corners")
        d = c / "gate-ts20u-m40C-1.98V"
        job = json.loads((d / "submit.json").read_text())["job_id"]
        good = json.loads((d / "report.json").read_text())
        bad = json.loads((HERE / "corners" / "gate-ts20u-m40C-1.98V" / "report-attempt1-exit87.json").read_text())
        bad_job = "klt-sim-80e5cadb23cd"
        calls = []

        def fake(env):
            def run(cmd):
                calls.append(cmd)
                return 3 if env.get("status") == "fail" else 87, env, ""
            return run

        # the committed completed report of THIS job is skipped, no attach
        check(SB.collect_one(d) == 0 and not calls, "a completed report of the submitted job is skipped")
        # an infrastructure error from the saved first attempt is not a skip
        (d / "report.json").write_text(json.dumps(bad))
        with patch.object(SB, "_run", fake(bad)):
            rc = SB.collect_one(d)
        check(rc == 1 and calls, "an infrastructure error is attached, not skipped, and fails the call")
        check(json.loads((d / "report.json").read_text()) == bad
              and list(d.glob(f"error-{job}-*.json")),
              "the error is archived as error-<job>-<n>.json, never published as this job's report")
        # the saved report belongs to the OLD job; the retry's report replaces it, old one archived
        calls.clear()
        with patch.object(SB, "_run", fake(good)):
            rc = SB.collect_one(d)
        check(rc == 0 and json.loads((d / "report.json").read_text()) == good,
              "the retry job's completed report is published (klt exit 3 / status fail is evidence)")
        check(any(d.glob("report-superseded-*.json")), "the report it replaced is archived, not overwritten")
        # a report naming another job is refused
        other = copy.deepcopy(good)
        other["environment"]["remote"]["job_id"] = bad_job
        (d / "report.json").unlink()
        with patch.object(SB, "_run", fake(other)):
            check(SB.collect_one(d) == 1 and not (d / "report.json").exists(),
                  "a completed report of a different job is refused")


def test_missing_fleet_report() -> None:
    print("missing fleet report")
    with tempfile.TemporaryDirectory() as tmp:
        dst = Path(tmp) / "corners"
        shutil.copytree(R.CORNERS, dst, ignore=shutil.ignore_patterns(
            "netlist.cir", ".klt", "__pycache__", "*.log", "submit.json", "report-attempt*"))
        (dst / "gatex-ts20u-125C-1.98V" / "report.json").unlink()
        saved = R.CORNERS
        R.CORNERS = dst
        try:
            try:
                R.build()
                check(False, "the full build refuses while a fleet report is missing")
            except R.EvidenceError as exc:
                check("missing input" in str(exc) and "gatex-ts20u-125C-1.98V" in str(exc),
                      "the full build refuses while a fleet report is missing, naming it")
        finally:
            R.CORNERS = saved


def test_committed_fleet() -> None:
    print("committed fleet reports")
    summary, body = R.build()
    t = summary["ts20u"]
    x = {v: {tag: t[v][tag]["legs"]["x"]["total_uw"] for tag, _ in R.TEMPS} for v in R.TS20U_VARIANTS}
    check((round(x["base"]["m40C"], 3), round(x["base"]["125C"], 3)) == (577.157, 599.616),
          "the base control reads 577.157 / 599.616 uW on the extracted leg (PR #628's figures)")
    check((round(x["gate"]["m40C"], 3), round(x["gate"]["125C"], 3)) == (507.538, 527.037),
          "candidate G reads 507.538 / 527.037 uW extracted: a real saving that still misses 500 uW")
    check((round(x["gatex"]["m40C"], 3), round(x["gatex"]["125C"], 3)) == (455.529, 481.920),
          "candidate G+X projects 455.529 / 481.920 uW extracted")
    for tag in ("m40C", "125C"):
        check(R.verdict(x["base"][tag]) == "FAIL" and R.verdict(x["gate"][tag]) == "FAIL"
              and R.verdict(x["gatex"][tag]) == "PASS",
              f"{tag}: base and G fail the core-only bound, the G+X projection passes it")
    level = {v: json.loads((R.CORNERS / f"{v}-ts20u-m40C-1.98V" / "plan.json").read_text())["level"]
             for v in R.TS20U_VARIANTS}
    check(level["base"].startswith("measured") and level["gate"].startswith("measured")
          and level["gatex"].startswith("projected"),
          "only base and G are labelled measured; G+X is labelled projected")
    check(t["base"]["m40C"]["job_outcome"] == "completed (klt exit 0)"
          and t["gate"]["m40C"]["job_outcome"] == "completed; verdict fail (klt exit 3)"
          and t["base"]["125C"]["failed_limits"] == ["x_snap_valid"]
          and t["gate"]["m40C"]["failed_limits"] == ["x_snap_valid", "x_pwr_act"]
          and t["gatex"]["125C"]["failed_limits"] == [],
          "job outcomes and the graded cards that missed their limit are recorded per deck")
    check(all(v == 0.0 for v in summary["pr628_agreement_uw"].values()) and set(summary["pr628_agreement_uw"]) == {
        "m40C-x_uw", "m40C-s_uw", "125C-x_uw", "125C-s_uw"},
          "the base control reproduces PR #628's four committed legs, quantized to exactly 0")
    sv = {p: [t[v][tag]["legs"][p]["snap_valid_v"] for v in R.TS20U_VARIANTS for tag, _ in R.TEMPS]
          for p in ("x", "s")}
    check(all(v >= R.RAW_VALID_MIN_V for v in sv["s"]), "the schematic raw_valid snapshot is high in all six decks")
    check(sum(v < R.RAW_VALID_MIN_V for v in sv["x"]) == 3, "the extracted leg reads raw_valid low in three decks")
    al = summary["sampler_output_aliases"]
    check(set(al) == set(R.OUTPUT_PORTS) and all(v["agrees"] == (v["lvs_reference"] == p) for p, v in al.items()),
          "the six output aliases are compared with lvs.json, port by port")
    bad = sorted(p for p, v in al.items() if not v["agrees"])
    print(f"      (committed descriptor: {len(bad)} of 6 output aliases disagree with lvs.json: {bad})")
    check(bad == ["raw_bit", "raw_valid", "ring_bit1", "ring_bit2"],
          "the four original wiring mismatches persist on replay")
    check("**None of the extracted-leg readings is a sample-validity result" in body,
          "the extracted readings retain the original validity limitation")
    check(all(f"| `{p}` | `{al[p]['lvs_reference']}` |" in body for p in bad),
          "the record tabulates each mis-wired port against the sampler it carries")
    check("capture at the expected 20.32 us edge unverified" in body,
          "a single high snapshot leaves capture timing open")
    check("Gated jitter, sizing margin and raw-bit entropy remain open" in body
          and "0.6674 bit/sample" in body, "the baseline entropy result stays separate from candidate status")
    dg = summary["digital_leakage_125c_uw"]
    check(dg["liberty_100c_view_uw"] == 19.3287 and dg["extrapolated_125c_uw"] == 73.8013,
          "the digital leakage figures are read from DR-0018's standby record")
    check(R.TARGET_UW - x["gatex"]["125C"] < dg["liberty_100c_view_uw"],
          "the projected G+X headroom at +125 C is below the digital leakage lower bound")
    check("## 7. Result" in body and "Neither outcome the issue names as done is reached" in body,
          "the record states that neither done-when outcome is reached")


def test_record_replay() -> None:
    print("record replay")
    original = R.RECORDS / (R.ORIGINAL_RECORD + ".json")
    corrected = R.RECORDS / "20261207-021900-1e19af50.json"
    for path in (original, corrected):
        record = R.read_json(path)
        check(record["record_id"] == path.stem and record["repo_dirty"] is False,
              f"{path.name} identifies a clean producer revision")
        check(R.main(["--check", str(path)]) == 0, f"replays {path.name}")
    check(R.read_json(corrected)["supersedes"] == original.stem, "the correction cites the original record")
    read = R.read_json
    for source, field in ((R.BATTERY_RECORD, "h_min_bits"), (R.VOLUME_RECORD, "n"),
                          (R.BATTERY_RECORD, "record_id")):
        def changed(p):
            doc = read(p)
            if p == source:
                if field == "h_min_bits":
                    doc["ts20us_min_entropy"][0][field] = 0.25
                elif field == "n":
                    next(s for s in doc["streams"] if s["ts_name"] == "Ts20us")[field] -= 1
                else:
                    doc[field] = "other-battery"
            return doc
        with patch.object(R, "read_json", side_effect=changed):
            for path in (original, corrected):
                with redirect_stderr(io.StringIO()) as error:
                    status = R.main(["--check", str(path)])
                check(status == 1 and "check FAIL" in error.getvalue(), f"{path.name}: detects changed {field}")


def main() -> int:
    test_pex_resize()
    test_xor2_min_subckt()
    test_ts20u_decks()
    test_probe_deck()
    test_arithmetic()
    test_load_ts20u()
    test_verdict_failed_job()
    test_sampler_output_aliases()
    test_check_matched()
    test_committed_probes()
    test_report_corners()
    test_missing_fleet_report()
    test_committed_fleet()
    test_record_replay()
    test_rerun_preserves_evidence()
    test_collect()
    if FAILURES:
        print(f"\n{len(FAILURES)} FAILED:")
        for f in FAILURES:
            print(f"  - {f}")
        return 1
    print("\nall checks pass")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
