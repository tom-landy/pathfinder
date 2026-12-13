"""Build a region pack.

    python build.py --region east-sussex [--osm path/to/extract.osm.pbf] [--refresh]

Reads regions/<region>.yaml, downloads what it needs into pipeline/cache, and writes
pipeline/out/<region>.sqlite plus pipeline/out/<region>-report.json.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import re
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

# Points of interest worth pinning into the graph. Stiles and gates are barriers and come from the edges.
PIN_TYPES = {"cafe", "pub", "toilets", "bench", "viewpoint", "car_park", "station", "bus_stop"}
# Places (castles, nature reserves, estates) are often big areas whose middle is far from any path, so they are not
# pinned onto an edge: they get the nearest kept node within this distance.
PLACE_SNAP_MAX_M = 1500
PLACE_MERGE_M = 1500
NETWORK_ORDER = {"iwn": 0, "nwn": 1, "rwn": 2, "lwn": 3}


def dedupe_places(places, proj):
    """One place per name nearby: a castle mapped as both a node and an area, or an estate in several parts,
    becomes one. Keeps the one with an operator, then relations and areas over nodes, and carries the operator
    over from a duplicate if the kept one has none."""
    if not places:
        return []
    xy = proj.xy([(p.lon, p.lat) for p in places])
    by_name = collections.defaultdict(list)
    for i, p in enumerate(places):
        by_name[" ".join(p.name.lower().split())].append(i)
    out = []
    for idx in by_name.values():
        idx.sort(key=lambda i: (places[i].operator is None, "rwn".index(places[i].osm[0]), places[i].osm))
        kept = []
        for i in idx:
            near = [k for k in kept if np.hypot(*(xy[i] - xy[k])) <= PLACE_MERGE_M]
            if not near:
                kept.append(i)
            elif places[near[0]].operator is None and places[i].operator:
                places[near[0]].operator = places[i].operator
        out += [places[i] for i in kept]
    # Parts of a bigger place ("Battle Abbey Dormitory", "Lewes Castle - Shell Keep") are dropped when the whole
    # place is nearby.
    pos = {id(p): xy[i] for i, p in enumerate(places)}
    names = [(" ".join(p.name.lower().split()), p) for p in out]
    parts = set()
    for n, p in names:
        for m, q in names:
            if p is not q and len(m) < len(n) and n.startswith(m + " ") or (p is not q and n.startswith(m + " -")):
                if np.hypot(*(pos[id(p)] - pos[id(q)])) <= PLACE_MERGE_M:
                    parts.add(id(p))
    return [p for p in out if id(p) not in parts]


def walk_rows(data, proj):
    """Named walking routes: member ways merged into continuous pieces, simplified, clipped to what the extract
    holds (routes that leave the county keep only their part inside it)."""
    rows = []
    for w in sorted(data.walks, key=lambda w: (NETWORK_ORDER.get(w.network, 4), w.name)):
        lines = [data.way_coords[i] for i in w.way_ids if len(data.way_coords.get(i, [])) >= 2]
        if not lines:
            continue
        merged = shapely.line_merge(shapely.MultiLineString(lines))
        parts = list(merged.geoms) if hasattr(merged, "geoms") else [merged]
        length = sum(proj.geom(g).length for g in parts)
        if length < 500:
            continue
        parts = [shapely.simplify(g, 0.00004) for g in parts]  # about 3 to 4 m
        allc = np.concatenate([np.asarray(g.coords) for g in parts])
        bbox = [round(float(v), 5) for v in (allc[:, 0].min(), allc[:, 1].min(), allc[:, 0].max(), allc[:, 1].max())]
        rows.append((len(rows), w.name, w.network, w.operator, w.ref, round(length),
                     json.dumps(bbox), json.dumps([pack.encode_polyline(list(g.coords)) for g in parts]),
                     f"r{w.osm_id}"))
    return rows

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


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def load_layer(layer, region, cache, refresh, unknown):
    """Return shapely geometries (WGS84), a parallel list of values, and the cached file path."""
    fmt = layer["format"]
    if fmt == "rowmaps_zip":
        path = sources.download(layer["url"], os.path.join(cache, slug(layer["name"]) + ".zip"), refresh)
        geoms, vals = [], []
        for g, t in sources.read_rowmaps_zip(path, unknown):
            geoms.append(g)
            vals.append(t)
        return geoms, vals, path
    if fmt == "arcgis":
        path = sources.fetch_arcgis(layer["url"], region["bbox"], os.path.join(cache, slug(layer["name"]) + ".geojson"),
                                    refresh)
        geoms = [g for g, _ in sources.read_geojson(path)]
        return geoms, [1] * len(geoms), path
    raise ValueError(f"unknown layer format {fmt}")


def explode_lines(geoms, vals):
    out_g, out_v = [], []
    for g, v in zip(geoms, vals):
        for p in getattr(g, "geoms", [g]):
            if p.geom_type == "LineString" and len(p.coords) >= 2:
                out_g.append(p)
                out_v.append(v)
    return out_g, out_v


def explode_polys(geoms):
    out = []
    for g in geoms:
        for p in getattr(g, "geoms", [g]):
            if p.geom_type == "Polygon":
                out.append(p if p.is_valid else shapely.make_valid(p))
    return out


def prow_reach(prow_xy, kept_edges, comp_of_edge, dropped_edges, no_pave_xy, tol=10.0, step=20.0):
    """Where do council rights of way end up? Length in km by outcome.

    Proximity only, so it slightly over-credits the main network where a path crosses it, and pruned
    short dead ends count as not in the graph.
    """
    names = ["main_network", "small_network_kept", "small_network_dropped", "only_road_without_pavement",
             "not_in_osm_walking_graph"]
    if not prow_xy:
        return {n: 0.0 for n in names}
    pts, wts = [], []
    for line in prow_xy:
        p = G.sample_points(np.asarray(line.coords), step)
        pts.append(p)
        wts.append(np.full(len(p), line.length / max(len(p), 1)))
    pts = np.vstack(pts)
    wts = np.concatenate(wts)
    P = shapely.points(pts)
    outcome = np.full(len(pts), 4)

    def near(lines):
        m = np.zeros(len(pts), dtype=bool)
        if lines:
            pi, _ = STRtree(lines).query(P, predicate="dwithin", distance=tol)
            m[pi] = True
        return m

    outcome[near(no_pave_xy)] = 3
    outcome[near([shapely.LineString(e.xy) for e in dropped_edges])] = 2
    outcome[near([shapely.LineString(e.xy) for e, c in zip(kept_edges, comp_of_edge) if c != 0])] = 1
    outcome[near([shapely.LineString(e.xy) for e, c in zip(kept_edges, comp_of_edge) if c == 0])] = 0
    return {names[i]: round(float(wts[outcome == i].sum()) / 1000, 1) for i in range(5)}


def km(edges):
    return round(sum(e.length_m for e in edges) / 1000, 1)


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
    cfg = region.get("build", {})
    min_component_m = cfg.get("min_component_m", 1000)
    pavement_rule = args.pavement or cfg.get("pavement_rule", "strict")
    lane_caps = {O.LANE_OTHER: cfg.get("connector_max_m", 400),
                 O.LANE_TERTIARY: cfg.get("connector_max_tertiary_m", 200),
                 O.LANE_TERTIARY_FAST: cfg.get("connector_max_tertiary_fast_m", 200)}
    poi_max_m = cfg.get("poi_snap_max_m", 200)
    report = {"region": region["id"], "built": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
              "pavement_rule": pavement_rule, "connector_caps_m": lane_caps}

    # OSM
    osm_path = args.osm or sources.download(region["osm"]["url"], os.path.join(cache, "extract.osm.pbf"), args.refresh)
    log(f"reading OSM {osm_path}")
    data = O.read(osm_path, connectors=pavement_rule == "connectors")
    excl = collections.Counter()
    for (reason, hw), n in data.excluded.items():
        excl[f"{reason}:{hw}"] += n
    report["osm"] = dict(data.header, sha256=sha256(osm_path), ways_walkable=len(data.ways),
                         barriers=dict(collections.Counter(data.barrier_nodes.values())),
                         ways_excluded=dict(sorted(excl.items(), key=lambda kv: -kv[1])))
    log(f"{len(data.ways)} walkable ways, {len(data.pois)} POIs, {len(data.no_pavement_roads)} roads left out for no pavement")

    ids = G.NodeIds()
    proj = G.Projector(bbox)
    edges = G.split_ways(data, ids)
    G.project_edges(edges, proj)
    log(f"{len(edges)} raw edges, {km(edges):.0f} km")

    # Green space from OSM
    green = [proj.geom(p) for p in explode_polys(O.read_green(osm_path))]
    hits = G.match_polygons(edges, green)
    for e, h in zip(edges, hits):
        e.is_green = bool(h)
    report["green"] = {"areas": len(green), "edges": int(sum(hits))}
    log(f"green: {len(green)} areas, {sum(hits)} edges")

    # Overlays
    report["layers"] = {}
    prow_lines_xy = []
    unknown_codes = collections.Counter()
    for layer in region.get("layers", []):
        log(f"layer {layer['role']}: {layer['name']}")
        geoms, vals, path = load_layer(layer, region, cache, args.refresh, unknown_codes)
        info = report["layers"][layer["name"]] = {"features": len(geoms), "sha256": sha256(path)}
        role = layer["role"]
        if role == "access_land":
            polys = [proj.geom(p) for p in explode_polys(geoms)]
            hits = G.match_polygons(edges, polys)
            for e, h in zip(edges, hits):
                e.is_access_land = e.is_access_land or bool(h)
            info["edges_matched"] = int(sum(hits))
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
        info["edges_matched"] = sum(h is not None for h in hits)
    if unknown_codes:
        report["prow_unknown_type_codes"] = dict(unknown_codes)

    # Tracks with no sign that walkers may use them: often private farm tracks in England and Wales.
    tracks = [e for e in edges if e.highway == "track"]
    report["tracks_km"] = {
        "total": km(tracks),
        "no_prow_no_access_land_no_foot_tag": km([e for e in tracks if e.prow_type == 0 and not e.is_access_land
                                                   and not e.foot_tagged]),
    }

    # Clean-up, part 1: merge, then drop connector lanes longer than their cap.
    edges = G.merge_degree_two(edges)
    if pavement_rule == "connectors":
        def over(e):
            return e.road_class in O.NO_PAVEMENT_CLASSES and e.length_m > lane_caps[e.lane]
        too_long = [e for e in edges if over(e)]
        data.no_pavement_roads.extend(e.coords for e in too_long)
        edges = [e for e in edges if not over(e)]
        conn = [e for e in edges if e.road_class == O.NO_PAVEMENT]
        fast = [e for e in edges if e.road_class == O.NO_PAVEMENT_FAST]
        report["connectors"] = {"kept": len(conn), "kept_km": km(conn), "fast_kept": len(fast),
                                "fast_kept_km": km(fast), "dropped_longer_than_cap": len(too_long)}
        log(f"connectors: {report['connectors']}")

    # Pin POIs into the graph so merging and pruning keep them, and routes end at them.
    pin_pois = [p for p in data.pois if p.type in PIN_TYPES]
    pxy = proj.xy([(p.lon, p.lat) for p in pin_pois]) if pin_pois else np.zeros((0, 2))
    edges, poi_node, poi_dist = G.pin_points(edges, pxy, ids, max_m=poi_max_m)
    pins = {n for n in poi_node if n is not None}
    G.count_barriers(edges, data.barrier_nodes)

    # Clean-up, part 2.
    edges = G.prune_dead_ends(edges, pins)
    edges = G.merge_degree_two(edges, keep=pins)
    log(f"{len(edges)} edges after clean-up")
    comp, comp_len = G.components(edges)
    kept = [e for e in edges if comp_len[comp[e.a]] >= min_component_m]
    dropped = [e for e in edges if comp_len[comp[e.a]] < min_component_m]
    report["components"] = {
        "total": len(comp_len),
        "kept": sum(l >= min_component_m for l in comp_len),
        "largest_km": round(comp_len[0] / 1000, 1) if comp_len else 0.0,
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

    # Elevation, on the final edges.
    node_z = {}
    used_elevation = []
    for src in region.get("elevation", []):
        if src["format"] != "os_terrain50_zip":
            continue
        zpath = sources.download(src["url"], os.path.join(shared if src.get("cache_shared") else cache,
                                                         "terr50_gagg_gb.zip"), args.refresh)
        log(f"elevation: {src['name']}")
        dem = Terrain50(zpath, bbox)
        report["elevation"] = {"source": src["name"], "tiles": dem.tiles_loaded}
        G.add_elevation(kept, dem, node_z)
        used_elevation.append(src)
        break

    G.simplify(kept)

    # Number nodes densely.
    nid = {}
    coord_of = {}
    for e in kept:
        for n, c in ((e.a, e.coords[0]), (e.b, e.coords[-1])):
            if n not in nid:
                nid[n] = len(nid)
                coord_of[n] = c
    nodes = [(nid[n], coord_of[n][1], coord_of[n][0], round(node_z[n], 1) if n in node_z else None) for n in nid]
    edge_rows = [(
        i, nid[e.a], nid[e.b], round(e.length_m, 1), round(e.ascent_m, 1), round(e.descent_m, 1),
        e.road_class, e.surface, int(e.road_class != O.PATH), int(e.is_steps), int(e.prow_type > 0),
        e.prow_type, int(e.is_access_land), int(e.is_trail), int(e.is_coast), int(e.is_green), e.stiles, e.gates,
        pack.encode_polyline(e.coords),
    ) for i, e in enumerate(kept)]

    # POIs: pinned ones at their node; stiles and gates only where they sit on a kept edge.
    poi_rows = []
    dropped_pois = collections.Counter()
    for p, n, d in zip(pin_pois, poi_node, poi_dist):
        if n is None:
            dropped_pois["far_from_network"] += 1
        elif n not in nid:
            dropped_pois["network_dropped"] += 1
        else:
            poi_rows.append((len(poi_rows), p.type, p.name, round(p.lat, 6), round(p.lon, 6), nid[n], round(d, 1),
                             p.opening_hours, p.osm))
    on_graph = {n for e in kept for n in e.nodes}
    barrier_ids = [n for n, k in data.barrier_nodes.items() if k in ("stile", "gate") and n in on_graph]
    if barrier_ids and nid:
        node_keys = list(nid)
        tree = STRtree(shapely.points(proj.xy([coord_of[n] for n in node_keys])))
        bpts = shapely.points(proj.xy([data.barrier_coords[n] for n in barrier_ids]))
        (bi, ni), bd = tree.query_nearest(bpts, return_distance=True, all_matches=False)
        for b, n, d in zip(bi, ni, bd):
            lon, lat = data.barrier_coords[barrier_ids[b]]
            poi_rows.append((len(poi_rows), data.barrier_nodes[barrier_ids[b]], None, round(lat, 6), round(lon, 6),
                             nid[node_keys[n]], round(float(d), 1), None, f"n{barrier_ids[b]}"))
    places = dedupe_places([p for p in data.pois if p.type == "place"], proj)
    if places and nid:
        node_keys = list(nid)
        tree = STRtree(shapely.points(proj.xy([coord_of[n] for n in node_keys])))
        ppts = shapely.points(proj.xy([(p.lon, p.lat) for p in places]))
        (pi, ni), pd = tree.query_nearest(ppts, return_distance=True, all_matches=False)
        for i, n, d in zip(pi, ni, pd):
            p = places[i]
            if d > PLACE_SNAP_MAX_M:
                dropped_pois["place_far_from_network"] += 1
                continue
            poi_rows.append((len(poi_rows), "place", p.name, round(p.lat, 6), round(p.lon, 6), nid[node_keys[n]],
                             round(float(d), 1), p.opening_hours, p.osm, p.subtype, p.operator))
    report["places"] = dict(collections.Counter(r[9] for r in poi_rows if r[1] == "place"))
    walks = walk_rows(data, proj)
    report["walks"] = {"count": len(walks), "km": round(sum(r[5] for r in walks) / 1000)}
    report["pois"] = dict(collections.Counter(r[1] for r in poi_rows))
    report["pois_dropped"] = dict(dropped_pois)

    layers = region.get("layers", [])
    attributions = [region["osm"]["attribution"]] + [l["attribution"] for l in layers]
    attributions += [s["attribution"] for s in used_elevation if "attribution" in s]
    licences = [region["osm"]["licence"]] + [l["licence"] for l in layers] + [s["licence"] for s in used_elevation]
    meta = {
        "region": region["id"], "name": region["name"], "bbox": bbox, "build_date": report["built"],
        "schema_version": "3", "osm_replication_timestamp": data.header.get("replication_timestamp", ""),
        "pavement_rule": pavement_rule, "connector_caps_m": lane_caps,
        "attributions": sorted({" ".join(a.split()) for a in attributions}),
        "licences": sorted(set(licences)),
    }
    out_path = os.path.join(args.out, f"{region['id']}.sqlite")
    pack.write(out_path, nodes, edge_rows, poi_rows, meta, walks)
    report["pack"] = {"nodes": len(nodes), "edges": len(edge_rows), "pois": len(poi_rows), "walks": len(walks),
                      "size_mb": round(os.path.getsize(out_path) / 1e6, 2)}
    with open(os.path.join(args.out, f"{region['id']}-report.json"), "w") as f:
        json.dump(report, f, indent=2)
    log(f"wrote {out_path}: {report['pack']}")


if __name__ == "__main__":
    sys.exit(main())
