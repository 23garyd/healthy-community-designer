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

The dock is a step-by-step wizard ([decision 0011](../../docs/decisions/0011-community-study-area-and-wizard.md)):
one page per step, a numbered step bar, **Back** and **Next**. Next stays disabled until
the page is complete, and the reason is shown just above it.

1. **Choose a city.** Next loads its study package (`study_area`, `zoning_districts`,
   `parcels` with `zoning`, `buildings`, `parks`, `demographics`).
2. **Study area.** The whole city, or **a community**: census tracts ticked in the list or
   clicked on the map (*Pick on map*), a preset such as *Near Westside* (tracts 30, 39,
   40), or the selected features of any polygon layer. Next cuts the city's layers down
   to the community; no download.
3. **Data sources and accuracy.** Where every layer comes from and how it was checked.
4. **Suitability.** Any raster (band 1) or polygon layer with a numeric score; the
   threshold slider previews what counts as suitable.
5. **Eligible land.** ReZone districts, acquirable only, publicly owned only, exclude
   existing parks.
6. **Zone rules and target.** The validation gate (size, width, building setback, road
   setback from the right-of-way, small-zone merge distance, smoothing, compactness) and
   the target: every valid zone, +N ha, or +N % park area.
7. **Search.** A summary of every choice, then *Search* (background task). Results open
   when it finishes.
8. **Results, edits and export.** Summary (including average park area within 400 m of
   home, before → after, [0012](../../docs/decisions/0012-access-park-area-within-reach.md)),
   zone table, click-a-zone popup. *Edit zones* → reshape or draw → *Re-validate edits* →
   *Export…* (`.gpkg` + `.json` with the full settings; *Reuse settings from an export…*
   on the Search step loads them back).

Every choice on every page is one `DockSettings` object (`settings.py`); the search,
the summary and the export read only from it.

The steps are the `PAGES` table at the top of `dock.py`; `wizard.py` holds the generic
Back/Next container.

## Tests

`tests/test_dock_smoke.py` drives every page headlessly on the real Syracuse package
(skipped without PyQGIS or without `data/samples/syracuse_city.gpkg`):

```bash
QT_QPA_PLATFORM=offscreen python -m pytest packages/hcd-qgis/tests -q
HCD_SHOTS=/tmp/hcd_shots ...   # also saves a PNG of every page
```

Qt5/Qt6 rules ([0006](../../docs/decisions/0006-platform-targets.md)): `qgis.PyQt` only,
fully scoped enums, `QAction` import shim.
