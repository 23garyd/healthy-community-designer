# Sample data — Syracuse, NY (city limits)

Frozen, offline inputs for the QGIS demo (decision 0009). Rebuild:

```bash
python scripts/fetch_city_sample.py --osm-parks-json data/samples/raw/syracuse_city_osm_parks.json
python scripts/make_sample_data.py
```

| File | Contents | Source |
|---|---|---|
| `syracuse_city.gpkg` · `study_area` | City limits, 66.4 km² | City of Syracuse `City_Limits` (ArcGIS Online), also `hcd_core/models/boundaries/syracuse_ny_city.geojson` |
| `syracuse_city.gpkg` · `parcels`, `buildings`, `parks`, `demographics` | M1 providers run on `syracuse_city`, EPSG:26918 | NYS parcels, Overture buildings, OSM (+ ParkServe), ACS 5-year |
| `syracuse_city.gpkg` · `parcels.zoning`, `zoning_districts` | ReZone districts | City of Syracuse `Rezone_Syracuse_Parcels2024_2024_12_17_Public`, fetched 2026-10-18 |
| `syracuse_city_suitability.tif`, `…gpkg` · `suitability_polygons` | **PLACEHOLDER** suitability (urban-first): 0.55 · unserved residents within 400 m + 0.25 · need + 0.20 · building density | `hcd_core.engine.zoning.placeholder` — replace with the scoring project's deliverable |
| `raw/syracuse_city_osm_parks.json` | Overpass response for the parks query (city bbox + 800 m) | OpenStreetMap, ODbL |
| `raw/syracuse_rezone_2024_city.geojson` | 41,341 ReZone parcels | as above |
| `syracuse_nws.*` | Earlier 1.2 km Near Westside circle (kept for comparison) | M1 `hcd describe syracuse_ny` |
