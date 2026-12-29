"""Freeze the Syracuse sample used by the QGIS plugin demo (decision 0009).

Default = the whole city inside its official limits. Inputs (on disk — no network):
  out/syr_city.gpkg                                   scripts/fetch_city_sample.py output
  data/samples/raw/syracuse_rezone_2024_city.geojson  City of Syracuse ReZone parcels
      source: services6.arcgis.com/bdPqSfflsdgFRVVM/.../Rezone_Syracuse_Parcels2024_2024_12_17_Public

Outputs:
  data/samples/syracuse_city.gpkg             study_area (city limits), zoning_districts,
                                              parcels (+zoning), buildings, parks,
                                              demographics, suitability_polygons (PLACEHOLDER)
  data/samples/syracuse_city_suitability.tif  PLACEHOLDER suitability raster

    python scripts/make_sample_data.py                       # city
    python scripts/make_sample_data.py --area syracuse_ny --src out/syr.gpkg \
        --rezone data/samples/raw/syracuse_rezone_2024.geojson --name syracuse_nws
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import shapely

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packages" / "hcd-core" / "src"))

from hcd_core.engine.zoning.placeholder import (
    PLACEHOLDER_NOTE,
    placeholder_suitability,
)
from hcd_core.models.study_area import KNOWN_AREAS

_ap = argparse.ArgumentParser()
_ap.add_argument("--area", default="syracuse_city")
_ap.add_argument("--src", default=str(ROOT / "out" / "syr_city.gpkg"))
_ap.add_argument("--rezone",
                 default=str(ROOT / "data" / "samples" / "raw" / "syracuse_rezone_2024_city.geojson"))
_ap.add_argument("--name", default="syracuse_city")
_ap.add_argument("--cell-m", type=float, default=10.0)
_ap.add_argument("--official-parks",
                 default=str(ROOT / "data" / "samples" / "raw" /
                             "syracuse_city_parks_parcels_2020.geojson"),
                 help="the city's own park inventory: merged into the park layer and used "
                      "to measure how many parks OSM finds")
_ap.add_argument("--roads", default=str(ROOT / "data" / "samples" / "raw" /
                                        "syracuse_osm_roads_sample.json"),
                 help="saved Overpass response of street centrelines (alignment check)")
ARGS = _ap.parse_args()

SA = KNOWN_AREAS[ARGS.area]
CRS = SA.analysis_crs
SRC = Path(ARGS.src)
REZONE = Path(ARGS.rezone)
OUT = ROOT / "data" / "samples" / f"{ARGS.name}.gpkg"
TIF = ROOT / "data" / "samples" / f"{ARGS.name}_suitability.tif"


def write_tif(r, path: Path) -> None:
    arr = np.where(np.isnan(r.array), -9999, r.array).astype("float32")
    try:
        from osgeo import gdal

        ds = gdal.GetDriverByName("GTiff").Create(str(path), arr.shape[1], arr.shape[0], 1,
                                                  gdal.GDT_Float32, ["COMPRESS=DEFLATE"])
        ds.SetGeoTransform(r.transform)
        ds.SetProjection(r.crs_wkt)
        b = ds.GetRasterBand(1)
        b.WriteArray(arr)
        b.SetNoDataValue(-9999)
        b.SetDescription("suitability")
        ds.SetMetadataItem("HCD_NOTE", PLACEHOLDER_NOTE)
        ds = None
    except ImportError:
        import rasterio
        from rasterio.transform import Affine

        with rasterio.open(path, "w", driver="GTiff", width=arr.shape[1], height=arr.shape[0],
                           count=1, dtype="float32", crs=r.crs_wkt, nodata=-9999,
                           transform=Affine.from_gdal(*r.transform), compress="deflate") as ds:
            ds.write(arr, 1)
            ds.set_band_description(1, "suitability")
            ds.update_tags(HCD_NOTE=PLACEHOLDER_NOTE)


def classed_polygons(r, classes=(0.0, 0.4, 0.55, 0.7, 0.85, 1.01)) -> gpd.GeoDataFrame:
    """The scoring project's other deliverable shape: suitability classes as polygons."""
    x0, dx, _, y0, _, dy = r.transform
    out = []
    for lo, hi in zip(classes[:-1], classes[1:], strict=True):
        rows, cols = np.nonzero((np.nan_to_num(r.array, nan=-1) >= lo) & (r.array < hi))
        if rows.size == 0:
            continue
        xs, ys = x0 + cols * dx, y0 + rows * dy
        u = shapely.coverage_union_all(shapely.box(xs, ys + dy, xs + dx, ys))
        out.append({"score": round((lo + min(hi, 1.0)) / 2, 3), "class_lo": lo,
                    "class_hi": min(hi, 1.0), "geometry": u})
    g = gpd.GeoDataFrame(out, crs=CRS).explode(index_parts=False).reset_index(drop=True)
    g["note"] = PLACEHOLDER_NOTE
    return g


