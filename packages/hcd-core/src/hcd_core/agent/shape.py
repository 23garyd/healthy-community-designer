"""Changing a polygon's shape by its sides and corners (decision 0020).

Claude says *which side* and *how far*; the code here moves it. A shape's outline is read
as a short list of named **sides** (S1, S2 …, clockwise from the north) and the **corners**
between them, so an instruction such as "pull the Fitch St side in 8 m" never needs a
coordinate, and the same instruction always gives the same shape.

Everything is a pure function of its inputs: geometry in, geometry out, in a metric CRS.
What a shape borders, and whether the result breaks a rule, is the workspace's business.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import shapely
from shapely import affinity

COMPASS = ("north", "north-east", "east", "south-east", "south", "south-west", "west",
           "north-west")
#: outline detail ignored when looking for sides, and the turn that makes a corner
DETAIL_M = 2.0
TURN_DEG = 25.0
#: runs shorter than this are part of a corner, not a side
MIN_SIDE_M = 6.0
#: how far past a rounded corner a moved side may reach to meet its neighbour
CORNER_REACH_M = 12.0
#: pieces smaller than this are dropped after an edit
CRUMB_M2 = 25.0
#: thin leftovers up to twice this wide are removed along an edited side
SPIKE_M = 4.0


class ShapeError(ValueError):
    """The edit cannot be drawn (not: the edit breaks a rule)."""


@dataclass
class Side:
    label: str
    line: shapely.LineString        # clockwise along the outline
    normal: np.ndarray              # unit vector pointing out of the shape
    faces: str
    outermost: bool = False         # nothing of the shape lies further that way

    @property
    def length(self) -> float:
        return self.line.length


@dataclass
class Corner:
    label: str
    before: Side                    # the side that ends here (clockwise)
    after: Side                     # … and the one that starts here
    point: np.ndarray
    convex: bool


def compass(v) -> str:
    ang = math.degrees(math.atan2(v[0], v[1])) % 360
    return COMPASS[int((ang + 22.5) // 45) % 8]


def vector(direction: str) -> np.ndarray:
    d = str(direction).strip().lower().replace(" ", "-").replace("_", "-")
    short = {"n": 0, "ne": 1, "e": 2, "se": 3, "s": 4, "sw": 5, "w": 6, "nw": 7,
             "northeast": 1, "southeast": 3, "southwest": 5, "northwest": 7}
    i = COMPASS.index(d) if d in COMPASS else short.get(d)
    if i is None:
        raise ShapeError(f"direction must be one of {', '.join(COMPASS)}; got {direction!r}")
    a = math.radians(45 * i)
    return np.array([math.sin(a), math.cos(a)])


def parts(g) -> list:
    if g is None or g.is_empty:
        return []
    return [p for p in shapely.get_parts(g, return_index=False).tolist()
            if p.geom_type == "Polygon" and p.area > 0] if g.geom_type != "Polygon" else [g]


def union(gs):
    return shapely.union_all([x for x in gs if x is not None and not x.is_empty])


def clean(g, min_m2: float = CRUMB_M2):
    """Valid polygons only, crumbs dropped. A shape that is itself tiny is kept."""
    if g is None or g.is_empty:
        return None
    ps = sorted((p for x in parts(shapely.make_valid(g)) for p in parts(x)),
                key=lambda p: -p.area)
    if not ps:                                  # make_valid can nest collections
        ps = [p for p in shapely.get_parts(shapely.make_valid(g)) if p.geom_type == "Polygon"]
    keep = [p for p in ps if p.area >= min_m2] or ps[:1]
    return union(keep) if keep else None


def main_part(g):
    ps = parts(g)
    if not ps:
        raise ShapeError("there is no shape to edit")
    return max(ps, key=lambda p: p.area)


# ------------------------------------------------------------------ reading a shape
def _ring(p, detail: float = DETAIL_M) -> np.ndarray:
    s = shapely.simplify(shapely.Polygon(p.exterior), detail)
    if s.is_empty or s.geom_type != "Polygon":
        s = shapely.Polygon(p.exterior)
    s = shapely.Polygon(s.exterior)
    c = np.asarray(s.exterior.coords)[:-1]
    if s.exterior.is_ccw:
        c = c[::-1]
    k = int(np.argmax(c[:, 1] * 1e3 + c[:, 0]))      # start at the northernmost vertex
    return np.roll(c, -k, axis=0)


def _outline(p) -> np.ndarray:
    """Every vertex of the exterior, clockwise."""
    c = np.asarray(p.exterior.coords)[:-1]
    return c[::-1] if p.exterior.is_ccw else c


def _straight_part(full, a, b):
    """The straight run that makes up most of the outline from vertex ``a`` to ``b``, so a
    side is read along its true edge and not from one rounded corner to the next. None if
    the outline there is really curved."""
    i = int(np.argmin(np.hypot(*(full - a).T)))
    j = int(np.argmin(np.hypot(*(full - b).T)))
    n = (j - i) % len(full)
    if n < 2:
        return None
    pts = full[[(i + k) % len(full) for k in range(n + 1)]]
    e = np.diff(pts, axis=0)
    ln = np.hypot(*e.T)
    k = int(np.argmax(ln))
    if ln[k] < 1e-6:
        return None
    u = e[k] / ln[k]
    lo = hi = k
    # as long as the outline stays within 0.3 m of the line through its longest edge
    off = np.abs((pts - pts[k]) @ np.array([-u[1], u[0]]))
    while lo > 0 and off[lo - 1] < 0.3:
        lo -= 1
    while hi < n - 1 and off[hi + 2] < 0.3:
        hi += 1
    x, y = pts[lo], pts[hi + 1]
    x, y = pts[k] + u * ((x - pts[k]) @ u), pts[k] + u * ((y - pts[k]) @ u)
    return np.array([x, y]) if np.hypot(*(y - x)) >= 0.55 * ln.sum() else None


def sides(g, detail: float = DETAIL_M) -> list[Side]:
    """The sides of the shape's largest piece, clockwise from its north."""
    p = main_part(g)
    c = _ring(p, detail)
    n = len(c)
    e = np.roll(c, -1, axis=0) - c
    a = np.degrees(np.arctan2(e[:, 1], e[:, 0]))
    turn = [abs((a[i] - a[i - 1] + 180) % 360 - 180) for i in range(n)]
    starts = [i for i in range(n) if turn[i] > TURN_DEG] or [0]
    full = _outline(p)
    out: list[Side] = []
    for k, s in enumerate(starts):
        end = starts[(k + 1) % len(starts)]
        idx = [s]
        while (idx[-1] + 1) % n != end and len(idx) < n:
            idx.append((idx[-1] + 1) % n)
        pts = c[[*idx, (idx[-1] + 1) % n]]
        run = shapely.LineString(pts).length
        true = _straight_part(full, pts[0], pts[-1])
        pts = pts if true is None else true
        line = shapely.LineString(pts)
        v = pts[-1] - pts[0]
        ln = float(np.hypot(*v))
        if run < MIN_SIDE_M or ln < 1.0:
            continue
        nrm = np.array([-v[1], v[0]]) / ln            # clockwise: left of travel is outside
        out.append(Side("", line, nrm, compass(nrm)))
    if len(out) < 2:
        raise ShapeError("this shape is too small or too round to have sides")
    for i, s in enumerate(out):
        s.label = f"S{i + 1}"
        reach = c @ s.normal
        mine = np.asarray(s.line.coords) @ s.normal
        s.outermost = bool(mine.max() >= reach.max() - 3.0)
    return out


