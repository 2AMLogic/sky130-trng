"""Stage-then-publish for the sizing study's request directories.

A request directory is evidence once a run has left a report (or a job id, or
an error envelope) in it. The generators therefore RENDER every file in memory
first, check the whole batch, and only then publish: a directory that already
holds evidence is never rewritten with files that differ from what is there
(the saved report would no longer match its plan), and nothing is written at
all when any directory of the batch is refused.
"""
from __future__ import annotations

import os
from pathlib import Path

#: files a run or a submission leaves next to the generated inputs
EVIDENCE = ("report.json", "error.json", "submit.json", "submit-attempts.log")


class EvidenceConflict(Exception):
    """Regenerating would change the inputs of a directory that holds evidence."""


def conflicts(outdir: Path, files: dict[str, str]) -> list[str]:
    """Names in `files` that differ from what `outdir` holds, when it holds evidence."""
    if not any((outdir / e).exists() for e in EVIDENCE):
        return []
    return [n for n, text in files.items()
            if (outdir / n).is_file() and (outdir / n).read_text() != text]


def check_batch(batch: list[tuple[Path, dict[str, str]]]) -> None:
    """Raise EvidenceConflict naming every refused directory; write nothing."""
    bad = [f"{d}: {', '.join(c)}" for d, files in batch if (c := conflicts(d, files))]
    if bad:
        raise EvidenceConflict(
            "refusing to rewrite inputs of directories that already hold a report or job "
            "(their evidence would no longer match the plan); regenerate into an empty "
            "directory instead:\n  " + "\n  ".join(bad))


def publish(outdir: Path, files: dict[str, str]) -> None:
    """Write `files` into `outdir` (each through a temp file + rename)."""
    check_batch([(outdir, files)])
    outdir.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        tmp = outdir / f".{name}.tmp"
        tmp.write_text(text)
        os.replace(tmp, outdir / name)


def publish_batch(batch: list[tuple[Path, dict[str, str]]]) -> None:
    check_batch(batch)
    for d, files in batch:
        publish(d, files)
