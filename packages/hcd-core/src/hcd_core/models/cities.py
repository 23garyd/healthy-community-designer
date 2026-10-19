"""City catalog for the study-area picker (same catalog as RoundaboutDesigner).

Every US city is listed so the picker can grow, but a city is only *selectable* once it
has a verified study area (boundary + parcel backend, decision 0009) and a study package.
Adding a city = add a ``StudyArea`` to ``KNOWN_AREAS`` and an entry to ``SUPPORTED``.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

CATALOG = Path(__file__).parent / "catalog" / "us_cities_by_state.json"


@dataclass(frozen=True)
class City:
    name: str
    state: str
    population: int
    state_fp: str
    place_fp: str

    @property
    def geoid(self) -> str:
        return f"{self.state_fp}{self.place_fp}"

    @property
    def size_tier(self) -> str:
        if self.population > 2_000_000:
            return "Very large"
        if self.population > 500_000:
            return "Large"
        return ""


@dataclass(frozen=True)
class Support:
    study_area: str   # key in KNOWN_AREAS
    package: str      # study package file name in data/samples


#: Census place GEOID → what makes the city usable. Only Syracuse for now.
SUPPORTED: dict[str, Support] = {
    "3673000": Support(study_area="syracuse_city", package="syracuse_city.gpkg"),
}


@lru_cache(maxsize=1)
def _catalog() -> dict[str, list[City]]:
    raw = json.loads(CATALOG.read_text(encoding="utf-8-sig"))
    return {st: [City(c["name"], c["state"], int(c["pop"]), c["stateFp"], c["placeFp"])
                 for c in cities] for st, cities in raw.items()}


def states() -> list[str]:
    return sorted(_catalog())


def cities(state: str, query: str = "") -> list[City]:
    q = query.strip().lower()
    out = [c for c in _catalog().get(state, []) if not q or q in c.name.lower()]
    return sorted(out, key=lambda c: -c.population)


def support(city: City) -> Support | None:
    return SUPPORTED.get(city.geoid)


def find(name: str, state: str) -> City | None:
    return next((c for c in _catalog().get(state, []) if c.name == name), None)
