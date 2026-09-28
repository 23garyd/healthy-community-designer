"""Offline fixtures. No test in this suite touches the network."""
from __future__ import annotations

import geopandas as gpd
import pytest
import shapely

from hcd_core.data.base import DataProvider
from hcd_core.data.cache import DiskCache
from hcd_core.data.provenance import Provenance
from hcd_core.models.study_area import KNOWN_AREAS

SA = KNOWN_AREAS["springfield_ma"]


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    import requests

    def boom(*a, **k):
        raise AssertionError("test attempted a real HTTP request")

    monkeypatch.setattr(requests.Session, "request", boom)


@pytest.fixture
def sa():
    return SA


@pytest.fixture
def cache(tmp_path):
    return DiskCache(tmp_path / "cache")


def local_gdf(rows: list[dict], sa=SA) -> gpd.GeoDataFrame:
    if not rows:
        return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")
    """Rows with geometry in metres relative to the study-area centre → WGS84."""
    centre = gpd.GeoSeries([shapely.Point(sa.lon, sa.lat)], crs="EPSG:4326").to_crs(
        sa.analysis_crs).iloc[0]
    geoms = [shapely.affinity.translate(r.pop("geometry"), centre.x, centre.y) for r in rows]
    return gpd.GeoDataFrame(rows, geometry=geoms, crs=sa.analysis_crs).to_crs("EPSG:4326")


def sq(x, y, w, h=None):
    return shapely.box(x, y, x + w, y + (h if h is not None else w))


class StaticProvider(DataProvider):
    """Returns a fixed frame; counts calls."""

    def __init__(self, name, df, prov=None, **kw):
        super().__init__(**kw)
        self.name = name
        self._df = df
        self._prov = prov
        self.calls = 0

    def _fetch(self, sa):
        self.calls += 1
        return self._df.copy(), self._prov or Provenance(
            layer=self.name, source=f"test {self.name}", url="test://", vintage="test",
            licence="test", positional_accuracy_m=1.0)


class FailingProvider(DataProvider):
    def __init__(self, name, **kw):
        super().__init__(**kw)
        self.name = name

    def _fetch(self, sa):
        raise ConnectionError("simulated outage")


class FakeResponse:
    def __init__(self, status=200, payload=None, text=""):
        self.status_code = status
        self._payload = payload
        self.text = text

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests

            raise requests.HTTPError(f"HTTP {self.status_code}")

