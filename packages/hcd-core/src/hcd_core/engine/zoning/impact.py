"""Before/after access for a set of proposed zones (Euclidean upper bound, as in M1)."""
from __future__ import annotations

import geopandas as gpd
import pandas as pd

from hcd_core.describe import park_coverage


def access_before_after(parks: gpd.GeoDataFrame, zones: gpd.GeoDataFrame,
                        demographics: gpd.GeoDataFrame, study_area) -> dict:
    before = park_coverage(parks, demographics, study_area)
    prop = zones[zones["status"] == "proposed"] if len(zones) else zones
    if len(prop) == 0:
        after = before
    else:
        add = gpd.GeoDataFrame({"is_baseline": [True] * len(prop)}, geometry=prop.geometry.values,
                               crs=prop.crs).to_crs(parks.crs)
        after = park_coverage(pd.concat([parks[["is_baseline", "geometry"]], add],
                                        ignore_index=True), demographics, study_area)
    return {
        "method": before["method"],
        "pop_in_study_area": before["pop_in_study_area"],
        "pct_within_400m_before": before["pct_within_400m_at_best"],
        "pct_within_400m_after": after["pct_within_400m_at_best"],
        "residents_gaining_access": max(0, after["pop_within_400m"] - before["pop_within_400m"]),
    }
