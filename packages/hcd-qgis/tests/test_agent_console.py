"""Headless test of the design assistant inside QGIS (decision 0014).

Drives the dock to a Near Westside search, starts an assistant session on it and runs a
request through the real QgsTask path — with a scripted Claude, so no network. With
``HCD_LIVE=1`` and ``ANTHROPIC_API_KEY`` set, one extra test talks to the real API.

    QT_QPA_PLATFORM=offscreen python -m pytest packages/hcd-qgis/tests/test_agent_console.py -q -s
"""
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
PKG = ROOT / "data" / "samples" / "syracuse_city.gpkg"
if not PKG.exists():
    pytest.skip("citywide Syracuse study package not built", allow_module_level=True)

sys.path.insert(0, str(ROOT / "packages" / "hcd-qgis"))
sys.path.insert(0, str(ROOT / "packages" / "hcd-core" / "src"))

from qgis.testing import start_app

APP = start_app()

from qgis.core import QgsApplication, QgsProject
from qgis.testing.mocked import get_iface


def _pump(cond, timeout=120):
    t0 = time.time()
    while not cond() and time.time() - t0 < timeout:
        QgsApplication.processEvents()
        time.sleep(0.05)
    assert cond(), "timed out"


class Scripted:
    def __init__(self, turns):
        self.turns, self.requests, self.messages = list(turns), [], self

    def create(self, **kw):
        self.requests.append(kw)
        content = self.turns.pop(0)
        stop = "tool_use" if any(b.type == "tool_use" for b in content) else "end_turn"
        return SimpleNamespace(content=content, stop_reason=stop, usage=None)


def _use(i, name, inp):
    return SimpleNamespace(type="tool_use", id=i, name=name, input=inp)


@pytest.fixture(scope="module")
def dock():
    from hcd_qgis.dock import HcdDock

    QgsProject.instance().clear()
    d = HcdDock(get_iface())
    d.basemap_chk.setChecked(False)
    w = d.wizard
    w.next()                                   # load the city
    d.comm_rb.setChecked(True)                 # Near Westside preset
    for _ in range(5):                         # area → data → suit → land → rules → search
        w.next()
    assert w.current.key == "search"
    d.run()
    _pump(lambda: d._task is None, 300)
    assert d.zones_layer is not None
    yield d
    d.cleanup()
    d.deleteLater()


@pytest.fixture
def session(dock, monkeypatch, tmp_path):
    import hcd_core.agent as agent_pkg
    from hcd_qgis import agent_console

    monkeypatch.setattr(agent_console, "runs_dir", lambda: str(tmp_path))
    client = Scripted([])
    monkeypatch.setattr(agent_pkg, "make_client", lambda *a, **k: client)
    s = agent_console.AssistantSession(dock)
    s.client = client
    return s


def test_session_builds_from_the_dock(session):
    ws = session.ws
    assert "Near Westside" in ws.area.label
    assert ws.zones is not None and ws.zones["valid"].astype(bool).sum() > 0
    assert ws.baseline_ha() == pytest.approx(6.22, abs=0.05)


def test_ask_runs_in_a_task_and_draws_pending(session, capsys):
    zid = session.ws.zones.index[session.ws.zones["valid"].astype(bool)][0]
    session.client.turns = [
        [_use("t1", "propose_new_park", {"zone_id": zid})],
        [SimpleNamespace(type="text", text=f"Proposed A1 on {zid}.")],
    ]
    session.ask(f"Turn {zid} into a park")
    _pump(lambda: session._task is None)
    out = capsys.readouterr().out
    assert f"Proposed A1 on {zid}." in out and "hcd.apply" in out
    names = [lyr.name() for lyr in QgsProject.instance().mapLayers().values()]
    assert "HCD proposals" in names and "HCD design" in names     # created on first reply
    assert session.pending_layer.featureCount() == 1
    f = next(session.pending_layer.getFeatures())
    assert f["proposal_id"] == "A1" and f["status"] == "pending" and f["valid"] in (True, 1)
    assert session.design_layer.featureCount() == 0

    session.apply("A1")
    assert session.pending_layer.featureCount() == 0
    assert session.design_layer.featureCount() == 1
    assert session.ws.status()["applied_added_ha"] > 0.2
    path = session.save()
    assert os.path.exists(path) and os.path.exists(path.replace(".gpkg", "_replay.py"))
    with open(session.log_path, encoding="utf-8") as f:
        kinds = [json.loads(x)["kind"] for x in f]
    assert "tool" in kinds and "confirm" in kinds


@pytest.mark.skipif(not (os.environ.get("HCD_LIVE") and os.environ.get("ANTHROPIC_API_KEY")),
                    reason="live API test: set HCD_LIVE=1 and ANTHROPIC_API_KEY")
def test_live_expand_by_name(dock, monkeypatch, tmp_path):
    from hcd_qgis import agent_console

    monkeypatch.setattr(agent_console, "runs_dir", lambda: str(tmp_path))
    s = agent_console.AssistantSession(dock)
    r = s.ask("Expand Spirit of Jubilee Park by 15 m.", wait=True)
    assert r.new_proposals and s.pending_layer.featureCount() >= 1
    print("\n" + r.text)
