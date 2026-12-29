"""Each design proposal as a runnable QGIS Processing script (decision 0015).

The design assistant's proposals are built by ``DesignWorkspace`` with Shapely. This
module writes the *same* construction as a short PyQGIS script made only of standard
Processing algorithms (``native:buffer``, ``native:difference``, …), so a planner can
read every step, change a number and run it again in QGIS without HCD.

Claude never writes these scripts. Each kind of edit has one fixed template here, filled
in with the features and parameters of the proposal. ``check_proposal_script`` runs a
script headlessly (a small stand-in for ``processing.run``) and compares its result with
the engine's geometry, so the templates are tested without QGIS.

The script reads the study layers around the proposal from a small GeoPackage that
``export_inputs`` writes next to it:

    work_area       the study area, cut to a box around the proposal(s)
    parcels         parcel_id, address, street, zoning, is_acquirable, owner_is_public
    buildings       building footprints
    existing_parks  every existing park polygon (what new land may not overlap)
    parks           existing parks as units with their park_id (P01 …)
    zones           the candidate zones the proposals were built from, keyed zone_key
    edit_shapes     for shape edits: the land each step added or took away (0020)
"""
from __future__ import annotations

import builtins
import os
import re
import textwrap
from dataclasses import dataclass

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

from hcd_core.agent.workspace import (
    MIN_PIECE_M2,
    STREET_REACH_M,
    STRIP_M,
    TOUCH_M,
    _parts,
    _union,
)
from hcd_core.params import SLIVER_M

#: buffers: segments per quarter circle and mitre limit, chosen to match Shapely's
#: defaults so the script and the engine draw the same curves
SEGMENTS = 16
MITER_LIMIT = 5.0
#: extra room around the proposal(s) in the input GeoPackage, beyond the largest distance
MARGIN_M = 60.0


@dataclass(frozen=True)
class Var:
    name: str


@dataclass(frozen=True)
class Src:
    layer: str


@dataclass
class Step:
    var: str
    alg: str
    params: dict
    comment: str = ""


def _q(v) -> str:
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, (int, float)):
        return f"{v:g}"
    return "'" + str(v).replace("'", "''") + "'"


def expr(where: list[tuple]) -> str:
    """[("park_id", "=", "P03"), ("zoning", "in", ["R1", "R2"]), ("area", ">=", 25)]
    → "park_id = 'P03' AND zoning IN ('R1', 'R2') AND area($geometry) >= 25"
    (HCD's field names are plain words, so they need no quotes)."""
    out = []
    for f, op, v in where:
        if f == "area":
            out.append(f"area($geometry) {op} {_q(v)}")
        elif op == "in":
            out.append(f'{f} IN ({", ".join(_q(x) for x in v)})')
        else:
            out.append(f"{f} {op} {_q(v)}")
    return " AND ".join(out)


