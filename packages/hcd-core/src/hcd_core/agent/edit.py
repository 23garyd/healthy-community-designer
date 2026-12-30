"""``edit_geometry``: Claude changes a shape, and the change takes effect (decision 0020).

``describe`` reads a zone, proposal or park as named sides and corners with what each one
borders. ``edit`` runs a list of typed operations on it. Two rules set this apart from the
``propose_*`` tools:

* **It is done, not proposed.** The edited shape replaces the old one in the design at
  once; ``undo`` brings the old one back exactly as it was.
* **It is never refused for breaking a rule.** The shape is drawn as asked, and
  ``concerns`` lists, with measured values, everything a planner should know: buildings,
  streets, lots that are not available, size limits. Only edits that cannot be *drawn*
  raise an error (nothing left, a side that does not exist).
"""
from __future__ import annotations

import dataclasses

import numpy as np
import shapely

from hcd_core.agent import shape as S
from hcd_core.agent.shape import ShapeError
from hcd_core.params import SLIVER_M

OPS = ("move_side", "move_corner", "resize", "straighten", "fill_notches", "rectangle",
       "shift", "rotate", "add_parcels", "remove_parcels", "keep_distance", "split")
MAX_OPS = 8
#: a sliver of a neighbour's lot smaller than this is within the parcel data's accuracy
MIN_LOT_M2 = 15.0


# ------------------------------------------------------------------ which shape
def is_edit(pr) -> bool:
    return "edits" in pr.params


def resolve(ws, fid: str) -> str:
    """The shape ``fid`` stands for now: a zone that became a proposal, or a proposal that
    was edited, is followed to its current version."""
    fid = str(fid).strip()
    if fid in ws.proposals:
        pr = ws.proposals[fid]
        while pr.status == "superseded" and pr.superseded_by in ws.proposals:
            pr = ws.proposals[pr.superseded_by]
            group = _live_group(ws, pr)
            if len(group) > 1:
                raise ShapeError(f"{fid} was split into {', '.join(group)}; say which part")
        if pr.action == "search_settings":
            raise ShapeError(f"{fid} changes search settings; it has no shape")
        if pr.status not in ("pending", "applied") or pr.geometry is None:
            raise ShapeError(f"{fid} is {pr.status}; it is not on the map")
        return pr.proposal_id
    if ws.zones is not None and fid in ws.zones.index:
        live = [p for p in ws.proposals.values() if p.status in ("pending", "applied")
                and p.geometry is not None and fid in p.target.split("+")]
        done = [p for p in live if p.status == "applied"]
        if len(done) > 1:
            raise ShapeError(f"{fid} is now {', '.join(p.proposal_id for p in done)}; say "
                             "which one")
        # what is in the design, else the latest suggestion, else the zone itself
        return (done or live[-1:])[0].proposal_id if live else fid
    if fid in ws.parks.index:
        return fid
    raise KeyError(f"no zone, proposal or park with id {fid!r}")


def _live_group(ws, pr) -> list[str]:
    return [i for i in pr.params.get("group", [pr.proposal_id])
            if i in ws.proposals and ws.proposals[i].status in ("pending", "applied")]


# ------------------------------------------------------------------ reading
def _street_name(ws, line, normal) -> str | None:
    """The street in front of a side: the one whose right-of-way fills most of the strip
    just outside. Corner lots carry two streets in one address; plain names win."""
    strip = S._sweep(line, normal * 25)
    pc = ws.parcels
    if "street" not in pc:
        return None
    names = pc.iloc[pc.sindex.query(strip, predicate="intersects")]["street"].dropna()
    near = S._sweep(line, normal * 12)
    best, score = None, 0.0
    for name, n in names.value_counts().items():
        row = ws.street_row([name], line, 12.0)
        a = 0.0 if row.is_empty else near.intersection(row).area
        double = "&" in name or " to " in f" {name.lower()} "
        a *= (0.3 if double else 1.0) * (1 + 0.02 * min(n, 10))
        if a > score:
            best, score = name, a
    if best and ("&" in best or " to " in best.lower()):
        best = best.replace(" To ", " & ").replace(" to ", " & ").split("&")[0].strip()
    return best


