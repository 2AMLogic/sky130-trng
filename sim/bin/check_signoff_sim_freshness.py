#!/usr/bin/env python3
"""Freshness guard for signoff-cited analog PEX and digital SDF evidence.

signoff/block-manifest.json cites the SDF functional-verification report
unpinned (the native envelope records no input hash), so the signoff-check
re-render alone cannot notice that the DUT, SDF, testbench or oracle changed
after the simulation ran.  The record's input-hashes.json does pin them; this
checker compares those pins with the bytes in the working tree. For 7.analog,
the pinned grader can return check_failed before checking the layout pin, so
the checker binds the GDS and netlist pins in input-hashes.json to the PEX
envelope before comparing those pins with the files in the shared per-pin loop
(the one measurement-harness pin is exempted narrowly; see PEX_PIN_EXEMPTIONS).

Read-only, no simulator and no PDK; stdlib plus the repo's shared digest helper
(layout/bin/_hashing.py).  Only the *currently cited* record is checked;
historical records are never compared with today's sources.

    check_signoff_sim_freshness.py [--repo-root DIR] [--manifest PATH] [--item ID]

Exit 0: every checkable pin matches, or the item carries no citation (nothing
to revalidate; a present but malformed citation is still exit 2).  Exit 1: drift / missing / malformed
(each problem names the path and record).  Exit 2: usage or unreadable input.

With --require the item is a required row (a milestone signoff, 2AMLogic/2am#9146):
a missing citation is exit 1 naming the row. The digital citation must be
unpinned (its envelope carries no input digest) and match the declared baseline
run and its SDF. The analog summary and per-row delta_pct must agree with the
delta measurements, and the historical harness exemption requires a successful replay.

With --advisory the check is the routine one between milestones (same rule):
freshness-only drift -- a cited record whose pinned repository input has
changed while the record itself stays intact -- is reported as a warning (a
::warning:: annotation under GITHUB_ACTIONS) and the exit stays 0.  Only Drift
problems are advisory.  A missing record or artifact, an unreadable input, a
changed run artifact, inconsistent pins, a malformed digest, an absent mandatory
pin, a pin outside the contract and a malformed citation still exit 1 or 2.  Mutually
exclusive with --require, which a milestone signoff uses because it blocks on
drift.

On drift: between milestones keep the record and its producer, add the drifted
input to the repo's one open freshness tracker, and re-mint at the next release
or tape-out gate (dispatch ci.yml on the candidate). To mint now, mint a NEW
verification record (never edit hashes of an old one) and update the manifest
citation, or remove the citation with a stated reason and re-render the tier
report (signoff/README.md, "Rendering the report").

7.digital pin categories (unknown keys are rejected):
  repository file      "<repo-relative path>"          re-hashed
  decompressed         "<path> (decompressed)"         gunzip(<path>.gz) re-hashed
  record-local         baseline SDF + oracle trace     re-hashed from the run dir
  retained request     public copy of archived request  re-hashed at its pinned path
  derived, not kept    other "derived SDF: ..." pins   present + well-formed only
  external (PDK)       "$PDK_LIBS_REF/..."             present + well-formed only

7.analog pins: required repository files (PEX_REQUIRED_FILES: layout,
schematic, harness, body template, alias map) must be present, and all non-"_"
pins (including run-local netlists) are re-hashed through the same categories;
"_"-prefixed keys are run metadata, not pins; PEX_PIN_EXEMPTIONS narrowly
exempts the reviewed historical (report path, harness pin, recorded digest) entry
whose freshness is gated by its replay test instead.
"""
import argparse
import gzip
import json
import math
import os
import re
import subprocess
import sys
import zlib
from functools import partial
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_artifact_manifests import MANIFEST_DIR, validate_manifest  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "layout" / "bin"))
from _hashing import sha256_bytes  # noqa: E402

