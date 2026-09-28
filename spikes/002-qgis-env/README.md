# Spike 002 — QGIS embedded-Python dependency check (M0 risk)

**Question:** can QGIS's own Python import the HCD stack (geopandas, shapely, pyproj,
GDAL, duckdb, networkx, pandana, pulp, anthropic) on macOS, on 3.44 LTR and 4.2 LTR?
If not, what install route works — and is it something end users can do?

**Answer lives in:** `hcd_hello/env_check_<version>.json` (one per QGIS version) plus a
short verdict written into `docs/decisions/0005-qgis-python-deps.md`.

## Run
1. `bash spikes/002-qgis-env/link_plugin.sh`
2. QGIS → Plugins → Manage and Install → Installed → tick **HCD Hello (spike 002)**
   (enable "Show also experimental plugins" in Settings if it's hidden).
3. Toolbar **HCD Hello** → **Run env check**. Load any layer → **Describe active layer**.
4. For every ✗: try the pip line the check prints, restart QGIS, re-run. Note what worked.
5. Repeat on the other QGIS version.

## Pass / fail (fixed before running)
- **PASS**: everything tagged M1/M2 imports on 3.44 with at most a `pip install --user`
  into QGIS's interpreter, and the same recipe works on 4.2.
- **PARTIAL**: works on one version only, or needs a manual step an end user couldn't do
  → plan a bundled-deps / `qpip`-style installer in M3.
- **FAIL**: GDAL/pyproj ABI clash between pip wheels and QGIS's bundled libs →
  revisit the headless-core boundary (run hcd-core as a subprocess in its own env).

Throwaway: delete the folder once 0005 is written.
