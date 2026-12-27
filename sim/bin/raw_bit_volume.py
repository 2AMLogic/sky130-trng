"""Shared raw-bit stream and record readers for the raw-bit campaigns.

Reads and verifies the packed bitstreams of `raw-bit-volume-campaign`
records, recovers the transistor `raw_bit` sequence from `corner-run.py`
campaign measurements, and joins the Ts = 20 us volume streams to their
min-entropy estimates. Stdlib only: nothing is executed by path and no file
is read at import time.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

sys.path.insert(0, str(REPO_ROOT / "layout" / "bin"))
from _hashing import sha256_bytes, sha256_text  # noqa: E402

VOLUME_SLUG = "raw-bit-volume-campaign"


class VolumeInputError(ValueError):
    """A volume-record stream is missing, malformed, truncated or mismatched."""


_HEX_RE = re.compile(r"[0-9a-f]*")


def decode_packed_hex(text: str) -> list[int]:
    """Decode packed lowercase hex, MSB of each byte first (as `pack_hex`)."""
    if len(text) % 2 or not _HEX_RE.fullmatch(text):
        raise VolumeInputError("not an even-length lowercase hex string")
    return [int(c) for byte in bytes.fromhex(text) for c in f"{byte:08b}"]


def load_stream(path: Path, n: int, sha256_hex: str) -> list[int]:
    """Read one packed-hex stream file and verify declared n and hash.

    The source hashes the hex characters without the writer's single
    trailing newline (not the decoded bytes).
    """
    try:
        raw = path.read_text()
    except OSError as exc:
        raise VolumeInputError(f"cannot read {path}: {exc}") from exc
    text = raw[:-1] if raw.endswith("\n") else raw
    digest = sha256_text(text)
    if digest != sha256_hex:
        raise VolumeInputError(
            f"{path.name}: sha256 mismatch (declared {sha256_hex}, got {digest})"
        )
    try:
        bits = decode_packed_hex(text)
    except VolumeInputError as exc:
        raise VolumeInputError(f"{path.name}: {exc}") from exc
    if len(bits) != n:
        raise VolumeInputError(
            f"{path.name}: length mismatch (declared n={n}, decoded {len(bits)})"
        )
    return bits


def load_volume_source(source_json: Path) -> tuple[dict, list[tuple[dict, list[int]]], str]:
    """Return (source record, [(manifest row, bits)], sha256 of source JSON)."""
    source_json = Path(source_json)
    try:
        raw = source_json.read_bytes()
        rec = json.loads(raw)
    except (OSError, ValueError) as exc:
        raise VolumeInputError(f"cannot read source record {source_json}: {exc}") from exc
    for key in ("record_id", "slug", "level", "streams"):
        if key not in rec:
            raise VolumeInputError(f"source record lacks `{key}`")
    if rec["slug"] != VOLUME_SLUG:
        raise VolumeInputError(f"source slug {rec['slug']!r} is not {VOLUME_SLUG!r}")
    if source_json.stem != rec["record_id"]:
        raise VolumeInputError("source file name does not match its record_id")
    if not rec["streams"]:
        raise VolumeInputError("source record has an empty stream manifest")
    runs_dir = source_json.parent.parent / "runs" / rec["record_id"]
    streams = []
    for row in rec["streams"]:
        for key in (
            "corner",
            "temp_c",
            "vdd_v",
            "ts_s",
            "ts_name",
            "seed",
            "file",
            "n",
            "sha256_hex",
        ):
            if key not in row:
                raise VolumeInputError(f"manifest row lacks `{key}`: {row.get('file')}")
        if Path(row["file"]).name != row["file"]:
            raise VolumeInputError(f"manifest file {row['file']!r} is not a bare name")
        streams.append((row, load_stream(runs_dir / row["file"], row["n"], row["sha256_hex"])))
    return rec, streams, sha256_bytes(raw)


BIT_RE = re.compile(r"^bit(\d+)$")


def campaign_records(records_dir: Path) -> list[dict]:
    """Raw `corner-run.py` campaign records under `records_dir`.

    Distinguished from derived records by the presence of a `testbench` key
    (every `corner-run.py` record has one; a derived record minted by
    `evidence_record.mint_record` instead carries an `analysis` key and no
    `testbench` key).
    """
    out = []
    if not records_dir.is_dir():
        return out
    for path in sorted(records_dir.glob("*.json")):
        rec = json.loads(path.read_text())
        if "testbench" in rec:
            out.append(rec)
    return out


def extract_sequence(measurements: dict, vdd_v: float) -> tuple[list[int], int, int]:
    """Recover the `raw_bit` 0/1 sequence from one corner's measurements.

    Returns `(bits, n_total, n_excluded)` where `n_excluded` counts samples
    whose paired `validK` measurement did not read as asserted (high) --
    excluded from the returned sequence rather than coerced to a value.
    """
    indices = sorted(
        int(m.group(1)) for name in measurements if (m := BIT_RE.match(name))
    )
    bits: list[int] = []
    excluded = 0
    threshold = 0.5 * vdd_v
    for i in indices:
        valid_key = f"valid{i}"
        if valid_key in measurements and measurements[valid_key] <= threshold:
            excluded += 1
            continue
        bits.append(1 if measurements[f"bit{i}"] > threshold else 0)
    return bits, len(indices), excluded


TS_NAME = "Ts20us"

#: (volume-campaign record, min-entropy record derived from it). Explicit,
#: never auto-selected: the 24-sample transistor streams and the 20260905/06
#: records must not be picked up by a glob.
TS20US_SOURCES = [
    ("sim/raw-bit-volume-campaign/records/20261008-061809-56e0fb7.json",
     "sim/raw-bit-min-entropy/records/20261008-124312-5d44390.json"),
    # 125 C hot corner (#197); min-entropy record minted by this PR with the
    # existing --volume-record adapter (derived, no simulator).
    ("sim/raw-bit-volume-campaign/records/20261008-135454-847b454.json",
     "sim/raw-bit-min-entropy/records/20261008-150026-cd45d91.json"),
]


def load_ts20us_streams(repo_root: Path = REPO_ROOT, sources: list = TS20US_SOURCES,
                        ts_name: str = TS_NAME) -> list[dict]:
    """Ts = 20 us streams (hash-verified) joined to their min-H estimate."""
    out = []
    for vol_rel, h_rel in sources:
        hrec = json.loads((repo_root / h_rel).read_text())
        if hrec["source_json"] != vol_rel:
            raise SystemExit(f"{h_rel} was not derived from {vol_rel}")
        hmap = {(r["corner"], r["temp_c"], r["vdd_v"]): r
                for r in hrec["ts20us_min_entropy"]}
        fails = {}
        for r in hrec["analysis_payload"]["per_stream"]:
            if r["ts_name"] == ts_name:
                fails[(r["corner"], r["temp_c"], r["vdd_v"])] = [
                    k for k, v in r["single_sequence"]["tests"].items()
                    if v["status"] == "FAIL"]
        _, streams, _ = load_volume_source(repo_root / vol_rel)
        for row, bits in streams:
            if row["ts_name"] != ts_name:
                continue
            key = (row["corner"], row["temp_c"], row["vdd_v"])
            est = hmap[key]
            out.append({"corner": key[0], "temp_c": key[1], "vdd_v": key[2],
                        "h": est["h_min_bits"],
                        "binding": est["binding_estimator"],
                        "battery_fails": fails[key],
                        "volume_record": hrec["source_record"],
                        "h_record": hrec["record_id"], "bits": bits})
    return out


def stream_label(s: dict) -> str:
    return f"{s['corner']} {s['temp_c']:g} C {s['vdd_v']:g} V"
