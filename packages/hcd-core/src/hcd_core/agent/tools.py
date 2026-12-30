"""Tools the model may call (decisions 0014, 0020).

Four kinds:

* **look** — read the study area: parks, candidate zones, parcels, places by name;
* **propose** — build a pending proposal with deterministic geometry code; nothing is
  applied until a person confirms it in the UI (there is no tool that applies a proposal);
* **edit** — ``edit_geometry`` changes a shape and the change takes effect at once;
  ``undo_edit`` takes it back (decision 0020);
* **talk** — ``ask_user`` (pause and ask a clarifying question) and ``submit_plan``
  (hand a checklist of proposals to the person for confirmation).

Every result is compact JSON. Errors come back as ``{"error": ...}`` with
``is_error`` set, so the model can correct itself.
"""
from __future__ import annotations

import json
import os
from typing import Any

import numpy as np
import pandas as pd

from hcd_core.agent.edit import OPS, resolve
from hcd_core.agent.workspace import LAND_RULES, DesignWorkspace, _r

#: Features held back from the assistant in v0.1 (decision 0016) unless a developer
#: sets HCD_DEV_FEATURES=1: the 'any_parcel' land rule (private yards and lots).
DEV_FEATURES = os.environ.get("HCD_DEV_FEATURES") == "1"
AI_LAND_RULES = {k: v for k, v in LAND_RULES.items() if DEV_FEATURES or k != "any_parcel"}
LAND_RULE_SCHEMA = {
    "type": "string", "enum": list(AI_LAND_RULES),
    "description": "Which parcels the edit may use. " + " ".join(
        f"'{k}': {v}." for k, v in AI_LAND_RULES.items()),
}
RATIONALE = {"type": "string",
             "description": "One sentence: why this edit serves the user's goal."}
KINDS = ["park", "zone", "parcel", "street"]

