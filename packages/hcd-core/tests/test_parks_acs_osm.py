import pandas as pd
from conftest import local_gdf, sq

from hcd_core.data.providers import acs, osm, parks


def _pt(lon, lat):
    return {"lon": lon, "lat": lat}


def test_osm_way_and_multipolygon_relation():
    ring = [_pt(0, 0), _pt(0, 1), _pt(1, 1), _pt(1, 0), _pt(0, 0)]
    hole = [_pt(.4, .4), _pt(.4, .6), _pt(.6, .6), _pt(.6, .4), _pt(.4, .4)]
    js = {"elements": [
        {"type": "way", "id": 1, "tags": {"leisure": "park", "name": "A"}, "geometry": ring},
        {"type": "way", "id": 2, "tags": {"leisure": "park"}, "geometry": ring[:3]},  # open
        {"type": "relation", "id": 3, "tags": {"leisure": "park", "name": "B"}, "members": [
            {"role": "outer", "geometry": ring[:3]}, {"role": "outer", "geometry": ring[2:]},
            {"role": "inner", "geometry": hole}]},
    ]}
    g = parks.osm_elements_to_polygons(js)
    assert g["source_id"].tolist() == ["osm/way/1", "osm/relation/3"]
    assert abs(g.geometry.iloc[1].area - 0.96) < 1e-9


def test_parks_query_excludes_grass():
    q = parks.parks_query((0, 0, 1, 1))
    assert "grass" not in q and "pitch" not in q and "playground" in q


def _parks_provider(osm_gdf, ps_gdf, cache, **kw):
    p = parks.ParksProvider(cache=cache, use_cache=False, **kw)
    p._fetch_osm = lambda sa: (osm_gdf, "mirror")
    if isinstance(ps_gdf, Exception):
        def boom(sa):
            raise ps_gdf
        p._fetch_parkserve = boom
    else:
        p._fetch_parkserve = lambda sa: ps_gdf
    return p


def test_parks_reports_disagreement_and_marks_baseline(sa, cache):
    o = local_gdf([dict(source_id="osm/way/1", name="Big", kind="park",
                        geometry=sq(0, 0, 200)),
                   dict(source_id="osm/way/2", name=None, kind="playground",
                        geometry=sq(10, 10, 20))])  # inside Big — not double counted
    ps = local_gdf([dict(source_id="parkserve/1", name="Big", kind="park",
                         geometry=sq(0, 0, 100))])
    r = _parks_provider(o, ps, cache).fetch(sa)
    notes = " | ".join(r.provenance.notes)
    assert "4.00 ha" in notes and "1.00 ha" in notes
    assert "disagreement 75%" in notes and "EXCEEDS" in notes
    assert r.gdf.groupby("source")["is_baseline"].all().to_dict() == {
        "osm": True, "parkserve": False}


def test_parks_one_source_down_is_visible(sa, cache):
    o = local_gdf([dict(source_id="osm/way/1", name="A", kind="park", geometry=sq(0, 0, 50))])
    r = _parks_provider(o, ConnectionError("down"), cache, baseline="parkserve").fetch(sa)
    notes = " | ".join(r.provenance.notes)
    assert "parkserve UNAVAILABLE" in notes and "fell back to osm" in notes
    assert r.gdf["is_baseline"].all()


def test_acs_parse_masks_sentinels_and_derives():
    header = ["NAME", *acs.ACS_VARS, "state", "county", "tract", "block group"]
    vals = {k: "0" for k in acs.ACS_VARS}
    vals |= {"B01003_001E": "1000", "C17002_001E": "1000", "C17002_002E": "100",
             "C17002_003E": "200", "B25003_001E": "400", "B25003_003E": "300",
             "B25044_001E": "400", "B25044_003E": "-666666666", "B25044_010E": "40",
             "B03002_001E": "1000", "B03002_003E": "250", "B01001_003E": "50",
             "B01001_027E": "50", "B01001_020E": "25", "B01001_044E": "25"}
    rows = [header, ["BG 1", *vals.values(), "25", "013", "800100", "1"]]
    d = acs.derive_vulnerability(acs.parse_acs(rows, 2024))
    r = d.iloc[0]
    assert r["GEOID"] == "250138001001" and r["acs_year"] == 2024
    assert r["pct_poverty"] == 30 and r["pct_renter"] == 75 and r["pct_poc"] == 75
    assert r["pct_under_18"] == 10 and r["pct_over_65"] == 5
    assert pd.isna(r["pct_no_vehicle"])  # suppressed input → unknown, not zero


