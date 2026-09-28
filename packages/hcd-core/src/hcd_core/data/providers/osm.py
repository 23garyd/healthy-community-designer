"""Pedestrian network from OpenStreetMap via Overpass (three-mirror fallback)."""
from __future__ import annotations

import geopandas as gpd
import networkx as nx
import shapely

from hcd_core.data.base import DataProvider, clip_to_area, empty_gdf
from hcd_core.data.http import OVERPASS_MIRRORS, overpass
from hcd_core.data.provenance import Provenance
from hcd_core.models.study_area import StudyArea

PED_HIGHWAYS = (
    "footway", "path", "pedestrian", "living_street", "steps", "residential",
    "unclassified", "tertiary", "secondary", "primary", "service", "track", "cycleway",
    "crossing",
)


def ped_query(bbox: tuple[float, float, float, float]) -> str:
    xmin, ymin, xmax, ymax = bbox
    hw = "|".join(PED_HIGHWAYS)
    return (
        f'[out:json][timeout:180];\n'
        f'way["highway"~"^({hw})$"]["foot"!="no"]["access"!="private"]'
        f"({ymin},{xmin},{ymax},{xmax});\n"
        f"(._;>;);\nout body;"
    )


def ways_to_edges(js: dict) -> tuple[gpd.GeoDataFrame, nx.Graph]:
    nodes = {e["id"]: (e["lon"], e["lat"]) for e in js.get("elements", []) if e["type"] == "node"}
    G = nx.Graph()
    rows = []
    for w in (e for e in js.get("elements", []) if e["type"] == "way"):
        nds = [n for n in w.get("nodes", []) if n in nodes]
        if len(nds) < 2:
            continue
        nx.add_path(G, nds)
        tags = w.get("tags", {})
        rows.append({
            "osm_id": w["id"],
            "highway": tags.get("highway"),
            "name": tags.get("name"),
            "u": nds[0],
            "v": nds[-1],
            "geometry": shapely.LineString([nodes[n] for n in nds]),
        })
    if not rows:
        return empty_gdf(), G
    return gpd.GeoDataFrame(rows, crs="EPSG:4326"), G


class PedNetworkProvider(DataProvider):
    """Walkable ways as LineStrings. Connectivity stats go into provenance notes.

    M2 builds the routable graph (walk-sheds); M1 only needs extent and connectivity.
    """

    name = "ped_network"
    version = "1"

    def params(self, sa: StudyArea) -> dict:
        return {"highways": PED_HIGHWAYS}

    def _fetch(self, sa: StudyArea):
        js, mirror = overpass(ped_query(sa.bbox))
        prov = Provenance(
            layer=self.name,
            source="OpenStreetMap via Overpass",
            url=mirror,
            vintage=f"live ({js.get('osm3s', {}).get('timestamp_osm_base', 'unknown')})",
            licence="ODbL 1.0",
            positional_accuracy_m=10.0,
        )
        if mirror != OVERPASS_MIRRORS[0]:
            prov.note(f"served by fallback mirror {mirror}")
        gdf, G = ways_to_edges(js)
        if G.number_of_nodes():
            comps = sorted((len(c) for c in nx.connected_components(G)), reverse=True)
            prov.note(
                f"{len(comps)} components; largest {100 * comps[0] / G.number_of_nodes():.1f}% "
                "of nodes"
            )
        gdf = clip_to_area(gdf, sa)
        if len(gdf):
            gdf["length_m"] = gdf.to_crs(sa.analysis_crs).length
            gdf["positional_accuracy_m"] = prov.positional_accuracy_m
        return gdf.reset_index(drop=True), prov
