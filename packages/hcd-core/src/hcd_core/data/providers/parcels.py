"""Parcels provider — MassGIS L3 and NYS Tax Parcels Public backends.

Implements the criterion 4 hard exclusions from docs/criteria-spec.md (decision 0004):
whole-word public-owner matching with estates/companies excluded first, an occupied-
housing flag from building footprints, and improvement ratio as a *review* flag only.
"""
from __future__ import annotations

import re

import geopandas as gpd
import numpy as np
import pandas as pd

from hcd_core.data.base import DataProvider, clip_to_area, empty_gdf, short_error
from hcd_core.data.http import arcgis_query, session
from hcd_core.data.provenance import Provenance
from hcd_core.models.study_area import StudyArea

MASSGIS_PARCELS = (
    "https://services1.arcgis.com/hGdibHYSPO59RG1h/arcgis/rest/services/"
    "Massachusetts_Property_Tax_Parcels/FeatureServer/0"
)
NYS_PARCELS = (
    "https://services6.arcgis.com/EbVsqZ18sv1kVJ3k/arcgis/rest/services/"
    "NYS_Tax_Parcels_Public/FeatureServer/1"
)

# ── owner classification ────────────────────────────────────────────────────────────
# Excluded *before* public matching: decedent estates and companies are private even
# when their names contain "USA", "TRANSIT", etc. (spike 001: 9/73 MA, 10/194 NY misfires)
_PRIVATE_FIRST = re.compile(
    r"\bESTATE\s+OF\b|\b(LLC|L\s?L\s?C|INC|INCORPORATED|CORP|CORPORATION|LLP|LTD|"
    r"BANK|N\s?A)\b\.?"
)
_PUBLIC = re.compile(
    r"\b("
    r"CITY\s+OF|TOWN\s+OF|VILLAGE\s+OF|COUNTY\s+OF|COMMONWEALTH|STATE\s+OF|"
    r"UNITED\s+STATES|USA|U\s?S\s+OF\s+AMERICA|"
    r"HOUSING\s+AUTH(ORITY)?|REDEVELOPMENT(\s+AUTH(ORITY)?)?|LAND\s+BANK|"
    # land banks / development agencies (found in the Syracuse citywide run, 0009):
    # GSPDC = Greater Syracuse Property Development Corp, the Greater Syracuse Land Bank
    r"GSPDC|GREATER\s+SYRACUSE\s+PROPERTY|URBAN\s+RENEWAL(\s+AGENCY)?|"
    r"IND\w*\s+DEV\w*\s+AGEN\w*|NEW\s+YORK\s+STATE|"
    r"SCHOOL\s+(DISTRICT|DEPT|DEPARTMENT)|BOARD\s+OF\s+EDUCATION|"
    r"CONSERVATION\s+COMMISSION|WATER\s+(DISTRICT|AUTHORITY)|"
    r"TRANSIT\s+AUTH(ORITY)?|TRANSPORTATION\s+AUTH(ORITY)?|"
    r"DEPARTMENT\s+OF|DEPT\s+OF|MUNICIPAL|PUBLIC\s+WORKS|PARK\s+DISTRICT"
    r")\b"
)


def normalize_owner(s: str | None) -> str:
    if s is None or (isinstance(s, float) and np.isnan(s)):
        return ""
    return " ".join(re.sub(r"[^A-Z0-9&\s]", " ", str(s).upper()).split())


#: Public bodies whose legal names end in CORP/INC (so the private-first rule would miss them).
_ALWAYS_PUBLIC = re.compile(
    r"\b(GSPDC|GREATER\s+SYRACUSE\s+PROPERTY\s+DEV\w*|LAND\s+BANK|"
    r"URBAN\s+RENEWAL\s+AGENCY|IND\w*\s+DEV\w*\s+AGEN\w*)\b"
)


def is_public_owner(owner: str | None) -> bool:
    o = normalize_owner(owner)
    if o and _ALWAYS_PUBLIC.search(o):
        return True
    if not o or _PRIVATE_FIRST.search(o):
        return False
    return bool(_PUBLIC.search(o))


# ── use codes ──────────────────────────────────────────────────────────────────────
# MassGIS DOR (first 3 chars of USE_CODE)
MASSGIS_VACANT = ("130", "131", "132", "106", "390", "392", "440", "442")
# 970 = Housing Authority (exempt): public housing stock is housing (found in the first
# full Springfield run — a 3.8 ha SHA parcel was passing as "acquirable").
MASSGIS_RESIDENTIAL = tuple(
    f"{c:03d}" for c in [*range(101, 110), *range(111, 126), 13, 31, 970]
)
# NYS RPS property class
NYS_VACANT = ("311", "312", "314", "320", "322", "330", "331", "340", "351")
NYS_RESIDENTIAL_PREFIX = "2"
NYS_RESIDENTIAL_EXTRA = ("411", "481", "482", "483")


