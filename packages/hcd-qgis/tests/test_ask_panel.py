"""Headless tests of **Ask Claude** on steps 1–8 (decision 0019), on the real Syracuse
sample with a scripted Claude."""
from __future__ import annotations

import json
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
if not (ROOT / "data" / "samples" / "syracuse_city.gpkg").exists():
    pytest.skip("citywide Syracuse study package not built", allow_module_level=True)
sys.path.insert(0, str(ROOT / "packages" / "hcd-qgis"))
sys.path.insert(0, str(ROOT / "packages" / "hcd-core" / "src"))

from qgis.testing import start_app

APP = start_app()

from qgis.core import QgsApplication, QgsProject
from qgis.PyQt.QtCore import Qt
from qgis.testing.mocked import get_iface


class Client:
    def __init__(self):
        self.messages, self.requests, self.replies = self, [], []

    def create(self, **kw):
        self.requests.append(kw)
        r = self.replies.pop(0) if self.replies else "**Because** of the rules."
        if isinstance(r, Exception):
            raise r
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=r)],
                               stop_reason="end_turn", usage=None)


CLIENT = Client()


def _wait(dock, timeout=30):
    t0 = time.time()
    while dock.ask.busy and time.time() - t0 < timeout:
        QgsApplication.processEvents()
        time.sleep(0.02)
    assert not dock.ask.busy


def _sent(i=-1) -> dict:
    c = CLIENT.requests[i]["messages"][-1]["content"]
    return json.loads(c.split("<STATE>\n")[1].split("\n</STATE>")[0])


@pytest.fixture(scope="module")
def dock(tmp_path_factory):
    import hcd_core.agent as agent_pkg
    from hcd_qgis import ask_panel, assistant_key
    from hcd_qgis.dock import HcdDock

    mp = pytest.MonkeyPatch()
    mp.setattr(agent_pkg, "make_client", lambda *a, **k: CLIENT)
    mp.setattr(assistant_key, "api_key", lambda: ("test-key", "environment"))
    out = tmp_path_factory.mktemp("ask")
    mp.setattr(ask_panel, "runs_dir", lambda: str(out))
    QgsProject.instance().clear()
    d = HcdDock(get_iface())
    d.resize(520, 900)
    d.show()
    d.basemap_chk.setChecked(False)
    yield d
    d.cleanup()
    d.deleteLater()
    mp.undo()


def _options(dock):
    from hcd_qgis.assistant_panel import QuickReply

    return [dock.ask.quick_v.itemAt(i).widget() for i in range(dock.ask.quick_v.count())
            if isinstance(dock.ask.quick_v.itemAt(i).widget(), QuickReply)]


def test_every_step_offers_questions_and_answers_them(dock):
    """Walk the wizard: on each of steps 1–8 click an offered question and get an answer
    that was asked with that page's state."""
    w = dock.wizard
    expect = {"city": "city selected", "area": "study area choice", "data": "data layers",
              "suit": "suitability", "land": "zoning districts", "rules": "settings",
              "search": "settings", "review": "zones"}
    for i, (key, part) in enumerate(expect.items()):
        assert w.current.key == key and not dock.ask.isHidden()
        opts = _options(dock)
        assert opts, f"no questions offered on {key}"
        q = opts[0].text()
        opts[0].click()
        _wait(dock)
        assert "Because of the rules." in dock.ask.transcript() and q in dock.ask.transcript()
        st = _sent()
        assert st["step"].startswith(f"{i + 1} of 9") and part in st, (key, list(st))
        assert "could not be read" not in json.dumps(st)
        assert q not in [o.text() for o in _options(dock)]      # not offered twice
        if key == "city":
            assert "not loaded" in st["city selected"]
        if key == "area":
            dock.comm_rb.setChecked(True)
        if key == "search":
            assert "Next is blocked because" in st
            dock.run()
            continue                                            # opens the results itself
        w.next()
    assert w.current.key == "assist" and dock.ask.isHidden()


