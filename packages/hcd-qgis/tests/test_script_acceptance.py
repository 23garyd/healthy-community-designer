"""Acceptance check for the scripting tool (decision 0016): every kind of proposal and
every kind of revision, on the real Near Westside data, run with QGIS's **own**
Processing (not the GeoPandas stand-in), draws the same land as HCD.

    QT_QPA_PLATFORM=offscreen python -m pytest packages/hcd-qgis/tests/test_script_acceptance.py -q
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("qgis.core")

ROOT = Path(__file__).resolve().parents[3]
PKG = ROOT / "data" / "samples" / "syracuse_city.gpkg"
if not PKG.exists():
    pytest.skip("citywide Syracuse study package not built", allow_module_level=True)
sys.path.insert(0, str(ROOT / "packages" / "hcd-core" / "src"))

from qgis.testing import start_app

APP = start_app()

import shapely
from qgis.core import QgsGeometry, QgsProject


@pytest.fixture(scope="module")
def ws():
    from hcd_core.agent.loader import load_workspace

    return load_workspace(str(PKG))


def _qgis_run(ws, pid, tmp_path):
    """Write the inputs, run the script in QGIS, → (QGIS geometry, HCD geometry)."""
    from hcd_core.agent.script import export_inputs, proposal_script

    inputs = str(tmp_path / f"{pid}_inputs.gpkg")
    export_inputs(ws, [pid], inputs)
    text = proposal_script(ws, [pid], inputs)
    before = set(QgsProject.instance().mapLayers())
    exec(compile(text, f"HCD script {pid}", "exec"),  # noqa: S102
         {"__name__": "__main__", "print": lambda *a, **k: None})
    new = [lyr for lid, lyr in QgsProject.instance().mapLayers().items() if lid not in before]
    assert len(new) == 1, f"{pid}: the script added {len(new)} layers"
    geoms = [f.geometry() for f in new[0].getFeatures() if not f.geometry().isEmpty()]
    got = shapely.from_wkb(bytes(QgsGeometry.unaryUnion(geoms).asWkb())) if geoms else None
    QgsProject.instance().removeMapLayer(new[0].id())
    return got, ws.proposals[pid].geometry


def _assert_same(ws, pid, tmp_path):
    got, want = _qgis_run(ws, pid, tmp_path)
    assert want is not None and not want.is_empty, f"{pid} has no land"
    assert got is not None, f"{pid}: QGIS drew nothing"
    diff = got.symmetric_difference(want).area
    assert diff <= max(2.0, 0.005 * want.area), (pid, got.area, want.area, diff)


def _park(ws, name):
    return ws.parks.index[ws.parks["name"].str.contains(name, na=False)][0]


def _growable(ws, d=20):
    """Parks that can grow by ``d`` m here (expansion proposals with land)."""
    out = []
    for pid in ws.parks.index:
        pr = ws.expand_park(pid, d)
        if pr.geometry is not None and pr.valid:
            out.append(pr.proposal_id)
        else:
            ws.withdraw(pr.proposal_id)
        if len(out) >= 2:
            break
    return out


def test_expansion(ws, tmp_path):
    a = ws.expand_park(_park(ws, "Jubilee"), 20)
    _assert_same(ws, a.proposal_id, tmp_path)


def test_new_park_from_each_valid_zone(ws, tmp_path):
    zs = list(ws.zones.index[ws.zones["valid"].astype(bool)])
    assert zs, "no valid zones on the Near Westside"
    for z in zs:
        pr = ws.new_park_from_zone(z)
        _assert_same(ws, pr.proposal_id, tmp_path)


def test_new_park_from_parcels(ws, tmp_path):
    z = ws.zones.index[ws.zones["valid"].astype(bool)][0]
    ids = [r["parcel_id"] for r in ws.parcel_rows(ws.zones.geometry.loc[z])][:3]
    pr = ws.new_park_from_parcels(ids)
    if pr.geometry is None:
        pytest.skip("those parcels leave no land")
    _assert_same(ws, pr.proposal_id, tmp_path)


def _big_zone(ws):
    v = ws.zones[ws.zones["valid"].astype(bool)]
    return v.geometry.area.idxmax()


def test_merge(ws, tmp_path):
    """Two parks built from neighbouring parcels of one zone, merged."""
    z = _big_zone(ws)
    rows = ws.parcel_rows(ws.zones.geometry.loc[z])
    rows.sort(key=lambda r: -r.get("used_m2", 0))
    a = ws.new_park_from_parcels([rows[0]["parcel_id"]])
    b = next((ws.new_park_from_parcels([r["parcel_id"]]) for r in rows[1:]
              if ws.geom_of(r["parcel_id"]).distance(ws.geom_of(rows[0]["parcel_id"])) < 1),
             None)
    if b is None or a.geometry is None or b.geometry is None:
        pytest.skip("no two neighbouring parcels with land")
    m = ws.merge_zones([a.proposal_id, b.proposal_id], gap_m=10)
    if m.geometry is None:
        pytest.skip("the two parcel parks cannot be merged")
    _assert_same(ws, m.proposal_id, tmp_path)


def test_revise_distance(ws, tmp_path):
    a = ws.expand_park(_park(ws, "Jubilee"), 25)
    r = ws.revise(a.proposal_id, distance_m=12)
    _assert_same(ws, r.proposal_id, tmp_path)


@pytest.mark.parametrize("kind", ["shrink", "street_setback", "remove_parcel"])
def test_revise_zone_park(ws, tmp_path, kind):
    from hcd_core.agent.workspace import street_of

    a = ws.new_park_from_zone(_big_zone(ws))
    pid = a.proposal_id
    if kind == "shrink":
        r = ws.revise(pid, shrink_m=2)
    elif kind == "street_setback":
        street = next((street_of(x.get("address")) for x in a.parcels
                       if street_of(x.get("address"))), None)
        assert street, "the zone park has no addressed street"
        r = ws.revise(pid, setback_from=[{"feature": street, "distance_m": 4}])
    else:
        assert len(a.parcels) >= 2
        r = ws.revise(pid, remove_parcels=[a.parcels[0]["parcel_id"]])
    assert r.geometry is not None, f"{kind}: nothing left"
    _assert_same(ws, r.proposal_id, tmp_path)


EDITS = {
    "side in": {"op": "move_side", "sides": ["S1"], "direction": "in", "distance_m": 5},
    "side out": {"op": "move_side", "sides": ["S1"], "direction": "out", "distance_m": 5},
    "resize": {"op": "resize", "change_pct": -25},
    "straighten": {"op": "straighten"},
    "turn": [{"op": "rotate", "degrees_clockwise": 15}, {"op": "shift", "direction": "west",
                                                        "distance_m": 4}],
    "split": [{"op": "straighten"}, {"op": "split", "shares": [2, 1], "gap_m": 3}],
}


@pytest.mark.parametrize("kind", list(EDITS))
def test_shape_edits(ws, tmp_path, kind):
    """edit_geometry (decision 0020), redrawn by QGIS's own Processing."""
    for p in ws.edit_geometry(_big_zone(ws), EDITS[kind]):
        _assert_same(ws, p.proposal_id, tmp_path)