class Builder:
    """Collects Processing steps; shared inputs (allowed land, setback bands) are built
    once per script."""

    def __init__(self, ws):
        self.ws = ws
        self.steps: list[Step] = []
        self._names: set[str] = set()
        self._memo: dict = {}
        self.results: dict[str, Var] = {}
        self.rules = ws.rules()     # the rules of the proposal being written

    # ------------------------------------------------------------ primitives
    def _var(self, base: str) -> str:
        base = re.sub(r"\W", "_", base).strip("_").lower() or "layer"
        name, i = base, 2
        while name in self._names:
            name, i = f"{base}_{i}", i + 1
        self._names.add(name)
        return name

    def add(self, base: str, alg: str, params: dict, comment: str = "") -> Var:
        v = self._var(base)
        self.steps.append(Step(v, alg, params, comment))
        return Var(v)

    def select(self, layer, where, base, comment=""):
        return self.add(base, "native:extractbyexpression",
                        {"INPUT": Src(layer) if isinstance(layer, str) else layer,
                         "EXPRESSION": expr(where)}, comment)

    def buffer(self, inp, d, base, comment="", mitre=False):
        return self.add(base, "native:buffer", {
            "INPUT": inp, "DISTANCE": float(d), "SEGMENTS": SEGMENTS, "END_CAP_STYLE": 0,
            "JOIN_STYLE": 1 if mitre else 0, "MITER_LIMIT": MITER_LIMIT, "DISSOLVE": True},
            comment)

    def difference(self, a, b, base, comment=""):
        return self.add(base, "native:difference", {"INPUT": a, "OVERLAY": b}, comment)

    def intersection(self, a, b, base, comment=""):
        return self.add(base, "native:intersection", {"INPUT": a, "OVERLAY": b}, comment)

    def merge(self, layers, base, comment=""):
        m = self.add(base + "_all", "native:mergevectorlayers", {"LAYERS": list(layers)},
                     comment)
        return self.dissolve(m, base)

    def dissolve(self, inp, base, comment=""):
        return self.add(base, "native:dissolve", {"INPUT": inp}, comment)

    def explode(self, inp, base, comment=""):
        return self.add(base, "native:multiparttosingleparts", {"INPUT": inp}, comment)

    def min_area(self, inp, m2, base, comment=""):
        return self.select(inp, [("area", ">=", round(float(m2), 3))], base, comment)

    def touching(self, inp, ref, d, base, comment=""):
        near = self.buffer(ref, d, base + "_reach")
        return self.add(base, "native:extractbylocation",
                        {"INPUT": inp, "PREDICATE": [0], "INTERSECT": near}, comment)

    # --------------------------------------------------- shared derived layers
    def _once(self, key, make):
        if key not in self._memo:
            self._memo[key] = make()
        return self._memo[key]

    def land(self, rule: str) -> Var:
        districts = self.rules.get("eligible_districts")

        def make():
            if rule == "acquirable":
                where = [("is_acquirable", "=", 1)]
                if districts is not None:
                    where.append(("zoning", "in", sorted(districts)))
                what = "acquirable parcels (vacant or public land, not built on, not housing)"
            elif rule == "public":
                where, what = [("owner_is_public", "=", 1)], "publicly owned parcels"
            else:
                where, what = [], "every parcel"
            src = self.select("parcels", where, f"parcels_{rule}",
                              f"Land rule '{rule}': {what}") if where else Src("parcels")
            j = self.buffer(src, SLIVER_M, f"land_{rule}_closed", "join neighbouring lots "
                            f"across survey slivers (close {SLIVER_M:g} m, then open)",
                            mitre=True)
            j = self.buffer(j, -SLIVER_M, f"land_{rule}_joined", mitre=True)
            return self.intersection(j, Src("work_area"), f"land_{rule}",
                                     "only inside the study area")
        return self._once(("land", rule, districts if rule == "acquirable" else None), make)

    def buildings_block(self) -> Var:
        d = float(self.rules["building_setback_m"])

        def make():
            if d > 0:
                return self.buffer(Src("buildings"), d, "buildings_setback",
                                   f"buildings plus a {d:g} m setback")
            return self.dissolve(Src("buildings"), "buildings_setback", "buildings")
        return self._once(("bld", d), make)

    def right_of_way(self) -> Var:
        def make():
            t = self.buffer(Src("parcels"), SLIVER_M, "parcels_closed",
                            "Streets are the land between parcels: join all parcels "
                            f"(closing gaps under {2 * SLIVER_M:g} m) …", mitre=True)
            t = self.buffer(t, -SLIVER_M, "parcels_joined", mitre=True)
            return self.difference(Src("work_area"), t, "right_of_way",
                                   "… and what is left is the street right-of-way")
        return self._once("row", make)

    def street_block(self) -> Var:
        d = float(self.rules["road_setback_m"])

        def make():
            row = self.right_of_way()
            if d > 0:
                return self.buffer(row, d, "street_setback",
                                   f"right-of-way plus a {d:g} m road setback")
            return row
        return self._once(("street", d), make)

    def carve(self, inp, rule, base) -> Var:
        a = self.intersection(inp, self.land(rule), base + "_allowed",
                              f"keep only land allowed by the '{rule}' rule")
        a = self.difference(a, self.buildings_block(), base + "_no_buildings",
                            "remove buildings and their setback")
        a = self.difference(a, self.street_block(), base + "_no_street",
                            "remove the street and its setback")
        return self.difference(a, Src("existing_parks"), base + "_carved",
                               "remove land that is already park")

    # ----------------------------------------------------------- proposals
    def feature(self, fid: str, pr=None) -> Var:
        """A park, zone, proposal or parcel as a one-feature layer."""
        ws = self.ws
        if fid in ws.parks.index:
            return self.select("parks", [("park_id", "=", fid)], f"park_{fid}",
                               f"{ws.parks.loc[fid, 'name']} ({fid})")
        if fid in ws.proposals:
            return self.result(fid)
        if pr is not None and fid in pr.zone_inputs:
            run = pr.zone_inputs[fid][0]
            return self.select("zones", [("zone_key", "=", f"{fid}@{run}")], f"zone_{fid}",
                               f"candidate zone {fid} from the zone search (run {run})")
        if fid in ws.parcels.index:
            return self.select("parcels", [("parcel_id", "=", fid)], f"parcel_{fid}",
                               f"parcel {fid}")
        raise KeyError(f"no park, zone, proposal or parcel {fid!r} for the script")

    def result(self, pid: str) -> Var:
        if pid in self.results:
            return self.results[pid]
        pr = self.ws.proposals[pid]
        if pr.action == "search_settings":
            raise ValueError(f"{pid} changes search settings; it has no geometry")
        outer, self.rules = self.rules, (pr.rules or self.ws.rules())
        try:
            out = self._build(pr, pid)
        finally:
            self.rules = outer
        self.results[pid] = out
        return out

    def _build(self, pr, pid: str) -> Var:
        if pr.edit_steps:
            out = self._edit(pr)
        elif pr.revises:
            out = self._revision(pr)
        elif pr.action == "expand_park":
            out = self._expand(pr, pr.target, pr.params["distance_m"],
                               pr.params["land_rule"], pid.lower())
        elif pr.action == "new_park" and "zone_id" in pr.params:
            self._header(pr, f"the candidate zone {pr.params['zone_id']} as it is: its "
                             "outline was drawn by HCD's zone search (wizard step 7) "
                             "under the rules in force then, so the script takes it from "
                             "the search results")
            out = self.feature(pr.params["zone_id"], pr)
        elif pr.action == "new_park":
            out = self._parcel_park(pr)
        elif pr.action == "merge_zones":
            out = self._merge(pr)
        else:  # pragma: no cover
            raise ValueError(f"no script template for {pr.action}")
        return out

    def _header(self, pr, text):
        self.steps.append(Step("", "", {}, f"## {pr.proposal_id} · {pr.name}: {text}"))

    def _expand(self, pr, park_id, d, rule, base):
        self._header(pr, f"grow the park outward by up to {d:g} m onto '{rule}' land; "
                         "keep only land that touches it (never across a street)")
        park = self.feature(park_id)
        grown = self.buffer(park, d, f"{base}_grown", f"1. grow the park by {d:g} m")
        ring = self.difference(grown, park, f"{base}_ring", "   … the new ring around it")
        a = self.carve(ring, rule, base)
        return self._clean(a, park, base, f"{STRIP_M:g}")

    def _clean(self, a, park, base, strip):
        o = self.buffer(a, -STRIP_M, f"{base}_open_in", f"drop strips thinner than "
                        f"{2 * STRIP_M:g} m (open by {strip} m) …")
        o = self.buffer(o, STRIP_M, f"{base}_open_out")
        o = self.intersection(o, a, f"{base}_opened", "   … without growing anything")
        parts = self.explode(o, f"{base}_pieces")
        big = self.min_area(parts, MIN_PIECE_M2, f"{base}_big",
                            f"drop crumbs under {MIN_PIECE_M2:g} m²")
        if park is not None:
            big = self.touching(big, park, TOUCH_M, f"{base}_touching",
                                f"keep pieces within {TOUCH_M:g} m of the park")
        return self.dissolve(big, f"{base}_result")

    def _parcel_park(self, pr):
        ids, rule = pr.params["parcel_ids"], pr.params["land_rule"]
        base = pr.proposal_id.lower()
        self._header(pr, f"a new park on {len(ids)} parcel(s), '{rule}' land only")
        sel = self.select("parcels", [("parcel_id", "in", ids)], f"{base}_parcels",
                          "1. the chosen parcels")
        j = self.buffer(sel, SLIVER_M, f"{base}_closed", "   joined across survey slivers",
                        mitre=True)
        j = self.buffer(j, -SLIVER_M, f"{base}_joined", mitre=True)
        g = self.carve(j, rule, base)
        sm = float(self.rules["smooth_m"])
        if sm > 0:
            o = self.buffer(g, -sm, f"{base}_smooth_in", f"smooth: remove necks narrower "
                            f"than {2 * sm:g} m (open by {sm:g} m)")
            o = self.buffer(o, sm, f"{base}_smooth_out")
            g = self.intersection(o, g, f"{base}_smoothed")
        keep = self.rules.get("keep_parts_m2")
        if keep:
            p = self.explode(g, f"{base}_pieces")
            g = self.min_area(p, keep, f"{base}_kept",
                              "the parcels split into several pieces: keep those of at "
                              f"least {keep:.0f} m²")
        return self.dissolve(g, f"{base}_result")

    def _merge(self, pr):
        ids, gap, rule = pr.params["ids"], pr.params["gap_m"], pr.params["land_rule"]
        base = pr.proposal_id.lower()
        r = float(gap) / 2 + 0.01
        self._header(pr, f"join {', '.join(ids)} across gaps of up to {gap:g} m, using "
                         f"'{rule}' land only (never a street or a building)")
        pieces = [self.feature(i, pr) for i in ids]
        pair = self.merge(pieces, f"{base}_pieces", "1. the pieces to join")
        c = self.buffer(pair, r, f"{base}_close_out", f"2. close the gaps (grow by "
                        f"{r:.2f} m, then shrink back)")
        c = self.buffer(c, -r, f"{base}_closed")
        bridge = self.difference(c, pair, f"{base}_bridge", "3. the bridging land …")
        bridge = self.carve(bridge, rule, f"{base}_bridge")
        m = self.merge([pair, bridge], f"{base}_merged", "4. pieces + allowed bridge")
        parts = self.explode(m, f"{base}_parts")
        parts = self.min_area(parts, 1.0, f"{base}_parts_kept")
        return self.dissolve(parts, f"{base}_result")

    def _edit(self, pr):
        """A shape edit (0020): each step takes away and adds the land HCD worked out for
        it, so every change can be seen and checked on its own."""
        base, src = pr.proposal_id.lower(), pr.params["source"]
        words = "; ".join(w for w, _, _ in pr.edit_steps)
        g = self.result(src) if src in self.ws.proposals else self.feature(src, pr)
        self._header(pr, f"{src}: {words}")
        for k, (what, add, cut) in enumerate(pr.edit_steps, 1):
            text = f"{k}. {what}"
            for kind, land in (("cut", cut), ("add", add)):
                if land is None:
                    continue
                piece = self.select("edit_shapes", [("edit_key", "=",
                                                     f"{pr.proposal_id}-{k}-{kind}")],
                                    f"{base}_{k}_{kind}", text + (
                                        ": the land taken away" if kind == "cut" else
                                        ": the land added"))
                g = self.difference(g, piece, f"{base}_{k}_less") if kind == "cut" else \
                    self.merge([g, piece], f"{base}_{k}_more")
                text = f"{k}. …"
        if pr.action == "expand_park" and src in self.ws.parks.index:
            g = self.difference(g, self.feature(src), f"{base}_added",
                                "only the land added to the park")
        if "group" in pr.params:
            part = self.select("edit_shapes", [("edit_key", "=", f"{pr.proposal_id}-part")],
                               f"{base}_outline", f"this part ({pr.name.split(' · ')[-1]})")
            g = self.intersection(g, part, f"{base}_part")
        return self.dissolve(g, f"{base}_result")

    def _revision(self, pr):
        ws, base = self.ws, pr.proposal_id.lower()
        old = ws.proposals[pr.revises]
        park = None
        if pr.action == "expand_park":
            park = self.feature(pr.target)
        if "distance_m" in pr.params and pr.action == "expand_park":
            d, rule = pr.params["distance_m"], pr.params["land_rule"]
            self._header(pr, f"revision of {pr.revises}: re-grow by {d:g} m")
            g = self._expand_raw(pr, park, d, rule, base)
        else:
            g = self.result(pr.revises)
            self._header(pr, f"revision of {pr.revises} ({old.name})")
        if pr.params.get("remove_parcels"):
            ids = pr.params["remove_parcels"]
            cut = self.select("parcels", [("parcel_id", "in", ids)], f"{base}_drop",
                              f"parcels to take out: {', '.join(ids)}")
            g = self.difference(g, cut, f"{base}_minus_parcels")
        for k, sb in enumerate(pr.params.get("setback_from", []), 1):
            d = sb["distance_m"]
            if "street" in sb:
                front = self.select("parcels", [("street", "in", sb["streets"])],
                                    f"{base}_front_{k}", f"parcels addressed on {sb['street']}")
                fb = self.buffer(front, STREET_REACH_M, f"{base}_front_{k}_reach")
                srow = self.intersection(self.right_of_way(), fb, f"{base}_street_{k}",
                                         f"{sb['street']}: the right-of-way in front of them")
                band = self.buffer(srow, d, f"{base}_band_{k}",
                                   f"keep {d:g} m from {sb['street']}")
            else:
                band = self.buffer(self.feature(sb["feature"], pr), d, f"{base}_band_{k}",
                                   f"keep {d:g} m from {sb['feature']}")
            g = self.difference(g, band, f"{base}_set_back_{k}")
        if pr.params.get("shrink_m"):
            s = pr.params["shrink_m"]
            g = self.buffer(g, -s, f"{base}_shrunk", f"shrink inward by {s:g} m")
        return self._clean(g, park, base, f"{STRIP_M:g}")

    def _expand_raw(self, pr, park, d, rule, base):
        grown = self.buffer(park, d, f"{base}_grown", f"grow the park by {d:g} m")
        ring = self.difference(grown, park, f"{base}_ring")
        a = self.carve(ring, rule, base)
        return self._clean(a, park, base + "_grow", f"{STRIP_M:g}")