DEFAULT_ITEM = "7.digital"
PEX_LAYOUT = "layout/sampler_core/sampler_core.gds"
PEX_SCHEMATIC = "design/sampler_core.spice"
PEX_REQUIRED_FILES = [
    PEX_LAYOUT,
    PEX_SCHEMATIC,
    "sim/pex-sampler-core/harness/pex-measure.py",
    "sim/pex-sampler-core/testbench/tb_sampler_core_body.spice",
    "sim/pex-sampler-core/net-aliases.json",
]
DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
# The one 7.analog pin exempt from re-hashing, qualified by (report path, pin,
# recorded_digest): the PEX measurement harness moved on after run
# 20261121-001303-7330672 was recorded (6ffbf4be made the recorded sums
# reproducible on Python 3.11/3.12) and the run dir is append-only, so the pin
# cannot be re-minted.  The replay test named as the reason re-validates that
# specific run through the current harness; any later PEX run, any different
# recorded digest, and every other drifted pin still fail, and widening this
# map is an explicit, reviewed edit.
PEX_REPLAY_SCRIPT = "sim/tests/test_pex_sampler_core.py"
PEX_REPLAY_METHOD = "test_recorded_legs_match_every_delta"
PEX_PIN_EXEMPTIONS = {
    (
        "sim/pex-sampler-core/runs/20261121-001303-7330672/pex-report.json",
        "sim/pex-sampler-core/harness/pex-measure.py",
        "sha256:ee46948b819ac1a7e50395d02bdf4523677dd5ae4c150fd11d0ac33748e119ca",
    ): f"{PEX_REPLAY_SCRIPT}::{PEX_REPLAY_METHOD}",
}

# Mandatory repository-file pins: the inputs fv-sdf-cosim.py hashes (routed
# netlist, compressed SDF, STA report, P&R request, cocotb testbench, the
# timing harness itself, the RTL-cosim oracle).  digital/model/*.py is
# mandatory per file as it exists today, except STUDY_ONLY_MODELS.
ROUTED_NETLIST = "layout/trng_digital/trng_digital.routed.v"
COCOTB_TESTBENCH = "digital/tb/cocotb/test_trng_digital_fv.py"
FV_RUNNER = "sim/digital-functional-verification/harness/fv-cosim.py"
# New runs store their actual sanitized request in the private archive. Its
# measured hash binds it to these already-public bytes for broker-free signoff.
DECLARED_REQUEST = ("sim/digital-sdf-timed-verification/runs/"
                    "20261009-172301-8cbd26a/timed-declared.request.json")
REQUIRED_FILES = [
    FV_RUNNER,
    ROUTED_NETLIST,
    "layout/trng_digital/trng_digital.sdf.gz",
    "layout/trng_digital/sta.json",
    "digital/flow/place-and-route/pnr-trng-digital-50khz.json",
    COCOTB_TESTBENCH,
    "sim/digital-rtl-equivalence/harness/rtl-cosim.py",
    "sim/digital-sdf-timed-verification/harness/fv-sdf-cosim.py",
]
MODEL_DIR = "digital/model"
# Deliberate, named exclusions from the MODEL_DIR pin rule (DR-0015): additive
# study models that are not part of the signed-off digital section (nothing in
# digital_top / the routed netlist imports them) and so cannot appear in an
# append-only signoff record.  Every other digital/model/*.py stays mandatory;
# a new model file is still a failure until it is pinned or listed here by an
# explicit, reviewed edit.
STUDY_ONLY_MODELS = frozenset({"lagcount.py"})
REQUIRED_DECOMPRESSED = ["layout/trng_digital/trng_digital.sdf (decompressed)"]
# pin key -> run-dir file holding its bytes
BASELINE_SDF = "trng_digital.baseline.sdf"
RECORD_LOCAL_SDF = {"derived SDF: baseline (uncompressed)": BASELINE_SDF + ".gz"}
ORACLE_KEY = "model-observations.txt (oracle trace)"
ORACLE_FILE = "timed-declared.model-observations.txt"
REQUIRED_DERIVED = [f"derived SDF: {n} (uncompressed)"
                    for n in ("baseline", "mistargeted", "delay-shift", "delay-fail")]
REQUIRED_EXTERNAL = ["$PDK_LIBS_REF/sky130_fd_sc_hd/verilog/primitives.v",
                     "$PDK_LIBS_REF/sky130_fd_sc_hd/verilog/sky130_fd_sc_hd.v"]


class Usage(Exception):
    pass


class Drift(str):
    """A freshness-only problem: a cited record's own pin no longer matches the
    bytes of a repository input in the working tree, while the record itself is
    intact and self-consistent (2AMLogic/2am#9146).  A str, so every caller
    that prints, joins or searches problems is unchanged; --advisory selects
    exactly this class to warn on.  Every other problem class -- a missing
    record or artifact, an unreadable input, a malformed digest, an absent
    mandatory pin, a pin outside the contract -- is invalid evidence, never
    drift, and still fails the routine check."""


