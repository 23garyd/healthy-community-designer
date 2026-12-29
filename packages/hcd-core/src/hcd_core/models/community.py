"""Community-scale study areas (decision 0011).

A *community* is a smaller study area cut out of a loaded city: a set of whole census
tracts, or any polygon (a neighbourhood boundary, a hand-drawn area). It is an ordinary
``StudyArea`` with ``boundary_geom`` set and ``parent`` pointing at the city, so every
engine function that takes a study area works on it unchanged.

Tracts are built from the city's block groups (the ``demographics`` layer of a study
package), so no extra download is needed and block groups always nest exactly inside
the tracts they form.
"""
from __future__ import annotations

import dataclasses
import math
from collections.abc import Sequence
from dataclasses import dataclass

import geopandas as gpd
import shapely

from hcd_core.models.study_area import StudyArea

#: A tract is offered for a city when at least this share of its area is inside the city
#: limits (edge tracts that mostly lie in a neighbouring town are left out).
TRACT_MIN_SHARE = 0.5


@dataclass(frozen=True)
class CommunityPreset:
    key: str
    label: str
    city: str                     # StudyArea key of the parent city
    tracts: tuple[str, ...]       # 6-digit census tract codes, e.g. "003000" = tract 30
    source: str                   # where the definition comes from
    note: str = ""                # one line for the user, shown under the preset


PRESETS: dict[str, CommunityPreset] = {
    "syracuse_near_westside": CommunityPreset(
        key="syracuse_near_westside",
        label="Near Westside",
        city="syracuse_city",
        tracts=("003000", "003900", "004000"),
        source="Census tracts 30 and 39, which Statistical Atlas places in the Near "
               "Westside, plus tract 40, which lies between them and is not assigned to a "
               "single neighbourhood (checked 2026-11-04). About 6,600 residents. "
               "Neighbourhood lines do not follow tracts exactly; add or remove tracts.",
        note="Tracts only approximate the neighbourhood's real edges.",
    ),
}


def presets_for(city_key: str | None) -> list[CommunityPreset]:
    return [p for p in PRESETS.values() if p.city == city_key]


def tract_label(tract: str) -> str:
    """'003000' → '30', '002901' → '29.01' (how the Census Bureau writes tract names)."""
    t = str(tract).zfill(6)
    whole, frac = int(t[:4]), t[4:]
    return f"{whole}" if frac == "00" else f"{whole}.{frac}"


def _tract_codes(dem: gpd.GeoDataFrame):
    if "tract" in dem:
        return dem["tract"].astype(str).str.zfill(6)
    if "GEOID" in dem:  # 12-digit block-group GEOID: state(2) county(3) tract(6) bg(1)
        return dem["GEOID"].astype(str).str[5:11]
    raise ValueError("demographics layer needs a 'tract' or block-group 'GEOID' column")


def census_tracts(demographics: gpd.GeoDataFrame, city_wgs84, crs: str,
                  min_share: float = TRACT_MIN_SHARE) -> gpd.GeoDataFrame:
    """Census tracts of a city, dissolved from its block groups and clipped to the city.

    Columns: ``tract`` (6-digit code), ``name`` ("Tract 30"), ``population`` (block-group
    totals, apportioned by area for the part inside the city), ``n_block_groups``,
    ``area_km2`` (inside the city), ``share_in_city``. Sorted by tract code, in ``crs``.
    """
    d = demographics.to_crs(crs).copy()
    d["tract"] = _tract_codes(d)
    city = gpd.GeoSeries([city_wgs84], crs="EPSG:4326").to_crs(crs).iloc[0]
    full = d.area.replace(0, math.nan)
    d["geometry"] = d.geometry.make_valid().intersection(city)
    pop = d["pop_total"].fillna(0) if "pop_total" in d else 0
    d["_pop"] = pop * (d.area / full).fillna(0)
    d["_full"] = full
    g = d.dissolve("tract", aggfunc={"_pop": "sum", "_full": "sum", "GEOID": "count"}
                   if "GEOID" in d else {"_pop": "sum", "_full": "sum"}).reset_index()
    g["share_in_city"] = (g.area / g["_full"]).round(3)
    g = g[g["share_in_city"] >= min_share].copy()
    g["name"] = "Tract " + g["tract"].map(tract_label)
    g["population"] = g["_pop"].round().astype(int)
    g["n_block_groups"] = g["GEOID"].astype(int) if "GEOID" in g else 0
    g["area_km2"] = (g.area / 1e6).round(2)
    g["geometry"] = g.geometry.buffer(0)
    cols = ["tract", "name", "population", "n_block_groups", "area_km2", "share_in_city"]
    return gpd.GeoDataFrame(g[cols], geometry=g.geometry, crs=crs).sort_values(
        "tract").reset_index(drop=True)


def community_area(city: StudyArea, geom, geom_crs: str, *, key: str, label: str
                   ) -> StudyArea:
    """A study area cut from ``city``: ``geom`` (in ``geom_crs``) clipped to the city."""
    g = gpd.GeoSeries([shapely.make_valid(geom)], crs=geom_crs).to_crs(city.analysis_crs)
    limits = gpd.GeoSeries([city.polygon], crs="EPSG:4326").to_crs(city.analysis_crs)
    inside = g.iloc[0].intersection(limits.iloc[0])
    if inside.is_empty or inside.area < 1.0:
        raise ValueError("the community does not overlap the city")
    # drop slivers left by tract edges that run along the city line
    inside = shapely.make_valid(inside.buffer(0.5).buffer(-0.5))
    c = inside.centroid
    centre = gpd.GeoSeries([c], crs=city.analysis_crs).to_crs("EPSG:4326").iloc[0]
    wgs = gpd.GeoSeries([inside], crs=city.analysis_crs).to_crs("EPSG:4326").iloc[0]
    return dataclasses.replace(
        city, key=key, label=label, lon=round(centre.x, 5), lat=round(centre.y, 5),
        radius_m=round(math.sqrt(inside.area / math.pi)), aliases=(), boundary_file=None,
        boundary_geom=wgs, parent=city.key)


def community_from_tracts(city: StudyArea, tracts: gpd.GeoDataFrame,
                          selected: Sequence[str], label: str | None = None) -> StudyArea:
    """Union of the ``selected`` tract codes (rows of ``census_tracts``) as a community."""
    sel = sorted({str(t).zfill(6) for t in selected})
    rows = tracts[tracts["tract"].isin(sel)]
    missing = sorted(set(sel) - set(rows["tract"]))
    if missing:
        raise ValueError(f"tract(s) not in this city: {', '.join(map(tract_label, missing))}")
    if not len(rows):
        raise ValueError("choose at least one census tract")
    names = ", ".join(tract_label(t) for t in sel)
    city_name = city.label.split(" — ")[0]
    label = label or f"{city_name} — tract{'s' if len(sel) > 1 else ''} {names}"
    key = f"{city.key}__tracts_{'_'.join(sel)}"
    return community_area(city, shapely.union_all(rows.geometry.to_numpy()), tracts.crs.to_string(),
                          key=key, label=label)
