#!/usr/bin/env bash
# Symlink the dev plugin into the default QGIS 3 profile (macOS). Idempotent.
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$REPO/packages/hcd-qgis/hcd_qgis"
PLUGINS="$HOME/Library/Application Support/QGIS/QGIS3/profiles/default/python/plugins"
mkdir -p "$PLUGINS"
ln -sfn "$SRC" "$PLUGINS/hcd_qgis"
echo "linked: $PLUGINS/hcd_qgis -> $SRC"
[ -f "$REPO/data/samples/syracuse_nws.gpkg" ] && echo "sample data: OK" \
  || echo "sample data missing: run  python scripts/make_sample_data.py"