def _across(ws, lot, s, reach: float = 60.0):
    """A side that was moved in no longer touches its street: look straight out across the
    rest of its lot. → (street, metres away) if the street comes next."""
    away = []
    for f in (0.25, 0.5, 0.75):
        p = np.asarray(s.line.interpolate(f, normalized=True).coords)[0]
        ray = shapely.LineString([p, p + s.normal * reach])
        row = ws._row.near(ray, 1.0)
        hit = ray.intersection(row) if not row.is_empty else row
        if hit.is_empty:
            continue
        d = shapely.Point(p).distance(hit)
        # only its own lots in between
        others = ws.parcels.iloc[ws.parcels.sindex.query(shapely.LineString(
            [p, p + s.normal * d]), predicate="intersects")]
        if all(r.geometry.equals(lot) or r.get("is_acquirable") for _, r in others.iterrows()):
            away.append(d)
    if len(away) < 2:
        return None
    d = float(np.median(away))
    name = _street_name(ws, S._shift(s.line, s.normal * max(d - 1.0, 0.0)), s.normal)
    return (name, round(d)) if name else None


def borders(ws, g, s) -> dict:
    """What lies just outside a side."""
    strip = S._sweep(s.line, s.normal * 8.0).difference(g)
    if strip.is_empty:
        return {"beyond": "nothing"}
    row = ws._row.near(strip, 2.0)
    if not row.is_empty and strip.intersection(row).area > 0.25 * strip.area:
        return {"beyond": "street", "street": _street_name(ws, s.line, s.normal)}
    prk = strip.intersection(ws._park_block.near(strip)).area
    if prk > 0.4 * strip.area:
        return {"beyond": "existing park"}
    pc = ws.parcels
    sub = pc.iloc[pc.sindex.query(strip, predicate="intersects")]
    best, a = None, 0.0
    for _, r in sub.iterrows():
        x = r.geometry.intersection(strip).area
        if x > a:
            best, a = r, x
    if best is None:
        return {"beyond": "outside the study area"}
    d = ws._parcel_dict(best)
    own = best.geometry.intersection(g).area > 0.3 * best.geometry.area
    out = {"beyond": "the rest of its own lot" if own else "lot", "address": d.get("address"),
           "parcel_id": d["parcel_id"]}
    if own:
        st = _across(ws, best.geometry, s)
        if st:
            out["then_street"], out["street_m_away"] = st
    else:
        out["lot_is"] = ("available (acquirable)" if d.get("acquirable") else "not available"
                         ) + (", public" if d.get("public") else ", private") + (
                             ", has a building" if d.get("built") else "")
    return out


def _street_of(b: dict) -> str | None:
    return b.get("street") or b.get("then_street")


def describe(ws, fid: str) -> dict:
    rid = resolve(ws, fid)
    g = ws.geom_of(rid)
    sd = S.sides(g)
    rows = []
    for s in sd:
        rows.append({"side": s.label, "faces": s.faces, "length_m": round(s.length),
                     **({"outermost": True} if s.outermost else {}), **borders(ws, g, s)})
    ps = S.parts(g)
    box = np.asarray(shapely.minimum_rotated_rectangle(S.main_part(g)).exterior.coords)
    dims = sorted((float(np.hypot(*(box[1] - box[0]))), float(np.hypot(*(box[2] - box[1])))))
    c = np.asarray(S.main_part(g).centroid.coords)[0]
    return {"id": rid, **({"asked_for": fid} if rid != fid else {}),
            "area_ha": round(g.area / 1e4, 3), "about_m": f"{dims[1]:.0f} × {dims[0]:.0f}",
            **({"pieces": len(ps), "note": "sides are those of the largest piece"}
               if len(ps) > 1 else {}),
            "sides": rows,
            "corners": [{"corner": k.label, "between": f"{k.before.label}–{k.after.label}",
                         "position": S.compass(k.point - c), "points": "outward" if k.convex
                         else "inward"} for k in S.corners(sd)]}


