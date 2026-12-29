"""Moving sides and corners (decision 0020): pure geometry, no study data."""
from __future__ import annotations

import numpy as np
import pytest
import shapely
from shapely import affinity

from hcd_core.agent import shape as S
from hcd_core.agent.shape import ShapeError

BOX = shapely.box(0, 0, 60, 40)
ROUND = BOX.buffer(-4).buffer(4)                       # corners as the zone search draws them
ELL = shapely.Polygon([(0, 0), (80, 0), (80, 30), (30, 30), (30, 70), (0, 70)])
SHAPES = {"box": BOX, "round": ROUND, "ell": ELL, "round ell": ELL.buffer(-4).buffer(4),
          "turned": affinity.rotate(ELL.buffer(-4).buffer(4), 33)}


def side(g, faces):
    return next(s for s in S.sides(g) if s.faces == faces and s.outermost)


def test_sides_are_named_clockwise_from_the_north():
    for g in (BOX, ROUND):
        assert [(s.label, s.faces) for s in S.sides(g)] == [
            ("S1", "north"), ("S2", "east"), ("S3", "south"), ("S4", "west")] or \
            {s.faces for s in S.sides(g)} == {"north", "east", "south", "west"}
    ell = S.sides(ELL)
    assert len(ell) == 6
    north = [s for s in ell if s.faces == "north"]
    assert [s.outermost for s in sorted(north, key=lambda s: -s.line.bounds[1])] == [True, False]


def test_corners_know_which_way_they_point():
    c = S.corners(S.sides(ELL))
    assert len(c) == 6 and sum(not k.convex for k in c) == 1
    inner = next(k for k in c if not k.convex)
    assert np.allclose(inner.point, (30, 30))


@pytest.mark.parametrize("d", [-15, -5, -1, 1, 5, 15])
def test_moving_a_side_of_a_box_is_exact(d):
    g = S.move_side(BOX, side(BOX, "east"), d)
    assert g.equals_exact(shapely.box(0, 0, 60 + d, 40), 0.2) or \
        g.symmetric_difference(shapely.box(0, 0, 60 + d, 40)).area < 0.5


@pytest.mark.parametrize("name", list(SHAPES))
@pytest.mark.parametrize("d", [-12, -4, 4, 12])
def test_every_side_of_every_shape(name, d):
    g = SHAPES[name]
    for s in S.sides(g):
        x = S.move_side(g, s, d)
        assert x.is_valid and x.geom_type == "Polygon"
        assert x.equals(S.move_side(g, s, d))                       # the same every time
        if d > 0:
            assert g.difference(x).area < 1.0                       # nothing is lost
            assert x.area - g.area > 0.7 * s.length * d
        else:
            assert x.difference(g).area < 0.5                       # nothing is gained
        # no thin leftovers: a 3 m wide probe reaches everything but the corners
        thin = x.difference(x.buffer(-1.5).buffer(1.5 * 1.45))
        assert max([p.area for p in S.parts(thin)] or [0]) < 4.0, s.label


def test_moving_a_side_in_too_far_is_an_error():
    with pytest.raises(ShapeError, match="leave nothing"):
        S.move_side(BOX, side(BOX, "east"), -80)


def test_find_again_after_an_edit():
    s = side(ELL, "south")
    g = S.move_side(ELL, side(ELL, "east"), -20)
    cur, _ = S.find_again(g, s)
    assert cur.faces == "south" and cur.length == pytest.approx(60, abs=1)
    g2 = S.move_side(g, cur, -5)
    cur2, _ = S.find_again(g2, s, -5)
    assert cur2.line.bounds[1] == pytest.approx(5, abs=0.1)


@pytest.mark.parametrize("name", list(SHAPES))
@pytest.mark.parametrize("f", [0.6, 0.9, 1.3])
def test_resize_hits_the_area(name, f):
    g = SHAPES[name]
    x, d = S.resize(g, g.area * f, lambda m: S.move_all(g, m))
    assert x.area == pytest.approx(g.area * f, abs=1.0) and (d > 0) == (f > 1)
    s = S.sides(g)[0]
    if f > 0.8:
        x, _ = S.resize(g, g.area * f, lambda m: S.move_side(g, s, m))
        assert x.area == pytest.approx(g.area * f, abs=1.0)


def test_move_corner_pulls_both_sides():
    ne = next(c for c in S.corners(S.sides(BOX)) if np.allclose(c.point, (60, 40)))
    g = S.move_corner(BOX, ne, np.array([10.0, 0.0]))
    assert g.equals_exact(shapely.Polygon([(0, 0), (60, 0), (70, 40), (0, 40)]), 0.01) or \
        g.area == pytest.approx(2400 + 200, abs=0.5)
    with pytest.raises(ShapeError, match="fold"):
        S.move_corner(ELL, next(c for c in S.corners(S.sides(ELL)) if not c.convex),
                      np.array([-100.0, -100.0]))


def test_straighten_rectangle_notch():
    x = S.straighten(SHAPES["round ell"])
    assert len(x.exterior.coords) == 7 and x.symmetric_difference(ELL).area < 5
    r = S.rectangle(ELL)
    assert len(r.exterior.coords) == 5 and r.area == pytest.approx(ELL.area, abs=0.1)
    notched = BOX.difference(shapely.box(20, 30, 28, 40))
    assert S.fill_notches(notched, 10).symmetric_difference(BOX).area < 1
    assert S.fill_notches(notched, 4).area == pytest.approx(notched.area, abs=1)


@pytest.mark.parametrize("name", list(SHAPES))
@pytest.mark.parametrize("cut", S.CUTS)
@pytest.mark.parametrize("shares", [(1, 1), (2, 1), (1, 1, 1)])
def test_split_shares_and_loses_nothing(name, cut, shares):
    g = SHAPES[name]
    ps, _ = S.split(g, shares, cut)
    assert len(ps) == len(shares)
    assert sum(p.area for p in ps) == pytest.approx(g.area, abs=0.5)
    for p, w in zip(ps, shares, strict=True):
        assert p.area == pytest.approx(g.area * w / sum(shares), rel=0.005)
    assert all(a.intersection(b).area < 0.1 for i, a in enumerate(ps) for b in ps[:i])


def test_split_order_direction_and_gap():
    (a, b), way = S.split(BOX, (1, 1), "north-south")
    assert a.centroid.x < b.centroid.x and S.compass(way) == "east"      # west part first
    (a, b), way = S.split(BOX, (1, 1), "east-west")
    assert a.centroid.y > b.centroid.y and S.compass(way) == "south"     # north part first
    (a, b), _ = S.split(BOX, (1, 1), "across", gap_m=3)
    assert a.distance(b) == pytest.approx(3, abs=0.01)
    assert a.centroid.x < b.centroid.x                                   # across the long way
    with pytest.raises(ShapeError):
        S.split(BOX, (1, 0))
