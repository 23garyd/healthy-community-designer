"""Background work.

``run()`` executes off the GUI thread, so it does **pure computation only**: every file
read happens before the task starts and every file write happens in ``finished()`` (GUI
thread). Reading/writing GeoPackages from a worker while QGIS's own OGR provider has the
same files open is a known source of hard crashes on macOS, so we never do it.
"""
from __future__ import annotations

import json
import os
import time
import traceback

from qgis.core import QgsTask

from .qgis_io import StudyContext


def search_zones(ctx: StudyContext, suit_spec: tuple, params, progress=None):
    """The zone search, pure computation (no file I/O, no QGIS objects): suitability at
    ``params.threshold`` → delineated zones. → (suitable polygons, ZoneResult).

    Shared by the dock's search task and the design assistant's search-settings dry run
    (decision 0015)."""
    from hcd_core.engine.zoning import (
        delineate_zones,
        suitability_from_polygons,
        suitability_from_raster,
    )

    kind, thr = suit_spec[0], params.threshold
    # a community only needs the suitability around it (scores are still
    # normalised over the whole surface — decision 0011)
    within = ctx.area_geom().buffer(50) if ctx.is_community else None
    if kind == "raster":
        suit = suitability_from_raster(suit_spec[1], thr, ctx.crs, within=within)
    else:
        _, g, field = suit_spec
        suit = suitability_from_polygons(g, thr, ctx.crs, field or "score", within=within)
    if progress is not None and not progress(30):
        return suit, None
    L = ctx.layers
    result = delineate_zones(suit, L["parcels"], L.get("buildings"), L.get("parks"), ctx.crs,
                             params, study_area=ctx.study_area_wgs84)
    return suit, result


class DelineateTask(QgsTask):
    """suit_spec is one of
        ("raster", Raster)                      — already read on the GUI thread
        ("polygons_gdf", GeoDataFrame, score_field)
    """

    def __init__(self, ctx: StudyContext, suit_spec: tuple, params, out_dir: str, on_done):
        super().__init__("Healthy Community Designer: searching for greenspace zones")
        self.ctx, self.suit_spec = ctx, suit_spec
        self.params, self.out_dir, self.on_done = params, out_dir, on_done
        self.result = None
        self.suitable = None
        self.impact = None
        self.out_path = None
        self.error = None
        self.elapsed = 0.0

    def run(self) -> bool:  # worker thread — no file I/O, no QGIS objects
        t0 = time.time()
        try:
            ctx = self.ctx

            def progress(x):
                self.setProgress(x)
                return not self.isCanceled()

            self.suitable, self.result = search_zones(ctx, self.suit_spec, self.params,
                                                      progress)
            if self.result is None or self.isCanceled():
                return False
            self.setProgress(80)
            L = ctx.layers

            sa = ctx.known_study_area
            if sa is not None and "demographics" in L:
                from hcd_core.engine.zoning.impact import access_before_after

                self.impact = access_before_after(L["parks"], self.result.zones,
                                                  L["demographics"], sa)
            self.elapsed = time.time() - t0
            self.setProgress(95)
            return True
        except Exception:  # noqa: BLE001 — surfaced in the dock, full trace in the log panel
            self.error = traceback.format_exc()
            return False

    def write_outputs(self) -> None:
        """GUI thread: save the run so it can be loaded as an editable layer."""
        stamp = time.strftime("%Y%m%d_%H%M%S")
        self.out_path = os.path.join(self.out_dir, f"zones_{stamp}.gpkg")
        self.result.zones.to_file(self.out_path, layer="zones", driver="GPKG")
        with open(self.out_path.replace(".gpkg", ".json"), "w", encoding="utf-8") as f:
            sa = self.ctx.known_study_area
            json.dump({"summary": self.result.summary, "access": self.impact,
                       "package": self.ctx.package,
                       "study_area": {"key": getattr(sa, "key", None),
                                      "label": getattr(sa, "label", None),
                                      "parent": getattr(sa, "parent", None)}},
                      f, indent=2, default=str)

    def finished(self, ok: bool) -> None:  # GUI thread
        cb, self.on_done = self.on_done, None
        if cb is not None:
            cb(self, ok)
