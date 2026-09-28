"""Spike 001 — post-run verification of the three outstanding checks.

Reads only the GeoPackages the notebook wrote to ./out, so it runs offline in seconds:

    python verify_outputs.py            # from spikes/001-parcel-feasibility/

1. Datum alignment   — are Overture buildings systematically offset from the parcel fabric?
                       Grid-searches a (dx, dy) shift and reports where building-in-parcel
                       containment peaks. Peak at (0, 0) = aligned.
2. Parks sensitivity — Syracuse parks was PARTIAL. How much of the 400 m coverage figure
                       depends on which OSM feature kinds count as "park"?
3. Acquirable filter — how many "acquirable" parcels are occupied housing, and what happens
                       to the assembly counts once they are excluded (R7 / criterion 4)?
                       Also audits the public-owner substring heuristic for false positives
                       ("ESTATE OF" matches "state of", "MARINEUSA" matches "usa ", ...).

Writes out/verify_outputs.json and prints a short report.
"""
from __future__ import annotations

import json
import pathlib

import geopandas as gpd
import numpy as np
import pandas as pd

HERE = pathlib.Path(__file__).resolve().parent
OUT = HERE / "out"

CITIES = {
    "springfield_ma": dict(label="Springfield, MA", crs="EPSG:26986", backend="massgis"),
    "syracuse_ny":    dict(label="Syracuse, NY",    crs="EPSG:26918", backend="nys"),
}
WALK_M = 400
MIN_POCKET_HA, MIN_NEIGHBOURHOOD_HA = 0.1, 2.0
MIN_BLDG_M2 = 40          # ignore sheds/garages when deciding a parcel is occupied
SHIFT_RANGE_M = 10        # search ±10 m (≥2× the stated positional accuracy)
SAMPLE_BUILDINGS = 1200

# Occupied-housing land-use codes.
#   MassGIS DOR: 101–109 single/multi-family & condos, 111–125 apartments/group housing,
#                013/031 mixed use with residential.
#   NYS RPS:     2xx residential, 411 apartments, 481–483 mixed with residential.
def is_residential(use_code: pd.Series, backend: str) -> pd.Series:
    c = use_code.fillna("").astype(str).str.strip().str.zfill(3).str[:3]
    if backend == "massgis":
        n = pd.to_numeric(c, errors="coerce")
        return n.between(101, 109) | n.between(111, 125) | c.isin(["013", "031"])
    return c.str.startswith("2") | c.isin(["411", "481", "482", "483"])


# --------------------------------------------------------------------------- 1
def datum_alignment(parcels: gpd.GeoDataFrame, bldgs: gpd.GeoDataFrame) -> dict:
    fee = parcels[parcels.get("is_fee_parcel", True).astype(str).isin(["True", "1", "true"])] \
        if "is_fee_parcel" in parcels else parcels
    fabric = fee.union_all()
    b = bldgs[bldgs.area >= MIN_BLDG_M2]
    b = b.sample(min(SAMPLE_BUILDINGS, len(b)), random_state=0)
    total = float(b.area.sum())

    def contained(dx, dy):
        g = b.geometry.translate(dx, dy)
        return float(g.intersection(fabric).area.sum()) / total

    coarse = [(dx, dy, contained(dx, dy))
              for dx in range(-SHIFT_RANGE_M, SHIFT_RANGE_M + 1, 2)
              for dy in range(-SHIFT_RANGE_M, SHIFT_RANGE_M + 1, 2)]
    bx, by, _ = max(coarse, key=lambda t: t[2])
    fine = [(bx + dx, by + dy, contained(bx + dx, by + dy))
            for dx in (-1, 0, 1) for dy in (-1, 0, 1)]
    best = max(fine + coarse, key=lambda t: t[2])
    at_zero = contained(0, 0)
    offset = float(np.hypot(best[0], best[1]))
    centroid_in = float(b.geometry.centroid.within(fabric).mean())
    return dict(
        n_buildings_sampled=len(b),
        pct_bldg_area_in_fee_parcels_at_0=100 * at_zero,
        pct_bldg_centroids_in_fee_parcels=100 * centroid_in,
        best_shift_m=[best[0], best[1]], best_shift_magnitude_m=offset,
        pct_at_best_shift=100 * best[2],
        gain_pts=100 * (best[2] - at_zero),
        verdict="ALIGNED" if (offset <= 2 or best[2] - at_zero < 0.01) else "OFFSET",
    )