TOOLS: list[dict[str, Any]] = [
    # ---------------------------------------------------------------- look
    {"name": "describe_study_area",
     "description": "Overview of the study area: name, size, residents, existing park area, "
                    "counts of parks, candidate zones and parcels, the land rules and the "
                    "setbacks in force. Call this first in a new conversation.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "list_parks",
     "description": "Existing parks in the study area (P01, P02 … largest first): name, kind, "
                    "area, share of the edge that faces a street, nearest street.",
     "input_schema": {"type": "object", "properties": {
         "min_area_ha": {"type": "number", "description": "Skip smaller parks (default 0.02)."},
         "limit": {"type": "integer", "description": "Default 25."}}}},
    {"name": "list_candidate_zones",
     "description": "Candidate sites for new parks found by the zone search. Z.. zones pass "
                    "the validation gate (status 'proposed' or 'alternate'); X.. zones were "
                    "rejected (see 'issues', usually too small or too narrow). Includes area, "
                    "suitability score (0–1, higher = more need), zoning, parcels, public "
                    "ownership, distance to the nearest park and a street address.",
     "input_schema": {"type": "object", "properties": {
         "status": {"type": "string", "enum": ["valid", "rejected", "all"],
                    "description": "Default 'valid'."},
         "limit": {"type": "integer", "description": "Default 20."}}}},
    {"name": "find_features",
     "description": "Find parks, zones, parcels or streets by name, address, owner or land "
                    "use (e.g. 'Skiddy', 'Gifford St', 'church', 'Land Bank'). Use this to "
                    "turn a place the user mentions into feature ids. Never guess ids.",
     "input_schema": {"type": "object", "required": ["query"], "properties": {
         "query": {"type": "string"},
         "kinds": {"type": "array", "items": {"type": "string", "enum": KINDS},
                   "description": "Default: all kinds."},
         "limit": {"type": "integer", "description": "Per kind, default 8."}}}},
    {"name": "nearby_features",
     "description": "Parks, zones and parcels near a feature (park P.., zone Z../X.., "
                    "proposal A.. or parcel id), with distance and whether a street lies "
                    "between them. Use for 'next to', 'near', 'across from'.",
     "input_schema": {"type": "object", "required": ["feature_id"], "properties": {
         "feature_id": {"type": "string"},
         "radius_m": {"type": "number", "description": "Default 60, max 400."},
         "kinds": {"type": "array", "items": {"type": "string", "enum": KINDS[:3]}},
         "parcel_filter": {"type": "string", "enum": ["acquirable", "vacant", "public", "any"],
                           "description": "Which parcels to list (default 'acquirable')."}}}},
    {"name": "get_parcels",
     "description": "Details of specific parcels: address, zoning, land use, public/vacant/"
                    "acquirable flags, area.",
     "input_schema": {"type": "object", "required": ["parcel_ids"], "properties": {
         "parcel_ids": {"type": "array", "items": {"type": "string"}, "maxItems": 40}}}},
    {"name": "expansion_options",
     "description": "For every park, how much land an expansion of distance_m would add under "
                    "a land rule (a preview — creates no proposal). Use it to choose which "
                    "parks are worth expanding.",
     "input_schema": {"type": "object", "properties": {
         "distance_m": {"type": "number", "description": "Default 20."},
         "land_rule": LAND_RULE_SCHEMA,
         "min_area_ha": {"type": "number", "description": "Parks below this are skipped "
                                                          "(default 0.02)."}}}},
    {"name": "greenspace_status",
     "description": "Existing park area, area added by applied and pending proposals, the % "
                    "change, and progress toward the goal if one is set.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "set_goal",
     "description": "Record the user's goal: increase park area by a percentage, or add a "
                    "number of hectares. Returns the target in hectares.",
     "input_schema": {"type": "object", "properties": {
         "increase_pct": {"type": "number"}, "add_ha": {"type": "number"}}}},
    {"name": "access_impact",
     "description": "Park area within 400 m of residents (average per resident) before and "
                    "after the applied + pending proposals, and how many residents gain. "
                    "Slower (a few seconds): call once per plan, not per proposal.",
     "input_schema": {"type": "object", "properties": {}}},
    # ------------------------------------------------------------- propose
    {"name": "propose_park_expansion",
     "description": "Propose growing an existing park outward by up to distance_m. The code "
                    "buffers the park, keeps only land allowed by land_rule, removes "
                    "buildings and setbacks and the street with its setback, and keeps only "
                    "land touching the park. Parks never grow across streets, so a park "
                    "surrounded by streets cannot grow. Creates a PENDING proposal.",
     "input_schema": {"type": "object", "required": ["park_id", "distance_m"], "properties": {
         "park_id": {"type": "string"}, "distance_m": {"type": "number", "minimum": 1,
                                                       "maximum": 200},
         "land_rule": LAND_RULE_SCHEMA, "rationale": RATIONALE}}},
    {"name": "propose_new_park",
     "description": "Propose a new park, either from a candidate zone (zone_id) or from a "
                    "set of parcels (parcel_ids). Parcels are joined, then buildings, "
                    "setbacks and streets are cut out and the shape is cleaned; the result "
                    "is checked against the validation gate. Creates a PENDING proposal.",
     "input_schema": {"type": "object", "properties": {
         "zone_id": {"type": "string"},
         "parcel_ids": {"type": "array", "items": {"type": "string"}, "maxItems": 40},
         "land_rule": LAND_RULE_SCHEMA,
         "name": {"type": "string", "description": "Short working name."},
         "rationale": RATIONALE}}},
    {"name": "propose_zone_merge",
     "description": "Propose joining two or more zones (Z../X..) or proposals (A..) into one "
                    "park across gaps of at most gap_m, using only land allowed by "
                    "land_rule. Never across a street or a building; the result says if "
                    "they could not be connected. Creates a PENDING proposal.",
     "input_schema": {"type": "object", "required": ["ids"], "properties": {
         "ids": {"type": "array", "items": {"type": "string"}, "minItems": 2},
         "gap_m": {"type": "number", "description": "Default 15, max 60."},
         "land_rule": LAND_RULE_SCHEMA, "name": {"type": "string"}, "rationale": RATIONALE}}},
    {"name": "revise_proposal",
     "description": "Re-grow a park expansion to a new distance_m instead of the one it was "
                    "proposed with ('only grow it 10 m'). For any other change to a shape "
                    "use edit_geometry.",
     "input_schema": {"type": "object", "required": ["proposal_id", "distance_m"],
                      "properties": {
         "proposal_id": {"type": "string"},
         "distance_m": {"type": "number", "description": "The new growth distance, 1–200 m."},
         "name": {"type": "string"}, "rationale": RATIONALE}}},
    # ---------------------------------------------------------------- edit
    {"name": "describe_shape",
     "description": "Read the shape of a zone (Z../X..), proposal (A..) or park (P..): its "
                    "sides clockwise from the north (S1, S2 …) with the direction each faces, "
                    "its length and what lies beyond it (street, lot and whether that lot is "
                    "available), and its corners (C1 …). Call it before edit_geometry unless "
                    "the instruction names no particular side.",
     "input_schema": {"type": "object", "required": ["id"], "properties": {
         "id": {"type": "string"}}}},
    {"name": "edit_geometry",
     "description": "Change the shape of a zone, proposal or park. TAKES EFFECT AT ONCE: the "
                    "new shape replaces the old one in the design; no confirmation is needed "
                    "and the user can undo it. It draws what you ask even where that breaks a "
                    "rule, and returns 'concerns' to tell the user about. An error means "
                    "nothing was changed. Do everything the user asked for in ONE call: "
                    "operations run in order, and side and corner labels always mean the "
                    "shape as describe_shape gave it before the call.\n"
                    "Operations:\n"
                    "- move_side {sides, direction: in|out, distance_m}: push sides straight "
                    "in (smaller) or out (bigger). sides: labels, a direction ('north'), a "
                    "street name, or ['all'] for every side.\n"
                    "- move_corner {corner, direction: a compass direction, in or out, "
                    "distance_m}\n"
                    "- resize {area_ha or change_pct, sides?}: exact target area; moves the "
                    "given sides, or every side.\n"
                    "- straighten {detail_m? (default 3)}: straight edges, sharp corners.\n"
                    "- fill_notches {width_m}: fill gaps and notches up to that wide.\n"
                    "- rectangle {}: a rectangle of the same area.\n"
                    "- shift {direction, distance_m}; rotate {degrees_clockwise}\n"
                    "- add_parcels / remove_parcels {parcel_ids}\n"
                    "- keep_distance {from: street name or feature id, distance_m}: the total "
                    "gap afterwards, not how far it moves. From a street it is measured from "
                    "the property line (the edge of the right-of-way, which usually includes "
                    "the sidewalk), not the curb or the centreline; say so to the user\n"
                    "- split {parts or shares, cut?, gap_m?, parallel_to?}: two or more parks "
                    "from one, equal unless shares are given (e.g. [2, 1]). cut: the cutting "
                    "line runs across the long way (default), along it, north-south or "
                    "east-west; parallel_to: a side it runs parallel to. The first share is "
                    "the northern part (western if the cut runs north-south). gap_m leaves a "
                    "strip for a path. Must be last.",
     "input_schema": {"type": "object", "required": ["id", "operations"], "properties": {
         "id": {"type": "string", "description": "The shape to change. A zone or proposal "
                                                 "that was edited before is followed to its "
                                                 "current version."},
         "operations": {"type": "array", "minItems": 1, "maxItems": 8, "items": {
             "type": "object", "required": ["op"], "properties": {
                 "op": {"type": "string", "enum": list(OPS)},
                 "sides": {"type": "array", "items": {"type": "string"}},
                 "corner": {"type": "string"},
                 "direction": {"type": "string", "enum": [
                     "in", "out", "north", "north-east", "east", "south-east", "south",
                     "south-west", "west", "north-west"]},
                 "distance_m": {"type": "number", "description": "Always positive."},
                 "area_ha": {"type": "number"}, "change_pct": {"type": "number"},
                 "detail_m": {"type": "number"}, "width_m": {"type": "number"},
                 "degrees_clockwise": {"type": "number"},
                 "parcel_ids": {"type": "array", "items": {"type": "string"}},
                 "from": {"type": "string"},
                 "parts": {"type": "integer"},
                 "shares": {"type": "array", "items": {"type": "number"}},
                 "cut": {"type": "string",
                         "enum": ["across", "along", "north-south", "east-west"]},
                 "gap_m": {"type": "number"}, "parallel_to": {"type": "string"}}}},
         "name": {"type": "string", "description": "A new name, if the user gave one."},
         "rationale": RATIONALE}}},
    {"name": "undo_edit",
     "description": "Take back a shape edit (the A.. id edit_geometry returned): the shape "
                    "before it returns. All parts of a split are taken back together. Use when "
                    "the user says undo, or before redoing an edit they were unhappy with.",
     "input_schema": {"type": "object", "required": ["proposal_id"], "properties": {
         "proposal_id": {"type": "string"}}}},
    {"name": "preview_search_settings",
     "description": "Dry-run the zone search with different settings and propose them. "
                    "Settings that can change: threshold (suitability, 0.05–0.95), "
                    "min_zone_ha (0.05–5), road_setback_m (0–20), building_setback_m "
                    "(0–20), min_width_m (5–60). Returns candidate zones before vs after. "
                    "Nothing changes until the planner applies the settings proposal; then "
                    "the search re-runs and zone ids change.",
     "input_schema": {"type": "object", "required": ["changes"], "properties": {
         "changes": {"type": "object", "properties": {
             "threshold": {"type": "number"}, "min_zone_ha": {"type": "number"},
             "road_setback_m": {"type": "number"}, "building_setback_m": {"type": "number"},
             "min_width_m": {"type": "number"}}},
         "rationale": RATIONALE}}},
    {"name": "proposal_steps",
     "description": "The GIS steps behind a proposal, as in its QGIS script (buffer, "
                    "difference, …). Use to explain how a proposal was drawn.",
     "input_schema": {"type": "object", "required": ["proposal_id"],
                      "properties": {"proposal_id": {"type": "string"}}}},
    {"name": "withdraw_proposal",
     "description": "Withdraw one of your pending proposals (e.g. superseded or failing).",
     "input_schema": {"type": "object", "required": ["proposal_id"], "properties": {
         "proposal_id": {"type": "string"}}}},
    {"name": "list_proposals",
     "description": "All proposals in this session with status, area and checks.",
     "input_schema": {"type": "object", "properties": {}}},
    # ---------------------------------------------------------------- talk
    {"name": "ask_user",
     "description": "Ask the user a clarifying question and wait for the answer. Use it when a "
                    "place reference matches more than one feature, when an edit would use "
                    "private land, or when the goal is unclear. Offer 2–4 short options.",
     "input_schema": {"type": "object", "required": ["question"], "properties": {
         "question": {"type": "string"},
         "options": {"type": "array", "items": {"type": "string"}, "maxItems": 4}}}},
    {"name": "submit_plan",
     "description": "Present a plan to the user as a checklist of pending proposals for "
                    "confirmation. The user ticks which to apply; you cannot apply anything "
                    "yourself. Call once the proposals for a goal are ready.",
     "input_schema": {"type": "object", "required": ["proposal_ids", "summary"],
                      "properties": {
         "goal": {"type": "string"},
         "proposal_ids": {"type": "array", "items": {"type": "string"}},
         "summary": {"type": "string", "description": "2–4 sentences: what the plan does and "
                                                      "whether it meets the goal."},
         "tradeoffs": {"type": "array", "items": {"type": "string"}, "maxItems": 4}}}},
]

