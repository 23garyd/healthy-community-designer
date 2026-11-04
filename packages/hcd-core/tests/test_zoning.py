"""Greenspace zone delineation — offline, synthetic geometry in metres."""
import geopandas as gpd
import numpy as np
import pytest
import shapely
from conftest import SA, local_gdf, sq

from hcd_core.engine.zoning import (
    ZONE_COLUMNS,
    ZoneParams,
    delineate_zones,
    select_to_target,
    suitability_from_polygons,
    suitability_from_raster,
    validate_zones,
)
from hcd_core.engine.zoning.suitability import Raster

CRS = SA.analysis_crs


def _parcel(pid, geom, acq=True, zoning="R2", public=False):
    return dict(parcel_id=pid, geometry=geom, is_acquirable=acq, zoning=zoning,
                owner_is_public=public)


def _all_suitable():
    return suitability_from_polygons(local_gdf([dict(score=0.9, geometry=sq(-500, -500, 1000))]),
                                     0.5, CRS)


@pytest.fixture
def parcels():
    return local_gdf([
        _parcel("a", sq(0, 0, 80)),                         # 0.64 ha
        _parcel("b", sq(80.5, 0, 40, 80), public=True),     # adjacent across a sliver
        _parcel("c", sq(200, 0, 40)),                        # 0.16 ha — too small
        _parcel("d", sq(0, 200, 80), acq=False),             # not acquirable
        _parcel("e", sq(200, 200, 80), zoning="IN"),         # industrial district
    ])


def test_zones_merge_adjacent_parcels_and_gate_small_ones(parcels):
    r = delineate_zones(_all_suitable(), parcels, None, None, CRS,
                        ZoneParams(smooth_m=0, threshold=0.5, road_setback_m=0),
                        study_area=SA.polygon)
    z = r.zones
    assert list(z.columns) == [*ZONE_COLUMNS, "geometry"]
    big = z[z.area_ha > 0.9].iloc[0]
    assert big.status == "proposed" and big.n_parcels == 2 and big.n_public == 1
    assert big.area_ha == pytest.approx(0.964, abs=0.01)
    small = z[z.area_ha < 0.2].iloc[0]
    assert small.status == "rejected" and "too small" in small.issues
    assert not (z.parcel_ids.str.contains("d")).any()        # not acquirable
    assert r.summary["n_proposed"] == 2                     # a+b and e


def test_zoning_filter_and_acquirable_toggle(parcels):
    p = ZoneParams(smooth_m=0, eligible_districts=("R2",))
    z = delineate_zones(_all_suitable(), parcels, None, None, CRS, p).zones
    assert set(z.zoning) == {"R2"}
    p2 = ZoneParams(smooth_m=0, acquirable_only=False)
    z2 = delineate_zones(_all_suitable(), parcels, None, None, CRS, p2).zones
    assert z2.parcel_ids.str.contains("d").any()


def test_buildings_are_carved_out_with_setback(parcels):
    bld = local_gdf([dict(geometry=sq(30, 30, 10))])
    z = delineate_zones(_all_suitable(), parcels, bld, None, CRS,
                        ZoneParams(smooth_m=0, building_setback_m=3)).zones
    b = bld.to_crs(CRS).geometry.iloc[0]
    assert all(g.distance(b) >= 2.9 for g in z.geometry)
    assert (z.status != "rejected").sum() >= 1


def test_suitability_threshold_limits_extent(parcels):
    # suitable only over the west half of parcel a
    suit = suitability_from_polygons(local_gdf([
        dict(score=0.9, geometry=sq(0, 0, 40, 80)),
        dict(score=0.2, geometry=sq(40, 0, 1000, 80)),
    ]), 0.5, CRS)
    z = delineate_zones(suit, parcels, None, None, CRS,
                        ZoneParams(smooth_m=0, min_zone_ha=0.1, road_setback_m=0)).zones
    assert len(z) == 1 and z.area_ha.iloc[0] == pytest.approx(0.32, abs=0.01)
    assert z.score.iloc[0] == pytest.approx(0.9)


def test_raster_input_matches_polygon_input(parcels):
    c = gpd.GeoSeries([shapely.Point(SA.lon, SA.lat)], crs="EPSG:4326").to_crs(CRS).iloc[0]
    arr = np.full((100, 100), 0.9)
    arr[:, :5] = np.nan
    r = Raster(arr, (c.x - 500, 10.0, 0.0, c.y + 500, 0.0, -10.0),
               gpd.GeoSeries([], crs=CRS).crs.to_wkt())
    s = suitability_from_raster(r, 0.5, CRS)
    assert len(s) == 1 and s.score.iloc[0] == pytest.approx(0.9)
    z = delineate_zones(s, parcels, None, None, CRS, ZoneParams(smooth_m=0)).zones
    assert (z.status == "proposed").sum() == 2


def test_existing_parks_excluded_and_target_selection(parcels):
    parks = local_gdf([dict(is_baseline=True, geometry=sq(200, 200, 80))])  # covers e
    r = delineate_zones(_all_suitable(), parcels, None, parks, CRS,
                        ZoneParams(smooth_m=0, target_ha=0.5))
    z = r.zones
    assert not z.parcel_ids.str.contains("e").any()
    assert (z.status == "proposed").sum() == 1 and r.summary["target_met"]