# Existing protected open space by use code (already green; converting it adds nothing).
# MassGIS 932 = Vacant, Conservation (Municipal or County) — Van Horn Park is coded so.
# NYS RPS 590 = parks; 96x = public parks/recreation; 97x = wild/forest/conservation.
MASSGIS_OPEN_SPACE = ("932",)
NYS_OPEN_SPACE_PREFIX = ("590", "96", "97")
_PARKS_OWNER = re.compile(r"\bPARKS?\b|\bRECREATION\s+(?:DEPT|DEPARTMENT|COMMISSION)\b")


def is_open_space(codes: pd.Series, owners: pd.Series, backend: str) -> pd.Series:
    """Coded as protected open space, or owned by a parks department."""
    c = _code3(codes)
    by_code = (c.isin(MASSGIS_OPEN_SPACE) if backend == "massgis"
               else c.str.startswith(NYS_OPEN_SPACE_PREFIX))
    by_owner = owners.map(normalize_owner).str.contains(_PARKS_OWNER)
    return (by_code | by_owner).astype(bool)


def _code3(s: pd.Series) -> pd.Series:
    return s.fillna("").astype(str).str.strip().str.replace(r"\.0$", "", regex=True).str[:3]


def classify_use(codes: pd.Series, backend: str) -> tuple[pd.Series, pd.Series]:
    """→ (is_vacant, is_residential)."""
    c = _code3(codes)
    if backend == "massgis":
        return c.isin(MASSGIS_VACANT), c.isin(MASSGIS_RESIDENTIAL)
    if backend == "nys":
        return c.isin(NYS_VACANT), c.str.startswith(NYS_RESIDENTIAL_PREFIX) | c.isin(
            NYS_RESIDENTIAL_EXTRA
        )
    raise ValueError(backend)


# ── occupancy ──────────────────────────────────────────────────────────────────────
MIN_HOUSE_M2 = 40.0
MIN_BUILDING_SHARE = 0.5


def flag_built(parcels: gpd.GeoDataFrame, buildings: gpd.GeoDataFrame, crs: str) -> pd.Series:
    """True where the parcel holds a building ≥40 m² with ≥50% of that building's
    footprint on the parcel."""
    out = pd.Series(False, index=parcels.index)
    if len(parcels) == 0 or len(buildings) == 0:
        return out
    P = parcels[["geometry"]].to_crs(crs).reset_index(names="_pidx")
    B = buildings[["geometry"]].to_crs(crs)
    B = B[B.area >= MIN_HOUSE_M2].reset_index(drop=True)
    B["_barea"] = B.area
    B["_bidx"] = B.index
    if len(B) == 0:
        return out
    inter = gpd.overlay(P, B, how="intersection", keep_geom_type=True)
    if len(inter) == 0:
        return out
    inter["_share"] = inter.area / inter["_barea"]
    hits = inter.loc[inter["_share"] >= MIN_BUILDING_SHARE, "_pidx"].unique()
    out.loc[hits] = True
    return out


def flag_occupied_housing(
    parcels: gpd.GeoDataFrame, buildings: gpd.GeoDataFrame, crs: str
) -> pd.Series:
    """Residential-coded, non-vacant, built parcels (criteria-spec criterion 4, exclusion 1).
    Applies to public owners too: housing-authority stock is housing."""
    built = flag_built(parcels, buildings, crs)
    return built & parcels["is_residential"] & ~parcels["is_vacant"]


EXISTING_PARK_SHARE = 0.5


def existing_park_share(parcels: gpd.GeoDataFrame, parks: gpd.GeoDataFrame, crs: str
                        ) -> pd.Series:
    """Fraction of each parcel already covered by a (baseline) park."""
    out = pd.Series(0.0, index=parcels.index)
    if len(parcels) == 0 or len(parks) == 0:
        return out
    if "is_baseline" in parks:
        parks = parks[parks["is_baseline"].astype(bool)]
    u = parks.to_crs(crs).union_all()
    P = parcels.to_crs(crs)
    area = P.area.replace(0, np.nan)
    return (P.intersection(u).area / area).fillna(0.0).clip(0, 1)


