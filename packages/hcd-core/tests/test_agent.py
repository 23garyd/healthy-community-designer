"""AI design assistant (decision 0014) — offline: synthetic geometry and a scripted
stand-in for the Claude API. No test here makes a network request."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from conftest import SA, local_gdf, sq

from hcd_core.agent import TOOLS, DesignAgent, DesignWorkspace, ToolRunner
from hcd_core.engine.zoning import ZoneParams, delineate_zones, suitability_from_polygons

CRS = SA.analysis_crs


def _parcel(pid, geom, acq=True, public=False, vacant=True, address=None, built=False):
    return dict(parcel_id=pid, geometry=geom, is_acquirable=acq, owner_is_public=public,
                is_vacant=vacant, is_built=built, zoning="R2", address=address or f"{pid} Elm St")


@pytest.fixture
def layers():
    """Block A (y 0–60): Test Park, a vacant public lot, a house.
    Street 12 m. Block B (y 72–132): two vacant lots. Block C: a park filling its block."""
    parcels = local_gdf([
        _parcel("park", sq(0, 0, 40, 60), acq=False, public=True, vacant=False,
                address="1 Park Pl"),
        _parcel("v1", sq(40.5, 0, 29.5, 60), public=True, address="10 Elm St"),
        _parcel("h1", sq(70.5, 0, 29.5, 60), acq=False, vacant=False, built=True,
                address="20 Elm St"),
        _parcel("z1", sq(0, 72, 50, 60), address="5 Oak St"),
        _parcel("z2", sq(50.5, 72, 49.5, 60), address="7 Oak St"),
        _parcel("ring", sq(112, 0, 60, 60), acq=False, public=True, vacant=False,
                address="2 Ring Rd"),
    ])
    buildings = local_gdf([dict(geometry=sq(78, 15, 14, 14))])
    parks = local_gdf([
        dict(name="Test Park", kind="park", is_baseline=True, in_study_area=True,
             geometry=sq(0, 0, 40, 60)),
        dict(name=None, official_name="RING PARK", kind="park", is_baseline=True,
             in_study_area=True, geometry=sq(112, 0, 60, 60)),
    ])
    return {"parcels": parcels, "buildings": buildings, "parks": parks}


@pytest.fixture
def ws(layers):
    p = ZoneParams(threshold=0.5, min_zone_ha=0.2, smooth_m=0, absorb_gap_m=0)
    suit = suitability_from_polygons(local_gdf([dict(score=0.9, geometry=sq(-300, -300, 600))]),
                                     0.5, CRS)
    z = delineate_zones(suit, layers["parcels"], layers["buildings"], layers["parks"], CRS, p,
                        study_area=SA.polygon).zones
    return DesignWorkspace(layers, SA, zones=z, params=p)


# ------------------------------------------------------------------ workspace
def test_park_units_named_and_sized(ws):
    assert list(ws.parks["name"]) == ["Ring Park", "Test Park"]
    assert ws.baseline_ha() == pytest.approx(0.6, abs=0.01)


def test_expansion_takes_only_acquirable_land_touching_the_park(ws):
    pid = ws.parks.index[ws.parks["name"] == "Test Park"][0]
    pr = ws.expand_park(pid, 20)
    assert pr.valid and pr.status == "pending"
    ids = {p["parcel_id"] for p in pr.parcels}
    assert ids == {"v1"}                                   # never the house lot, never z1
    # ≈ 20 m deep strip, minus the 3 m road setback top and bottom
    assert 0.08 < pr.area_ha < 0.115
    assert pr.geometry.distance(ws.parks.geometry.loc[pid]) < 2.5


def test_any_parcel_reaches_the_yard_but_not_the_house(ws, layers):
    pid = ws.parks.index[ws.parks["name"] == "Test Park"][0]
    pr = ws.expand_park(pid, 50, land_rule="any_parcel")
    assert "h1" in {p["parcel_id"] for p in pr.parcels}
    house = layers["buildings"].to_crs(CRS).geometry.iloc[0].buffer(3)
    assert pr.geometry.intersection(house).area < 1.0
    assert pr.valid


def test_park_bounded_by_streets_cannot_grow(ws):
    pid = ws.parks.index[ws.parks["name"] == "Ring Park"][0]
    pr = ws.expand_park(pid, 30, land_rule="any_parcel")
    assert pr.geometry is None and not pr.valid
    assert any("street" in n for n in pr.notes)


def test_new_park_from_parcels_joins_across_a_sliver(ws):
    pr = ws.new_park_from_parcels(["z1", "z2"])
    assert pr.valid, pr.issues
    assert pr.geometry.geom_type == "Polygon"
    assert pr.area_ha == pytest.approx((100 - 6) * (60 - 6) / 1e4, abs=0.02)


def test_new_park_refuses_land_outside_the_rule(ws):
    pr = ws.new_park_from_parcels(["h1"])
    assert pr.geometry is None and not pr.valid
    assert any("not allowed" in n for n in pr.notes)


def test_merge_never_crosses_a_street(ws):
    a = ws.new_park_from_parcels(["z1"]).proposal_id
    b = ws.expand_park(ws.parks.index[ws.parks["name"] == "Test Park"][0], 20).proposal_id
    m = ws.merge_zones([a, b], gap_m=30, land_rule="any_parcel")
    assert not m.valid and "not connected" in m.issues
    assert any("street" in n for n in m.notes)


def test_merge_joins_neighbours_and_supersedes_sources(ws):
    a = ws.new_park_from_parcels(["z1"]).proposal_id
    b = ws.new_park_from_parcels(["z2"]).proposal_id
    m = ws.merge_zones([a, b], gap_m=10)
    assert m.valid, m.issues
    ws.apply([a, b])
    ws.apply([m.proposal_id])
    assert ws.proposals[a].status == ws.proposals[b].status == "superseded"
    assert len(ws.design_layer()) == 1


def test_status_counts_overlaps_once_and_tracks_goal(ws):
    ws.set_goal(increase_pct=50)
    a = ws.new_park_from_parcels(["z1", "z2"])
    ws.new_park_from_parcels(["z1"])                       # overlaps a
    s = ws.status()
    assert s["pending_added_ha"] == pytest.approx(round(a.area_ha, 3), abs=0.002)
    ws.apply([a.proposal_id])
    s = ws.status()
    assert s["applied_added_ha"] == pytest.approx(a.area_ha, abs=0.002)
    assert s["goal"]["target_added_ha"] == pytest.approx(0.3, abs=0.01)
    assert s["remaining_to_goal_ha_after_pending"] == 0


def test_replay_script_lists_calls(ws):
    a = ws.new_park_from_parcels(["z1", "z2"])
    ws.apply([a.proposal_id])
    s = ws.replay_script()
    assert "ws.new_park_from_parcels(['z1', 'z2']" in s and "ws.apply([A1.proposal_id])" in s


# ---------------------------------------------------------------------- tools
def test_every_tool_has_a_handler_and_schema(ws):
    tr = ToolRunner(ws)
    for t in TOOLS:
        assert hasattr(tr, f"t_{t['name']}"), t["name"]
        assert t["input_schema"]["type"] == "object"
        assert len(t["description"]) > 30


def test_tools_return_json_and_errors_are_flagged(ws):
    tr = ToolRunner(ws)
    out, err = tr.run("describe_study_area", {})
    d = json.loads(out)
    assert not err and d["existing_park_ha"] == pytest.approx(0.6, abs=0.01)
    out, err = tr.run("propose_new_park", {"zone_id": "NOPE"})
    assert err and "NOPE" in json.loads(out)["error"]
    out, err = tr.run("propose_new_park", {})
    assert err


def test_find_and_nearby_resolve_places(ws):
    tr = ToolRunner(ws)
    d = json.loads(tr.run("find_features", {"query": "test park"})[0])
    pid = d["parks"][0]["park_id"]
    near = json.loads(tr.run("nearby_features", {"feature_id": pid, "radius_m": 30})[0])
    by_id = {p["parcel_id"]: p for p in near["parcels"]}
    assert by_id["v1"]["across_street"] is False
    assert by_id["z1"]["across_street"] is True
    st = json.loads(tr.run("find_features", {"query": "oak", "kinds": ["street"]})[0])
    assert st["streets"][0] == {"street": "Oak St", "n_parcels": 2, "n_acquirable": 2}


def test_expansion_options_is_a_preview(ws):
    tr = ToolRunner(ws)
    d = json.loads(tr.run("expansion_options", {"distance_m": 20})[0])
    assert d["n_parks_that_can_grow"] == 1 and not ws.proposals


def test_submit_plan_only_takes_pending(ws):
    tr = ToolRunner(ws)
    tr.run("propose_new_park", {"parcel_ids": ["z1", "z2"]})
    ws.apply(["A1"])
    _, err = tr.run("submit_plan", {"proposal_ids": ["A1"], "summary": "s"})
    assert err


# ----------------------------------------------------------------------- loop
def _text(t):
    return SimpleNamespace(type="text", text=t)


def _use(i, name, inp):
    return SimpleNamespace(type="tool_use", id=i, name=name, input=inp)


class ScriptedClient:
    """Plays back canned responses and records every request."""

    def __init__(self, turns):
        self.turns = list(turns)
        self.requests = []
        self.messages = self

    def create(self, **kw):
        self.requests.append(json.loads(json.dumps(kw)))
        content = self.turns.pop(0)
        stop = "tool_use" if any(b.type == "tool_use" for b in content) else "end_turn"
        return SimpleNamespace(content=content, stop_reason=stop,
                               usage=SimpleNamespace(input_tokens=100, output_tokens=20,
                                                     cache_creation_input_tokens=0,
                                                     cache_read_input_tokens=50))


def test_loop_runs_tools_and_keeps_proposals_pending(ws, tmp_path):
    c = ScriptedClient([
        [_text("Looking."), _use("t1", "describe_study_area", {})],
        [_use("t2", "propose_new_park", {"parcel_ids": ["z1", "z2"], "name": "Oak lots"})],
        [_text("Proposed A1 (0.51 ha). Apply it in the panel if you agree.")],
    ])
    log = tmp_path / "s.jsonl"
    agent = DesignAgent(ws, client=c, log_path=str(log))
    r = agent.send("Make a park on the Oak St lots")
    assert r.stop_reason == "end_turn" and r.new_proposals == ["A1"]
    assert ws.proposals["A1"].status == "pending"         # the model cannot apply
    assert [t["name"] for t in r.tool_calls] == ["describe_study_area", "propose_new_park"]
    assert r.usage["input_tokens"] == 300 and agent.n_requests == 3
    # every tool_use is answered by a tool_result with the same id in the next request
    req = c.requests[2]["messages"]
    assert req[-1]["content"][0]["tool_use_id"] == "t2"
    assert req[-1]["content"][-1]["cache_control"] == {"type": "ephemeral"}
    assert c.requests[0]["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert {t["name"] for t in c.requests[0]["tools"]} >= {"ask_user", "submit_plan"}
    assert "apply" not in {t["name"] for t in c.requests[0]["tools"]}
    kinds = [json.loads(x)["kind"] for x in log.read_text(encoding="utf-8").splitlines()]
    assert kinds[0] == "session" and "tool" in kinds and kinds[-1] == "turn"


def test_ask_user_pauses_and_answer_becomes_tool_result(ws):
    c = ScriptedClient([
        [_use("q1", "ask_user", {"question": "Which lot?", "options": ["z1", "z2"]})],
        [_text("OK, z1.")],
    ])
    agent = DesignAgent(ws, client=c)
    r = agent.send("Make a park on the lot")
    assert r.stop_reason == "ask_user" and r.question["options"] == ["z1", "z2"]
    assert r.waiting_for_user
    r2 = agent.send("z1")
    msg = c.requests[1]["messages"][-1]["content"]
    assert msg[0]["type"] == "tool_result" and msg[0]["tool_use_id"] == "q1"
    assert "z1" in msg[0]["content"] and len(msg) == 1
    assert r2.text == "OK, z1."


def test_confirm_is_reported_to_the_model(ws):
    c = ScriptedClient([
        [_use("t1", "propose_new_park", {"parcel_ids": ["z1"]})],
        [_text("A1 ready.")],
        [_text("Noted.")],
    ])
    agent = DesignAgent(ws, client=c)
    agent.send("park on z1")
    assert agent.confirm(["A1"]) == ["A1"]
    agent.send("thanks")
    texts = [b["text"] for b in c.requests[2]["messages"][-1]["content"]]
    assert texts[0] == "[The planner applied A1 in the plugin.]" and texts[1] == "thanks"


def test_round_limit_carries_tool_results(ws):
    c = ScriptedClient([[_use(f"t{i}", "greenspace_status", {})] for i in range(3)]
                       + [[_text("done")]])
    agent = DesignAgent(ws, client=c, max_tool_rounds=1)
    r = agent.send("loop")
    assert r.stop_reason == "max_tool_rounds"
    agent.send("continue")
    first = c.requests[2]["messages"][-1]["content"]
    assert first[0]["type"] == "tool_result" and first[-1]["text"] == "continue"
