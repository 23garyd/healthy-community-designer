"""Headless tests of the wizard's **Design with AI** page (decisions 0014, 0015).

Claude is replaced by a scripted client, so nothing touches the network. Needs PyQGIS and
the citywide Syracuse sample, like the dock smoke test.

    QT_QPA_PLATFORM=offscreen python -m pytest packages/hcd-qgis/tests/test_assistant_panel.py -q
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("qgis.core")
pytest.importorskip("mock")

ROOT = Path(__file__).resolve().parents[3]
PKG = ROOT / "data" / "samples" / "syracuse_city.gpkg"
if not PKG.exists():
    pytest.skip("citywide Syracuse study package not built", allow_module_level=True)

sys.path.insert(0, str(ROOT / "packages" / "hcd-qgis"))
sys.path.insert(0, str(ROOT / "packages" / "hcd-core" / "src"))

from qgis.testing import start_app

APP = start_app()

from qgis.core import QgsApplication, QgsProject
from qgis.PyQt.QtCore import Qt
from qgis.testing.mocked import get_iface


def _pump(cond, timeout=60):
    t0 = time.time()
    while not cond() and time.time() - t0 < timeout:
        QgsApplication.processEvents()
        time.sleep(0.02)
    assert cond(), "timed out"


def _text(t):
    return SimpleNamespace(type="text", text=t)


def _use(i, name, inp):
    return SimpleNamespace(type="tool_use", id=i, name=name, input=inp)


class Scripted:
    """Plays canned replies; a reply that is an Exception is raised instead."""

    def __init__(self):
        self.turns, self.requests, self.messages = [], [], self

    def create(self, **kw):
        self.requests.append(kw)
        content = self.turns.pop(0)
        if isinstance(content, Exception):
            raise content
        stop = "tool_use" if any(b.type == "tool_use" for b in content) else "end_turn"
        return SimpleNamespace(content=content, stop_reason=stop, usage=SimpleNamespace(
            input_tokens=10, output_tokens=5, cache_creation_input_tokens=0,
            cache_read_input_tokens=100))


CLIENT = Scripted()

from hcd_qgis import assistant_key as _ak
from hcd_qgis.assistant_panel import QuickReply

REAL_API_KEY = _ak.api_key        # the module fixture stubs it; the key test needs the real one


@pytest.fixture(scope="module")
def dock():
    import hcd_core.agent as agent_pkg
    from hcd_qgis import agent_console, assistant_key
    from hcd_qgis.dock import HcdDock

    mp = pytest.MonkeyPatch()
    mp.setattr(agent_pkg, "make_client", lambda *a, **k: CLIENT)
    mp.setattr(assistant_key, "api_key", lambda: ("test-key", "environment"))
    out = Path(os.environ.get("TMPDIR", "/tmp")) / "hcd_assistant_test"
    out.mkdir(exist_ok=True)
    mp.setattr(agent_console, "runs_dir", lambda: str(out))
    QgsProject.instance().clear()
    d = HcdDock(get_iface())
    d.basemap_chk.setChecked(False)
    w = d.wizard
    w.next()                                   # load the city
    d.comm_rb.setChecked(True)                 # Near Westside preset
    for _ in range(5):
        w.next()
    d.run()
    _pump(lambda: d._task is None, 300)
    assert w.current.key == "review"
    yield d
    d.cleanup()
    d.deleteLater()
    mp.undo()


@pytest.fixture
def panel(dock):
    w = dock.wizard
    w.go_to("review")
    assert not w.next_btn.isHidden() and w.next_btn.isEnabled()  # Results → Design with AI
    w.next()
    assert w.current.key == "assist"
    p = dock.assist
    p.reset("")
    CLIENT.turns, CLIENT.requests = [], []
    return p




def _zone(dock, valid=True):
    z = dock.assist.session.ws.zones
    return str(z[z["valid"].astype(bool) == valid]["zone_id"].iloc[0])


def test_assistant_sees_rejected_zones_even_when_hidden(dock, panel):
    assert not dock.show_rej.isChecked() and dock.zones_layer.subsetString()
    z = panel.session.ws.zones
    assert (~z["valid"].astype(bool)).sum() > 10      # X.. zones are there for merging
    assert dock.zones_layer.subsetString()            # the dock's filter is left as it was


def _wait(panel):
    _pump(lambda: panel.session is not None and not panel.session.busy)
    QgsApplication.processEvents()


def test_page_is_last_and_session_starts(dock, panel):
    assert dock.wizard.pages[-1].key == "assist"
    assert panel.session is not None and panel.key_box.isHidden()
    assert "Near Westside" in panel.transcript()
    assert panel.send_btn.isEnabled()
    # example prompts are offered before the first message
    assert any("10%" in b.value for b in panel.quick.findChildren(QuickReply))


def test_send_plan_apply(dock, panel):
    zid = _zone(dock)
    CLIENT.turns = [
        [_text("Looking."), _use("t1", "set_goal", {"increase_pct": 3})],
        [_use("t2", "propose_new_park", {"zone_id": zid, "name": "Test park"})],
        [_use("t3", "submit_plan", {"proposal_ids": ["A1"], "summary": "One new park."})],
        [_text(f"**Plan:** a new park on {zid}.\n\n- adds about 0.2 ha\n- passes the checks")],
    ]
    panel.input.setText(f"Make a park on {zid}")
    panel._send_input()
    assert dock.wizard.busy and not panel.send_btn.isEnabled()      # locked while waiting
    _wait(panel)
    assert not dock.wizard.busy and panel.send_btn.isEnabled()
    t = panel.transcript()
    assert f"Make a park on {zid}" in t and "Plan: a new park" in t and "Plan ready" in t
    assert "<b>Plan:</b>" in panel.chat.toHtml() or "Plan:" in t
    assert panel.table.rowCount() == 1
    chk = panel.table.item(0, 0)
    assert chk.checkState() == Qt.CheckState.Checked           # plan items come ticked
    assert panel.session.pending_layer.featureCount() == 1
    assert "goal" in panel.status_lbl.text() and "not met" in panel.status_lbl.text()
    panel._apply_checked()
    ws = panel.session.ws
    assert ws.proposals["A1"].status == "applied"
    assert panel.session.design_layer.featureCount() == 1
    assert panel.session.pending_layer.featureCount() == 0
    assert "You applied A1" in panel.transcript()
    assert "API requests" in panel.usage_lbl.text()
    # the next message tells Claude what the planner did
    CLIENT.turns = [[_text("Noted.")]]
    panel.send("thanks")
    _wait(panel)
    sent = [b.get("text") for b in CLIENT.requests[-1]["messages"][-1]["content"]]
    assert "[The planner applied A1 in the plugin.]" in sent


def test_question_options_become_buttons(dock, panel):
    CLIENT.turns = [
        [_use("q1", "ask_user", {"question": "Which park?",
                                 "options": ["Skiddy Park (P01)", "Lipe Art Park (P03)"]})],
        [_text("OK, Skiddy Park.")],
    ]
    panel.send("Expand the park")
    _wait(panel)
    buttons = [b for b in panel.quick.findChildren(QuickReply) if "Skiddy" in b.value]
    assert buttons and not panel.quick.isHidden()
    buttons[0].click()
    _wait(panel)
    last = CLIENT.requests[-1]["messages"][-1]["content"][0]
    assert last["type"] == "tool_result" and "Skiddy Park (P01)" in last["content"]
    assert "OK, Skiddy Park." in panel.transcript()


def test_failing_proposal_cannot_be_applied(dock, panel):
    xid = _zone(dock, valid=False)
    CLIENT.turns = [[_use("t1", "propose_new_park", {"zone_id": xid})],
                    [_text(f"{xid} fails the checks.")]]
    panel.send(f"Make a park on {xid}")
    _wait(panel)
    item = panel.table.item(0, 0)
    assert not (item.flags() & Qt.ItemFlag.ItemIsUserCheckable)
    assert panel.table.item(0, 4).text().startswith("✗")
    panel._apply_checked()
    assert panel.session.ws.proposals["A1"].status == "pending"
    panel.table.selectRow(0)                       # failing rows are rejected by selection
    panel._reject_checked()
    assert panel.session.ws.proposals["A1"].status == "withdrawn"


def test_api_error_is_shown_and_panel_recovers(dock, panel):
    CLIENT.turns = [RuntimeError("Error code: 401 - authentication_error")]
    panel.send("hello")
    _pump(lambda: not panel.session.busy)
    QgsApplication.processEvents()
    assert "Request failed" in panel.transcript() and not panel.key_box.isHidden()
    assert panel.send_btn.isEnabled() and not dock.wizard.busy


def test_script_dialog_and_real_processing_agree(dock, panel):
    """Decision 0015: the script for a proposal, run with QGIS's own Processing, draws
    the same land as HCD."""
    CLIENT.turns = [
        [_use("t1", "propose_park_expansion", {"park_id": "P02", "distance_m": 20})],
        [_use("t2", "revise_proposal", {"proposal_id": "A1", "distance_m": 15})],
        [_text("A2 is A1 at 15 m.")],
    ]
    panel.send("Expand Spirit of Jubilee Park by 20 m, then make it 15")
    _wait(panel)
    ws = panel.session.ws
    for pid in ("A1", "A2"):
        if ws.proposals[pid].geometry is None:
            pytest.skip("P02 cannot grow on this sample")
    assert ws.proposals["A2"].revises == "A1"
    panel.show_done.setChecked(True)
    row = next(r for r in range(panel.table.rowCount())
               if panel.table.item(r, 1).text() == "A2")
    panel.table.selectRow(row)
    assert panel.script_btn.isEnabled()
    panel._show_script()
    dlg = panel._script_dialog
    assert "native:buffer" in dlg.text and "Checked" in dlg.findChildren(
        type(panel.status_lbl))[0].text()
    dlg._run()
    names = [lyr for lyr in QgsProject.instance().mapLayers().values()
             if lyr.name().startswith("HCD script · A2")]
    assert names, "the script added no layer"
    got = sum(f.geometry().area() for f in names[0].getFeatures())
    want = ws.proposals["A2"].geometry.area
    assert abs(got - want) <= max(2.0, 0.005 * want), (got, want)
    dlg.accept()


def test_settings_proposal_reruns_the_search_in_the_same_conversation(dock, panel):
    CLIENT.turns = [
        [_use("t1", "preview_search_settings", {"changes": {"road_setback_m": 5}})],
        [_text("A1 previews a 5 m road setback.")],
    ]
    panel.send("What would a 5 m road setback change?")
    _wait(panel)
    assert "road setback 3 → 5 m" in panel.table.item(0, 2).text()
    assert "zones" in panel.table.item(0, 4).text()
    item = panel.table.item(0, 0)
    assert item.flags() & Qt.ItemFlag.ItemIsUserCheckable
    item.setCheckState(Qt.CheckState.Checked)
    session = panel.session
    panel._apply_checked()
    _pump(lambda: not session.busy and dock._task is None, 300)
    QgsApplication.processEvents()
    assert dock.wizard.current.key == "assist"          # the search did not navigate away
    assert dock.road_setback.value() == 5.0
    assert session.ws.params.road_setback_m == 5.0
    assert session.ws.proposals["A1"].status == "applied"
    panel.on_enter()
    assert panel.session is session                     # still the same conversation
    CLIENT.turns = [[_text("Noted.")]]
    panel.send("thanks")
    _wait(panel)
    sent = [b.get("text") or "" for b in CLIENT.requests[-1]["messages"][-1]["content"]]
    assert any("search settings A1" in t and "list_candidate_zones" in t for t in sent)
    dock.set_zone_rules({"road_setback_m": 3.0})


def test_new_search_starts_a_new_conversation(dock, panel):
    first = panel.session
    dock.wizard.go_to("search")
    dock.run()
    _pump(lambda: dock._task is None, 300)
    dock.wizard.go_to("assist")
    assert panel.session is not first
    assert "new conversation" in panel.transcript()


def test_missing_key_shows_the_key_box(dock, monkeypatch):
    from hcd_qgis import assistant_key

    monkeypatch.setattr(assistant_key, "api_key", lambda: (None, ""))
    dock.wizard.go_to("assist")
    p = dock.assist
    p.reset("")
    assert p.session is None and not p.key_box.isHidden() and not p.send_btn.isEnabled()


def test_page_fits_a_narrow_dock(dock, panel):
    assert panel.minimumSizeHint().width() <= 340          # the dock's minimum is 360 px
    panel._set_quick([("A very long suggested prompt that would never fit on one line in "
                       "a narrow side panel, so it has to wrap")])
    assert panel.minimumSizeHint().width() <= 340


def test_markdown_subset():
    from hcd_qgis.assistant_panel import md_to_html

    h = md_to_html("Lead **bold** <x>\n\n- one\n- `two`\n\nTail")
    assert "<b>bold</b>" in h and "&lt;x&gt;" in h
    assert "<li>one</li>" in h and "<code>two</code>" in h and "Tail" in h


def test_key_round_trip_in_auth_db(monkeypatch):
    from hcd_qgis import assistant_key
    from qgis.core import QgsApplication as A

    am = A.authManager()
    if am.isDisabled():
        pytest.skip("auth system unavailable")
    if not am.masterPasswordIsSet() and not am.setMasterPassword("hcd-test", True):
        pytest.skip("cannot set a master password here")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert assistant_key.save_key("sk-ant-test-123")
    assert REAL_API_KEY() == ("sk-ant-test-123", "QGIS auth database")
    assert assistant_key.save_key("sk-ant-test-456")          # update in place
    assert assistant_key.stored_key() == "sk-ant-test-456"
    assistant_key.forget_key()
    assert REAL_API_KEY() == (None, "")
