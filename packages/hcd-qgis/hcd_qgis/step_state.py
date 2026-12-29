"""What is on the user's screen, as plain data, for a question on a wizard step
(decision 0019). ``read_state(dock)`` runs on the GUI thread at the moment of asking.

Only what helps answer the question is sent. Parcel **owners' names are left out**
(whether a parcel is public is enough here).
"""
from __future__ import annotations

import traceback

from hcd_core.agent.ask import trim_zones

from .qgis_io import py, sibling_quality, sibling_zoning_codes
from .settings import DEFAULTS

#: DockSettings fields → what they are called on the page
NAMES = {
    "threshold": "suitability threshold",
    "acquirable_only": "acquirable parcels only",
    "public_only": "publicly owned land only",
    "exclude_existing_parks": "exclude existing parks",
    "min_zone_ha": "minimum zone size (ha)",
    "min_width_m": "minimum width (m)",
    "building_setback_m": "building setback (m)",
    "road_setback_m": "road setback (m)",
    "smooth_m": "edge smoothing (m)",
    "min_compactness": "minimum compactness",
}
TARGETS = {"all": "every valid zone", "add_ha": "add {:g} ha of park",
           "add_pct": "increase park area by {:g}%"}
MAX_PARCELS = 12


def _round(v, nd=2):
    return round(v, nd) if isinstance(v, float) else v


def _settings(dock) -> dict:
    st = dock.settings()
    now = {label: getattr(st, k) for k, label in NAMES.items()}
    changed = {label: {"now": getattr(st, k), "default": getattr(DEFAULTS, k)}
               for k, label in NAMES.items() if getattr(st, k) != getattr(DEFAULTS, k)}
    items = dock._district_items()
    return {**now, "suitability layer": st.suitability_layer,
            "target": TARGETS[st.target_mode].format(st.target_value),
            "zoning districts ticked": f"{len(items) if st.districts is None else len(st.districts)}"
                                       f" of {len(items)}",
            "changed from default": changed or "nothing"}


def _area(dock) -> dict:
    ctx = dock.ctx
    if ctx is None:
        return {}
    sa = ctx.known_study_area
    p = ctx.layers["parcels"]

    def n(col):
        return int(p[col].fillna(False).astype(bool).sum()) if col in p else None

    out = {"name": getattr(sa, "label", None),
           "kind": "community" if ctx.is_community else "whole city",
           "km2": _round(getattr(sa, "area_km2", None)),
           "parcels": len(p), "acquirable parcels": n("is_acquirable")}
    if {"is_acquirable", "owner_is_public"} <= set(p.columns):
        out["acquirable and public parcels"] = int(
            (p["is_acquirable"].fillna(False).astype(bool)
             & p["owner_is_public"].fillna(False).astype(bool)).sum())
    out["existing park area (ha)"] = _round(dock._baseline_park_ha())
    return out


def _tracts(dock) -> dict:
    t = dock.ctx.tracts() if dock.ctx is not None else None
    if t is None:
        return {}
    on = set(dock._checked_tracts())
    community = dock.comm_rb.isChecked()
    return {"chosen": "a community" if community else "whole city",
            "community name": dock.comm_name.text() if community else None,
            "ready-made preset": {"name": dock.preset_combo.itemText(0),
                                  "about": dock.preset_note.toolTip()},
            "own boundary layer in use": dock._custom_area is not None,
            "tracts ticked": [r["name"] for _, r in t.iterrows() if r["tract"] in on]
            if community else [],
            "all tracts": [{"tract": r["name"], "residents": int(r["population"]),
                            "km2": _round(float(r["area_km2"]))} for _, r in t.iterrows()]}


def _quality(dock) -> list[dict]:
    return [{k: r.get(k) for k in ("layer", "source", "position", "check")}
            for r in sibling_quality(dock.package or "")]


def _suitability(dock) -> dict:
    from qgis.core import Qgis

    lyr = dock._suit_layer()
    if lyr is None or dock.ctx is None:
        return {"layer": None}
    out = {"layer": lyr.name(), "is the placeholder": "placeholder" in lyr.name().lower(),
           "threshold": dock.thr_slider.value() / 100}
    if lyr.type() == Qgis.LayerType.Raster:
        key = (lyr.source(), dock.ctx.study_area_key)
        cached = getattr(dock, "_score_shares", None)
        if cached is None or cached[0] != key:
            import geopandas as gpd
            from hcd_core.engine.zoning.suitability import (
                read_suitability_raster,
                score_shares,
            )

            area = gpd.GeoSeries([dock.ctx.study_area_wgs84], crs="EPSG:4326").to_crs(
                dock.ctx.crs).iloc[0]
            cached = dock._score_shares = (
                key, score_shares(read_suitability_raster(lyr.source()), dock.ctx.crs, area))
        out["percent of the study area scoring at or above each threshold"] = cached[1]
    return out


