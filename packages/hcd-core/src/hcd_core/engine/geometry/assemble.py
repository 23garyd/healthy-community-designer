"""Assemble adjacent acquirable parcels into candidate sites (SOW §4.6 step 2, ported
from spike 001).

Adjacent parcels are unioned after closing survey slivers (``SLIVER_M``) and the result
is shrunk back, so site areas are not inflated by the buffer. Streets are wider than the
sliver gap, so parcels across a street stay separate sites.
"""
from __future__ import annotations

import geopandas as gpd
import numpy as np

from hcd_core.params import MIN_PARK_HA, NEIGHBOURHOOD_PARK_HA, POCKET_PARK_HA, SLIVER_M


def assemble_sites(parcels: gpd.GeoDataFrame, crs: str, sliver_m: float = SLIVER_M
                   ) -> gpd.GeoDataFrame:
    """Contiguous runs of ``is_acquirable`` parcels → sites (in ``crs``), largest first.

    Columns: site_id, area_ha, n_parcels, parcel_ids, n_public, compactness
    (Polsby–Popper, 1 = circle), meets_min_park (≥ MIN_PARK_HA).
    """
    cols = ["site_id", "area_ha", "n_parcels", "parcel_ids", "n_public", "compactness",
            "meets_min_park"]
    acq = parcels[parcels["is_acquirable"].fillna(False).astype(bool)].to_crs(crs)
    if len(acq) == 0:
        return gpd.GeoDataFrame(columns=cols, geometry=[], crs=crs)
    merged = acq.buffer(sliver_m, join_style="mitre").union_all()
    parts = list(getattr(merged, "geoms", [merged]))
    sites = gpd.GeoDataFrame(geometry=[g.buffer(-sliver_m, join_style="mitre") for g in parts],
                             crs=crs)
    sites = sites[~sites.is_empty & (sites.area > 0)].reset_index(drop=True)

    # parcel → site by representative point (robust to the shrink step)
    pts = gpd.GeoDataFrame(acq[["parcel_id", "owner_is_public"]],
                           geometry=acq.representative_point(), crs=crs)
    j = gpd.sjoin(pts, sites, predicate="within", how="inner")
    grp = j.groupby("index_right")
    sites["n_parcels"] = grp.size().reindex(sites.index, fill_value=0).astype(int)
    sites["parcel_ids"] = grp["parcel_id"].agg(lambda s: ";".join(map(str, s))).reindex(
        sites.index, fill_value="")
    sites["n_public"] = grp["owner_is_public"].sum().reindex(sites.index, fill_value=0
                                                             ).astype(int)
    sites["area_ha"] = sites.area / 1e4
    sites["compactness"] = 4 * np.pi * sites.area / sites.length**2
    sites["meets_min_park"] = sites["area_ha"] >= MIN_PARK_HA
    sites = sites.sort_values("area_ha", ascending=False).reset_index(drop=True)
    sites["site_id"] = [f"S{i + 1:03d}" for i in range(len(sites))]
    return sites[[*cols, "geometry"]]


def summarise_sites(sites: gpd.GeoDataFrame) -> dict:
    a = sites["area_ha"] if len(sites) else gpd.pd.Series(dtype=float)
    big = sites[sites["meets_min_park"]] if len(sites) else sites
    return {
        "n_sites": len(sites),
        f"n_ge_{POCKET_PARK_HA:g}ha": int((a >= POCKET_PARK_HA).sum()),
        f"n_ge_{MIN_PARK_HA:g}ha (min park)": int((a >= MIN_PARK_HA).sum()),
        f"n_ge_{NEIGHBOURHOOD_PARK_HA:g}ha": int((a >= NEIGHBOURHOOD_PARK_HA).sum()),
        f"ha_in_sites_ge_{MIN_PARK_HA:g}ha": round(float(big["area_ha"].sum()), 2),
        "largest_ha": round(float(a.max()), 2) if len(a) else 0.0,
        "median_compactness_ge_min": round(float(big["compactness"].median()), 2)
        if len(big) else None,
    }