#: the one line per layer that step 3 shows; "position" and "check" are the full findings
SHORT = {
    "Zoning districts": "Same parcel lines as the city's map",
    "Existing parks": "±1–10 m. Cemeteries, reservoirs and school grounds are not counted as parks.",
    "Parcels": "±1–5 m",
    "Buildings": "±1–3 m",
    "Population & need": "Averages per block group, not per street",
    "Suitability (placeholder)": "10 m grid",
    "Proposed zones": "±5 m",
}


def data_quality(par, layers) -> list[dict]:
    """Merge the city's official park list into the park layer (so official parks count as
    existing and can't be proposed) and measure every layer's accuracy. Mutates ``par`` and
    ``layers['parks']``; returns rows for ``<package>_quality.json`` (shown in the dock)."""
    import json

    import pandas as pd
    import shapely

    from hcd_core.data import quality as Q

    zoning_pct = round(100 * float(par["zoning"].notna().mean()), 1)
    rows = [
        {"layer": "Zoning districts", "source": "City of Syracuse ReZone, 2024-12-17",
         "position": "same parcel lines as the city's map",
         "check": f"{zoning_pct}% of parcels matched to a district"},
    ]
    parks = layers["parks"].to_crs(CRS)
    ref_path = Path(ARGS.official_parks)
    if ref_path.exists():
        ref = gpd.read_file(ref_path).to_crs(CRS)
        base = parks[parks["is_baseline"].fillna(False).astype(bool)]
        before = Q.park_hit_rate(base, ref, SA.polygon, CRS)
        from hcd_core.data.providers.parks import conflate_parks

        osm_like = parks[parks["is_baseline"].fillna(False).astype(bool)]
        other = parks[~parks["is_baseline"].fillna(False).astype(bool)]   # ParkServe rows
        merged, conf = conflate_parks(osm_like, ref, CRS)
        city_area = gpd.GeoSeries([SA.polygon], crs="EPSG:4326").to_crs(CRS).iloc[0]
        merged["in_study_area"] = merged.intersects(city_area)
        layers["parks"] = gpd.GeoDataFrame(pd.concat([merged, other.to_crs(CRS)],
                                                     ignore_index=True),
                                           geometry="geometry", crs=CRS)
        add = merged[merged["source"] == "city"]
        after = Q.park_hit_rate(layers["parks"][layers["parks"]["is_baseline"].astype(bool)],
                                ref, SA.polygon, CRS)
        # parcels that are (mostly) official parks are existing parks, not candidates
        ru = shapely.union_all(ref.geometry.make_valid().to_numpy())
        share = par.geometry.intersection(ru).area / par.area.replace(0, 1)
        newly = (share >= 0.5) & par["is_acquirable"].fillna(False).astype(bool)
        par.loc[share >= 0.5, "is_existing_park"] = True
        par.loc[newly, "is_acquirable"] = False
        rows.append({
            "layer": "Existing parks", "source": "OpenStreetMap + City of Syracuse park "
            "parcels (2020)", "position": "±1–10 m (OSM traced from imagery)",
            "check": f"OSM alone found {before['named_parks_found']} of "
                     f"{before['named_parks_ge_0.5ha']} official parks ≥0.5 ha "
                     f"({before['area_recall_pct']:.0f}% of official park area), so the "
                     "city's list is merged in and every official park now counts. Land in "
                     "neither list (reservoirs, cemeteries, school grounds) is not a park here.",
            "detail": {"osm_only": before, "merged": after, "conflation": conf,
                       "parcels_reclassified_as_park": int(newly.sum())}})
        print("parks:", json.dumps(rows[-1]["detail"])[:400])
    road_path = Path(ARGS.roads)
    if road_path.exists():
        js = json.loads(road_path.read_text(encoding="utf-8"))
        lines = gpd.GeoSeries([shapely.LineString([(p["lon"], p["lat"]) for p in e["geometry"]])
                               for e in js["elements"] if len(e.get("geometry", [])) > 1],
                              crs="EPSG:4326")
        al = Q.road_alignment(par, lines, CRS)
        dx, dy = al["best_shift_m"]
        shift = "no systematic shift" if (abs(dx) <= 1 and abs(dy) <= 1) else \
            f"shifted about {dx} m E, {dy} m N"
        rows.append({"layer": "Parcels", "source": "NYS tax parcels (Onondaga County)",
                     "position": "±1–5 m vs OpenStreetMap streets",
                     "check": f"{shift} vs OSM street centrelines; {al['inside_pct']:.0f}% "
                              "of street points fall inside a parcel (local mismatches)",
                     "detail": al})
    bf = Q.building_fit(layers["buildings"], par, CRS)
    rows.append({"layer": "Buildings", "source": "Overture Maps (OSM + ML footprints)",
                 "position": "±1–3 m",
                 "check": f"{100 - bf['under_90pct_inside_pct']:.0f}% of buildings sit ≥90% "
                          "inside one parcel", "detail": bf})
    rows.append({"layer": "Population & need", "source": "US Census ACS 5-year, block groups",
                 "position": "block-group averages (a few hundred to ~3,000 people each)",
                 "check": "not street-level; residents are spread over building footprints"})
    rows.append({"layer": "Suitability (placeholder)", "source": "hcd placeholder v2",
                 "position": f"{ARGS.cell_m:g} m grid cells", "check": "stand-in only"})
    rows.append({"layer": "Proposed zones", "source": "this tool",
                 "position": "edges follow parcels, less a 3 m building setback and 4 m "
                             "smoothing; ~±5 m overall",
                 "check": "planning-level screening, not survey-grade"})
    for r in rows:
        r["short"] = SHORT.get(r["layer"], r["position"])
    return rows


