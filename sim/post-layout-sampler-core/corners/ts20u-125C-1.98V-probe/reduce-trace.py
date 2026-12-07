#!/usr/bin/env python3
"""Reduce the issue #865 probe's rawfile to the committed trace (`trace.csv`).

The probe run (`make-snap-valid-probe.py`, then `klt sim --backend local
--outdir <scratch>`) writes one ngspice rawfile of the deck's own `.save`
set: 808,110 points x 61 vectors, over 1 GB as ngspice's default ASCII
rawfile. This streams it once, keeps the vectors the root cause turns on
and samples them where the latch acts -- the reset release, the 320 ns first
capture, the 20.32 us capture edge, the 30.28 us falling edge (the slave
goes opaque) and the 35.3 us snapshot -- and writes one row per sample, the
nearest raw point to each instant. The scalar evidence lives in `report.json`;
this file is for reading the waveforms by eye.

    python3 sim/post-layout-sampler-core/corners/ts20u-125C-1.98V-probe/reduce-trace.py \\
        <scratch>/<corner>/waveform.raw

Reads ngspice's ASCII or binary raw format (stdlib only). Writes `trace.csv`
and `trace.json` (source sha256, point count, the sample instants) beside
itself; `--check` compares against those files instead.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
from pathlib import Path

HERE = Path(__file__).resolve().parent

#: columns in output order: (header, rawfile vector). The sampler nodes are
#: resolved from plan.json's `sampler_map` (the library port each sampler
#: drives, and the fragments the probe generator picked for it), never typed
#: by hand: s0 is the sampler behind the `raw_valid` port (input on `xo`),
#: s1 the one behind `ring_bit1` (input tied to `vdd`).
PORTS = [
    ("t", "time"), ("pclk", "v(pclk)"), ("prst_n", "v(prst_n)"),
    ("praw_valid", "v(praw_valid)"), ("pring_bit1", "v(pring_bit1)"),
    ("praw_bit", "v(praw_bit)"), ("pring_bit2", "v(pring_bit2)"),
    ("xo", "v(xarr.xo)"),
]
ROLES = ("d", "m", "mb", "mc", "s", "qb", "clkb", "rst_n")
#: the in-deck schematic control: its clock and reset are the prefix-free names
TAIL = [("raw_valid", "v(raw_valid)"), ("raw_bit", "v(raw_bit)"), ("xctl_xo", "v(xctl.xo)"),
        ("clk", "v(clk)"), ("rst_n", "v(rst_n)")]


def columns() -> list[tuple[str, str]]:
    plan = json.loads((HERE / "plan.json").read_text())
    by_port = {s["port"]: s for s in plan["sampler_map"]}
    cols = list(PORTS)
    for tag, port in (("s0", "raw_valid"), ("s1", "ring_bit1")):
        cols += [(f"{tag}_{role}", f"v({by_port[port]['nodes'][role]})") for role in ROLES]
    return cols + TAIL


#: sample instants: (from, to, step) in seconds, `to` a whole number of steps
#: after `from`; the nearest raw point to each is taken
WINDOWS = [
    (240e-9, 420e-9, 5e-9),      # reset release at 300 ns, first capture at 320 ns
    (318e-9, 326e-9, 0.5e-9),
    (20.30e-6, 20.36e-6, 1e-9),  # the 20.32 us capture edge
    (20.5e-6, 30.0e-6, 250e-9),  # clk high: slave transparent
    (30.26e-6, 30.32e-6, 1e-9),  # the 30.28 us falling edge: slave opaque
    (30.5e-6, 35.25e-6, 250e-9),
    (35.29e-6, 35.31e-6, 1e-9),  # the 35.3 us snapshot
    (35.5e-6, 40.0e-6, 500e-9),
]


def instants() -> list[float]:
    out = []
    for a, b, step in WINDOWS:
        n = (b - a) / step
        if abs(n - round(n)) > 1e-9:
            raise SystemExit(f"window {a}-{b} is not a whole number of {step} steps")
        out += [a + k * step for k in range(int(round(n)) + 1)]
    return out


def _header(f) -> tuple[list[str], int, bool]:
    """Consume the rawfile header: (vector names, point count, binary?). `f` at the data."""
    info: dict[bytes, bytes] = {}
    while True:
        line = f.readline()
        if not line:
            raise SystemExit("rawfile ended inside its header")
        if line in (b"Binary:\n", b"Values:\n"):
            binary = line == b"Binary:\n"
            break
        key, _, value = line.partition(b":")
        info[key.strip()] = value.strip()
        if key.strip() == b"Variables":
            names = [f.readline().split()[1].decode()
                     for _ in range(int(info[b"No. Variables"]))]
    if b"real" not in info[b"Flags"].split():
        raise SystemExit(f"unsupported Flags {info[b'Flags:']!r}")
    if info[b"Plotname"] != b"Transient Analysis":
        raise SystemExit(f"Plotname {info[b'Plotname:']!r}, not a transient")
    return names, int(info[b"No. Points"]), binary


def _rows(f, names: list[str], binary: bool, keep: list[int]):
    """Yield (point index, [time, *kept values]) for every point, in order."""
    nvars = len(names)
    tcol = names.index("time")
    if binary:
        rec = struct.Struct("<" + "d" * nvars)
        p = 0
        while True:
            buf = f.read(rec.size * 4096)
            if not buf:
                return
            for vals in rec.iter_unpack(buf[:len(buf) // rec.size * rec.size]):
                yield p, [vals[tcol], *(vals[i] for i in keep)]
                p += 1
    p, k, vals = -1, 0, {}
    for line in f:
        t = line.split()
        if not t:  # ngspice ends every point with a blank line
            continue
        if len(t) == 2:  # "<point index> <v0>"
            if vals:
                yield p, [vals[tcol], *(vals[i] for i in keep)]
            p, k, vals = int(t[0]), 0, {}
            v = t[1]
        else:
            k += 1
            v = t[0]
        if k == tcol or k in keep:  # the rawfile's column order is not ours
            vals[k] = float(v)
    if vals:
        yield p, [vals[tcol], *(vals[i] for i in keep)]


def read_raw(path: Path) -> tuple[list[str], int, list[float], list[list[float]]]:
    """(vector names, point count, the raw time of each sample, sampled rows).

    One streaming pass: an instant is settled as soon as a later point is
    no closer to it than the previous one, so only two points are held.
    """
    want = instants()
    cols = columns()
    with open(path, "rb") as f:
        names, npoints, binary = _header(f)
        missing = [v for _, v in cols if v not in names]
        if missing:
            raise SystemExit(f"rawfile lacks saved vectors: {missing}")
        keep = [names.index(v) for _, v in cols[1:]]
        rows: list[list[float]] = []
        taken: list[float] = []
        prev: tuple[float, list[float]] | None = None
        i = 0
        for _p, r in _rows(f, names, binary, keep):
            t, vals = r[0], r[1:]
            while i < len(want) and prev is not None and abs(t - want[i]) >= abs(prev[0] - want[i]):
                rows.append(prev[1])
                taken.append(prev[0])
                i += 1
            if i >= len(want):
                break
            prev = (t, vals)
        if prev is None:
            raise SystemExit(f"{path}: no points")
        while i < len(want):  # past the last point
            rows.append(prev[1])
            taken.append(prev[0])
            i += 1
    return names, npoints, taken, rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("raw", type=Path, help="the probe run's waveform.raw")
    ap.add_argument("--check", action="store_true",
                    help="compare against the committed trace files instead of writing them")
    args = ap.parse_args(argv)
    cols = columns()
    names, npoints, taken, rows = read_raw(args.raw)
    if len(rows) != len(instants()):
        raise SystemExit(f"{len(rows)} sampled rows for {len(instants())} instants")
    csv = [",".join(h for h, _ in cols)]
    csv += [",".join(f"{v:.9g}" for v in (t, *r)) for t, r in zip(taken, rows)]
    h = hashlib.sha256()
    with open(args.raw, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 24), b""):
            h.update(chunk)
    meta = {
        "source": "the probe run's waveform.raw (not committed; the deck's own .save set)",
        "raw_sha256": h.hexdigest(), "raw_bytes": args.raw.stat().st_size,
        "raw_points": npoints, "raw_vectors": len(names),
        "columns": [h for h, _ in cols],
        "windows_s": [list(w) for w in WINDOWS],
        "rows": len(rows),
    }
    ok = True
    for name, text in (("trace.csv", "\n".join(csv) + "\n"), ("trace.json", json.dumps(meta, indent=2) + "\n")):
        target = HERE / name
        if args.check:
            if not target.exists() or target.read_text() != text:
                print(f"{name} does not match a fresh reduction")
                ok = False
        else:
            target.write_text(text)
    print(f"{npoints} points x {len(names)} vectors -> {len(rows)} rows, {len(cols)} columns "
          f"({meta['raw_sha256'][:16]}, {meta['raw_bytes']} bytes)")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
