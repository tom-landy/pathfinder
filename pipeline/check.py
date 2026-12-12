"""Print stats for a region pack and write sample routes as GeoJSON for checking by eye.

    python check.py out/east-sussex.sqlite [--samples out/samples]

The router here is a Python sketch of the on-device one in CLAUDE.md (A*, preference factors,
reuse penalty, Naismith). It exists to check the data, not to be the product.
"""
from __future__ import annotations

import argparse
import collections
import heapq
import json
import math
import os
import sqlite3
import time

# Starting points for sample walks (name, lat, lon).
SAMPLES = [
    ("lewes", 50.8737, 0.0089),
    ("alfriston", 50.8063, 0.1579),
    ("seaford", 50.7710, 0.1020),
    ("hastings-old-town", 50.8590, 0.5930),
    ("rye", 50.9502, 0.7339),
    ("battle", 50.9170, 0.4840),
    ("forest-row", 51.0640, 0.0310),
]

FACTOR = {0: 1.0, 1: 1.5, 2: 2.0, 3: 6.0, 4: 10.0}  # road_class -> cost factor
NO_PAVEMENT = {3, 4}
# Per-route caps on road without a pavement. Without them, short connectors can be chained into a long road walk.
MAX_NO_PAVEMENT_M = 1000
MAX_NO_PAVEMENT_RUN_M = 400
NAMED_ONLY = {"cafe", "pub", "station"}  # unnamed ones are not offered as destinations
PACE_KMH = 5.0
REUSE = 8.0  # cost multiplier for an edge already used in this walk


def decode_polyline(s, precision=5):
    coords, i, lat, lon, f = [], 0, 0, 0, 10 ** precision
    while i < len(s):
        vals = []
        for _ in range(2):
            shift = result = 0
            while True:
                b = ord(s[i]) - 63
                i += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            vals.append(~(result >> 1) if result & 1 else result >> 1)
        lat += vals[0]
        lon += vals[1]
        coords.append((lon / f, lat / f))
    return coords


def hav(lat1, lon1, lat2, lon2):
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def offset(lat, lon, bearing_deg, dist_m):
    r = 6371000.0
    b = math.radians(bearing_deg)
    p1, l1 = math.radians(lat), math.radians(lon)
    p2 = math.asin(math.sin(p1) * math.cos(dist_m / r) + math.cos(p1) * math.sin(dist_m / r) * math.cos(b))
    l2 = l1 + math.atan2(math.sin(b) * math.sin(dist_m / r) * math.cos(p1), math.cos(dist_m / r) - math.sin(p1) * math.sin(p2))
    return math.degrees(p2), math.degrees(l2)


def minutes(length_m, ascent_m, pace=PACE_KMH):
    return length_m / 1000 / pace * 60 + ascent_m / 10


