"""Block-group demographics: ACS 5-year joined to TIGER/Line block-group geometry.

Variables map to criterion 2 (need & vulnerability) plus renter share as the R7
displacement proxy. Census key comes from the CENSUS_API_KEY env var only.
"""
from __future__ import annotations

import logging
import os
import re
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd

from hcd_core.data.base import DataProvider, clip_to_area
from hcd_core.data.http import SourceUnavailable, session
from hcd_core.data.provenance import Provenance
from hcd_core.models.study_area import StudyArea

log = logging.getLogger(__name__)

ACS_VARS = {
    "B01003_001E": "pop_total",
    "C17002_001E": "pov_universe", "C17002_002E": "pov_u050", "C17002_003E": "pov_050_099",
    "B25044_001E": "veh_universe", "B25044_003E": "own_no_veh", "B25044_010E": "rent_no_veh",
    "B25003_001E": "tenure_universe", "B25003_003E": "renter_occ",
    "B03002_001E": "race_universe", "B03002_003E": "nh_white",
    "B01001_003E": "m_u5", "B01001_004E": "m_5_9", "B01001_005E": "m_10_14",
    "B01001_006E": "m_15_17",
    "B01001_027E": "f_u5", "B01001_028E": "f_5_9", "B01001_029E": "f_10_14",
    "B01001_030E": "f_15_17",
    "B01001_020E": "m_65_66", "B01001_021E": "m_67_69", "B01001_022E": "m_70_74",
    "B01001_023E": "m_75_79", "B01001_024E": "m_80_84", "B01001_025E": "m_85p",
    "B01001_044E": "f_65_66", "B01001_045E": "f_67_69", "B01001_046E": "f_70_74",
    "B01001_047E": "f_75_79", "B01001_048E": "f_80_84", "B01001_049E": "f_85p",
}
U18 = ["m_u5", "m_5_9", "m_10_14", "m_15_17", "f_u5", "f_5_9", "f_10_14", "f_15_17"]
O65 = ["m_65_66", "m_67_69", "m_70_74", "m_75_79", "m_80_84", "m_85p",
       "f_65_66", "f_67_69", "f_70_74", "f_75_79", "f_80_84", "f_85p"]
VULN_COLS = ["pct_poverty", "pct_no_vehicle", "pct_renter", "pct_poc",
             "pct_under_18", "pct_over_65"]


def parse_acs(rows: list[list[str]], year: int) -> pd.DataFrame:
    df = pd.DataFrame(rows[1:], columns=rows[0]).rename(columns=ACS_VARS)
    num = [c for c in ACS_VARS.values() if c in df]
    df[num] = df[num].apply(pd.to_numeric, errors="coerce")
    df[num] = df[num].mask(df[num] < -1e6)  # Census suppression sentinels
    df["GEOID"] = df["state"] + df["county"] + df["tract"] + df["block group"]
    df["acs_year"] = year
    return df


def derive_vulnerability(df: pd.DataFrame) -> pd.DataFrame:
    d = df.copy()

    def pct(a, b):
        return (a / b.replace(0, np.nan)) * 100

    d["pct_poverty"] = pct(d["pov_u050"] + d["pov_050_099"], d["pov_universe"])
    d["pct_no_vehicle"] = pct(d["own_no_veh"] + d["rent_no_veh"], d["veh_universe"])
    d["pct_renter"] = pct(d["renter_occ"], d["tenure_universe"])
    d["pct_poc"] = pct(d["race_universe"] - d["nh_white"], d["race_universe"])
    d["pct_under_18"] = pct(d[U18].sum(axis=1, min_count=1), d["pop_total"])
    d["pct_over_65"] = pct(d[O65].sum(axis=1, min_count=1), d["pop_total"])
    return d


class DemographicsProvider(DataProvider):
    name = "demographics"
    version = "1"

    def __init__(self, *args, years: tuple[int, ...] = (2024, 2023), tiger_year: int = 2024,
                 **kw):
        super().__init__(*args, **kw)
        self.years = years
        self.tiger_year = tiger_year

    def params(self, sa: StudyArea) -> dict:
        return {"years": self.years, "tiger": self.tiger_year}

    def _acs(self, sa: StudyArea) -> tuple[pd.DataFrame, str]:
        http = session()
        key = os.environ.get("CENSUS_API_KEY", "").strip()
        errors = []
        for yr in self.years:
            url = f"https://api.census.gov/data/{yr}/acs/acs5"
            params = {"get": "NAME," + ",".join(ACS_VARS), "for": "block group:*",
                      "in": f"state:{sa.state_fips} county:{sa.county_fips} tract:*"}
            if key:
                params["key"] = key
            r = http.get(url, params=params, timeout=120)
            if r.status_code == 200:
                try:
                    return parse_acs(r.json(), yr), url
                except ValueError:
                    # Census answers some errors with HTTP 200 + an HTML page
                    title = re.search(r"<title>(.*?)</title>", r.text or "", re.DOTALL)
                    errors.append(f"{yr}: non-JSON response "
                                  f"({title.group(1).strip() if title else r.text[:80]!r})")
                    continue
            errors.append(f"{yr}: HTTP {r.status_code} {r.text[:120]}")
        hint = "" if key else " — CENSUS_API_KEY is not set (the API now requires a key)"
        raise SourceUnavailable("ACS failed: " + " | ".join(errors) + hint)

    def _tiger(self, sa: StudyArea) -> gpd.GeoDataFrame:
        y = self.tiger_year
        url = f"https://www2.census.gov/geo/tiger/TIGER{y}/BG/tl_{y}_{sa.state_fips}_bg.zip"
        dest = Path(self.cache.root) / "tiger" / f"tl_{y}_{sa.state_fips}_bg.zip"
        if not dest.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_suffix(".part")
            with session().get(url, stream=True, timeout=300) as r:
                r.raise_for_status()
                with open(tmp, "wb") as fh:
                    fh.writelines(r.iter_content(1 << 20))
            tmp.replace(dest)
        bg = gpd.read_file(f"zip://{dest}", bbox=sa.bbox)
        return bg[["GEOID", "geometry"]].to_crs("EPSG:4326")

    def _fetch(self, sa: StudyArea):
        acs, url = self._acs(sa)
        yr = int(acs["acs_year"].iat[0])
        prov = Provenance(
            layer=self.name,
            source=f"ACS {yr} 5-year (block group) + TIGER/Line {self.tiger_year} BG",
            url=url,
            vintage=f"ACS {yr - 4}–{yr}",
            licence="Public domain (US Census Bureau)",
            positional_accuracy_m=None,  # statistical units, not surveyed features
        )
        acs = derive_vulnerability(acs)
        gdf = clip_to_area(self._tiger(sa).merge(acs, on="GEOID", how="inner"), sa)
        if len(gdf):
            gdf["pop_density_km2"] = gdf["pop_total"] / (gdf.to_crs(sa.analysis_crs).area / 1e6)
            cov = {c: 100 * gdf[c].notna().mean() for c in VULN_COLS}
            low = [f"{c} {v:.0f}%" for c, v in cov.items() if v < 90]
            if low:
                prov.note("low variable coverage: " + ", ".join(low))
        return gdf.reset_index(drop=True), prov
