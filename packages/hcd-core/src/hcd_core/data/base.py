"""DataProvider interface (SOW §4.4).

Every provider implements ``_fetch(study_area) -> (frame, Provenance)``. The base class
adds caching and the "fail visibly" rule: a provider either returns data with
provenance, or raises. It never returns an empty frame pretending to be an answer —
an empty result is recorded in provenance as such so callers can report the gap.
"""
from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass

import geopandas as gpd
import pandas as pd

from hcd_core.data.cache import DiskCache
from hcd_core.data.provenance import Provenance
from hcd_core.models.study_area import StudyArea

log = logging.getLogger(__name__)


def short_error(e: BaseException, limit: int = 200) -> str:
    """One-line error text for provenance notes and gap reports."""
    first = next((ln.strip() for ln in str(e).splitlines() if ln.strip()), "")
    msg = f"{type(e).__name__}: {first}"
    return msg if len(msg) <= limit else msg[: limit - 1] + "…"


@dataclass
class LayerResult:
    data: pd.DataFrame  # GeoDataFrame (EPSG:4326) for spatial layers
    provenance: Provenance

    @property
    def gdf(self) -> gpd.GeoDataFrame:
        if not isinstance(self.data, gpd.GeoDataFrame):
            raise TypeError(f"{self.provenance.layer} is not a spatial layer")
        return self.data


class DataProvider(ABC):
    #: short layer name, used as cache namespace and in reports
    name: str = ""
    #: bump when output schema or logic changes — invalidates cached results
    version: str = "1"

    def __init__(self, cache: DiskCache | None = None, use_cache: bool = True):
        self.cache = cache or DiskCache()
        self.use_cache = use_cache

    def params(self, sa: StudyArea) -> dict:
        """Anything besides the study area that changes the result."""
        return {}

    def cacheable(self, df: pd.DataFrame, prov: Provenance) -> bool:
        """Empty answers are more often outages than facts — don't pin them in cache."""
        return len(df) > 0

    @abstractmethod
    def _fetch(self, sa: StudyArea) -> tuple[pd.DataFrame, Provenance]: ...

    def fetch(self, sa: StudyArea) -> LayerResult:
        key = self.cache.key(self.name, self.version, sa.fingerprint, self.params(sa))
        if self.use_cache:
            hit = self.cache.get(key)
            if hit is not None:
                log.info("%s: cache hit (%s)", self.name, key)
                return LayerResult(*hit)
        df, prov = self._fetch(sa)
        prov.layer = prov.layer or self.name
        prov.study_area = sa.key
        prov.n_features = len(df)
        if len(df) == 0:
            prov.note("source returned no features for this study area")
        if self.use_cache and self.cacheable(df, prov):
            self.cache.put(key, df, prov)
        return LayerResult(df, prov)


def empty_gdf() -> gpd.GeoDataFrame:
    return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")


def clip_to_area(gdf: gpd.GeoDataFrame, sa: StudyArea, margin_m: float = 0
                 ) -> gpd.GeoDataFrame:
    """Keep features intersecting the circular study area (not just its bbox)."""
    if len(gdf) == 0:
        return gdf
    gdf = gdf[gdf.geometry.notna() & ~gdf.geometry.is_empty]
    return gdf[gdf.intersects(sa.buffered_polygon(margin_m))].copy()