sha = partial(sha256_bytes, prefix=True)  # recorded as "sha256:<hex>"


def load_json(path):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError) as e:
        raise Usage(f"cannot read {path}: {e}")


def locate(root, manifest_path, item):
    """Citation and paths (report, run dir, hashes, record) for the cited item, or
    None when the manifest carries no citation for it (the documented recovery
    path: citation removed, nothing active to revalidate)."""
    manifest = load_json(manifest_path)
    if not isinstance(manifest, dict):
        raise Usage(f"{manifest_path}: manifest is not an object")
    evidence = manifest.get("evidence", {})
    if not isinstance(evidence, dict):
        raise Usage(f"{manifest_path}: evidence is not an object")
    if item not in evidence:
        return None
    ev = evidence[item]
    cite = ev.get("file") if isinstance(ev, dict) else ev
    if isinstance(cite, list):
        cite = cite[0] if len(cite) == 1 else None
    if not isinstance(cite, str):
        raise Usage(f"{manifest_path}: evidence[{item!r}] is not a single cited file")
    report = root / cite
    run_dir = report.parent
    parts = Path(cite).parts
    if len(parts) < 5 or parts[0] != "sim" or parts[2] != "runs" or ".." in parts:
        raise Usage(f"{item} citation {cite} is not under sim/<slug>/runs/<record-id>/")
    record = root / "sim" / parts[1] / "records" / f"{parts[3]}.json"
    return ev, report, run_dir, run_dir / "input-hashes.json", record


def check_pex_layout(citation, report, tag):
    try:
        layout = report["layout"]
        if layout["scope"] != "repo" or layout["path"] != PEX_LAYOUT:
            return [f"{tag}: expected repository layout {PEX_LAYOUT}"]
        pin = report["provenance"]["input"]
        role, digest = pin["role"], pin["content_hash"]
    except (KeyError, TypeError) as exc:
        raise Usage(f"{tag}: invalid PEX layout or input provenance: {exc}") from exc
    if role != "layout" or not isinstance(digest, str) or not DIGEST.fullmatch(digest):
        return [f"{tag}: missing or malformed PEX layout input digest"]
    if not isinstance(citation, dict) or citation.get("content_hash") != digest:
        return [f"{tag}: manifest pin differs from PEX input digest {digest}"]
    return []


def _is_finite_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _valid_pex_value(value, status):
    if value is None:
        return status in ("error", "absent")
    return _is_finite_number(value)


def _expected_delta_pct(reference_value, measured_value):
    """Match klayout_tools.pex._delta_pct: 3-decimal rounding, null on zero or missing reference."""
    if reference_value is None or measured_value is None or reference_value == 0:
        return None
    return round(100.0 * (measured_value - reference_value) / abs(reference_value), 3)


def _delta_pct_matches(reported, expected):
    if expected is None:
        return reported is None
    return _is_finite_number(reported) and reported == expected