# ----------------------------------------------------------------- rendering
def _render_value(v) -> str:
    if isinstance(v, Var):
        return v.name
    if isinstance(v, Src):
        return f"layer({v.layer!r})"
    if isinstance(v, list):
        return "[" + ", ".join(_render_value(x) for x in v) + "]"
    if isinstance(v, float):
        return f"{v:g}"
    return repr(v)


def render(steps: list[Step], results: list[tuple[str, Var, str, float]], inputs_path: str,
           title: str) -> str:
    lines = [
        f'"""{title}',
        "",
        "Written by Healthy Community Designer (decision 0015). Every step is a standard",
        "QGIS Processing algorithm, so each one can be checked, changed and re-run.",
        "Run it in QGIS: Plugins ▸ Python Console ▸ Show Editor ▸ Open Script… ▸ Run.",
        "The inputs are the study layers around the proposal, saved by HCD in INPUTS.",
        '"""',
        "import processing  # QGIS's Processing framework (it ships with QGIS)",
        "from processing.core.Processing import Processing",
        "from qgis.core import QgsProject",
        "",
        "Processing.initialize()  # does nothing if QGIS has loaded Processing already",
        "",
        f"INPUTS = {inputs_path!r}",
        "",
        "",
        "def layer(name):",
        '    return f"{INPUTS}|layername={name}"',
        "",
        "",
        "def run(alg, **params):",
        '    """One Processing algorithm; the result is a temporary (memory) layer."""',
        '    params.setdefault("OUTPUT", "TEMPORARY_OUTPUT")',
        '    return processing.run(alg, params)["OUTPUT"]',
        "",
        "",
        "def buffer(inp, distance, mitre=False):",
        '    """native:buffer, merged into one shape, with round (or mitred) corners."""',
        f'    return run("native:buffer", INPUT=inp, DISTANCE=distance, SEGMENTS={SEGMENTS},',
        "               END_CAP_STYLE=0, JOIN_STYLE=1 if mitre else 0,",
        f"               MITER_LIMIT={MITER_LIMIT:g}, DISSOLVE=True)",
        "",
    ]
    for st in steps:
        if not st.alg:
            text = st.comment.removeprefix("## ")
            lines += ["", *textwrap.wrap(text, 92, initial_indent="# ",
                                         subsequent_indent="#   ")]
            continue
        if st.comment:
            lines += textwrap.wrap(st.comment, 92, initial_indent="# ",
                                   subsequent_indent="#     ")
        if st.alg == "native:buffer":
            p = st.params
            m = ", mitre=True" if p["JOIN_STYLE"] == 1 else ""
            lines.append(f"{st.var} = buffer({_render_value(p['INPUT'])}, "
                         f"{_render_value(p['DISTANCE'])}{m})")
            continue
        args = ", ".join(f"{k}={_render_value(v)}" for k, v in st.params.items())
        call = f'{st.var} = run("{st.alg}", {args})'
        if len(call) > 96:
            inner = ",\n    ".join(f"{k}={_render_value(v)}" for k, v in st.params.items())
            call = f'{st.var} = run(\n    "{st.alg}",\n    {inner})'
        lines.append(call)
    lines += ["", "", "# Show the results"]
    for pid, var, name, ha in results:
        lines += [f"{var.name}.setName({f'HCD script · {pid} · {name}'!r})",
                  f"QgsProject.instance().addMapLayer({var.name})",
                  f"_ha = sum(f.geometry().area() for f in {var.name}.getFeatures()) / 1e4",
                  f'print(f"{pid}: {{_ha:.3f}} ha (HCD drew {ha:.3f} ha)")']
    return "\n".join(lines) + "\n"


