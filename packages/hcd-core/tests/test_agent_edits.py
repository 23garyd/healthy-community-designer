"""Decision 0015: proposals as QGIS scripts, revising a proposal, and search-settings
proposals. Offline; the scripts run through the headless stand-in for processing.run."""
from __future__ import annotations

import json

import pytest
from conftest import SA, local_gdf, sq
from test_agent import ScriptedClient, _text, _use, layers  # noqa: F401 — fixture

from hcd_core.agent import DesignAgent, DesignWorkspace, ToolRunner
from hcd_core.agent.script import check_proposal_script, export_inputs, proposal_script
from hcd_core.engine.zoning import ZoneParams, delineate_zones, suitability_from_polygons

CRS = SA.analysis_crs


def _search_for(lyr):
    suit_src = local_gdf([dict(score=0.9, geometry=sq(-300, -300, 600))])

    def search(p):
        suit = suitability_from_polygons(suit_src, p.threshold, CRS)
        return delineate_zones(suit, lyr["parcels"], lyr["buildings"], lyr["parks"],
                               CRS, p, study_area=SA.polygon).zones
    return search


@pytest.fixture
def ws(layers):  # noqa: F811
    p = ZoneParams(threshold=0.5, min_zone_ha=0.2, smooth_m=0, absorb_gap_m=0)
    search = _search_for(layers)
    return DesignWorkspace(layers, SA, zones=search(p), params=p, search=search)


@pytest.fixture
def ws_smooth(layers):  # noqa: F811 — the dock's smoothing on
    p = ZoneParams(threshold=0.5, min_zone_ha=0.2, smooth_m=4.0, absorb_gap_m=0)
    search = _search_for(layers)
    return DesignWorkspace(layers, SA, zones=search(p), params=p, search=search)


def _test_park(ws):
    return ws.parks.index[ws.parks["name"] == "Test Park"][0]


# ------------------------------------------------------------------ scripts
def _assert_matches(ws, pid, tmp_path):
    r = check_proposal_script(ws, pid, str(tmp_path))
    assert r["matches"], (r["script_ha"], r["hcd_ha"], r["difference_m2"])
    return r


def test_expand_script_reproduces_the_engine(ws, tmp_path):
    pr = ws.expand_park(_test_park(ws), 20)
    r = _assert_matches(ws, pr.proposal_id, tmp_path)
    s = r["script"]
    for alg in ("native:buffer", "native:difference", "native:intersection",
                "native:extractbylocation"):
        assert alg in s
    assert "import processing" in s and "Processing.initialize()" in s and "QgsProject.instance().addMapLayer" in s
    assert "park_id = 'P02'" in s or "park_id = 'P01'" in s
    assert "road setback" in s and "acquirable" in s
    compile(s, "x", "exec")


def test_any_parcel_and_parcel_park_scripts_match(ws_smooth, tmp_path):
    ws = ws_smooth
    a = ws.expand_park(_test_park(ws), 50, land_rule="any_parcel")
    b = ws.new_park_from_parcels(["z1", "z2"])
    for pid in (a.proposal_id, b.proposal_id):
        _assert_matches(ws, pid, tmp_path)


def test_zone_and_merge_scripts_match(ws, tmp_path):
    zid = ws.zones.index[ws.zones["valid"].astype(bool)][0]
    z = ws.new_park_from_zone(zid)
    _assert_matches(ws, z.proposal_id, tmp_path)
    a = ws.new_park_from_parcels(["z1"]).proposal_id
    b = ws.new_park_from_parcels(["z2"]).proposal_id
    m = ws.merge_zones([a, b], gap_m=10)
    r = _assert_matches(ws, m.proposal_id, tmp_path)
    assert "## A" in r["script"] or "# A" in r["script"]      # sources are inlined


def test_design_script_runs_many_proposals_and_shares_inputs(ws, tmp_path):
    a = ws.expand_park(_test_park(ws), 20).proposal_id
    b = ws.new_park_from_parcels(["z1", "z2"]).proposal_id
    ws.apply([a, b])
    path = export_inputs(ws, [a, b], str(tmp_path / "in.gpkg"))
    s = proposal_script(ws, [a, b], path)
    assert s.count('"native:buffer", INPUT=layer(\'buildings\')') <= 1   # built once
    from hcd_core.agent.script import run_headless

    out, _ = run_headless(s, ws.crs)
    assert len(out) == 2


def test_save_design_writes_a_runnable_qgis_script(ws, tmp_path):
    agent = DesignAgent(ws, client=ScriptedClient([]))
    a = ws.new_park_from_parcels(["z1", "z2"]).proposal_id
    agent.confirm([a])
    path = agent.save_design(str(tmp_path / "d.gpkg"))
    qs = tmp_path / "d_qgis.py"
    assert qs.exists() and (tmp_path / "d_inputs.gpkg").exists()
    # the path is written as a Python literal (backslashes escaped on Windows)
    assert f"INPUTS = {str(tmp_path / 'd_inputs.gpkg')!r}" in qs.read_text(encoding="utf-8")
    assert path.endswith("d.gpkg")