# --------------------------------------------------------------------------- 2
PARK_SETS = {
    "as_run (all OSM kinds)": None,
    "minus landuse=grass": {"grass"},
    "minus grass & pitch": {"grass", "pitch"},
    "parks only (park, garden, nature_reserve, recreation_ground, playground)":
        {"grass", "pitch", "village_green"},
}

def coverage(parks: gpd.GeoDataFrame, bg: gpd.GeoDataFrame) -> tuple[float, float]:
    if len(parks) == 0:
        return 0.0, 0.0
    served = parks.buffer(WALK_M).union_all()
    frac = bg.geometry.apply(lambda g: g.intersection(served).area / g.area if g.area else 0)
    pop = bg["pop_total"].astype(float)
    return 100 * float((pop * frac).sum() / pop.sum()), float(parks.area.sum() / 1e4)


def parks_sensitivity(parks: gpd.GeoDataFrame, bg: gpd.GeoDataFrame) -> dict:
    out = {"kind_ha": {str(k): round(float(v) / 1e4, 2)
                       for k, v in parks.groupby(parks["kind"].astype(str)).apply(
                           lambda d: d.area.sum()).items()}}
    for name, drop in PARK_SETS.items():
        p = parks if drop is None else parks[~parks["kind"].astype(str).isin(drop)]
        cov, ha = coverage(p, bg)
        out[name] = dict(coverage_pct=round(cov, 1), park_ha=round(ha, 1), n=len(p))
    return out


# --------------------------------------------------------------------------- 3
def truthy(s: pd.Series) -> pd.Series:
    return s.astype(str).str.lower().isin(["true", "1"])


def assemblies(acq: gpd.GeoDataFrame) -> dict:
    if len(acq) == 0:
        return dict(n=0, n_pocket=0, n_neighbourhood=0, largest_ha=0.0)
    merged = acq.buffer(1.0).union_all()
    parts = gpd.GeoSeries(list(getattr(merged, "geoms", [merged])), crs=acq.crs)
    ha = parts.area / 1e4
    return dict(n=len(parts), n_pocket=int((ha >= MIN_POCKET_HA).sum()),
                n_neighbourhood=int((ha >= MIN_NEIGHBOURHOOD_HA).sum()),
                largest_ha=round(float(ha.max()), 2))


def acquirable_audit(parcels: gpd.GeoDataFrame, bldgs: gpd.GeoDataFrame, backend: str) -> dict:
    p = parcels.copy()
    pub, vac, fee = truthy(p["owner_is_public"]), truthy(p["is_vacant"]), truthy(p["is_fee_parcel"])
    low = p["improvement_ratio"].astype(float).fillna(1) < 0.25
    acq_mask = (pub | vac | low) & fee

    big = bldgs[bldgs.area >= MIN_BLDG_M2]
    hit = gpd.sjoin(p[["geometry"]], big[["geometry"]], predicate="intersects", how="inner")
    # count a building only if ≥50% of it sits on the parcel (avoids edge-touch false hits)
    has_bldg = pd.Series(False, index=p.index)
    for pid, grp in hit.groupby(level=0):
        pg = p.geometry.loc[pid]
        bg = big.geometry.loc[grp["index_right"]]
        if (bg.intersection(pg).area / bg.area >= 0.5).any():
            has_bldg.loc[pid] = True

    resid = is_residential(p["use_code"], backend)
    owner = p["owner"].fillna("").str.lower()
    housing_auth = owner.str.contains("housing authority") | (
        owner.str.contains("authority") & resid)

    occupied_housing = acq_mask & resid & has_bldg & ~vac
    only_by_low_ratio = acq_mask & low & ~pub & ~vac

    tidy = p[acq_mask & ~occupied_housing]
    return dict(
        n_parcels=len(p), n_acquirable=int(acq_mask.sum()),
        by_reason=dict(public=int((acq_mask & pub).sum()), vacant=int((acq_mask & vac).sum()),
                       low_improvement_only=int(only_by_low_ratio.sum())),
        n_acquirable_with_building=int((acq_mask & has_bldg).sum()),
        n_occupied_housing=int(occupied_housing.sum()),
        pct_acquirable_that_is_occupied_housing=round(
            100 * occupied_housing.sum() / max(acq_mask.sum(), 1), 1),
        n_occupied_housing_via_low_ratio=int((occupied_housing & only_by_low_ratio).sum()),
        n_occupied_housing_authority=int((occupied_housing & pub & housing_auth).sum()),
        assemblies_as_run=assemblies(p[acq_mask]),
        assemblies_excl_occupied_housing=assemblies(tidy),
        top_occupied_use_desc=(p.loc[occupied_housing, "use_desc"].astype(str)
                               .value_counts().head(6).to_dict()),
    )