class ParcelsProvider(DataProvider):
    """Parcels with ownership, value, use code and criterion-4 flags.

    Output columns (normalised across backends): parcel_id, owner, use_code, use_desc,
    land_val, bldg_val, total_val, assess_year, zoning, is_fee_parcel, is_vacant,
    is_residential, owner_is_public, improvement_ratio, is_built and is_occupied_housing
    (nullable — NA when buildings were unavailable), existing_park_share and
    is_existing_park (nullable — NA when parks were unavailable), is_acquirable,
    is_review_candidate,
    area_m2, positional_accuracy_m.
    """

    name = "parcels"

    version = "3"  # v3: open-space use codes / parks-dept owners count as existing park

    def __init__(self, *args, buildings: DataProvider | None = None,
                 parks: DataProvider | None = None, **kw):
        super().__init__(*args, **kw)
        self.buildings = buildings
        self.parks = parks

    def params(self, sa: StudyArea) -> dict:
        return {"backend": sa.parcel_backend, "filter": sa.parcel_filter,
                "occupancy": self.buildings is not None, "parks": self.parks is not None}

    def cacheable(self, df, prov) -> bool:
        # A degraded result (buildings or parks down → flags unknown) must not be pinned
        # in the cache, or the next run inherits the outage.
        return (len(df) > 0 and bool(df["is_built"].notna().all())
                and bool(df["is_existing_park"].notna().all()))

    def _fetch(self, sa: StudyArea):
        http = session()
        if sa.parcel_backend == "massgis":
            gdf, truncated = arcgis_query(
                MASSGIS_PARCELS,
                where=f"TOWN_ID={int(sa.parcel_filter['town_id'])}",
                bbox=sa.bbox,
                out_fields=(
                    "OBJECTID,LOC_ID,POLY_TYPE,OWNER1,USE_CODE,USE_DESC,LAND_VAL,BLDG_VAL,"
                    "TOTAL_VAL,LOT_SIZE,FY,SITE_ADDR,ZONING,YEAR_BUILT,UNITS"
                ),
                page_size=2000,
                http=http,
            )
            prov = Provenance(
                layer=self.name,
                source="MassGIS Level 3 Standardised Assessors' Parcels",
                url=MASSGIS_PARCELS,
                vintage="FY per municipality (see assess_year)",
                licence="Public domain (Commonwealth of Massachusetts)",
                positional_accuracy_m=3.0,
            )
            gdf = normalize_massgis(gdf)
        elif sa.parcel_backend == "nys":
            county = str(sa.parcel_filter["county_name"]).replace("'", "''")
            gdf, truncated = arcgis_query(
                NYS_PARCELS,
                where=f"COUNTY_NAME='{county}'",
                bbox=sa.bbox,
                out_fields=(
                    "OBJECTID,SWIS_SBL_ID,PARCEL_ADDR,PRIMARY_OWNER,OWNER_TYPE,PROP_CLASS,"
                    "USED_AS_DESC,LAND_AV,TOTAL_AV,FULL_MARKET_VAL,ACRES,YR_BLT,ROLL_YR"
                ),
                page_size=1000,
                http=http,
            )
            prov = Provenance(
                layer=self.name,
                source="NYS Tax Parcels Public (NYS ITS GIS Program Office)",
                url=NYS_PARCELS,
                vintage="annual publication (see assess_year)",
                licence="Public / open (participating counties only)",
                positional_accuracy_m=5.0,
            )
            gdf = normalize_nys(gdf)
        else:
            raise ValueError(f"unknown parcel backend {sa.parcel_backend!r}")

        if truncated:
            prov.note("TRUNCATED: pagination hit max_pages")
        gdf = clip_to_area(gdf, sa)
        if len(gdf) == 0:
            return empty_gdf(), prov

        gdf = self._derive(gdf, sa, prov)
        return gdf, prov

    def _derive(self, gdf: gpd.GeoDataFrame, sa: StudyArea, prov: Provenance):
        gdf["is_vacant"], gdf["is_residential"] = classify_use(gdf["use_code"], sa.parcel_backend)
        gdf["owner_is_public"] = gdf["owner"].map(is_public_owner).astype(bool)
        tv = pd.to_numeric(gdf["total_val"], errors="coerce").replace(0, np.nan)
        gdf["improvement_ratio"] = (pd.to_numeric(gdf["bldg_val"], errors="coerce") / tv).clip(0, 1)
        gdf["area_m2"] = gdf.to_crs(sa.analysis_crs).area
        gdf["positional_accuracy_m"] = prov.positional_accuracy_m

        nonfee = int((~gdf["is_fee_parcel"]).sum())
        if nonfee:
            prov.note(f"{nonfee} non-FEE polygons (ROW/water/condo) kept but not acquirable")

        built = pd.Series(pd.NA, index=gdf.index, dtype="boolean")
        if self.buildings is not None:
            try:
                b = self.buildings.fetch(sa)
                built = flag_built(gdf, b.gdf, sa.analysis_crs).astype("boolean")
                prov.note(f"occupancy from {b.provenance.source}")
            except Exception as e:  # noqa: BLE001 — degrade visibly, never silently
                prov.note(f"occupancy UNKNOWN — buildings unavailable ({short_error(e)})")
        else:
            prov.note("occupancy UNKNOWN — no buildings provider configured")
        gdf["is_built"] = built
        gdf["is_occupied_housing"] = built & gdf["is_residential"] & ~gdf["is_vacant"]

        park = pd.Series(pd.NA, index=gdf.index, dtype="Float64")
        if self.parks is not None:
            try:
                pk = self.parks.fetch(sa)
                park = existing_park_share(gdf, pk.gdf, sa.analysis_crs).astype("Float64")
                prov.note(f"existing parks from {pk.provenance.source}")
            except Exception as e:  # noqa: BLE001
                prov.note(f"existing parks UNKNOWN — parks unavailable ({short_error(e)})")
        else:
            prov.note("existing parks UNKNOWN — no parks provider configured")
        gdf["existing_park_share"] = park
        gdf["is_open_space_coded"] = is_open_space(gdf["use_code"], gdf["owner"],
                                                   sa.parcel_backend)
        # Either mapped as a park, or coded/owned as protected open space.
        gdf["is_existing_park"] = (park >= EXISTING_PARK_SHARE).astype("boolean") | gdf[
            "is_open_space_coded"]

        # Criterion 4: acquirable = (public OR vacant) AND fee parcel AND unbuilt AND not
        # already a park. Unbuilt covers occupied housing and in-use public facilities
        # (schools, hospitals, housing-authority stock). Unknown flags fail closed.
        unbuilt = gdf["is_built"].fillna(True).eq(False)
        not_park = gdf["is_existing_park"].fillna(True).eq(False)
        not_occupied = gdf["is_occupied_housing"].fillna(True).eq(False)
        gdf["is_acquirable"] = (
            (gdf["owner_is_public"] | gdf["is_vacant"]) & gdf["is_fee_parcel"]
            & unbuilt & not_park
        )
        # Low improvement ratio alone = review only, never acquirable (exclusion 2);
        # occupied housing is excluded outright, not queued for review (exclusion 1).
        gdf["is_review_candidate"] = (
            ~gdf["is_acquirable"] & gdf["is_fee_parcel"] & not_occupied & not_park
            & (gdf["improvement_ratio"] < 0.25)
        )
        return gdf


