"""Building footprints — Overture Maps via DuckDB httpfs (no credentials).

duckdb is bundled with QGIS 3.44 (decision 0005) and is an optional extra for
hcd-core (`pip install hcd-core[overture]`); it is imported lazily.
"""
from __future__ import annotations

import geopandas as gpd
import shapely

from hcd_core.data.base import DataProvider, clip_to_area, empty_gdf
from hcd_core.data.provenance import Provenance
from hcd_core.models.study_area import StudyArea

# Pinned for reproducibility (SOW §4.1 principle 4). Overture retires releases after
# roughly two months — 2026-07-22.0 (used by spike 001) was gone by 2026-09-28 — so when
# the pin has been retired the provider falls back to the newest available release and
# says so in provenance. The cache keeps the originally fetched data reproducible.
OVERTURE_RELEASE = "2026-09-23.1"
OVERTURE_BUCKET = "s3://overturemaps-us-west-2/release"
OVERTURE_S3 = OVERTURE_BUCKET + "/{release}/theme=buildings/type=building/*"


def available_releases(con) -> list[str]:
    rows = con.execute(
        f"SELECT DISTINCT split_part(file, '/', 5) AS r FROM glob("
        f"'{OVERTURE_BUCKET}/*/theme=buildings/type=building/part-00000*') ORDER BY r"
    ).fetchall()
    return [r[0] for r in rows]


class BuildingsProvider(DataProvider):
    name = "buildings"
    version = "1"

    def __init__(self, *args, release: str = OVERTURE_RELEASE, **kw):
        super().__init__(*args, **kw)
        self.release = release

    def params(self, sa: StudyArea) -> dict:
        return {"release": self.release}

    def _fetch(self, sa: StudyArea):
        prov = Provenance(
            layer=self.name,
            source=f"Overture Maps buildings {self.release}",
            url=OVERTURE_S3.format(release=self.release),
            vintage=self.release,
            licence="ODbL 1.0 / CDLA-Permissive-2.0 (per-feature sources)",
            positional_accuracy_m=3.0,
        )
        try:
            import duckdb
        except ImportError as e:
            raise RuntimeError("buildings provider needs duckdb: pip install duckdb") from e

        xmin, ymin, xmax, ymax = sa.bbox
        con = duckdb.connect()
        try:
            con.execute("INSTALL httpfs; LOAD httpfs; SET s3_region='us-west-2'; "
                        "SET enable_progress_bar=false;")
            release = self.release
            avail = available_releases(con)
            if avail and release not in avail:
                release = avail[-1]
                prov.note(f"pinned release {self.release} retired upstream; used {release}")
                prov.source = f"Overture Maps buildings {release}"
                prov.url = OVERTURE_S3.format(release=release)
                prov.vintage = release
            df = con.execute(
                f"""
                SELECT id, height, num_floors, class, subtype, geometry
                FROM read_parquet(?, hive_partitioning=1)
                WHERE bbox.xmax >= {xmin} AND bbox.xmin <= {xmax}
                  AND bbox.ymax >= {ymin} AND bbox.ymin <= {ymax}
                """,
                [OVERTURE_S3.format(release=release)],
            ).df()
        finally:
            con.close()
        if len(df) == 0:
            return empty_gdf(), prov
        # DuckDB returns BLOBs as bytearray; shapely.from_wkb wants bytes.
        wkb = df.pop("geometry").map(lambda b: bytes(b) if b is not None else None)
        gdf = gpd.GeoDataFrame(df, geometry=shapely.from_wkb(wkb), crs="EPSG:4326")
        gdf = clip_to_area(gdf, sa)
        gdf["positional_accuracy_m"] = prov.positional_accuracy_m
        return gdf.reset_index(drop=True), prov