#: what each algorithm does, in plain words (for steps without their own comment)
ALG_WORDS = {
    "native:extractbyexpression": "select features",
    "native:buffer": "buffer",
    "native:difference": "cut away (difference)",
    "native:intersection": "keep the overlap (intersection)",
    "native:dissolve": "merge into one shape (dissolve)",
    "native:multiparttosingleparts": "split into separate pieces",
    "native:extractbylocation": "keep pieces that touch (select by location)",
    "native:mergevectorlayers": "combine layers",
}


def proposal_outline(ws, pid: str) -> dict:
    """The steps of a proposal's script in plain words, for people who do not read
    Python: {"headline": str, "steps": [{"n", "text", "alg"}]}."""
    b = Builder(ws)
    b.result(pid)
    headline, steps = "", []
    for st in b.steps:
        if not st.alg:
            text = st.comment.removeprefix("## ")
            if text.startswith(f"{pid} ·") or not headline:   # this proposal's own header
                headline = text.split(": ", 1)[-1]
            continue
        text = re.sub(r"^[\s….]*(\d+\.\s*)?", "", st.comment).rstrip(" …") or \
            ALG_WORDS.get(st.alg, st.alg)
        if st.alg == "native:buffer" and not st.comment:
            d = st.params.get("DISTANCE")
            text = (f"shrink back by {-d:g} m" if isinstance(d, (int, float)) and d < 0
                    else f"buffer by {d:g} m" if isinstance(d, (int, float)) else "buffer")
        elif st.alg == "native:extractbyexpression" and not text.lower().startswith(
                ("select", "keep", "drop", "land rule")):
            text = f"select {text}"
        text = text[0].upper() + text[1:]
        steps.append({"n": len(steps) + 1, "text": text, "alg": st.alg})
    return {"headline": headline, "steps": steps}


