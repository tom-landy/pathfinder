"""Build a region pack.

    python build.py --region east-sussex [--osm path/to/extract.osm.pbf] [--refresh]

Reads regions/<region>.yaml, downloads what it needs into pipeline/cache, and writes
pipeline/out/<region>.sqlite plus pipeline/out/<region>-report.json.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import hashlib
import json
import os
import sys
import time

import numpy as np
import shapely
import yaml
from shapely.strtree import STRtree

from pathfinder_pipeline import graph as G
from pathfinder_pipeline import osm as O
from pathfinder_pipeline import pack, sources
from pathfinder_pipeline.elevation import Terrain50

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_layer(layer, region, cache, refresh):
    """Return a list of shapely geometries (WGS84) and a parallel list of values."""
    fmt = layer["format"]
    slug = layer["name"].lower().replace(" ", "_").replace("/", "_")
    if fmt == "rowmaps_zip":
        path = sources.download(layer["url"], os.path.join(cache, slug + ".zip"), refresh)
        geoms, vals = [], []
        for g, t in sources.read_rowmaps_zip(path):
            geoms.append(g)
            vals.append(t)
        return geoms, vals, path
    if fmt == "arcgis":
        path = sources.fetch_arcgis(layer["url"], region["bbox"], os.path.join(cache, slug + ".geojson"), refresh)
        geoms = [g for g, _ in sources.read_geojson(path)]
        return geoms, [True] * len(geoms), path
    raise ValueError(f"unknown layer format {fmt}")


def explode_lines(geoms, vals):
    out_g, out_v = [], []
    for g, v in zip(geoms, vals):
        parts = getattr(g, "geoms", [g])
        for p in parts:
            if p.geom_type == "LineString" and len(p.coords) >= 2:
                out_g.append(p)
                out_v.append(v)
    return out_g, out_v


def explode_polys(geoms):
    out = []
    for g in geoms:
        for p in getattr(g, "geoms", [g]):
            if p.geom_type == "Polygon":
                out.append(shapely.make_valid(p) if not p.is_valid else p)
    return out


def prow_reach(prow_xy, kept_edges, comp_of_edge, dropped_edges, no_pave_xy, tol=10.0, step=20.0):
    """Where do council rights of way end up? Length in km by outcome."""
    pts, wts = [], []
    for line in prow_xy:
        p = G.sample_points(np.asarray(line.coords), step)
        pts.append(p)
        wts.append(np.full(len(p), line.length / max(len(p), 1)))
    pts = np.vstack(pts)
    wts = np.concatenate(wts)
    P = shapely.points(pts)
    outcome = np.full(len(pts), 4)  # 4 = nothing walkable in OSM

    def near(lines):
        if not lines:
            return np.zeros(len(pts), dtype=bool)
        pi, _ = STRtree(lines).query(P, predicate="dwithin", distance=tol)
        m = np.zeros(len(pts), dtype=bool)
        m[pi] = True
        return m

    no_pave = near(no_pave_xy)
    outcome[no_pave] = 3
    dropped = near([shapely.LineString(e.xy) for e in dropped_edges])
    outcome[dropped] = 2
    main_lines = [shapely.LineString(e.xy) for e, c in zip(kept_edges, comp_of_edge) if c == 0]
    other_lines = [shapely.LineString(e.xy) for e, c in zip(kept_edges, comp_of_edge) if c != 0]
    outcome[near(other_lines)] = 1
    outcome[near(main_lines)] = 0
    names = ["main_network", "small_network_kept", "small_network_dropped", "only_road_without_pavement",
             "not_in_osm_walking_graph"]
    return {names[i]: round(float(wts[outcome == i].sum()) / 1000, 1) for i in range(5)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--region", required=True)
    ap.add_argument("--osm", help="use this .osm.pbf instead of downloading")
    ap.add_argument("--refresh", action="store_true", help="download sources again")
    ap.add_argument("--out", default=os.path.join(HERE, "out"))
    ap.add_argument("--pavement", choices=["strict", "connectors"],
                    help="override the region's pavement rule (build.pavement_rule)")
    args = ap.parse_args()

    with open(os.path.join(ROOT, "regions", f"{args.region}.yaml")) as f:
        region = yaml.safe_load(f)
    cache = os.path.join(HERE, "cache", region["id"])
    shared = os.path.join(HERE, "cache", "gb")
    os.makedirs(cache, exist_ok=True)
    bbox = region["bbox"]
    build_cfg = region.get("build", {})
    min_component_m = build_cfg.get("min_component_m", 1000)
    pavement_rule = args.pavement or build_cfg.get("pavement_rule", "strict")
    connector_max_m = build_cfg.get("connector_max_m", 400)
    report = {"region": region["id"], "built": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
              "pavement_rule": pavement_rule, "connector_max_m": connector_max_m}

    # OSM
    osm_path = args.osm or sources.download(region["osm"]["url"], os.path.join(cache, "extract.osm.pbf"), args.refresh)
    log(f"reading OSM {osm_path}")
    data = O.read(osm_path, connectors=pavement_rule == "connectors")
    report["osm"] = dict(data.header, sha256=sha256(osm_path), ways_walkable=len(data.ways))
    excl = collections.Counter()
    for (reason, hw), n in data.excluded.items():
        excl[f"{reason}:{hw}"] += n
    report["osm"]["ways_excluded"] = dict(sorted(excl.items(), key=lambda kv: -kv[1]))
    log(f"{len(data.ways)} walkable ways, {len(data.pois)} POIs, {len(data.no_pavement_roads)} roads left out for no pavement")

    proj = G.Projector(bbox)
    edges = G.split_ways(data)
    G.project_edges(edges, proj)
    log(f"{len(edges)} raw edges, {sum(e.length_m for e in edges) / 1000:.0f} km")

    # Overlays
    report["layers"] = {}
    prow_lines_xy = []
    for layer in region.get("layers", []):
        log(f"layer {layer['role']}: {layer['name']}")
        geoms, vals, path = load_layer(layer, region, cache, args.refresh)
        report["layers"][layer["name"]] = {"features": len(geoms), "sha256": sha256(path)}
        role = layer["role"]
        if role == "access_land":
            polys = [proj.geom(p) for p in explode_polys(geoms)]
            hits = G.match_polygons(edges, polys)
            for e, h in zip(edges, hits):
                e.is_access_land = e.is_access_land or bool(h)
            continue
        lines, lvals = explode_lines(geoms, vals)
        lines_xy = [proj.geom(l) for l in lines]
        if role == "prow":
            prow_lines_xy.extend(lines_xy)
        hits = G.match_lines(edges, lines_xy, lvals, layer.get("match_m", 10))
        for e, h in zip(edges, hits):
            if h is None:
                continue
            if role == "prow":
                e.prow_type = h
            elif role == "trail":
                e.is_trail = True
            elif role == "coast":
                e.is_coast = True
        report["layers"][layer["name"]]["edges_matched"] = sum(h is not None for h in hits)

    # Elevation
    node_z = {}
    for src in region.get("elevation", []):
        if src["format"] != "os_terrain50_zip":
            continue
        zpath = sources.download(src["url"], os.path.join(shared if src.get("cache_shared") else cache,
                                                         "terr50_gagg_gb.zip"), args.refresh)
        log("elevation: OS Terrain 50")
        dem = Terrain50(zpath, bbox)
        report["elevation"] = {"source": src["name"], "tiles": dem.tiles_loaded}
        G.add_elevation(edges, dem, node_z)
        break

    # Graph clean-up
    edges = G.merge_degree_two(edges)
    log(f"{len(edges)} edges after merging")
    if pavement_rule == "connectors":
        long_lanes = [e for e in edges if e.road_class == O.NO_PAVEMENT and e.length_m > connector_max_m]
        data.no_pavement_roads.extend(e.coords for e in long_lanes)
        edges = [e for e in edges if not (e.road_class == O.NO_PAVEMENT and e.length_m > connector_max_m)]
        conn = [e for e in edges if e.road_class == O.NO_PAVEMENT]
        report["connectors"] = {"kept": len(conn), "kept_km": round(sum(e.length_m for e in conn) / 1000, 1),
                                "dropped_longer_than_max": len(long_lanes)}
        log(f"connectors: {report['connectors']}")
    poi_like = set()
    edges = G.prune_dead_ends(edges, poi_like)
    comp, comp_len = G.components(edges)
    kept = [e for e in edges if comp_len[comp[e.a]] >= min_component_m]
    dropped = [e for e in edges if comp_len[comp[e.a]] < min_component_m]
    report["components"] = {
        "total": len(comp_len),
        "kept": sum(l >= min_component_m for l in comp_len),
        "largest_km": round(comp_len[0] / 1000, 1),
        "kept_outside_largest_km": round(sum(l for l in comp_len[1:] if l >= min_component_m) / 1000, 1),
        "dropped_km": round(sum(l for l in comp_len if l < min_component_m) / 1000, 1),
    }
    log(f"components: {report['components']}")

    if prow_lines_xy:
        no_pave_xy = [shapely.LineString(proj.xy(c)) for c in data.no_pavement_roads]
        prow_tol = next((l.get("match_m", 10) for l in region["layers"] if l["role"] == "prow"), 10)
        report["prow_reach_km"] = prow_reach(prow_lines_xy, kept, [comp[e.a] for e in kept], dropped, no_pave_xy,
                                             tol=prow_tol)
        log(f"rights of way reach (km): {report['prow_reach_km']}")

    G.simplify(kept, None)

    # Number nodes densely.
    ids = {}
    for e in kept:
        for n in (e.a, e.b):
            if n not in ids:
                ids[n] = len(ids)
    coord_of = {}
    for e in kept:
        coord_of.setdefault(e.a, e.coords[0])
        coord_of.setdefault(e.b, e.coords[-1])
    nodes = [(ids[n], coord_of[n][1], coord_of[n][0], round(node_z[n], 1) if n in node_z else None) for n in ids]

    edge_rows = []
    for i, e in enumerate(kept):
        edge_rows.append((
            i, ids[e.a], ids[e.b], round(e.length_m, 1), round(e.ascent_m, 1), round(e.descent_m, 1),
            e.road_class, e.surface, int(e.road_class != O.PATH), int(e.is_steps), int(e.prow_type > 0),
            e.prow_type, int(e.is_access_land), int(e.is_trail), int(e.is_coast), e.stiles, e.gates,
            pack.encode_polyline(e.coords),
        ))

    # Snap POIs to the nearest kept node with a grid hash.
    node_list = list(ids)
    nxy = proj.xy([coord_of[n] for n in node_list])
    cell = 200.0
    grid = collections.defaultdict(list)
    for i, (x, y) in enumerate(nxy):
        grid[(int(x // cell), int(y // cell))].append(i)
    poi_rows = []
    pxy = proj.xy([(p.lon, p.lat) for p in data.pois]) if data.pois else []
    for p, (x, y) in zip(data.pois, pxy):
        cx, cy = int(x // cell), int(y // cell)
        best, bd = None, 1e18
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for i in grid.get((cx + dx, cy + dy), ()):
                    d = (nxy[i][0] - x) ** 2 + (nxy[i][1] - y) ** 2
                    if d < bd:
                        best, bd = i, d
        if best is None:
            continue  # more than ~200 m from the network
        poi_rows.append((len(poi_rows), p.type, p.name, round(p.lat, 6), round(p.lon, 6), ids[node_list[best]],
                         round(bd ** 0.5, 1), p.opening_hours, p.osm))
    report["pois"] = dict(collections.Counter(r[1] for r in poi_rows))
    report["pois_dropped_far_from_network"] = len(data.pois) - len(poi_rows)

    attributions = [region["osm"]["attribution"]] + [l["attribution"].strip() for l in region.get("layers", [])]
    attributions += [s["attribution"] for s in region.get("elevation", []) if "attribution" in s]
    meta = {
        "region": region["id"], "name": region["name"], "bbox": bbox, "build_date": report["built"],
        "schema_version": "1", "osm_replication_timestamp": data.header.get("replication_timestamp", ""),
        "attributions": sorted(set(attributions)),
        "licences": sorted({region["osm"]["licence"]} | {l["licence"] for l in region.get("layers", [])}),
    }
    out_path = os.path.join(args.out, f"{region['id']}.sqlite")
    pack.write(out_path, nodes, edge_rows, poi_rows, meta)
    report["pack"] = {"nodes": len(nodes), "edges": len(edge_rows), "pois": len(poi_rows),
                      "size_mb": round(os.path.getsize(out_path) / 1e6, 2)}
    with open(os.path.join(args.out, f"{region['id']}-report.json"), "w") as f:
        json.dump(report, f, indent=2)
    log(f"wrote {out_path}: {report['pack']}")


if __name__ == "__main__":
    sys.exit(main())