def normalize_massgis(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    if len(gdf) == 0:
        return gdf
    gdf = gdf.rename(columns={
        "LOC_ID": "parcel_id", "OWNER1": "owner", "USE_CODE": "use_code",
        "USE_DESC": "use_desc", "LAND_VAL": "land_val", "BLDG_VAL": "bldg_val",
        "TOTAL_VAL": "total_val", "SITE_ADDR": "address", "ZONING": "zoning",
        "FY": "assess_year", "POLY_TYPE": "poly_type",
    })
    gdf["use_code"] = gdf["use_code"].astype("string")
    pt = gdf["poly_type"] if "poly_type" in gdf else pd.Series("FEE", index=gdf.index)
    gdf["is_fee_parcel"] = pt.fillna("FEE").eq("FEE")
    return gdf


def normalize_nys(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    if len(gdf) == 0:
        return gdf
    gdf = gdf.rename(columns={
        "SWIS_SBL_ID": "parcel_id", "PRIMARY_OWNER": "owner", "PROP_CLASS": "use_code",
        "USED_AS_DESC": "use_desc", "LAND_AV": "land_val", "TOTAL_AV": "total_val",
        "PARCEL_ADDR": "address", "ROLL_YR": "assess_year",
    })
    # NY publishes land + total AV but no building AV: derive it.
    tot = pd.to_numeric(gdf["total_val"], errors="coerce")
    land = pd.to_numeric(gdf["land_val"], errors="coerce").fillna(0)
    bldg = tot - land
    gdf["bldg_val"] = bldg.where(bldg >= 0)  # NA when total missing or below land AV
    gdf["use_code"] = gdf["use_code"].astype("string")
    gdf["is_fee_parcel"] = True
    gdf["zoning"] = pd.NA
    return gdf
