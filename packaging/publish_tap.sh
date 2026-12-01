#!/usr/bin/env bash
# Write Formula/labflow.rb for a published GitHub Release into the Homebrew tap.
#
#   packaging/publish_tap.sh 0.1.0          # show the formula and the tap diff only
#   packaging/publish_tap.sh 0.1.0 --push   # commit "labflow 0.1.0" and push it
#
# Needs: gh (logged in with push access to the tap), git, python3.
set -euo pipefail

REPO="${LABFLOW_REPO:-Penrose0v0/Labflow}"
TAP="${LABFLOW_TAP:-Penrose0v0/homebrew-tap}"

version="${1:?usage: publish_tap.sh VERSION [--push]}"
version="${version#v}"
push="${2:-}"

cd "$(dirname "$0")/.."
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

gh release download "v$version" --repo "$REPO" --pattern '*.tar.gz.sha256' --dir "$work/sha"
python3 packaging/render_formula.py "$version" "$REPO" "$work/sha" > "$work/labflow.rb"

gh repo clone "$TAP" "$work/tap" -- --depth 1 --quiet
mkdir -p "$work/tap/Formula"
cp "$work/labflow.rb" "$work/tap/Formula/labflow.rb"
cd "$work/tap"
git add Formula/labflow.rb
if git diff --cached --quiet; then
  echo "Formula/labflow.rb in $TAP is already up to date for $version"
  exit 0
fi
git --no-pager diff --cached --stat
git --no-pager diff --cached

if [ "$push" != "--push" ]; then
  echo
  echo "dry run: re-run with --push to commit and push to $TAP"
  exit 0
fi
git commit --quiet -m "labflow $version"
git push --quiet
echo "pushed labflow $version to $TAP"
