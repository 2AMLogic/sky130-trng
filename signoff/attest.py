#!/usr/bin/env python3
"""Artifact-anchored `generic` envelopes for T1 items 1 (digital), 2, 9 and 10 (issue #320).

Item 1 analog is NOT built here: `klt signoff --attest 1` mints it where xschem
exists (issue #360; .github/workflows/pdk-nightly.yml, netlist-check).

The rows built here use opt-in `generic` envelopes. klayout-tools 0.8.0 (the CI
pin since issue #363) also accepts `synthesize` for item 1. Each envelope this
script builds (a) declares `"t1_item": <id>`, (b) names the audited artifact in
`provenance.input.path` + `provenance.input.content_hash`, and (c) is cited by a
manifest entry pinning the same hash.  The artifact each envelope pins is the
inventory `signoff/attest/<key>.inventory.json`, a list of repo files and their
sha256 digests. Item 9 uses the generated inventory in the render directory.
The other inventories are committed. This script

  * `--write`  re-resolves every committed inventory's selectors against the tree,
               runs the row's mechanical checks, and rewrites inventory + envelope
               + the row's pin in signoff/block-manifest.json.  Item 9 is derived
               data, never committed (issue #900): `--write 9` only verifies it;
  * `--check`  (default, read-only, CI) fails when a committed inventory no
               longer matches the tree (a file changed, appeared or vanished),
               when a check outcome differs from the committed envelope, or when
               an envelope no longer pins its inventory.  Item 9 is built from
               the tree being graded and must pass; the base manifest must
               declare its producer rather than pin it, and no generated output
               (the two item-9 JSONs, the full tier report) may sit in the tree;
  * `--render DIR` builds item 9 from source and writes its inventory, envelope
               and a full effective manifest in a fresh scratch directory;
  * `--check-report REPORT` fails unless REPORT, a `klt signoff --manifest`
               render of that effective manifest, grades item 9 `met` on both
               partitions from this tree's inventory.

Stdlib only; no simulator, no PDK, no xschem.  The checks are PRESENCE and
CONSISTENCY checks over committed files (see signoff/README.md "Items 1, 2, 9,
10 attestation" for what they do NOT establish).  A row whose check cannot be
made honestly is emitted with `status: "fail"` and the reason in `failures`,
so the grader renders it unmet instead of going green.

    attest.py [--repo-root DIR] {--render DIR | --check-report REPORT | [--write | --check] [KEY ...]}

Exit 0: consistent (check) / written (write).  Exit 1: drift.  Exit 2: usage.
"""
import argparse
import fnmatch
import json
import os
import re
import sys
import tempfile
from functools import partial
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "layout" / "bin"))
from _hashing import sha256_file as _sha256_file, sha256_text as _sha256_text  # noqa: E402

SCHEMA_VERSION = 1
ATTEST_DIR = "signoff/attest"
ITEM9_INVENTORY = f"{ATTEST_DIR}/9.inventory.json"
ITEM9_ENVELOPE = f"{ATTEST_DIR}/9.json"
# Item 9 is derived data, never committed (issue #900): its digest moves with every
# inventoried `sim/` edit, so concurrent PRs conflicted on it.  The base manifest
# declares the producer instead of pinning evidence, and each grader renders it.
GENERATED = "9"
PRODUCER = "signoff/attest.py"
GENERATED_DECLARATION = {GENERATED: {"producer": PRODUCER}}
GENERATED_FILES = (ITEM9_INVENTORY, ITEM9_ENVELOPE, "signoff/t1-report.json")
SKIP_DIRS = {"__pycache__", ".git"}
SKIP_SUFFIXES = (".pyc",)

# key -> (t1 item, partition or None, one-line claim)
ROWS = {
    "1.digital": (1, "digital", "committed RTL plus the synthesized netlist derived from it"),
    "2.analog": (2, "analog", "committed GDS with documented provenance"),
    "2.digital": (2, "digital", "committed routed GDS from a committed P&R flow"),
    "9": (9, None, "testbenches committed, cold-start index, pinned PDK revision"),
    "10": (10, None, "README, license, CI keeping harness and evidence formats valid"),
}
TRACKED_ROWS = tuple(key for key in ROWS if key != GENERATED)

