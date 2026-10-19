"""Greenspace zone delineation (SOW v0.2 core).

suitability (raster or polygons) ∩ eligible land (zoning + acquirability)
  − constraints (buildings + setback, existing parks)
  → cleaned zone polygons → validation gate → ranked proposal.

The suitability surface is an *input*: Prof. Xun's scoring project supplies it. Until
it does, ``hcd_core.engine.zoning.placeholder`` builds a clearly-labelled stand-in.
"""
from hcd_core.engine.zoning.delineate import (
    ZONE_COLUMNS,
    ZoneParams,
    ZoneResult,
    delineate_zones,
    select_to_target,
    validate_zones,
)
from hcd_core.engine.zoning.suitability import (
    read_suitability_raster,
    suitability_from_polygons,
    suitability_from_raster,
)

__all__ = [
    "ZONE_COLUMNS",
    "ZoneParams",
    "ZoneResult",
    "delineate_zones",
    "read_suitability_raster",
    "select_to_target",
    "suitability_from_polygons",
    "suitability_from_raster",
    "validate_zones",
]
