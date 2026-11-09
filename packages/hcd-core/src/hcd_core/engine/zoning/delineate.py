"""Delineate, validate and select greenspace zones.

Pipeline (each step is a pure function of GeoDataFrames in one metric CRS):

1. **suitable**  — suitability polygons with score ≥ threshold (see ``suitability.py``)
2. **eligible**  — parcels whose zoning district is allowed (and, optionally, that are
                   acquirable under criterion 4), sliver-closed like ``assemble_sites``
3. **carve**     — suitable ∩ eligible − (buildings + setback) − existing parks
                   − (street right-of-way + road setback)
4. **clean**     — morphological opening (removes necks/slivers), drop noise, fill
                   pinholes, simplify
4b. **absorb**   — merge zones below the minimum size into a larger neighbour across a
                   small gap of eligible land — never across a street
5. **attribute** — area, score, zoning, parcels, compactness, width, distance to park
6. **validate**  — the hard gate (SOW §4.6): every rule recorded per zone
7. **select**    — rank valid zones and fill the target; the rest are alternates

``validate_zones`` is public so hand-edited zones can be re-checked against the same
rules the generator used.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

from hcd_core.engine.zoning.suitability import zonal_mean
from hcd_core.params import MIN_PARK_HA, SLIVER_M

ZONE_COLUMNS = [
    "zone_id", "status", "rank", "area_ha", "score", "zoning", "zoning_mix", "n_parcels",
    "n_public", "parcel_ids", "n_absorbed", "compactness", "min_width_ok", "dist_to_park_m",
    "valid", "issues",
]


@dataclass
class ZoneParams:
    # suitability
    threshold: float = 0.6
    # land eligibility
    eligible_districts: tuple[str, ...] | None = None   # None = every district
    acquirable_only: bool = True
    public_only: bool = False   # only publicly owned parcels (city, county, state, land bank)
    # constraints
    building_setback_m: float = 3.0
    #: distance kept from the street right-of-way line (the parcel edges that face a
    #: street). Provisional default — to confirm with Prof. Xun.
    road_setback_m: float = 3.0
    exclude_existing_parks: bool = True
    # cleaning
    smooth_m: float = 4.0          # opening radius; removes necks narrower than 2×
    drop_below_ha: float = 0.05    # noise floor, removed silently
    simplify_m: float = 0.5
    #: zones below ``min_zone_ha`` are merged into a larger zone at most this far away,
    #: across eligible land only and never across a street; 0 = off
    absorb_gap_m: float = 10.0
    # validation gate
    min_zone_ha: float = MIN_PARK_HA
    min_width_m: float = 15.0
    min_compactness: float = 0.15
    max_building_overlap_m2: float = 1.0
    max_park_overlap_frac: float = 0.05
    # selection
    target_ha: float | None = None

    def to_dict(self) -> dict:
        d = asdict(self)
        d["eligible_districts"] = list(self.eligible_districts or [])
        return d


@dataclass
class ZoneResult:
    zones: gpd.GeoDataFrame
    summary: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------- helpers
def _union(geoms) -> shapely.Geometry:
    geoms = [g for g in geoms if g is not None and not g.is_empty]
    return shapely.union_all(geoms) if geoms else shapely.GeometryCollection()


def _parts(geom) -> list:
    if geom is None or geom.is_empty:
        return []
    if geom.geom_type == "GeometryCollection":
        geom = _union([g for g in geom.geoms if g.geom_type in ("Polygon", "MultiPolygon")])
    return [g for g in getattr(geom, "geoms", [geom]) if g.geom_type == "Polygon"]


def _fill_pinholes(poly, min_hole_m2: float):
    holes = [h for h in poly.interiors if shapely.Polygon(h).area >= min_hole_m2]
    return shapely.Polygon(poly.exterior, holes)


class _RightOfWay:
    """Street right-of-way near a geometry: the space between parcels.

    In a parcel fabric, streets are the land that belongs to no parcel, so "the parcel
    edges that face a street" are exactly the edges of this space. Gaps narrower than
    ``2 × SLIVER_M`` between parcels are survey slivers, not streets, and are closed.
    Only land inside ``within`` (the study area) can be right-of-way: beyond it there are
    no parcels in the package, which would otherwise look like a street.
    """

    def __init__(self, parcels: gpd.GeoDataFrame | None, within=None):
        geoms = [] if parcels is None or not len(parcels) else \
            parcels.geometry.make_valid().buffer(SLIVER_M, join_style="mitre").to_numpy()
        self.parcels = _Local(geoms)
        self.within = within
        if within is not None:
            shapely.prepare(within)

    def near(self, g, pad: float) -> shapely.Geometry:
        if self.parcels.tree is None or g is None or g.is_empty:
            return shapely.GeometryCollection()
        box = shapely.box(*g.bounds).buffer(pad + 2 * SLIVER_M, join_style="mitre")
        if self.within is not None:
            box = box.intersection(self.within)
        taken = self.parcels.near(box)
        if not taken.is_empty:
            taken = taken.buffer(-SLIVER_M, join_style="mitre")
        return box.difference(taken)

    def block(self, g, setback_m: float) -> shapely.Geometry:
        """Right-of-way plus the setback band, near ``g``."""
        row = self.near(g, setback_m)
        return row.buffer(setback_m) if setback_m > 0 and not row.is_empty else row


def eligible_parcels(parcels: gpd.GeoDataFrame, p: ZoneParams) -> gpd.GeoDataFrame:
    m = pd.Series(True, index=parcels.index)
    if p.acquirable_only and "is_acquirable" in parcels:
        m &= parcels["is_acquirable"].fillna(False).astype(bool)
    if p.public_only and "owner_is_public" in parcels:
        m &= parcels["owner_is_public"].fillna(False).astype(bool)
    if p.eligible_districts is not None and "zoning" in parcels:
        m &= parcels["zoning"].isin(list(p.eligible_districts))
    return parcels[m]


# ------------------------------------------------------------------------- pipeline
def delineate_zones(suitable: gpd.GeoDataFrame, parcels: gpd.GeoDataFrame,
                    buildings: gpd.GeoDataFrame | None, parks: gpd.GeoDataFrame | None,
                    crs: str, params: ZoneParams | None = None,
                    study_area=None) -> ZoneResult:
    """Run steps 2–7. ``suitable`` comes from ``suitability_from_raster/_polygons``."""
    p = params or ZoneParams()
    parcels = parcels.to_crs(crs)
    bld = buildings.to_crs(crs) if buildings is not None and len(buildings) else None
    prk = _baseline_parks(parks, crs)

    # 2. eligible land (sliver-closed so neighbouring lots form one surface)
    elig = eligible_parcels(parcels, p)
    land = _union(elig.geometry.buffer(SLIVER_M, join_style="mitre"))
    land = land.buffer(-SLIVER_M, join_style="mitre") if not land.is_empty else land
    sa = gpd.GeoSeries([study_area], crs="EPSG:4326").to_crs(crs).iloc[0] \
        if study_area is not None else None
    if sa is not None and not land.is_empty:
        land = land.intersection(sa)
    row = _RightOfWay(parcels, sa)

    # 3. carve: suitable ∩ land − blocked. Blockers are indexed, never unioned citywide:
    #    each piece is differenced only against the buildings/parks that touch it.
    blockers = []
    if bld is not None:
        blockers.extend(bld.geometry.buffer(max(p.building_setback_m, 0.0)).to_numpy())
    if p.exclude_existing_parks and prk is not None:
        blockers.extend(prk.geometry.make_valid().to_numpy())
    blk = _Local(blockers)
    lnd = _Local(_parts(land))
    if len(suitable) and not land.is_empty:
        surface = _union(suitable.geometry).intersection(land)
    else:
        surface = shapely.GeometryCollection()

    # 4. clean (opening, pinholes, simplify) per piece — then re-apply the hard limits,
    #    because smoothing and simplification can push an edge back over a building or
    #    parcel line
    polys = []
    floor = p.drop_below_ha * 1e4

    def blocked(g):
        b = blk.near(g)
        if p.road_setback_m > 0:
            b = _union([b, row.block(g, p.road_setback_m)])
        return b

    for piece in _parts(surface):
        piece = piece.difference(blocked(piece))
        if not piece.is_empty and p.smooth_m > 0:
            piece = piece.buffer(-p.smooth_m, join_style="round").buffer(
                p.smooth_m, join_style="round")
        for g in _parts(piece):
            if g.area < floor:
                continue
            g = _fill_pinholes(g, min_hole_m2=50.0).simplify(p.simplify_m)
            g = shapely.make_valid(g)
            g = g.intersection(lnd.near(g)).difference(blocked(g))
            polys.extend(x for x in _parts(g) if x.area >= floor)

    # 4b. absorb zones that are too small into a larger neighbour
    absorbed = [0] * len(polys)
    if p.absorb_gap_m > 0:
        polys, absorbed = absorb_small_zones(polys, p.min_zone_ha * 1e4, p.absorb_gap_m,
                                             land=lnd, blocked=blocked, floor_m2=floor)
    zones = gpd.GeoDataFrame({"n_absorbed": absorbed}, geometry=polys, crs=crs)

    # 5. attribute
    zones = attribute_zones(zones, suitable, parcels, prk)
    # 6. validate
    zones = validate_zones(zones, p, buildings=bld, parks=prk, study_area=study_area,
                           crs=crs, eligible_districts=p.eligible_districts, parcels=parcels,
                           right_of_way=row)
    # 7. select
    zones = select_to_target(zones, p.target_ha)
    summary = summarise(zones, prk, p)
    return ZoneResult(zones=zones, summary=summary)


def absorb_small_zones(polys: list, min_m2: float, gap_m: float, *, land: _Local,
                       blocked, floor_m2: float = 0.0) -> tuple[list, list[int]]:
    """Merge each zone smaller than ``min_m2`` into the nearest larger zone at most
    ``gap_m`` away.

    The two are joined by a bridge (a morphological closing of the pair, kept only where
    it lies within ``gap_m`` of both). The bridge may use eligible ``land`` only, minus
    ``blocked(g)`` — buildings with their setback and the street right-of-way with the
    road setback — so a zone is **never merged across a street**. If the bridge does not
    connect the two (a building or street is in the way), the zone stays as it was and
    the gate rejects it as too small.

    Returns the new list of polygons and, for each, how many small zones it absorbed.
    """
    polys = list(polys)
    count = [0] * len(polys)
    alive = [True] * len(polys)
    small = sorted((i for i, g in enumerate(polys) if g.area < min_m2),
                   key=lambda i: -polys[i].area)
    for i in small:
        if not alive[i]:
            continue
        a = polys[i]
        reach = a.buffer(gap_m)
        cands = [j for j, g in enumerate(polys)
                 if alive[j] and j != i and g.area >= min_m2 and g.intersects(reach)]
        for j in sorted(cands, key=lambda j: (a.distance(polys[j]), -polys[j].area)):
            merged = _bridge(a, polys[j], gap_m, land, blocked, floor_m2)
            if merged is not None:
                polys[j] = merged
                count[j] += 1 + count[i]
                alive[i] = False
                break
    keep = [k for k in range(len(polys)) if alive[k]]
    return [polys[k] for k in keep], [count[k] for k in keep]


def _bridge(a, b, gap_m: float, land: _Local, blocked, floor_m2: float):
    """``a`` ∪ ``b`` joined across a gap of at most ``gap_m``, or None."""
    pair = a.union(b)
    r = gap_m / 2 + 0.01
    closed = pair.buffer(r, join_style="round").buffer(-r, join_style="round")
    bridge = closed.difference(pair)
    if bridge.is_empty:
        return None
    # only the connection itself, not every notch of the larger zone
    bridge = bridge.intersection(a.buffer(gap_m)).intersection(b.buffer(gap_m))
    bridge = bridge.intersection(land.near(closed)).difference(blocked(closed))
    merged = shapely.make_valid(pair.union(bridge))
    parts = [x for x in _parts(merged) if x.area >= max(floor_m2, 1.0)]
    if len(parts) == 1 and parts[0].intersects(a) and parts[0].intersects(b):
        return parts[0]
    return None


def _baseline_parks(parks, crs):
    if parks is None or len(parks) == 0:
        return None
    prk = parks.to_crs(crs)
    if "is_baseline" in prk:
        prk = prk[prk["is_baseline"].fillna(False).astype(bool)]
    return prk


def attribute_zones(zones: gpd.GeoDataFrame, suitable: gpd.GeoDataFrame | None,
                    parcels: gpd.GeoDataFrame | None, parks: gpd.GeoDataFrame | None
                    ) -> gpd.GeoDataFrame:
    z = zones.copy()
    if len(z) == 0:
        for c in ZONE_COLUMNS:
            z[c] = pd.Series(dtype=object)
        return z[[*ZONE_COLUMNS, "geometry"]]
    z["area_ha"] = z.area / 1e4
    z["compactness"] = 4 * np.pi * z.area / z.length ** 2

    # score: cell centres (raster input) or area-weighted overlay (polygon input)
    if suitable is not None and len(suitable):
        if "weights" in suitable.attrs:
            z["score"] = _overlay_mean(z, suitable)
        else:
            z["score"] = zonal_mean(z.geometry, suitable.attrs.get("cells",
                                    (np.empty(0),) * 3))
    else:
        z["score"] = np.nan

    # parcels & zoning by overlap area
    z["zoning"], z["zoning_mix"], z["n_parcels"], z["n_public"], z["parcel_ids"] = (
        None, "", 0, 0, "")
    if "n_absorbed" not in z:
        z["n_absorbed"] = 0
    if parcels is not None and len(parcels):
        cols = [c for c in ("parcel_id", "zoning", "owner_is_public") if c in parcels]
        ov = gpd.overlay(z[["geometry"]].reset_index(names="_z"),
                         parcels[[*cols, "geometry"]], how="intersection", keep_geom_type=True)
        ov["_a"] = ov.area
        ov = ov[ov["_a"] > 1.0]
        for zi, grp in ov.groupby("_z"):
            if "zoning" in grp:
                by = grp.groupby(grp["zoning"].fillna("unknown"))["_a"].sum().sort_values(
                    ascending=False)
                z.at[zi, "zoning"] = by.index[0]
                z.at[zi, "zoning_mix"] = ", ".join(
                    f"{k} {100 * v / by.sum():.0f}%" for k, v in by.items()
                    if 100 * v / by.sum() >= 0.5)
            if "parcel_id" in grp:
                ids = grp["parcel_id"].astype(str).unique()
                z.at[zi, "n_parcels"] = len(ids)
                z.at[zi, "parcel_ids"] = ";".join(ids)
            if "owner_is_public" in grp:
                z.at[zi, "n_public"] = int(grp.drop_duplicates("parcel_id")[
                    "owner_is_public"].fillna(False).astype(bool).sum())

    # distance to nearest existing park
    if parks is not None and len(parks):
        pu = _union(parks.geometry)
        z["dist_to_park_m"] = z.geometry.distance(pu).round(0)
    else:
        z["dist_to_park_m"] = np.nan
    return z


def _overlay_mean(z, suitable):
    ov = gpd.overlay(z[["geometry"]].reset_index(names="_z"), suitable[["score", "geometry"]],
                     how="intersection", keep_geom_type=True)
    if len(ov) == 0:
        return np.nan
    ov["_a"] = ov.area
    ov["_w"] = ov["score"] * ov["_a"]
    g = ov.groupby("_z")[["_w", "_a"]].sum()
    return (g["_w"] / g["_a"]).reindex(z.index).to_numpy()


def validate_zones(zones: gpd.GeoDataFrame, params: ZoneParams | None = None, *,
                   buildings: gpd.GeoDataFrame | None = None,
                   parks: gpd.GeoDataFrame | None = None, study_area=None,
                   crs: str | None = None, eligible_districts=None,
                   parcels: gpd.GeoDataFrame | None = None,
                   right_of_way: _RightOfWay | None = None) -> gpd.GeoDataFrame:
    """The hard gate. Adds ``valid`` and ``issues``; recomputes geometry-derived fields
    so it can be run on hand-edited zones. With ``parcels`` (or a prepared
    ``right_of_way``) it also checks the road setback."""
    p = params or ZoneParams()
    z = zones.copy()
    if crs:
        z = z.to_crs(crs)
    if len(z) == 0:
        z["valid"], z["issues"], z["min_width_ok"] = [], [], []
        return z
    issues: list[list[str]] = [[] for _ in range(len(z))]
    geoms = z.geometry.to_numpy()

    valid_geom = shapely.is_valid(geoms)
    z["area_ha"] = z.area / 1e4
    z["compactness"] = (4 * np.pi * z.area / z.length.replace(0, np.nan) ** 2).fillna(0)
    half = p.min_width_m / 2
    width_ok = np.array([bool(g is not None and not g.is_empty
                              and not g.buffer(-half).is_empty) for g in geoms])
    z["min_width_ok"] = width_ok

    bld_t = _Overlap(buildings, z.crs)
    prk_t = _Overlap(parks, z.crs)
    sa_geom = None
    if study_area is not None:
        sa_geom = gpd.GeoSeries([study_area], crs="EPSG:4326").to_crs(z.crs).iloc[0]
        if right_of_way is None and parcels is not None and p.road_setback_m > 0:
            right_of_way = _RightOfWay(parcels.to_crs(z.crs), sa_geom)
        sa_geom = sa_geom.buffer(1.0)
        shapely.prepare(sa_geom)
    elif right_of_way is None and parcels is not None and p.road_setback_m > 0:
        right_of_way = _RightOfWay(parcels.to_crs(z.crs))
    # a hair under the setback, so zones carved at exactly the setback pass
    road_m = max(p.road_setback_m - 0.25, 0.0)

    for i, g in enumerate(geoms):
        iss = issues[i]
        if g is None or g.is_empty:
            iss.append("empty geometry")
            continue
        if not valid_geom[i]:
            iss.append("invalid geometry")
        if g.geom_type not in ("Polygon", "MultiPolygon"):
            iss.append("not a polygon")
        a = z["area_ha"].iat[i]
        if a < p.min_zone_ha:
            iss.append(f"too small ({a:.2f} < {p.min_zone_ha} ha)")
        if not width_ok[i]:
            iss.append(f"narrower than {p.min_width_m:g} m")
        if z["compactness"].iat[i] < p.min_compactness:
            iss.append(f"not compact ({z['compactness'].iat[i]:.2f})")
        ov = bld_t.area(g)
        if ov > p.max_building_overlap_m2:
            iss.append(f"overlaps buildings ({ov:.0f} m²)")
        ov = prk_t.area(g) / max(g.area, 1e-9)
        if ov > p.max_park_overlap_frac:
            iss.append(f"overlaps existing park ({100 * ov:.0f}%)")
        if right_of_way is not None and p.road_setback_m > 0:
            ov = g.intersection(right_of_way.block(g, road_m)).area
            if ov > p.max_building_overlap_m2:
                iss.append(f"within {p.road_setback_m:g} m of the street ({ov:.0f} m²)")
        if sa_geom is not None and not g.within(sa_geom):
            iss.append("outside study area")
        if eligible_districts is not None and "zoning" in z:
            zn = z["zoning"].iat[i]
            if zn is not None and zn not in eligible_districts:
                iss.append(f"zoning {zn} not eligible")

    # zones must not overlap each other (matters after hand edits)
    if len(z) > 1:
        tree = shapely.STRtree(geoms)
        for i, j in zip(*tree.query(geoms, predicate="intersects"), strict=True):
            if i < j and geoms[i].intersection(geoms[j]).area > 1.0:
                issues[i].append("overlaps another zone")
                issues[j].append("overlaps another zone")

    z["valid"] = [len(x) == 0 for x in issues]
    z["issues"] = ["; ".join(dict.fromkeys(x)) for x in issues]
    if "status" not in z:
        z["status"] = None
    return z


class _Local:
    """Spatially indexed geometries; ``near(g)`` = union of those intersecting g."""

    def __init__(self, geoms):
        self.geoms = np.asarray([x for x in geoms if x is not None and not x.is_empty],
                                dtype=object)
        self.tree = shapely.STRtree(self.geoms) if len(self.geoms) else None

    def near(self, g):
        if self.tree is None:
            return shapely.GeometryCollection()
        idx = self.tree.query(g, predicate="intersects")
        return _union(self.geoms[idx]) if len(idx) else shapely.GeometryCollection()


class _Overlap:
    """Overlap area against a layer via a spatial index (citywide layers are large)."""

    def __init__(self, gdf, crs):
        self.geoms = None
        if gdf is not None and len(gdf):
            self.geoms = gdf.to_crs(crs).geometry.make_valid().to_numpy()
            self.tree = shapely.STRtree(self.geoms)

    def area(self, g) -> float:
        if self.geoms is None:
            return 0.0
        idx = self.tree.query(g, predicate="intersects")
        if len(idx) == 0:
            return 0.0
        return float(g.intersection(_union(self.geoms[idx])).area)


def select_to_target(zones: gpd.GeoDataFrame, target_ha: float | None
                     ) -> gpd.GeoDataFrame:
    """Rank valid zones by score (then area) and fill ``target_ha``; with no target,
    every valid zone is proposed. Invalid zones are 'rejected'."""
    z = zones.copy()
    if len(z) == 0:
        return z.reindex(columns=[*ZONE_COLUMNS, "geometry"])
    sc = z["score"].fillna(0)
    order = np.lexsort((-z["area_ha"].to_numpy(), -sc.to_numpy()))
    z = z.iloc[order].reset_index(drop=True)
    # valid zones are Z01, Z02 … in rank order; gate failures are X001 … by area
    valid = z["valid"].astype(bool).to_numpy()
    z = pd.concat([z[valid], z[~valid].sort_values("area_ha", ascending=False)],
                  ignore_index=True)
    nv = int(valid.sum())
    z["zone_id"] = [f"Z{i + 1:02d}" if i < nv else f"X{i - nv + 1:03d}" for i in range(len(z))]
    status, rank, acc = [], [], 0.0
    r = 0
    for _, row in z.iterrows():
        if not row["valid"]:
            status.append("rejected")
            rank.append(None)
            continue
        r += 1
        rank.append(r)
        if target_ha is None or acc < target_ha:
            status.append("proposed")
            acc += row["area_ha"]
        else:
            status.append("alternate")
    z["status"], z["rank"] = status, pd.array(rank, dtype="Int64")
    z["area_ha"] = z["area_ha"].round(3)
    z["score"] = z["score"].astype(float).round(3)
    z["compactness"] = z["compactness"].round(2)
    return z[[*ZONE_COLUMNS, "geometry"]]


def summarise(zones: gpd.GeoDataFrame, parks, p: ZoneParams) -> dict:
    base = parks
    if base is not None and "in_study_area" in base:
        base = base[base["in_study_area"].fillna(False).astype(bool)]
    base_ha = float(_union(base.geometry).area / 1e4) if base is not None and len(base) else 0.0
    prop = zones[zones["status"] == "proposed"] if len(zones) else zones
    rej = zones[zones["status"] == "rejected"] if len(zones) else zones
    reasons: dict[str, int] = {}
    for s in rej.get("issues", []):
        for part in str(s).split("; "):
            key = part.split(" (")[0]
            reasons[key] = reasons.get(key, 0) + 1
    add = float(prop["area_ha"].sum()) if len(prop) else 0.0
    return {
        "n_zones": len(zones),
        "n_proposed": len(prop),
        "n_alternate": int((zones["status"] == "alternate").sum()) if len(zones) else 0,
        "n_rejected": len(rej),
        "proposed_ha": round(add, 2),
        "baseline_park_ha": round(base_ha, 2),
        "pct_increase": round(100 * add / base_ha, 1) if base_ha else None,
        "target_ha": p.target_ha,
        "target_met": (add >= p.target_ha) if p.target_ha else None,
        "rejection_reasons": reasons,
        "params": p.to_dict(),
    }