# ---------------------------------------------------------------- revisions
def test_revise_shrinks_and_replaces(ws, tmp_path):
    a = ws.new_park_from_parcels(["z1", "z2"])
    r = ws.revise(a.proposal_id, shrink_m=3)
    assert r.valid, r.issues
    assert r.area_ha < a.area_ha
    assert r.revises == a.proposal_id and a.status == "superseded"
    assert r.action == "new_park" and "(revised)" in r.name
    _assert_matches(ws, r.proposal_id, tmp_path)


def test_revise_applied_proposal_supersedes_on_apply(ws):
    a = ws.new_park_from_parcels(["z1", "z2"])
    ws.apply([a.proposal_id])
    r = ws.revise(a.proposal_id, remove_parcels=["z2"])
    assert a.status == "applied"                      # still on the map until applied
    ws.apply([r.proposal_id])
    assert a.status == "superseded" and r.status == "applied"
    assert len(ws.design_layer()) == 1
    assert {p["parcel_id"] for p in r.parcels} == {"z1"}


def test_revise_street_setback(ws, tmp_path):
    a = ws.new_park_from_parcels(["z1", "z2"])
    r = ws.revise(a.proposal_id, setback_from=[{"feature": "Oak Street", "distance_m": 8}])
    assert r.params["setback_from"][0]["street"] == "Oak St"
    assert r.area_ha < a.area_ha - 0.01
    _assert_matches(ws, r.proposal_id, tmp_path)
    with pytest.raises(KeyError, match="street"):
        ws.revise(r.proposal_id, setback_from=[{"feature": "Nowhere Blvd", "distance_m": 5}])


def test_revise_expansion_distance_and_feature_setback(ws, tmp_path):
    pid = _test_park(ws)
    a = ws.expand_park(pid, 20)
    r = ws.revise(a.proposal_id, distance_m=10)
    assert r.valid and r.area_ha < a.area_ha and r.params["distance_m"] == 10
    _assert_matches(ws, r.proposal_id, tmp_path)
    r2 = ws.revise(r.proposal_id, setback_from=[{"feature": "h1", "distance_m": 6}])
    _assert_matches(ws, r2.proposal_id, tmp_path)
    with pytest.raises(ValueError):
        ws.revise(r2.proposal_id)                      # nothing to change


def test_revise_tool_and_errors(ws):
    tr = ToolRunner(ws)
    tr.run("propose_new_park", {"parcel_ids": ["z1", "z2"]})
    out, err = tr.run("revise_proposal", {"proposal_id": "A1", "shrink_m": 2,
                                          "rationale": "smaller"})
    d = json.loads(out)
    assert not err and d["revises"] == "A1" and d["proposal_id"] == "A2"
    out, err = tr.run("revise_proposal", {"proposal_id": "A9", "shrink_m": 2})
    assert err


# --------------------------------------------------------- search settings
def test_settings_proposal_is_a_dry_run(ws):
    before = ws.zone_summary()
    pr = ws.propose_settings({"road_setback_m": 8})
    assert pr.status == "pending" and pr.geometry is None and pr.valid
    assert pr.preview["before"] == before
    assert pr.preview["after"]["valid_zone_ha"] < before["valid_zone_ha"]
    assert ws.params.road_setback_m == 3.0             # nothing changed yet
    with pytest.raises(ValueError):
        ws.apply([pr.proposal_id])                     # not through apply()
    with pytest.raises(ValueError):
        ws.propose_settings({"road_setback_m": 3})      # already the setting
    with pytest.raises(ValueError):
        ws.propose_settings({"smooth_m": 1})            # not changeable here


def test_apply_settings_reruns_search_and_rechecks_pending(ws):
    a = ws.new_park_from_parcels(["z1", "z2"])
    assert a.valid
    s = ws.propose_settings({"min_zone_ha": 1.0})
    out = ws.apply_settings(s.proposal_id)
    assert ws.params.min_zone_ha == 1.0 and ws.search_run == 2
    assert s.status == "applied" and out["zones"]["n_valid_zones"] == 0
    assert not a.valid and a.proposal_id in out["rechecked_changed"]