def _pick(ws, g, sd, wanted) -> list:
    """Sides by label (S3), direction ("north": the outermost side facing it) or the
    street they front."""
    from hcd_core.agent.workspace import norm_street

    wanted = [wanted] if isinstance(wanted, str) else list(wanted or [])
    if not wanted:
        raise ShapeError("say which side(s): labels from describe_shape, e.g. ['S3']")
    out = []
    for w in wanted:
        w = str(w).strip()
        hit = [s for s in sd if s.label.lower() == w.lower()]
        if not hit:
            try:
                d = S.compass(S.vector(w))
            except ShapeError:
                d = None
            if d:
                # the side that faces it best; outermost ones first, so "the north side"
                # is the edge of the shape and not a step inside it
                v = S.vector(d)
                near = [s for s in sd if float(s.normal @ v) > 0.64]      # within 50°
                near = [s for s in near if s.outermost] or near
                hit = [max(near, key=lambda s: (round(float(s.normal @ v), 1), s.length))] \
                    if near else []
            else:
                hit = [s for s in sd
                       if norm_street(_street_of(borders(ws, g, s)) or "") == norm_street(w)]
        if not hit:
            have = ", ".join(f"{s.label} ({s.faces})" for s in sd)
            raise ShapeError(f"no side {w!r} on this shape; it has {have}")
        out += [h for h in hit if h.label not in {o.label for o in out}]
    return out


# ------------------------------------------------------------------ concerns
def concerns(ws, g, *, addition: bool = False, skip=(), before=None) -> tuple[list, list]:
    """What a planner should know about a shape. → (sentences, short labels). ``before``:
    the shape it replaces; what was already so is marked as such."""
    now = _measure(ws, g, addition, skip)
    was = _measure(ws, before, addition, skip) if before is not None else {}
    text, short = [], []
    for key, (value, sentence, label) in now.items():
        old = was.get(key)
        same = old is not None and value <= old[0] * 1.02 + 1.0
        text.append(sentence + (" (it was already so)" if same else ""))
        short.append(label)
    return text, short


def _measure(ws, g, addition, skip) -> dict:
    out: dict = {}
    if g is None or g.is_empty:
        return out
    p = ws.params
    bld = ws.layers.get("buildings")
    if bld is not None and len(bld):
        near = bld.iloc[bld.sindex.query(g, predicate="intersects")].geometry.make_valid()
        ov = near.intersection(g).area
        ov = ov[ov > 1.0]
        if len(ov):
            n = len(ov)
            out["bld"] = (float(ov.sum()), (f"covers {ov.sum():.0f} m² of {n} building"
                          f"{'s' if n > 1 else ''}"), "on a building")
        elif p.building_setback_m > 0:
            a = g.intersection(ws._bld.near(g)).area
            if a > p.max_building_overlap_m2 + 1:
                out["bld_sb"] = (a, (f"comes closer than {p.building_setback_m:g} m to a "
                                    f"building ({a:.0f} m²)"), "near a building")
    row = ws._row.near(g, 0.0)
    a = 0.0 if row.is_empty else g.intersection(row).area
    if a > 5.0:
        out["street"] = (a, f"covers {a:.0f} m² of the street right-of-way", "on the street")
    elif p.road_setback_m > 0:
        a = g.intersection(ws._row.block(g, max(p.road_setback_m - 0.25, 0.0))).area
        if a > p.max_building_overlap_m2 + 1:
            out["street_sb"] = (a, (f"comes closer than {p.road_setback_m:g} m to the street "
                                   f"({a:.0f} m²)"), "near the street")
    lots = [x for x in ws.parcel_rows(g) if not x.get("acquirable")
            and x["used_m2"] >= MIN_LOT_M2]
    if lots:
        a = sum(x["used_m2"] for x in lots)
        lots.sort(key=lambda x: -x["used_m2"])
        names = [f"{x.get('address') or x['parcel_id']} "
                 f"({'public' if x.get('public') else 'private'}"
                 + (f", {x['use'].lower()}" if x.get("use") else "")
                 + (", has a building" if x.get("built") else "") + f", {x['used_m2']:.0f} m²)"
                 for x in lots[:4]]
        more = f" and {len(lots) - 4} more" if len(lots) > 4 else ""
        out["lots"] = (a, (f"uses land on {len(lots)} lot{'s' if len(lots) > 1 else ''} not "
                          f"available for a park under the project's land rule: "
                          f"{'; '.join(names)}{more}"), "unavailable lot")
    a = g.intersection(ws._park_block.near(g)).area
    if a > 5.0:
        out["park"] = (a, f"overlaps {a:.0f} m² of an existing park", "overlaps a park")
    a = g.difference(ws.boundary).area
    if a > 5.0:
        out["area"] = (a, (f"{a:.0f} m² lie outside the study area, where there is no parcel or "
                          "building data to check"), "outside study area")
    for s in ws._overlaps_other_proposals(g, skip=skip):
        out[s] = (1.0, s, "overlaps a proposal")
    if not addition:
        _, iss = ws._gate(g, dataclasses.replace(
            p, max_building_overlap_m2=1e12, max_park_overlap_frac=1.0, road_setback_m=0.0,
            eligible_districts=None), skip=set(ws.proposals))
        for s in iss:
            if s.startswith("too small"):
                out["small"] = (1 / g.area * 1e6, (f"is {g.area / 1e4:.2f} ha, under the minimum "
                                f"park size of {p.min_zone_ha:g} ha"), "too small")
            elif s.startswith("narrower"):
                out["narrow"] = (1.0, f"is narrower than {p.min_width_m:g} m", "too narrow")
            elif s.startswith("not compact"):
                out["compact"] = (1.0, ("is long or ragged for its area (compactness under "
                                       f"{p.min_compactness:g})"), "not compact")
        n = len(S.parts(g))
        if n > 1:
            out["pieces"] = (float(n), f"is now in {n} separate pieces", f"{n} pieces")
    return out