def _cross(a, b) -> float:
    return float(a[0] * b[1] - a[1] * b[0])


def _dir(line, end: bool) -> np.ndarray:
    c = np.asarray(line.coords)
    v = c[-1] - c[-2] if end else c[1] - c[0]
    return v / (np.hypot(*v) or 1.0)


def _meet(a: Side, b: Side):
    """Where side ``a``, carried on, meets side ``b``, carried back; None if they are
    nearly parallel or the point is far from both."""
    p, u = np.asarray(a.line.coords)[-1], _dir(a.line, True)
    q, v = np.asarray(b.line.coords)[0], -_dir(b.line, False)
    d = _cross(u, v)
    if abs(d) < 0.17:
        return None
    t = _cross(q - p, v) / d
    x = p + u * t
    gap = float(np.hypot(*(q - p)))
    if max(np.hypot(*(x - p)), np.hypot(*(x - q))) > max(CORNER_REACH_M, 1.5 * gap):
        return None
    return x


def corners(sd: list[Side]) -> list[Corner]:
    out = []
    for i, a in enumerate(sd):
        b = sd[(i + 1) % len(sd)]
        p, q = np.asarray(a.line.coords)[-1], np.asarray(b.line.coords)[0]
        x = _meet(a, b)
        # clockwise outline: a right turn is a corner that points outward
        out.append(Corner(f"C{i + 1}", a, b, (p + q) / 2 if x is None else x,
                          _cross(_dir(a.line, True), _dir(b.line, False)) < 0))
    return out


def is_sharp(g) -> bool:
    """Straight sides meeting in points (a shape that was straightened), as opposed to the
    rounded corners the zone search draws."""
    p = main_part(g)
    return len(p.exterior.coords) <= 1.5 * len(_ring(p)) + 2


