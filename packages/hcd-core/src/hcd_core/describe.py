"""describe_community — the M1 exit capability (SOW §4.5 context & data tools).

Fetches every M1 layer for a study area and summarises the current community layout:
land use mix, buildings, walkable network, existing parks and (upper-bound) coverage,
demographics, and the criterion-4 acquisition picture. Layers that fail are reported as
explicit gaps, never filled with defaults (SOW §4.1 principle 5).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

import geopandas as gpd
import numpy as np
import pandas as pd

from hcd_core.data.base import DataProvider, LayerResult, short_error
from hcd_core.data.cache import DiskCache
from hcd_core.data.provenance import Provenance
from hcd_core.data.providers import (
    BuildingsProvider,
    DemographicsProvider,
    ParcelsProvider,
    ParksProvider,
    PedNetworkProvider,
)
from hcd_core.data.providers.acs import VULN_COLS
from hcd_core.engine.geometry.assemble import assemble_sites, summarise_sites
from hcd_core.models.study_area import StudyArea
from hcd_core.params import MIN_PARK_HA, WALK_M_EUCLIDEAN

log = logging.getLogger(__name__)



@dataclass
class CommunityProfile:
    study_area: dict
    layers: dict[str, dict] = field(default_factory=dict)
    gaps: list[dict] = field(default_factory=list)
    provenance: list[dict] = field(default_factory=list)
    caveats: list[str] = field(default_factory=list)
    #: raw layer results (not serialised) — for export to GeoPackage / QGIS
    results: dict[str, LayerResult] = field(default_factory=dict, repr=False)

    def to_dict(self) -> dict:
        return {"study_area": self.study_area, "layers": self.layers, "gaps": self.gaps,
                "caveats": self.caveats, "provenance": self.provenance}


def default_providers(cache: DiskCache | None = None, use_cache: bool = True) -> dict:
    cache = cache or DiskCache()
    b = BuildingsProvider(cache, use_cache)
    pk = ParksProvider(cache, use_cache)
    return {
        "buildings": b,
        "parks": pk,
        "parcels": ParcelsProvider(cache, use_cache, buildings=b, parks=pk),
        "ped_network": PedNetworkProvider(cache, use_cache),
        "demographics": DemographicsProvider(cache, use_cache),
    }


# ── land-use grouping by first digit of the use code ──────────────────────────────
_MA_GROUP = {"0": "mixed use", "1": "residential", "2": "open space", "3": "commercial",
             "4": "industrial", "5": "personal property", "6": "chapter land",
             "7": "chapter land", "8": "chapter land", "9": "exempt / public"}
_NY_GROUP = {"1": "agricultural", "2": "residential", "3": "vacant", "4": "commercial",
             "5": "recreation", "6": "community services", "7": "industrial",
             "8": "public services", "9": "wild / forest / parks"}


def land_use_mix(parcels: gpd.GeoDataFrame, backend: str) -> dict[str, float]:
    groups = _MA_GROUP if backend == "massgis" else _NY_GROUP
    code = parcels["use_code"].fillna("").astype(str).str.strip()
    # MassGIS codes are 3-digit with leading zero for mixed use (e.g. "013")
    first = code.str[0]
    g = first.map(groups).fillna("unknown")
    g = g.where(~parcels["is_vacant"], "vacant")
    area = parcels["area_m2"].groupby(g).sum()
    return {k: round(float(100 * v / area.sum()), 1) for k, v in area.sort_values(
        ascending=False).items()}


def summarise_parcels(r: LayerResult, sa: StudyArea) -> dict:
    p = r.gdf
    occ_known = p["is_occupied_housing"].notna().all()
    return {
        "n": len(p),
        "total_ha": round(float(p["area_m2"].sum() / 1e4), 1),
        "median_m2": round(float(p["area_m2"].median()), 0),
        "land_use_pct_area": land_use_mix(p, sa.parcel_backend),
        "n_public_owned": int(p["owner_is_public"].sum()),
        "n_vacant": int(p["is_vacant"].sum()),
        "n_occupied_housing": int(p["is_occupied_housing"].fillna(False).sum())
        if occ_known else None,
        "n_existing_park": int(p["is_existing_park"].fillna(False).sum())
        if p["is_existing_park"].notna().all() else None,
        "n_acquirable": int(p["is_acquirable"].sum()),
        "acquirable_ha": round(float(p.loc[p["is_acquirable"], "area_m2"].sum() / 1e4), 2),
        "n_review_candidates": int(p["is_review_candidate"].sum()),
        "assess_year": str(p["assess_year"].mode().iat[0]) if "assess_year" in p
        and p["assess_year"].notna().any() else None,
    }


def summarise_buildings(r: LayerResult, sa: StudyArea) -> dict:
    b = r.gdf
    fp = b.to_crs(sa.analysis_crs).area
    return {"n": len(b), "per_km2": round(len(b) / sa.area_km2, 0),
            "footprint_ha": round(float(fp.sum() / 1e4), 1),
            "footprint_pct_of_area": round(float(100 * fp.sum() / (sa.area_km2 * 1e6)), 1)}


def summarise_ped(r: LayerResult, sa: StudyArea) -> dict:
    e = r.gdf
    by = (e.groupby("highway")["length_m"].sum() / 1000).sort_values(ascending=False)
    return {"n_ways": len(e), "km": round(float(e["length_m"].sum() / 1000), 1),
            "km_by_highway": {k: round(float(v), 2) for k, v in by.head(8).items()}}


def summarise_parks(r: LayerResult, sa: StudyArea) -> dict:
    p = r.gdf
    base = p[p["is_baseline"]]
    inside = base.clip(sa.polygon) if len(base) else base
    ha = float(inside.to_crs(sa.analysis_crs).union_all().area / 1e4) if len(inside) else 0.0
    base = base[base.intersects(sa.polygon)]
    return {"baseline_source": base["source"].iat[0] if len(base) else None,
            "n": len(base), "ha": round(ha, 2),
            "pct_of_area": round(100 * ha / (sa.area_km2 * 100), 1),
            "named": sorted({n for n in base["name"].dropna()})[:15]}


def summarise_demographics(r: LayerResult) -> dict:
    d = r.gdf
    out = {"n_block_groups": len(d), "acs_year": int(d["acs_year"].iat[0]),
           "pop_total_intersecting_bgs": int(d["pop_total"].sum())}
    w = d["pop_total"].fillna(0)
    for c in VULN_COLS:
        m = d[c].notna() & (w > 0)
        out[f"{c}_popweighted"] = round(float(np.average(d.loc[m, c], weights=w[m])), 1) \
            if m.any() else None
    return out


def park_coverage(parks: gpd.GeoDataFrame, dem: gpd.GeoDataFrame, sa: StudyArea,
                  min_park_ha: float = MIN_PARK_HA) -> dict:
    """Share of population within 400 m (Euclidean) of a baseline park of at least
    ``min_park_ha`` (decision 0007) — an UPPER BOUND. Any-size coverage is reported too.

    Population is apportioned by area within each block group (clipped to the study
    area), so a block group half inside the circle counts half its residents. Parks are
    taken from the provider's margin beyond the circle, so residents near the edge are
    credited with parks just outside it. (Spike 001 did neither: it counted whole block
    groups — ~half their area outside the circle, where no parks were fetched — which
    understated coverage. See docs/decisions/0004 addendum.)
    """
    base = parks[parks["is_baseline"].astype(bool)].to_crs(sa.analysis_crs)
    # Dissolve first: a park mapped as several touching polygons counts at full size.
    parts = list(getattr(u := base.union_all(), "geoms", [u])) if len(base) else []
    dissolved = gpd.GeoSeries(parts, crs=sa.analysis_crs)
    # tolerance: reprojection leaves a 0.5 ha park a hair under 0.5 ha (float noise)
    big = dissolved[dissolved.area >= min_park_ha * 1e4 * (1 - 1e-6)]
    D = dem.to_crs(sa.analysis_crs).copy()
    circle = gpd.GeoSeries([sa.polygon], crs="EPSG:4326").to_crs(sa.analysis_crs).iloc[0]
    full_area = D.area
    D["geometry"] = D.intersection(circle)
    D["pop_in_area"] = D["pop_total"].fillna(0) * (D.area / full_area.replace(0, np.nan))
    pop = float(D["pop_in_area"].sum())

    def served_pop(parks_geoms: gpd.GeoSeries) -> float:
        if len(parks_geoms) == 0:
            return 0.0
        served = parks_geoms.buffer(WALK_M_EUCLIDEAN).union_all()
        frac = D.geometry.apply(lambda g: g.intersection(served).area / g.area
                                if g.area else 0.0)
        return float((D["pop_in_area"] * frac).sum())

    srv_min, srv_any = served_pop(big), served_pop(dissolved)
    pct = (lambda x: round(100 * x / pop, 1) if pop else None)
    return {"method": f"Euclidean {WALK_M_EUCLIDEAN} m buffer — upper bound ('at best')",
            "min_park_ha": min_park_ha,
            "pop_in_study_area": round(pop),
            "pop_within_400m": round(srv_min),
            "pct_within_400m_at_best": pct(srv_min),
            "pop_outside_400m_at_least": round(pop - srv_min),
            "pct_within_400m_any_size": pct(srv_any)}


def describe_community(sa: StudyArea, providers: dict[str, DataProvider] | None = None
                       ) -> CommunityProfile:
    providers = providers or default_providers()
    prof = CommunityProfile(study_area={
        "key": sa.key, "label": sa.label, "centre": [sa.lon, sa.lat],
        "radius_m": sa.radius_m, "area_km2": round(sa.area_km2, 2), "crs": sa.analysis_crs})
    results = prof.results
    for name, prov in providers.items():
        try:
            results[name] = prov.fetch(sa)
            prof.provenance.append(results[name].provenance.to_dict())
            if len(results[name].data) == 0:
                prof.gaps.append({"layer": name, "reason": "source returned no features"})
        except Exception as e:  # noqa: BLE001 — every failure becomes a visible gap
            log.warning("%s failed: %s", name, e)
            prof.gaps.append({"layer": name, "reason": short_error(e)})

    summarisers = {
        "parcels": lambda r: summarise_parcels(r, sa),
        "buildings": lambda r: summarise_buildings(r, sa),
        "ped_network": lambda r: summarise_ped(r, sa),
        "parks": lambda r: summarise_parks(r, sa),
        "demographics": summarise_demographics,
    }
    for name, r in results.items():
        if len(r.data) and name in summarisers:
            try:
                prof.layers[name] = summarisers[name](r)
            except Exception as e:  # noqa: BLE001
                prof.gaps.append({"layer": name, "reason": f"summary failed: {e}"})

    p = results.get("parcels")
    if p is not None and len(p.data):
        try:
            sites = assemble_sites(p.gdf, sa.analysis_crs).to_crs("EPSG:4326")
            prov = Provenance(layer="sites", source="hcd-core assemble_sites (derived)",
                              url="", vintage="derived from parcels",
                              licence="derived", positional_accuracy_m=p.provenance
                              .positional_accuracy_m, n_features=len(sites),
                              study_area=sa.key)
            prov.note(f"acquirable parcels unioned with sliver gap; min park {MIN_PARK_HA} ha")
            results["sites"] = LayerResult(sites, prov)
            prof.layers["sites"] = summarise_sites(sites)
        except Exception as e:  # noqa: BLE001
            prof.gaps.append({"layer": "sites", "reason": short_error(e)})

    if all(k in results and len(results[k].data) for k in ("parks", "demographics")):
        prof.layers["park_access"] = park_coverage(
            results["parks"].gdf, results["demographics"].gdf, sa)
    else:
        prof.gaps.append({"layer": "park_access", "reason": "needs parks and demographics"})

    p = results.get("parcels")
    if p is not None and len(p.data) and (p.gdf["is_built"].isna().any()
                                           or p.gdf["is_existing_park"].isna().any()):
        prof.caveats.append("Occupancy or existing-park status unknown — acquirable counts "
                            "are fail-closed (zero where buildings/parks were unavailable).")
    prof.caveats.append("Park access uses Euclidean buffers: an upper bound until M2 "
                        "network walk-sheds. Quote as 'at best'.")
    prof.caveats.append("Planning-level screening data, not survey-grade. See "
                        "positional_accuracy_m per layer in provenance.")
    return prof


def profile_to_frame(prof: CommunityProfile) -> pd.DataFrame:
    """Flat key/value view, handy for CSV export and tests."""
    rows = []
    for layer, d in prof.layers.items():
        for k, v in d.items():
            rows.append({"layer": layer, "metric": k, "value": v})
    return pd.DataFrame(rows)