def proposal_script(ws, pids: list[str], inputs_path: str) -> str:
    b = Builder(ws)
    res = []
    for pid in pids:
        pr = ws.proposals[pid]
        res.append((pid, b.result(pid), pr.name, pr.area_ha))
    title = (f"HCD proposal {pids[0]} · {ws.proposals[pids[0]].name}" if len(pids) == 1
             else f"HCD design · {ws.area.label} · proposals {', '.join(pids)}")
    return render(b.steps, res, inputs_path, title)


# ----------------------------------------------------------------- inputs
def _sources(ws, pid: str, seen=None) -> list:
    """Geometries a proposal is built from (for the extent of the inputs)."""
    seen = seen if seen is not None else set()
    if pid in seen:
        return []
    seen.add(pid)
    pr = ws.proposals[pid]
    out = [pr.geometry] if pr.geometry is not None else []
    d = float(pr.params.get("distance_m") or 0)
    if pr.action == "expand_park" and pr.target in ws.parks.index:
        out.append(ws.parks.geometry.loc[pr.target].buffer(d))
    out += [g for _, g in pr.zone_inputs.values()]
    out += [g for _, add, cut in pr.edit_steps for g in (add, cut)]
    if pr.edit_steps and pr.params["source"] in ws.parks.index:
        out.append(ws.parks.geometry.loc[pr.params["source"]])
    for fid in pr.params.get("ids", []) + pr.params.get("parcel_ids", []):
        if fid in ws.proposals:
            out += _sources(ws, fid, seen)
        elif fid in ws.parks.index or fid in ws.parcels.index:
            out.append(ws.geom_of(fid))
    if pr.revises:
        out += _sources(ws, pr.revises, seen)
    for sb in pr.params.get("setback_from", []):
        if "feature" in sb:
            try:
                out.append(ws.geom_of(sb["feature"]))
            except KeyError:
                pass
    return [g for g in out if g is not None and not g.is_empty]