# ------------------------------------------------------------------ moving a side
def _sweep(line, vec):
    c = np.asarray(line.coords)
    quads = [shapely.make_valid(shapely.Polygon([c[i], c[i + 1], c[i + 1] + vec, c[i] + vec]))
             for i in range(len(c) - 1)]
    return union(quads)


def _shift(line, vec):
    return shapely.LineString(np.asarray(line.coords) + vec)


def _tidy(new, old, region, sharp: bool):
    """Remove thin leftovers next to an edit; the rest of the outline is not touched. On a
    rounded shape this also rounds the new corners like the others; on a sharp one, bits
    no bigger than a corner stay. Land that was already that thin in ``old`` stays too:
    editing one end of a narrow strip must not eat the strip."""
    if new is None or new.is_empty:
        return new
    def thin(g, r):
        return g.difference(g.buffer(-r).buffer(r))

    # spikes first; then hairlines that may still tie a corner's crumb to the shape
    for r in (SPIKE_M, 0.75):
        was = thin(old, r)
        lost = thin(new, r).intersection(region)
        lost = parts(lost.difference(was.buffer(0.2)) if not was.is_empty else lost)
        if sharp or r < SPIKE_M:
            lost = [x for x in lost if x.area > r * r / 2]     # corners are not leftovers
        if lost:
            new = new.difference(union(lost).buffer(1e-4))
    return new


def _neighbours(sd: list[Side], s: Side):
    i = next(k for k, x in enumerate(sd) if x.label == s.label)
    return sd[i - 1], sd[(i + 1) % len(sd)]


def _reach(sd, s: Side, outward: bool):
    """The side's line carried on to its corners: to where it meets its neighbours when
    moving out, and just past a rounded outward corner when moving in."""
    prev, nxt = _neighbours(sd, s)
    c = np.asarray(s.line.coords)
    cs = {x.label: x for x in corners(sd)}
    order = [x.label for x in sd]
    before, after = cs[f"C{(order.index(prev.label)) + 1}"], cs[f"C{order.index(s.label) + 1}"]
    head, tail = [], []
    if before.convex:
        gap = float(np.hypot(*(c[0] - np.asarray(prev.line.coords)[-1])))
        if outward and _meet(prev, s) is not None:
            head = [before.point]
        elif not outward:
            head = [c[0] - _dir(s.line, False) * min(gap + 3.0, CORNER_REACH_M)]
    if after.convex:
        gap = float(np.hypot(*(np.asarray(nxt.line.coords)[0] - c[-1])))
        if outward and _meet(s, nxt) is not None:
            tail = [after.point]
        elif not outward:
            tail = [c[-1] + _dir(s.line, True) * min(gap + 3.0, CORNER_REACH_M)]
    return shapely.LineString(np.array([*head, *c, *tail]))


def move_side(g, s: Side, distance: float, sd: list[Side] | None = None):
    """Move one side straight out (distance > 0) or in (< 0) by ``distance`` metres."""
    sd = sd or sides(g)
    sharp = is_sharp(g)
    if distance > 0:
        line = _reach(sd, s, True)
        # the outline can curve inside the straight line we read: also fill from a little
        # way in, so no gap is left between the shape and the new strip
        back = _sweep(_shift(s.line, -s.normal * (DETAIL_M + 0.5)),
                      s.normal * (DETAIL_M + 0.6))
        strip = union([back, _sweep(line, s.normal * distance)])
        caps = []
        for x in corners(sd):                         # the rounded-off bit of each corner
            if x.convex and s.label in (x.before.label, x.after.label) \
                    and _meet(x.before, x.after) is not None:
                caps.append(shapely.make_valid(shapely.Polygon(
                    [np.asarray(x.before.line.coords)[-1], x.point,
                     np.asarray(x.after.line.coords)[0]])).buffer(0.02))
        out = union([g, strip, *caps])
    else:
        line = _reach(sd, s, False)
        # begin outside the side: its curve can bulge past the straight line we read
        strip = _sweep(_shift(line, s.normal * (DETAIL_M + 1.0)),
                       -s.normal * (-distance + DETAIL_M + 1.0))
        out = g.difference(strip)
    out = _tidy(shapely.make_valid(out), g, strip.buffer(CORNER_REACH_M), sharp)
    out = clean(out)
    if out is None:
        raise ShapeError(f"moving that side in {-distance:g} m would leave nothing")
    return out