# ------------------------------------------------------------------ the operations
class _Run:
    """One call of ``edit_geometry``: the shape as it goes from step to step. Side labels
    always mean the shape as it was described at the start of the call."""

    def __init__(self, ws, g):
        self.ws, self.g, self.start = ws, g, g
        try:
            self.sd = S.sides(g)
        except ShapeError:
            self.sd = []
        self.moved: dict[str, float] = {}
        self.fresh = True                  # nothing changed yet: labels fit exactly

    def side(self, s):
        if self.fresh:
            return s, self.sd
        return S.find_again(self.g, s, self.moved.get(s.label, 0.0))

    def move(self, picked, d: float):
        """Shape after moving the picked sides by ``d``, without keeping it."""
        keep = (self.g, dict(self.moved), self.fresh)
        try:
            for s in picked:
                cur, sd = self.side(s)
                self.g = S.move_side(self.g, cur, d, sd)
                self.moved[s.label] = self.moved.get(s.label, 0.0) + d
                self.fresh = False
            return self.g, dict(self.moved)
        finally:
            self.g, self.moved, self.fresh = keep

    def name(self, s) -> str:
        b = borders(self.ws, self.start, s)
        if _street_of(b):
            return f"the {_street_of(b)} side (facing {s.faces})"
        return f"the {s.faces} side" + (f" (toward {b['address']})" if b.get("address") else "")

    # each op_* sets self.g and returns what it did, in words
    def op_move_side(self, sides=None, side=None, distance_m=None, direction=None):
        d = _num(distance_m, "distance_m", 0.2, 150)
        if direction not in ("in", "out"):
            raise ShapeError("direction must be 'in' (smaller) or 'out' (bigger)")
        d = d if direction == "out" else -d
        want = sides if sides is not None else side
        if want in ("all", ["all"]):
            self.g = S.move_all(self.g, d)
            for s in self.sd:
                self.moved[s.label] = self.moved.get(s.label, 0.0) + d
            return f"moved every side {direction} by {abs(d):g} m"
        picked = _pick(self.ws, self.start, self.sd, want)
        self.g, self.moved = self.move(picked, d)
        return (f"moved {' and '.join(self.name(s) for s in picked)} {direction} by "
                f"{abs(d):g} m")

    def op_move_corner(self, corner=None, distance_m=None, direction=None):
        d = _num(distance_m, "distance_m", 0.2, 150)
        ks = {k.label.lower(): k for k in S.corners(self.sd)} if self.sd else {}
        k = ks.get(str(corner).strip().lower())
        if k is None:
            raise ShapeError(f"no corner {corner!r}; it has {', '.join(x.upper() for x in ks)}")
        if not self.fresh:                 # the same corner on the shape as it is now
            now = S.corners(S.sides(self.g))
            k2 = min(now, key=lambda x: np.hypot(*(x.point - k.point)))
            if np.hypot(*(k2.point - k.point)) > 15:
                raise ShapeError(f"after the earlier change corner {corner} is gone")
            k = k2
        if direction in ("in", "out"):
            v = k.before.normal + k.after.normal
            v = v / (np.hypot(*v) or 1.0) * (1 if direction == "out" else -1)
        else:
            v = S.vector(direction or "")
        self.g = S.move_corner(self.g, k, v * d)
        c = np.asarray(S.main_part(self.start).centroid.coords)[0]
        return f"moved the {S.compass(k.point - c)} corner {direction} by {d:g} m"

    def op_resize(self, area_ha=None, change_pct=None, sides=None):
        if (area_ha is None) == (change_pct is None):
            raise ShapeError("resize needs area_ha or change_pct (one of them)")
        t = _num(area_ha, "area_ha", 0.005, 500) * 1e4 if area_ha is not None else \
            self.g.area * (1 + _num(change_pct, "change_pct", -95, 1000) / 100)
        if sides in (None, "all", ["all"], []):
            self.g, d = S.resize(self.g, t, lambda x: S.move_all(self.g, x))
            how = f"every side {'out' if d > 0 else 'in'} by {abs(d):.1f} m"
        else:
            picked = _pick(self.ws, self.start, self.sd, sides)
            _, d = S.resize(self.g, t, lambda x: self.move(picked, x)[0])
            if d:
                self.g, self.moved = self.move(picked, d)
            how = (f"{' and '.join(self.name(s) for s in picked)} "
                   f"{'out' if d > 0 else 'in'} by {abs(d):.1f} m")
        return f"resized to {self.g.area / 1e4:.2f} ha by moving {how}"

    def op_straighten(self, detail_m=3.0):
        d = _num(detail_m, "detail_m", 0.5, 15)
        self.g = S.straighten(self.g, d)
        return f"straightened the outline (details up to {d:g} m)"

    def op_fill_notches(self, width_m=None):
        w = _num(width_m, "width_m", 1, 80)
        self.g = S.fill_notches(self.g, w)
        return f"filled notches up to {w:g} m wide"

    def op_rectangle(self):
        self.g = S.rectangle(self.g)
        return "made it a rectangle of the same area"

    def op_shift(self, distance_m=None, direction=None):
        d = _num(distance_m, "distance_m", 0.2, 500)
        v = S.vector(direction or "") * d
        self.g = S.shift(self.g, v)
        self._carry(lambda x: S.shift(x, v))
        return f"moved the whole shape {d:g} m {direction}"

    def op_rotate(self, degrees_clockwise=None):
        a = _num(degrees_clockwise, "degrees_clockwise", -180, 180)
        c = self.g.centroid
        self.g = S.rotate(self.g, a)
        self._carry(lambda x: S.affinity.rotate(x, -a, origin=c))
        return f"turned it {abs(a):g}° {'clockwise' if a > 0 else 'anticlockwise'}"

    def _carry(self, f):
        """The labelled sides go along when the whole shape is moved or turned."""
        out = []
        for s in self.sd:
            ln = f(s.line)
            c = np.asarray(ln.coords)
            v = c[-1] - c[0]
            n = np.array([-v[1], v[0]]) / np.hypot(*v)
            out.append(dataclasses.replace(s, line=ln, normal=n, faces=S.compass(n)))
        self.sd = out

    def _lots(self, ids):
        ids = [str(x) for x in (ids or [])]
        if not ids:
            raise ShapeError("give parcel_ids")
        miss = [i for i in ids if i not in self.ws.parcels.index]
        if miss:
            raise KeyError(f"unknown parcel id(s): {', '.join(miss[:5])}")
        sel = self.ws.parcels.loc[ids]
        names = [str(a) for a in sel.get("address", sel["parcel_id"]).fillna("a lot")]
        return S.union(sel.geometry.make_valid()), ", ".join(names[:3]) + (
            f" and {len(names) - 3} more" if len(names) > 3 else "")

    def op_add_parcels(self, parcel_ids=None):
        lots, names = self._lots(parcel_ids)
        sb = self.ws.params.road_setback_m
        block = self.ws._row.block(lots, sb) if sb > 0 else None
        lots = lots.difference(block) if block is not None else lots
        r = max(SLIVER_M, self.ws.params.building_setback_m) + 0.05
        near = lots.buffer(r + 1)
        joined = S.union([self.g, lots])
        closed = joined.buffer(r, join_style="mitre").buffer(-r, join_style="mitre")
        self.g = S.clean(S.union([joined, closed.intersection(near)]))
        return f"added {names}"

    def op_remove_parcels(self, parcel_ids=None):
        lots, names = self._lots(parcel_ids)
        self._cut(lots)
        return f"took out {names}"

    def op_keep_distance(self, distance_m=None, **kw):
        feat = kw.pop("from", None) or kw.pop("feature", None)
        if kw:
            raise TypeError(f"unknown parameter(s) {', '.join(kw)}")
        d = _num(distance_m, "distance_m", 0.5, 100)
        if not feat:
            raise ShapeError("keep_distance needs 'from': a street name or a feature id")
        band, label, rec = self.ws._setback_band(str(feat), d, self.g)
        if "streets" in rec:        # say what the metres are measured from
            was = self.g.distance(self.ws.street_row(rec["streets"], self.g, d))
            label = f"the {label} property line"
        else:
            was = self.g.distance(self.ws.geom_of(str(feat)))
        self._cut(band)
        return f"kept it {d:g} m from {label}" + (f" (it was {was:.1f} m)" if was < d else "")

    def _cut(self, away):
        x = S.clean(S._tidy(shapely.make_valid(self.g.difference(away)), self.g, away.buffer(12),
                            S.is_sharp(self.g)))
        if x is None:
            raise ShapeError("nothing would be left")
        self.g = x

    def op_split(self, parts=2, shares=None, cut="across", gap_m=0.0, parallel_to=None):
        sh = list(shares) if shares else [1] * int(_num(parts, "parts", 2, 6))
        along = None
        if parallel_to:
            s = _pick(self.ws, self.start, self.sd, parallel_to)[0]
            c = np.asarray(s.line.coords)
            along = (c[-1] - c[0]) / np.hypot(*(c[-1] - c[0]))
        gap = _num(gap_m or 0, "gap_m", 0, 50)
        self.pieces, self.way = S.split(self.g, sh, cut, gap, along)
        self.g = S.union(self.pieces)
        return (f"split it into {len(self.pieces)} parts of "
                + ", ".join(f"{p.area / 1e4:.2f}" for p in self.pieces) + " ha"
                + (f", {gap:g} m apart" if gap else ""))


