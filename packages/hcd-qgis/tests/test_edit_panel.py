"""Claude reshaping zones from the plugin (decision 0020): the map follows at once, Undo is
one click, and a request made on step 8 is carried out on step 9. Scripted Claude, real data."""
from __future__ import annotations

import pytest

pytest.importorskip("qgis.core")
pytest.importorskip("mock")
from qgis.core import QgsProject
from qgis.PyQt.QtWidgets import QFileDialog
from test_assistant_panel import (  # noqa: F401 — fixtures
    CLIENT,
    QuickReply,
    _text,
    _use,
    _wait,
    dock,
    panel,
)


def _edit(zid, ops, reply="Done."):
    return [[_use("e1", "edit_geometry", {"id": zid, "operations": ops})], [_text(reply)]]


SMALLER = [{"op": "resize", "change_pct": -20}]


def _layer(name):
    return next(iter(QgsProject.instance().mapLayersByName(name)), None)


def _features(name):
    lyr = _layer(name)
    return [] if lyr is None else list(lyr.getFeatures())


def _drawn_status(dock, zid):  # noqa: F811
    """How the zones layer draws a zone now ('edited' = not drawn)."""
    from qgis.core import QgsExpression, QgsExpressionContext, QgsExpressionContextUtils

    lyr = dock.zones_layer
    f = next(x for x in lyr.getFeatures() if x["zone_id"] == zid)
    ctx = QgsExpressionContext(QgsExpressionContextUtils.globalProjectLayerScopes(lyr))
    ctx.setFeature(f)
    a = lyr.renderer().classAttribute()
    return QgsExpression(a if " " in a else f'"{a}"').evaluate(ctx)


def _quick(panel):  # noqa: F811
    return [panel.quick_v.itemAt(i).widget() for i in range(panel.quick_v.count())]


def test_edit_shows_at_once_and_undo_is_one_click(dock, panel):  # noqa: F811
    ws = panel.session.ws
    old = ws.geom_of("Z04").area
    CLIENT.turns = _edit("Z04", SMALLER, "Z04 went from 0.43 to 0.35 ha.")
    panel.send("make Z04 a fifth smaller")
    _wait(panel)
    p = ws.proposals["A1"]
    assert p.status == "applied" and p.geometry.area == pytest.approx(0.8 * old, abs=1)
    # nothing had to be ticked or applied; the map shows new shape and old outline
    (f,) = _features("HCD design")
    assert f.geometry().area() == pytest.approx(p.geometry.area, abs=1)
    (b,) = _features("HCD shape before the last edit")
    assert b.geometry().area() == pytest.approx(old, abs=1)
    assert _drawn_status(dock, "Z04") == "edited" and _drawn_status(dock, "Z01") == "proposed"
    assert "Resized to" in panel.detail.text() or "resized to" in panel.detail.text()
    undo = next(q for q in _quick(panel) if isinstance(q, QuickReply))
    assert "Undo" in undo.text()
    undo.click()
    assert p.status == "withdrawn" and not _features("HCD design")
    assert not _features("HCD shape before the last edit")
    assert _drawn_status(dock, "Z04") == "proposed"
    assert "earlier shape" in panel.transcript()


def test_concerns_are_shown_and_the_edit_is_done_anyway(dock, panel):  # noqa: F811
    CLIENT.turns = _edit("Z04", [{"op": "move_side", "sides": ["all"], "direction": "out",
                                  "distance_m": 15}])
    panel.send("make Z04 15 m bigger all round")
    _wait(panel)
    p = panel.session.ws.proposals["A1"]
    assert p.status == "applied" and len(p.concerns) >= 3
    assert panel.table.item(0, 4).text().startswith("⚠")
    assert "building" in panel.detail.text() and "⚠" in panel.detail.text()
    assert _features("HCD design")[0]["valid"] in (False, 0)


