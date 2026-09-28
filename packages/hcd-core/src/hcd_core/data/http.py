"""HTTP plumbing shared by providers: ArcGIS REST pagination, Overpass mirror rotation.

Both patterns are carried over from spike 001 / RoundaboutDesigner's OsmService.cs.
"""
from __future__ import annotations

import logging
import time
import warnings

import geopandas as gpd
import requests

from hcd_core import __version__

log = logging.getLogger(__name__)

USER_AGENT = f"healthy-community-designer/{__version__} (hcd-core)"


class TruncatedResultWarning(UserWarning):
    """A paginated query stopped at max_pages; the result is incomplete."""


class SourceUnavailable(RuntimeError):
    """Every endpoint for a source failed."""


def session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT})
    return s


def arcgis_query(
    base_url: str,
    *,
    where: str = "1=1",
    bbox: tuple[float, float, float, float] | None = None,
    out_fields: str = "*",
    page_size: int = 1000,
    order_by: str = "OBJECTID",
    max_pages: int = 100,
    http: requests.Session | None = None,
    timeout: int = 180,
) -> tuple[gpd.GeoDataFrame, bool]:
    """Paginated ArcGIS FeatureServer/MapServer query → (WGS84 GeoDataFrame, truncated).

    ArcGIS caps each response at maxRecordCount and does so *silently*. Rule from the
    spike: always paginate, always order by a stable key, and warn loudly if max_pages
    is hit (backlog M1).
    """
    http = http or session()
    params: dict = {
        "where": where,
        "outFields": out_fields,
        "outSR": 4326,
        "f": "geojson",
        "returnGeometry": "true",
        "orderByFields": order_by,
        "resultRecordCount": page_size,
    }
    if bbox is not None:
        params |= {
            "geometry": ",".join(f"{v:.6f}" for v in bbox),
            "geometryType": "esriGeometryEnvelope",
            "spatialRel": "esriSpatialRelIntersects",
            "inSR": 4326,
        }
    feats: list[dict] = []
    offset = 0
    truncated = True
    for _ in range(max_pages):
        r = http.get(base_url.rstrip("/") + "/query",
                     params=params | {"resultOffset": offset}, timeout=timeout)
        r.raise_for_status()
        js = r.json()
        if "error" in js:
            raise SourceUnavailable(f"ArcGIS error from {base_url}: {js['error']}")
        batch = js.get("features", [])
        feats.extend(batch)
        exceeded = js.get("exceededTransferLimit") or js.get("properties", {}).get(
            "exceededTransferLimit"
        )
        if len(batch) < page_size and not exceeded:
            truncated = False
            break
        offset += len(batch) or page_size
    if truncated:
        warnings.warn(
            f"{base_url}: stopped at max_pages={max_pages} ({len(feats)} features); "
            "result is TRUNCATED",
            TruncatedResultWarning,
            stacklevel=2,
        )
    if not feats:
        return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326"), truncated
    return gpd.GeoDataFrame.from_features(feats, crs="EPSG:4326"), truncated


OVERPASS_MIRRORS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
)


def overpass(
    query: str,
    *,
    mirrors: tuple[str, ...] = OVERPASS_MIRRORS,
    http: requests.Session | None = None,
    timeout: int = 180,
    backoff_s: float = 2.0,
) -> tuple[dict, str]:
    """POST an Overpass QL query, trying each mirror in turn → (json, mirror_used)."""
    http = http or session()
    errors = []
    for url in mirrors:
        try:
            r = http.post(url, data={"data": query}, timeout=timeout)
            if r.status_code == 200:
                js = r.json()
                if js.get("remark", "").lower().startswith(("runtime error", "error")):
                    raise SourceUnavailable(js["remark"])
                return js, url
            errors.append(f"{url} → HTTP {r.status_code}")
        except (requests.RequestException, ValueError, SourceUnavailable) as e:
            errors.append(f"{url} → {type(e).__name__}: {e}")
        log.warning("overpass mirror failed: %s", errors[-1])
        if backoff_s:
            time.sleep(backoff_s)
    raise SourceUnavailable("all Overpass mirrors failed: " + " | ".join(errors))