def check_pex_results(report, tag):
    """Recount the native PEX summary from the measured schematic and extracted legs."""
    rows = report.get("delta")
    if not isinstance(rows, list) or not rows:
        return [f"{tag}: expected nonempty PEX delta rows"]
    counts = {"pass": 0, "fail": 0, "error": 0}
    schematic_failed = 0
    corners = set()
    leg_statuses = ("pass", "fail", "error", "absent")
    device_only_fields = ("device_only_value", "representation_delta_pct",
                          "parasitic_delta_pct", "device_only_status")
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            return [f"{tag}: invalid PEX delta row {index}"]
        schematic, extracted = row.get("schematic_status"), row.get("extracted_status")
        if schematic not in leg_statuses or extracted not in leg_statuses:
            return [f"{tag}: invalid measurement status in PEX delta row {index}"]
        # KLT grades the extracted side. A missing comparison is an error;
        # an optional measurement absent on both sides is a pass.
        if "error" in (schematic, extracted) or (schematic == "absent") != (extracted == "absent"):
            status = "error"
        else:
            status = "fail" if extracted == "fail" else "pass"
        if row.get("status") != status:
            return [f"{tag}: PEX delta row {index} disagrees with its measurement statuses"]
        schematic_value, extracted_value = row.get("schematic_value"), row.get("extracted_value")
        if not _valid_pex_value(schematic_value, schematic) or not _valid_pex_value(extracted_value, extracted):
            return [f"{tag}: invalid measurement value in PEX delta row {index}"]
        expected_pct = _expected_delta_pct(schematic_value, extracted_value)
        if "delta_pct" not in row or not _delta_pct_matches(row["delta_pct"], expected_pct):
            return [f"{tag}: PEX delta row {index} delta_pct disagrees with measured values "
                    f"(expected {expected_pct!r}, got {row.get('delta_pct')!r})"]
        if any(field in row for field in device_only_fields):
            device_only_status = row.get("device_only_status")
            if device_only_status not in leg_statuses:
                return [f"{tag}: invalid device_only_status in PEX delta row {index}"]
            device_only_value = row.get("device_only_value")
            if not _valid_pex_value(device_only_value, device_only_status):
                return [f"{tag}: invalid device_only_value in PEX delta row {index}"]
            for field, ref, meas in (
                ("representation_delta_pct", schematic_value, device_only_value),
                ("parasitic_delta_pct", device_only_value, extracted_value),
            ):
                expected_part = _expected_delta_pct(ref, meas)
                if field not in row or not _delta_pct_matches(row[field], expected_part):
                    return [f"{tag}: PEX delta row {index} {field} disagrees with measured values "
                            f"(expected {expected_part!r}, got {row.get(field)!r})"]
        corner = row.get("corner_id")
        if not isinstance(corner, str) or not corner:
            return [f"{tag}: missing corner in PEX delta row {index}"]
        corners.add(corner)
        counts[status] += 1
        schematic_failed += schematic == "fail"

    totals = {"passed": counts["pass"], "failed": counts["fail"], "errored": counts["error"],
              "schematic_failed": schematic_failed, "corner_count": len(corners)}
    for key, expected in totals.items():
        if type(report.get(key)) is not int or report[key] != expected:
            return [f"{tag}: PEX {key} disagrees with delta rows (expected {expected})"]
    coverage = report.get("coverage", {})
    if not isinstance(coverage, dict):
        return [f"{tag}: invalid PEX delta coverage"]
    if "coverage" in report:
        for key, expected in (("delta_rows", len(rows)), ("corners_compared", len(corners))):
            if type(coverage.get(key)) is not int or coverage[key] != expected:
                return [f"{tag}: PEX coverage.{key} disagrees with delta rows (expected {expected})"]
    if counts["error"]:
        verdict = "error"
    elif counts["fail"]:
        verdict = "fail"
    else:
        verdict = "pass_partial" if coverage.get("skipped") else "pass"
    if report.get("status") != verdict:
        return [f"{tag}: PEX status disagrees with delta rows (expected {verdict})"]
    return []


def _report_field(report, dotted):
    node = report
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


# (path field, digest field) of each repo-local netlist the PEX producer hashed
# for the simulation: the schematic, the extracted netlist and the flattened
# schematic the legs were measured on.
PEX_NETLIST_BINDINGS = (
    ("reference_netlist.path", "reference_netlist_sha256"),
    ("netlist.path", "extraction.netlist_sha256"),
    ("schematic_flatten.netlist.path", "schematic_flatten.netlist_sha256"),
)


def check_pex_inventory(pins, report, tag):
    """Require the inventory to agree with the producer before using it to check files."""
    problems = []
    if pins.get(PEX_LAYOUT) != _report_field(report, "provenance.input.content_hash"):
        problems.append(f"{tag}: inventory pin for {PEX_LAYOUT} differs from PEX input digest")
    for path_field, digest_field in PEX_NETLIST_BINDINGS:
        rel, recorded = _report_field(report, path_field), _report_field(report, digest_field)
        if (not isinstance(rel, str) or not rel or rel.startswith("$") or "(" in rel
                or ".." in Path(rel).parts or Path(rel).is_absolute()):
            problems.append(f"{tag}: missing or unsafe {path_field} in PEX report")
            continue
        scope = _report_field(report, path_field.rsplit(".", 1)[0] + ".scope")
        if scope != "repo":
            problems.append(f"{tag}: {path_field} is not a repository-scoped netlist")
            continue
        if not isinstance(recorded, str):
            problems.append(f"{tag}: missing {digest_field} in PEX report")
            continue
        # extraction.netlist_sha256 is recorded bare; the others carry "sha256:".
        recorded = recorded if recorded.startswith("sha256:") else f"sha256:{recorded}"
        if not DIGEST.fullmatch(recorded):
            problems.append(f"{tag}: malformed {digest_field} in PEX report")
            continue
        if pins.get(rel) != recorded:
            problems.append(f"{tag}: inventory pin for {rel} disagrees with {digest_field} "
                            f"in PEX report (expected {recorded})")
    if _report_field(report, "reference_netlist.path") != PEX_SCHEMATIC:
        problems.append(f"{tag}: expected reference_netlist.path {PEX_SCHEMATIC}")
    return problems


