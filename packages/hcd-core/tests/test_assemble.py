import pytest
from conftest import SA, local_gdf, sq

from hcd_core.describe import park_coverage
from hcd_core.engine.geometry.assemble import assemble_sites, summarise_sites


def _p(pid, geom, acq=True, public=False):
    return dict(parcel_id=pid, is_acquirable=acq, owner_is_public=public, geometry=geom)


def test_adjacent_parcels_merge_across_slivers_not_streets():
    parcels = local_gdf([
        _p("a", sq(0, 0, 50)),
        _p("b", sq(50.5, 0, 50), public=True),   # 0.5 m survey sliver → same site
        _p("c", sq(115, 0, 50)),                 # 14.5 m street → separate site
        _p("d", sq(0, 60, 50), acq=False),        # not acquirable → ignored
    ])
    s = assemble_sites(parcels, SA.analysis_crs)
    assert len(s) == 2
    big = s.iloc[0]
    assert big.n_parcels == 2 and big.parcel_ids == "a;b" and big.n_public == 1
    # area not inflated by the sliver buffer (2 × 2500 m² + 25 m² of closed gap)
    assert big.area_ha == pytest.approx(0.5025, abs=0.001)
    assert big.meets_min_park and not s.iloc[1].meets_min_park
    assert list(s.site_id) == ["S001", "S002"]
    summ = summarise_sites(s)
    assert summ["n_ge_0.5ha (min park)"] == 1 and summ["n_ge_0.1ha"] == 2


def test_no_acquirable_parcels():
    s = assemble_sites(local_gdf([_p("a", sq(0, 0, 10), acq=False)]), SA.analysis_crs)
    assert len(s) == 0 and summarise_sites(s)["n_sites"] == 0


def test_coverage_uses_min_park_floor_on_dissolved_parks():
    parks = local_gdf([
        dict(is_baseline=True, geometry=sq(0, 0, 50)),     # 0.25 ha …
        dict(is_baseline=True, geometry=sq(50, 0, 50)),    # … + 0.25 ha touching = 0.5 ha
        dict(is_baseline=True, geometry=sq(-900, 0, 20)),  # tot-lot, 0.04 ha
    ])
    dem = local_gdf([dict(GEOID="1", pop_total=1000, geometry=sq(-1000, -100, 1100, 200))])
    acc = park_coverage(parks, dem, SA)
    assert acc["min_park_ha"] == 0.5
    assert acc["pct_within_400m_any_size"] > acc["pct_within_400m_at_best"] > 0
