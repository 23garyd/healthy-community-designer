
import geopandas as gpd
import pytest
import requests
from conftest import FakeResponse, StaticProvider, local_gdf, sq

from hcd_core.data import http as H
from hcd_core.data.provenance import Provenance


def _feat(i):
    return {"type": "Feature", "properties": {"OBJECTID": i},
            "geometry": {"type": "Point", "coordinates": [-72.6, 42.1]}}


class PagedSession:
    def __init__(self, total, page_cap=None):
        self.total, self.page_cap, self.calls = total, page_cap, []

    def get(self, url, params, timeout):
        self.calls.append(params)
        off, n = params["resultOffset"], params["resultRecordCount"]
        n = min(n, self.page_cap or n)
        feats = [_feat(i) for i in range(off, min(off + n, self.total))]
        return FakeResponse(200, {"type": "FeatureCollection", "features": feats})


def test_arcgis_paginates_with_stable_order():
    s = PagedSession(2500)
    gdf, truncated = H.arcgis_query("https://x/FeatureServer/0", page_size=1000, http=s)
    assert len(gdf) == 2500 and not truncated
    assert [c["resultOffset"] for c in s.calls] == [0, 1000, 2000]
    assert all(c["orderByFields"] == "OBJECTID" for c in s.calls)
    assert gdf.crs.to_epsg() == 4326


def test_arcgis_server_cap_below_page_size_still_paginates():
    # server silently caps at 500 while we asked for 1000, and flags exceededTransferLimit
    class Capped(PagedSession):
        def get(self, url, params, timeout):
            r = super().get(url, params, timeout)
            more = params["resultOffset"] + 500 < self.total
            r._payload["exceededTransferLimit"] = more
            return r
    s = Capped(1200, page_cap=500)
    gdf, truncated = H.arcgis_query("https://x/0", page_size=1000, http=s)
    assert len(gdf) == 1200 and not truncated


def test_arcgis_truncation_warns():
    s = PagedSession(10_000)
    with pytest.warns(H.TruncatedResultWarning):
        gdf, truncated = H.arcgis_query("https://x/0", page_size=1000, max_pages=2, http=s)
    assert truncated and len(gdf) == 2000


def test_arcgis_error_payload_raises():
    class Err:
        def get(self, *a, **k):
            return FakeResponse(200, {"error": {"code": 400, "message": "bad where"}})
    with pytest.raises(H.SourceUnavailable):
        H.arcgis_query("https://x/0", http=Err())


class MirrorSession:
    def __init__(self, responses):
        self.responses, self.urls = list(responses), []

    def post(self, url, data, timeout):
        self.urls.append(url)
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def test_overpass_falls_back_through_mirrors():
    s = MirrorSession([FakeResponse(504), requests.ConnectionError("reset"),
                       FakeResponse(200, {"elements": [1]})])
    js, used = H.overpass("q", http=s, backoff_s=0)
    assert used == H.OVERPASS_MIRRORS[2] and js == {"elements": [1]}


def test_overpass_all_fail():
    s = MirrorSession([FakeResponse(429)] * 3)
    with pytest.raises(H.SourceUnavailable, match="all Overpass mirrors failed"):
        H.overpass("q", http=s, backoff_s=0)


def test_overpass_runtime_remark_is_failure():
    s = MirrorSession([FakeResponse(200, {"remark": "runtime error: timeout", "elements": []}),
                       FakeResponse(200, {"elements": [2]})])
    js, used = H.overpass("q", http=s, backoff_s=0)
    assert js == {"elements": [2]} and used == H.OVERPASS_MIRRORS[1]


def test_cache_roundtrip_and_versioning(sa, cache):
    gdf = local_gdf([dict(a=1, flag=True, geometry=sq(0, 0, 10))])
    p1 = StaticProvider("layer", gdf, cache=cache)
    r1 = p1.fetch(sa)
    r2 = p1.fetch(sa)
    assert p1.calls == 1 and r2.provenance.from_cache and not r1.provenance.from_cache
    assert isinstance(r2.data, gpd.GeoDataFrame) and r2.data.crs.to_epsg() == 4326
    assert r2.provenance.n_features == 1 and r2.provenance.study_area == sa.key
    p1.version = "2"
    p1.fetch(sa)
    assert p1.calls == 2


def test_cache_pickle_fallback(sa, cache, monkeypatch):
    import builtins
    real = builtins.__import__

    # Hide pyarrow from the cache module only: pandas >= 3.1 imports pyarrow internally
    # (arrow-backed strings), so blocking it everywhere breaks pandas itself.
    def no_arrow(name, globals=None, *a, **k):
        if name == "pyarrow" and (globals or {}).get("__name__") == "hcd_core.data.cache":
            raise ImportError
        return real(name, globals, *a, **k)
    monkeypatch.setattr(builtins, "__import__", no_arrow)
    gdf = local_gdf([dict(a=1, geometry=sq(0, 0, 10))])
    p = StaticProvider("pk", gdf, cache=cache)
    p.fetch(sa)
    assert p.fetch(sa).provenance.from_cache
    assert list((cache.root / "pk").glob("*.pkl"))


def test_empty_result_not_cached_and_noted(sa, cache):
    p = StaticProvider("empty", gpd.GeoDataFrame(geometry=[], crs="EPSG:4326"), cache=cache)
    r = p.fetch(sa)
    p.fetch(sa)
    assert p.calls == 2
    assert any("no features" in n for n in r.provenance.notes)


def test_provenance_roundtrip():
    p = Provenance("x", "s", "u", "v", "l", 3.0, notes=["a"])
    assert Provenance.from_dict(p.to_dict()) == p
