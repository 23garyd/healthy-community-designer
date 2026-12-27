"""Suitability input adapters.

The scoring project delivers "a raster of suitable areas as polygons". We accept both
shapes and normalise them to one thing: a GeoDataFrame of non-overlapping polygons with a
``score`` column in [0, 1], in the analysis CRS.

Raster reading tries GDAL (bundled with QGIS) and falls back to rasterio (CLI / CI). The
polygonising itself is pure shapely, so no GDAL algorithm is needed.
"""
from __future__ import annotations

from dataclasses import dataclass

import geopandas as gpd
import numpy as np
import shapely


@dataclass
class Raster:
    array: np.ndarray          # 2-D float, NaN = nodata
    transform: tuple           # GDAL geotransform (x0, dx, 0, y0, 0, dy)
    crs_wkt: str


def read_suitability_raster(path: str, band: int = 1) -> Raster:
    """Read one band as float with nodata → NaN."""
    try:
        from osgeo import gdal  # QGIS

        ds = gdal.Open(str(path))
        if ds is None:
            raise FileNotFoundError(path)
        b = ds.GetRasterBand(band)
        arr = b.ReadAsArray().astype("float64")
        nd = b.GetNoDataValue()
        gt, wkt = ds.GetGeoTransform(), ds.GetProjection()
        ds = None
    except ImportError:
        import rasterio  # CLI / CI

        with rasterio.open(path) as ds:
            arr = ds.read(band).astype("float64")
            nd = ds.nodata
            gt, wkt = ds.transform.to_gdal(), ds.crs.to_wkt()
    if nd is not None:
        arr[arr == nd] = np.nan
    return Raster(arr, tuple(gt), wkt)


def _normalise(scores: np.ndarray) -> np.ndarray:
    """Scores already in [0, 1] pass through; anything else is min-max scaled."""
    finite = scores[np.isfinite(scores)]
    if finite.size == 0:
        return scores
    lo, hi = float(finite.min()), float(finite.max())
    if lo >= 0 and hi <= 1:
        return scores
    return (scores - lo) / (hi - lo) if hi > lo else np.ones_like(scores)


def _window(r: Raster, a: np.ndarray, within, crs: str):
    """Crop the (already normalised) array to the cells around ``within`` (a geometry in
    ``crs``), returning the cropped array and its geotransform."""
    x0, dx, _, y0, _, dy = r.transform
    box = gpd.GeoSeries([within], crs=crs).to_crs(r.crs_wkt).total_bounds
    xmin, ymin, xmax, ymax = box
    c0 = max(int(np.floor((xmin - x0) / dx)) - 1, 0)
    c1 = min(int(np.ceil((xmax - x0) / dx)) + 1, a.shape[1])
    r0 = max(int(np.floor((ymax - y0) / dy)) - 1, 0)   # dy < 0: top row = max y
    r1 = min(int(np.ceil((ymin - y0) / dy)) + 1, a.shape[0])
    if c0 >= c1 or r0 >= r1:
        return a[:0, :0], r.transform
    return a[r0:r1, c0:c1], (x0 + c0 * dx, dx, 0.0, y0 + r0 * dy, 0.0, dy)


def score_shares(r: Raster, crs: str, within, thresholds=(0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7)
                 ) -> dict[str, float]:
    """Percent of the land in ``within`` scoring at or above each threshold: what a
    threshold leaves to work with, before any other rule."""
    a, t = _window(r, _normalise(r.array), within, crs)
    if a.size == 0:
        return {}
    x0, dx, _, y0, _, dy = t
    X, Y = np.meshgrid(x0 + (np.arange(a.shape[1]) + 0.5) * dx,
                       y0 + (np.arange(a.shape[0]) + 0.5) * dy)
    g = gpd.GeoSeries([within], crs=crs).to_crs(r.crs_wkt).iloc[0]
    shapely.prepare(g)
    v = a[shapely.contains_xy(g, X, Y) & np.isfinite(a)]
    return {f"{x:g}": round(100 * float((v >= x).mean()), 1) for x in thresholds} \
        if v.size else {}


