#!/usr/bin/env bash
# One-time setup of Healthy Community Designer on a Mac (decision 0016) — for a code
# checkout. Testers don't need it: install the release ZIP instead (decision 0018).
#
#   bash scripts/setup_mac.sh
#
# 1. checks that QGIS 3.44 LTR is installed,
# 2. installs the Python packages QGIS does not bundle (anthropic, pulp, pandana) into
#    QGIS's own folders — nothing is installed into your system Python,
# 3. links the plugin into your QGIS profile,
# 4. checks that the sample data is in data/samples.
# Safe to run again. Apple Silicon Macs only (decision 0005).
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
ok()   { printf '  \033[32m✓\033[0m %s\n' "$*"; }
warn() { printf '  \033[33m!\033[0m %s\n' "$*"; }
fail() { printf '  \033[31m✗\033[0m %s\n' "$*"; exit 1; }

echo "Healthy Community Designer — setup"
echo
echo "1/4  QGIS"
[ "$(uname -s)" = "Darwin" ] || fail "This script is for macOS."
[ "$(uname -m)" = "arm64" ] || fail "This version supports Apple Silicon Macs (M1 or later) only."
QGIS_APP=""
for a in /Applications/QGIS-LTR.app /Applications/QGIS.app /Applications/QGIS*.app; do
  [ -d "$a" ] && { QGIS_APP="$a"; break; }
done
[ -n "$QGIS_APP" ] || fail "QGIS not found in /Applications. Install QGIS 3.44 LTR from https://qgis.org (macOS installer), then run this again."
QV="$(defaults read "$QGIS_APP/Contents/Info.plist" CFBundleShortVersionString 2>/dev/null || echo "?")"
case "$QV" in
  3.44*) ok "$QGIS_APP (version $QV)";;
  *) warn "$QGIS_APP is version $QV; HCD is tested on QGIS 3.44 LTR. Continuing anyway.";;
esac

echo
echo "2/4  Python packages QGIS does not include"
command -v python3 >/dev/null || fail "python3 not found. Run: xcode-select --install   then run this script again."
python3 -m pip --version >/dev/null 2>&1 || fail "pip not found for python3. Run: python3 -m ensurepip --user"
PY=python3 bash "$REPO/scripts/install_qgis_deps.sh" >/tmp/hcd_setup_deps.log 2>&1 \
  && ok "anthropic, pulp (and pandana on macOS 15+) installed for QGIS" \
  || { tail -20 /tmp/hcd_setup_deps.log; fail "Installing packages failed (full log: /tmp/hcd_setup_deps.log)."; }

echo
echo "3/4  Plugin"
bash "$REPO/scripts/link_qgis_plugin.sh" >/dev/null
ok "linked into your QGIS profile (default)"

echo
echo "4/4  Sample data"
missing=0
for f in syracuse_city.gpkg syracuse_city_suitability.tif; do
  if [ -f "$REPO/data/samples/$f" ]; then ok "data/samples/$f"; else warn "missing data/samples/$f"; missing=1; fi
done
if [ "$missing" = 1 ]; then
  echo
  warn "Download hcd-sample-data-syracuse.zip from the GitHub release page and unzip it"
  warn "into $REPO/data/samples/ (see README, 'Sample data')."
fi

echo
echo "Done. Next:"
echo "  • Quit QGIS completely (⌘Q) and open it again."
echo "  • Plugins ▸ Manage and Install Plugins ▸ Installed ▸ tick 'Healthy Community Designer'."
echo "  • Plugins ▸ Healthy Community Designer opens the panel."
