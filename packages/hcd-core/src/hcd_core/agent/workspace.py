"""The design workspace: what an AI design session reads and edits (decision 0014).

Claude never writes coordinates. It picks *which* features to change and *with what
parameters*; every geometry here is built by deterministic code, checked against the
same gate the zone search uses (``validate_zones``), and held as a **pending proposal**
until a person applies it. The source layers are never modified: applied proposals
form a separate ``design`` layer.

Edits respect the same land rules as the search (decision 0013): no building or its
setback, never the street right-of-way or its setback, never across a street, only
inside the study area. Which parcels an edit may use is the ``land_rule``:

* ``acquirable`` (default) — parcels the search treats as acquirable;
* ``public`` — publicly owned parcels only;
* ``any_parcel`` — any parcel land, including private yards and lots. Only with the
  user's explicit say-so; the affected private parcels are listed in the proposal.

Everything here is pure GeoPandas/Shapely in the study area's metric CRS, so a session
can run off the GUI thread (same rule as ``hcd_qgis.tasks``).
"""
from __future__ import annotations

import itertools
import re
from dataclasses import dataclass, field

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

from hcd_core.engine.zoning.delineate import (
    ZoneParams,
    _Local,
    _parts,
    _RightOfWay,
    _union,
    eligible_parcels,
    validate_zones,
)
from hcd_core.params import SLIVER_M

LAND_RULES = {
    "acquirable": "parcels the zone search treats as acquirable (vacant or public land, "
                  "not built on, not housing)",
    "public": "publicly owned parcels only (city, county, state, land bank), including the "
              "open grounds of built public sites such as schools or public housing",
    "any_parcel": "any parcel land not under a building or its setback, including private "
                  "yards and lots; use only when the user has explicitly allowed it",
}
#: an addition must come within this distance of the park it extends (OSM park outlines
#: and parcel lines do not coincide exactly)
TOUCH_M = 2.5
#: pieces smaller than this are dropped from an addition
MIN_PIECE_M2 = 25.0
#: thin-strip removal for additions (opening radius)
STRIP_M = 1.5


def _r(x, n=2):
    return None if x is None or (isinstance(x, float) and np.isnan(x)) else round(float(x), n)


def _clean_name(*vals) -> str | None:
    for v in vals:
        if v is None or (isinstance(v, float) and np.isnan(v)):
            continue
        s = str(v).split("\n")[0].strip()
        if s:
            return s.title() if s.isupper() else s
    return None


_STREET = re.compile(r"^[\d\-\s&/A-Za-z]*?\d[\d\-]*[A-Za-z]?\s+(.*)$")


def street_of(address) -> str | None:
    """'1112-14 Bellevue Ave' → 'Bellevue Ave'."""
    if address is None or (isinstance(address, float) and np.isnan(address)):
        return None
    s = " ".join(str(address).split())
    m = _STREET.match(s)
    return (m.group(1) if m else s).strip() or None


@dataclass
class Proposal:
    proposal_id: str
    action: str                       # expand_park | new_park | merge_zones
    target: str                       # what it acts on, e.g. "P03", "Z02", "Z03+X004"
    name: str
    geometry: object                  # the land the proposal ADDS (metric CRS)
    params: dict
    call: str                         # replayable hcd_core call
    valid: bool
    issues: list[str]
    notes: list[str] = field(default_factory=list)
    parcels: list[dict] = field(default_factory=list)
    rationale: str = ""
    status: str = "pending"           # pending | applied | withdrawn | superseded

    @property
    def area_ha(self) -> float:
        return 0.0 if self.geometry is None else self.geometry.area / 1e4

    def summary(self) -> dict:
        priv = [p for p in self.parcels if not p.get("public")]
        return {
            "proposal_id": self.proposal_id, "action": self.action, "target": self.target,
            "name": self.name, "status": self.status, "area_added_ha": _r(self.area_ha, 3),
            "params": self.params, "passes_checks": self.valid, "issues": self.issues,
            "notes": self.notes, "n_parcels_used": len(self.parcels),
            "n_private_parcels_used": len(priv),
            "parcels": self.parcels[:8],
        }


