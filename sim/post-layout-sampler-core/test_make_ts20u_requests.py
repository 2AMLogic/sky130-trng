#!/usr/bin/env python3
"""klt-free unit test of the Ts = 20 us request generator (issue #604).

Covers the contract the batch fleet run and the issue's acceptance criteria
depend on, with no klt, no PDK, no ngspice:

* the emitted netlist body is a circuit BODY -- both committed netlists
  inlined, both legs instantiated, no .lib/.temp/.tran/.meas/.control/.end
  (klt sim owns those), and no title card (line 1 is a comment);
* the three recorded stimulus deviations are actually in the cards: clk at
  Ts = 20 us with the control's own 49.8 % duty and 320 ns first edge;
  en/rst PULSE widths that never fall inside tstop while keeping the 5 ns /
  300 ns release instants (the W_RST anchor's bit-identity); tstep 50p with
  the 3480 s unit timeout that fits the fleet's 3600 s whole-job ceiling;
* every measurement window sits inside the .tran stop, W_RST is exactly the
  committed control's own 50-250 ns, W_ACT is exactly one complete clk
  period with edges at both endpoints, and the halves subdivide it;
* request/plan shape: backend batch, save_mode netlist, 12-digit
  measurement precision, all ten supplies on the 1.98 V axis, process ff,
  the two committed control record paths, and netlist sha256 consistency;
* issue #865: the two deterministic `*_snap_valid` snapshots carry the
  VDD +/- 50 mV rail limits and nothing else does, every other request
  field and the plan still reproduce the archived inputs byte for byte,
  and the archived readings grade as the issue describes -- the hot
  extracted 0.000397 V fails, the three near-rail values pass -- where
  the archived reports, which carried no limit, called all four `pass`;
* issue #865's probe (`make-snap-valid-probe.py`): PR #628's hot deck plus
  `.save` lines only, reproducing the committed request and plan; the
  sampler map that pins the root cause (the library's `raw_valid` port
  samples `xo`; four aliases disagree with `lvs.json`); and the committed
  probe report carrying the readings the disposition cites -- reset never
  re-asserted, the `vdd`-tied sampler high from the first capture, the
  `xo` sampler's LOW held from 20.32 us to the snapshot, all 74 archived
  cards reproduced exactly;
* determinism: two emissions are byte-identical;
* the committed corners/ request directories are reproduced -- byte for
  byte while the live PEX library is the one they were rendered with, and
  since issue #942 renamed four sampler-output ports in that library,
  outside the inlined library block: the deck minus that block, the .meas
  cards and every plan field but the two that bind the deck to its library
  (see _check_reproduces_committed; the deterministic request's
  `*_snap_valid` limits of issue #865 are set aside for that comparison).
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
GEN = HERE / "make-ts20u-requests.py"
PROBE_GEN = HERE / "make-snap-valid-probe.py"
ARCHIVED = HERE / "corners" / "ts20u-125C-1.98V"
PROBE = HERE / "corners" / "ts20u-125C-1.98V-probe"
DESIGN = REPO / "design" / "sampler_core.spice"
PEX = REPO / "layout" / "pex-sampler-core" / "sampler_core_pex.spice"

#: The PEX library the committed corners/ directories were rendered with
#: (each plan.json's `pex_lib.sha256`). Issue #942 renamed four sampler-output
#: ports in layout/pex-sampler-core/sampler_core_pex.spice, so a deck rendered
#: from the live tree reproduces the committed ones only OUTSIDE the inlined
#: library block. These are the committed decks' sha256 with that block
#: removed, derived once -- before #942 -- from decks hashing to the committed
#: plan.json `netlist_sha256` values (ts20u: PR #628's 36342ad55f4ec1c3...).
COMMITTED_PEX_LIB_SHA256 = "2aad0267cba9c927a33ab2adfc9f869f962137ac089393a3a79b59d950f05521"
COMMITTED_SANS_PEX_SHA256 = {
    "20u": "860215b25aee92feb4740bcc14e246b597ccfa60c49e96b3bd73839cebf5bf7c",
    "100n": "0c9218d7319cbd3747421b9311a58ccfa747a29f734b21b62cb86e4562303d9c",
}

TSTOP_S = 40.4e-6
TS_S = 20e-6
CLK_T0_S = 320e-9
FAILURES: list[str] = []


def check(cond: bool, msg: str) -> None:
    if cond:
        print(f"  ok: {msg}")
    else:
        FAILURES.append(msg)
        print(f"  FAIL: {msg}")


def parse_t(tok: str) -> float:
    mult = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3}
    return float(tok[:-1]) * mult[tok[-1]] if tok[-1].isalpha() else float(tok)


def emit(tmp: Path, period: str = "20u") -> dict[str, Path]:
    out = tmp / "corners"
    subprocess.run([sys.executable, str(GEN), str(out), "--points", "both", "--period", period],
                   check=True, capture_output=True)
    return {tag: out / f"ts{period}-{tag}-1.98V" for tag in ("m40C", "125C")}


def test_body(d: Path) -> None:
    body = (d / "netlist.cir").read_text()
    print("netlist body:")
    check(body.splitlines()[0].startswith("*"), "line 1 is a comment, not a title card")
    for card in (".control", ".endc", ".end\n", ".tran ", ".lib ", ".temp",
                 ".meas "):
        check(not re.search(r"(?m)^\s*" + re.escape(card.strip()) + r"\b",
                            body) if card != ".end\n" else
              not re.search(r"(?m)^\.end\s*$", body),
              f"body carries no klt-owned card {card.strip()!r}")
    check(".option scale=1u" in body, ".option scale=1u preserved")
    check("Vsub vsubs 0 dc 0" in body, "substrate hard tie preserved")
    check(DESIGN.read_text() in body, "design/sampler_core.spice inlined verbatim")
    check(PEX.read_text() in body, "sampler_core_pex.spice inlined verbatim")
    check(re.search(r"(?m)^xarr ", body) and "sampler_core_pex" in body,
          "extracted leg xarr instantiates sampler_core_pex")
    check(re.search(r"(?m)^xctl ", body) and re.search(r"(?m)^\+ sampler_core$",
          body), "control leg xctl instantiates .subckt sampler_core")
    check(".ic v(xarr.ro1)=0 v(xarr.ro2)=0 v(xarr.ro3)=0 v(xarr.ro4)=0" in body and
          ".ic v(xctl.ro1)=0 v(xctl.ro2)=0 v(xctl.ro3)=0 v(xctl.ro4)=0" in body,
          "both legs' .ic ring start-up states present")
    save_ok = all(t in body for t in (
        ".save v(xarr.ro1)", "v(xctl.ro4) v(xctl.xo)", ".save v(praw_bit)",
        "v(raw_bit) v(raw_valid)", "v(ring_bit3)",
        ".save i(Vddrp1) i(Vddrp2) i(Vddrp3) i(Vddrp4) i(Vddp)",
        ".save i(Vddr1) i(Vddr2) i(Vddr3) i(Vddr4) i(Vdd)"))
    check(save_ok, ".save set covers the measured vectors")


def test_stimulus(d: Path) -> None:
    body = (d / "netlist.cir").read_text()
    print("stimulus deviations:")
    for name in ("Vclkp", "Vclk"):
        m = re.search(rf"(?m)^{name} \S+ 0 PULSE\(0 1\.98 (\S+) 100p 100p (\S+) (\S+)\)$", body)
        check(bool(m), f"{name} card found")
        if m:
            check(abs(parse_t(m.group(1)) - CLK_T0_S) < 1e-15,
                  f"{name} first edge at 320n")
            check(abs(parse_t(m.group(2)) - 9.96e-6) < 1e-12,
                  f"{name} high width 9.96u (49.8 % duty)")
            check(abs(parse_t(m.group(3)) - TS_S) < 1e-15,
                  f"{name} period 20u")
    for name in ("Venp1", "Ven4"):
        m = re.search(rf"(?m)^{name} \S+ 0 PULSE\(0 1\.98 (\S+) 100p 100p (\S+) (\S+)\)$", body)
        check(bool(m) and abs(parse_t(m.group(1)) - 5e-9) < 1e-15,
              f"{name} releases at 5n")
        check(bool(m) and parse_t(m.group(2)) > TSTOP_S,
              f"{name} stays high past tstop")
    for name in ("Vrstnp", "Vrstn"):
        m = re.search(rf"(?m)^{name} \S+ 0 PULSE\(0 1\.98 (\S+) 100p 100p (\S+) (\S+)\)$", body)
        check(bool(m) and abs(parse_t(m.group(1)) - 300e-9) < 1e-15,
              f"{name} releases at 300n (W_RST anchor)")
        check(bool(m) and parse_t(m.group(2)) > TSTOP_S,
              f"{name} stays high past tstop")


def test_request(d: Path, temp_c: float) -> None:
    req = json.loads((d / "request.json").read_text())
    plan = json.loads((d / "plan.json").read_text())
    print(f"request ({temp_c:+g} C):")
    check(req["backend"] == "batch", "backend batch (never a local grid)")
    check(req["corners"]["process"] == ["ff"], "process axis ff only")
    check(req["corners"]["temperature_c"] == [temp_c], "temperature axis")
    supplies = req["corners"]["supply_v"]
    check(sorted(supplies) == sorted(
        [f"Vddrp{i}" for i in (1, 2, 3, 4)] + ["Vddp"] +
        [f"Vddr{i}" for i in (1, 2, 3, 4)] + ["Vdd"]),
        "all ten supplies on the axis")
    check(all(v == [1.98] for v in supplies.values()), "supply axis 1.98 V")
    check(req["analysis"] == {"kind": "tran", "args": "50p 40.4u uic"},
          "analysis .tran 50p 40.4u uic (recorded tstep deviation)")
    check(req["options"]["timeout_s"] + 120 <= 3600,
          "unit timeout + overhead fits the fleet whole-job ceiling")
    check(req["options"]["save_mode"] == "netlist",
          "save_mode netlist (the deck's own .save set is the memory bound)")
    init = req["options"]["ngspice_init"]
    check("set measureprec=12" in init and "set numdgt=12" in init,
          "12-digit measurement precision requested")
    names = {m["name"] for m in req["measurements"]}
    check(len(names) == len(req["measurements"]) == 74,
          "74 uniquely-named measurements")
    in_window = True
    for m in req["measurements"]:
        for tok in re.findall(r"(?:FROM|TO|AT)=([0-9.]+[a-z]?)", m["spice"]):
            in_window &= parse_t(tok) <= TSTOP_S + 1e-15
    check(in_window, "every window/AT inside the .tran stop")
    rst = [m for m in req["measurements"] if m["name"].endswith("_rst")]
    check(rst and all("FROM=50n TO=250n" in m["spice"] for m in rst),
          "W_RST exactly the committed control's 50-250 ns")
    act = [m for m in req["measurements"] if m["name"].endswith("_act")]
    check(act and all("FROM=20.32u TO=40.32u" in m["spice"] for m in act),
          "W_ACT exactly one complete clk period, edges at both endpoints")
    lo = [m for m in req["measurements"] if m["name"].endswith("_lo")]
    hi = [m for m in req["measurements"] if m["name"].endswith("_hi")]
    check(lo and all("FROM=20.32u TO=30.32u" in m["spice"] for m in lo) and
          hi and all("FROM=30.32u TO=40.32u" in m["spice"] for m in hi),
          "stationarity halves subdivide W_ACT")
    snap = [m for m in req["measurements"] if "_snap_" in m["name"]]
    check(len(snap) == 12 and all("AT=35.3u" in m["spice"] for m in snap),
          "12 snapshots at the mid-low opaque-slave phase")
    per = [m for m in req["measurements"] if re.search(r"_r[1-4][ab]$", m["name"])]
    check(len(per) == 16 and all("rise=3" in m["spice"] or "rise=13" in m["spice"]
                                 for m in per),
          "ring periods use the control deck's rise=3/rise=13 estimator")
    check(plan["netlist_sha256"] == _sha(d / "netlist.cir"),
          "plan.json netlist sha256 matches the emitted file")
    check(plan["design_lib"]["sha256"] == _sha(DESIGN) and
          plan["pex_lib"]["sha256"] == _sha(PEX),
          "plan.json pins both inlined netlists")
    check(plan["historical_records"] == [
        "sim/post-layout-sampler-core/records/20260908-050034-ef0db50.json",
        "sim/post-layout-sampler-core/records/20260908-053634-ef0db50.json"],
        "plan.json names the historical reference records")
    check(len(plan["deviations"]) == 4, "four recorded deviations")
    check(plan["timing"]["ts_s"] == TS_S and plan["timing"]["uic"] is True,
          "plan.json timing block")


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _absolute_paths(obj, path="") -> list[str]:
    """Every absolute-path string value in a parsed klt response."""
    if isinstance(obj, dict):
        return sum((_absolute_paths(v, f"{path}.{k}") for k, v in obj.items()), [])
    if isinstance(obj, list):
        return sum((_absolute_paths(v, f"{path}[{i}]") for i, v in enumerate(obj)), [])
    return [f"{path} = {obj}"] if isinstance(obj, str) and obj.startswith("/") else []


RAIL_LOW = 0.05    # a logic LOW is below this (V)
RAIL_HIGH = 1.93   # a logic HIGH is above this (V): VDD - 50 mV


def test_probe() -> None:
    """issue #865: the probe is PR #628's hot deck plus .save lines, its map
    pins the root cause, and the committed report carries the readings the
    disposition cites."""
    print("snap_valid probe:")
    with tempfile.TemporaryDirectory() as td:
        r = subprocess.run([sys.executable, str(PROBE_GEN), td], capture_output=True, text=True)
        if r.returncode:
            raise SystemExit(f"probe generator failed ({r.returncode}): {r.stderr.strip()}")
        out = Path(td) / PROBE.name
        for name in ("request.json", "plan.json"):
            check((out / name).read_bytes() == (PROBE / name).read_bytes(),
                  f"probe reproduces committed {name}")
        deck = (out / "netlist.cir").read_text()
        cut = deck.index("\n* ---- issue #865 probe")
        archived = json.loads((ARCHIVED / "plan.json").read_text())["netlist_sha256"]
        check(hashlib.sha256(deck[:cut].encode()).hexdigest() == archived,
              "probe deck = the archived hot deck (plan.json's sha) plus appended lines")
        check(all(not line or line.startswith((".save ", "*")) for line in deck[cut:].splitlines()),
              "appended lines are .save cards only: no circuit or stimulus change")
    plan = json.loads((PROBE / "plan.json").read_text())
    check(plan["alias_check"]["mismatched_ports"] == ["raw_bit", "raw_valid", "ring_bit1", "ring_bit2"],
          "four sampler-output aliases in pex.json disagree with lvs.json")
    ports = {s["port"]: s["d_net"] for s in plan["sampler_map"]}
    check(ports == {"raw_bit": "ro2", "raw_valid": "xo", "ring_bit1": "vdd",
                    "ring_bit2": "ro1", "ring_bit3": "ro3", "ring_bit4": "ro4"},
          "by connectivity the library's raw_valid port samples xo and ring_bit1 is the vdd-tied sampler")
    req = json.loads((PROBE / "request.json").read_text())
    names = [m["name"] for m in req["measurements"]]
    check(req["backend"] == "local" and len(names) == len(set(names)) == 155,
          "probe request: local backend, 155 uniquely-named cards")
    report = json.loads((PROBE / "report.json").read_text())
    v = {m["name"]: m["worst_case"]["value"] for m in report["measurements"]}
    st = {m["name"]: m["status"] for m in report["measurements"]}
    check(report["status"] == "fail" and st["x_snap_valid"] == "fail" and st["s_snap_valid"] == "pass",
          "the probe run fails on x_snap_valid alone: the limit catches the archived LOW")
    check(not _absolute_paths(report),
          "the committed probe report carries no client-local path (sim/README.md, Public evidence content)")
    archived_report = json.loads((ARCHIVED / "report.json").read_text())
    av = {m["name"]: m["worst_case"]["value"] for m in archived_report["measurements"]}
    check(all(v[n] == av[n] for n in av), "the probe reproduces all 74 archived cards exactly")
    check(all(v[n] > RAIL_HIGH for n in ("p_rst_pin_min", "p_rst_s0_rst_n_min", "p_rst_s0_rst_n_slave_min",
                                         "p_rst_s1_rst_n_min", "p_rst_s1_rst_n_slave_min")),
          "reset released at the pin and at both extracted latches, never re-asserted")
    check(v["p_s1_q_post_e1"] > RAIL_HIGH and v["p_s1_q_hi_min"] > RAIL_HIGH and v["p_s1_q_lo_min"] > RAIL_HIGH
          and v["p_s1_d_pre_e2"] > RAIL_HIGH and v["p_s1_d_at_e2"] > RAIL_HIGH,
          "the vdd-tied sampler captured VDD at the first edge and held it through the snapshot")
    check(v["p_s0_d_at_e2"] < RAIL_LOW and v["p_s0_m_post_e2"] < RAIL_LOW and v["p_xo_pre_e2"] < RAIL_LOW
          and v["p_s0_q_lo_max"] < RAIL_LOW and v["p_s0_q_hi_max"] < RAIL_LOW and v["p_s0_q_pre_e2"] < RAIL_LOW,
          "the xo sampler captured xo LOW at 20.32 us and held it to the snapshot")
    check(abs(v["p_clk_r2"] - (CLK_T0_S + TS_S)) < 1e-9
          and abs(v["p_clk_f2"] - (CLK_T0_S + TS_S + 9.96e-6)) < 1e-9,
          "the 20.32 us capture edge and the 30.28 us falling edge where the trace reads them")


def _sha_text(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _check_reproduces_committed(path: Path, period: str) -> None:
    """A regenerated request directory reproduces its committed corners/ twin.

    Byte for byte while the live PEX library is the one the committed deck was
    rendered with. Otherwise (issue #942 renamed four sampler-output ports in
    that library) the deck can only match outside the inlined library block:
    the deck minus that block must hash to the committed deck minus the same
    block, request.json -- the .meas cards, which name nodes and carry no
    library bytes -- must be the committed file, and every plan field but the
    two that bind the deck to its library must be the committed value.
    """
    committed = HERE / "corners" / path.name
    live = _sha(PEX)
    deck = (path / "netlist.cir").read_text()
    pex = PEX.read_text()
    check(deck.count(pex) == 1 and _sha_text(deck.replace(pex, "", 1))
          == COMMITTED_SANS_PEX_SHA256[period],
          f"{path.name}: deck minus the PEX library block is the committed deck's")
    for name in ("request.json", "plan.json"):
        was, now = (committed / name).read_bytes(), (path / name).read_bytes()
        if name == "request.json":
            # issue #865: the two deterministic *_snap_valid cards now carry
            # rail limits the archived request lacks; everything else is the
            # committed request (test_valid_limits pins the limits themselves)
            req = json.loads(now)
            for m in req["measurements"]:
                m.pop("limits", None)
            now = (json.dumps(req, indent=2) + "\n").encode()
        if live == COMMITTED_PEX_LIB_SHA256:
            check(was == now, f"{path.name}: reproduces committed {name}")
            continue
        old, new = json.loads(was), json.loads(now)
        binding = ("netlist_sha256", "pex_lib")
        same = {k: v for k, v in old.items() if k not in binding} == {
            k: v for k, v in new.items() if k not in binding}
        if name == "request.json":
            check(same and was == now,
                  f"{path.name}: reproduces committed {name} (no library binding)")
        else:
            check(same and old["pex_lib"]["sha256"] == COMMITTED_PEX_LIB_SHA256
                  and new["pex_lib"]["sha256"] == live
                  and new["netlist_sha256"] == _sha_text(deck),
                  f"{path.name}: reproduces committed {name} outside the PEX library "
                  "binding (#942)")


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        dirs = emit(tmp)
        for tag, temp_c in (("m40C", -40.0), ("125C", 125.0)):
            print(f"[{tag}]")
            test_body(dirs[tag])
            test_stimulus(dirs[tag])
            test_request(dirs[tag], temp_c)
        short = emit(tmp, "100n")
        for tag, d in short.items():
            # Apart from the clock widths and periods, all circuit cards must match.
            cards = [line for line in (d / "netlist.cir").read_text().splitlines()
                     if line and not line.startswith("*")]
            slow_cards = [line for line in (dirs[tag] / "netlist.cir").read_text().splitlines()
                          if line and not line.startswith("*")]
            clocks = [line for line in cards if line.startswith(("Vclk ", "Vclkp "))]
            check(len(clocks) == 2 and all("320n 100p 100p 49.8n 100n)" in c for c in clocks),
                  f"{tag}: both controls use the 100 ns clock")
            check(cards == [c.replace("9.96u 20u)", "49.8n 100n)") for c in slow_cards],
                  f"{tag}: control preserves the slow deck's netlists, load and other stimulus")
            req = json.loads((d / "request.json").read_text())
            check(req["analysis"]["args"] == "50p 850n uic" and len(req["measurements"]) == 20,
                  f"{tag}: short control measures ten rails in two windows")
            for window, span in (("_act", "FROM=420n TO=820n"), ("_rst", "FROM=50n TO=250n")):
                cards = [m["spice"] for m in req["measurements"] if m["name"].endswith(window)]
                check(len(cards) == 10 and all(span in c for c in cards), f"{tag}: {window} window")
            for path in (d, dirs[tag]):
                _check_reproduces_committed(path, "100n" if path is d else "20u")
            test_valid_limits(dirs[tag])
        again = emit(tmp / "again")
        for tag in ("m40C", "125C"):
            check((again[tag] / "netlist.cir").read_bytes() ==
                  (dirs[tag] / "netlist.cir").read_bytes() and
                  (again[tag] / "request.json").read_bytes() ==
                  (dirs[tag] / "request.json").read_bytes(),
                  f"{tag}: deterministic re-emission")
    test_probe()
    if FAILURES:
        print(f"\n{len(FAILURES)} check(s) failed")
        return 1
    print("\nall checks passed")
    return 0


#: issue #865: VDD +/- the whole-block program's 50 mV rail tolerance
VALID_LIMITS = {"min": 1.93, "max": 2.03}
SNAP_VALID = ("x_snap_valid", "s_snap_valid")


def grade(value: float, limits: dict) -> tuple[str, float]:
    """klt sim's inclusive-bound grade (``_evaluate_limits``), mirrored.

    ``(status, margin)``: no limits -> reported but never fails, as in klt;
    otherwise margin is the nearer bound's headroom, or the violation.
    Kept in step with the klt evaluator by
    ``corners/ts20u-125C-1.98V-probe/grade-snap-valid.py``, which runs klt's
    own function on the same four readings.
    """
    margins = []
    if "min" in limits:
        margins.append(value - limits["min"])
    if "max" in limits:
        margins.append(limits["max"] - value)
    if not margins:
        return "pass", None
    margin = min(margins)
    return ("fail" if margin < 0 else "pass"), margin


def test_valid_limits(d: Path) -> None:
    req = json.loads((d / "request.json").read_text())
    committed = HERE / "corners" / d.name
    print(f"deterministic valid limits ({d.name}):")
    limited = {m["name"]: m["limits"] for m in req["measurements"] if "limits" in m}
    check(sorted(limited) == sorted(SNAP_VALID),
          "exactly the two *_snap_valid cards carry limits (the ten bit snapshots stay characterization)")
    check(all(v == VALID_LIMITS for v in limited.values()),
          "limits are 1.98 V +/- 50 mV (the whole-block program's rail tolerance)")
    stripped = json.loads(json.dumps(req))
    for m in stripped["measurements"]:
        m.pop("limits", None)
    check(json.dumps(stripped, indent=2) + "\n" == (committed / "request.json").read_text(),
          f"{d.name}: every other request field reproduces the archived inputs")
    # what the limit would have done to the archived run of this directory
    report = json.loads((committed / "report.json").read_text())
    check(report["status"] == "pass" and report["coverage"]["measurements_with_limits"] == 0,
          f"{d.name}: archived report passed with no limit checked")
    for name in SNAP_VALID:
        row = next(m for m in report["measurements"] if m["name"] == name)
        value = row["worst_case"]["value"]
        status, margin = grade(value, limited.get(name, {}))
        expect = "fail" if (d.name, name) == ("ts20u-125C-1.98V", "x_snap_valid") else "pass"
        shown = "no limit" if margin is None else f"margin {margin:+.3f} V"
        check(row["limits"] is None and row["status"] == "pass" and status == expect,
              f"{d.name}: archived {name} = {value:.6g} V grades {expect} under the limit "
              f"({shown}; the archived report called it pass)")
    flipped = grade(1.979999647967, {"min": 0.0, "max": 0.05})
    check(flipped[0] == "fail", "a deliberately wrong expectation (rail-high value graded against a low band) fails")


if __name__ == "__main__":
    raise SystemExit(main())