TOOL_NAMES = {t["name"] for t in TOOLS}
PAUSE_TOOLS = {"ask_user"}          # the loop stops and waits for the person
EDIT_TOOLS = {"edit_geometry", "undo_edit"}      # these change the design at once
PROPOSE_TOOLS = {"propose_park_expansion", "propose_new_park", "propose_zone_merge",
                 "revise_proposal", "preview_search_settings"}


def _missing(v) -> bool:
    if v is None or v is pd.NA:
        return True
    return isinstance(v, (float, np.floating)) and bool(np.isnan(v))


def _clean(v):
    if isinstance(v, dict):
        return {k: _clean(x) for k, x in v.items() if not _missing(x)}
    if isinstance(v, (list, tuple)):
        return [_clean(x) for x in v]
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating, float)):
        return None if np.isnan(v) else round(float(v), 3)
    if isinstance(v, np.bool_):
        return bool(v)
    if v is pd.NA:
        return None
    return v


class ToolRunner:
    """Executes tool calls against a DesignWorkspace."""

    def __init__(self, ws: DesignWorkspace):
        self.ws = ws
        self.plan: dict | None = None
        self.question: dict | None = None
        self._addr: dict[str, str] = {}

    def run(self, name: str, args: dict) -> tuple[str, bool]:
        """→ (JSON text, is_error)."""
        if name not in TOOL_NAMES:
            return json.dumps({"error": f"unknown tool {name}"}), True
        rule = (args or {}).get("land_rule")
        if rule is not None and rule not in AI_LAND_RULES:
            return json.dumps({"error": f"land_rule {rule!r} is not available; use one of "
                               + ", ".join(AI_LAND_RULES)}), True
        try:
            out = getattr(self, f"t_{name}")(**(args or {}))
            return json.dumps(_clean(out), ensure_ascii=False, default=str), False
        except (KeyError, ValueError, TypeError) as e:
            msg = e.args[0] if isinstance(e, KeyError) and e.args else str(e)
            return json.dumps({"error": str(msg)}), True

    # ------------------------------------------------------------------ helpers
    def _zone_address(self, zid: str) -> str | None:
        if zid not in self._addr:
            z = self.ws.zones.loc[zid]
            rows = self.ws.parcel_rows(z.geometry)
            rows.sort(key=lambda r: -r.get("used_m2", 0))
            self._addr[zid] = next((r["address"] for r in rows if r.get("address")), None)
        return self._addr[zid]

    def _nearest_street(self, g) -> str | None:
        pc = self.ws.parcels
        if "street" not in pc:
            return None
        idx = pc.sindex.query(g.buffer(25), predicate="intersects")
        if not len(idx):
            return None
        sub = pc.iloc[idx]
        s = sub["street"].dropna()
        return s.value_counts().index[0] if len(s) else None

    def _park_row(self, pid):
        p = self.ws.parks.loc[pid]
        return {"park_id": pid, "name": p["name"], "kind": p["kind"],
                "area_ha": _r(p["area_ha"], 3),
                "street_edge_pct": round(100 * self.ws.street_frontage(p.geometry)),
                "near_street": self._nearest_street(p.geometry)}

    def _zone_row(self, zid):
        z = self.ws.zones.loc[zid]
        d = {"zone_id": zid, "status": z.get("status"), "area_ha": _r(z.get("area_ha"), 3),
             "score": _r(z.get("score"), 2), "zoning": z.get("zoning"),
             "n_parcels": z.get("n_parcels"), "n_public_parcels": z.get("n_public"),
             "dist_to_park_m": z.get("dist_to_park_m"), "address": self._zone_address(zid)}
        if z.get("issues"):
            d["issues"] = z.get("issues")
        return d

    # --------------------------------------------------------------------- look
    def t_describe_study_area(self):
        ws, a = self.ws, self.ws.area
        pc = ws.parcels

        def n(c):
            return int(pc[c].fillna(False).astype(bool).sum()) if c in pc else None
        z = ws.zones
        acc = ws._access_base
        if acc is None:
            try:
                acc = ws._access_base = ws.access(statuses=())
            except Exception:  # noqa: BLE001 — demographics optional
                acc = None
        p = ws.params
        return {
            "name": a.label, "parent": a.parent, "area_km2": round(ws.boundary.area / 1e6, 2),
            "residents": acc and acc.get("pop_in_study_area"),
            "park_area_within_400m_per_resident_ha": acc and acc.get(
                "park_ha_within_400m_before"),
            "existing_park_ha": round(ws.baseline_ha(), 2), "n_parks": len(ws.parks),
            "n_parks_over_0_1_ha": int((ws.parks["area_ha"] >= 0.1).sum()),
            "parcels": {"total": len(pc), "vacant": n("is_vacant"), "public": n("owner_is_public"),
                        "acquirable": n("is_acquirable")},
            "candidate_zones": None if z is None else {
                "valid": int(z["valid"].astype(bool).sum()),
                "valid_ha": round(float(z.loc[z["valid"].astype(bool), "area_ha"].sum()), 2),
                "rejected": int((~z["valid"].astype(bool)).sum())},
            "rules": {"building_setback_m": p.building_setback_m,
                      "road_setback_m": p.road_setback_m, "min_new_park_ha": p.min_zone_ha,
                      "min_width_m": p.min_width_m, "land_rules": AI_LAND_RULES,
                      "default_land_rule": "acquirable"},
            "crs": ws.crs,
        }

    def t_list_parks(self, min_area_ha: float = 0.02, limit: int = 25):
        ps = self.ws.parks
        ids = [i for i in ps.index if ps.loc[i, "area_ha"] >= min_area_ha][:limit]
        small = int((ps["area_ha"] < min_area_ha).sum())
        return {"parks": [self._park_row(i) for i in ids],
                "omitted_smaller_than_min": small}

    def t_list_candidate_zones(self, status: str = "valid", limit: int = 20):
        z = self.ws.zones
        if z is None:
            return {"zones": [], "note": "no zone search has been run"}
        v = z["valid"].astype(bool)
        sel = z[v] if status == "valid" else z[~v] if status == "rejected" else z
        return {"zones": [self._zone_row(i) for i in sel.index[:limit]],
                "n_total": len(sel)}

    def t_find_features(self, query: str, kinds=None, limit: int = 8):
        q = str(query).strip().lower()
        if not q:
            raise ValueError("query is empty")
        kinds = kinds or KINDS
        ws, out = self.ws, {}
        if "park" in kinds:
            ps = ws.parks
            hit = ps[ps["name"].str.lower().str.contains(q, regex=False)
                     | ps["kind"].str.lower().str.contains(q, regex=False)
                     | (ps["park_id"].str.lower() == q)]
            out["parks"] = [self._park_row(i) for i in hit.index[:limit]]
        if "zone" in kinds and ws.zones is not None:
            zs = [i for i in ws.zones.index if i.lower() == q or q in str(
                self._zone_address(i) or "").lower()]
            out["zones"] = [self._zone_row(i) for i in zs[:limit]]
        pc = ws.parcels
        if "parcel" in kinds:
            m = pd.Series(False, index=pc.index)
            for c in ("address", "owner", "use_desc", "parcel_id"):
                if c in pc:
                    m |= pc[c].astype(str).str.lower().str.contains(q, regex=False)
            hit = pc[m]
            # acquirable/vacant first: those are the ones an edit can use
            key = (hit.get("is_acquirable", False).fillna(False).astype(int) * 2
                   + hit.get("is_vacant", False).fillna(False).astype(int))
            hit = hit.loc[key.sort_values(ascending=False).index]
            out["parcels"] = [ws._parcel_dict(r) for _, r in hit.head(limit).iterrows()]
            out["n_parcels_matching"] = int(m.sum())
        if "street" in kinds and "street" in pc:
            st = pc["street"].dropna()
            names = sorted({s for s in st.unique() if q in s.lower()})[:limit]
            out["streets"] = [{
                "street": s, "n_parcels": int((st == s).sum()),
                "n_acquirable": int(pc.loc[st[st == s].index, "is_acquirable"].fillna(False)
                                    .astype(bool).sum()) if "is_acquirable" in pc else None}
                for s in names]
        return out

    def t_nearby_features(self, feature_id: str, radius_m: float = 60.0, kinds=None,
                          parcel_filter: str = "acquirable"):
        ws = self.ws
        g = ws.geom_of(feature_id)
        if g is None:
            raise ValueError(f"{feature_id} has no geometry")
        radius_m = min(float(radius_m), 400.0)
        kinds = kinds or ["park", "zone", "parcel"]
        reach = g.buffer(radius_m)
        out: dict[str, Any] = {"feature_id": feature_id, "radius_m": radius_m}

        def rel(h):
            return {"distance_m": round(g.distance(h)), "across_street": ws.crosses_street(g, h)}
        if "park" in kinds:
            ps = ws.parks
            ids = [i for i in ps.index[ps.sindex.query(reach, predicate="intersects")]
                   if i != feature_id]
            out["parks"] = sorted(({**self._park_row(i), **rel(ps.geometry.loc[i])} for i in ids),
                                  key=lambda d: d["distance_m"])[:10]
        if "zone" in kinds and ws.zones is not None:
            zs = ws.zones
            ids = [i for i in zs.index[zs.sindex.query(reach, predicate="intersects")]
                   if i != feature_id]
            out["zones"] = sorted(({**self._zone_row(i), **rel(zs.geometry.loc[i])} for i in ids),
                                  key=lambda d: d["distance_m"])[:10]
        if "parcel" in kinds:
            pc = ws.parcels
            sub = pc.iloc[pc.sindex.query(reach, predicate="intersects")]
            col = {"acquirable": "is_acquirable", "vacant": "is_vacant",
                   "public": "owner_is_public"}.get(parcel_filter)
            if col and col in sub:
                sub = sub[sub[col].fillna(False).astype(bool)]
            sub = sub[sub.geometry.intersection(g).area < 0.5 * sub.geometry.area]  # not itself
            rows = [{**ws._parcel_dict(r), **rel(r.geometry)} for _, r in sub.iterrows()]
            out["parcels"] = sorted(rows, key=lambda d: d["distance_m"])[:15]
            out["parcel_filter"] = parcel_filter
        return out

    def t_get_parcels(self, parcel_ids):
        pc = self.ws.parcels
        found = [self.ws._parcel_dict(pc.loc[str(i)]) for i in parcel_ids if str(i) in pc.index]
        missing = [i for i in parcel_ids if str(i) not in pc.index]
        return {"parcels": found, "not_found": missing}

    def t_expansion_options(self, distance_m: float = 20.0, land_rule: str = "acquirable",
                            min_area_ha: float = 0.02):
        ws, rows = self.ws, []
        for pid in ws.parks.index:
            if ws.parks.loc[pid, "area_ha"] < min_area_ha:
                continue
            pr = ws.expand_park(pid, distance_m, land_rule)
            ws.proposals.pop(pr.proposal_id)         # preview only
            rows.append({"park_id": pid, "name": ws.parks.loc[pid, "name"],
                         "park_ha": _r(ws.parks.loc[pid, "area_ha"], 3),
                         "would_add_ha": _r(pr.area_ha, 3),
                         "private_parcels": sum(not p.get("public") for p in pr.parcels),
                         "passes_checks": pr.valid})
        rows.sort(key=lambda d: -(d["would_add_ha"] or 0))
        return {"distance_m": distance_m, "land_rule": land_rule, "options": rows,
                "n_parks_that_can_grow": sum((r["would_add_ha"] or 0) > 0 for r in rows)}

    def t_greenspace_status(self):
        return self.ws.status()

    def t_set_goal(self, increase_pct=None, add_ha=None):
        return self.ws.set_goal(increase_pct=increase_pct, add_ha=add_ha)

    def t_access_impact(self):
        r = self.ws.access()
        return r or {"error": "no demographics layer"}

    # ------------------------------------------------------------------ propose
    def _proposal_result(self, pr):
        s = pr.summary()
        s["greenspace_status"] = self.ws.status()
        return s

    def t_propose_park_expansion(self, park_id, distance_m, land_rule="acquirable",
                                 rationale=""):
        return self._proposal_result(self.ws.expand_park(park_id, distance_m, land_rule,
                                                         rationale=rationale))

    def t_propose_new_park(self, zone_id=None, parcel_ids=None, land_rule="acquirable",
                           name=None, rationale=""):
        if bool(zone_id) == bool(parcel_ids):
            raise ValueError("give exactly one of zone_id or parcel_ids")
        if zone_id:
            pr = self.ws.new_park_from_zone(zone_id, name=name, rationale=rationale)
        else:
            pr = self.ws.new_park_from_parcels(parcel_ids, land_rule, name=name,
                                               rationale=rationale)
        return self._proposal_result(pr)

    def t_propose_zone_merge(self, ids, gap_m=15.0, land_rule="acquirable", name=None,
                             rationale=""):
        gap_m = min(float(gap_m), 60.0)
        return self._proposal_result(self.ws.merge_zones(ids, gap_m, land_rule, name=name,
                                                         rationale=rationale))

    def t_revise_proposal(self, proposal_id, distance_m=None, remove_parcel_ids=None,
                          setback_from=None, shrink_m=None, name=None, rationale=""):
        return self._proposal_result(self.ws.revise(
            proposal_id, distance_m=distance_m, remove_parcels=remove_parcel_ids or (),
            setback_from=setback_from or (), shrink_m=shrink_m or 0.0, name=name,
            rationale=rationale))

    def t_preview_search_settings(self, changes, rationale=""):
        pr = self.ws.propose_settings(changes, rationale=rationale)
        s = pr.summary()
        s["current_settings"] = {k: getattr(self.ws.params, k) for k in
                                 ("threshold", "min_zone_ha", "road_setback_m",
                                  "building_setback_m", "min_width_m")}
        return s

    def t_proposal_steps(self, proposal_id):
        from hcd_core.agent.script import proposal_script

        if proposal_id not in self.ws.proposals:
            raise KeyError(f"no proposal {proposal_id}")
        text = proposal_script(self.ws, [proposal_id], "<inputs>")
        steps = [ln[2:] for ln in text.splitlines()
                 if ln.startswith("# ") and not ln.startswith("# Show")]
        n = sum(" = run(" in ln for ln in text.splitlines())
        return {"proposal_id": proposal_id, "n_processing_steps": n, "steps": steps}

    def t_withdraw_proposal(self, proposal_id):
        if proposal_id not in self.ws.proposals:
            raise KeyError(f"no proposal {proposal_id}")
        self.ws.withdraw(proposal_id)
        return {"withdrawn": proposal_id, "greenspace_status": self.ws.status()}

    def t_list_proposals(self):
        return {"proposals": [{k: v for k, v in p.summary().items() if k != "parcels"}
                              for p in self.ws.proposals.values()],
                "greenspace_status": self.ws.status()}

    # --------------------------------------------------------------------- edit
    def t_describe_shape(self, id):
        return self.ws.describe_shape(id)

    def t_edit_geometry(self, id, operations, name=None, rationale=""):
        ws = self.ws
        before = ws.geom_of(resolve(ws, id)).area
        made = ws.edit_geometry(id, operations, name=name, rationale=rationale)
        first = made[0]
        out = {"done": True, "in_the_design_as": [p.proposal_id for p in made],
               "replaces": first.revises or first.params["source"],
               "what_was_done": [w for w, _, _ in first.edit_steps],
               "area_ha": {"before": _r(before / 1e4, 3),
                           "after": [_r(p.area_ha, 3) for p in made]}}
        if first.action == "expand_park":
            out["area_ha"] = {"land_added_to_the_park": _r(first.area_ha, 3)}
        if len(made) > 1:
            out["parts"] = [{"id": p.proposal_id, "name": p.name, "area_ha": _r(p.area_ha, 3),
                             "concerns": p.concerns} for p in made]
        else:
            out["concerns"] = first.concerns
        out["greenspace_status"] = ws.status()
        return out

    def t_undo_edit(self, proposal_id):
        if proposal_id not in self.ws.proposals:
            raise KeyError(f"no proposal {proposal_id}")
        r = self.ws.undo_edit(proposal_id)
        return {"undone": r["undone"], "back_on_the_map": r["back"],
                "greenspace_status": self.ws.status()}

    # --------------------------------------------------------------------- talk
    def t_ask_user(self, question, options=None):
        self.question = {"question": question, "options": options or []}
        return {"status": "question shown to the user; their answer will follow"}

    def t_submit_plan(self, proposal_ids, summary, goal=None, tradeoffs=None):
        bad = [p for p in proposal_ids if p not in self.ws.proposals]
        if bad:
            raise KeyError(f"unknown proposal(s): {', '.join(bad)}")
        not_pending = [p for p in proposal_ids if self.ws.proposals[p].status != "pending"]
        if not_pending:
            raise ValueError(f"only pending proposals can be in a plan: {', '.join(not_pending)}")
        self.plan = {"goal": goal, "proposal_ids": list(proposal_ids), "summary": summary,
                     "tradeoffs": tradeoffs or []}
        return {"status": "plan shown to the user as a checklist; they will confirm which "
                          "proposals to apply", "greenspace_status": self.ws.status()}