def test_split_and_undo_from_the_list(dock, panel):  # noqa: F811
    CLIENT.turns = _edit("Z04", [{"op": "split", "gap_m": 3}])
    panel.send("split Z04 in two")
    _wait(panel)
    assert len(_features("HCD design")) == 2 and panel.table.rowCount() == 2
    panel._select("A1")
    assert "A2" in panel.detail.text()
    panel._undo_selected()
    assert not _features("HCD design")


def test_claude_is_told_what_is_selected(dock, panel):  # noqa: F811
    z = next(f for f in dock.zones_layer.getFeatures() if f["zone_id"] == "Z02")
    dock.zones_layer.selectByIds([z.id()])
    CLIENT.turns = _edit("Z02", SMALLER)
    panel.send("make this smaller")
    _wait(panel)
    said = [b["text"] for b in CLIENT.requests[0]["messages"][0]["content"]]
    assert said == ["[Selected on the map: Z02]", "make this smaller"]
    CLIENT.turns = [[_text("ok")]]
    panel.send("thanks")
    _wait(panel)
    said = [b["text"] for b in CLIENT.requests[-1]["messages"][-1]["content"]]
    assert said == ["[Selected on the map: A1]", "thanks"]
    dock.zones_layer.removeSelection()


def test_edit_survives_a_failed_reply_and_a_new_conversation(dock, panel):  # noqa: F811
    CLIENT.turns = [_edit("Z04", SMALLER)[0], RuntimeError("529 overloaded")]
    panel.send("make Z04 smaller")
    _wait(panel)
    assert "Request failed" in panel.transcript()
    assert len(_features("HCD design")) == 1 and panel.table.rowCount() == 1
    CLIENT.turns = [[_use("n", "propose_new_park", {"zone_id": "Z01"})], [_text("A2.")]]
    panel.send("turn Z01 into a park")
    _wait(panel)
    panel.new_btn.click()
    ws = panel.session.ws
    assert ws.proposals["A1"].status == "applied" and ws.proposals["A2"].status == "withdrawn"
    assert len(_features("HCD design")) == 1 and not _features("HCD proposals")
    CLIENT.turns = [[_text("hello")]]
    panel.send("hi")
    _wait(panel)
    first = CLIENT.requests[-1]["messages"][0]["content"][0]["text"]
    assert "same design" in first
    panel.reset("")                                   # a fresh start: the zone is back
    assert _drawn_status(dock, "Z04") == "proposed"


def test_request_on_step_8_is_done_on_step_9(dock, panel):  # noqa: F811
    from hcd_core.agent.ask import HANDOFF

    dock.wizard.go_to("review")
    dock.ask.helper = None
    CLIENT.turns = [[_text(f"Taking this to Design with AI.\n{HANDOFF}")], *_edit("Z04", SMALLER)]
    dock.ask.ask("Make Z04 a fifth smaller")
    from test_assistant_panel import _pump
    _pump(lambda: not dock.ask.busy and dock.wizard.current.key == "assist")
    _wait(panel)
    assert "Make Z04 a fifth smaller" in panel.transcript()
    assert "[[" not in dock.ask.view.toPlainText()
    assert len(_features("HCD design")) == 1


def test_results_page_and_export_know_about_the_edit(dock, panel, tmp_path, monkeypatch):  # noqa: F811
    import geopandas as gpd
    from hcd_qgis.step_state import read_state

    CLIENT.turns = _edit("Z04", SMALLER)
    panel.send("smaller")
    _wait(panel)
    st = read_state(dock, "review")["reshaped on step 9 since the search"]
    assert st["Z04"][0]["id"] == "A1"
    z = next(f for f in dock.zones_layer.getFeatures() if f["zone_id"] == "Z04")
    dock._show_popup(z, None)
    assert "Reshaped on step 9" in dock._popup.label.text()
    out = tmp_path / "x.gpkg"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(out), ""))
    dock.export()
    d = gpd.read_file(out, layer="design")
    assert len(d) == 1 and d.geometry.area.iloc[0] == pytest.approx(
        panel.session.ws.proposals["A1"].geometry.area, abs=1)
