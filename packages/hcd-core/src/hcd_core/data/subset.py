"""Cut a city's study layers down to a smaller study area (decision 0011).

No re-download: a community is a subset of the city that is already loaded. Each layer
keeps the margin it needs beyond the community line, for the same reasons the providers
fetch beyond a city (M1):

* **parks** — 800 m beyond, so a resident at the edge is credited with a park just
  across the line (``ParksProvider.MARGIN_M``); ``in_study_area`` is recomputed so park
  totals count only the community's own parks;
* **buildings** — 50 m beyond, so building setbacks are carved correctly at the edge;
* **parcels, demographics** — everything that touches the community (zones are clipped
  to the community line by the engine, and population is apportioned by area);
* **zoning districts, suitability polygons** — clipped, display only.

Suitability scores are **not** re-normalised: a score means the same thing in a
community as in the whole city.
"""
from __future__ import annotations

import geopandas as gpd

from hcd_core.data.providers.parks import ParksProvider
from hcd_core.models.study_area import StudyArea

PARK_MARGIN_M = ParksProvider.MARGIN_M
BUILDING_MARGIN_M = 50.0
DISPLAY_MARGIN_M = 200.0


def _touching(gdf: gpd.GeoDataFrame, geom, min_overlap_m2: float = 0.0) -> gpd.GeoDataFrame:
    idx = gdf.sindex.query(geom, predicate="intersects")
    out = gdf.iloc[sorted(idx)]
    if min_overlap_m2 > 0 and len(out):
        out = out[out.geometry.intersection(geom).area > min_overlap_m2]
    return out


def subset_layers(layers: dict[str, gpd.GeoDataFrame], area: StudyArea
                  ) -> dict[str, gpd.GeoDataFrame]:
    """Return a new layer dict for ``area`` (all frames in ``area.analysis_crs``)."""
    crs = area.analysis_crs
    inside = gpd.GeoSeries([area.polygon], crs="EPSG:4326").to_crs(crs).iloc[0]
    out: dict[str, gpd.GeoDataFrame] = {}
    for name, gdf in layers.items():
        if gdf is None:
            continue
        g = gdf.to_crs(crs)
        if name == "study_area":
            continue  # replaced below
        if name == "parks":
            g = _touching(g, inside.buffer(PARK_MARGIN_M)).copy()
            g["in_study_area"] = g.intersects(inside)
        elif name == "buildings":
            g = _touching(g, inside.buffer(BUILDING_MARGIN_M))
        elif name in ("parcels", "demographics"):
            g = _touching(g, inside, min_overlap_m2=1.0)
        elif name in ("zoning_districts", "suitability_polygons"):
            g = g.clip(inside.buffer(DISPLAY_MARGIN_M))
            g = g[~g.geometry.is_empty]
        out[name] = g.copy()
    out["study_area"] = gpd.GeoDataFrame(
        {"key": [area.key], "label": [area.label],
         "boundary": ["community" if area.parent else "city limits"],
         "parent": [area.parent]},
        geometry=[inside], crs=crs)
    return out
