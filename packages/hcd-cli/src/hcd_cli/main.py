"""`hcd` — headless entry point.

    hcd describe "Springfield, MA"                 # print the community profile
    hcd describe springfield_ma --json out.json    # …and save it
    hcd describe springfield_ma --gpkg out.gpkg    # …and export layers for QGIS
    hcd areas                                      # list configured study areas
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from hcd_core.data.cache import DiskCache
from hcd_core.describe import CommunityProfile, default_providers, describe_community
from hcd_core.models.study_area import KNOWN_AREAS, resolve_study_area


def _fmt(v, key: str = "") -> str:
    if key.endswith("year"):
        return str(v)
    if isinstance(v, float):
        return f"{v:,.2f}".rstrip("0").rstrip(".")
    if isinstance(v, int):
        return f"{v:,}"
    if isinstance(v, dict):
        return "; ".join(f"{k} {_fmt(x)}" for k, x in v.items())
    if isinstance(v, list):
        return ", ".join(map(str, v)) or "—"
    return "—" if v is None else str(v)


def render(prof: CommunityProfile) -> str:
    sa = prof.study_area
    extent = f"  {sa['radius_m']:.0f} m radius · {sa['area_km2']} km² · {sa['crs']}"
    out = [sa["label"], extent, ""]
    for layer, d in prof.layers.items():
        out.append(f"── {layer} " + "─" * max(0, 60 - len(layer)))
        out += [f"  {k:<32} {_fmt(v, k)}" for k, v in d.items()]
        out.append("")
    if prof.gaps:
        out.append("── GAPS (missing data — not defaulted) " + "─" * 22)
        out += [f"  ✗ {g['layer']}: {g['reason']}" for g in prof.gaps]
        out.append("")
    out.append("── provenance " + "─" * 47)
    for p in prof.provenance:
        acc = "n/a" if p["positional_accuracy_m"] is None else f"±{p['positional_accuracy_m']:g} m"
        cached = " (cache)" if p.get("from_cache") else ""
        out.append(f"  {p['layer']:<13} {p['source']} · {p['vintage']} · {acc}{cached}")
        out += [f"  {'':<13} · {n}" for n in p["notes"]]
    out.append("")
    out += [f"  ! {c}" for c in prof.caveats]
    return "\n".join(out)


def export_gpkg(prof: CommunityProfile, path: Path) -> list[str]:
    written = []
    for name, r in prof.results.items():
        if hasattr(r.data, "geometry") and len(r.data):
            gdf = r.data.copy()
            for c in gdf.columns:
                # GPKG has no nullable boolean: write 1/0/NULL integers, not "True" strings
                if str(gdf[c].dtype) == "boolean":
                    gdf[c] = gdf[c].astype("Int8")
                elif str(gdf[c].dtype) == "Float64":
                    gdf[c] = gdf[c].astype("float64")
            gdf.to_file(path, layer=name, driver="GPKG")
            written.append(name)
    return written


def cmd_describe(a) -> int:
    try:
        sa = resolve_study_area(a.place)
    except KeyError as e:
        print(e.args[0], file=sys.stderr)
        return 2
    cache = DiskCache(a.cache_dir) if a.cache_dir else DiskCache()
    prof = describe_community(sa, default_providers(cache, use_cache=not a.no_cache))
    print(render(prof))
    if a.json:
        Path(a.json).write_text(json.dumps(prof.to_dict(), indent=2, default=str),
                              encoding="utf-8")
        print(f"\nprofile → {a.json}")
    if a.gpkg:
        layers = export_gpkg(prof, Path(a.gpkg))
        print(f"layers → {a.gpkg} ({', '.join(layers)})")
    return 1 if prof.gaps else 0


def cmd_areas(_a) -> int:
    for k, sa in KNOWN_AREAS.items():
        print(f"{k:<16} {sa.label}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="hcd", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("describe", help="data profile of a study area")
    d.add_argument("place", help="study-area key or place name, e.g. 'Springfield, MA'")
    d.add_argument("--json", help="write the profile as JSON")
    d.add_argument("--gpkg", help="export fetched layers to a GeoPackage")
    d.add_argument("--no-cache", action="store_true", help="refetch everything")
    d.add_argument("--cache-dir", help="default: $HCD_CACHE_DIR or ~/.cache/hcd")
    d.set_defaults(fn=cmd_describe)
    s = sub.add_parser("areas", help="list configured study areas")
    s.set_defaults(fn=cmd_areas)
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO if a.verbose else logging.WARNING,
                        format="%(levelname)s %(name)s: %(message)s")
    return a.fn(a)


if __name__ == "__main__":
    raise SystemExit(main())
