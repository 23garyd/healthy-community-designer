#!/usr/bin/env bash
# Symlink hcd_hello into every QGIS profile's plugins folder found on this Mac.
# Run from anywhere:  bash spikes/002-qgis-env/link_plugin.sh
set -euo pipefail
SRC="$(cd "$(dirname "$0")" && pwd)/hcd_hello"
BASE="$HOME/Library/Application Support/QGIS"
found=0
for major in QGIS3 QGIS4; do
  prof="$BASE/$major/profiles/default"
  [ -d "$prof" ] || continue
  dest="$prof/python/plugins"
  mkdir -p "$dest"
  if [ -e "$dest/hcd_hello" ] && [ ! -L "$dest/hcd_hello" ]; then
    echo "!! $dest/hcd_hello exists and is not a symlink — leaving it alone"; continue
  fi
  ln -sfn "$SRC" "$dest/hcd_hello"
  echo "linked → $dest/hcd_hello"
  found=1
done
[ "$found" = 1 ] || echo "No QGIS profile found under $BASE — open QGIS once, then re-run."
echo
echo "Installed QGIS apps:"; ls -d /Applications/QGIS*.app 2>/dev/null || echo "  (none in /Applications)"