# The production two-word digital macro (issue #702): the committed directory
# the digital partition's P&R row inventories, and the macro_dir its record names.
DIGITAL_MACRO = "layout/trng_digital_depth2"

# Selectors: repo-relative file or fnmatch glob on the posix relpath; a leading
# "!" removes matches (unit tests are not testbenches).
SELECTORS = {
    "1.digital": [
        "digital/rtl/trng_digital.v",
        "digital/flow/unconstrained/synthesize-trng-digital.json",
        "digital/flow/constrained-50khz/synthesize-trng-digital-50khz.json",
        "sim/digital-synthesis/runs/20260910-001436-a4c3194/unconstrained-synthesize-output.json",
        "sim/digital-synthesis/runs/20260910-001436-a4c3194/50khz-constrained-synthesize-output.json",
        "sim/digital-synthesis/runs/20260910-001436-a4c3194/unconstrained-trng_digital_synth.v",
        "sim/digital-synthesis/runs/20260910-001436-a4c3194/50khz-constrained-trng_digital_synth.v",
        "digital/flow/place-and-route/tool-pins.json",
    ],
    "2.analog": [
        "layout/sampler_core/sampler_core.gds",
        "layout/sampler_core/README.md",
        "layout/sampler_core/cell.json",
        "layout/sampler_core/compose.request.json",
        "layout/sampler_core/compose.response.json",
        "layout/bin/compose-cell.py",
        "layout/bin/compose_cell_lib.py",
        "layout/bin/_klt_common.py",
    ],
    "2.digital": [
        f"{DIGITAL_MACRO}/trng_digital.gds",
        f"{DIGITAL_MACRO}/trng_digital.def",
        f"{DIGITAL_MACRO}/trng_digital.routed.v",
        "digital/flow/place-and-route/depth2/pnr-trng-digital-depth2.json",
        "digital/flow/place-and-route/depth2/tool-pins.json",
        "sim/digital-pnr/harness/pnr-and-verify.py",
        "sim/bin/digital_targets.py",
        "layout/bin/_hashing.py",
        "layout/bin/_klt_common.py",
        "sim/digital-pnr/records/*.json",
    ],
    "9": [
        "sim/*/testbench/*",
        "sim/*/harness/*",
        "sim/*/analysis/*",
        "sim/*/bin/*",
        "sim/*/requests/*",
        "sim/*/*.py",
        "!sim/tests/*",
        "digital/tb/*",
        "digital/tb/cocotb/*",
        "REPRODUCE.md",
        "design/pdk.json",
        "design/_pdk_search.py",
        "design/_test_check.py",
        "sim/pdk.json",
        "layout/pdk.json",
        "layout/bin/_hashing.py",
        "layout/bin/_klt_common.py",
        "layout/bin/_pex_rewrite.py",
    ],
    "10": ["README.md", "LICENSE", "REPRODUCE.md", ".github/workflows/*"],
}

sha256_file = partial(_sha256_file, prefix=True)  # recorded as "sha256:<hex>"
digest = partial(_sha256_text, prefix=True)      # recorded as "sha256:<hex>"


COMMIT_ID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")


def _raise_scan_error(exc):
    raise exc


def checkout_path(root, rel):
    """Use the resolved path for I/O while keeping the inventory name checkout-relative."""
    path = (root / rel).resolve()
    if not path.is_relative_to(root):
        raise ValueError(f"{rel} resolves outside the checkout")
    return path


def walk(root, selectors):
    include = [s for s in selectors if not s.startswith("!")]
    exclude_dirs = [s[1:-2] for s in selectors if s.startswith("!") and s.endswith("/*")]
    # fnmatch wildcards span slashes, so a directory below a glob's literal
    # prefix can still contain a match even when it is several levels deeper.
    glob_prefixes = tuple(
        selector[:wildcard.start()] for selector in include
        if (wildcard := re.search(r"[*?\[]", selector))
    )

    def needed(directory):
        if any(fnmatch.fnmatchcase(directory, pat) for pat in exclude_dirs):
            return False
        prefix = directory + "/"
        return prefix.startswith(glob_prefixes) or any(s.startswith(prefix) for s in include)

    # Propagate scan errors inside the selected trees to avoid incomplete inventories.
    for dirpath, dirnames, filenames in os.walk(root, onerror=_raise_scan_error):
        parent = Path(dirpath).relative_to(root)
        dirnames[:] = sorted(
            d for d in dirnames if d not in SKIP_DIRS and needed((parent / d).as_posix())
        )
        # os.walk skips directory symlinks, even when their targets are in the checkout.
        for dirname in dirnames:
            if (Path(dirpath) / dirname).is_symlink():
                rel = parent / dirname
                checkout_path(root, rel)
                raise ValueError(f"selected directory is a symlink: {rel}")
        for name in sorted(filenames):
            if name.endswith(SKIP_SUFFIXES):
                continue
            yield Path(dirpath, name).relative_to(root).as_posix()


