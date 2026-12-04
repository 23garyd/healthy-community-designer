"""Headless smoke test of the dock wizard on the real Syracuse study package.

Needs PyQGIS (skipped otherwise — CI has no QGIS) and ``data/samples/syracuse_city.gpkg``
(not in git; build it with scripts/fetch_city_sample.py + make_sample_data.py).

    QT_QPA_PLATFORM=offscreen python -m pytest packages/hcd-qgis/tests -q -s
    HCD_SHOTS=/tmp/shots ... also saves a PNG of every wizard page
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("qgis.core")
pytest.importorskip("mock")  # qgis.testing.mocked needs it

ROOT = Path(__file__).resolve().parents[3]
PKG = ROOT / "data" / "samples" / "syracuse_city.gpkg"
if not PKG.exists():
    pytest.skip("citywide Syracuse study package not built", allow_module_level=True)

sys.path.insert(0, str(ROOT / "packages" / "hcd-qgis"))
sys.path.insert(0, str(ROOT / "packages" / "hcd-core" / "src"))

from qgis.testing import start_app

APP = start_app()

from qgis.core import QgsApplication, QgsProject, QgsVectorLayer
from qgis.testing.mocked import get_iface

SHOTS = os.environ.get("HCD_SHOTS")


def _wait(dock, timeout=300):
    t0 = time.time()
    while dock._task is not None and time.time() - t0 < timeout:
        QgsApplication.processEvents()
        time.sleep(0.05)
    assert dock._task is None, "search did not finish"


def _shot(dock, name):
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        QgsApplication.processEvents()
        dock.grab().save(str(Path(SHOTS) / f"{name}.png"))


def _errors(iface):
    return [c.args[1] for c in iface.messageBar().pushMessage.call_args_list
            if len(c.args) > 1 and c.kwargs.get("level") is not None
            and "Critical" in str(c.kwargs.get("level"))]


@pytest.fixture(scope="module")
def dock():
    from hcd_qgis.dock import HcdDock

    QgsProject.instance().clear()
    iface = get_iface()
    d = HcdDock(iface)
    d.resize(420, 900)
    d.show()
    d.basemap_chk.setChecked(False)  # no network in tests
    yield d
    d.cleanup()
    d.deleteLater()


def test_wizard_pages_and_gates(dock):
    w = dock.wizard
    assert [p.key for p in w.pages] == ["city", "area", "data", "suit", "land", "rules",
                                        "search", "review", "assist"]
    assert w.index == 0 and dock._selected_city().name == "Syracuse"
    assert not w.back_btn.isEnabled()
    _shot(dock, "1_city")
    w.next()                                  # loads the city
    assert dock.ctx is not None and w.current.key == "area"
    assert not dock.ctx.is_community and len(dock.tract_tbl.rowCount() * [0]) > 40
    assert dock._tracts_layer is not None
    # community without tracts → Next is blocked with a reason
    dock.comm_rb.setChecked(True)
    assert dock.preset_combo.currentText() == "Near Westside"
    assert sorted(dock._checked_tracts()) == ["003000", "003900", "004000"]
    assert dock._tracts_layer.selectedFeatureCount() == 3
    _shot(dock, "2_area_near_westside")
    dock._set_tracts(())
    assert w.next_btn.isEnabled() is False and "tract" in w.hint.text()
    dock.preset_combo.setCurrentIndex(0)
    dock._on_preset_chosen()
    assert w.next_btn.isEnabled()


def test_near_westside_search(dock):
    w = dock.wizard
    w.next()                                  # applies the community
    assert dock.ctx.is_community and "Near Westside" in dock.ctx.known_study_area.label
    assert 1000 < len(dock.ctx.layers["parcels"]) < 3000
    assert dock._community_layer is not None
    _shot(dock, "3_data")
    w.next()
    _shot(dock, "4_suitability")
    assert w.current.key == "suit" and w.next_btn.isEnabled()
    w.next()
    _shot(dock, "5_land")
    # district parcel counts are for the community now
    counts = sum(int(dock.district_list.item(r, 2).text().replace(",", ""))
                 for r in range(dock.district_list.rowCount()))
    assert counts <= len(dock.ctx.layers["parcels"])
    dock._check_districts(())
    assert not w.next_btn.isEnabled()
    dock._check_districts(None)
    w.next()
    _shot(dock, "6_rules")
    w.next()
    assert w.current.key == "search" and not w.next_btn.isEnabled()
    assert "Near Westside" in dock.settings_lbl.text()
    _shot(dock, "7_search")
    t0 = time.time()
    dock.run()
    _wait(dock)
    elapsed = time.time() - t0
    assert not _errors(dock.iface), _errors(dock.iface)
    assert w.current.key == "review"
    s = dock.last_task.result.summary
    print(f"\nNear Westside: {s['n_proposed']} proposed, {s['proposed_ha']} ha, "
          f"{s['n_rejected']} rejected, {elapsed:.1f} s")
    assert s["n_proposed"] > 0
    z = dock.last_task.result.zones
    import geopandas as gpd

    area = gpd.GeoSeries([dock.ctx.study_area_wgs84], crs="EPSG:4326").to_crs(
        dock.ctx.crs).iloc[0].buffer(1.0)
    assert z[z.status == "proposed"].within(area).all()
    assert "Near Westside" in dock.summary.text()
    assert "Park within 400 m of home" in dock.summary.text()
    imp = dock.last_task.impact
    assert imp["park_ha_within_400m_after"] > imp["park_ha_within_400m_before"]
    assert imp["residents_gaining_park_area"] > 0
    assert dock.table.rowCount() >= s["n_proposed"]
    _shot(dock, "8_review")


def test_revalidate_and_export(dock, tmp_path, monkeypatch):
    dock.revalidate()
    assert not _errors(dock.iface)
    from qgis.PyQt.QtWidgets import QFileDialog

    out = tmp_path / "nws.gpkg"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(out), ""))
    dock.export()
    import json

    meta = json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))
    assert meta["study_area"]["tracts"] == ["003000", "003900", "004000"]
    assert meta["settings"]["road_setback_m"] == dock.road_setback.value()
    assert meta["settings"]["tracts"] == ["003000", "003900", "004000"]
    assert meta["study_area"]["parent"] == "syracuse_city"


def test_back_to_whole_city_clears_results(dock):
    w = dock.wizard
    w.go(w.index_of("area"))
    dock.whole_rb.setChecked(True)
    w.next()
    assert not dock.ctx.is_community and dock.last_task is None
    assert dock._community_layer is None
    w.go_to("search")
    assert not w.next_btn.isEnabled()        # must search again


def test_boundary_layer_community(dock):
    """A neighbourhood outline from any polygon layer (here: two tracts' outline)."""
    w = dock.wizard
    w.go(w.index_of("area"))
    dock.comm_rb.setChecked(True)
    lyr = dock._tracts_layer
    lyr.selectByExpression("\"tract\" IN ('003000')")
    dock.bound_combo.setLayer(lyr)
    dock._use_boundary_layer()
    assert dock._custom_area is not None and dock._checked_tracts() == []
    assert w.next_btn.isEnabled()
    dock.comm_name.setText("Tract 30 outline")
    w.next()
    assert dock.ctx.is_community and "Tract 30 outline" in dock.ctx.known_study_area.label
    assert 0.5 < dock.ctx.known_study_area.area_km2 < 1.0
    # picking a tract on the map switches back to tracts mode
    w.go(w.index_of("area"))
    feat = next(lyr.getFeatures("\"tract\" = '003900'"))
    dock._on_tract_picked(feat)
    assert dock._custom_area is None and dock._checked_tracts() == ["003900"]


def test_plugin_reload_cleanup(dock):
    dock.pick_btn.setChecked(True)
    assert dock.iface.mapCanvas().mapTool() is dock._pick_tool
    dock.wizard.go(dock.wizard.index_of("data"))
    assert dock.iface.mapCanvas().mapTool() is not dock._pick_tool  # handed back
    assert isinstance(dock._tracts_layer, QgsVectorLayer)


def test_settings_round_trip_through_the_pages(dock):
    """apply_settings(settings()) is the identity, and settings drive the search."""
    from hcd_qgis.settings import DockSettings

    before = dock.settings()
    changed = DockSettings.from_dict({**before.to_dict(), "threshold": 0.45,
                                      "road_setback_m": 6.0, "absorb_gap_m": 0.0,
                                      "public_only": True, "target_mode": "add_ha",
                                      "target_value": 1.5})
    dock.apply_settings(changed)
    assert dock.settings() == changed
    p = dock.params()
    assert (p.threshold, p.road_setback_m, p.absorb_gap_m, p.target_ha) == (0.45, 6.0, 0.0,
                                                                              1.5)
    dock.apply_settings(before)
    assert dock.settings() == before
