"""Small builders for synthetic graphs. Coordinates are lon/lat near 0°E 51°N; 1e-5 deg lat ≈ 1.1 m."""
from __future__ import annotations

from pathfinder_pipeline import graph as G
from pathfinder_pipeline import osm as O

BBOX = [-0.05, 50.95, 0.05, 51.05]
PROJ = G.Projector(BBOX)
M_LAT = 1 / 111_200  # degrees of latitude per metre
M_LON = 1 / 70_000   # degrees of longitude per metre at 51°N (approx.)


def pt(x_m, y_m):
    """(lon, lat) for a point x_m east and y_m north of 0°E 51°N."""
    return (x_m * M_LON, 51.0 + y_m * M_LAT)


def way(osm_id, node_ids, pts_m, road_class=O.PATH, **kw):
    return O.Way(osm_id, list(node_ids), [pt(x, y) for x, y in pts_m], road_class, O.SURFACE_UNKNOWN,
                 False, 0, **kw)


def build(ways, barriers=None):
    data = O.OsmData(ways=ways, barrier_nodes=barriers or {})
    ids = G.NodeIds()
    edges = G.split_ways(data, ids)
    G.project_edges(edges, PROJ)
    return data, ids, edges