def resolve(root, selectors):
    """Sorted repo-relative files matched by any selector; also the selectors
    that matched nothing (a vanished input is drift, not a silent shrink)."""
    files = sorted(walk(root, selectors))
    chosen, unmatched = set(), []
    for sel in (s for s in selectors if not s.startswith("!")):
        hit = [f for f in files if fnmatch.fnmatchcase(f, sel)]
        if not hit:
            unmatched.append(sel)
        chosen.update(hit)
    for sel in (s[1:] for s in selectors if s.startswith("!")):
        chosen -= {f for f in chosen if fnmatch.fnmatchcase(f, sel)}
    return sorted(chosen), unmatched


def load_json(root, rel):
    return json.loads(checkout_path(root, rel).read_text())


# ---------------------------------------------------------------- row checks
# Each returns a list of failure strings (empty = every check passed).

def check_1_digital(root, members):
    fails = []
    rtl = sha256_file(checkout_path(root, "digital/rtl/trng_digital.v"))
    run = "sim/digital-synthesis/runs/20260910-001436-a4c3194/"
    for out in ("unconstrained-synthesize-output.json", "50khz-constrained-synthesize-output.json"):
        got = load_json(root, run + out).get("provenance", {}).get("input", {}).get("content_hash")
        if got != rtl:
            fails.append(f"RTL sha256 {rtl} != input content_hash {got} pinned by {run}{out} (synthesis stale)")
    pins = load_json(root, "digital/flow/place-and-route/tool-pins.json")
    if pins.get("input_netlist_klt_content_hash") != rtl:
        fails.append("tool-pins.json input_netlist_klt_content_hash != current RTL sha256")
    netlist = sha256_file(checkout_path(root, run + "50khz-constrained-trng_digital_synth.v"))
    if pins.get("input_netlist_sha256") != netlist:
        fails.append("tool-pins.json input_netlist_sha256 != committed 50 kHz synthesized netlist sha256")
    return fails


def _manifest_pin(root, key):
    ev = load_json(root, "signoff/block-manifest.json")["evidence"].get(key)
    return ev.get("content_hash") if isinstance(ev, dict) else None


def check_2_analog(root, members):
    fails = []
    gds = sha256_file(checkout_path(root, "layout/sampler_core/sampler_core.gds"))
    if _manifest_pin(root, "3.analog") != gds:
        fails.append("GDS sha256 != the content_hash the manifest pins for 3.analog (DRC ran on a different GDS)")
    readme = checkout_path(root, "layout/sampler_core/README.md").read_text().lower()
    if "compose" not in readme:
        fails.append("layout/sampler_core/README.md documents no compose provenance")
    return fails


def check_2_digital(root, members):
    """The two-word macro's row (issue #702): the committed GDS is the one the
    newest digital-pnr record naming this macro directory hashed, that record
    was routed from the netlist the pins name and that netlist from the
    committed RTL, and the DRC citation pins the same GDS."""
    fails = []
    gds = sha256_file(checkout_path(root, f"{DIGITAL_MACRO}/trng_digital.gds"))
    if _manifest_pin(root, "3.digital") != gds:
        fails.append("GDS sha256 != the content_hash the manifest pins for 3.digital")
    pins = load_json(root, "digital/flow/place-and-route/depth2/tool-pins.json")
    rtl = sha256_file(checkout_path(root, "digital/rtl/trng_digital.v"))
    records = [m["path"] for m in members
               if m["path"].startswith("sim/digital-pnr/records/")
               and load_json(root, m["path"]).get("macro_dir") == DIGITAL_MACRO]
    if not records:
        return fails + [f"no digital-pnr record names {DIGITAL_MACRO} as its macro_dir"]
    record = load_json(root, records[-1])
    rec = record.get("input_hashes", {})
    geo = record.get("geometry_sha256", {})
    for name in ("trng_digital.gds", "trng_digital.routed.v"):
        if geo.get(name) != sha256_file(checkout_path(root, f"{DIGITAL_MACRO}/{name}")):
            fails.append(f"{records[-1]} geometry_sha256[{name!r}] != the committed {DIGITAL_MACRO}/{name}")
    if rec.get("rtl") != rtl:
        fails.append("P&R record input_hashes.rtl != current RTL sha256 (P&R stale vs RTL)")
    if rec.get("netlist") != pins.get("input_netlist_sha256"):
        fails.append("P&R record netlist hash != tool-pins.json input_netlist_sha256")
    return fails


