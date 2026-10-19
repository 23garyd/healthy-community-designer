# hcd-qgis

QGIS plugin: the **Healthy Community Designer** dock. A thin adapter over `hcd-core`:
widgets, layer loading/styling, a background `QgsTask`, and the edit → re-validate loop.
All geometry logic lives in `hcd_core.engine.zoning` (decision 0009).

GPL-2.0-or-later, because it imports PyQGIS ([decision 0003](../../docs/decisions/0003-license-split.md)).

## Install (dev, macOS)

```bash
bash scripts/link_qgis_plugin.sh          # symlinks hcd_qgis into the QGIS profile
python scripts/make_sample_data.py        # (only if data/samples/*.gpkg is missing)
```
Restart QGIS → Plugins ▸ Manage ▸ Installed → tick **Healthy Community Designer**.
Use *Plugin Reloader* for the edit loop.

The plugin's `__init__.py` prepends `packages/hcd-core/src` (via the symlink's real path),
prepends `hcd-override` and appends `hcd-deps` ([decision 0005](../../docs/decisions/0005-qgis-python-deps.md)).
The zone designer itself needs only what QGIS 3.44 bundles (geopandas, shapely, GDAL).

## Workflow in the dock

1. **Study area** — a study package `.gpkg` (layers `study_area`, `zoning_districts`,
   `parcels` with `zoning`, `buildings`, `parks`, `demographics`) → *Load study area*.
2. **Suitability** — any raster (band 1) or polygon layer with a numeric score; the
   threshold slider previews what counts as suitable.
3. **Eligible land** — ReZone districts, acquirable-only, exclude existing parks.
4. **Zone rules** — the validation gate (size, width, setback, smoothing, compactness).
5. **Target** — every valid zone, +N ha, or +N % park area.
6. **Delineate** → styled `Greenspace zones · run N` layer, table, before/after access.
7. Edit zones (or draw new ones) → **Re-validate edits** → **Export…** (`.gpkg` + `.json`).

Qt5/Qt6 rules ([0006](../../docs/decisions/0006-platform-targets.md)): `qgis.PyQt` only,
fully scoped enums, `QAction` import shim.