def test_state_of_the_results(dock):
    from hcd_qgis.step_state import read_state

    dock.wizard.go_to("review")
    st = read_state(dock)
    s = dock.last_task.result.summary
    assert st["results"]["zones proposed"] == s["n_proposed"]
    assert st["zones"][0]["id"] == "Z01" and st["zones"][0]["at"]
    assert any(z["status"] == "rejected" for z in st["zones"])  # though the map hides them
    assert st["settings"]["changed from default"] == "nothing"
    owners = {str(i["owner"]) for i in dock._parcel_info.values()
              if i.get("owner") and len(str(i["owner"])) > 6}
    text = json.dumps(st)
    assert not [o for o in owners if o in text]                 # no owners' names are sent


def test_selecting_a_zone_changes_the_question(dock):
    dock.wizard.go_to("review")
    dock.ask.forget("review")
    dock.show_rej.setChecked(True)
    fid = {dock.table.item(r, 0).text(): dock.table.item(r, 0).data(Qt.ItemDataRole.UserRole)
           for r in range(dock.table.rowCount())}
    dock.zones_layer.selectByIds([fid["X001"]])
    q = _options(dock)[0]
    assert q.text().startswith("Why was X001 rejected")
    q.click()
    _wait(dock)
    sel = _sent()["selected_zone"]
    assert sel["id"] == "X001" and sel["failed"] and sel["parcel list"]
    dock.zones_layer.selectByIds([fid["Z02"]])
    dock.ask.forget("review")
    assert "Z02" in _options(dock)[0].text()
    dock.zones_layer.removeSelection()
    dock.show_rej.setChecked(False)


def test_changed_settings_reach_the_next_answer(dock):
    w = dock.wizard
    w.go(w.index_of("rules"))
    before = dock.road_setback.value()
    dock.road_setback.setValue(8)
    dock.ask.ask("Is this too much?")
    _wait(dock)
    st = _sent()["settings"]
    assert st["changed from default"] == {"road setback (m)": {"now": 8.0, "default": before}}
    dock.road_setback.setValue(before)


def test_new_search_clears_answers_about_the_old_one(dock):
    dock.wizard.go_to("review")
    dock.ask.ask("Which zone first?")
    _wait(dock)
    assert dock.ask.transcript()
    dock.run()
    assert dock.wizard.current.key == "review" and dock.ask.transcript() == ""


def test_error_and_stop_leave_the_panel_usable(dock):
    dock.wizard.go_to("review")
    dock.ask.forget("review")
    CLIENT.replies = [RuntimeError("529 overloaded")]
    dock.ask.ask("q1")
    _wait(dock)
    assert "No answer" in dock.ask.transcript() and "busy" in dock.ask.transcript()
    dock.ask.ask("q2")
    dock.ask.stop()
    assert not dock.ask.busy and "Stopped." in dock.ask.transcript()
    t0 = time.time()
    while time.time() - t0 < 1:                                 # a late reply is ignored
        QgsApplication.processEvents()
        time.sleep(0.02)
    assert "Because" not in dock.ask.transcript()
    dock.ask.ask("q3")
    _wait(dock)
    assert "Because of the rules." in dock.ask.transcript()
    assert len(CLIENT.requests[-1]["messages"]) == 1            # no trace of q1 or q2


def test_missing_key_asks_for_one_then_sends_the_question(dock, monkeypatch):
    from hcd_qgis import assistant_key

    dock.wizard.go_to("review")
    dock.ask.forget("review")
    dock.ask.helper = None
    monkeypatch.setattr(assistant_key, "api_key", lambda: (None, ""))
    n = len(CLIENT.requests)
    dock.ask.ask("Which zone first?")
    assert not dock.ask.key_box.isHidden() and len(CLIENT.requests) == n
    monkeypatch.setattr(assistant_key, "api_key", lambda: ("k", "QGIS auth database"))
    monkeypatch.setattr(assistant_key, "save_key", lambda k: True)
    dock.ask.key_box.save()
    _wait(dock)
    assert len(CLIENT.requests) == n + 1 and "Because" in dock.ask.transcript()


def test_folding_is_remembered(dock):
    from hcd_qgis.ask_panel import OPEN_KEY
    from qgis.PyQt.QtCore import QSettings

    dock.wizard.go_to("rules")
    dock.ask.fold.setChecked(False)
    assert dock.ask.body.isHidden() and QSettings().value(OPEN_KEY) == "false"
    dock.ask.fold.setChecked(True)
    assert not dock.ask.body.isHidden()
