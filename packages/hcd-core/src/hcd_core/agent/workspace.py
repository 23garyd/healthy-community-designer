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

import dataclasses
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
#: pieces of a new park smaller than this are dropped when the parcels split up
MIN_PART_M2 = 500.0
#: a local street setback looks for that street's right-of-way within this distance of
#: the parcels addressed on it
STREET_REACH_M = 20.0
#: search settings Claude may propose changing, with their allowed range
SETTING_LIMITS = {
    "threshold": (0.05, 0.95, "suitability threshold (0–1)"),
    "min_zone_ha": (0.05, 5.0, "minimum park size, ha"),
    "road_setback_m": (0.0, 20.0, "distance kept from the street right-of-way, m"),
    "building_setback_m": (0.0, 20.0, "distance kept from buildings, m"),
    "min_width_m": (5.0, 60.0, "minimum park width, m"),
}
_ABBR = {"street": "st", "avenue": "ave", "av": "ave", "place": "pl", "drive": "dr",
         "road": "rd", "boulevard": "blvd", "parkway": "pkwy", "lane": "ln", "court": "ct",
         "terrace": "ter", "circle": "cir", "highway": "hwy", "west": "w", "east": "e",
         "north": "n", "south": "s"}


def norm_street(name) -> str:
    """'Gifford Street' and 'GIFFORD ST.' → 'gifford st'."""
    words = re.sub(r"[^a-z0-9 ]", " ", str(name).lower()).split()
    return " ".join(_ABBR.get(w, w) for w in words)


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
    revises: str | None = None        # the proposal this one replaces if applied
    preview: dict | None = None       # search_settings: the dry-run result
    #: candidate zones this proposal was built from, as they were then:
    #: zone_id → (search run, geometry). Zone ids change when the search is re-run.
    zone_inputs: dict = field(default_factory=dict)
    #: the search rules in force when it was built (setbacks, smoothing, districts), so its
    #: QGIS script redraws it the same way after the settings change
    rules: dict = field(default_factory=dict)
    #: set when another proposal took this one's place, so undoing or rejecting that one
    #: brings this one back as it was
    superseded_by: str | None = None
    prior_status: str | None = None
    #: edit_geometry (decision 0020): what a planner should know about the shape, in
    #: sentences, and each step as (words, land added, land taken away)
    concerns: list[str] = field(default_factory=list)
    edit_steps: list[tuple] = field(default_factory=list)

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
            **({"revises": self.revises} if self.revises else {}),
            **({"preview": self.preview} if self.preview else {}),
            **({"concerns": self.concerns} if self.concerns else {}),
        }