class Graph:
    def __init__(self, db, strict=False):
        self.lat, self.lon = [], []
        for _id, lat, lon in db.execute("SELECT id, lat, lon FROM nodes ORDER BY id"):
            self.lat.append(lat)
            self.lon.append(lon)
        n = len(self.lat)
        self.adj = [[] for _ in range(n)]
        self.edges = []
        for row in db.execute("SELECT id, from_node, to_node, length_m, ascent_m, descent_m, road_class, is_prow, "
                              "is_access_land, is_trail, is_coast, stiles, gates, geom FROM edges ORDER BY id"):
            eid, a, b, length, asc, desc, rc, prow, acc, trail, coast, stiles, gates, geom = row
            self.edges.append(dict(a=a, b=b, length=length, asc=asc, desc=desc, rc=rc, prow=prow, acc=acc,
                                   trail=trail, coast=coast, stiles=stiles, gates=gates, geom=geom))
            if strict and rc in NO_PAVEMENT:
                continue  # the app's runtime strict mode: no roads without a pavement
            cost = length * FACTOR[rc]
            self.adj[a].append((b, eid, cost))
            self.adj[b].append((a, eid, cost))
        # Components, so waypoints snap to somewhere reachable.
        self.comp = [-1] * n
        c = 0
        for s in range(n):
            if self.comp[s] >= 0:
                continue
            stack = [s]
            self.comp[s] = c
            while stack:
                u = stack.pop()
                for v, _, _ in self.adj[u]:
                    if self.comp[v] < 0:
                        self.comp[v] = c
                        stack.append(v)
            c += 1
        self.comp_size = collections.Counter(self.comp)
        self.cell = 0.004
        mid_lat = (min(self.lat) + max(self.lat)) / 2 if n else 0.0
        # Smallest cell side in metres (longitude cells are narrower than latitude cells in the UK).
        self.cell_min_m = self.cell * 111320 * min(1.0, math.cos(math.radians(mid_lat)))
        self.grid = collections.defaultdict(list)
        for i in range(n):
            self.grid[self._cell(self.lat[i], self.lon[i])].append(i)

    def _cell(self, lat, lon):
        # floor, not int(): int() truncates towards zero and merges the cells either side of lon 0 (Lewes).
        return math.floor(lat / self.cell), math.floor(lon / self.cell)

    def nearest(self, lat, lon, comp=None, min_comp_size=None):
        ci, cj = self._cell(lat, lon)
        best, bd = None, 1e18
        for r in range(0, 8):
            for di in range(-r, r + 1):
                for dj in range(-r, r + 1):
                    if max(abs(di), abs(dj)) != r:
                        continue
                    for i in self.grid.get((ci + di, cj + dj), ()):
                        if comp is not None and self.comp[i] != comp:
                            continue
                        if min_comp_size and self.comp_size[self.comp[i]] < min_comp_size:
                            continue
                        d = hav(lat, lon, self.lat[i], self.lon[i])
                        if d < bd:
                            best, bd = i, d
            # Anything in ring r+1 or beyond is at least r cell widths away.
            if best is not None and bd <= r * self.cell_min_m:
                return best, bd
        return best, bd

    def astar(self, s, t, used):
        tl, tn = self.lat[t], self.lon[t]
        g = {s: 0.0}
        prev = {}
        pq = [(hav(self.lat[s], self.lon[s], tl, tn), s)]
        done = set()
        while pq:
            _, u = heapq.heappop(pq)
            if u == t:
                break
            if u in done:
                continue
            done.add(u)
            for v, eid, cost in self.adj[u]:
                c = cost * (REUSE if eid in used else 1.0)
                ng = g[u] + c
                if ng < g.get(v, 1e18):
                    g[v] = ng
                    prev[v] = (u, eid)
                    heapq.heappush(pq, (ng + hav(self.lat[v], self.lon[v], tl, tn), v))
        if t not in g:
            return None
        path, u = [], t
        while u != s:
            p, eid = prev[u]
            path.append((eid, p))  # traverse eid starting at node p
            u = p
        return path[::-1]

    def summarise(self, legs):
        length = asc = prow = off = coast = trail = nopave = 0.0
        run = longest_run = 0.0
        stiles = gates = 0
        seen = collections.Counter()
        coords = []
        for eid, start in legs:
            e = self.edges[eid]
            fwd = e["a"] == start
            seen[eid] += 1
            length += e["length"]
            asc += e["asc"] if fwd else e["desc"]
            prow += e["length"] * e["prow"]
            off += e["length"] * (e["rc"] == 0)
            coast += e["length"] * e["coast"]
            trail += e["length"] * e["trail"]
            if e["rc"] in NO_PAVEMENT:
                nopave += e["length"]
                run += e["length"]
                longest_run = max(longest_run, run)
            else:
                run = 0.0
            stiles += e["stiles"]
            gates += e["gates"]
            c = decode_polyline(e["geom"])
            c = c if fwd else c[::-1]
            coords.extend(c if not coords else c[1:])
        overlap = sum(self.edges[e]["length"] * (n - 1) for e, n in seen.items() if n > 1)
        L = max(length, 1)
        return dict(distance_km=round(length / 1000, 2), minutes=round(minutes(length, asc)), ascent_m=round(asc),
                    offroad_pct=round(100 * off / L), prow_pct=round(100 * prow / L), coast_pct=round(100 * coast / L),
                    trail_pct=round(100 * trail / L), no_pavement_m=round(nopave),
                    no_pavement_run_m=round(longest_run), stiles=stiles, gates=gates,
                    overlap_pct=round(100 * overlap / L)), coords, set(seen)


def route_via(g, nodes):
    used, legs = set(), []
    for a, b in zip(nodes, nodes[1:]):
        p = g.astar(a, b, used)
        if p is None:
            return None
        legs.extend(p)
        used.update(eid for eid, _ in p)
    return legs