def check_pex_measurement_sides(report, tag):
    problems = []
    for side, source in (("schematic", "schematic_flatten.netlist"), ("extracted", "netlist")):
        measured = f"measurement.sides.{side}.netlist"
        expected_path = _report_field(report, f"{source}.path")
        if (_report_field(report, f"{measured}.scope") != "repo"
                or _report_field(report, f"{measured}.path") != expected_path):
            problems.append(f"{tag}: {measured} must match {source} (repo path {expected_path!r})")
    return problems


def check_sdf_archive(root, run, record):
    """Verify the public manifest for the archive holding this run's request."""
    manifest = Path(MANIFEST_DIR) / f"{run.parts[1]}-{run.name}.manifest.json"
    tag = f"{DEFAULT_ITEM} {manifest}"
    if record["artifact_manifest"] != manifest.as_posix():
        return [f"{tag}: expected this manifest in the cited record"]
    try:
        contents = (root / manifest).read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        return [f"{tag}: cannot read manifest: {exc}"]
    problems, entries = validate_manifest(contents)
    if problems:
        return [f"{tag}: {problem}" for problem in problems]
    archive = (run / "private-evidence.tar.gz").as_posix()
    if archive not in record["artifacts"]:
        return [f"{tag}: record does not list {archive}"]
    if (len(entries) != 1 or entries[0].get("name") != archive
            or entries[0]["kind"] != "evidence" or entries[0]["size"] == 0):
        return [f"{tag}: expected one nonempty evidence entry named {archive}"]
    return []


