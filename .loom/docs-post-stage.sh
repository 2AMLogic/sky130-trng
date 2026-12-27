#!/usr/bin/env bash
# .loom/docs-post-stage.sh -- the Guide docs-PR post-stage hook (issue #947).
#
# Contract: .loom/roles/guide-documents.md, "Post-stage hook (optional,
# repo-provided)". `loom-daemon guide create-docs-pr` runs this with cwd = the
# docs worktree and $DOCS_WT exported, after staging its fixed set and before
# the nothing-to-commit check. Each worktree-relative path printed on stdout is
# staged by exact path; a non-zero exit aborts the tick before commit/push.
#
# Why: signoff/attest/10.inventory.json pins README.md, LICENSE, REPRODUCE.md
# and .github/workflows/* by sha256, and the signoff-check job fails on a stale
# pin. The tick stages README.md but none of the attestation, so a docs PR that
# edited it landed red on its first head and needed a Doctor lap to re-pin.
#
# What: when the index carries a change to an item-10 member (the selectors are
# read from the committed inventory, not copied here), run
# `signoff/attest.py --write 10` and print each file it changed. With no
# member staged, print nothing and write nothing, so a WORK_LOG.md /
# WORK_PLAN.md-only tick keeps its docs-only fast path (a PR carrying
# hook-produced files gets a full review by design).
#
# This moves a documentation hash; it mints no evidence. Item 10's status is
# whatever its checks say about the staged tree, and is not forced to pass.
set -euo pipefail

KEY=10
INVENTORY="signoff/attest/$KEY.inventory.json"
OUTPUTS=("$INVENTORY" "signoff/attest/$KEY.json" "signoff/block-manifest.json")

# The NUL-separated paths on stdin that the item-10 selectors match, by the
# fnmatch rule signoff/attest.py's resolve() applies when it builds the inventory.
MATCH_MEMBERS='
import fnmatch, json, sys
selectors = json.load(open(sys.argv[1]))["selectors"]
include = [s for s in selectors if not s.startswith("!")]
exclude = [s[1:] for s in selectors if s.startswith("!")]
for path in sys.stdin.read().split("\0"):
    if path and any(fnmatch.fnmatchcase(path, s) for s in include) and not any(fnmatch.fnmatchcase(path, s) for s in exclude):
        print(path)
'
members() { python3 -c "$MATCH_MEMBERS" "$INVENTORY"; }

# Item-10 members whose worktree state differs from the index: edited without
# staging, or present but untracked (attest.py inventories every file the
# selectors match, tracked or not).
beyond_index() { { git diff --name-only -z; git ls-files --others -z; } | members; }

staged="$(git diff --cached --name-only -z | members)"
[ -n "$staged" ] || exit 0

# attest.py hashes the worktree. A member beyond the index would be pinned for
# content the commit does not carry, so that state is refused rather than pinned.
beyond="$(beyond_index)"
if [ -n "$beyond" ]; then
    printf 'docs-post-stage: refusing to re-pin: item-10 member(s) staged (%s), but the worktree differs from the index for (%s); attest.py hashes the worktree, so the pin would not describe the commit\n' \
        "${staged//$'\n'/ }" "${beyond//$'\n'/ }" >&2
    exit 1
fi

# Blob ids before the write, so exactly what it changed is what gets printed.
before=()
for path in "${OUTPUTS[@]}"; do
    before+=("$(git hash-object -- "$path" 2>/dev/null || echo absent)")
done
printf 'docs-post-stage: item-10 member(s) staged (%s); re-pinning signoff item %s\n' \
    "${staged//$'\n'/ }" "$KEY" >&2
python3 signoff/attest.py --write "$KEY" >&2
for i in "${!OUTPUTS[@]}"; do
    path="${OUTPUTS[$i]}"
    after="$(git hash-object -- "$path" 2>/dev/null || echo absent)"
    if [ "$after" != "${before[$i]}" ]; then
        printf '%s\n' "$path"
    fi
done
