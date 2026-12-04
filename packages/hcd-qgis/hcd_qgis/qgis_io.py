"""QGIS ⇄ GeoPandas plumbing and the study-package convention.

A *study package* is a GeoPackage with layers
    study_area, zoning_districts, parcels (with `zoning`), buildings, parks, demographics
and optionally `suitability_polygons`; a suitability raster may sit beside it as
``<stem>_suitability.tif``. ``scripts/make_sample_data.py`` builds the Syracuse one.
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass, field

import geopandas as gpd
import shapely

REQUIRED = ("parcels", "buildings", "parks")
OPTIONAL = ("study_area", "zoning_districts", "demographics", "suitability_polygons")


def repo_root() -> str:
    here = os.path.dirname(os.path.realpath(__file__))
    return os.path.normpath(os.path.join(here, "..", "..", ".."))


def sample_dirs() -> list[str]:
    """Where study packages may be, first match wins: ``HCD_SAMPLES_DIR``; inside the
    plugin (the release ZIP ships them — decision 0018); the repo's data/samples (dev)."""
    here = os.path.dirname(os.path.realpath(__file__))
    out = [os.environ.get("HCD_SAMPLES_DIR", ""), os.path.join(here, "data", "samples"),
           os.path.join(repo_root(), "data", "samples")]
    return [d for d in out if d]


def sample_package() -> str:
    """Syracuse within its city limits (decision 0009); the older Near Westside circle is
    a fallback."""
    dirs = sample_dirs()
    for name in ("syracuse_city.gpkg", "syracuse_nws.gpkg"):
        for d in dirs:
            if os.path.exists(os.path.join(d, name)):
                return os.path.join(d, name)
    return os.path.join(dirs[-1], "syracuse_city.gpkg")


def sibling_raster(package: str) -> str | None:
    p = os.path.splitext(package)[0] + "_suitability.tif"
    return p if os.path.exists(p) else None


def sibling_quality(package: str) -> list[dict]:
    """Rows of ``<stem>_quality.json`` written by make_sample_data.py (may be absent)."""
    import json

    p = os.path.splitext(package)[0] + "_quality.json"
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def sibling_zoning_codes(package: str) -> dict:
    """``<stem>_zoning_codes.json``: code → {name, class, summary}, plus source (may be
    absent — then the dock shows codes only)."""
    import json

    p = os.path.splitext(package)[0] + "_zoning_codes.json"
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def runs_dir() -> str:
    from qgis.core import QgsApplication

    d = os.path.join(QgsApplication.qgisSettingsDirPath(), "hcd_runs")
    os.makedirs(d, exist_ok=True)
    return d


def list_layers(package: str) -> list[str]:
    import pyogrio

    return [n for n, _ in pyogrio.list_layers(package)]


@dataclass
class StudyContext:
    """Everything one search runs on: the layers of a study package, cut to the current
    study area. ``city`` is the whole-city context a community was cut from (decision
    0011), so switching between the two needs no reload."""
    package: str
    crs: str
    layers: dict[str, gpd.GeoDataFrame] = field(default_factory=dict)
    study_area_key: str | None = None
    study_area_wgs84: object = None
    area: object = None              # hcd_core StudyArea (city, or a community of it)
    city: StudyContext | None = None
    _tracts: gpd.GeoDataFrame | None = field(default=None, repr=False)

    @property
    def districts(self) -> list[str]:
        p = self.layers.get("parcels")
        if p is None or "zoning" not in p:
            return []
        return sorted(v for v in p["zoning"].dropna().unique() if str(v).strip())

    @property
    def known_study_area(self):
        """The StudyArea searches and access figures use (the community, if one is set)."""
        if self.area is not None:
            return self.area
        from hcd_core.models.study_area import KNOWN_AREAS

        return KNOWN_AREAS.get(self.study_area_key or "")

    @property
    def is_community(self) -> bool:
        return self.city is not None

    @property
    def whole_city(self) -> StudyContext:
        return self.city or self

    def area_geom(self):
        """Study area in the analysis CRS (None if the package has none)."""
        if self.study_area_wgs84 is None:
            return None
        return gpd.GeoSeries([self.study_area_wgs84], crs="EPSG:4326").to_crs(self.crs).iloc[0]

    def tracts(self) -> gpd.GeoDataFrame | None:
        """Census tracts of the whole city (built once from its block groups)."""
        base = self.whole_city
        if base._tracts is None:
            dem = base.layers.get("demographics")
            if dem is None or base.study_area_wgs84 is None:
                return None
            from hcd_core.models.community import census_tracts

            base._tracts = census_tracts(dem, base.study_area_wgs84, base.crs)
        return base._tracts

    def subset(self, area) -> StudyContext:
        """A context for ``area`` (a StudyArea cut from this city); ``None`` → whole city."""
        base = self.whole_city
        if area is None or area.key == base.study_area_key:
            return base
        from hcd_core.data.subset import subset_layers

        return StudyContext(package=base.package, crs=base.crs,
                            layers=subset_layers(base.layers, area),
                            study_area_key=area.key, study_area_wgs84=area.polygon,
                            area=area, city=base)


