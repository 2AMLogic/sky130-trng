#!/usr/bin/env bash
# Run from the checkout that produced the t1-report artifact.
set -euo pipefail

if (( $# != 2 )); then
  echo "Usage: $0 EXTRACTED_ARTIFACT NEW_OUTPUT_DIR" >&2
  exit 2
fi
bundle=$(cd -- "$1" && pwd -P)
mkdir -- "$2"
out=$(cd -- "$2" && pwd -P)

# Keep the archived pins. Only the two runner-local paths need rebinding.
jq --arg inventory "$bundle/attest/9.inventory.json" \
  '.provenance.input.path = $inventory' "$bundle/attest/9.json" > "$out/9.json"
jq --slurpfile base signoff/block-manifest.json --arg envelope "$out/9.json" '
  if del(.evidence["9"]) == $base[0] and (.evidence["9"] | keys) == ["content_hash", "file"]
  then .evidence["9"].file = $envelope
  else error("archived manifest does not match the checkout and its generated item-9 entry")
  end' "$bundle/block-manifest.json" > "$out/block-manifest.json"

# Exit 3 means the grader finished with open T1 items. Check item 9 in that report too.
klt signoff --manifest "$out/block-manifest.json" \
  --tiers-doc signoff/design-evidence-tiers.md --format json > "$out/t1-report.json" || test "$?" -eq 3
python3 -I signoff/attest.py --check-report "$out/t1-report.json"
