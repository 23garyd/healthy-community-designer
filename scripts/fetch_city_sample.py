"""Fetch the citywide Syracuse layers (decision 0009) with the M1 providers.

Overpass is not reachable from every network, so OSM parks can be supplied as a saved
Overpass JSON response (`--osm-parks-json`); everything else is fetched live and cached.

    python scripts/fetch_city_sample.py --osm-parks-json data/samples/raw/syracuse_city_osm_parks.json
→ out/syr_city.gpkg (+ out/syr_city.json profile)
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packages" / "hcd-core" / "src"))

from hcd_core.data.cache import DiskCache  # noqa: E402
from hcd_core.data.providers import parks as parks_mod  # noqa: E402
from hcd_core.describe import default_providers, describe_community  # noqa: E402
from hcd_core.models.study_area import KNOWN_AREAS  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--area", default="syracuse_city")
    ap.add_argument("--osm-parks-json")
    ap.add_argument("--out", default=str(ROOT / "out" / "syr_city.gpkg"))
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    sa = KNOWN_AREAS[a.area]
    if a.osm_parks_json:
        saved = json.loads(Path(a.osm_parks_json).read_text(encoding="utf-8"))
        parks_mod.overpass = lambda q, *x, **k: (saved, "file:" + a.osm_parks_json)
    prov = default_providers(DiskCache(ROOT / "data" / "cache"))
    prov.pop("ped_network")  # not used by the zone designer
    prof = describe_community(sa, prov)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    for name, r in prof.results.items():
        if len(r.data):
            r.gdf.to_file(out, layer=name, driver="GPKG")
    out.with_suffix(".json").write_text(json.dumps(prof.to_dict(), indent=2, default=str),
                                       encoding="utf-8")
    print(json.dumps({"gaps": prof.gaps, "layers": list(prof.results)}, indent=2))


if __name__ == "__main__":
    main()
