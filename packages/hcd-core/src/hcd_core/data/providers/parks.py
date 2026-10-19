"""Existing parks — OSM (explicit definition) cross-checked against TPL ParkServe.

Backlog / decision 0004: the park definition is explicit and ``landuse=grass`` is not a
park. Both sources are returned (column ``source``); ``is_baseline`` marks the one used
for analysis, and the disagreement between them is written into provenance rather than
resolved by silently picking the larger.
"""
from __future__ import annotations

import logging

import geopandas as gpd
import pandas as pd
import shapely
from shapely.ops import polygonize, unary_union

from hcd_core.data.base import DataProvider, clip_to_area, empty_gdf, short_error
from hcd_core.data.http import arcgis_query, overpass, session
from hcd_core.data.provenance import Provenance
from hcd_core.models.study_area import StudyArea

log = logging.getLogger(__name__)

PARKSERVE = (
    "https://server7.tplgis.org/arcgis7/rest/services/ParkServe/ParkServe_Shareable/MapServer/0"
)
OSM_PARK_LEISURE = ("park", "garden", "nature_reserve", "recreation_ground", "playground")


def parks_query(bbox: tuple[float, float, float, float]) -> str:
    xmin, ymin, xmax, ymax = bbox
    tags = "|".join(OSM_PARK_LEISURE)
    b = f"({ymin},{xmin},{ymax},{xmax})"
    return (
        f"[out:json][timeout:180];\n(\n"
        f'  way["leisure"~"^({tags})$"]{b};\n'
        f'  relation["leisure"~"^({tags})$"]["type"="multipolygon"]{b};\n'
        f");\nout geom;"
    )


def _ring(pts: list[dict]):
    return shapely.LineString([(p["lon"], p["lat"]) for p in pts]) if len(pts) >= 2 else None


def osm_elements_to_polygons(js: dict) -> gpd.GeoDataFrame:
    rows = []
    for e in js.get("elements", []):
        tags = e.get("tags", {})
        geom = None
        if e["type"] == "way":
            pts = e.get("geometry", [])
            if len(pts) >= 4 and pts[0] == pts[-1]:
                geom = shapely.Polygon([(p["lon"], p["lat"]) for p in pts])
        elif e["type"] == "relation":
            outer = [_ring(m.get("geometry", [])) for m in e.get("members", [])
                     if m.get("role") == "outer"]
            inner = [_ring(m.get("geometry", [])) for m in e.get("members", [])
                     if m.get("role") == "inner"]
            o = unary_union(list(polygonize([g for g in outer if g is not None])))
            i = unary_union(list(polygonize([g for g in inner if g is not None])))
            geom = o.difference(i) if not i.is_empty else o
        if geom is None or geom.is_empty:
            continue
        if not geom.is_valid:
            geom = shapely.make_valid(geom)
        rows.append({"source_id": f"osm/{e['type']}/{e['id']}", "name": tags.get("name"),
                     "kind": tags.get("leisure"), "geometry": geom})
    if not rows:
        return empty_gdf()
    return gpd.GeoDataFrame(rows, crs="EPSG:4326")


def dissolved_ha(gdf: gpd.GeoDataFrame, crs: str) -> float:
    """Area of the union — playgrounds inside parks must not be double-counted."""
    if len(gdf) == 0:
        return 0.0
    return float(gdf.to_crs(crs).union_all().area / 1e4)


