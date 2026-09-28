import geopandas as gpd
import numpy as np
import pandas as pd
from conftest import FailingProvider, StaticProvider, local_gdf, sq

from hcd_core.data.providers.acs import VULN_COLS
from hcd_core.data.providers.parcels import ParcelsProvider, normalize_massgis
from hcd_core.describe import describe_community, profile_to_frame


def synthetic_layers():
    parcels = normalize_massgis(local_gdf([
        dict(LOC_ID="a", OWNER1="SPRINGFIELD CITY OF", USE_CODE="130", POLY_TYPE="FEE",
             LAND_VAL=1, BLDG_VAL=0, TOTAL_VAL=1, FY=2026, geometry=sq(-200, -200, 100)),
        dict(LOC_ID="b", OWNER1="SMITH", USE_CODE="101", POLY_TYPE="FEE", LAND_VAL=1,
             BLDG_VAL=9, TOTAL_VAL=10, FY=2026, geometry=sq(0, 0, 30)),
    ]))
    buildings = local_gdf([dict(id="h", geometry=sq(5, 5, 10))])
    ped = local_gdf([dict(osm_id=1, highway="footway", name=None,
                          geometry=__import__("shapely").LineString([(0, 0), (500, 0)]))])
    ped["length_m"] = 500.0
    parks_ = local_gdf([dict(source_id="osm/way/1", name="Test Park", kind="park",
                             source="osm", is_baseline=True, geometry=sq(300, 300, 100))])
    dem = local_gdf([dict(GEOID="1", pop_total=1000, acs_year=2024,
                          geometry=sq(-1300, -1300, 2600))])
    for c in VULN_COLS:
        dem[c] = 50.0
    return parcels, buildings, ped, parks_, dem


def providers(cache, fail=()):
    parcels, buildings, ped, parks_, dem = synthetic_layers()
    b = StaticProvider("buildings", buildings, cache=cache)
    pk = StaticProvider("parks", parks_, cache=cache)
    p = ParcelsProvider(cache=cache, buildings=b, parks=pk)
    p._fetch = lambda sa: (p._derive(parcels.copy(), sa, _prov("parcels")), _prov("parcels"))
    out = {"buildings": b, "parcels": p,
           "ped_network": StaticProvider("ped_network", ped, cache=cache),
           "parks": pk,
           "demographics": StaticProvider("demographics", dem, cache=cache)}
    for f in fail:
        out[f] = FailingProvider(f, cache=cache)
    p.buildings, p.parks = out["buildings"], out["parks"]  # same wiring as default_providers
    return out


def _prov(layer):
    from hcd_core.data.provenance import Provenance
    return Provenance(layer, f"test {layer}", "t", "t", "t", 3.0)


def test_full_profile(sa, cache):
    prof = describe_community(sa, providers(cache))
    assert prof.gaps == []
    L = prof.layers
    assert set(L) == {"buildings", "parcels", "ped_network", "parks", "demographics",
                      "park_access", "sites"}
    assert L["sites"]["n_sites"] == 1 and "sites" in prof.results
    assert L["parcels"]["n"] == 2 and L["parcels"]["n_acquirable"] == 1
    assert L["parcels"]["n_occupied_housing"] == 1
    assert L["ped_network"]["km"] == 0.5
    assert L["parks"]["ha"] == 1.0 and L["parks"]["named"] == ["Test Park"]
    acc = L["park_access"]
    # BG square 2.6 km covers the whole 1.2 km circle → pop apportioned by area share
    assert 0 < acc["pop_in_study_area"] < 1000
    expected = np.pi * 1200**2 / 2600**2 * 1000
    assert abs(acc["pop_in_study_area"] - expected) / expected < 0.01
    assert 0 < acc["pct_within_400m_at_best"] < 100
    assert "upper bound" in acc["method"]
    assert len(prof.provenance) == 5
    assert not profile_to_frame(prof).empty
    assert any("Euclidean" in c for c in prof.caveats)


def test_failures_become_gaps_not_defaults(sa, cache):
    prof = describe_community(sa, providers(cache, fail=("parks",)))
    layers = {g["layer"] for g in prof.gaps}
    assert layers == {"parks", "park_access"}
    assert "simulated outage" in next(g["reason"] for g in prof.gaps if g["layer"] == "parks")
    assert "parks" not in prof.layers and "parcels" in prof.layers


def test_buildings_down_blocks_acquirability(sa, cache):
    pv = providers(cache, fail=("buildings",))
    pv["parcels"].buildings = pv["buildings"]
    prof = describe_community(sa, pv)
    assert prof.layers["parcels"]["n_acquirable"] == 0
    assert prof.layers["parcels"]["n_occupied_housing"] is None
    assert any("Occupancy or existing-park status unknown" in c for c in prof.caveats)
    # degraded parcels must not be cached: next run with buildings back recomputes
    assert not list((cache.root / "parcels").glob("*.json"))
    prof2 = describe_community(sa, providers(cache))
    assert prof2.layers["parcels"]["n_acquirable"] == 1


def test_profile_json_serialisable(sa, cache):
    import json
    json.dumps(describe_community(sa, providers(cache)).to_dict(), default=str)


_ = (gpd, pd)
