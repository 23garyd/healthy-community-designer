"""DockSettings — pure Python, runs without QGIS."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "packages" / "hcd-qgis"))
sys.path.insert(0, str(ROOT / "packages" / "hcd-core" / "src"))

from hcd_qgis.settings import DEFAULTS, DockSettings


def test_defaults_match_engine_where_the_dock_does_not_override():
    from hcd_core.engine.zoning import ZoneParams

    p, e = DEFAULTS.zone_params(), ZoneParams()
    for k in ("building_setback_m", "road_setback_m", "smooth_m",
              "min_width_m", "min_compactness", "acquirable_only", "public_only"):
        assert getattr(p, k) == getattr(e, k), k
    assert p.absorb_gap_m == 0      # small-zone merge is off in the dock (decision 0016)
    assert p.min_zone_ha == 0.2 and p.target_ha is None


def test_round_trip_through_json():
    s = DockSettings(city_geoid="3673000", scope="tracts", tracts=("003000", "003900"),
                     community_name="Near Westside", districts=("R2", "R3"),
                     road_setback_m=5, target_mode="add_pct", target_value=10)
    back = DockSettings.from_dict(json.loads(json.dumps(s.to_dict())))
    assert back == s


def test_targets():
    assert DockSettings(target_mode="add_ha", target_value=4).target_ha(100) == 4
    assert DockSettings(target_mode="add_pct", target_value=10).target_ha(50) == 5
    assert DockSettings(target_mode="add_pct", target_value=10).target_ha(0) is None
    assert DockSettings().zone_params().target_ha is None


def test_old_or_unknown_keys_are_tolerated():
    s = DockSettings.from_dict({"threshold": 0.4, "colour": "red", "scope": "planet",
                                "target_mode": "?"})
    assert s.threshold == 0.4 and s.scope == "city" and s.target_mode == "all"
