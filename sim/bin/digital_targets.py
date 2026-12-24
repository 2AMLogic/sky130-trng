#!/usr/bin/env python3
"""Named targets of the digital physical chain (issue #702).

A *target* is one design instantiation of the place-and-route and
verification chain: which synthesized netlist, which committed ``klt
place-and-route`` request, which tool pins, and which committed macro
directory its evidence lives in. Three harnesses take a ``--target``
(``sim/digital-pnr/harness/pnr-and-verify.py``,
``sim/digital-functional-verification/harness/fv-cosim.py`` and
``sim/digital-sdf-timed-verification/harness/fv-sdf-cosim.py``) so a second
macro can be produced, verified and recorded beside the first without a
byte of the first one moving.

Why the retired four-word macro is still named here: its request, pins and
geometry are hash-pinned inputs of ``layout/trng_whole/report.json`` and of
the records that cite it, so they stay exactly where they are and the
two-word (depth-2) production flow gets its own request and pins under
``digital/flow/place-and-route/depth2/`` and its own macro directory.

Stdlib only. No klt, no PDK.
"""
from __future__ import annotations

import argparse
import json
import sys
import tarfile
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "layout" / "bin"))
from _hashing import sha256_file  # noqa: E402
FLOW_DIR = "digital/flow/place-and-route"
MANIFEST_DIR = "manifests/artifacts"
ROUTED_V = "trng_digital.routed.v"
PRIVATE_EVIDENCE = "private-evidence.tar.gz"

# The one public sanitized SDF request, for the macro it was submitted for
# (sim/bin/check_signoff_sim_freshness.py re-hashes it for the cited record).
_FOURWORD_DECLARED_REQUEST = (
    "sim/digital-sdf-timed-verification/runs/20261009-172301-8cbd26a/timed-declared.request.json")


@dataclass(frozen=True)
class Target:
    """One design instantiation of the digital physical chain.

    ``request``, ``tool_pins``, ``layout_dir`` and ``declared_request`` are
    repository-relative POSIX paths. ``declared_request`` is the public copy
    of the sanitized SDF request a new run must be byte-identical to, or
    None when no such copy has been published for this DUT yet.
    ``clock_fail_ns`` is the clock period of the SDF harness's fast-clock
    control: short enough that the SDF-annotated routed netlist fails the
    oracle while the same run without the SDF passes. It is a property of
    the routed design (its longest annotated path), measured per target.
    """

    name: str
    fifo_depth_words: int
    request: str
    tool_pins: str
    layout_dir: str
    declared_request: str | None = None
    clock_fail_ns: int = 5

    @property
    def request_path(self) -> Path:
        return REPO_ROOT / self.request

    @property
    def tool_pins_path(self) -> Path:
        return REPO_ROOT / self.tool_pins

    @property
    def layout_path(self) -> Path:
        return REPO_ROOT / self.layout_dir

    @property
    def declared_request_path(self) -> Path | None:
        return REPO_ROOT / self.declared_request if self.declared_request else None

    @property
    def klt_out(self) -> Path:
        """Where klt writes the flow's scratch (``<request dir>/.klt/...``)."""
        return self.request_path.parent / ".klt" / "place-and-route"

    @property
    def routed_v(self) -> Path:
        return self.layout_path / ROUTED_V

    @property
    def sta_json(self) -> Path:
        return self.layout_path / "sta.json"

    @property
    def sdf_gz(self) -> Path:
        return self.layout_path / "trng_digital.sdf.gz"