def _margin(ws, pids) -> float:
    m = 0.0
    for pid in pids:
        pr = ws.proposals[pid]
        m = max(m, float(pr.params.get("distance_m") or 0), float(pr.params.get("gap_m") or 0),
                *[sb["distance_m"] + STREET_REACH_M for sb in pr.params.get("setback_from", [])],
                0.0)
    sb = [ws.params.road_setback_m, ws.params.building_setback_m]
    for pid in pids:
        r = ws.proposals[pid].rules
        sb += [r.get("road_setback_m", 0), r.get("building_setback_m", 0)]
    return m + max(sb) + MARGIN_M


def _all_pids(ws, pids) -> list[str]:
    out, todo = [], list(pids)
    while todo:
        pid = todo.pop()
        if pid in out:
            continue
        out.append(pid)
        pr = ws.proposals[pid]
        todo += [i for i in pr.params.get("ids", []) if i in ws.proposals]
        if pr.revises:
            todo.append(pr.revises)
    return out


def export_inputs(ws, pids: list[str], path: str) -> str:
    """Write the layers the scripts for ``pids`` read, cut to a box around them."""
    allp = _all_pids(ws, pids)
    geoms = [g for pid in allp for g in _sources(ws, pid)]
    if not geoms:
        raise ValueError("these proposals have no land to script")
    box = shapely.box(*_union(geoms).bounds).buffer(_margin(ws, allp), join_style="mitre")
    work = box.intersection(ws.boundary)
    crs = ws.crs

    def near(gdf):
        if gdf is None or not len(gdf):
            return None
        return gdf.iloc[sorted(gdf.sindex.query(box, predicate="intersects"))]

    pc = near(ws.parcels)
    cols = {}
    for c, conv in (("parcel_id", str), ("address", str), ("street", str), ("zoning", str)):
        if pc is not None and c in pc:
            cols[c] = [None if pd.isna(v) else conv(v) for v in pc[c].tolist()]
    for c in ("is_acquirable", "owner_is_public"):
        if pc is not None and c in pc:
            cols[c] = pc[c].fillna(False).astype(bool).astype(int).to_numpy()
    layers = {"work_area": gpd.GeoDataFrame({"name": [ws.area.label]}, geometry=[work], crs=crs)}
    layers["parcels"] = gpd.GeoDataFrame(cols, geometry=pc.geometry.make_valid().to_numpy()
                                         if pc is not None else [], crs=crs)
    bld = near(ws.layers.get("buildings"))
    layers["buildings"] = gpd.GeoDataFrame(
        geometry=bld.geometry.make_valid().to_numpy() if bld is not None else [], crs=crs)
    base = ws._baseline()
    ep = near(base.to_crs(crs)) if base is not None else None
    layers["existing_parks"] = gpd.GeoDataFrame(
        geometry=ep.geometry.make_valid().to_numpy() if ep is not None else [], crs=crs)
    pk = near(ws.parks)
    layers["parks"] = gpd.GeoDataFrame(
        {"park_id": list(pk["park_id"]) if pk is not None else [],
         "name": list(pk["name"]) if pk is not None else []},
        geometry=pk.geometry.to_numpy() if pk is not None else [], crs=crs)
    zrows = {}
    for pid in allp:
        for zid, (run, g) in ws.proposals[pid].zone_inputs.items():
            zrows[f"{zid}@{run}"] = (zid, run, g)
    layers["zones"] = gpd.GeoDataFrame(
        {"zone_key": list(zrows), "zone_id": [v[0] for v in zrows.values()],
         "search_run": [v[1] for v in zrows.values()]},
        geometry=[v[2] for v in zrows.values()], crs=crs)
    erows = {}
    for pid in allp:
        pr = ws.proposals[pid]
        for k, (_, add, cut) in enumerate(pr.edit_steps, 1):
            erows |= {f"{pid}-{k}-{n}": g for n, g in (("add", add), ("cut", cut))
                      if g is not None}
        if "group" in pr.params:
            erows[f"{pid}-part"] = pr.geometry
    if erows:
        layers["edit_shapes"] = gpd.GeoDataFrame(
            {"edit_key": list(erows)}, geometry=list(erows.values()), crs=crs)
    if os.path.exists(path):
        os.remove(path)
    for name, gdf in layers.items():
        gdf = gdf[gdf.geometry.notna() & ~gdf.geometry.is_empty] if len(gdf) else gdf
        gdf.to_file(path, layer=name, driver="GPKG", engine="pyogrio",
                    promote_to_multi=True, geometry_type="MultiPolygon")
    return path


