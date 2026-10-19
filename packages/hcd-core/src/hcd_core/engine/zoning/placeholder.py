"""PLACEHOLDER suitability surface — stands in for Prof. Xun's scoring project.

Not a criterion. It exists so the UI and the delineation engine can be exercised end to
end before the real raster arrives. Swap it out by pointing the plugin at the delivered
raster/polygons; nothing downstream changes.

v2 (urban-first): a site scores high when many people who currently have NO park within a
short walk live close to it — so dense, under-served neighbourhoods win and empty land on
the city fringe does not.

score = 0.55 · unserved_nearby + 0.25 · need + 0.20 · urban, lightly smoothed, in [0, 1]
  unserved_nearby = residents within `walk_m` (400 m) of the cell who live more than
                    `walk_m` from a baseline park ≥ MIN_PARK_HA. Residents are placed on
                    building footprints inside their block group (dasymetric), so empty
                    land holds nobody. Scaled by the 99th percentile.
  need            = mean of block-group % poverty and % households without a vehicle
  urban           = building-footprint cover within ~200 m, scaled by the 95th percentile

v1 (park gap 0.6 + need 0.4) rewarded distance from parks, which is largest at the city
edge, and is kept as ``method="gap"``.
"""
from __future__ import annotations

import geopandas as gpd
import numpy as np
import shapely

from hcd_core.engine.zoning.suitability import Raster
from hcd_core.params import MIN_PARK_HA

PLACEHOLDER_NOTE = ("PLACEHOLDER suitability (0.55 unserved residents nearby + 0.25 need + "
                    "0.20 urban density). Replace with the scoring project's raster.")


def _disk_sum(a: np.ndarray, r_cells: int) -> np.ndarray:
    """Sum of ``a`` within a disk of radius ``r_cells`` around every cell (FFT)."""
    yy, xx = np.mgrid[-r_cells:r_cells + 1, -r_cells:r_cells + 1]
    k = (xx ** 2 + yy ** 2 <= r_cells ** 2).astype(float)
    sh = (a.shape[0] + k.shape[0] - 1, a.shape[1] + k.shape[1] - 1)
    f = np.fft.irfft2(np.fft.rfft2(a, sh) * np.fft.rfft2(k, sh), sh)
    return f[r_cells:r_cells + a.shape[0], r_cells:r_cells + a.shape[1]]


def _box_smooth(a: np.ndarray, k: int) -> np.ndarray:
    if k <= 1:
        return a
    pad = k // 2
    p = np.pad(np.nan_to_num(a, nan=0.0), pad, mode="edge")
    c = np.cumsum(np.cumsum(p, 0), 1)
    c = np.pad(c, ((1, 0), (1, 0)))
    s = c[k:, k:] - c[:-k, k:] - c[k:, :-k] + c[:-k, :-k]
    out = s / (k * k)
    return out[: a.shape[0], : a.shape[1]]


def placeholder_suitability(study_area_wgs84, parks: gpd.GeoDataFrame,
                            demographics: gpd.GeoDataFrame, crs: str,
                            cell_m: float = 10.0, gap_scale_m: float = 800.0,
                            buildings: gpd.GeoDataFrame | None = None,
                            walk_m: float = 400.0, method: str = "urban") -> Raster:
    area = gpd.GeoSeries([study_area_wgs84], crs="EPSG:4326").to_crs(crs).iloc[0]
    xmin, ymin, xmax, ymax = area.bounds
    xmin, ymin = np.floor(xmin / cell_m) * cell_m, np.floor(ymin / cell_m) * cell_m
    nx, ny = int(np.ceil((xmax - xmin) / cell_m)), int(np.ceil((ymax - ymin) / cell_m))
    ymax = ymin + ny * cell_m
    cx = xmin + (np.arange(nx) + 0.5) * cell_m
    cy = ymax - (np.arange(ny) + 0.5) * cell_m
    X, Y = np.meshgrid(cx, cy)
    pts = shapely.points(X.ravel(), Y.ravel())

    # park gap
    prk = parks.to_crs(crs)
    if "is_baseline" in prk:
        prk = prk[prk["is_baseline"].fillna(False).astype(bool)]
    u = shapely.union_all(prk.geometry.to_numpy()) if len(prk) else None
    big = [g for g in getattr(u, "geoms", [u]) if g is not None and g.area >= MIN_PARK_HA * 1e4]
    if big:
        d = shapely.distance(pts, shapely.union_all(big))
        gap = np.clip(d / gap_scale_m, 0, 1)
    else:
        gap = np.ones(len(pts))

    # need
    dem = demographics.to_crs(crs).copy()
    cols = [c for c in ("pct_poverty", "pct_no_vehicle") if c in dem]
    need = np.zeros(len(pts))
    if cols and len(dem):
        v = dem[cols].astype(float).mean(axis=1)
        v = v.fillna(v.median())  # a block group with no ACS estimate must not leave a hole
        v = (v - v.min()) / (v.max() - v.min()) if v.max() > v.min() else v * 0 + 0.5
        tree = shapely.STRtree(dem.geometry.to_numpy())
        pi, gi = tree.query(pts, predicate="within")
        need[pi] = v.to_numpy()[gi]

    if method == "gap" or buildings is None or not len(buildings):
        score = (0.6 * gap + 0.4 * need).reshape(ny, nx)
    else:
        # residents on building footprints, per block group (dasymetric)
        bt = shapely.STRtree(buildings.to_crs(crs).geometry.make_valid().to_numpy())
        bi, _ = bt.query(pts, predicate="within")
        has_b = np.zeros(len(pts), bool)
        has_b[np.unique(bi)] = True
        bg = np.full(len(pts), -1)
        if len(dem):
            qi, qg = shapely.STRtree(dem.geometry.to_numpy()).query(pts, predicate="within")
            bg[qi] = qg
        popv = (dem["pop_total"].fillna(0).to_numpy() if "pop_total" in dem
                else np.zeros(len(dem)))
        pop = np.zeros(len(pts))
        for g in range(len(dem)):
            cells = np.nonzero((bg == g) & has_b)[0]
            if len(cells) == 0:
                cells = np.nonzero(bg == g)[0]
            if len(cells):
                pop[cells] = popv[g] / len(cells)
        dist = d if big else np.full(len(pts), np.inf)
        unserved = np.where(dist > walk_m, pop, 0.0).reshape(ny, nx)
        nearby = _disk_sum(unserved, int(round(walk_m / cell_m)))
        p99 = np.percentile(nearby[nearby > 0], 99) if (nearby > 0).any() else 1.0
        u_n = np.clip(nearby / p99, 0, 1)
        cover = _box_smooth(has_b.reshape(ny, nx).astype(float), int(200 / cell_m) | 1)
        p95 = np.percentile(cover[cover > 0], 95) if (cover > 0).any() else 1.0
        urban = np.clip(cover / p95, 0, 1)
        score = 0.55 * u_n + 0.25 * need.reshape(ny, nx) + 0.20 * urban
    score = _box_smooth(score, 5)
    inside = shapely.contains_xy(area, X, Y)
    score = np.where(inside, np.clip(score, 0, 1), np.nan)
    return Raster(array=score.astype("float32"),
                  transform=(xmin, cell_m, 0.0, ymax, 0.0, -cell_m),
                  crs_wkt=gpd.GeoSeries([], crs=crs).crs.to_wkt())