def score(s, target):
    err = abs(s["minutes"] - target) / target
    return 3 * err + 2 * s["overlap_pct"] / 100 - s["offroad_pct"] / 100 + s["no_pavement_m"] / 5000


def acceptable(s):
    return s["no_pavement_m"] <= MAX_NO_PAVEMENT_M and s["no_pavement_run_m"] <= MAX_NO_PAVEMENT_RUN_M


def pick(cands, k=3):
    out = []
    for sc, s, coords, eset, extra in sorted(cands, key=lambda c: c[0]):
        if not acceptable(s):
            continue
        if all(len(eset & o[3]) / max(1, len(eset | o[3])) < 0.5 for o in out):
            out.append((sc, s, coords, eset, extra))
        if len(out) == k:
            break
    return out


def loops(g, start, target_min):
    """12 bearings; each tried once, then once more with the triangle rescaled by how far the first try missed."""
    D = target_min / 60 * PACE_KMH * 1000
    cands = []

    def attempt(bearing, side):
        w = []
        for b in (bearing, bearing + 60):
            lat, lon = offset(g.lat[start], g.lon[start], b, side)
            n, _ = g.nearest(lat, lon, comp=g.comp[start])
            w.append(n)
        if None in w:
            return None
        legs = route_via(g, [start, w[0], w[1], start])
        if not legs:
            return None
        s, coords, eset = g.summarise(legs)
        cands.append((score(s, target_min), s, coords, eset, {"bearing": bearing, "side_m": round(side)}))
        return s

    for bearing in range(0, 360, 30):
        side = D / 3 / 1.35
        s = attempt(bearing, side)
        if s and abs(s["minutes"] - target_min) / target_min > 0.1:
            attempt(bearing, side * target_min / max(s["minutes"], 1))
    return pick(cands)


def destinations(g, db, start, target_min, kinds=("cafe", "pub")):
    D = target_min / 60 * PACE_KMH * 1000
    k = 1.35
    q = f"SELECT name, type, node_id, lat, lon FROM pois WHERE type IN ({','.join('?' * len(kinds))})"
    pois = []
    for name, typ, node, lat, lon in db.execute(q, kinds):
        if g.comp[node] != g.comp[start] or (typ in NAMED_ONLY and not name):
            continue
        L = hav(g.lat[start], g.lon[start], lat, lon)
        if 300 < L < D / k:
            pois.append((abs(L - 0.6 * D / k), name, typ, node, lat, lon, L))
    pois.sort()
    cands = []
    for _, name, typ, node, lat, lon, L in pois[:12]:
        direct = route_via(g, [start, node])
        if not direct:
            continue
        s, coords, eset = g.summarise(direct)
        cands.append((score(s, target_min), s, coords, eset, {"to": name or typ, "type": typ, "via": "direct"}))
        if s["minutes"] < 0.85 * target_min:
            mlat, mlon = (g.lat[start] + lat) / 2, (g.lon[start] + lon) / 2
            brg = math.degrees(math.atan2((lon - g.lon[start]) * math.cos(math.radians(lat)), lat - g.lat[start]))
            for side in (90, -90):
                # Aim for distance D, then once more with D rescaled by how far the first try missed
                # (hills add Naismith minutes that a distance target can't see).
                want = D
                for _ in range(2):
                    h2 = (want / (2 * k)) ** 2 - (L / 2) ** 2
                    if h2 <= 0:
                        break
                    wlat, wlon = offset(mlat, mlon, brg + side, math.sqrt(h2))
                    w, _ = g.nearest(wlat, wlon, comp=g.comp[start])
                    legs = route_via(g, [start, w, node]) if w is not None else None
                    if not legs:
                        break
                    s2, coords, eset = g.summarise(legs)
                    cands.append((score(s2, target_min), s2, coords, eset,
                                  {"to": name or typ, "type": typ, "via": "detour"}))
                    if abs(s2["minutes"] - target_min) / target_min <= 0.1:
                        break
                    want *= target_min / max(s2["minutes"], 1)
    return pick(cands)