# ------------------------------------------------ headless run (tests, checks)
class _Layer:
    def __init__(self, gdf):
        self.gdf = gdf
        self.name = ""

    def setName(self, n):
        self.name = n

    def getFeatures(self):
        return [_Feature(g) for g in self.gdf.geometry]


class _Feature:
    def __init__(self, g):
        self._g = g

    def geometry(self):
        return self

    def area(self):
        return self._g.area


_EXPR = re.compile(r'"?(\w+)"? (=|IN) (.+)')


def _filter(gdf, expression: str):
    m = gdf.index == gdf.index
    for part in expression.split(" AND "):
        part = part.strip()
        if part.startswith("area($geometry)"):
            _, op, v = part.split()
            assert op == ">="
            m &= gdf.geometry.area.to_numpy() >= float(v)
            continue
        f, op, v = _EXPR.match(part).groups()
        if op == "IN":
            vals = [x.strip().strip("'").replace("''", "'")
                    for x in re.findall(r"'(?:[^']|'')*'", v)]
            m &= gdf[f].astype(str).isin(vals).to_numpy()
        elif v.startswith("'"):
            m &= (gdf[f].astype(str) == v[1:-1].replace("''", "'")).to_numpy()
        else:
            m &= (gdf[f].fillna(0).astype(float) == float(v)).to_numpy()
    return gdf[m]


def _one(geom, crs):
    geoms = [] if geom is None or geom.is_empty else [geom]
    return gpd.GeoDataFrame(geometry=geoms, crs=crs)


def _polys(g):
    return _union(_parts(g)) if g is not None and not g.is_empty else None


