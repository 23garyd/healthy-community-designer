"""edit_geometry (decision 0020): done at once, never refused for a rule, undone in one step."""
from __future__ import annotations

import json

import pytest
from test_agent import ScriptedClient, _text, _use, layers  # noqa: F401 — fixture
from test_agent_edits import _assert_matches, ws, ws_smooth  # noqa: F401 — fixtures

from hcd_core.agent import DesignAgent, ToolRunner
from hcd_core.agent.shape import ShapeError
from hcd_core.agent.tools import TOOLS


def _zone(ws):  # noqa: F811
    return str(ws.zones[ws.zones["valid"].astype(bool)].geometry.area.idxmax())


def _in(side, d):
    return {"op": "move_side", "sides": [side], "direction": "in", "distance_m": d}


def _out(side, d):
    return {**_in(side, d), "direction": "out"}


def _tool(ws, name, **args):  # noqa: F811
    out, err = ToolRunner(ws).run(name, args)
    return json.loads(out), err


def test_describe_names_sides_and_what_is_beyond(ws):  # noqa: F811
    d = ws.describe_shape(_zone(ws))
    assert [s["side"] for s in d["sides"]] == [f"S{i + 1}" for i in range(len(d["sides"]))]
    assert {"faces", "length_m", "beyond"} <= set(d["sides"][0])
    assert any(s["beyond"] == "street" for s in d["sides"])
    assert len(d["corners"]) == len(d["sides"])


def test_an_edit_is_in_the_design_at_once_and_undo_takes_it_back(ws):  # noqa: F811
    z = _zone(ws)
    before = ws.geom_of(z)
    (p,) = ws.edit_geometry(z, _in("all", 3))
    assert p.status == "applied" and p.area_ha < before.area / 1e4
    assert len(ws.design_layer()) == 1 and ws.geom_of(z).equals(before)   # source untouched
    assert ws.undo_edit(p.proposal_id) == {"undone": [p.proposal_id], "back": [z]}
    assert len(ws.design_layer()) == 0 and p.status == "withdrawn"


def test_edits_chain_on_the_current_shape(ws):  # noqa: F811
    z = _zone(ws)
    a = ws.new_park_from_zone(z)                     # pending
    (b,) = ws.edit_geometry(z, _in("all", 2))        # the zone's id leads to the proposal
    (c,) = ws.edit_geometry(a.proposal_id, _in("all", 2))
    assert (b.revises, c.revises) == (a.proposal_id, b.proposal_id)
    assert c.area_ha < b.area_ha < a.area_ha and len(ws.design_layer()) == 1
    with pytest.raises(ValueError, match=f"undo {c.proposal_id} first"):
        ws.undo_edit(b.proposal_id)
    ws.undo_edit(c.proposal_id)
    assert b.status == "applied"
    ws.undo_edit(b.proposal_id)
    assert a.status == "pending"                     # exactly as it was before


def test_distance_from_a_street_is_a_total_from_the_property_line(ws):  # noqa: F811
    """"5 m from Oak St" is the gap left, not a move of 5 m, and the step says from where."""
    a = ws.new_park_from_parcels(["z1", "z2"])
    row = ws.street_row(["Oak St"], a.geometry, 20)
    was = a.geometry.distance(row)
    (p,) = ws.edit_geometry(a.proposal_id, [{"op": "keep_distance", "from": "Oak St",
                                             "distance_m": was + 4}])
    assert p.geometry.distance(row) == pytest.approx(was + 4, abs=0.02)
    text = p.edit_steps[0][0]
    assert "the Oak St property line" in text and f"it was {was:.1f} m" in text


def test_rules_never_stop_an_edit_but_are_reported(ws):  # noqa: F811
    z = _zone(ws)
    n = len(ws.proposals)
    (p,) = ws.edit_geometry(z, _out("all", 25))
    assert p.status == "applied" and not p.valid and p.concerns
    text = " ".join(p.concerns)
    assert "street right-of-way" in text and "m²" in text
    (small,) = ws.edit_geometry(z, {"op": "resize", "area_ha": 0.05})
    assert small.area_ha == pytest.approx(0.05, abs=0.0002)
    assert any("under the minimum park size of 0.2 ha" in c for c in small.concerns)
    assert len(ws.proposals) == n + 2