def move_all(g, distance: float):
    """Every side out (> 0) or in (< 0) by the same distance."""
    kw = {"join_style": "mitre", "mitre_limit": 5.0} if is_sharp(g) else {}
    out = g.buffer(distance, **kw)
    if distance < 0 and not out.is_empty:
        out = out.buffer(-0.5, **kw).buffer(0.5, **kw)
    out = clean(out)
    if out is None:
        raise ShapeError(f"moving every side in {-distance:g} m would leave nothing")
    return out


def find_again(g, was: Side, moved: float = 0.0) -> tuple[Side, list[Side]]:
    """Side ``was`` of an earlier version of the shape, in ``g``: the side facing the same
    way that lies closest to where ``was`` (moved out by ``moved``) should be now."""
    sd = sides(g)
    ref = _shift(was.line, was.normal * moved)
    best, score = None, 1e9
    for s in sd:
        turn = math.degrees(math.acos(float(np.clip(s.normal @ was.normal, -1, 1))))
        if turn > 25:
            continue
        near = s.line.buffer(4.0, cap_style="flat").intersection(ref).length
        d = s.line.distance(ref) + turn / 10 + (0 if near > 0.25 * min(s.length, ref.length)
                                                else 10)
        if d < score:
            best, score = s, d
    if best is None or score > 9:
        raise ShapeError(f"after the earlier change the {was.faces} side {was.label} is gone")
    return best, sd


def resize(g, target_m2: float, move):
    """``move(d)`` → shape; find the ``d`` that gives ``target_m2``. → (shape, d)"""
    now = g.area
    grow = target_m2 > now
    hi, last = 1.0, g
    while True:                                       # bracket the answer
        try:
            x = move(hi if grow else -hi)
        except ShapeError:
            x = None
        a = 0.0 if x is None else x.area
        if (a >= target_m2) if grow else (a <= target_m2):
            break
        last = last if x is None else x
        hi *= 1.7
        if hi > 250:
            raise ShapeError(f"cannot reach {target_m2 / 1e4:.2f} ha that way; the closest "
                             f"it gets is {last.area / 1e4:.2f} ha")
    lo = 0.0
    best, bd = g, 0.0
    for _ in range(40):
        m = (lo + hi) / 2
        try:
            x = move(m if grow else -m)
            a = x.area
        except ShapeError:
            x, a = None, 0.0
        if x is not None and abs(a - target_m2) < abs(best.area - target_m2):
            best, bd = x, m if grow else -m
        if abs(a - target_m2) < 0.5:
            break
        if (a < target_m2) == grow:
            lo = m
        else:
            hi = m
    if abs(best.area - target_m2) > max(0.02 * target_m2, 10):
        raise ShapeError(f"cannot reach {target_m2 / 1e4:.2f} ha that way; the closest is "
                         f"{best.area / 1e4:.2f} ha")
    return best, bd


# ------------------------------------------------------------------ corners, outline
def move_corner(g, c: Corner, vec: np.ndarray):
    """Drag one corner by ``vec``; the two sides that meet there follow it."""
    p = main_part(g)
    a0, b1 = np.asarray(c.before.line.coords)[0], np.asarray(c.after.line.coords)[-1]
    full = _outline(p)

    def at(x):
        return int(np.argmin(np.hypot(*(full - x).T)))

    i, j = at(a0), at(b1)
    keep = []                                   # the outline from the far end back round
    k = j
    while True:
        keep.append(full[k])
        if k == i:
            break
        k = (k + 1) % len(full)
    new = shapely.Polygon([*keep, c.point + vec])
    if not new.is_valid or new.area < CRUMB_M2:
        raise ShapeError("moving that corner so far would fold the shape over itself; use a "
                         "shorter distance")
    holes = [shapely.Polygon(h) for h in p.interiors]
    new = new.difference(union(holes)) if holes else new
    rest = [x for x in parts(g) if x is not p and not x.equals(p)]
    return clean(union([new, *rest]))


def straighten(g, detail_m: float = 3.0):
    """Straight sides that meet in sharp corners: curves, small steps and notches up to
    about ``detail_m`` deep disappear."""
    out = []
    for p in parts(g):
        q, d = shapely.simplify(shapely.Polygon(p.exterior), detail_m), detail_m
        while d > 0.2 and (q.is_empty or q.symmetric_difference(
                shapely.Polygon(p.exterior)).area > 0.15 * p.area):
            d /= 2                                    # too coarse for a shape this small
            q = shapely.simplify(shapely.Polygon(p.exterior), d)
        try:
            sd = sides(shapely.Polygon(p.exterior), d)   # true edges, not chords
        except ShapeError:
            out.append(q)
            continue
        pts = []
        for c in corners(sd):
            if _meet(c.before, c.after) is not None:
                pts.append(c.point)
            else:
                pts += [np.asarray(c.before.line.coords)[-1], np.asarray(c.after.line.coords)[0]]
        new = shapely.Polygon(pts) if len(pts) >= 3 else q
        # rebuilt from its sides only if that is still the same shape
        same = new.is_valid and new.symmetric_difference(p).area < 0.25 * p.area
        new = new if same else q
        holes = [shapely.Polygon(h) for h in p.interiors if shapely.Polygon(h).area > CRUMB_M2]
        out.append(new.difference(union(holes)) if holes else new)
    return clean(union(out))


