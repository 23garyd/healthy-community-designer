"""Community-scale study areas (decision 0011) — offline, synthetic geometry in metres."""
import geopandas as gpd
import numpy as np
import pytest
import shapely
from conftest import SA, local_gdf, sq

from hcd_core.data.subset import PARK_MARGIN_M, subset_layers
from hcd_core.engine.zoning.suitability import Raster, suitability_from_raster
from hcd_core.models.community import (
    PRESETS,
    census_tracts,
    community_area,
    community_from_tracts,
    presets_for,
    tract_label,
)
from hcd_core.models.study_area import KNOWN_AREAS

CRS = SA.analysis_crs


def _bg(geoid, geom, pop):
    return dict(GEOID=geoid, pop_total=pop, geometry=geom)


@pytest.fixture
def block_groups():
    # SA is a 1.2 km circle; tracts 000100 (two BGs, inside) and 000200 (inside),
    # 000300 lies mostly outside the circle
    return local_gdf([
        _bg("250130001001", sq(-600, 0, 300), 1000),
        _bg("250130001002", sq(-300, 0, 300), 500),
        _bg("250130002001", sq(0, 0, 300), 800),
        _bg("250130003001", sq(1000, 0, 2000, 300), 4000),
    ])


def test_tract_label():
    assert tract_label("003000") == "30"
    assert tract_label("002901") == "29.01"
    assert tract_label("5601") == "56.01"


def test_presets():
    nws = PRESETS["syracuse_near_westside"]
    assert presets_for("syracuse_city") == [nws]
    assert nws.tracts == ("003000", "003900", "004000")
    assert presets_for("springfield_ma") == []


def test_census_tracts_dissolve_and_filter(block_groups):
    t = census_tracts(block_groups, SA.polygon, CRS)
    assert list(t["tract"]) == ["000100", "000200"]       # 000300 is mostly outside
    a = t.set_index("tract")
    assert a.loc["000100", "population"] == 1500
    assert a.loc["000100", "n_block_groups"] == 2
    assert a.loc["000100", "name"] == "Tract 1"
    assert a.loc["000100", "area_km2"] == pytest.approx(0.18, abs=0.005)
    assert t.crs.to_string() == CRS


def test_community_from_tracts(block_groups):
    t = census_tracts(block_groups, SA.polygon, CRS)
    c = community_from_tracts(SA, t, ["000200", "000100"])
    assert c.key == "springfield_ma__tracts_000100_000200"
    assert c.parent == "springfield_ma" and c.boundary_file is None
    assert c.label.endswith("tracts 1, 2")
    assert c.area_km2 == pytest.approx(0.27, abs=0.005)
    assert c.fingerprint != SA.fingerprint
    assert c.fingerprint == community_from_tracts(SA, t, ["000100", "000200"]).fingerprint
    with pytest.raises(ValueError, match="not in this city"):
        community_from_tracts(SA, t, ["000300"])
    with pytest.raises(ValueError, match="at least one"):
        community_from_tracts(SA, t, [])


def test_community_area_is_clipped_to_city():
    # a square half outside the 1.2 km circle
    big = local_gdf([dict(geometry=sq(1000, -200, 600, 400))]).to_crs(CRS).geometry.iloc[0]
    c = community_area(SA, big, CRS, key="k", label="Edge")
    inside = gpd.GeoSeries([c.polygon], crs="EPSG:4326").to_crs(CRS).iloc[0]
    assert inside.area < big.area * 0.6
    with pytest.raises(ValueError, match="does not overlap"):
        far = local_gdf([dict(geometry=sq(5000, 5000, 100))]).to_crs(CRS).geometry.iloc[0]
        community_area(SA, far, CRS, key="k", label="Far")


def test_known_area_cache_keys_unchanged():
    """Adding boundary_geom/parent must not change existing cache keys (0011)."""
    assert {k: v.fingerprint for k, v in KNOWN_AREAS.items()} == {
        "springfield_ma": "fe16a90d073f", "syracuse_ny": "5405f1c21d2c",
        "syracuse_city": "c8a573c47654"}


def test_subset_layers_margins(block_groups):
    t = census_tracts(block_groups, SA.polygon, CRS)
    c = community_from_tracts(SA, t, ["000200"])          # square (0,0)–(300,300)
    layers = {
        "parcels": local_gdf([dict(parcel_id="in", geometry=sq(10, 10, 50)),
                              dict(parcel_id="edge", geometry=sq(280, 10, 50)),
                              dict(parcel_id="out", geometry=sq(400, 10, 50))]),
        "buildings": local_gdf([dict(geometry=sq(320, 10, 10)),     # 20 m outside: kept
                                dict(geometry=sq(420, 10, 10))]),   # 120 m outside: dropped
        "parks": local_gdf([dict(is_baseline=True, geometry=sq(100, 100, 50)),
                            dict(is_baseline=True, geometry=sq(300 + PARK_MARGIN_M - 50,
                                                               10, 20)),
                            dict(is_baseline=True, geometry=sq(300 + PARK_MARGIN_M + 50,
                                                               10, 20))]),
        "demographics": block_groups,
        "study_area": local_gdf([dict(key="springfield_ma", geometry=sq(0, 0, 1))]),
    }
    s = subset_layers(layers, c)
    assert sorted(s["parcels"]["parcel_id"]) == ["edge", "in"]
    assert len(s["buildings"]) == 1
    assert len(s["parks"]) == 2 and s["parks"]["in_study_area"].tolist() == [True, False]
    assert set(s["demographics"]["GEOID"]) == {"250130002001"}
    assert s["study_area"]["key"].iloc[0] == c.key
    assert s["study_area"]["parent"].iloc[0] == "springfield_ma"
    assert all(g.crs.to_string() == CRS for g in s.values())


def test_raster_window_keeps_whole_city_scores():
    """Scores in a community are normalised over the whole raster, not re-stretched."""
    centre = gpd.GeoSeries([shapely.Point(SA.lon, SA.lat)], crs="EPSG:4326").to_crs(
        CRS).iloc[0]
    arr = np.arange(100, dtype=float).reshape(10, 10)         # 0…99, not in [0, 1]
    x0, y0 = centre.x - 50, centre.y + 50                     # 10 m cells
    r = Raster(arr, (x0, 10.0, 0.0, y0, 0.0, -10.0), gpd.GeoSeries(crs=CRS).crs.to_wkt())
    full = suitability_from_raster(r, 0.0, CRS)
    within = shapely.box(x0, y0 - 30, x0 + 30, y0)            # top-left 3 × 3 cells
    part = suitability_from_raster(r, 0.0, CRS, within=within)
    assert len(part.attrs["cells"][2]) < len(full.attrs["cells"][2])
    # the top-left cell scores 0, its neighbour 1/99 — whole-raster normalisation
    v = dict(zip(zip(*[np.round(a, 3) for a in part.attrs["cells"][:2]], strict=True),
                 part.attrs["cells"][2], strict=True))
    assert v[(round(x0 + 5, 3), round(y0 - 5, 3))] == pytest.approx(0.0)
    assert v[(round(x0 + 15, 3), round(y0 - 5, 3))] == pytest.approx(1 / 99)
    assert max(v.values()) <= 33 / 99 + 1e-9                  # 3×3 + 1-cell pad; not 1.0