def check_sdf_report(root, report_path, record, citation=None):
    """Match the native report to the declared run, its pinned baseline SDF and its results."""
    tag = f"{DEFAULT_ITEM} {report_path.name}"
    if isinstance(citation, dict) and "content_hash" in citation:
        return [f"{tag}: manifest content_hash pin is unverifiable "
                f"(the {DEFAULT_ITEM} envelope carries no input digest; cite unpinned)"]
    try:
        report = load_json(report_path)
    except Usage as exc:
        return [f"{tag}: {exc}"]
    if not isinstance(report, dict):
        return [f"{tag}: expected a functional-verification report"]
    tests = report.get("tests")
    if not isinstance(tests, list) or not tests:
        return [f"{tag}: expected functional-verification test results"]
    environment = report.get("environment")
    sdf = environment.get("sdf") if isinstance(environment, dict) else None
    if not isinstance(sdf, dict) or sdf.get("annotated") is not True:
        return [f"{tag}: missing SDF annotation"]
    timed_runs = record.get("timed_runs")
    baseline = timed_runs.get("timed-declared") if isinstance(timed_runs, dict) else None
    artifacts = record.get("artifacts")
    baseline_xml = "<work>/timed-declared/.klt/functional-verification/results_icarus.xml"
    if (report_path.name != "timed-declared.report.json" or not isinstance(artifacts, list)
            or report_path.relative_to(root).as_posix() not in artifacts
            or environment.get("results_xml") != baseline_xml):
        return [f"{tag}: expected the recorded timed-declared baseline report"]
    request_path = report_path.with_name("timed-declared.request.json")
    if "artifact_manifest" in record:
        problems = check_sdf_archive(root, report_path.parent.relative_to(root), record)
        if problems:
            return problems
        request_path = root / DECLARED_REQUEST
    elif request_path.relative_to(root).as_posix() not in artifacts:
        return [f"{tag}: record does not list {request_path.name}"]
    try:
        request = load_json(request_path)
    except Usage as exc:
        return [f"{tag}: {exc}"]
    for field, request_field, expected in (
        ("hdl_toplevel", "hdl_toplevel", "trng_digital"),
        ("testbench", "testbench.module", Path(COCOTB_TESTBENCH).stem),
    ):
        if _report_field(request, request_field) != expected:
            return [f"{tag}: expected {request_field} {expected!r} in {request_path.name}"]
        if report.get(field) != expected:
            return [f"{tag}: {field} differs from the baseline request (expected {expected!r})"]
    # The producer sanitizes local source paths to ./<repo path> and records
    # PDK sources under $PDK_LIBS_REF. Compare the selected files to the same
    # paths the input inventory requires, including the cocotb search path.
    sources = request.get("sources")
    if (not isinstance(sources, list) or not all(isinstance(s, str) for s in sources)
            or [Path(s).as_posix() for s in sources] != [*REQUIRED_EXTERNAL, ROUTED_NETLIST]):
        return [f"{tag}: {request_path.name} sources must be the pinned cell models and routed netlist"]
    search_path = _report_field(request, "testbench.search_path")
    if not isinstance(search_path, str) or Path(search_path) != Path(COCOTB_TESTBENCH).parent:
        return [f"{tag}: {request_path.name} must load the pinned testbench {COCOTB_TESTBENCH}"]
    expected_sdf = {"file": f"<work>/sdf/{BASELINE_SDF}", "corner": "typ", "entries": "all"}
    requested_sdf = _report_field(request, "options.sdf")
    # klt defaults an omitted corner to typ and an omitted entry selection to all.
    if (not isinstance(requested_sdf, dict)
            or {"corner": "typ", "entries": "all", **requested_sdf} != expected_sdf):
        return [f"{tag}: {request_path.name} must request the baseline SDF at typ with all entries"]
    if (any(sdf.get(k) != v for k, v in expected_sdf.items())
            or not isinstance(baseline, dict) or sdf != baseline.get("sdf")):
        return [f"{tag}: SDF annotation differs from the recorded baseline SDF"]
    counts = {"passed": 0, "failed": 0, "skipped": 0}
    for test in tests:
        status = test.get("status") if isinstance(test, dict) else None
        if not isinstance(status, str) or status not in counts:
            return [f"{tag}: invalid functional-verification test result"]
        counts[status] += 1
    totals = {f"{status}_count": count for status, count in counts.items()}
    totals["test_count"] = len(tests)
    if any(type(report.get(key)) is not int or report[key] != n for key, n in totals.items()):
        return [f"{tag}: functional-verification counts disagree with test results"]
    if report.get("status") != ("fail" if counts["failed"] else "pass"):
        return [f"{tag}: functional-verification status disagrees with test results"]
    if (baseline.get("status") != report["status"]
            or type(baseline.get("test_count")) is not int
            or baseline.get("test_count") != len(tests)
            or any(type(baseline.get(key)) is not int or baseline.get(key) != n for key, n in counts.items())):
        return [f"{tag}: test results disagree with the recorded timed-declared baseline"]
    return []