def _num(v, name, lo, hi) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise ShapeError(f"{name} must be a number") from None
    if not lo <= x <= hi:
        raise ShapeError(f"{name} must be between {lo:g} and {hi:g}")
    return x


# ------------------------------------------------------------------ edit and undo
def edit(ws, fid: str, operations, name: str | None = None, rationale: str = "") -> list:
    """Run ``operations`` on shape ``fid`` and put the result in the design. → the new
    proposals, already applied (one, or one per part after a split)."""
    ops = [operations] if isinstance(operations, dict) else list(operations or [])
    if not 1 <= len(ops) <= MAX_OPS:
        raise ShapeError(f"give 1 to {MAX_OPS} operations")
    rid = resolve(ws, fid)
    base = ws.proposals.get(rid)
    park = ws.parks.geometry.loc[rid] if rid in ws.parks.index and base is None else None
    g0 = ws.geom_of(rid)
    run = _Run(ws, g0)
    steps = []
    for k, op in enumerate(ops):
        op = dict(op)
        kind = op.pop("op", None)
        if kind not in OPS:
            raise ShapeError(f"unknown op {kind!r}; use one of {', '.join(OPS)}")
        if kind == "split" and k < len(ops) - 1:
            raise ShapeError("split must be the last operation")
        prev = run.g
        try:
            words = getattr(run, f"op_{kind}")(**{a: v for a, v in op.items()
                                                  if v is not None})
        except ShapeError as e:
            raise ShapeError(f"{kind}: {e}. Nothing was changed") from None
        run.fresh = False
        if kind != "split" and run.g.symmetric_difference(prev).area < 0.5:
            steps.append((f"{kind}: nothing to change", None, None))    # e.g. already straight
            continue
        steps.append((words, S.clean(run.g.difference(prev), 0.0),
                      S.clean(prev.difference(run.g), 0.0)))
    if not any(add is not None or cut is not None for _, add, cut in steps) \
            and not hasattr(run, "pieces"):
        raise ShapeError(f"{ops[-1].get('op')}: that changes nothing. Nothing was changed")
    pieces = getattr(run, "pieces", None) or [run.g]
    addition = park is not None or (base is not None and base.action == "expand_park")
    if park is not None:
        add = [S.clean(x.difference(park), 5.0) for x in pieces]
        if len(pieces) > 1:
            raise ShapeError("an existing park can't be split: the design only adds land")
        if add[0] is None or add[0].area < 5:
            raise ShapeError(f"{rid} is an existing park. The design only adds land to it, so "
                             "it can be made bigger, not smaller. Nothing was changed")
        pieces = add
    if base is not None:
        nm, target, zin = base.name, base.target, dict(base.zone_inputs)
    elif park is not None:
        nm, target, zin = f"Expand {ws.parks.loc[rid, 'name']}", rid, {}
    else:
        nm, target, zin = f"Park at {rid}", rid, {rid: (ws.search_run, g0)}
    nm = name or nm
    if not name and not nm.endswith("(edited)"):
        nm = f"{nm.removesuffix(' (revised)')} (edited)"
    ids = [f"A{len(ws.proposals) + 1 + i}" for i in range(len(pieces))]
    skip = {rid, *ids}
    made = []
    for i, piece in enumerate(pieces):
        text, short = concerns(ws, piece, addition=addition, skip=skip,
                               before=None if park is not None else g0)
        label = nm if len(pieces) == 1 else \
            f"{nm.removesuffix(' (edited)')} · {_part_name(len(pieces), i, run.way)}"
        pr = ws._add(
            action="expand_park" if addition else "new_park", target=target, name=label,
            geometry=piece, valid=not text, issues=short, concerns=text, notes=[],
            params={"edits": ops, "source": rid, "land_rule": "as asked",
                    **({"group": ids, "part": i} if len(ids) > 1 else {})},
            parcels=ws.parcel_rows(piece), rationale=rationale,
            revises=rid if base is not None else None, zone_inputs=zin,
            edit_steps=steps, status="applied",
            call=f"ws.edit_geometry({rid!r}, {ops!r})[0]" if i == 0 else
            f"ws.proposals[{ids[i]!r}]")
        made.append(pr)
    if base is not None:
        ws._supersede(base, made[0].proposal_id)
    return made


def _part_name(n: int, i: int, way) -> str:
    if 0 < i < n - 1:
        return "middle part" if n == 3 else f"part {i + 1}"
    return f"{S.compass(way if i else -way)} part"


def undo(ws, pid: str) -> dict:
    """Take an edit back: the shape before it returns as it was. All parts of a split go
    together. → {"undone": [...], "back": [...]}"""
    pr = ws.proposals[pid]
    if not is_edit(pr):
        raise ValueError(f"{pid} is not a shape edit")
    group = pr.params.get("group", [pid])
    later = [i for i in group if ws.proposals[i].status == "superseded"]
    if later:
        new = sorted({ws.proposals[i].superseded_by for i in later})
        raise ValueError(f"{', '.join(later)} was edited again; undo {', '.join(new)} first")
    if pr.status != "applied":
        raise ValueError(f"{pid} is {pr.status}, not in the design")
    for i in group:
        ws.proposals[i].status = "withdrawn"
    back = ws._restore(group[0])
    zone = pr.params["source"] if not back else None
    return {"undone": list(group), "back": back or ([zone] if zone else [])}