def test_ways_to_edges_and_components():
    js = {"elements": [
        {"type": "node", "id": i, "lon": -72.6 + i * 1e-4, "lat": 42.12} for i in range(6)
    ] + [
        {"type": "way", "id": 10, "nodes": [0, 1, 2], "tags": {"highway": "footway"}},
        {"type": "way", "id": 11, "nodes": [4, 5], "tags": {"highway": "residential"}},
        {"type": "way", "id": 12, "nodes": [3, 99], "tags": {"highway": "path"}},  # dangling
    ]}
    g, G = osm.ways_to_edges(js)
    assert g["osm_id"].tolist() == [10, 11]
    assert G.number_of_nodes() == 5


def test_census_missing_key_html_is_a_clear_error(sa, cache, monkeypatch):
    import pytest
    from conftest import FakeResponse

    from hcd_core.data.http import SourceUnavailable

    html = "<html><head><title>Missing Key</title></head></html>"

    class S:
        def get(self, *a, **k):
            return FakeResponse(200, ValueError("not json"), text=html)
    monkeypatch.setattr(acs, "session", lambda: S())
    monkeypatch.delenv("CENSUS_API_KEY", raising=False)
    with pytest.raises(SourceUnavailable, match="Missing Key.*CENSUS_API_KEY is not set"):
        acs.DemographicsProvider(cache=cache)._acs(sa)


def test_short_error_is_one_line():
    from hcd_core.data.base import short_error
    assert short_error(OSError("IO Error: boom\n\nLINE 3: ...")) == "OSError: IO Error: boom"


def test_parks_margin_keeps_edge_parks_but_areas_count_inside_only(sa, cache):
    o = local_gdf([dict(source_id="osm/way/1", name="In", kind="park", geometry=sq(0, 0, 100)),
                   dict(source_id="osm/way/2", name="Edge", kind="park",
                        geometry=sq(1400, 0, 100)),   # 200 m outside the 1.2 km circle
                   dict(source_id="osm/way/3", name="Far", kind="park",
                        geometry=sq(3000, 0, 100))])  # beyond the 800 m margin
    r = _parks_provider(o, local_gdf([]), cache).fetch(sa)
    got = r.gdf.set_index("name")
    assert set(got.index) == {"In", "Edge"}
    assert got.loc["In", "in_study_area"] and not got.loc["Edge", "in_study_area"]
    assert "osm: 2 polygons, 1.00 ha" in " | ".join(r.provenance.notes)


def test_edge_park_credits_residents_inside(sa):
    from hcd_core.describe import park_coverage
    p = local_gdf([dict(source_id="e", source="osm", is_baseline=True,
                        geometry=sq(1250, -50, 100))])       # just outside the circle
    d = local_gdf([dict(GEOID="1", pop_total=100, geometry=sq(900, -300, 600))])
    acc = park_coverage(p, d, sa)
    assert acc["pct_within_400m_at_best"] > 50


def test_conflate_parks_keeps_osm_and_fills_gaps_without_overlap():
    import shapely
    from conftest import SA, local_gdf, sq

    from hcd_core.data.providers.parks import conflate_parks

    osm = local_gdf([dict(name="Franklin Square Park", source="osm", is_baseline=True,
                          geometry=sq(0, 0, 50))])
    off = local_gdf([
        dict(NAME="FRANKLIN SQUARE", geometry=sq(2, 2, 50)),      # same park, shifted 2 m
        dict(NAME="VAN DUYN FIELD", geometry=sq(200, 0, 80)),     # missing from OSM
        dict(NAME="SLIVER", geometry=sq(50, 0, 5, 50)),           # 5 m strip beside OSM
    ])
    out, n = conflate_parks(osm, off, SA.analysis_crs)
    assert n == {"official_matched_to_osm": 1, "official_added": 1,
                 "official_dropped_as_sliver": 1}
    assert out.loc[out.source == "osm", "official_name"].iloc[0] == "FRANKLIN SQUARE"
    g = out.geometry.to_numpy()
    assert sum(g[0].intersection(x).area for x in g[1:]) == 0
    assert shapely.union_all(g).area > 50 * 50 + 70 * 70
