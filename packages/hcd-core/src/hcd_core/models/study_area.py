"""Study area: the unit every provider fetches against.

A study area is a circle (centre + radius) in WGS84 plus the metre-based CRS used for
all areas, buffers and distances in that locale. It also carries the backend selectors
providers need (parcel backend, state/county FIPS) so no provider has to guess.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from functools import cached_property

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

    @cached_property
    def polygon(self) -> BaseGeometry:
        """Circular study area in WGS84, buffered accurately in metres."""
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