def saved_sim_output(path):
    parts = path.parts
    return len(parts) >= 3 and parts[0] == "sim" and parts[2] in {"records", "runs", "corners"}


def check_9(root, members):
    fails = []
    covered = set()
    for member in members:
        path = Path(member["path"])
        if len(path.parts) < 3 or path.parts[0] != "sim" or saved_sim_output(path):
            continue
        if not saved_sim_output(checkout_path(root, path).relative_to(root)):
            covered.add(path.parts[1])
    for family in sorted(checkout_path(root, "sim").iterdir()):
        records = checkout_path(root, Path("sim") / family.name / "records")
        if records.is_dir() and family.name not in covered:
            fails.append(f"sim/{family.name} has records but no committed testbench/harness/analysis/script outside records/, runs/ and corners/")
    pins = {f: load_json(root, f).get("open_pdks_commit") for f in ("design/pdk.json", "sim/pdk.json", "layout/pdk.json")}
    if len(set(pins.values())) != 1 or None in pins.values():
        fails.append(f"open_pdks_commit disagrees across pdk.json files: {pins}")
    elif not (isinstance(pins["sim/pdk.json"], str) and COMMIT_ID.fullmatch(pins["sim/pdk.json"])):
        fails.append(f"open_pdks_commit is not a full commit identifier: {pins['sim/pdk.json']!r}")
    elif pins["sim/pdk.json"] not in checkout_path(root, "REPRODUCE.md").read_text():
        fails.append("REPRODUCE.md does not state the pinned open_pdks_commit")
    return fails


def check_10(root, members):
    fails = []
    readme = checkout_path(root, "README.md").read_text()
    if "REPRODUCE.md" not in readme:
        fails.append("README.md does not point to REPRODUCE.md (how to reproduce every result)")
    if "Target specification" not in readme:
        fails.append("README.md has no spec table section")
    if "Apache License" not in checkout_path(root, "LICENSE").read_text()[:400]:
        fails.append("LICENSE is not recognisably Apache-2.0")
    ci = checkout_path(root, ".github/workflows/ci.yml").read_text()
    for needle in ("tools/check_reproduce.py", "signoff-check", "check_records_append_only"):
        if needle not in ci:
            fails.append(f".github/workflows/ci.yml does not run {needle}")
    return fails


CHECKS = {
    "1.digital": check_1_digital,
    "2.analog": check_2_analog, "2.digital": check_2_digital,
    "9": check_9, "10": check_10,
}


# ------------------------------------------------------------------ builders
def build(root, key):
    root = root.resolve()
    item, partition, claim = ROWS[key]
    files, unmatched = resolve(root, SELECTORS[key])
    members = [{"path": f, "sha256": sha256_file(checkout_path(root, f))} for f in files]
    fails = [f"selector matched no file: {s}" for s in unmatched]
    if not fails:
        fails = CHECKS[key](root, members)
    inventory = {
        "schema_version": SCHEMA_VERSION,
        "key": key,
        "t1_item": item,
        "partition": partition,
        "claim": claim,
        "selectors": SELECTORS[key],
        "member_count": len(members),
        "members": members,
    }
    inv_rel = f"{ATTEST_DIR}/{key}.inventory.json"
    inv_text = dump(inventory)
    envelope = {
        "schema_version": SCHEMA_VERSION,
        "kind": "generic",
        "t1_item": item,
        "status": "fail" if fails else "pass",
        "source": "signoff/attest.py",
        "failures": fails,
        "provenance": {"input": {"path": inv_rel, "content_hash": digest(inv_text)}},
    }
    return {
        f"{ATTEST_DIR}/{key}.inventory.json": inv_text,
        f"{ATTEST_DIR}/{key}.json": dump(envelope),
    }