def suitability_from_raster(r: Raster, threshold: float, crs: str, within=None
                            ) -> gpd.GeoDataFrame:
    """Cells with score ≥ ``threshold`` → dissolved polygons, plus the cell centres and
    scores (kept on ``gdf.attrs['cells']``) for zonal means later.

    ``within`` (a geometry in ``crs``) limits the work to the cells around a smaller
    study area. Scores are normalised over the **whole** raster first, so a community
    sees the same scores as the city it was cut from (decision 0011)."""
    a = _normalise(r.array.copy())
    x0, dx, _, y0, _, dy = r.transform
    if within is not None:
        a, (x0, dx, _, y0, _, dy) = _window(r, a, within, crs)
    rows, cols = np.nonzero(np.nan_to_num(a, nan=-1) >= threshold)
    src_crs = gpd.GeoSeries([], crs=r.crs_wkt).crs or crs
    if rows.size == 0:
        out = gpd.GeoDataFrame({"score": []}, geometry=[], crs=src_crs).to_crs(crs)
        out.attrs["cells"] = (np.empty(0), np.empty(0), np.empty(0))
        return out
    xs, ys = x0 + cols * dx, y0 + rows * dy
    boxes = shapely.box(xs, ys + dy, xs + dx, ys)  # dy < 0 for north-up rasters
    merged = shapely.coverage_union_all(boxes)
    parts = list(getattr(merged, "geoms", [merged]))
    out = gpd.GeoDataFrame({"score": np.full(len(parts), np.nan)}, geometry=parts, crs=src_crs)
    # cell centres (in analysis CRS) carry the score for zonal statistics
    cx, cy = xs + dx / 2, ys + dy / 2
    pts = gpd.GeoSeries(shapely.points(cx, cy), crs=src_crs).to_crs(crs)
    out = out.to_crs(crs)
    out.attrs["cells"] = (pts.x.to_numpy(), pts.y.to_numpy(), a[rows, cols])
    out["score"] = zonal_mean(out.geometry, out.attrs["cells"])
    return out


def suitability_from_polygons(gdf: gpd.GeoDataFrame, threshold: float, crs: str,
                              score_field: str = "score", within=None) -> gpd.GeoDataFrame:
    """Polygon deliverable → same normalised form. If there is no score field, every
    polygon is treated as fully suitable (score 1). ``within`` (a geometry in ``crs``)
    keeps only polygons that touch it; scores are normalised over all of them first."""
    g = gdf.to_crs(crs)
    if score_field in g.columns:
        s = _normalise(g[score_field].astype(float).to_numpy())
    else:
        s = np.ones(len(g))
    g = gpd.GeoDataFrame({"score": s}, geometry=g.geometry.make_valid().values, crs=crs)
    g = g[g["score"] >= threshold]
    if within is not None and len(g):
        g = g.iloc[sorted(g.sindex.query(within, predicate="intersects"))]
    g = g.reset_index(drop=True)
    # zonal means use polygon centroids weighted by area
    c = g.geometry.representative_point()
    g.attrs["cells"] = (c.x.to_numpy(), c.y.to_numpy(), g["score"].to_numpy())
    g.attrs["weights"] = g.area.to_numpy()
    return g


def zonal_mean(geoms, cells, weights=None) -> np.ndarray:
    """Mean score of the cell centres inside each geometry (NaN if none)."""
    x, y, v = cells
    out = np.full(len(geoms), np.nan)
    if len(x) == 0:
        return out
    w = np.ones_like(v) if weights is None else weights
    for i, g in enumerate(geoms):
        if g is None or g.is_empty:
            continue
        xmin, ymin, xmax, ymax = g.bounds
        m = (x >= xmin) & (x <= xmax) & (y >= ymin) & (y <= ymax)
        if not m.any():
            continue
        inside = shapely.contains_xy(g, x[m], y[m])
        if inside.any():
            out[i] = float(np.average(v[m][inside], weights=w[m][inside]))
    return out