class _Processing:
    """Just enough of QGIS's ``processing`` to run HCD's scripts with GeoPandas."""

    def __init__(self, crs):
        self.crs = crs
        self.calls: list[str] = []

    def _layer(self, v):
        if isinstance(v, _Layer):
            return v.gdf
        path, _, name = str(v).partition("|layername=")
        return gpd.read_file(path, layer=name).to_crs(self.crs)

    def run(self, alg, p):
        self.calls.append(alg)
        crs = self.crs
        if alg == "native:extractbyexpression":
            out = _filter(self._layer(p["INPUT"]), p["EXPRESSION"])
        elif alg == "native:buffer":
            g = self._layer(p["INPUT"]).geometry
            j = "mitre" if p.get("JOIN_STYLE") == 1 else "round"
            # shapely directly: GeoSeries.buffer's keywords differ between geopandas 1.1
            # (bundled with QGIS 3.44) and 1.2, and quad_segs clashed there (0016)
            b = shapely.buffer(np.asarray(g.values), p["DISTANCE"],
                               quad_segs=p.get("SEGMENTS", 5), join_style=j,
                               mitre_limit=p.get("MITER_LIMIT", 2.0))
            out = _one(_polys(_union(b)), crs)
        elif alg == "native:difference":
            a, b = self._layer(p["INPUT"]), _union(self._layer(p["OVERLAY"]).geometry)
            out = gpd.GeoDataFrame(geometry=[_polys(x.difference(b)) for x in a.geometry],
                                   crs=crs)
        elif alg == "native:intersection":
            a, b = self._layer(p["INPUT"]), self._layer(p["OVERLAY"])
            out = gpd.GeoDataFrame(geometry=[_polys(x.intersection(y)) for x in a.geometry
                                             for y in b.geometry], crs=crs)
        elif alg == "native:dissolve":
            out = _one(_polys(_union(self._layer(p["INPUT"]).geometry)), crs)
        elif alg == "native:multiparttosingleparts":
            out = gpd.GeoDataFrame(geometry=[x for g in self._layer(p["INPUT"]).geometry
                                             for x in _parts(g)], crs=crs)
        elif alg == "native:extractbylocation":
            assert p["PREDICATE"] == [0]
            a, b = self._layer(p["INPUT"]), _union(self._layer(p["INTERSECT"]).geometry)
            out = a[a.geometry.intersects(b)]
        elif alg == "native:mergevectorlayers":
            out = gpd.GeoDataFrame(pd.concat([self._layer(x)[["geometry"]]
                                              for x in p["LAYERS"]]), crs=crs)
        else:  # pragma: no cover
            raise ValueError(f"no stand-in for {alg}")
        if len(out):
            out = out[out.geometry.notna() & ~out.geometry.is_empty]
        return {"OUTPUT": _Layer(out.reset_index(drop=True))}


def run_headless(text: str, crs) -> tuple[dict, list[str]]:
    """Execute a script written by ``render`` without QGIS; → {layer name: geometry}."""
    proc = _Processing(crs)
    added: list[_Layer] = []

    class _Project:
        @staticmethod
        def instance():
            return _Project

        @staticmethod
        def addMapLayer(lyr):
            added.append(lyr)

    proc_mod = type("P", (), {"run": staticmethod(proc.run)})
    init = type("I", (), {"initialize": staticmethod(lambda: None)})
    fake = {"processing": proc_mod,
            "processing.core.Processing": type("PC", (), {"Processing": init}),
            "qgis.core": type("C", (), {"QgsProject": _Project})}
    real_import = builtins.__import__

    def imp(name, globals=None, locals=None, fromlist=(), level=0):
        if name in fake:
            return fake[name]
        return real_import(name, globals, locals, fromlist, level)

    g = {"__builtins__": {**vars(builtins), "__import__": imp, "print": lambda *a, **k: None},
         "__name__": "__hcd_script__"}
    exec(compile(text, "<hcd script>", "exec"), g)  # noqa: S102 — our own template output
    return {lyr.name: _union(lyr.gdf.geometry) for lyr in added}, proc.calls


def check_proposal_script(ws, pid: str, workdir: str) -> dict:
    """Write the inputs, run the script headlessly, compare with the engine."""
    import time

    pr = ws.proposals[pid]
    os.makedirs(workdir, exist_ok=True)
    # a new file each time: QGIS keeps GeoPackages it has read open (and their -wal files),
    # so rewriting the inputs of a script that was run before can fail
    stamp = time.strftime("%Y%m%d_%H%M%S") + f"_{int(time.time() * 1000) % 1000:03d}"
    inputs = os.path.join(workdir, f"script_{pid}_{stamp}_inputs.gpkg")
    export_inputs(ws, [pid], inputs)
    text = proposal_script(ws, [pid], inputs)
    out, calls = run_headless(text, ws.crs)
    got = next(iter(out.values())) if out else None
    want = pr.geometry
    ga = 0.0 if got is None or got.is_empty else got.area
    wa = 0.0 if want is None else want.area
    diff = (got.symmetric_difference(want).area if got is not None and want is not None
            else max(ga, wa))
    return {"proposal_id": pid, "script_ha": round(ga / 1e4, 4), "hcd_ha": round(wa / 1e4, 4),
            "difference_m2": round(diff, 1), "n_steps": len(calls),
            "matches": diff <= max(2.0, 0.005 * wa), "inputs": inputs, "script": text,
            "outline": proposal_outline(ws, pid)}
