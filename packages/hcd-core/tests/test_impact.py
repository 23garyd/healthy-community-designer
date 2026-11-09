"""Park area within reach (decision 0012) — offline, synthetic geometry in metres."""
import geopandas as gpd
import pytest
from conftest import SA, local_gdf, sq

from hcd_core.engine.zoning.impact import access_before_after


def _zones(*geoms, status="proposed"):
    z = local_gdf([dict(status=status, geometry=g) for g in geoms])
    return z if len(z) else gpd.GeoDataFrame({"status": []}, geometry=[], crs="EPSG:4326")


@pytest.fixture
def town():
    # 200 × 200 m block group with 1,000 residents; a 1 ha park in its middle
    dem = local_gdf([dict(GEOID="250130001001", pop_total=1000, geometry=sq(-100, -100, 200))])
    parks = local_gdf([dict(is_baseline=True, geometry=sq(-50, -50, 100))])
    return dem, parks


def test_everyone_reaches_the_whole_park(town):
    dem, parks = town
    a = access_before_after(parks, _zones(), dem, SA)
    assert a["pop_in_study_area"] == 1000
    # every resident is < 400 m from every part of the park → 1 ha each
    assert a["park_ha_within_400m_before"] == pytest.approx(1.0, abs=0.02)
    assert a["park_ha_within_400m_after"] == a["park_ha_within_400m_before"]
    assert a["residents_gaining_park_area"] == 0


def test_any_size_counts_and_adds_up(town):
    dem, parks = town
    pocket = sq(60, 60, 30)                                # 0.09 ha — no size floor
    a = access_before_after(parks, _zones(pocket), dem, SA)
    assert a["park_ha_gain"] == pytest.approx(0.09, abs=0.01)
    assert a["residents_gaining_park_area"] == 1000
    assert a["pct_change"] == pytest.approx(9, abs=1.5)


def test_far_parks_and_rejected_zones_do_not_count(town):
    dem, parks = town
    far = sq(900, 0, 100)                                  # > 400 m from everyone
    a = access_before_after(parks, _zones(far), dem, SA)
    assert a["park_ha_gain"] == 0 and a["residents_gaining_park_area"] == 0
    r = access_before_after(parks, _zones(sq(60, 60, 30), status="rejected"), dem, SA)
    assert r["park_ha_gain"] == 0


def test_edge_residents_get_partial_credit():
    # residents in a thin strip; park 300–500 m east: only its near half is in reach
    dem = local_gdf([dict(GEOID="250130001001", pop_total=100, geometry=sq(-5, -5, 10))])
    parks = local_gdf([dict(is_baseline=True, geometry=sq(300, -50, 200, 100))])
    a = access_before_after(parks, _zones(), dem, SA)
    assert 0.6 < a["park_ha_within_400m_before"] < 1.0      # of 2 ha
