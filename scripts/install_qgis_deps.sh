#!/usr/bin/env bash
# Side-load the packages QGIS doesn't bundle, per decision 0005.
# SUPERSEDED by the plugin's own first-run setup (hcd_qgis/deps.py, decision 0018);
# kept for reference. Prototype of the M3 first-run installer. macOS / Apple Silicon / QGIS 3.44 LTR only
# (verified against 3.44.14). Re-verify with scripts/qgis_env_check.py after running.
#
#   bash scripts/install_qgis_deps.sh            # install / refresh
#   PY=python3.12 bash scripts/install_qgis_deps.sh
set -euo pipefail

PY="${PY:-python3}"
QPY="3.12"                                   # QGIS 3.44 bundled Python
BASE="$HOME/Library/Application Support/QGIS"
DEPS="$BASE/hcd-deps"                        # appended to sys.path: bundled wins
OVERRIDE="$BASE/hcd-override"                # prepended: only broken bundled pkgs

[ "$(uname -s)" = "Darwin" ] && [ "$(uname -m)" = "arm64" ] || {
  echo "This recipe is verified for macOS on Apple Silicon only."; exit 1; }
macos_major="$(sw_vers -productVersion | cut -d. -f1)"
PLAT="macosx_${macos_major}_0_arm64"          # pip also accepts wheels built for older macOS

pipt() { "$PY" -m pip install --upgrade --only-binary=:all: --python-version "$QPY" "$@"; }

echo "==> hcd-deps: pulp, anthropic"
pipt --platform "$PLAT" --target "$DEPS" pulp anthropic

if [ "$macos_major" -ge 15 ]; then
  echo "==> hcd-deps: pandana (macOS 15+ wheel)"
  pipt --platform "$PLAT" --target "$DEPS" pandana
else
  echo "!! skipping pandana: no Apple Silicon wheel below macOS 15 (decision 0005)"
fi

echo "==> hcd-override: pydantic pair (QGIS 3.44.14 bundles a mismatched one)"
pipt --no-deps --platform "$PLAT" --target "$OVERRIDE" \
  "pydantic==2.13.5" "pydantic-core==2.46.5"

echo
echo "Done. Restart QGIS, then in its Python console:"
echo "  exec(open('$(cd "$(dirname "$0")" && pwd)/qgis_env_check.py').read())"