def _districts(dock) -> list[dict]:
    if dock.ctx is None:
        return []
    from qgis.PyQt.QtCore import Qt

    codes = sibling_zoning_codes(dock.package or "").get("codes", {})
    p = dock.ctx.layers["parcels"]
    acq = p["is_acquirable"].fillna(False).astype(bool) if "is_acquirable" in p else None
    out = []
    for it in dock._district_items():
        d = it.data(Qt.ItemDataRole.UserRole)
        m = p["zoning"] == d
        c = codes.get(d, {})
        out.append({"code": d, "name": c.get("name"), "class": c.get("class"),
                    "about": c.get("summary"),
                    "ticked": it.checkState() == Qt.CheckState.Checked,
                    "parcels here": int(m.sum()),
                    "acquirable here": int((m & acq).sum()) if acq is not None else None})
    return out


def _zone(row, info: dict) -> dict:
    ids = [x for x in str(row.get("parcel_ids") or "").split(";") if x and x != "None"]
    first = next((info[i]["address"] for i in ids if info.get(i, {}).get("address")), None)
    st = py(row.get("status"))
    out = {"id": py(row.get("zone_id")), "status": {"alternate": "backup"}.get(st, st),
           "rank": py(row.get("rank")), "area_ha": _round(py(row.get("area_ha")), 3),
           "score": _round(py(row.get("score"))), "zoning": py(row.get("zoning")),
           "at": first, "parcels": py(row.get("n_parcels")),
           "public_parcels": py(row.get("n_public")),
           "m_to_nearest_park": _round(py(row.get("dist_to_park_m")), 0),
           "compactness": _round(py(row.get("compactness"))),
           "failed": py(row.get("issues")) or None}
    return {k: v for k, v in out.items() if v is not None}


def _results(dock) -> dict:
    shown = getattr(dock, "_shown", None)
    lyr = dock._live(dock.zones_layer)
    if shown is None or lyr is None:
        return {}
    z, s, impact = shown
    info = getattr(dock, "_parcel_info", {}) or {}
    rows = [_zone(r, info) for _, r in z.drop(columns="geometry").iterrows()]
    listed, note = trim_zones(rows)
    out = {"results": {
        "zones proposed": s["n_proposed"], "backups": s["n_alternate"],
        "rejected": s["n_rejected"], "proposed area (ha)": s["proposed_ha"],
        "existing park area (ha)": s["baseline_park_ha"],
        "added to park area (%)": s.get("pct_increase"), "target (ha)": s.get("target_ha"),
        "target met": s.get("target_met"), "why zones were rejected": s["rejection_reasons"],
        "rejected zones are shown on the map": dock.show_rej.isChecked()}, "zones": listed}
    if dock._edited:
        out["reshaped on step 9 since the search"] = {
            z: [{"id": p.proposal_id, "area_ha": round(p.area_ha, 3), "concerns": p.concerns}
                for p in ps] for z, ps in dock._edited.items()}
    if note:
        out["zones note"] = note
    if impact:
        out["results"]["average park area within 400 m of a resident (ha)"] = {
            "before": _round(impact.get("park_ha_within_400m_before")),
            "after": _round(impact.get("park_ha_within_400m_after"))}
        out["results"]["residents with more park within 400 m"] = \
            f"{impact.get('residents_gaining_park_area')} of {impact.get('pop_in_study_area')}"
    sel = lyr.selectedFeatures()
    if len(sel) == 1:
        zid = py(sel[0]["zone_id"])
        row = next((r for _, r in z.iterrows() if r.get("zone_id") == zid), None)
        if row is not None:
            one = _zone(row, info)
            ids = [x for x in str(row.get("parcel_ids") or "").split(";") if x]
            one["parcel list"] = [
                {k: v for k, v in (("address", info[i].get("address")),
                                   ("use", info[i].get("use")),
                                   ("public", info[i].get("public"))) if v is not None}
                for i in ids[:MAX_PARCELS] if i in info]
            out["selected_zone"] = one
    return out


#: what each step needs on top of the study area and the settings
EXTRA = {
    "area": lambda d: {"study area choice": _tracts(d)},
    "data": lambda d: {"data layers": _quality(d)},
    "suit": lambda d: {"suitability": _suitability(d)},
    "land": lambda d: {"zoning districts": _districts(d)},
    "review": _results,
}


def read_state(dock, key: str | None = None) -> dict:
    w = dock.wizard
    i = w.index if key is None else w.index_of(key)
    page = w.pages[i]
    ok = page.check()
    out = {"step": f"{i + 1} of {len(w.pages)}: {page.title}"}
    if ok is not True:
        out["Next is blocked because"] = str(ok)
    if dock.ctx is None:
        c = dock._selected_city()
        out["city selected"] = f"{c.name}, {c.state} (not loaded yet)" if c else None
        return out
    parts = [("study area", lambda: _area(dock)), ("settings", lambda: _settings(dock))]
    for name, fn in parts:
        out[name] = _safe(dock, fn)
    extra = _safe(dock, lambda: EXTRA.get(page.key, lambda d: {})(dock))
    if isinstance(extra, dict):
        out.update(extra)
    return out


def _safe(dock, fn):
    """One unreadable part must not stop the question: it is reported as missing, and the
    prompt tells Claude to say what it does not know."""
    try:
        return fn()
    except Exception:  # noqa: BLE001
        from .dock import log

        log("reading the page for a question: " + traceback.format_exc())
        return "could not be read"
