"""Data-quality checks reported to the user alongside every study package.

Each check compares one of our layers against an independent reference and returns
plain numbers, so the plugin can say how far to trust what it shows:

* ``park_hit_rate``   — how much of an official park list our park layer finds
* ``road_alignment``  — whether parcels are shifted relative to OSM street centrelines
* ``building_fit``    — how cleanly building footprints sit inside parcels
"""
from __future__ import annotations

import geopandas as gpd
import numpy as np
import shapely


def park_hit_rate(parks: gpd.GeoDataFrame, reference: gpd.GeoDataFrame, area,
                  crs: str, name_field: str = "NAME", min_ha: float = 0.5) -> dict:
    """Area recall/precision of ``parks`` against ``reference`` inside ``area`` (WGS84),
    plus the share of named reference parks ≥ ``min_ha`` that are ≥50 % covered."""
    a = gpd.GeoSeries([area], crs="EPSG:4326").to_crs(crs).iloc[0]
    ours = shapely.union_all(parks.to_crs(crs).geometry.make_valid().to_numpy()).intersection(a)
    ref = reference.to_crs(crs).copy()
    ref["geometry"] = ref.geometry.make_valid()
    ref_u = shapely.union_all(ref.geometry.to_numpy()).intersection(a)
    hit = ours.intersection(ref_u).area
    out = {
        "reference_ha": round(ref_u.area / 1e4, 1),
        "ours_ha": round(ours.area / 1e4, 1),
        "area_recall_pct": round(100 * hit / ref_u.area, 1) if ref_u.area else None,
        "area_precision_pct": round(100 * hit / ours.area, 1) if ours.area else None,
    }
    if name_field in ref:
        ref[name_field] = ref[name_field].fillna("").astype(str).str.strip()
        named = ref[ref[name_field] != ""].dissolve(name_field).reset_index()
        named = named[named.intersects(a)]
        named = named[named.area >= min_ha * 1e4]
        frac = np.array([g.intersection(ours).area / g.area for g in named.geometry])
        out.update({
            f"named_parks_ge_{min_ha:g}ha": len(named),
            "named_parks_found": int((frac >= 0.5).sum()),
            "named_parks_found_pct": round(100 * float((frac >= 0.5).mean()), 1)
            if len(named) else None,
            "largest_missed": [str(n) for n in named.assign(f=frac).query("f < 0.5")
                               .assign(ha=lambda d: d.area).sort_values("ha", ascending=False)
                               [name_field].head(5)],
        })
    return out


def road_alignment(polys: gpd.GeoDataFrame, roads: gpd.GeoSeries, crs: str,
                   step_m: float = 10.0, search_m: int = 6) -> dict:
    """Share of street-centreline sample points that fall inside ``polys``, as is and at
    the best whole-metre shift within ±search_m. A best shift of (0, 0) means no
    systematic offset between the layers."""
    lines = roads.to_crs(crs)
    pts = [g.interpolate(i * step_m) for g in lines for i in range(max(int(g.length // step_m), 1))]
    pts = np.asarray(pts, dtype=object)
    x, y = shapely.get_x(pts), shapely.get_y(pts)
    tree = shapely.STRtree(polys.to_crs(crs).geometry.to_numpy())

    def frac(dx, dy):
        i, _ = tree.query(shapely.points(x + dx, y + dy), predicate="within")
        return len(np.unique(i)) / len(pts)

    base = frac(0, 0)
    best = min(((frac(dx, dy), dx, dy) for dx in range(-search_m, search_m + 1)
                for dy in range(-search_m, search_m + 1)), key=lambda t: t[0])
    return {"sample_points": len(pts), "inside_pct": round(100 * base, 1),
            "best_shift_m": [best[1], best[2]], "inside_pct_at_best": round(100 * best[0], 1)}


def building_fit(buildings: gpd.GeoDataFrame, parcels: gpd.GeoDataFrame, crs: str,
                 n: int = 3000, min_m2: float = 40.0) -> dict:
    b = buildings.to_crs(crs)
    b = b[b.area >= min_m2]
    b = b.sample(min(n, len(b)), random_state=1)
    pg = parcels.to_crs(crs).geometry.to_numpy()
    tree = shapely.STRtree(pg)
    share = []
    for g in b.geometry.to_numpy():
        idx = tree.query(g, predicate="intersects")
        share.append(max((g.intersection(pg[i]).area for i in idx), default=0.0) / g.area)
    share = np.asarray(share)
    return {"sampled": len(share),
            "median_inside_pct": round(100 * float(np.median(share)), 1),
            "under_90pct_inside_pct": round(100 * float((share < 0.9).mean()), 1)}
