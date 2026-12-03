#!/usr/bin/env python3
"""Item-7 milestone signoff record (2AMLogic/2am#9146 pilot).

The release or tape-out handoff consumes this record.  The dispatch-only
`signoff-milestone` job in .github/workflows/ci.yml mints it for ONE
candidate commit: the job checks out the run's immutable `github.sha`, and
this script verifies both required item-7 simulation claims against that
exact tree before writing anything.

The required rows are declared here (MILESTONE_ITEMS), never read from the
manifest, so deleting a citation cannot turn the gate green.  Each row must
be cited AND pass sim/bin/check_signoff_sim_freshness.py in its strict
(--require) mode: the cited record's pins must match the working tree.  The
routine freshness check is unchanged; this is the milestone gate itself.

    milestone.py --sha <candidate commit> --run-url <workflow run URL> --out RECORD.json
                 [--repo-root DIR] [--manifest PATH]

Exit 0: record written.  Exit 1: blocked -- a required row is uncited,
drifted or unreadable, or HEAD is not the candidate; NOTHING is written and
an existing file at --out is left untouched.  Exit 2: usage.

The record names the checked SHA and the run, so it authorizes that commit
and no other: a record minted for a later commit never signs an earlier one.
It is a run artifact the job uploads, never a committed file.
"""
import argparse
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "sim" / "bin"))
from loadmod import load_module  # noqa: E402

chk = load_module("check_signoff_sim_freshness",
                  REPO_ROOT / "sim" / "bin" / "check_signoff_sim_freshness.py")

SCHEMA = "signoff-milestone-record/v1"
GATE = ".github/workflows/ci.yml#signoff-milestone"
PRODUCER = "signoff/milestone.py"
# The required item-7 rows.  Declared here, never read from the manifest: the
# gate demands both partitions even when a citation has been deleted.  Adding
# or dropping a row is an explicit, reviewed edit.
MILESTONE_ITEMS = ("7.digital", "7.analog")
COMMIT = re.compile(r"^[0-9a-f]{40}$")
RUN_URL = re.compile(r"^https://[^/\s]+/[^/\s]+/[^/\s]+/actions/runs/[0-9]+$")
CLAIM = ("Item 7 (post-layout verification): the cited 7.digital SDF-timed verification "
         "record and the cited 7.analog PEX report each match the candidate tree's cited "
         "inputs. Every other tier requirement still applies.")


class Usage(Exception):
    pass


def head_sha(root):
    """HEAD of the git checkout at root, or None when root is not one."""
    r = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"],
                       capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def verify(root, manifest_path, sha):
    """(items, problems, notes): strict-check every required row against root,
    then confirm root's HEAD is the candidate."""
    root = Path(root)
    items, problems, notes = {}, [], []
    for item in MILESTONE_ITEMS:
        try:
            found, item_notes = chk.check(root, manifest_path, item, required=True)
            located = chk.locate(root, manifest_path, item)
        except chk.Usage as e:
            problems.append(f"{item}: cannot verify the cited evidence: {e}")
            continue
        problems += found
        notes += item_notes
        if found or located is None:
            continue
        citation = located[0]
        cite = citation.get("file") if isinstance(citation, dict) else citation
        row = {"citation": cite, "record_id": located[2].name, "status": "pass"}
        if isinstance(citation, dict) and "content_hash" in citation:
            row["content_hash"] = citation["content_hash"]
        items[item] = row
    head = head_sha(root)
    if head is None:
        problems.append(f"{root} is not a git checkout; the candidate {sha} cannot be confirmed")
    elif head != sha:
        problems.append(f"checked tree HEAD {head} is not the candidate {sha}")
    return items, problems, notes


def build_record(manifest_path, sha, run_url, items):
    manifest = json.loads(Path(manifest_path).read_text())
    return {
        "schema": SCHEMA,
        "block": manifest.get("block"),
        "kind": manifest.get("kind"),
        "candidate_sha": sha,
        "run_url": run_url,
        "gate": GATE,
        "produced_by": PRODUCER,
        "checker": "sim/bin/check_signoff_sim_freshness.py --require",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "items": {item: items[item] for item in MILESTONE_ITEMS},
        "claim": CLAIM,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    ap.add_argument("--manifest", type=Path)
    ap.add_argument("--sha", required=True, help="the candidate commit the record names")
    ap.add_argument("--run-url", required=True, help="URL of the workflow run minting the record")
    ap.add_argument("--out", type=Path, required=True, help="where to write the record")
    a = ap.parse_args(argv)
    manifest = a.manifest or a.repo_root / "signoff" / "block-manifest.json"
    try:
        if not COMMIT.fullmatch(a.sha):
            raise Usage(f"--sha must be a full 40-hex commit id, got {a.sha!r}")
        if not RUN_URL.fullmatch(a.run_url):
            raise Usage("--run-url must be a workflow run URL "
                        "(https://<host>/<owner>/<repo>/actions/runs/<id>), "
                        f"got {a.run_url!r}")
        items, problems, notes = verify(a.repo_root, manifest, a.sha)
        for n in notes:
            print(f"note: {n}")
        if problems:
            for p in problems:
                print(f"FAIL: {p}", file=sys.stderr)
            print(f"Milestone signoff record NOT written: no item-7 signoff for candidate "
                  f"{a.sha}", file=sys.stderr)
            return 1
        record = build_record(manifest, a.sha, a.run_url, items)
        a.out.parent.mkdir(parents=True, exist_ok=True)
        scratch = a.out.with_name(a.out.name + ".tmp")
        scratch.write_text(json.dumps(record, indent=2) + "\n")
        scratch.replace(a.out)
    except Usage as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(f"ok: item-7 milestone signoff record for {a.sha} written to {a.out}")
    for item in MILESTONE_ITEMS:
        print(f"  {item}: pass (record {items[item]['record_id']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