class DesignWorkspace:
    """Study layers + candidate zones + proposals for one study area."""

    def __init__(self, layers: dict[str, gpd.GeoDataFrame], area, *,
                 zones: gpd.GeoDataFrame | None = None, params: ZoneParams | None = None,
                 search=None):
        self.area = area
        #: ``search(ZoneParams) -> zones GeoDataFrame`` re-runs the zone search (for
        #: search-settings proposals); None when the suitability input is not at hand
        self.search = search
        self.search_run = 1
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
        self._build_blockers()
        base = self._baseline()
        self._park_block = _Local(base.geometry.make_valid().to_numpy()
                                  if base is not None else [])
        self._access_base: dict | None = None

    # ------------------------------------------------------------------ layers
    def _build_blockers(self) -> None:
        bld = self.layers.get("buildings")
        self._bld = _Local(bld.geometry.make_valid().buffer(self.params.building_setback_m)
                           .to_numpy() if bld is not None and len(bld) else [])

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

    def _check_addition(self, g, skip=None) -> tuple[bool, list[str]]:
        """Gate for land added to an existing park: the hard limits only (buildings,
        streets, study area, other parks) — size and shape rules apply to whole parks,
        not to strips added to one."""
        p = ZoneParams(**{**self.params.to_dict(), "eligible_districts": None,
                          "min_zone_ha": 0.0, "min_width_m": 0.0, "min_compactness": 0.0})
        return self._gate(g, p, skip=skip)

    def _check(self, pr_action: str, g, skip=None):
        """The gate a proposal of this kind must pass."""
        if pr_action == "expand_park":
            return self._check_addition(g, skip=skip)
        return self._gate(g, self.params, skip=skip)

    def _gate(self, g, p: ZoneParams, skip=None) -> tuple[bool, list[str]]:
        if g is None or g.is_empty:
            return False, ["nothing to add"]
        z = gpd.GeoDataFrame({"zone_id": ["_"]}, geometry=[g], crs=self.crs)
        z = validate_zones(z, p, buildings=self.layers.get("buildings"),
                           parks=self._baseline(), study_area=self.area.polygon,
                           crs=self.crs, parcels=self.parcels, right_of_way=self._row)
        iss = [s for s in str(z["issues"].iat[0]).split("; ") if s]
        iss += self._overlaps_other_proposals(g, skip=skip)
        return not iss, iss

    def _overlaps_other_proposals(self, g, skip=None) -> list[str]:
        """Overlap with live proposals that pass the gate (failed ones are not claims on
        the land). ``skip``: an id or a set of ids to ignore."""
        skip = {skip} if isinstance(skip, str) else set(skip or ())
        out = []
        for pid, pr in self.proposals.items():
            if pid in skip or pr.status not in ("pending", "applied") or pr.geometry is None \
                    or not (pr.valid or pr.status == "applied"):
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

    def rules(self) -> dict:
        p = self.params
        return {"building_setback_m": p.building_setback_m, "road_setback_m": p.road_setback_m,
                "smooth_m": p.smooth_m, "eligible_districts": None if p.eligible_districts is
                None else tuple(p.eligible_districts)}

    def _add(self, **kw) -> Proposal:
        built = [p for p in kw.get("parcels", []) if p.get("built")]
        if built:
            uses = sorted({p.get("use") or "built" for p in built})
            kw["notes"] = [*kw.get("notes", []), (
                f"uses open land on {len(built)} parcel(s) that have buildings on them "
                f"({', '.join(uses[:3])}); confirm that land is really free")]
        kw.setdefault("rules", self.rules())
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
        geom = self._expand_geom(park, distance_m, land_rule)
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

    def _expand_geom(self, park, distance_m: float, land_rule: str):
        ring = park.buffer(distance_m).difference(park)
        add = self.carve(ring, land_rule)
        if not add.is_empty:
            add = add.buffer(-STRIP_M).buffer(STRIP_M).intersection(add)
        pieces = [x for x in _parts(add) if x.area >= MIN_PIECE_M2 and
                  x.distance(park) <= TOUCH_M]
        return _union(pieces) if pieces else None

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
            zone_inputs={zone_id: (self.search_run, g)},
            call=f"ws.new_park_from_zone({zone_id!r})")

    def new_park_from_parcels(self, parcel_ids: list[str], land_rule: str = "acquirable",
                              name: str | None = None, rationale: str = "") -> Proposal:
        ids = [str(x) for x in parcel_ids]
        missing = [i for i in ids if i not in self.parcels.index]
        if missing:
            raise KeyError(f"unknown parcel id(s): {', '.join(missing[:5])}")
        sel = self.parcels.loc[ids]
        parts = self._parcel_park_parts(ids, land_rule)
        notes = []
        refused = [i for i in ids if sel.geometry.loc[i].intersection(self.land(land_rule))
                   .area < 1.0]
        if refused:
            notes.append(f"{len(refused)} of {len(ids)} parcels are not allowed under "
                         f"land_rule={land_rule!r}: {', '.join(refused[:5])}")
        keep_m2 = None
        if len(parts) > 1:
            notes.append(f"the parcels form {len(parts)} separate pieces (split by a street or "
                         "building); kept all of them" if parts[1].area >= MIN_PART_M2 else
                         "small leftover pieces were dropped")
            keep_m2 = MIN_PART_M2 if parts[0].area >= MIN_PART_M2 else parts[0].area * 0.999
            parts = [x for x in parts if x.area >= MIN_PART_M2] or parts[:1]
        geom = _union(parts) if parts else None
        ok, issues = self._gate(geom, self.params)
        return self._add(
            action="new_park", target="+".join(ids[:3]) + ("…" if len(ids) > 3 else ""),
            name=name or "New park", geometry=geom,
            params={"parcel_ids": ids, "land_rule": land_rule}, valid=ok, issues=issues,
            notes=notes, parcels=self.parcel_rows(geom), rationale=rationale,
            rules={**self.rules(), "n_parts": len(parts), "keep_parts_m2": keep_m2},
            call=f"ws.new_park_from_parcels({ids!r}, land_rule={land_rule!r})")

    def _parcel_park_parts(self, ids: list[str], land_rule: str) -> list:
        """Parcels → one piece of land (slivers closed), carved, smoothed; its parts,
        largest first (before small leftovers are dropped)."""
        sel = self.parcels.loc[ids]
        raw = _union(sel.geometry.make_valid().buffer(SLIVER_M, join_style="mitre"))
        raw = raw.buffer(-SLIVER_M, join_style="mitre")
        g = self.carve(raw, land_rule)
        sm = self.params.smooth_m
        if not g.is_empty and sm > 0:
            g = g.buffer(-sm).buffer(sm).intersection(self.carve(raw, land_rule))
        return sorted(_parts(g), key=lambda x: -x.area)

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
            zone_inputs={i: (self.search_run, self.zones.geometry.loc[i]) for i in ids
                         if self.zones is not None and i in self.zones.index
                         and i not in self.proposals and i not in self.parks.index},
            call=f"ws.merge_zones({ids!r}, gap_m={float(gap_m):g}, land_rule={land_rule!r})")

    def withdraw(self, pid: str) -> Proposal:
        """Reject a pending proposal. If it had set another proposal aside (a revision
        sets aside the pending proposal it revises), that one comes back."""
        pr = self.proposals[pid]
        if pr.status == "applied":
            raise ValueError(f"{pid} is already applied; the planner can undo it")
        pr.status = "withdrawn"
        self._restore(pid)
        return pr

    def unapply(self, pid: str) -> list[str]:
        """Called by the **person**: undo an applied proposal. It goes back to pending,
        and anything it replaced comes back as it was. A shape edit is taken back
        altogether instead. → ids brought back."""
        pr = self.proposals[pid]
        if "edits" in pr.params:
            return [i for i in self.undo_edit(pid)["back"] if i in self.proposals]
        if pr.status != "applied":
            raise ValueError(f"{pid} is {pr.status}, not applied")
        if pr.action == "search_settings":
            raise ValueError(f"{pid} changed the search settings; undo it by applying the "
                             "previous settings")
        pr.status = "pending"
        pr.valid, pr.issues = self._regate(pr)
        # only what it replaced *when applied* comes back; a pending original that a
        # pending revision set aside stays aside while the revision is pending again
        return self._restore(pid, only_applied=True)

    def _supersede(self, q: Proposal, by: str) -> None:
        if q.status in ("pending", "applied"):
            q.prior_status, q.status, q.superseded_by = q.status, "superseded", by

    def _restore(self, by: str, only_applied: bool = False) -> list[str]:
        back = []
        for q in self.proposals.values():
            if q.status == "superseded" and q.superseded_by == by and (
                    not only_applied or q.prior_status == "applied"):
                q.status, q.superseded_by = q.prior_status or "pending", None
                q.prior_status = None
                if q.status == "pending" and q.geometry is not None:
                    q.valid, q.issues = self._regate(q)
                back.append(q.proposal_id)
        return back

    def apply(self, ids: list[str]) -> list[str]:
        """Called by the **person**, never by the model."""
        done = []
        for pid in ids:
            pr = self.proposals[pid]
            if pr.status != "pending":
                continue
            if pr.action == "search_settings":
                raise ValueError(f"{pid} changes the search settings: apply it with "
                                 "apply_settings(), which re-runs the zone search")
            if pr.geometry is None:
                continue
            pr.status = "applied"
            done.append(pid)
            if pr.revises and pr.revises in self.proposals:
                self._supersede(self.proposals[pr.revises], pid)
            # a merge replaces the proposals it was built from
            if pr.action == "merge_zones":
                src = set(pr.params.get("ids", []))
                for oid, other in self.proposals.items():
                    if oid != pid and other.status in ("pending", "applied") and (
                            oid in src or other.target in src):
                        self._supersede(other, pid)
        return done


    # -------------------------------------------------------------- revisions
    def revise(self, pid: str, *, distance_m: float | None = None,
               remove_parcels=(), setback_from=(), shrink_m: float = 0.0,
               name: str | None = None, rationale: str = "") -> Proposal:
        """A changed copy of proposal ``pid``: re-grown to a new ``distance_m`` (park
        expansions), minus some parcels, kept a local distance from a street or feature
        (``setback_from``: ``[{"feature": "Gifford St" | "P03" | "Z02" | "A1" | parcel id,
        "distance_m": 5}]``), and/or shrunk inward by ``shrink_m``. The result is cleaned
        and checked like any proposal and **replaces** ``pid`` when it is applied; a
        pending original that the revision passes is set aside at once."""
        if pid not in self.proposals:
            raise KeyError(f"no proposal {pid!r}; use list_proposals")
        base = self.proposals[pid]
        if base.action == "search_settings":
            raise ValueError(f"{pid} changes search settings; propose new settings instead")
        if base.status not in ("pending", "applied"):
            raise ValueError(f"{pid} is {base.status}; only pending or applied proposals can "
                             "be revised")
        park = self.parks.geometry.loc[base.target] if base.action == "expand_park" else None
        land_rule = base.params.get("land_rule", "acquirable")
        ops: dict = {}
        notes: list[str] = []
        if distance_m is not None:
            if park is None:
                raise ValueError("distance_m applies to park expansions only")
            d = float(distance_m)
            if not 1 <= d <= 200:
                raise ValueError("distance_m must be between 1 and 200")
            g = self._expand_geom(park, d, land_rule) or shapely.GeometryCollection()
            ops["distance_m"] = d
        else:
            g = base.geometry if base.geometry is not None else shapely.GeometryCollection()
        before = g.area
        if remove_parcels:
            ids = [str(x) for x in remove_parcels]
            missing = [i for i in ids if i not in self.parcels.index]
            if missing:
                raise KeyError(f"unknown parcel id(s): {', '.join(missing[:5])}")
            cut = _union(self.parcels.geometry.loc[ids].make_valid())
            notes.append(f"took out {g.intersection(cut).area:.0f} m² on parcel(s) "
                         f"{', '.join(ids)}")
            g = g.difference(cut)
            ops["remove_parcels"] = ids
        bands = []
        zone_inputs = dict(base.zone_inputs)
        for item in setback_from or ():
            item = item if isinstance(item, dict) else {"feature": item}
            feat = str(item.get("feature") or "").strip()
            d = float(item.get("distance_m", 5.0))
            if not feat:
                raise ValueError("each setback_from item needs a feature")
            if not 0.5 <= d <= 50:
                raise ValueError("setback distance_m must be between 0.5 and 50")
            band, label, rec = self._setback_band(feat, d, g)
            if self.zones is not None and feat in self.zones.index and feat not in \
                    self.proposals and feat not in self.parks.index:
                zone_inputs[feat] = (self.search_run, self.zones.geometry.loc[feat])
            notes.append(f"kept {d:g} m from {label}: took out "
                         f"{g.intersection(band).area:.0f} m²")
            g = g.difference(band)
            bands.append({**rec, "distance_m": d})
        if bands:
            ops["setback_from"] = bands
        if shrink_m:
            s = float(shrink_m)
            if not 0.5 <= s <= 30:
                raise ValueError("shrink_m must be between 0.5 and 30")
            g = g.buffer(-s)
            ops["shrink_m"] = s
        if not ops:
            raise ValueError("give at least one change: distance_m, remove_parcel_ids, "
                             "setback_from or shrink_m")
        geom = self._clean_revision(g, park)
        notes.append(f"{before / 1e4:.3f} ha → {0 if geom is None else geom.area / 1e4:.3f} ha"
                     if geom is not None else "nothing is left after these changes")
        sources = set(base.params.get("ids", [])) if base.action == "merge_zones" else set()
        ok, issues = self._check(base.action, geom, skip={pid, *sources})
        notes.append(f"replaces {pid} when applied")
        nm = name or (base.name if base.name.endswith("(revised)") else f"{base.name} (revised)")
        args = ", ".join(f"{k}={v!r}" for k, v in ops.items())
        pr = self._add(
            action=base.action, target=base.target, name=nm, geometry=geom,
            params={"revises": pid, "land_rule": land_rule, **ops}, valid=ok, issues=issues,
            notes=notes, parcels=self.parcel_rows(geom), rationale=rationale, revises=pid,
            zone_inputs=zone_inputs, call=f"ws.revise({pid!r}, {args})")
        if ok and base.status == "pending":
            self._supersede(base, pr.proposal_id)   # the revision takes its place
        return pr

    @staticmethod
    def _clean_revision(g, park):
        """Thin strips off, crumbs dropped; additions keep only pieces touching the park."""
        if g is None or g.is_empty:
            return None
        g = shapely.make_valid(g)
        g = g.buffer(-STRIP_M).buffer(STRIP_M).intersection(g)
        pieces = [x for x in _parts(g) if x.area >= MIN_PIECE_M2
                  and (park is None or x.distance(park) <= TOUCH_M)]
        return _union(pieces) if pieces else None

    def match_street(self, name: str) -> list[str]:
        """Street names as written in the parcel addresses that match ``name``."""
        if "street" not in self.parcels:
            raise KeyError("the parcels have no addresses, so streets can't be found by name")
        want = norm_street(name)
        streets = [s for s in self.parcels["street"].dropna().unique()]
        hits = sorted({s for s in streets if norm_street(s) == want})
        if not hits:
            head = want.split()[0] if want else ""
            close = sorted({s for s in streets if head and head in norm_street(s)})[:5]
            raise KeyError(f"no park, zone, proposal, parcel or street called {name!r}"
                           + (f"; streets with a similar name: {', '.join(close)}"
                              if close else ""))
        return hits

    def street_row(self, streets: list[str], g, pad: float):
        """Right-of-way of the named street(s) near ``g``: the street land within
        ``STREET_REACH_M`` of the parcels addressed on it."""
        reach = g.buffer(pad + STREET_REACH_M + 40.0)
        pc = self.parcels
        sub = pc.iloc[sorted(pc.sindex.query(reach, predicate="intersects"))]
        front = sub[sub["street"].isin(streets)]
        if not len(front):
            return shapely.GeometryCollection()
        near = _union(front.geometry.make_valid().buffer(STREET_REACH_M))
        return self._row.near(g, pad + STREET_REACH_M).intersection(near)

    def _setback_band(self, feat: str, d: float, g):
        """→ (land to take out, label, record for the script)."""
        try:
            return self.geom_of(feat).buffer(d), feat, {"feature": feat}
        except KeyError:
            pass
        streets = self.match_street(feat)
        row = self.street_row(streets, g, d)
        if row.is_empty:
            raise ValueError(f"{streets[0]} does not run within "
                             f"{d + STREET_REACH_M:g} m of this proposal")
        return row.buffer(d), streets[0], {"street": streets[0], "streets": streets}

    # ---------------------------------------------------- shape edits (decision 0020)
    def describe_shape(self, fid: str) -> dict:
        """The sides and corners of a zone, proposal or park, and what each borders."""
        from hcd_core.agent.edit import describe

        return describe(self, fid)

    def edit_geometry(self, fid: str, operations, name: str | None = None,
                      rationale: str = "") -> list[Proposal]:
        """Change a shape; the result is in the design at once (see ``agent.edit``)."""
        from hcd_core.agent.edit import edit

        return edit(self, fid, operations, name=name, rationale=rationale)

    def undo_edit(self, pid: str) -> dict:
        from hcd_core.agent.edit import undo

        return undo(self, pid)

    # ------------------------------------------------------- search settings
    def zone_summary(self, z=None) -> dict:
        z = self.zones if z is None else z
        if z is None or not len(z):
            return {"n_zones": 0, "n_valid_zones": 0, "valid_zone_ha": 0.0}
        v = z[z["valid"].fillna(False).astype(bool)] if "valid" in z else z
        return {"n_zones": len(z), "n_valid_zones": len(v),
                "valid_zone_ha": _r(v.geometry.area.sum() / 1e4, 2)}

    def propose_settings(self, changes: dict, rationale: str = "") -> Proposal:
        """A pending change to the zone search settings, with a dry run of the search
        under them (when ``search`` is available). Nothing changes until a person applies
        it (``apply_settings``)."""
        clean = {}
        for k, v in (changes or {}).items():
            if k not in SETTING_LIMITS:
                raise ValueError(f"can't change {k!r}; settings that can change: "
                                 + ", ".join(SETTING_LIMITS))
            lo, hi, what = SETTING_LIMITS[k]
            v = round(float(v), 2)      # the dock's controls hold two decimals
            if not lo <= v <= hi:
                raise ValueError(f"{k} ({what}) must be between {lo:g} and {hi:g}")
            if abs(v - float(getattr(self.params, k))) > 1e-9:
                clean[k] = v
        if not clean:
            raise ValueError("those are the current settings already")
        before = {k: float(getattr(self.params, k)) for k in clean}
        preview = {"before": self.zone_summary()}
        notes = []
        if self.search is None:
            preview["after"] = None
            notes.append("no dry run here (the suitability input is not loaded); applying "
                         "re-runs the zone search")
        else:
            z = self.search(dataclasses.replace(self.params, **clean))
            preview["after"] = self.zone_summary(z)
        label = ", ".join(f"{k} {before[k]:g} → {v:g}" for k, v in clean.items())
        return self._add(
            action="search_settings", target="settings", name=f"Search settings: {label}",
            geometry=None, params={"changes": clean, "before": before}, valid=True,
            issues=[], notes=notes, preview=preview, rationale=rationale,
            call=f"ws.propose_settings({clean!r})")

    def apply_settings(self, pid: str, zones=None) -> dict:
        """Called by the **person**: adopt the settings of proposal ``pid``. ``zones`` are
        the re-run search results (the plugin re-runs the search itself so the map layer
        matches); without them the search runs here. Pending proposals are re-checked
        under the new rules."""
        pr = self.proposals[pid]
        if pr.action != "search_settings" or pr.status != "pending":
            raise ValueError(f"{pid} is not a pending settings proposal")
        new = dataclasses.replace(self.params, **pr.params["changes"])
        if zones is None:
            if self.search is None:
                raise ValueError("the zone search can't be re-run here")
            zones = self.search(new)
        rebuild = new.building_setback_m != self.params.building_setback_m
        self.params = new
        if rebuild:
            self._build_blockers()
        self._land = {}
        self.zones = (zones.to_crs(self.crs).set_index("zone_id", drop=False)
                      if zones is not None and len(zones) else None)
        self.search_run += 1
        pr.status = "applied"
        pr.preview = {**(pr.preview or {}), "result": self.zone_summary()}
        for q in self.proposals.values():
            # one set of settings is in force: earlier applied ones (and pending
            # alternatives) are set aside, so Undo is only offered on the current one
            if q is not pr and q.action == "search_settings" and q.status in (
                    "pending", "applied"):
                self._supersede(q, pid)
        changed = []
        for q in self.proposals.values():
            if q.status != "pending" or q.action == "search_settings" or q.geometry is None:
                continue
            ok, iss = self._regate(q)
            if ok != q.valid:
                changed.append(q.proposal_id)
            q.valid, q.issues = ok, iss
        return {"applied": pid, "changes": pr.params["changes"],
                "zones": pr.preview["result"], "rechecked_changed": changed}

    def _regate(self, q: Proposal) -> tuple[bool, list[str]]:
        sources = set(q.params.get("ids", [])) if q.action == "merge_zones" else set()
        _, iss = self._check(q.action, q.geometry, skip={q.proposal_id, q.revises, *sources})
        if "not connected" in q.issues:
            iss = ["not connected", *iss]
        return not iss, iss

    # ---------------------------------------------------------------- scripts
    def edit_script(self, pid: str, inputs_path: str) -> str:
        """Proposal ``pid`` as a QGIS Processing script (decision 0015)."""
        from hcd_core.agent.script import proposal_script

        return proposal_script(self, [pid], inputs_path)

    def design_script(self, ids, inputs_path: str) -> str:
        from hcd_core.agent.script import proposal_script

        return proposal_script(self, list(ids), inputs_path)

    def export_script_inputs(self, ids, path: str) -> str:
        from hcd_core.agent.script import export_inputs

        return export_inputs(self, list(ids), path)

    def check_script(self, pid: str, workdir: str) -> dict:
        """Run the proposal's script headlessly and compare with the engine's geometry."""
        from hcd_core.agent.script import check_proposal_script

        return check_proposal_script(self, pid, workdir)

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