def check(root, manifest_path, item=DEFAULT_ITEM, required=False):
    """Return (problems, notes). Strict mode requires a citation, validates
    the digital report, and runs the replay for an exempt analog harness."""
    root = Path(root)
    problems, notes = [], []
    located = locate(root, manifest_path, item)
    if located is None:
        if required:
            problems.append(f"{item}: no active evidence cited; this row is required for a "
                            "milestone signoff -- restore the citation or mint and cite a "
                            "fresh record")
            notes.append(f"required row {item}: no citation")
        else:
            notes.append(f"no active evidence cited for {item}; nothing to revalidate")
        return problems, notes
    citation, report, run_dir, hashes_path, record_path = located
    rid = run_dir.name
    tag = f"record {rid}"
    if item == "7.analog":
        pex = load_json(report)
        report_tag = f"{item} {report.relative_to(root)}"
        problems = check_pex_layout(citation, pex, report_tag)
        if required:
            problems += check_pex_results(pex, report_tag)
            problems += check_pex_measurement_sides(pex, report_tag)
        if not hashes_path.is_file():
            raise Usage(f"{tag}: {hashes_path.relative_to(root)} is missing")
        hashes = load_json(hashes_path)
        if not isinstance(hashes, dict):
            raise Usage(f"{tag}: input-hashes.json is not an object")
        for key in sorted(k for k in hashes if k.startswith("_")):
            notes.append(f"metadata, not a pin: {key}")
        pins = {k: v for k, v in hashes.items() if not k.startswith("_")}
        for key in PEX_REQUIRED_FILES:
            if key not in pins:
                problems.append(f"{tag}: mandatory pin missing: {key}")
        inconsistent = check_pex_inventory(pins, pex, report_tag)
        if inconsistent:
            return problems + inconsistent, notes
        report_path = report.relative_to(root).as_posix()
        exemptions = {
            (pin, expected): reason
            for (exempt_report, pin, expected), reason in PEX_PIN_EXEMPTIONS.items()
            if exempt_report == report_path
        }
        _check_pins(problems, notes, tag, pins, root, run_dir, exemptions)
        if required and not problems and any(pins.get(pin) == digest for pin, digest in exemptions):
            replay = subprocess.run(
                [sys.executable, "-I", PEX_REPLAY_SCRIPT, f"SamplerCorePEX.{PEX_REPLAY_METHOD}"],
                cwd=root, capture_output=True, text=True)
            if replay.returncode:
                problems.append(f"{item}: historical PEX measurement replay failed: {replay.stderr.strip()}")
        return problems, notes
    for p in (report, hashes_path):
        if not p.is_file():
            raise Usage(f"{tag}: {p.relative_to(root)} is missing")
    hashes = load_json(hashes_path)
    if not isinstance(hashes, dict):
        raise Usage(f"{tag}: input-hashes.json is not an object")

    # citation <-> record association
    if not record_path.is_file():
        problems.append(f"{tag}: no matching record {record_path.relative_to(root)}")
    else:
        rec = load_json(record_path)
        if not isinstance(rec, dict):
            raise Usage(f"{item} {tag}: record is not an object")
        if required and item == DEFAULT_ITEM:
            problems += check_sdf_report(root, report, rec, citation=citation)
        if rec.get("record_id") != rid:
            problems.append(f"{tag}: {record_path.relative_to(root)} has record_id "
                            f"{rec.get('record_id')!r}")
        recorded_pins = rec.get("input_hashes")
        if recorded_pins != hashes:
            problems.append(f"{tag}: record input_hashes differ from the run's input-hashes.json")
        if item == DEFAULT_ITEM and "artifact_manifest" in rec:
            if (not isinstance(recorded_pins, dict) or DECLARED_REQUEST not in recorded_pins
                    or DECLARED_REQUEST not in hashes):
                problems.append(f"{item} {tag}: mandatory pin missing: {DECLARED_REQUEST}")

    # declared contract: required pins present
    required = list(REQUIRED_FILES + REQUIRED_DECOMPRESSED + [ORACLE_KEY]
                    + REQUIRED_DERIVED + REQUIRED_EXTERNAL)
    required += sorted(p.relative_to(root).as_posix() for p in (root / MODEL_DIR).glob("*.py")
                       if p.name not in STUDY_ONLY_MODELS)
    for key in required:
        if key not in hashes:
            problems.append(f"{tag}: mandatory pin missing: {key}")

    _check_pins(problems, notes, tag, hashes, root, run_dir)
    return problems, notes


def _check_pins(problems, notes, tag, hashes, root, run_dir, exemptions=None):
    """Shared per-pin loop for 7.digital and 7.analog: compare every pin in
    hashes with the working tree per its category.  exemptions maps (pin key,
    recorded digest) to a stated reason (its substitute gate); exempt pins are
    printed as notes instead of being re-hashed."""
    compare = partial(_cmp, problems, tag, root, run_dir)
    for key, digest in hashes.items():
        if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
            problems.append(f"{tag}: malformed digest for {key}: {digest!r}")
            continue
        if exemptions and (key, digest) in exemptions:
            notes.append(f"{key}: pin not re-hashed; substitute gate {exemptions[(key, digest)]}")
        elif key.startswith("$"):
            notes.append(f"external, not revalidated (no PDK here): {key}")
        elif key in RECORD_LOCAL_SDF:
            compare(key, digest, run_dir / RECORD_LOCAL_SDF[key], gz=True)
        elif key == ORACLE_KEY:
            compare(key, digest, run_dir / ORACLE_FILE)
        elif key.startswith("derived SDF: ") and key.endswith(" (uncompressed)"):
            notes.append(f"derived artifact bytes not retained, not revalidated: {key}")
        elif (key.endswith(" (decompressed)") and not Path(key).is_absolute()
              and ".." not in Path(key).parts):
            archive = key.removesuffix(" (decompressed)") + ".gz"
            compare(key, digest, root / archive, gz=True, archive_digest=hashes.get(archive))
        elif "(" not in key and not key.startswith("/") and ".." not in Path(key).parts:
            compare(key, digest, root / key)
        else:
            problems.append(f"{tag}: pin {key!r} is outside the declared input contract")