TARGETS = {
    # The pre-#701 four-word FIFO design. Retired by #701; kept because its
    # request, pins and macro are pinned inputs of committed evidence.
    "fourword": Target(
        name="fourword", fifo_depth_words=4,
        request=f"{FLOW_DIR}/pnr-trng-digital-50khz.json",
        tool_pins=f"{FLOW_DIR}/tool-pins.json",
        layout_dir="layout/trng_digital",
        declared_request=_FOURWORD_DECLARED_REQUEST),
    # The production design: two-word FIFOs (#610 / #701), routed with the
    # electrical repair of #236 and verified on the current model (#702).
    "depth2": Target(
        name="depth2", fifo_depth_words=2,
        request=f"{FLOW_DIR}/depth2/pnr-trng-digital-depth2.json",
        tool_pins=f"{FLOW_DIR}/depth2/tool-pins.json",
        layout_dir="layout/trng_digital_depth2",
        declared_request=None,
        # measured on the route of record: the annotated run passes 13/13 at
        # 4 and 5 ns and fails 8/13 at 3 ns; the unannotated run passes at each
        clock_fail_ns=3),
}

DEFAULT_TARGET = "depth2"


def target(name: str) -> Target:
    """The target called ``name``; ValueError for a name the registry lacks."""
    try:
        return TARGETS[name]
    except KeyError:
        raise ValueError(f"unknown digital target {name!r}; known: {sorted(TARGETS)}") from None


def add_target_argument(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("--target", default=DEFAULT_TARGET, choices=sorted(TARGETS),
                    help=f"which design instantiation to run (default: {DEFAULT_TARGET})")


def load_records(records_dir: Path) -> list[tuple[str, dict]]:
    """``(record id, record)`` of every ``*.json`` under ``records_dir``,
    oldest first (the shared ``<timestamp>-<sha>`` id scheme sorts by time)."""
    if not records_dir.is_dir():
        return []
    out = []
    for p in sorted(records_dir.glob("*.json")):
        out.append((p.stem, json.loads(p.read_text())))
    return out


def latest_pnr_record(records_dir: Path, macro_dir: str) -> dict | None:
    """The newest P&R record that describes the macro directory ``macro_dir``.

    A record minted since #702 names its macro directory (``macro_dir``); one
    naming another directory does not describe this target. Records older
    than that field predate the second macro and are the four-word macro's,
    so they stay candidates for every target. None when no record qualifies.
    """
    cands = [rec for _, rec in load_records(records_dir)
             if rec.get("macro_dir") in (None, macro_dir)]
    return cands[-1] if cands else None


def stored_objects(manifest_dir: Path) -> set[tuple[str, int]]:
    """``(sha256, size)`` of every object the committed manifests under
    ``manifest_dir`` say is in the artifact store. Bytes in this set must not
    be committed (``sim/bin/check_artifact_manifests.py`` fails the tree)."""
    out: set[tuple[str, int]] = set()
    if not manifest_dir.is_dir():
        return out
    for p in sorted(manifest_dir.glob("*.manifest.json")):
        for e in json.loads(p.read_text()).get("entries", []):
            if isinstance(e.get("sha256"), str) and isinstance(e.get("size"), int) and e["size"] > 0:
                out.add((e["sha256"], e["size"]))
    return out


def members_of(stage: Path) -> list[str]:
    """Basenames of the files directly under ``stage``, sorted."""
    return sorted(p.name for p in stage.iterdir() if p.is_file())


def archive_files(stage: Path, archive: Path) -> dict[str, str]:
    """Bundle every file under ``stage`` (flat, by basename) into the gzip
    tarball ``archive`` and return ``{basename: hex sha256}`` of the members.

    A run's private evidence is stored as ONE object rather than one per
    file. The directed program's stimulus, and sometimes a trace, is
    byte-identical to a blob already committed for an earlier macro, and
    ``sim/bin/check_artifact_manifests.py`` fails a tree that tracks the
    bytes of a stored object (issue #347). A tarball has bytes of its own,
    so it stores such a file without the committed copy becoming a
    violation; the returned digests pin each member by name.
    """
    members = {name: sha256_file(stage / name) for name in members_of(stage)}
    with tarfile.open(archive, "w:gz") as tar:
        for name in members:
            tar.add(stage / name, arcname=name)
    return members
