"""Study area: the unit every provider fetches against.

A study area is either a circle (centre + radius) or an administrative boundary (e.g. a
city's limits, decision 0009) in WGS84, plus the metre-based CRS used for all areas,
buffers and distances in that locale. It also carries the backend selectors
providers need (parcel backend, state/county FIPS) so no provider has to guess.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from functools import cached_property
from pathlib import Path

import geopandas as gpd
import shapely
from shapely.geometry.base import BaseGeometry


@dataclass(frozen=True)
class StudyArea:
    key: str
    label: str
    lon: float
    lat: float
    radius_m: float
    analysis_crs: str  # metre-based projected CRS for this locale
    state_fips: str
    county_fips: str
    parcel_backend: str  # "massgis" | "nys"
    parcel_filter: dict = field(default_factory=dict, hash=False, compare=False)
    aliases: tuple[str, ...] = ()
    #: GeoJSON file (WGS84) with the study boundary; when set it replaces the circle.
    #: Relative paths resolve against ``hcd_core/models/boundaries``.
    boundary_file: str | None = None
    #: Boundary given directly (WGS84) — a community made of census tracts or drawn by the
    #: user (decision 0011). Takes precedence over ``boundary_file``.
    boundary_geom: BaseGeometry | None = field(default=None, hash=False, compare=False,
                                               repr=False)
    #: Key of the study area this one was cut from (a community's city), if any.
    parent: str | None = None

    @cached_property
    def boundary(self) -> BaseGeometry | None:
        if self.boundary_geom is not None:
            return self.boundary_geom
        if not self.boundary_file:
            return None
        p = Path(self.boundary_file)
        if not p.is_absolute():
            p = Path(__file__).parent / "boundaries" / p
        return gpd.read_file(p).to_crs("EPSG:4326").union_all()

    @cached_property
    def polygon(self) -> BaseGeometry:
        """Study area in WGS84: the boundary if one is set, else the circle (buffered
        accurately in metres)."""
        if self.boundary is not None:
            return self.boundary
        pt = gpd.GeoSeries([shapely.Point(self.lon, self.lat)], crs="EPSG:4326")
        return pt.to_crs(self.analysis_crs).buffer(self.radius_m, 64).to_crs("EPSG:4326").iloc[0]

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        """(xmin, ymin, xmax, ymax) in WGS84."""
        return tuple(self.polygon.bounds)  # type: ignore[return-value]

    def buffered_polygon(self, margin_m: float) -> BaseGeometry:
        """Study circle grown by ``margin_m`` — for layers whose influence crosses the
        boundary (a park 300 m outside the circle still serves residents inside it)."""
        if margin_m <= 0:
            return self.polygon
        if self.boundary is not None:
            return (gpd.GeoSeries([self.boundary], crs="EPSG:4326").to_crs(self.analysis_crs)
                    .buffer(margin_m).to_crs("EPSG:4326").iloc[0])
        pt = gpd.GeoSeries([shapely.Point(self.lon, self.lat)], crs="EPSG:4326")
        return (pt.to_crs(self.analysis_crs).buffer(self.radius_m + margin_m, 64)
                .to_crs("EPSG:4326").iloc[0])

    @property
    def area_km2(self) -> float:
        return float(
            gpd.GeoSeries([self.polygon], crs="EPSG:4326").to_crs(self.analysis_crs).area.iloc[0]
            / 1e6
        )

    @property
    def fingerprint(self) -> str:
        """Stable hash of everything that changes what a provider would fetch."""
        d = asdict(self)
        d.pop("label", None)
        d.pop("aliases", None)
        has_geom = d.pop("boundary_geom", None) is not None
        if d.get("parent") is None:
            d.pop("parent", None)  # keeps pre-0011 cache keys stable
        if d.get("boundary_file") is None and not has_geom:
            d.pop("boundary_file", None)  # keeps pre-0009 cache keys stable
        else:
            d["boundary_file"] = hashlib.sha1(self.polygon.wkb).hexdigest()[:12]
        return hashlib.sha1(json.dumps(d, sort_keys=True).encode()).hexdigest()[:12]


# Year 1 pilot = syracuse_ny; M6 validation site = springfield_ma (decision 0008).
# Coordinates and selectors verified in spike 001.
KNOWN_AREAS: dict[str, StudyArea] = {
    "springfield_ma": StudyArea(
        key="springfield_ma",
        label="Springfield, MA — North End (Brightwood / Memorial Square)",
        lon=-72.5975,
        lat=42.1265,
        radius_m=1200,
        analysis_crs="EPSG:26986",  # NAD83 / Massachusetts Mainland
        state_fips="25",
        county_fips="013",  # Hampden
        parcel_backend="massgis",
        parcel_filter={"town_id": 281},
        aliases=("springfield", "springfield ma", "springfield, ma", "north end",
                 "brightwood", "memorial square"),
    ),
    "syracuse_ny": StudyArea(
        key="syracuse_ny",
        label="Syracuse, NY — Near Westside / Southwest",
        lon=-76.1670,
        lat=43.0405,
        radius_m=1200,
        analysis_crs="EPSG:26918",  # NAD83 / UTM 18N
        state_fips="36",
        county_fips="067",  # Onondaga
        parcel_backend="nys",
        parcel_filter={"county_name": "Onondaga"},
        aliases=("syracuse", "syracuse ny", "syracuse, ny", "near westside"),
    ),
    # Whole city (decision 0009): City of Syracuse City_Limits service, fetched 2026-10-18.
    # Centre = boundary centroid; radius = equal-area radius (display only).
    "syracuse_city": StudyArea(
        key="syracuse_city",
        label="Syracuse, NY — city limits",
        lon=-76.1437,
        lat=43.0407,
        radius_m=4597,
        analysis_crs="EPSG:26918",
        state_fips="36",
        county_fips="067",
        parcel_backend="nys",
        parcel_filter={"county_name": "Onondaga"},
        aliases=("syracuse city", "city of syracuse"),
        boundary_file="syracuse_ny_city.geojson",
    ),
}


def resolve_study_area(name: str) -> StudyArea:
    """Resolve a place name to a configured study area.

    M1 scope: the configured pilot sites only. Arbitrary geocoding is deliberately not
    done here — each study area needs a verified parcel backend, and guessing one is
    exactly the silent default SOW §4.1 principle 5 forbids.
    """
    q = " ".join(name.lower().replace("—", " ").split())
    for sa in KNOWN_AREAS.values():
        if q == sa.key or q in sa.aliases:
            return sa
    for sa in KNOWN_AREAS.values():
        if any(a in q for a in sa.aliases if len(a) > 6):
            return sa
    known = ", ".join(sorted(KNOWN_AREAS))
    raise KeyError(f"no configured study area matches {name!r}; known: {known}")