def test_validate_flags_hand_edits():
    z = local_gdf([dict(zone_id="Z01", zoning="R2", geometry=sq(0, 0, 100)),
                   dict(zone_id="Z02", zoning="R2", geometry=sq(50, 0, 100)),   # overlaps Z01
                   dict(zone_id="Z03", zoning="R2", geometry=sq(300, 0, 400, 8)),  # sliver
                   ])
    bld = local_gdf([dict(geometry=sq(10, 10, 20))])
    v = validate_zones(z, ZoneParams(), buildings=bld, crs=CRS)
    assert "overlaps buildings" in v.issues.iloc[0]
    assert "overlaps another zone" in v.issues.iloc[1]
    assert "narrower than" in v.issues.iloc[2] and "not compact" in v.issues.iloc[2]
    assert not v.valid.any()


def test_empty_inputs():
    empty = gpd.GeoDataFrame({"score": []}, geometry=[], crs=CRS)
    r = delineate_zones(empty, local_gdf([_parcel("a", sq(0, 0, 80))]), None, None, CRS)
    assert len(r.zones) == 0 and r.summary["n_proposed"] == 0
    assert len(select_to_target(r.zones, 1.0)) == 0


# ------------------------------------------------------------- road setback (2026-11)
def _block():
    """Two lots side by side on a 100 m × 60 m block, streets all round."""
    return local_gdf([_parcel("w", sq(0, 0, 50, 60)), _parcel("e", sq(50, 0, 50, 60))])


def test_road_setback_is_measured_from_the_street_not_lot_lines():
    z = delineate_zones(_all_suitable(), _block(), None, None, CRS,
                        ZoneParams(smooth_m=0, min_zone_ha=0.1, road_setback_m=5,
                                   absorb_gap_m=0), study_area=SA.polygon).zones
    assert len(z) == 1                                    # the shared lot line is no street
    assert z.area_ha.iloc[0] == pytest.approx(90 * 50 / 1e4, abs=0.005)
    assert z.status.iloc[0] == "proposed" and z.n_parcels.iloc[0] == 2


def test_road_setback_pushes_small_zones_under_the_minimum():
    z = delineate_zones(_all_suitable(), _block(), None, None, CRS,
                        ZoneParams(smooth_m=0, min_zone_ha=0.5, road_setback_m=5,
                                   absorb_gap_m=0), study_area=SA.polygon).zones
    assert z.status.iloc[0] == "rejected" and "too small" in z.issues.iloc[0]


def test_gate_flags_hand_edits_into_the_setback():
    block = _block()
    z = local_gdf([dict(zone_id="Z01", zoning="R2", geometry=sq(1, 1, 98, 58)),   # 1 m
                   dict(zone_id="Z02", zoning="R2", geometry=sq(200, 200, 1, 1))])
    z.loc[1, "geometry"] = local_gdf([dict(geometry=sq(10, 10, 80, 40))]).geometry.iloc[0]
    v = validate_zones(z, ZoneParams(road_setback_m=5, min_zone_ha=0.1), parcels=block,
                       crs=CRS, study_area=SA.polygon)
    assert "of the street" in v.issues.iloc[0]
    assert "of the street" not in v.issues.iloc[1]


# ------------------------------------------------------------- absorb small zones
def _split_suitability():
    """One 110 × 60 m lot; suitable land in a big part and a small part 8 m apart."""
    return suitability_from_polygons(local_gdf([
        dict(score=0.9, geometry=sq(0, 0, 60, 60)),
        dict(score=0.9, geometry=sq(68, 20, 30, 25)),
        dict(score=0.1, geometry=sq(60, 0, 8, 60)),
    ]), 0.5, CRS)


def _lot(**kw):
    return local_gdf([_parcel("a", sq(0, 0, 110, 60), **kw)])


@pytest.mark.parametrize("gap,n", [(0, 2), (10, 1)])
def test_small_zone_absorbed_across_eligible_land(gap, n):
    z = delineate_zones(_split_suitability(), _lot(), None, None, CRS,
                        ZoneParams(smooth_m=0, threshold=0.5, min_zone_ha=0.2,
                                   road_setback_m=3, absorb_gap_m=gap),
                        study_area=SA.polygon).zones
    assert len(z) == n
    if n == 1:
        assert z.n_absorbed.iloc[0] == 1 and z.status.iloc[0] == "proposed"
        assert z.area_ha.iloc[0] > 0.308 + 0.075           # both parts plus the bridge
        assert z.geometry.iloc[0].geom_type == "Polygon"


def test_small_zone_not_absorbed_through_a_building():
    bld = local_gdf([dict(geometry=sq(60, 0, 8, 60))])     # wall to wall in the gap
    z = delineate_zones(_split_suitability(), _lot(), bld, None, CRS,
                        ZoneParams(smooth_m=0, threshold=0.5, min_zone_ha=0.2,
                                   road_setback_m=3, absorb_gap_m=20),
                        study_area=SA.polygon).zones
    assert len(z) == 2 and z.n_absorbed.sum() == 0


def test_small_zone_never_absorbed_across_a_street():
    parcels = local_gdf([_parcel("big", sq(0, 0, 60, 60)),
                         _parcel("small", sq(72, 0, 30, 30))])   # 12 m street between
    z = delineate_zones(_all_suitable(), parcels, None, None, CRS,
                        ZoneParams(smooth_m=0, min_zone_ha=0.2, road_setback_m=0,
                                   absorb_gap_m=30), study_area=SA.polygon).zones
    assert len(z) == 2 and z.n_absorbed.sum() == 0
