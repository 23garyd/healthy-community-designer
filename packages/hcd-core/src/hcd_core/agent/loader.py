"""Build a DesignWorkspace straight from a study package, outside QGIS (scripts, evals).

Inside QGIS the dock already holds the layers and the last zone search; it builds the
workspace from those instead (``hcd_qgis.agent_panel``).
"""
from __future__ import annotations

import os

import geopandas as gpd

from hcd_core.agent.workspace import DesignWorkspace
from hcd_core.engine.zoning import (
    ZoneParams,
    delineate_zones,
    read_suitability_raster,
    suitability_from_polygons,
    suitability_from_raster,
)

#: the dock's defaults (hcd_qgis.settings.DockSettings)
DOCK_PARAMS = ZoneParams(threshold=0.30, min_zone_ha=0.2)


def load_workspace(package: str, community: str | None = "syracuse_near_westside",
                   params: ZoneParams | None = None) -> DesignWorkspace:
    """Read ``package``; cut it to a community preset (or ``None`` for the whole city);
    run the zone search with ``params`` so candidate zones exist; wrap it all up."""
    import pyogrio

    from hcd_core.data.subset import subset_layers
    from hcd_core.models.community import PRESETS, census_tracts, community_from_tracts
    from hcd_core.models.study_area import KNOWN_AREAS

    p = params or DOCK_PARAMS
    names = [n for n, _ in pyogrio.list_layers(package)]
    L = {n: gpd.read_file(package, layer=n) for n in names}
    key = str(L["study_area"]["key"].iloc[0]) if "study_area" in L else None
    city = KNOWN_AREAS[key]
    crs = L["parcels"].crs.to_string()
    area = city
    if community:
        pre = PRESETS[community]
        tracts = census_tracts(L["demographics"], city.polygon, crs)
        area = community_from_tracts(city, tracts, pre.tracts, label=pre.label)
        L = subset_layers(L, area)
    inside = gpd.GeoSeries([area.polygon], crs="EPSG:4326").to_crs(crs).iloc[0]
    tif = os.path.splitext(package)[0] + "_suitability.tif"
    raster = read_suitability_raster(tif) if os.path.exists(tif) else None

    def search(q: ZoneParams):
        """The zone search with settings ``q`` (also used for settings proposals)."""
        if raster is not None:
            suit = suitability_from_raster(raster, q.threshold, crs, within=inside.buffer(50))
        else:
            suit = suitability_from_polygons(L["suitability_polygons"], q.threshold, crs,
                                             within=inside.buffer(50))
        return delineate_zones(suit, L["parcels"], L.get("buildings"), L.get("parks"), crs,
                               q, study_area=area.polygon).zones

    return DesignWorkspace(L, area, zones=search(p), params=p, search=search)
