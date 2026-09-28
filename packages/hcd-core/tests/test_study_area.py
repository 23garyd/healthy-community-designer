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