def test_a_building_is_named_with_its_area(ws):  # noqa: F811
    house = ws.parcels[ws.parcels["is_built"].fillna(False).astype(bool)].index[0]
    (p,) = ws.edit_geometry(_zone(ws), {"op": "add_parcels", "parcel_ids": [house]})
    assert any(c.startswith("covers") and "building" in c for c in p.concerns)
    assert any("not available" in c for c in p.concerns)


def test_an_edit_that_cannot_be_drawn_changes_nothing(ws):  # noqa: F811
    z = _zone(ws)
    for ops, msg in ((_in("all", 90), "leave nothing"),
                     ([_in("all", 2), _in("S99", 2)], "no side"),
                     ([{"op": "split"}, _in("all", 2)], "split must be the last"),
                     ({"op": "melt"}, "unknown op"),
                     ({"op": "move_side", "sides": ["S1"], "distance_m": 5}, "direction"),
                     ({"op": "resize"}, "area_ha or change_pct"),
                     ([], "1 to 8")):
        with pytest.raises(ShapeError, match=msg):
            ws.edit_geometry(z, ops)
    assert not ws.proposals


def test_labels_keep_their_meaning_within_a_call(ws_smooth):  # noqa: F811
    space = ws_smooth
    z = _zone(space)
    d = {s["faces"]: s["side"] for s in space.describe_shape(z)["sides"]
         if s.get("outermost")}
    (p,) = space.edit_geometry(z, [_in(d["west"], 10), _in(d["north"], 5), _in(d["west"], 4)])
    b0, b1 = space.geom_of(z).bounds, p.geometry.bounds
    assert b1[0] - b0[0] == pytest.approx(14, abs=0.3)
    assert b0[3] - b1[3] == pytest.approx(5, abs=0.3)
    assert b1[1] == pytest.approx(b0[1], abs=0.1) and b1[2] == pytest.approx(b0[2], abs=0.1)


def test_split_makes_two_parks_and_one_undo_joins_them(ws):  # noqa: F811
    z = _zone(ws)
    a, b = ws.edit_geometry(z, {"op": "split", "shares": [2, 1], "gap_m": 3})
    assert a.area_ha == pytest.approx(2 * b.area_ha, rel=0.12) and a.name != b.name
    assert a.geometry.distance(b.geometry) == pytest.approx(3, abs=0.05)
    assert not any("overlaps" in c for c in a.concerns + b.concerns)
    with pytest.raises(ShapeError, match="say which"):
        ws.edit_geometry(z, _in("all", 1))
    (c,) = ws.edit_geometry(b.proposal_id, _in("all", 1))      # one part can change on its own
    with pytest.raises(ValueError, match=f"undo {c.proposal_id} first"):
        ws.undo_edit(a.proposal_id)
    ws.undo_edit(c.proposal_id)
    assert set(ws.undo_edit(b.proposal_id)["undone"]) == {a.proposal_id, b.proposal_id}
    assert len(ws.design_layer()) == 0


def test_existing_park_grows_but_does_not_shrink(ws):  # noqa: F811
    pid = ws.parks.index[ws.parks["name"] == "Test Park"][0]
    (p,) = ws.edit_geometry(pid, _out("east", 8))
    assert p.action == "expand_park"
    assert p.geometry.intersection(ws.parks.geometry.loc[pid]).area < 1
    assert not any("minimum park size" in c for c in p.concerns)     # a strip, not a park
    with pytest.raises(ShapeError, match="only adds land"):
        ws.edit_geometry(ws.parks.index[ws.parks["name"] == "Ring Park"][0], _in("all", 3))


OPS = {
    "side in": _in("all", 3), "side out": _out("north", 6),
    "corner": {"op": "move_corner", "corner": "C1", "direction": "out", "distance_m": 5},
    "resize": {"op": "resize", "change_pct": -20},
    "straighten": {"op": "straighten"}, "rectangle": [_in("S1", 6), {"op": "rectangle"}],
    "shift+rotate": [{"op": "shift", "direction": "east", "distance_m": 6},
                     {"op": "rotate", "degrees_clockwise": 12}],
    "split": [_in("S1", 2), {"op": "split", "gap_m": 2}],
}