def test_confirm_applies_settings_and_tells_the_model(ws):
    c = ScriptedClient([
        [_use("t1", "preview_search_settings", {"changes": {"road_setback_m": 5},
                                                "rationale": "test"})],
        [_text("A1 previews a 5 m setback.")],
        [_text("ok")],
    ])
    agent = DesignAgent(ws, client=c)
    r = agent.send("try a 5 m road setback")
    assert r.new_proposals == ["A1"] and ws.proposals["A1"].preview["after"]
    agent.confirm(["A1"])
    assert ws.params.road_setback_m == 5.0
    agent.send("thanks")
    note = c.requests[2]["messages"][-1]["content"][0]["text"]
    assert "search settings" in note and "list_candidate_zones" in note


def test_tools_run_through_the_executor(ws):
    """In QGIS every tool runs on the GUI thread; only the request runs on the worker."""
    seen = []

    def executor(fn):
        seen.append(fn)
        return fn()

    c = ScriptedClient([[_use("t1", "describe_study_area", {}),
                         _use("t2", "greenspace_status", {})], [_text("ok")]])
    agent = DesignAgent(ws, client=c, tool_executor=executor)
    r = agent.send("hi")
    assert len(seen) == 2 and [t["ok"] for t in r.tool_calls] == [True, True]


def test_setback_from_a_zone_scripts_and_inputs_are_fresh(ws, tmp_path):
    zs = list(ws.zones.index)
    a = ws.new_park_from_parcels(["z1", "z2"])
    other = next((z for z in zs if ws.zones.geometry.loc[z].distance(a.geometry) < 30), zs[0])
    r = ws.revise(a.proposal_id, setback_from=[{"feature": other, "distance_m": 3}])
    r1 = _assert_matches(ws, r.proposal_id, tmp_path)
    r2 = _assert_matches(ws, r.proposal_id, tmp_path)       # again: a new inputs file
    assert r1["inputs"] != r2["inputs"]


# ------------------------------------------------------- undo and reject (0016)
def test_rejecting_a_revision_brings_the_original_back(ws):
    a = ws.expand_park(_test_park(ws), 20)
    r = ws.revise(a.proposal_id, distance_m=10)
    assert r.valid and a.status == "superseded"
    ws.withdraw(r.proposal_id)
    assert a.status == "pending" and a.superseded_by is None


def test_undo_an_applied_revision_restores_the_applied_original(ws):
    a = ws.expand_park(_test_park(ws), 20)
    ws.apply([a.proposal_id])
    r = ws.revise(a.proposal_id, distance_m=10)
    assert a.status == "applied"                 # an applied original stays until replaced
    ws.apply([r.proposal_id])
    assert a.status == "superseded"
    back = ws.unapply(r.proposal_id)
    assert back == [a.proposal_id] and a.status == "applied" and r.status == "pending"


def test_undo_of_a_revision_of_a_pending_original_keeps_it_aside(ws):
    a = ws.expand_park(_test_park(ws), 20)
    r = ws.revise(a.proposal_id, distance_m=10)
    ws.apply([r.proposal_id])
    assert ws.unapply(r.proposal_id) == []
    assert r.status == "pending" and a.status == "superseded"
    ws.withdraw(r.proposal_id)                   # now rejecting it brings A back
    assert a.status == "pending"


def test_agent_tells_claude_about_undo_and_restore(ws):
    a = ws.expand_park(_test_park(ws), 20)
    agent = DesignAgent(ws, client=ScriptedClient([[_text("ok")]]))
    agent.confirm([a.proposal_id])
    assert agent.undo([a.proposal_id]) == [a.proposal_id]
    assert any("undid A1" in n for n in agent._notes)
    r = ws.revise(a.proposal_id, distance_m=10)
    agent.confirm([], [r.proposal_id])
    assert any("pending again" in n and "A1" in n for n in agent._notes)


def test_any_parcel_is_not_offered_to_the_assistant(ws):
    from hcd_core.agent.tools import TOOLS

    t = ToolRunner(ws)
    out, err = t.run("propose_park_expansion", {"park_id": _test_park(ws), "distance_m": 20,
                                                "land_rule": "any_parcel"})
    assert err and "not available" in out
    schema = next(x for x in TOOLS if x["name"] == "propose_park_expansion")
    assert "any_parcel" not in schema["input_schema"]["properties"]["land_rule"]["enum"]


def test_outline_lists_the_steps_in_words(ws, tmp_path):
    a = ws.expand_park(_test_park(ws), 20)
    r = check_proposal_script(ws, a.proposal_id, str(tmp_path))
    o = r["outline"]
    assert "grow the park" in o["headline"]
    assert o["steps"][0]["text"].startswith("Select") and len(o["steps"]) == r["n_steps"]


def test_outline_headline_is_the_revision_not_its_original(ws, tmp_path):
    a = ws.expand_park(_test_park(ws), 20)
    r = ws.revise(a.proposal_id, distance_m=10)
    o = check_proposal_script(ws, r.proposal_id, str(tmp_path))["outline"]
    assert o["headline"].startswith("revision of A1"), o["headline"]
