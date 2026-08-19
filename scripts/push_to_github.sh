#!/usr/bin/env bash
# Creates the GitHub repo and pushes this tree.
#
# Defaults to PRIVATE on purpose: SOW §5.3 and risk R10 say the licence structure and
# IP ownership must be settled with the university technology transfer office before
# anything is published. Pass --public only after that conversation has happened.
set -euo pipefail

REPO_NAME="${REPO_NAME:-healthy-community-designer}"
VISIBILITY="--private"
[ "${1:-}" = "--public" ] && VISIBILITY="--public"

cd "$(dirname "$0")/.."

command -v gh >/dev/null || {
  echo "gh CLI not found. Install it:  brew install gh"; exit 1; }
gh auth status >/dev/null 2>&1 || {
  echo "Not logged in. Run:  gh auth login"; exit 1; }

echo "==> checking for committed secrets"
bash scripts/check_secrets.sh

echo "==> creating $REPO_NAME ($VISIBILITY)"
gh repo create "$REPO_NAME" $VISIBILITY --source=. --remote=origin --push

echo
echo "done → $(gh repo view --json url -q .url)"
if [ "$VISIBILITY" = "--private" ]; then
  echo
  echo "Repo is PRIVATE. Before making it public, settle:"
  echo "  · SOW §10 Q8  — open-core licence split approved?"
  echo "  · SOW §10 Q10 — RoundaboutDesigner IP status with tech transfer?"
  echo "  · SOW App. C  — old Gemini/Census keys revoked and regenerated?"
fi
