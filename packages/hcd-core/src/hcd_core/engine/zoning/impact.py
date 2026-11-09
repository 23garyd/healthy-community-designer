"""Before/after access for a set of proposed zones (decision 0012).

**Measure: park area within reach.** For every resident, the area of park land within
``walk_m`` (400 m, straight line) of where they live; reported as the average over
residents, before and after the proposed zones are added, plus how many residents get
more park within reach.

There is **no minimum park size**. The earlier measure (share of residents within 400 m
of a park of at least 0.5 ha, decision 0007) needed that floor, because counting every
tot-lot put almost everyone "within reach" and the measure stopped moving. An area-based
measure does not saturate: a pocket park adds a little, a large park adds a lot.

How it is computed (pure NumPy, no GDAL): residents are spread evenly over each block
group's part of the study area on a ``cell_m`` grid; park land is rasterised on the same
grid; a disc-shaped moving sum (FFT convolution) gives the park area within reach of every
cell. Parks are taken from the whole park layer, which extends 800 m beyond the study
area, so residents at the edge are credited with parks across the line.
"""
from __future__ import annotations

import geopandas as gpd
import numpy as np
import shapely

WALK_M = 400.0
CELL_M = 10.0


def access_before_after(parks: gpd.GeoDataFrame, zones: gpd.GeoDataFrame,
                        demographics: gpd.GeoDataFrame, study_area, *,
                        walk_m: float = WALK_M, cell_m: float = CELL_M) -> dict:
    """``study_area`` is a StudyArea (city or community). Only zones with status
    'proposed' are added; existing parks are the ``is_baseline`` rows of ``parks``."""
    crs = study_area.analysis_crs
    area = gpd.GeoSeries([study_area.polygon], crs="EPSG:4326").to_crs(crs).iloc[0]
    grid = _Grid(area.buffer(walk_m).bounds, cell_m)

    pop = grid.population(demographics.to_crs(crs), area)
    total = float(pop.sum())

    base = parks.to_crs(crs)
    if "is_baseline" in base:
        base = base[base["is_baseline"].fillna(False).astype(bool)]
    before_geom = _union(base.geometry.make_valid())
    prop = zones[zones["status"] == "proposed"] if len(zones) else zones
    add = prop.to_crs(crs).geometry.make_valid() if len(prop) else gpd.GeoSeries([], crs=crs)
    after_geom = _union([before_geom, *add])

    reach_before = grid.within_reach(before_geom, walk_m)
    reach_after = grid.within_reach(after_geom, walk_m)

    def avg(r):
        return float((pop * r).sum() / total / 1e4) if total else 0.0

    b, a = avg(reach_before), avg(reach_after)
    gaining = float(pop[(reach_after - reach_before) > cell_m * cell_m / 2].sum())
    return {
        "method": f"park area within {walk_m:g} m (straight line) of each resident, any "
                  f"park size; {cell_m:g} m grid",
        "pop_in_study_area": round(total),
        "park_ha_within_400m_before": round(b, 2),
        "park_ha_within_400m_after": round(a, 2),
        "park_ha_gain": round(a - b, 2),
        "pct_change": round(100 * (a - b) / b, 1) if b else None,
        "residents_gaining_park_area": round(gaining),
    }


def _union(geoms) -> shapely.Geometry:
    geoms = [g for g in geoms if g is not None and not g.is_empty]
    return shapely.union_all(geoms) if geoms else shapely.GeometryCollection()


class _Grid:
    """Cell-centre grid over ``bounds`` (metres)."""

    def __init__(self, bounds, cell_m: float):
        xmin, ymin, xmax, ymax = bounds
        self.cell = cell_m
        self.nx = max(int(np.ceil((xmax - xmin) / cell_m)), 1)
        self.ny = max(int(np.ceil((ymax - ymin) / cell_m)), 1)
        self.x = xmin + (np.arange(self.nx) + 0.5) * cell_m
        self.y = ymin + (np.arange(self.ny) + 0.5) * cell_m
        self.x0, self.y0 = xmin, ymin

    def mask(self, geom) -> np.ndarray:
        """Cells whose centre lies in ``geom`` (only its bounding box is tested)."""
        m = np.zeros((self.ny, self.nx), dtype=bool)
        if geom is None or geom.is_empty:
            return m
        gx0, gy0, gx1, gy1 = geom.bounds
        i0 = max(int((gx0 - self.x0) / self.cell), 0)
        i1 = min(int(np.ceil((gx1 - self.x0) / self.cell)) + 1, self.nx)
        j0 = max(int((gy0 - self.y0) / self.cell), 0)
        j1 = min(int(np.ceil((gy1 - self.y0) / self.cell)) + 1, self.ny)
        if i0 >= i1 or j0 >= j1:
            return m
        xx, yy = np.meshgrid(self.x[i0:i1], self.y[j0:j1])
        shapely.prepare(geom)
        m[j0:j1, i0:i1] = shapely.contains_xy(geom, xx, yy)
        return m

    def population(self, dem: gpd.GeoDataFrame, area) -> np.ndarray:
        """Block-group population, apportioned by area to the study area and spread
        evenly over the cells of each block group's part of it."""
        pop = np.zeros((self.ny, self.nx))
        if dem is None or not len(dem) or "pop_total" not in dem:
            return pop
        full = dem.area
        for g, n, fa in zip(dem.geometry, dem["pop_total"].fillna(0), full, strict=True):
            if g is None or g.is_empty or not n or not fa:
                continue
            part = shapely.make_valid(g).intersection(area)
            if part.is_empty:
                continue
            people = float(n) * part.area / fa
            m = self.mask(part)
            k = int(m.sum())
            if k:
                pop[m] += people / k
            else:  # a sliver smaller than a cell: put everyone on its nearest cell
                c = part.representative_point()
                i = min(max(int((c.x - self.x0) / self.cell), 0), self.nx - 1)
                j = min(max(int((c.y - self.y0) / self.cell), 0), self.ny - 1)
                pop[j, i] += people
        return pop

    def within_reach(self, parks_geom, walk_m: float) -> np.ndarray:
        """Park area (m²) within ``walk_m`` of every cell centre."""
        park = self.mask(parks_geom).astype(float) * self.cell * self.cell
        if not park.any():
            return np.zeros_like(park)
        r = int(np.ceil(walk_m / self.cell))
        k = np.arange(-r, r + 1) * self.cell
        kx, ky = np.meshgrid(k, k)
        kernel = ((kx ** 2 + ky ** 2) <= walk_m ** 2).astype(float)
        # linear (not circular) convolution: pad both to the full output size
        shape = (park.shape[0] + 2 * r, park.shape[1] + 2 * r)
        f = np.fft.rfft2(park, shape) * np.fft.rfft2(kernel, shape)
        full = np.fft.irfft2(f, shape)
        out = full[r:r + park.shape[0], r:r + park.shape[1]]
        return np.clip(out, 0, None)