class DesignWorkspace:
    """Study layers + candidate zones + proposals for one study area."""

    def __init__(self, layers: dict[str, gpd.GeoDataFrame], area, *,
                 zones: gpd.GeoDataFrame | None = None, params: ZoneParams | None = None):
        self.area = area
        self.crs = area.analysis_crs
        self.params = params or ZoneParams()
        self.boundary = gpd.GeoSeries([area.polygon], crs="EPSG:4326").to_crs(self.crs).iloc[0]
        L = {k: v.to_crs(self.crs) for k, v in layers.items() if v is not None}
        self.layers = L
        self.parcels = L["parcels"].copy()
        if "parcel_id" in self.parcels:
            self.parcels["parcel_id"] = self.parcels["parcel_id"].astype(str)
            self.parcels = self.parcels.set_index("parcel_id", drop=False)
        if "address" in self.parcels:
            self.parcels["street"] = self.parcels["address"].map(street_of)
        self.parks_all = L.get("parks")
        self.parks = self._park_units()
        self.zones = (zones.to_crs(self.crs).set_index("zone_id", drop=False)
                      if zones is not None and len(zones) else None)
        self.proposals: dict[str, Proposal] = {}
        self.goal: dict | None = None
        self._land: dict[str, object] = {}
        self._row = _RightOfWay(self.parcels, self.boundary)
        bld = L.get("buildings")
        self._bld = _Local(bld.geometry.make_valid().buffer(self.params.building_setback_m)
                           .to_numpy() if bld is not None and len(bld) else [])
        base = self._baseline()
        self._park_block = _Local(base.geometry.make_valid().to_numpy()
                                  if base is not None else [])
        self._access_base: dict | None = None

    # ------------------------------------------------------------------ layers
    def _baseline(self):
        p = self.parks_all
        if p is None or not len(p):
            return None
        if "is_baseline" in p:
            p = p[p["is_baseline"].fillna(False).astype(bool)]
        return p

    def _park_units(self) -> gpd.GeoDataFrame:
        """Existing parks in the study area as *units*: overlapping/adjacent pieces of the
        park layer (OSM + city records + playgrounds inside a park) dissolved together,
        named after their largest named member."""
        cols = ["park_id", "name", "kind", "area_ha", "n_records", "geometry"]
        base = self._baseline()
        if base is None:
            return gpd.GeoDataFrame(columns=cols, geometry="geometry", crs=self.crs)
        if "in_study_area" in base:
            base = base[base["in_study_area"].fillna(False).astype(bool)]
        base = base[base.geometry.notna()].copy()
        base["geometry"] = base.geometry.make_valid()
        merged = _union(base.geometry.buffer(SLIVER_M / 2)).buffer(-SLIVER_M / 2)
        units = _parts(merged)
        tree = shapely.STRtree(base.geometry.to_numpy())
        rows = []
        for g in units:
            idx = tree.query(g, predicate="intersects")
            mem = base.iloc[idx].copy()
            mem["_a"] = mem.geometry.intersection(g).area
            mem = mem.sort_values("_a", ascending=False)
            name = None
            for _, m in mem.iterrows():
                name = _clean_name(m.get("name"), m.get("official_name"))
                if name:
                    break
            kind = str(mem["kind"].iloc[0]).strip() if "kind" in mem and len(mem) else ""
            kind = kind if kind and kind.lower() != "nan" else "park"
            rows.append({"name": name or f"unnamed {kind.lower()}", "kind": kind.lower(),
                         "area_ha": g.area / 1e4, "n_records": len(mem), "geometry": g})
        out = gpd.GeoDataFrame(rows, geometry="geometry", crs=self.crs)
        out = out.sort_values("area_ha", ascending=False).reset_index(drop=True)
        out["park_id"] = [f"P{i + 1:02d}" for i in range(len(out))]
        return out.set_index("park_id", drop=False)[cols]

    def baseline_ha(self) -> float:
        g = _union(self.parks.geometry) if len(self.parks) else None
        return 0.0 if g is None or g.is_empty else g.area / 1e4

    # -------------------------------------------------------------- land rules
    def land(self, rule: str):
        if rule not in LAND_RULES:
            raise ValueError(f"land_rule must be one of {', '.join(LAND_RULES)}")
        if rule not in self._land:
            pc = self.parcels
            if rule == "acquirable":
                sel = eligible_parcels(pc, ZoneParams(
                    acquirable_only=True, eligible_districts=self.params.eligible_districts))
            elif rule == "public":
                sel = pc[pc["owner_is_public"].fillna(False).astype(bool)] \
                    if "owner_is_public" in pc else pc.iloc[:0]
            else:
                sel = pc
            g = _union(sel.geometry.make_valid().buffer(SLIVER_M, join_style="mitre"))
            g = g.buffer(-SLIVER_M, join_style="mitre") if not g.is_empty else g
            self._land[rule] = g.intersection(self.boundary) if not g.is_empty else g
        return self._land[rule]

    def blocked(self, g, *, keep_parks=False):
        """Buildings + setback, street right-of-way + road setback, existing parks."""
        b = [self._bld.near(g)]
        if self.params.road_setback_m >= 0:
            b.append(self._row.block(g, self.params.road_setback_m))
        if not keep_parks:
            b.append(self._park_block.near(g))
        return _union(b)

    def carve(self, g, rule: str):
        if g is None or g.is_empty:
            return shapely.GeometryCollection()
        out = g.intersection(self.land(rule))
        if out.is_empty:
            return out
        return shapely.make_valid(out.difference(self.blocked(out)))

    # ---------------------------------------------------------------- lookups
    def parcel_rows(self, geom, min_m2: float = 5.0) -> list[dict]:
        if geom is None or geom.is_empty:
            return []
        pc = self.parcels
        idx = pc.sindex.query(geom, predicate="intersects")
        sub = pc.iloc[sorted(idx)]
        ov = sub.geometry.intersection(geom).area
        sub = sub[ov > min_m2]
        return [self._parcel_dict(r, used_m2=ov.loc[i]) for i, r in sub.iterrows()]

    def _parcel_dict(self, r, used_m2=None) -> dict:
        def b(c):
            return bool(r[c]) if c in r and pd.notna(r[c]) else None
        d = {"parcel_id": str(r.get("parcel_id")), "address": r.get("address"),
             "zoning": r.get("zoning"), "use": r.get("use_desc") if pd.notna(
                 r.get("use_desc")) else None,
             "public": b("owner_is_public"), "vacant": b("is_vacant"),
             "acquirable": b("is_acquirable"), "built": b("is_built"),
             "area_m2": _r(r.geometry.area, 0)}
        if used_m2 is not None:
            d["used_m2"] = _r(used_m2, 0)
        return {k: v for k, v in d.items() if v is not None}

    def geom_of(self, fid: str):
        """Geometry of a park (P..), zone (Z../X../N..), proposal (A..) or parcel id."""
        fid = str(fid).strip()
        if fid in self.parks.index:
            return self.parks.geometry.loc[fid]
        if self.zones is not None and fid in self.zones.index:
            return self.zones.geometry.loc[fid]
        if fid in self.proposals:
            return self.proposals[fid].geometry
        if fid in self.parcels.index:
            return self.parcels.geometry.loc[fid]
        raise KeyError(f"no park, zone, proposal or parcel with id {fid!r}")

    def crosses_street(self, a, b) -> bool:
        """Does the shortest line between two geometries cross street right-of-way?"""
        line = shapely.shortest_line(a, b)
        if line is None or line.length < 1.0:
            return False
        row = self._row.near(line, 0.0)
        return line.intersection(row).length > 2.0

    def street_frontage(self, g) -> float:
        """Share of a polygon's outline within 6 m of street right-of-way."""
        edge = g.boundary
        if edge.length == 0:
            return 0.0
        row = self._row.near(g, 8.0)
        if row.is_empty:
            return 0.0
        return float(edge.intersection(row.buffer(6.0)).length / edge.length)

    # ------------------------------------------------------------ proposals
    def _next_id(self) -> str:
        return f"A{len(self.proposals) + 1}"

    def _check_addition(self, g) -> tuple[bool, list[str]]:
        """Gate for land added to an existing park: the hard limits only (buildings,
        streets, study area, other parks) — size and shape rules apply to whole parks,
        not to strips added to one."""
        p = ZoneParams(**{**self.params.to_dict(), "eligible_districts": None,
                          "min_zone_ha": 0.0, "min_width_m": 0.0, "min_compactness": 0.0})
        return self._gate(g, p)

    def _gate(self, g, p: ZoneParams) -> tuple[bool, list[str]]:
        if g is None or g.is_empty:
            return False, ["nothing to add"]
        z = gpd.GeoDataFrame({"zone_id": ["_"]}, geometry=[g], crs=self.crs)
        z = validate_zones(z, p, buildings=self.layers.get("buildings"),
                           parks=self._baseline(), study_area=self.area.polygon,
                           crs=self.crs, parcels=self.parcels, right_of_way=self._row)
        iss = [s for s in str(z["issues"].iat[0]).split("; ") if s]
        iss += self._overlaps_other_proposals(g)
        return not iss, iss

    def _overlaps_other_proposals(self, g, skip: str | None = None) -> list[str]:
        """Overlap with live proposals that pass the gate (failed ones are not claims on
        the land)."""
        out = []
        for pid, pr in self.proposals.items():
            if pid == skip or pr.status not in ("pending", "applied") or not pr.valid \
                    or pr.geometry is None:
                continue
            if g.intersection(pr.geometry).area > 5.0:
                out.append(f"overlaps proposal {pid}")
        return out

    def _gap_blockers(self, gap, land_rule: str) -> list[str]:
        """What occupies the land between pieces that would not join."""
        if gap is None or gap.is_empty or gap.area < 1.0:
            return []
        ctx = gap.buffer(1.0)
        found = {
            "street right-of-way or its setback": gap.intersection(
                self._row.block(ctx, self.params.road_setback_m)).area,
            "buildings or their setback": gap.intersection(self._bld.near(ctx)).area,
            "existing parks": gap.intersection(self._park_block.near(ctx)).area,
            f"land not allowed under land_rule={land_rule!r}": gap.difference(
                self.land(land_rule)).area,
        }
        return [f"{k} ({v:.0f} m²)" for k, v in sorted(found.items(), key=lambda x: -x[1])
                if v >= 1.0]

    def _add(self, **kw) -> Proposal:
        built = [p for p in kw.get("parcels", []) if p.get("built")]
        if built:
            uses = sorted({p.get("use") or "built" for p in built})
            kw["notes"] = [*kw.get("notes", []), (
                f"uses open land on {len(built)} parcel(s) that have buildings on them "
                f"({', '.join(uses[:3])}); confirm that land is really free")]
        pr = Proposal(proposal_id=self._next_id(), **kw)
        self.proposals[pr.proposal_id] = pr
        return pr

    def expand_park(self, park_id: str, distance_m: float, land_rule: str = "acquirable",
                    rationale: str = "") -> Proposal:
        """Grow a park outward by up to ``distance_m`` onto land allowed by ``land_rule``,
        keeping only land that touches the park (never across a street)."""
        if park_id not in self.parks.index:
            raise KeyError(f"no park {park_id!r}; use list_parks")
        distance_m = float(distance_m)
        if not 1 <= distance_m <= 200:
            raise ValueError("distance_m must be between 1 and 200")
        park = self.parks.geometry.loc[park_id]
        ring = park.buffer(distance_m).difference(park)
        add = self.carve(ring, land_rule)
        if not add.is_empty:
            add = add.buffer(-STRIP_M).buffer(STRIP_M).intersection(self.carve(ring, land_rule))
        pieces = [x for x in _parts(add) if x.area >= MIN_PIECE_M2 and
                  x.distance(park) <= TOUCH_M]
        geom = _union(pieces) if pieces else None
        notes = [(f"{100 * self.street_frontage(park):.0f}% of the park's edge faces a street; "
                  "parks never grow across streets")]
        if geom is None:
            notes.append(f"no {land_rule} land touches this park within {distance_m:g} m")
        ok, issues = self._check_addition(geom)
        name = self.parks.loc[park_id, "name"]
        return self._add(
            action="expand_park", target=park_id, name=f"Expand {name}", geometry=geom,
            params={"distance_m": distance_m, "land_rule": land_rule}, valid=ok,
            issues=issues, notes=notes, parcels=self.parcel_rows(geom), rationale=rationale,
            call=f"ws.expand_park({park_id!r}, distance_m={distance_m:g}, "
                 f"land_rule={land_rule!r})")

    def new_park_from_zone(self, zone_id: str, name: str | None = None,
                           rationale: str = "") -> Proposal:
        if self.zones is None or zone_id not in self.zones.index:
            raise KeyError(f"no candidate zone {zone_id!r}; use list_candidate_zones")
        z = self.zones.loc[zone_id]
        g = z.geometry
        ok, issues = self._gate(g, self.params)
        notes = [(f"candidate zone {zone_id} from the zone search (status {z.get('status')}, "
                  f"suitability score {_r(z.get('score'), 2)})")]
        return self._add(
            action="new_park", target=zone_id, name=name or f"New park at {zone_id}",
            geometry=g, params={"zone_id": zone_id}, valid=ok, issues=issues, notes=notes,
            parcels=self.parcel_rows(g), rationale=rationale,
            call=f"ws.new_park_from_zone({zone_id!r})")

    def new_park_from_parcels(self, parcel_ids: list[str], land_rule: str = "acquirable",
                              name: str | None = None, rationale: str = "") -> Proposal:
        ids = [str(x) for x in parcel_ids]
        missing = [i for i in ids if i not in self.parcels.index]
        if missing:
            raise KeyError(f"unknown parcel id(s): {', '.join(missing[:5])}")
        sel = self.parcels.loc[ids]
        raw = _union(sel.geometry.make_valid().buffer(SLIVER_M, join_style="mitre"))
        raw = raw.buffer(-SLIVER_M, join_style="mitre")
        g = self.carve(raw, land_rule)
        sm = self.params.smooth_m
        if not g.is_empty and sm > 0:
            g = g.buffer(-sm).buffer(sm).intersection(self.carve(raw, land_rule))
        parts = sorted(_parts(g), key=lambda x: -x.area)
        notes = []
        refused = [i for i in ids if sel.geometry.loc[i].intersection(self.land(land_rule))
                   .area < 1.0]
        if refused:
            notes.append(f"{len(refused)} of {len(ids)} parcels are not allowed under "
                         f"land_rule={land_rule!r}: {', '.join(refused[:5])}")
        if len(parts) > 1:
            notes.append(f"the parcels form {len(parts)} separate pieces (split by a street or "
                         "building); kept all of them" if parts[1].area >= 500 else
                         "small leftover pieces were dropped")
            parts = [x for x in parts if x.area >= 500] or parts[:1]
        geom = _union(parts) if parts else None
        ok, issues = self._gate(geom, self.params)
        return self._add(
            action="new_park", target="+".join(ids[:3]) + ("…" if len(ids) > 3 else ""),
            name=name or "New park", geometry=geom,
            params={"parcel_ids": ids, "land_rule": land_rule}, valid=ok, issues=issues,
            notes=notes, parcels=self.parcel_rows(geom), rationale=rationale,
            call=f"ws.new_park_from_parcels({ids!r}, land_rule={land_rule!r})")

    def merge_zones(self, ids: list[str], gap_m: float = 15.0, land_rule: str = "acquirable",
                    name: str | None = None, rationale: str = "") -> Proposal:
        """Join candidate zones (or proposals) into one park across gaps of at most
        ``gap_m``, using only land allowed by ``land_rule`` — never a street or building."""
        ids = [str(i) for i in ids]
        if len(ids) < 2:
            raise ValueError("give at least two zone ids to merge")
        geoms = [self.geom_of(i) for i in ids]
        pair = _union(geoms)
        r = float(gap_m) / 2 + 0.01
        closed = pair.buffer(r).buffer(-r)
        bridge = closed.difference(pair)
        if not bridge.is_empty:
            bridge = bridge.intersection(self.land(land_rule)).difference(self.blocked(closed))
        merged = shapely.make_valid(pair.union(bridge))
        parts = [x for x in _parts(merged) if x.area >= 1.0]
        merged = _union(parts)
        notes = []
        if len(parts) > 1:
            gaps = []
            for a, b in itertools.pairwise(geoms):
                gaps.append("street" if self.crosses_street(a, b) else f"{a.distance(b):.0f} m")
            between = closed.difference(pair)
            blockers = self._gap_blockers(between, land_rule)
            notes.append(f"could not join into one park: still {len(parts)} pieces "
                         f"(gaps: {', '.join(gaps)}; closing radius {r:.1f} m). In the way: "
                         + (", ".join(blockers) if blockers else
                            "nothing — the gap is wider than gap_m allows")
                         + ". Zones are never merged across a street or through a building.")
        _, issues = self._gate(merged, self.params)
        if len(parts) > 1:
            issues = ["not connected", *issues]
        # a merge overlaps the proposals it is built from — not an issue; it replaces them
        built_from = {pid for pid, pr in self.proposals.items()
                      if pr.status in ("pending", "applied")
                      and (pid in ids or set(pr.target.split("+")) & set(ids))}
        if built_from:
            notes.append(f"replaces proposal(s) {', '.join(sorted(built_from))} if applied")
        issues = [s for s in issues if not any(s == f"overlaps proposal {i}" for i in built_from)]
        return self._add(
            action="merge_zones", target="+".join(ids), name=name or f"Merged {'+'.join(ids)}",
            geometry=merged, params={"ids": ids, "gap_m": float(gap_m), "land_rule": land_rule},
            valid=not issues, issues=issues, notes=notes,
            parcels=self.parcel_rows(merged), rationale=rationale,
            call=f"ws.merge_zones({ids!r}, gap_m={float(gap_m):g}, land_rule={land_rule!r})")

    def withdraw(self, pid: str) -> Proposal:
        pr = self.proposals[pid]
        if pr.status == "applied":
            raise ValueError(f"{pid} is already applied; undo it in the map instead")
        pr.status = "withdrawn"
        return pr

    def apply(self, ids: list[str]) -> list[str]:
        """Called by the **person**, never by the model."""
        done = []
        for pid in ids:
            pr = self.proposals[pid]
            if pr.status != "pending":
                continue
            if pr.geometry is None:
                continue
            pr.status = "applied"
            done.append(pid)
            # a merge replaces the proposals it was built from
            if pr.action == "merge_zones":
                src = set(pr.params.get("ids", []))
                for oid, other in self.proposals.items():
                    if oid != pid and other.status in ("pending", "applied") and (
                            oid in src or other.target in src):
                        other.status = "superseded"
        return done

    # ---------------------------------------------------------------- outputs
    def design_layer(self, statuses=("applied",)) -> gpd.GeoDataFrame:
        rows = [{"proposal_id": p.proposal_id, "action": p.action, "target": p.target,
                 "name": p.name, "status": p.status, "area_ha": round(p.area_ha, 3),
                 "valid": p.valid, "issues": "; ".join(p.issues),
                 "rationale": p.rationale, "geometry": p.geometry}
                for p in self.proposals.values()
                if p.status in statuses and p.geometry is not None]
        cols = ["proposal_id", "action", "target", "name", "status", "area_ha", "valid",
                "issues", "rationale", "geometry"]
        if not rows:
            return gpd.GeoDataFrame(columns=cols, geometry="geometry", crs=self.crs)
        return gpd.GeoDataFrame(rows, geometry="geometry", crs=self.crs)[cols]

    def _added_ha(self, statuses) -> float:
        g = [p.geometry for p in self.proposals.values()
             if p.status in statuses and p.geometry is not None]
        if not g:
            return 0.0
        u = _union(g)
        base = _union(self.parks.geometry) if len(self.parks) else None
        if base is not None and not base.is_empty:
            u = u.difference(base)
        return u.area / 1e4

    def status(self) -> dict:
        b = self.baseline_ha()
        applied = self._added_ha(("applied",))
        pending = self._added_ha(("applied", "pending")) - applied
        out = {
            "baseline_park_ha": _r(b), "applied_added_ha": _r(applied, 3),
            "pending_added_ha": _r(pending, 3),
            "pct_change_applied": _r(100 * applied / b, 1) if b else None,
            "pct_change_if_all_pending_applied": _r(100 * (applied + pending) / b, 1)
            if b else None,
            "n_pending": sum(p.status == "pending" for p in self.proposals.values()),
            "n_applied": sum(p.status == "applied" for p in self.proposals.values()),
            "measure": "area of existing parks in the study area (park units dissolved) "
                       "plus added land; overlaps counted once",
        }
        if self.goal:
            t = self.goal["target_added_ha"]
            out["goal"] = self.goal
            out["remaining_to_goal_ha_after_pending"] = _r(max(t - applied - pending, 0), 3)
        return out

    def set_goal(self, increase_pct: float | None = None, add_ha: float | None = None) -> dict:
        b = self.baseline_ha()
        if increase_pct is not None:
            t = b * float(increase_pct) / 100
            self.goal = {"kind": "increase_park_area_pct", "value": float(increase_pct),
                         "target_added_ha": round(t, 3)}
        elif add_ha is not None:
            self.goal = {"kind": "add_park_ha", "value": float(add_ha),
                         "target_added_ha": round(float(add_ha), 3)}
        else:
            raise ValueError("give increase_pct or add_ha")
        return self.status()

    def access(self, statuses=("applied", "pending")) -> dict | None:
        """Park area within reach of residents (decision 0012), before vs. after."""
        dem = self.layers.get("demographics")
        if dem is None or self.parks_all is None:
            return None
        from hcd_core.engine.zoning.impact import access_before_after

        add = self.design_layer(statuses)
        add = add.assign(status="proposed")
        return access_before_after(self.parks_all, add, dem, self.area)

    def replay_script(self) -> str:
        lines = ["# Healthy Community Designer — design session replay (decision 0014)",
                 "# ws = DesignWorkspace(layers, area, zones=zones, params=params)"]
        for p in self.proposals.values():
            lines.append(f"{p.proposal_id} = {p.call}  # {p.status}"
                         + (f" — {p.rationale}" if p.rationale else ""))
        applied = [p.proposal_id for p in self.proposals.values() if p.status == "applied"]
        if applied:
            lines.append("ws.apply([" + ", ".join(f"{a}.proposal_id" for a in applied) + "])")
        return "\n".join(lines) + "\n"
