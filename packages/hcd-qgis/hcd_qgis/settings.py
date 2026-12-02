"""Everything the user chooses in the dock, in one object.

The wizard pages are only views of it: ``HcdDock.settings()`` reads the widgets into a
``DockSettings`` and ``HcdDock.apply_settings()`` writes one back. The search, the
settings summary and the export read *only* this object. Moving a control to another
page touches the widget code and nothing else, and every export carries the exact
settings, so a run can be repeated.

Pure Python — no Qt, no QGIS — so it can be tested anywhere. Defaults here are the
dock's defaults.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, fields

TARGET_MODES = ("all", "add_ha", "add_pct")
SCOPES = ("city", "tracts", "boundary")


@dataclass
class DockSettings:
    # study area
    city_geoid: str | None = None
    scope: str = "city"                      # see SCOPES
    tracts: tuple[str, ...] = ()
    community_name: str = ""
    # suitability
    suitability_layer: str | None = None     # layer name (layer ids change per project)
    score_field: str | None = None
    threshold: float = 0.30
    # eligible land
    districts: tuple[str, ...] | None = None  # None = every district
    acquirable_only: bool = True
    public_only: bool = False
    exclude_existing_parks: bool = True
    # zone rules (the validation gate)
    min_zone_ha: float = 0.2
    min_width_m: float = 15.0
    building_setback_m: float = 3.0
    road_setback_m: float = 3.0
    absorb_gap_m: float = 0.0      # small-zone merge: off in v0.1 (decision 0016)
    smooth_m: float = 4.0
    min_compactness: float = 0.15
    # target
    target_mode: str = "all"                 # see TARGET_MODES
    target_value: float = 3.0

    def target_ha(self, baseline_park_ha: float | None) -> float | None:
        if self.target_mode == "add_ha":
            return self.target_value
        if self.target_mode == "add_pct":
            return baseline_park_ha * self.target_value / 100 if baseline_park_ha else None
        return None

    def zone_params(self, baseline_park_ha: float | None = None):
        from hcd_core.engine.zoning import ZoneParams

        return ZoneParams(
            threshold=self.threshold,
            eligible_districts=self.districts,
            acquirable_only=self.acquirable_only,
            public_only=self.public_only,
            exclude_existing_parks=self.exclude_existing_parks,
            building_setback_m=self.building_setback_m,
            road_setback_m=self.road_setback_m,
            absorb_gap_m=self.absorb_gap_m,
            smooth_m=self.smooth_m,
            min_zone_ha=self.min_zone_ha,
            min_width_m=self.min_width_m,
            min_compactness=self.min_compactness,
            target_ha=self.target_ha(baseline_park_ha),
        )

    def to_dict(self) -> dict:
        d = asdict(self)
        d["tracts"] = list(self.tracts)
        d["districts"] = None if self.districts is None else list(self.districts)
        return d

    @classmethod
    def from_dict(cls, d: dict) -> DockSettings:
        """Unknown keys are ignored and missing ones take the defaults, so settings saved
        by an older or newer version still load."""
        known = {f.name for f in fields(cls)}
        kw = {k: v for k, v in (d or {}).items() if k in known}
        if "tracts" in kw:
            kw["tracts"] = tuple(str(t) for t in kw["tracts"] or ())
        if kw.get("districts") is not None:
            kw["districts"] = tuple(kw["districts"])
        if kw.get("scope") not in SCOPES:
            kw.pop("scope", None)
        if kw.get("target_mode") not in TARGET_MODES:
            kw.pop("target_mode", None)
        return cls(**kw)


DEFAULTS = DockSettings()