class ParksProvider(DataProvider):
    name = "parks"
    version = "1"

    #: Parks are fetched this far beyond the study circle: a park just outside still
    #: serves residents inside. 800 m = the 10-minute walk (criterion 1).
    MARGIN_M = 800.0

    def __init__(self, *args, baseline: str = "osm", margin_m: float = MARGIN_M, **kw):
        super().__init__(*args, **kw)
        if baseline not in ("osm", "parkserve"):
            raise ValueError(baseline)
        self.baseline = baseline
        self.margin_m = margin_m

    def params(self, sa: StudyArea) -> dict:
        return {"baseline": self.baseline, "leisure": OSM_PARK_LEISURE,
                "margin_m": self.margin_m}

    def _bbox(self, sa: StudyArea):
        return tuple(sa.buffered_polygon(self.margin_m).bounds)

    def _fetch_osm(self, sa: StudyArea) -> tuple[gpd.GeoDataFrame, str]:
        js, mirror = overpass(parks_query(self._bbox(sa)))
        return osm_elements_to_polygons(js), mirror

    def _fetch_parkserve(self, sa: StudyArea) -> gpd.GeoDataFrame:
        gdf, _ = arcgis_query(PARKSERVE, bbox=self._bbox(sa), page_size=1000, http=session())
        if len(gdf) == 0:
            return gdf
        name_col = next((c for c in ("Park_Name", "ParkName", "NAME", "Name") if c in gdf), None)
        oid = next((c for c in ("OBJECTID", "ParkID", "Park_ID") if c in gdf), None)
        return gpd.GeoDataFrame({
            "source_id": ("parkserve/" + gdf[oid].astype(str)) if oid else "parkserve/?",
            "name": gdf[name_col] if name_col else None,
            "kind": "park",
        }, index=gdf.index, geometry=gdf.geometry, crs="EPSG:4326")

    def _fetch(self, sa: StudyArea):
        prov = Provenance(
            layer=self.name,
            source=f"OSM leisure={{{','.join(OSM_PARK_LEISURE)}}} + TPL ParkServe",
            url=PARKSERVE,
            vintage="OSM live / ParkServe current",
            licence="OSM ODbL 1.0; ParkServe shareable terms",
            positional_accuracy_m=10.0,
        )
        parts, errors = {}, {}
        for src, fn in (("osm", lambda: self._fetch_osm(sa)[0]),
                        ("parkserve", lambda: self._fetch_parkserve(sa))):
            try:
                parts[src] = clip_to_area(fn(), sa, self.margin_m)
            except Exception as e:  # noqa: BLE001
                errors[src] = short_error(e)
                prov.note(f"{src} UNAVAILABLE — {errors[src]}")
        if not parts:
            raise RuntimeError(f"no park source available: {errors}")

        inside = sa.polygon
        ha = {s: dissolved_ha(clip_to_area(g, sa).clip(inside), sa.analysis_crs)
              for s, g in parts.items()}
        prov.note(f"fetched to {self.margin_m:g} m beyond the study area; areas below are "
                  "inside the study area only")
        for s, v in ha.items():
            prov.note(f"{s}: {len(parts[s])} polygons, {v:.2f} ha (dissolved)")
        if len(ha) == 2 and max(ha.values()) > 0:
            dis = 100 * abs(ha["osm"] - ha["parkserve"]) / max(ha.values())
            prov.note(f"OSM vs ParkServe disagreement {dis:.0f}%"
                      + (" — EXCEEDS 50% threshold" if dis > 50 else ""))

        baseline = self.baseline if self.baseline in parts else next(iter(parts))
        if baseline != self.baseline:
            prov.note(f"baseline fell back to {baseline} ({self.baseline} unavailable)")
        prov.note(f"baseline for analysis: {baseline}")

        frames = []
        for s, g in parts.items():
            if len(g):
                g = g.copy()
                g["source"] = s
                g["is_baseline"] = s == baseline
                frames.append(g)
        if not frames:
            return empty_gdf(), prov
        out = gpd.GeoDataFrame(pd.concat(frames, ignore_index=True), crs="EPSG:4326")
        out["area_m2"] = out.to_crs(sa.analysis_crs).area
        out["in_study_area"] = out.intersects(inside)
        out["positional_accuracy_m"] = prov.positional_accuracy_m
        return out, prov


def conflate_parks(osm: gpd.GeoDataFrame, official: gpd.GeoDataFrame, crs: str,
                   match_frac: float = 0.5, min_add_m2: float = 100.0,
                   tolerance_m: float = 2.0) -> tuple[gpd.GeoDataFrame, dict]:
    """Merge an official park inventory into OSM parks **without duplicate polygons**.

    OSM geometry is kept wherever it exists (traced from imagery, so it lines up with the
    basemap); official parcels only fill gaps:

    * an official polygon ≥ ``match_frac`` covered by OSM is a *match* — its name and class
      are copied onto the OSM feature(s) it overlaps, its own geometry is dropped;
    * otherwise only the part OSM does not already cover (beyond ``tolerance_m``) is added,
      if it is at least ``min_add_m2`` and not a sliver.

    Returns the merged frame (``source`` = osm | city) and counts for the quality report.
    """
    o = osm.to_crs(crs).copy()
    o["geometry"] = o.geometry.make_valid()
    off = official.to_crs(crs).copy()
    off["geometry"] = off.geometry.make_valid()
    if "official_name" not in o:
        o["official_name"] = None
    tree = shapely.STRtree(o.geometry.to_numpy())
    osm_cover = shapely.union_all(o.geometry.to_numpy()).buffer(tolerance_m) if len(o) \
        else shapely.GeometryCollection()
    name_col = next((c for c in ("NAME", "name") if c in off), None)
    kind_col = next((c for c in ("CLASSIFICA", "kind") if c in off), None)
    added, matched, dropped = [], 0, 0
    for _, r in off.iterrows():
        g = r.geometry
        if g is None or g.is_empty or g.area == 0:
            continue
        nm = str(r[name_col]).strip() if name_col and r[name_col] else None
        covered = g.intersection(osm_cover).area / g.area
        if covered >= match_frac:
            matched += 1
            for i in tree.query(g, predicate="intersects"):
                if o.iloc[i].geometry.intersection(g).area > 1.0 and nm:
                    j = o.index[i]
                    if not o.at[j, "official_name"]:
                        o.at[j, "official_name"] = nm
            continue
        rest = g.difference(osm_cover)
        parts = [p for p in getattr(rest, "geoms", [rest])
                 if p.geom_type == "Polygon" and p.area >= min_add_m2
                 and not p.buffer(-tolerance_m).is_empty]
        if not parts:
            dropped += 1
            continue
        added.append({"source_id": f"city/{r.get('TAX_ID', len(added))}", "name": nm,
                      "official_name": nm, "kind": r[kind_col] if kind_col else "park",
                      "source": "city", "is_baseline": True,
                      "geometry": shapely.union_all(parts)})
    out = o
    if added:
        out = pd.concat([o, gpd.GeoDataFrame(added, crs=crs)], ignore_index=True)
    out = gpd.GeoDataFrame(out, geometry="geometry", crs=crs)
    out["area_m2"] = out.area
    return out, {"official_matched_to_osm": matched, "official_added": len(added),
                 "official_dropped_as_sliver": dropped}