def main() -> None:
    layers = {n: gpd.read_file(SRC, layer=n) for n in
              ("parcels", "buildings", "parks", "demographics")}
    rz = gpd.read_file(REZONE).to_crs(CRS)
    rz = rz[rz["REZONE"].notna() & ~rz["REZONE"].isin(["Pending", " ", ""])]

    # zoning onto M1 parcels: representative point within a ReZone parcel, else nearest ≤ 10 m
    par = layers["parcels"].to_crs(CRS)
    pts = gpd.GeoDataFrame(geometry=par.representative_point(), crs=CRS)
    j = gpd.sjoin(pts, rz[["REZONE", "geometry"]], predicate="within", how="left")
    j = j[~j.index.duplicated()]
    miss = j["REZONE"].isna()
    if miss.any():
        k = gpd.sjoin_nearest(pts[miss], rz[["REZONE", "geometry"]], max_distance=10,
                              how="left")
        k = k[~k.index.duplicated()]
        j.loc[miss, "REZONE"] = k["REZONE"]
    par["zoning"] = j["REZONE"].astype(object).where(j["REZONE"].notna(), None)
    # re-classify owners with the current rules (land bank etc. — see parcels.is_public_owner)
    if "owner" in par:
        from hcd_core.data.providers.parcels import is_public_owner

        par["owner_is_public"] = par["owner"].map(is_public_owner)
    quality = data_quality(par, layers)
    print("parcels with zoning:", int(par["zoning"].notna().sum()), "/", len(par))
    print(par.groupby(par["zoning"].fillna("none")).agg(
        n=("zoning", "size"), acq=("is_acquirable", "sum")).to_string())

    area = gpd.GeoSeries([SA.buffered_polygon(200)], crs="EPSG:4326").to_crs(CRS).iloc[0]
    districts = rz.dissolve("REZONE").reset_index()[["REZONE", "geometry"]]
    districts = districts.rename(columns={"REZONE": "district"})
    districts["geometry"] = districts.intersection(area).buffer(0.5).buffer(-0.5)
    districts["source"] = "City of Syracuse ReZone parcels 2024-12-17"

    sa = gpd.GeoDataFrame({"key": [SA.key], "label": [SA.label],
                           "boundary": ["city limits" if SA.boundary_file else "circle"]},
                          geometry=[SA.polygon], crs="EPSG:4326").to_crs(CRS)

    r = placeholder_suitability(SA.polygon, layers["parks"], layers["demographics"], CRS,
                                cell_m=ARGS.cell_m, buildings=layers["buildings"])
    write_tif(r, TIF)

    # keep the sample small (the dock only needs these fields)
    keep_p = [c for c in ("parcel_id", "address", "owner", "use_code", "use_desc", "zoning",
                          "is_vacant", "owner_is_public", "is_built", "is_occupied_housing",
                          "is_existing_park", "is_acquirable", "is_review_candidate",
                          "area_m2", "geometry") if c in par.columns]
    par = par[keep_p]
    b = layers["buildings"]
    layers["buildings"] = b[[c for c in ("id", "class", "height", "geometry") if c in b]]
    if OUT.exists():
        OUT.unlink()
    import json

    OUT.with_name(OUT.stem + "_quality.json").write_text(json.dumps(quality, indent=2), encoding="utf-8")
    sa.to_file(OUT, layer="study_area")
    districts.to_file(OUT, layer="zoning_districts")
    par.to_file(OUT, layer="parcels")
    for n in ("buildings", "parks", "demographics"):
        layers[n].to_crs(CRS).to_file(OUT, layer=n)
    classed_polygons(r).to_file(OUT, layer="suitability_polygons")
    print("wrote", OUT, "and", TIF)


if __name__ == "__main__":
    main()
