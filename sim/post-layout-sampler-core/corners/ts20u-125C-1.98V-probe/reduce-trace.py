#!/usr/bin/env python3
"""Reduce the issue #865 probe's rawfile to the committed trace (`trace.csv`).

The probe run (`make-snap-valid-probe.py`, then `klt sim --backend local
--outdir <scratch>`) writes one ngspice rawfile of the deck's own `.save`
set: about 8e5 points x ~35 vectors, too large to commit. This picks the
vectors the root cause turns on and samples them where the latch acts -- the
reset release, the 320 ns first capture, the 20.32 us capture edge, the
30.28 us falling edge (the slave goes opaque) and the 35.3 us snapshot --
and writes one row per sample. The scalar evidence lives in `report.json`;
this file is for reading the waveforms by eye.

    python3 sim/post-layout-sampler-core/corners/ts20u-125C-1.98V-probe/reduce-trace.py \\
        <scratch>/waveform.raw

Reads ngspice's binary or ASCII raw format (stdlib only). Writes `trace.csv`
and `trace.json` (source sha256, point count, the sample instants) beside
itself; `--check` compares against those files instead.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

#: columns in output order: (header, vector in the rawfile)
X = "xarr.xpex."
COLUMNS = [
    ("t", "time"),
    ("pclk", "pclk"), ("prst_n", "prst_n"),
    ("praw_valid", "praw_valid"), ("pring_bit1", "pring_bit1"),
    ("praw_bit", "praw_bit"), ("pring_bit2", "pring_bit2"),
    ("xo", "xarr.xo"),
    ("s0_d", X + "xo__t3"), ("s0_m", X + "m__t2"), ("s0_mb", X + "mb__t0"),
    ("s0_mc", X + "mc__t0"), ("s0_s", X + "s__t0"), ("s0_qb", X + "qb__t4"),
    ("s0_clkb", X + "clkb__t2"), ("s0_rst_n", X + "rst_n__t10"),
    ("s1_d", X + "vdd__t27"), ("s1_m", X + "m__t12"), ("s1_mb", X + "mb__t02"),
    ("s1_mc", X + "mc__t02"), ("s1_s", X + "s__t02"), ("s1_qb", X + "qb__t42"),
    ("s1_clkb", X + "clkb__t22"), ("s1_rst_n", X + "rst_n__t12"),
    ("raw_valid", "raw_valid"), ("raw_bit", "raw_bit"), ("sclk", "sclk"),
]

#: sample instants: (from, to, step) in seconds; the nearest raw point is taken
WINDOWS = [
    (240e-9, 420e-9, 5e-9),      # reset release at 300 ns, first capture at 320 ns
    (318e-9, 326e-9, 0.5e-9),
    (20.30e-6, 20.36e-6, 1e-9),  # the 20.32 us capture edge
    (20.5e-6, 30.0e-6, 250e-9),  # clk high: slave transparent
    (30.26e-6, 30.32e-6, 1e-9),  # the 30.28 us falling edge: slave opaque
    (30.5e-6, 35.25e-6, 250e-9),
    (35.29e-6, 35.31e-6, 1e-9),  # the 35.3 us snapshot
    (35.5e-6, 40.3e-6, 500e-9),
]


def read_raw(path: Path) -> tuple[list[str], list[float]]:
    """(vector names, rows) of a real-valued transient rawfile."""
    data = path.read_bytes()
    head, binary, body = data.partition(b"\nBinary:\n")
    if binary:
        lines = head.decode().splitlines()
    else:
        text = data.decode(errors="replace")
        head_text, values, tail = text.partition("\nValues:\n")
        if not values:
            raise SystemExit(f"{path}: neither a Binary: nor a Values: rawfile")
        lines = head_text.splitlines()
        body = tail.split()  # "<point index> <v0> ... <v(n-1)>" per point
    flags = next(l.split(":", 1)[1].strip() for l in lines if l.startswith("Flags:"))
    if "real" not in flags.split():
        raise SystemExit(f"{path}: unsupported Flags {flags!r}")
    nvars = int(next(l.split(":")[1] for l in lines if l.startswith("No. Variables:")))
    npoints = int(next(l.split(":")[1] for l in lines if l.startswith("No. Points:")))
    plot = next(l.split(":", 1)[1].strip() for l in lines if l.startswith("Plotname:"))
    if plot != "Transient Analysis":
        raise SystemExit(f"{path}: Plotname {plot!r}, not a transient")
    i = lines.index("Variables:")
    names = [l.split()[1] for l in lines[i + 1:i + 1 + nvars]]
    if binary:  # nvars little-endian doubles per point
        want = nvars * npoints * 8
        if len(body) < want:
            raise SystemExit(f"{path}: {len(body)} bytes of data, expected {want}")
        flat = struct.unpack(f"<{nvars * npoints}d", body[:want])
        rows = [list(flat[p * nvars:(p + 1) * nvars]) for p in range(npoints)]
    else:
        if len(body) < (nvars + 1) * npoints:
            raise SystemExit(f"{path}: {len(body)} value tokens, expected {(nvars + 1) * npoints}")
        rows = [[float(v) for v in body[p * (nvars + 1) + 1:(p + 1) * (nvars + 1)]]
                for p in range(npoints)]
    return names, rows


def sample(names: list[str], rows: list[float]) -> list[list[float]]:
    idx = {n: i for i, n in enumerate(names)}
    missing = [v for _, v in COLUMNS if v not in idx]
    if missing:
        raise SystemExit(f"rawfile lacks saved vectors: {missing}")
    times = [r[0] for r in rows]
    out = []
    for a, b, step in WINDOWS:
        n = int(round((b - a) / step))
        for k in range(n + 1):
            t = a + k * step
            # rows are time-ordered; bisect to the nearest point
            import bisect  # noqa: PLC0415
            j = min(max(bisect.bisect_left(times, t), 1), len(times) - 1)
            if abs(times[j - 1] - t) <= abs(times[j] - t):
                j -= 1
            out.append([rows[j][idx[v]] for _, v in COLUMNS])
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("raw", type=Path, help="the probe run's waveform.raw")
    ap.add_argument("--check", action="store_true",
                    help="compare against the committed trace files instead of writing them")
    args = ap.parse_args(argv)
    names, rows = read_raw(args.raw)
    table = sample(names, rows)
    csv = [",".join(h for h, _ in COLUMNS)]
    csv += [",".join(f"{v:.9g}" for v in r) for r in table]
    meta = {
        "source": "the probe run's waveform.raw (not committed; the deck's own .save set)",
        "raw_sha256": hashlib.sha256(args.raw.read_bytes()).hexdigest(),
        "raw_points": len(rows), "raw_vectors": len(names),
        "columns": [h for h, _ in COLUMNS],
        "windows_s": [list(w) for w in WINDOWS],
        "rows": len(table),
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
    print(f"{len(rows)} points x {len(names)} vectors -> {len(table)} rows, {len(COLUMNS)} columns"
          f" ({meta['raw_sha256'][:16]})")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