@pytest.mark.parametrize("name", list(OPS))
def test_the_qgis_script_redraws_every_edit(ws_smooth, tmp_path, name):  # noqa: F811
    for p in ws_smooth.edit_geometry(_zone(ws_smooth), OPS[name]):
        r = _assert_matches(ws_smooth, p.proposal_id, tmp_path)
        assert r["difference_m2"] < 0.5
        assert p.edit_steps[0][0].split(" ")[0] in r["script"]


def test_script_of_an_edit_of_an_edit_and_of_a_park(ws, tmp_path):  # noqa: F811
    z = _zone(ws)
    ws.edit_geometry(z, _in("all", 2))
    (p,) = ws.edit_geometry(z, _out("south", 4))
    _assert_matches(ws, p.proposal_id, tmp_path)
    pid = ws.parks.index[ws.parks["name"] == "Test Park"][0]
    (q,) = ws.edit_geometry(pid, _out("east", 8))
    _assert_matches(ws, q.proposal_id, tmp_path)
    code = next(x for x in ws.replay_script().splitlines() if x.startswith("A2 = "))
    assert "edit_geometry('A1'" in code


# ------------------------------------------------------------------ the conversation
def test_claude_edits_without_confirmation(ws, tmp_path):  # noqa: F811
    z = _zone(ws)
    c = ScriptedClient([
        [_use("t1", "describe_shape", {"id": z})],
        [_use("t2", "edit_geometry", {"id": z, "operations": [_out("all", 20)]})],
        [_text("Done: every side is 20 m further out. It now covers part of the street.")]])
    a = DesignAgent(ws, client=c, log_path=str(tmp_path / "log.jsonl"))
    a.tell(f"Selected on the map: {z}")
    r = a.send("make it 20 m bigger all round")
    assert r.edits == ["A1"] and not r.new_proposals and r.plan is None
    assert ws.proposals["A1"].status == "applied"
    first = c.requests[0]["messages"][0]["content"]
    assert first[0]["text"] == f"[Selected on the map: {z}]"
    res = json.loads(c.requests[2]["messages"][-1]["content"][0]["content"])
    assert res["done"] and res["in_the_design_as"] == ["A1"] and res["concerns"]
    assert res["area_ha"]["after"][0] > res["area_ha"]["before"]
    a.undo(["A1"])
    assert ws.proposals["A1"].status == "withdrawn"
    assert "took back the shape edit A1" in a._notes[-1]


def test_claude_can_undo_its_edit_and_errors_are_explained(ws):  # noqa: F811
    z = _zone(ws)
    out, err = _tool(ws, "edit_geometry", id=z, operations=[_in("all", 2)])
    assert not err and out["replaces"] == z
    out, err = _tool(ws, "undo_edit", proposal_id="A1")
    assert not err and out["back_on_the_map"] == [z]
    out, err = _tool(ws, "edit_geometry", id=z, operations=[_in("all", 90)])
    assert err and "Nothing was changed" in out["error"]
    out, err = _tool(ws, "edit_geometry", id="Q7", operations=[_in("all", 2)])
    assert err and "Q7" in out["error"]


def test_schema_lists_every_operation():
    from hcd_core.agent import edit

    t = next(x for x in TOOLS if x["name"] == "edit_geometry")
    item = t["input_schema"]["properties"]["operations"]["items"]["properties"]
    assert set(item["op"]["enum"]) == set(edit.OPS)
    for op in edit.OPS:
        assert hasattr(edit._Run, f"op_{op}") and op in t["description"]


def test_a_request_on_step_8_is_handed_to_step_9():
    from hcd_core.agent import StepHelper
    from hcd_core.agent.ask import ASK_PROMPT, HANDOFF

    assert HANDOFF in ASK_PROMPT
    h = StepHelper(client=ScriptedClient([[_text(f"Taking it to Design with AI.\n{HANDOFF}")]]))
    a = h.ask("review", "Make Z01 smaller", {})
    assert a.handoff and a.text == "Taking it to Design with AI."
    h = StepHelper(client=ScriptedClient([[_text(f"x {HANDOFF}")]]))
    assert not h.ask("suit", "q", {}).handoff
