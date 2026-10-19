import math

import pytest

from hcd_core.models.study_area import KNOWN_AREAS, resolve_study_area


@pytest.mark.parametrize("name,key", [
    ("springfield_ma", "springfield_ma"),
    ("Springfield, MA", "springfield_ma"),
    ("  springfield   MA ", "springfield_ma"),
    ("Brightwood", "springfield_ma"),
    ("Springfield, MA — North End", "springfield_ma"),
    ("Syracuse, NY", "syracuse_ny"),
])
def test_resolve(name, key):
    assert resolve_study_area(name).key == key


def test_unknown_place_is_an_error_not_a_guess():
    with pytest.raises(KeyError, match="known:"):
        resolve_study_area("Hanover, NH")


def test_polygon_is_true_circle_in_metres(sa):
    assert sa.area_km2 == pytest.approx(math.pi * 1.2**2, rel=0.002)
    xmin, ymin, xmax, ymax = sa.bbox
    assert xmin < sa.lon < xmax and ymin < sa.lat < ymax


def test_fingerprint_stable_and_distinct():
    a, b = KNOWN_AREAS["springfield_ma"], KNOWN_AREAS["syracuse_ny"]
    assert a.fingerprint == KNOWN_AREAS["springfield_ma"].fingerprint
    assert a.fingerprint != b.fingerprint


def test_city_boundary_study_area():
    from hcd_core.models.study_area import KNOWN_AREAS

    city = KNOWN_AREAS["syracuse_city"]
    assert city.boundary is not None and abs(city.area_km2 - 66.4) < 0.5
    assert city.buffered_polygon(800).contains(city.polygon)
    # circle areas keep their pre-0009 fingerprint (cache keys)
    assert "boundary_file" not in str(KNOWN_AREAS["syracuse_ny"].fingerprint)
    assert KNOWN_AREAS["syracuse_ny"].boundary is None


def test_city_catalog_only_syracuse_selectable():
    from hcd_core.models import cities

    assert "New York" in cities.states() and len(cities.states()) > 40
    syr = cities.find("Syracuse", "New York")
    assert syr is not None and syr.geoid == "3673000"
    assert cities.support(syr).study_area == "syracuse_city"
    assert cities.support(cities.find("Rochester", "New York")) is None
    assert next(c.name for c in cities.cities("New York", "syrac")) == "Syracuse"