def load_context(package: str) -> StudyContext:
    """Read every layer of a study package (thread-safe: no QGIS objects)."""
    names = set(list_layers(package))
    missing = [n for n in REQUIRED if n not in names]
    if missing:
        raise ValueError(f"{os.path.basename(package)} is missing layers: {', '.join(missing)}")
    layers = {n: gpd.read_file(package, layer=n) for n in (*REQUIRED, *OPTIONAL) if n in names}
    crs = layers["parcels"].crs
    if crs is None or not crs.is_projected:
        raise ValueError("parcels must be in a projected (metre) CRS")
    ctx = StudyContext(package=package, crs=crs.to_string(), layers=layers)
    sa = layers.get("study_area")
    if sa is not None and len(sa):
        ctx.study_area_key = str(sa["key"].iloc[0]) if "key" in sa else None
        ctx.study_area_wgs84 = sa.to_crs("EPSG:4326").geometry.iloc[0]
        from hcd_core.models.study_area import KNOWN_AREAS

        ctx.area = KNOWN_AREAS.get(ctx.study_area_key or "")
    return ctx


# --------------------------------------------------------------------- conversions
def py(v):
    """QVariant/NULL/numpy → plain Python."""
    try:
        from qgis.PyQt.QtCore import QVariant

        if isinstance(v, QVariant):
            return None if v.isNull() else v.value()
    except ImportError:
        pass
    if v is None:
        return None
    if hasattr(v, "item"):
        v = v.item()
    if isinstance(v, float) and math.isnan(v):
        return None
    try:
        import pandas as pd

        if v is pd.NA:
            return None
    except ImportError:
        pass
    return v


def layer_to_gdf(layer) -> gpd.GeoDataFrame:
    """Any QgsVectorLayer → GeoDataFrame indexed by feature id. Main thread only."""
    names = [f.name() for f in layer.fields()]
    rows, geoms, ids = [], [], []
    for f in layer.getFeatures():
        ids.append(f.id())
        rows.append({n: py(v) for n, v in zip(names, f.attributes(), strict=False)})
        g = f.geometry()
        geoms.append(shapely.from_wkb(bytes(g.asWkb())) if g and not g.isNull() else None)
    crs = layer.crs().authid() or layer.crs().toWkt()
    gdf = gpd.GeoDataFrame(rows, geometry=geoms, crs=crs, index=ids)
    return gdf.drop(columns=[c for c in ("fid",) if c in gdf.columns])


def ogr_source(layer) -> tuple[str, str | None] | None:
    """(path, layername) for file-backed OGR layers, else None."""
    if layer.providerType() != "ogr":
        return None
    src = layer.source()
    path, _, rest = src.partition("|")
    lname = None
    for part in rest.split("|"):
        if part.startswith("layername="):
            lname = part.split("=", 1)[1]
    return path, lname