def manifest_entry(files, key):
    env = json.loads(files[f"{ATTEST_DIR}/{key}.json"])
    return {"file": f"{ATTEST_DIR}/{key}.json", "content_hash": env["provenance"]["input"]["content_hash"]}


def dump(obj):
    return json.dumps(obj, indent=2, sort_keys=False) + "\n"


def verify_item9(files, entry):
    """Check the fresh inventory -> envelope -> citation before grading it."""
    inventory = json.loads(files[ITEM9_INVENTORY])
    members = inventory["members"]
    paths = [m["path"] for m in members]
    if not paths or inventory["member_count"] != len(paths):
        raise ValueError("incorrect item-9 inventory member_count or empty inventory")
    if len(set(paths)) != len(paths):
        raise ValueError("duplicate item-9 inventory member path")
    if any(
        not isinstance(m["path"], str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", m["sha256"])
        for m in members
    ):
        raise ValueError("invalid item-9 inventory member")

    env = json.loads(files[ITEM9_ENVELOPE])
    if env["kind"] != "generic" or env["t1_item"] != 9:
        raise ValueError("unexpected item-9 envelope kind or t1_item")
    if env["status"] != "pass":
        raise ValueError(f"item-9 envelope failed: {env['failures']}")
    pin = digest(files[ITEM9_INVENTORY])
    if env["provenance"]["input"] != {"path": ITEM9_INVENTORY, "content_hash": pin}:
        raise ValueError("item-9 envelope does not bind the generated inventory")
    if entry != {"file": ITEM9_ENVELOPE, "content_hash": pin}:
        raise ValueError("item-9 manifest citation does not bind the generated inventory")


def render_item9(output, manifest, files, entry):
    """Keep existing citations checkout-relative and locate generated files in scratch."""
    if manifest is None:
        raise ValueError("missing signoff/block-manifest.json")
    env = json.loads(files[ITEM9_ENVELOPE])
    env["provenance"]["input"]["path"] = str(output / ITEM9_INVENTORY)
    manifest["evidence"]["9"] = dict(entry, file=str(output / ITEM9_ENVELOPE))

    # Publish all three files together so readers always see a complete chain.
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        stage = Path(tmp)
        (stage / ATTEST_DIR).mkdir(parents=True)
        (stage / ITEM9_INVENTORY).write_bytes(files[ITEM9_INVENTORY].encode("utf-8"))
        (stage / ITEM9_ENVELOPE).write_text(dump(env), encoding="utf-8")
        (stage / "signoff/block-manifest.json").write_text(dump(manifest), encoding="utf-8")
        (stage / "signoff").rename(output / "signoff")


def check_generated_layout(root, manifest):
    """Item 9 exists only as derived data (issue #900): the base manifest declares
    its producer instead of pinning it, and no generated output sits in the tree,
    where a stale copy would be read as a verdict of record."""
    errs = []
    have = manifest.get("generated_evidence") if manifest else None
    if have != GENERATED_DECLARATION:
        errs.append(f"signoff/block-manifest.json generated_evidence is {have!r}, expected {GENERATED_DECLARATION!r}")
    if manifest and GENERATED in manifest.get("evidence", {}):
        errs.append(f"signoff/block-manifest.json pins evidence[{GENERATED!r}]; item 9 is computed from the tree, never committed")
    for rel in GENERATED_FILES:
        if checkout_path(root, rel).exists():
            errs.append(f"{rel} is generated, never committed (issue #900): remove it from the tree")
    return errs


def report_item9(report):
    """{partition: (status, inventory digest the grader re-hashed)} for item 9
    of a tier report; the digest is None unless the grader verified it."""
    items = report.get("items") if isinstance(report, dict) else None
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise ValueError("not a tier report: no items list")
    rows = {}
    for item in items:
        if item.get("id") == 9:
            binding = (item.get("citation") or {}).get("artifact_binding") or {}
            verified = binding.get("content_hash") if binding.get("input_verified") is True else None
            rows[item.get("partition")] = (item.get("status"), verified)
    return rows


def verify_report_item9(report, pin):
    """Both partitions must be met from an inventory the grader re-hashed to `pin`."""
    errs = []
    rows = report_item9(report)
    for partition in ("analog", "digital"):
        status, verified = rows.get(partition, (None, None))
        if status != "met" or verified != pin:
            errs.append(f"report item 9 {partition}: status {status!r}, verified digest {verified!r}; expected met with {pin}")
    return errs


def check_report(repo_root, report_path):
    """The report a consumer reads must grade item 9 from this tree's evidence."""
    try:
        root = Path(repo_root).resolve()
        files = build(root, GENERATED)
        verify_item9(files, manifest_entry(files, GENERATED))
        report = json.loads(Path(report_path).read_text())
        errs = verify_report_item9(report, digest(files[ITEM9_INVENTORY]))
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        print(f"{GENERATED}: cannot check the report: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    for err in errs:
        print(f"{GENERATED}: {err}", file=sys.stderr)
    verdict = f"{report.get('t1_met_count')}/{report.get('t1_item_count')} T1 rows met, tier {report.get('tier')}"
    if errs:
        return 1
    print(f"{GENERATED}: report grades item 9 met on both partitions from this tree's inventory ({verdict})")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo-root", default=str(Path(__file__).resolve().parents[1]))
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--render", type=Path, metavar="DIR",
                      help="write the effective manifest and item-9 evidence under DIR/signoff")
    mode.add_argument("--check-report", type=Path, metavar="REPORT",
                      help="fail unless REPORT, a klt signoff --manifest render, grades item 9 met on both partitions")
    ap.add_argument("keys", nargs="*")
    args = ap.parse_args(argv)
    if (args.render or args.check_report) and args.keys:
        ap.error("--render and --check-report take no row keys")
    if args.check_report:
        return check_report(args.repo_root, args.check_report)
    keys = [GENERATED] if args.render else args.keys or list(ROWS)
    bad = [k for k in keys if k not in ROWS]
    if bad:
        print(f"unknown key(s): {bad}; known: {list(ROWS)}", file=sys.stderr)
        return 2
    rc = 0
    try:
        root = Path(args.repo_root).resolve()
        mpath = checkout_path(root, "signoff/block-manifest.json")
        manifest = json.loads(mpath.read_text()) if mpath.is_file() else None
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"cannot read signoff/block-manifest.json: {exc}", file=sys.stderr)
        return 1
    manifest_dirty = False
    for key in keys:
        try:
            files = build(root, key)
            want = manifest_entry(files, key)
            if key == GENERATED:
                verify_item9(files, want)
            if args.render:
                output = args.render.resolve()
                if output.is_relative_to(root):
                    raise ValueError("--render requires a scratch directory outside the input tree")
                render_item9(output, manifest, files, want)
                return 0
            paths = {rel: checkout_path(root, rel) for rel in files}
        except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
            print(f"{key}: cannot build: {type(exc).__name__}: {exc}", file=sys.stderr)
            rc = 1
            continue
        status = json.loads(files[f"{ATTEST_DIR}/{key}.json"])["status"]
        if key == GENERATED:
            for err in check_generated_layout(root, manifest):
                print(f"{key}: {err}", file=sys.stderr)
                rc = 1
            print(f"{key}: envelope status {status} (generated from the tree; nothing is written)")
            continue
        for rel, text in files.items():
            path = paths[rel]
            if args.write:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
            elif not path.is_file() or path.read_text() != text:
                print(
                    f"{key}: STALE {rel} (run `python3 signoff/attest.py --write {key}`, then "
                    'follow the pinned grader recipe in signoff/README.md under "Rendering the report")',
                    file=sys.stderr,
                )
                rc = 1
        have = manifest["evidence"].get(key) if manifest else None
        if have != want:
            if args.write and manifest is not None:
                manifest["evidence"][key] = want
                manifest_dirty = True
            else:
                print(f"{key}: STALE signoff/block-manifest.json evidence[{key!r}] != {want}", file=sys.stderr)
                rc = 1
        print(f"{key}: envelope status {status}")
    if manifest_dirty:
        mpath.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    return rc


if __name__ == "__main__":
    sys.exit(main())