# Same patterns as notebook cell 8, but matched on word boundaries, and private
# decedent estates ("ESTATE OF X", "X ESTATE OF") excluded before matching.
PUBLIC_OWNER_PATTERNS = [
    "city of", "town of", "county of", "commonwealth", "state of", "united states",
    "u s a", "usa", "housing authority", "redevelopment", "school district",
    "school dept", "board of education", "park district", "land bank", "authority",
    "municipal", "public works", "department of", "dept of", "trustees of",
    "conservation commission", "water district", "transit", "mta", "dot",
]
_PUBLIC_RE = r"\b(?:" + "|".join(p.replace(" ", r"\s+") for p in PUBLIC_OWNER_PATTERNS) + r")\b"
_PRIVATE_RE = r"\bestate\s+of\b|\bllc\b|\binc\b|\bcorp\b"


def public_heuristic_audit(parcels: gpd.GeoDataFrame) -> dict:
    o = parcels["owner"].fillna("").str.lower()
    old = truthy(parcels["owner_is_public"])
    new = o.str.contains(_PUBLIC_RE, regex=True) & ~o.str.contains(_PRIVATE_RE, regex=True)
    fp = old & ~new
    return dict(n_public_as_run=int(old.sum()), n_public_fixed=int(new.sum()),
                n_false_positive=int(fp.sum()), n_newly_public=int((new & ~old).sum()),
                false_positive_owners=sorted(o[fp].str.upper().unique().tolist())[:25])


# --------------------------------------------------------------------------- main
def main() -> dict:
    report = {}
    for key, c in CITIES.items():
        gpkg = OUT / f"spike001_{key}.gpkg"
        par = gpd.read_file(gpkg, layer="parcels").to_crs(c["crs"])
        bld = gpd.read_file(gpkg, layer="buildings").to_crs(c["crs"])
        prk = gpd.read_file(gpkg, layer="parks").to_crs(c["crs"])
        bgs = gpd.read_file(gpkg, layer="block_groups").to_crs(c["crs"])
        par["geometry"] = par.geometry.make_valid()
        report[key] = dict(
            datum_alignment=datum_alignment(par, bld),
            parks_sensitivity=parks_sensitivity(prk, bgs),
            acquirable_audit=acquirable_audit(par, bld, c["backend"]),
            public_owner_audit=public_heuristic_audit(par),
        )

        r = report[key]
        d, a = r["datum_alignment"], r["acquirable_audit"]
        print(f"\n{'=' * 78}\n{c['label']}\n{'=' * 78}")
        print(f"[1] datum   {d['verdict']}: best shift {d['best_shift_m']} m "
              f"(|{d['best_shift_magnitude_m']:.1f}| m), containment "
              f"{d['pct_bldg_area_in_fee_parcels_at_0']:.1f}% → {d['pct_at_best_shift']:.1f}% "
              f"(+{d['gain_pts']:.1f} pts)")
        print("[2] parks   400 m coverage by park definition:")
        for name in PARK_SETS:
            s = r["parks_sensitivity"][name]
            print(f"       {s['coverage_pct']:5.1f}%  {s['park_ha']:6.1f} ha  {name}")
        print(f"[3] acquirable {a['n_acquirable']} parcels; occupied housing "
              f"{a['n_occupied_housing']} ({a['pct_acquirable_that_is_occupied_housing']}%), "
              f"of which {a['n_occupied_housing_via_low_ratio']} via low-ratio clause, "
              f"{a['n_occupied_housing_authority']} housing-authority")
        print(f"       pocket-park assemblies {a['assemblies_as_run']['n_pocket']} → "
              f"{a['assemblies_excl_occupied_housing']['n_pocket']} after exclusion; "
              f"neighbourhood {a['assemblies_as_run']['n_neighbourhood']} → "
              f"{a['assemblies_excl_occupied_housing']['n_neighbourhood']}")
        h = r["public_owner_audit"]
        print(f"       public-owner heuristic: {h['n_public_as_run']} flagged, "
              f"{h['n_false_positive']} false positives (e.g. "
              f"{', '.join(h['false_positive_owners'][:3])})")

    (OUT / "verify_outputs.json").write_text(json.dumps(report, indent=2, default=str))
    print(f"\n→ {OUT / 'verify_outputs.json'}")
    return report


if __name__ == "__main__":
    main()