def fill_notches(g, width_m: float):
    """Fill gaps and notches in the outline up to ``width_m`` wide."""
    r = width_m / 2 + 0.01
    out = g.buffer(r, join_style="mitre", mitre_limit=2.0).buffer(-r, join_style="mitre",
                                                                  mitre_limit=2.0)
    return clean(union([g, out]))


def rectangle(g):
    """A rectangle of the same area, centred on the shape and turned the way it lies."""
    p = main_part(g)
    box = shapely.minimum_rotated_rectangle(p)
    f = math.sqrt(g.area / box.area)
    c = p.centroid
    b = affinity.scale(box, f, f, origin="center")
    return affinity.translate(b, c.x - b.centroid.x, c.y - b.centroid.y)


def shift(g, vec):
    return affinity.translate(g, float(vec[0]), float(vec[1]))


def rotate(g, degrees_clockwise: float):
    return affinity.rotate(g, -float(degrees_clockwise), origin="centroid")


# ------------------------------------------------------------------ splitting
def _long_axis(g) -> np.ndarray:
    c = np.asarray(shapely.minimum_rotated_rectangle(g).exterior.coords)
    u, v = c[1] - c[0], c[2] - c[1]
    w = u if np.hypot(*u) >= np.hypot(*v) else v
    return w / np.hypot(*w)


CUTS = ("across", "along", "north-south", "east-west")


def split(g, shares=(1, 1), cut: str = "across", gap_m: float = 0.0,
          along: np.ndarray | None = None) -> tuple[list, np.ndarray]:
    """Cut a shape into ``len(shares)`` parts whose areas are in the ratio ``shares``.

    ``cut``: the cutting line runs *across* the long way (default), *along* it,
    *north-south* or *east-west*; ``along``: a direction it runs parallel to instead.
    ``gap_m`` leaves a strip between the parts, for a path. → (parts, the direction from
    the first part to the last)."""
    f = np.asarray([float(x) for x in shares])
    if not 2 <= len(f) <= 6 or (f <= 0).any():
        raise ShapeError("split into 2 to 6 parts with positive shares")
    f = f / f.sum()
    ax = _long_axis(g)
    if along is not None:
        t = np.array([-along[1], along[0]])
    elif cut not in CUTS:
        raise ShapeError(f"cut must be one of {', '.join(CUTS)}")
    else:                                             # t: the direction the cuts step along
        t = {"across": ax, "along": np.array([-ax[1], ax[0]]),
             "north-south": np.array([1.0, 0.0]), "east-west": np.array([0.0, -1.0])}[cut]
    # first part = north, or west when the cut runs north-south: the order people read
    if along is not None or cut in ("across", "along"):
        t = -t if (t[1] > 0.1 or (abs(t[1]) <= 0.1 and t[0] < 0)) else t
    n = np.array([-t[1], t[0]])
    c = shapely.get_coordinates(g)
    lo, hi = float((c @ t).min()), float((c @ t).max())
    mid, w = float((c @ n).mean()), float(np.ptp(c @ n)) + 10

    def slab(a, b):
        q = [t * a + n * (mid - w), t * b + n * (mid - w), t * b + n * (mid + w),
             t * a + n * (mid + w)]
        return g.intersection(shapely.Polygon(q))

    cuts, total = [], g.area
    for want in np.cumsum(f)[:-1]:
        a, b = lo, hi
        for _ in range(50):
            m = (a + b) / 2
            a, b = (m, b) if slab(lo - 1, m).area < want * total else (a, m)
        cuts.append((a + b) / 2)
    edges = [lo - 1, *cuts, hi + 1]
    h = max(float(gap_m), 0.0) / 2
    out = []
    for k in range(len(f)):
        a = edges[k] + (h if k else 0)
        b = edges[k + 1] - (h if k < len(f) - 1 else 0)
        x = clean(slab(a, b), min_m2=1.0) if b > a else None
        if x is None:
            raise ShapeError("one of the parts would be empty; use fewer parts or a narrower gap")
        out.append(x)
    return out, t