def is_retained_artifact(rel, run):
    """Archived digital runs pin a public request in an earlier run directory."""
    return rel.is_relative_to(run) or rel == Path(DECLARED_REQUEST)


def _cmp(problems, tag, root, run_dir, key, digest, path, gz=False, archive_digest=None):
    rel = path.relative_to(root)
    try:
        data = path.read_bytes()
        actual = sha(gzip.decompress(data) if gz else data)
    except (OSError, EOFError, zlib.error) as e:
        problems.append(f"{tag}: {key}: cannot read {rel}: {e}")
        return
    if actual == digest:
        return
    detail = f"{key}: recorded {digest[:19]}…, now {actual[:19]}… ({rel})"
    if is_retained_artifact(rel, run_dir.relative_to(root)):
        problems.append(f"{tag}: retained artifact mismatch: {detail}")
    elif archive_digest is not None and sha(data) == archive_digest:
        problems.append(f"{tag}: inconsistent decompressed pin for the recorded archive: {detail}")
    else:
        problems.append(Drift(f"{tag}: DRIFT {detail}"))


def _annotation(message):
    """Escape a workflow-command message body (GitHub Actions reserves %, CR, LF)."""
    return message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def warn(message):
    """Report one advisory drift: a plain line, plus a workflow annotation in CI."""
    print(f"warning: {message}")
    if os.environ.get("GITHUB_ACTIONS"):
        print(f"::warning::{_annotation(message)}")


ADVISORY_GUIDANCE = (
    "Freshness drift is advisory between milestones (2AMLogic/2am#9146): keep this record "
    "and its producer, add the drifted input to this repo's one open freshness tracker, and "
    "re-mint at the next release or tape-out gate (dispatch ci.yml on the candidate), where "
    "the strict check blocks on it.")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    default_root = Path(__file__).resolve().parents[2]
    ap.add_argument("--repo-root", type=Path, default=default_root)
    ap.add_argument("--manifest", type=Path)
    ap.add_argument("--item", default=DEFAULT_ITEM)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--require", action="store_true",
                      help="the item is a required row: a missing citation fails (milestone "
                           "signoff) instead of passing as nothing to revalidate")
    mode.add_argument("--advisory", action="store_true",
                      help="the routine check between milestones: freshness-only drift is a "
                           "warning and exit 0; invalid evidence still fails")
    a = ap.parse_args(argv)
    manifest = a.manifest or a.repo_root / "signoff" / "block-manifest.json"
    try:
        problems, notes = check(a.repo_root, manifest, a.item, required=a.require)
    except Usage as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    for n in notes:
        print(f"note: {n}")
    drift = [p for p in problems if isinstance(p, Drift)]
    if a.advisory:
        for p in drift:
            warn(p)
        if drift:
            print(ADVISORY_GUIDANCE)
        problems = [p for p in problems if not isinstance(p, Drift)]
    if problems:
        for p in problems:
            print(f"FAIL: {p}", file=sys.stderr)
        if any(n.startswith(f"required row {a.item}: no citation") for n in notes):
            print(f"A required row has no cited evidence: restore the citation or mint and "
                  "cite a fresh record before the milestone handoff.", file=sys.stderr)
        else:
            print("The cited simulation record no longer describes the current inputs: mint a new "
                  "verification record and update the manifest citation (or remove the citation "
                  "with a reason and re-render the tier report, signoff/README.md). Do not edit old hashes.",
                  file=sys.stderr)
        return 1
    if any(n.startswith("no active evidence") for n in notes):
        return 0
    if drift:
        print(f"ok (advisory): {a.item} cited record is stale against this tree -- "
              f"{len(drift)} drifted input(s) warned above; exit 0 between milestones, and the "
              "milestone gate (--require) blocks on each")
        return 0
    if a.item == "7.analog":
        print(f"ok: {a.item} PEX layout digest and cited record's pins match the working tree")
    else:
        print(f"ok: {a.item} cited record's pins match the working tree")
    return 0


if __name__ == "__main__":
    sys.exit(main())