def stats(db):
    q = lambda sql: db.execute(sql).fetchone()
    n_nodes, = q("SELECT COUNT(*) FROM nodes")
    n_edges, km = q("SELECT COUNT(*), SUM(length_m)/1000 FROM edges")
    print(f"nodes {n_nodes:,}  edges {n_edges:,}  total {km:,.0f} km")
    names = {0: "path", 1: "quiet road + pavement", 2: "busier road + pavement", 3: "lane, no pavement",
             4: "fast road, no pavement"}
    for rc, k in db.execute("SELECT road_class, SUM(length_m)/1000 FROM edges GROUP BY road_class"):
        print(f"  {names[rc]:<24} {k:8,.0f} km  {100 * k / km:4.1f}%")
    for col in ("is_prow", "is_access_land", "is_trail", "is_coast"):
        k, = q(f"SELECT COALESCE(SUM(length_m),0)/1000 FROM edges WHERE {col}=1")
        print(f"  {col:<24} {k:8,.0f} km  {100 * k / km:4.1f}%")
    types = {1: "footpath", 2: "bridleway", 3: "restricted byway", 4: "BOAT"}
    for t, k in db.execute("SELECT prow_type, SUM(length_m)/1000 FROM edges WHERE prow_type>0 GROUP BY prow_type"):
        print(f"    {types[t]:<22} {k:8,.0f} km")
    asc, = q("SELECT SUM(ascent_m) FROM edges")
    nz, = q("SELECT COUNT(*) FROM nodes WHERE elevation IS NULL")
    print(f"  total ascent one way {asc:,.0f} m, nodes without elevation {nz}")
    print("pois: " + ", ".join(f"{t} {n}" for t, n in db.execute("SELECT type, COUNT(*) FROM pois GROUP BY type ORDER BY 2 DESC")))
    print("meta: " + ", ".join(f"{k}={v[:40]}" for k, v in db.execute("SELECT key, value FROM meta") if k != "attributions"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pack")
    ap.add_argument("--samples", default=None, help="folder for GeoJSON samples (default: next to the pack)")
    ap.add_argument("--minutes", default="60,120")
    ap.add_argument("--strict", action="store_true", help="skip roads without a pavement (road_class 3 and 4)")
    args = ap.parse_args()
    db = sqlite3.connect(args.pack)
    print(f"== {args.pack} ({os.path.getsize(args.pack) / 1e6:.1f} MB)")
    stats(db)
    t0 = time.time()
    g = Graph(db, strict=args.strict)
    print(f"graph loaded in {time.time() - t0:.1f}s, {len(set(g.comp))} components")
    out_dir = args.samples or os.path.join(os.path.dirname(args.pack), "samples")
    os.makedirs(out_dir, exist_ok=True)
    for place, lat, lon in SAMPLES:
        start, snap = g.nearest(lat, lon, min_comp_size=500)
        if start is None:
            print(f"\n{place}: no walking network of 500+ nodes within ~2 km")
            continue
        size = g.comp_size[g.comp[start]]
        for target in [int(m) for m in args.minutes.split(",")]:
            for mode in ("loop", "cafe-pub"):
                t0 = time.time()
                res = loops(g, start, target) if mode == "loop" else destinations(g, db, start, target)
                dt = time.time() - t0
                feats = [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [g.lon[start], g.lat[start]]},
                          "properties": {"name": f"start {place}", "snap_m": round(snap)}}]
                print(f"\n{place} {mode} {target} min (start snapped {snap:.0f} m, network of {size:,} nodes, {dt:.1f}s)")
                if not res:
                    print("  no route")
                for rank, (sc, s, coords, _e, extra) in enumerate(res, 1):
                    print(f"  #{rank} {s['distance_km']:5.2f} km {s['minutes']:4d} min asc {s['ascent_m']:4d} m  "
                          f"off-road {s['offroad_pct']:3d}%  prow {s['prow_pct']:3d}%  coast {s['coast_pct']:3d}%  "
                          f"overlap {s['overlap_pct']:2d}%  no-pavement {s['no_pavement_m']:4d} m "
                          f"(run {s['no_pavement_run_m']} m)  "
                          f"stiles {s['stiles']} gates {s['gates']}  {extra}")
                    feats.append({"type": "Feature", "geometry": {"type": "LineString", "coordinates": coords},
                                  "properties": dict(s, rank=rank, **extra)})
                with open(os.path.join(out_dir, f"{place}-{mode}-{target}.geojson"), "w") as f:
                    json.dump({"type": "FeatureCollection", "features": feats}, f)


if __name__ == "__main__":
    main()
