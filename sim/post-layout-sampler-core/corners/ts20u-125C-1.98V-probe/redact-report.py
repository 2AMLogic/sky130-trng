#!/usr/bin/env python3
"""Drop client-local paths from the probe's `report.json` (sim/README.md, "Public evidence content").

Until the `klt` emitters stop recording them (klayout-tools#9187), a response
saved from a local run carries the client's absolute paths: the ngspice binary
and the per-corner artifact locations under the scratch directory. None of
that is reproducibility evidence; the rawfile's sha256 lives in `trace.json`
and the deck's in `plan.json`. This sets those fields to `null`, the value klt
itself writes for an artifact it did not keep, and leaves everything else --
`job_id`, `instance_type`, the provenance hashes -- as klt wrote it.

    python3 sim/post-layout-sampler-core/corners/ts20u-125C-1.98V-probe/redact-report.py [--check]

Rewrites `report.json` beside itself (indent 2, as klt writes it); `--check`
exits 1 if any absolute path remains or the file is not in the rewritten form.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPORT = HERE / "report.json"
#: instance-identifying keys, dropped wherever they appear (no fleet run here)
IDENTIFIERS = ("instance_id", "ami_id", "availability_zone")


def redact(obj):
    """Return (cleaned object, list of what was removed)."""
    removed: list[str] = []

    def walk(o, path=""):
        if isinstance(o, dict):
            for key in list(o):
                if key in IDENTIFIERS:
                    del o[key]
                    removed.append(f"{path}.{key}")
                else:
                    o[key] = walk(o[key], f"{path}.{key}")
            return o
        if isinstance(o, list):
            return [walk(v, f"{path}[{i}]") for i, v in enumerate(o)]
        if isinstance(o, str) and o.startswith("/"):
            removed.append(f"{path} = {o}")
            return None
        return o

    return walk(obj), removed


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true",
                    help="verify report.json carries no client path instead of rewriting it")
    args = ap.parse_args(argv)
    original = REPORT.read_text()
    cleaned, removed = redact(json.loads(original))
    text = json.dumps(cleaned, indent=2) + "\n"
    if args.check:
        if removed:
            print("client-local paths still in report.json:\n  " + "\n  ".join(removed))
            return 1
        if text != original:
            print("report.json is not in its redacted form (re-run without --check)")
            return 1
        print("report.json carries no client path")
        return 0
    REPORT.write_text(text)
    print(f"report.json: {len(removed)} client-local field(s) removed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
