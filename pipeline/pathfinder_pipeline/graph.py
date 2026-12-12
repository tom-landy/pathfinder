"""Turn walkable OSM ways into a routing graph and flag edges from the overlay layers."""
from __future__ import annotations

import collections
from dataclasses import dataclass

import numpy as np
import shapely
from pyproj import Transformer
from shapely.geometry import LineString
from shapely.strtree import STRtree

from .osm import OsmData, PATH


@dataclass
class Edge:
    a: int  # OSM node id
    b: int
    coords: list  # [(lon, lat), ...] from a to b
    road_class: int
    surface: int
    is_steps: bool
    prow_type: int = 0  # 0 none, 1 footpath, 2 bridleway, 3 restricted byway, 4 BOAT
    is_access_land: bool = False
    is_trail: bool = False
    is_coast: bool = False
    stiles: int = 0
    gates: int = 0
    length_m: float = 0.0
    ascent_m: float = 0.0
    descent_m: float = 0.0
    xy: np.ndarray | None = None  # projected coords, metres

    def attrs(self):
        return (self.road_class, self.surface, self.is_steps, self.prow_type, self.is_access_land,
                self.is_trail, self.is_coast)


class Projector:
    """Local transverse Mercator on WGS84 centred on the region: metres, no datum shift."""

    def __init__(self, bbox):
        lon0 = (bbox[0] + bbox[2]) / 2
        lat0 = (bbox[1] + bbox[3]) / 2
        self.fwd = Transformer.from_crs(
            "EPSG:4326", f"+proj=tmerc +lat_0={lat0} +lon_0={lon0} +k=1 +x_0=0 +y_0=0 +ellps=WGS84 +units=m",
            always_xy=True)

    def xy(self, coords) -> np.ndarray:
        a = np.asarray(coords, dtype=float)
        x, y = self.fwd.transform(a[:, 0], a[:, 1])
        return np.column_stack([x, y])

    def geom(self, g):
        return shapely.transform(g, lambda c: self.xy(c))


def split_ways(data: OsmData) -> list[Edge]:
    """Split ways at every node shared with another walkable way, and at way ends."""
    use = collections.Counter()
    for w in data.ways:
        use.update(w.nodes)
        use[w.nodes[0]] += 1
        use[w.nodes[-1]] += 1
    edges = []
    for w in data.ways:
        start = 0
        for i in range(1, len(w.nodes)):
            if i == len(w.nodes) - 1 or use[w.nodes[i]] > 1:
                seg_nodes = w.nodes[start:i + 1]
                if seg_nodes[0] != seg_nodes[-1] or len(seg_nodes) > 2:
                    e = Edge(seg_nodes[0], seg_nodes[-1], w.coords[start:i + 1], w.road_class, w.surface,
                             w.is_steps, prow_type=w.prow_designation)
                    # Barriers on the inner nodes, plus the end nodes counted once on whichever edge reaches them first.
                    for n in seg_nodes[1:-1]:
                        kind = data.barrier_nodes.get(n)
                        if kind == "stile":
                            e.stiles += 1
                        elif kind == "gate":
                            e.gates += 1
                    edges.append(e)
                start = i
    # Barriers that sit exactly on a junction or way end: give each to one edge.
    seen = set()
    for e in edges:
        for n in (e.a, e.b):
            kind = data.barrier_nodes.get(n)
            if kind and n not in seen:
                seen.add(n)
                if kind == "stile":
                    e.stiles += 1
                else:
                    e.gates += 1
    return edges


def project_edges(edges: list[Edge], proj: Projector):
    sizes = [len(e.coords) for e in edges]
    allxy = proj.xy([c for e in edges for c in e.coords])
    i = 0
    for e, n in zip(edges, sizes):
        e.xy = allxy[i:i + n]
        i += n
        e.length_m = float(np.hypot(*np.diff(e.xy, axis=0).T).sum())


def sample_points(xy: np.ndarray, step: float) -> np.ndarray:
    """Points every `step` metres along a polyline, including both ends."""
    seg = np.hypot(*np.diff(xy, axis=0).T)
    cum = np.concatenate([[0], np.cumsum(seg)])
    total = cum[-1]
    if total == 0:
        return xy[:1]
    n = max(2, int(np.ceil(total / step)) + 1)
    d = np.linspace(0, total, n)
    x = np.interp(d, cum, xy[:, 0])
    y = np.interp(d, cum, xy[:, 1])
    return np.column_stack([x, y])


def _edge_samples(edges, step):
    pts, owner = [], []
    for i, e in enumerate(edges):
        p = sample_points(e.xy, step)
        pts.append(p)
        owner.append(np.full(len(p), i))
    return np.vstack(pts), np.concatenate(owner)


def match_lines(edges, lines, values, tol_m, min_share=0.7, step=10.0):
    """For each edge, the value of the line layer that runs along it, or None.

    An edge matches when at least `min_share` of its sample points lie within tol_m of one line of the layer.
    """
    if not lines:
        return [None] * len(edges)
    tree = STRtree(lines)
    pts, owner = _edge_samples(edges, step)
    pgeoms = shapely.points(pts)
    pi, li = tree.query(pgeoms, predicate="dwithin", distance=tol_m)
    counts = collections.Counter()
    for p, l in zip(pi, li):
        counts[(owner[p], values[l], p)] = 1  # one vote per point per value
    per_edge = collections.Counter()
    for (eidx, val, _p) in counts:
        per_edge[(eidx, val)] += 1
    n_per_edge = np.bincount(owner, minlength=len(edges))
    best = [None] * len(edges)
    best_share = [0.0] * len(edges)
    for (eidx, val), c in per_edge.items():
        share = c / n_per_edge[eidx]
        if share >= min_share and share > best_share[eidx]:
            best[eidx], best_share[eidx] = val, share
    return best


def match_polygons(edges, polys, min_share=0.5, step=20.0):
    if not polys:
        return [False] * len(edges)
    tree = STRtree(polys)
    pts, owner = _edge_samples(edges, step)
    pi, _ = tree.query(shapely.points(pts), predicate="within")
    inside = np.zeros(len(pts), dtype=bool)
    inside[np.unique(pi)] = True
    n = np.bincount(owner, minlength=len(edges))
    k = np.bincount(owner, weights=inside, minlength=len(edges))
    return list(k / np.maximum(n, 1) >= min_share)


def add_elevation(edges, dem, node_z: dict, step=15.0, threshold=1.0):
    from .elevation import climb
    # Sample along each edge in WGS84 by interpolating along the projected line.
    profiles_ll = []
    sizes = []
    for e in edges:
        ll = np.asarray(e.coords)
        seg = np.hypot(*np.diff(e.xy, axis=0).T)
        cum = np.concatenate([[0], np.cumsum(seg)])
        n = max(2, int(np.ceil(cum[-1] / step)) + 1)
        d = np.linspace(0, cum[-1], n)
        profiles_ll.append(np.column_stack([np.interp(d, cum, ll[:, 0]), np.interp(d, cum, ll[:, 1])]))
        sizes.append(n)
    allp = np.vstack(profiles_ll)
    z = dem.sample(allp[:, 0], allp[:, 1])
    i = 0
    for e, n in zip(edges, sizes):
        prof = z[i:i + n]
        i += n
        e.ascent_m, e.descent_m = climb(prof, threshold)
        node_z.setdefault(e.a, float(prof[0]))
        node_z.setdefault(e.b, float(prof[-1]))


def merge_degree_two(edges: list[Edge]) -> list[Edge]:
    """Join chains of edges through nodes with exactly two edges and the same attributes."""
    adj = collections.defaultdict(list)
    for i, e in enumerate(edges):
        adj[e.a].append(i)
        adj[e.b].append(i)
    dead = [False] * len(edges)
    out = []

    def mergeable(n):
        ids = adj[n]
        return len(ids) == 2 and ids[0] != ids[1] and edges[ids[0]].attrs() == edges[ids[1]].attrs()

    for i, e in enumerate(edges):
        if dead[i]:
            continue
        # Walk backwards to the start of the chain.
        cur, at = i, e.a
        visited = {i}
        while mergeable(at):
            nxt = adj[at][0] if adj[at][1] == cur else adj[at][1]
            if nxt in visited:
                break
            visited.add(nxt)
            ne = edges[nxt]
            at = ne.a if ne.b == at else ne.b
            cur = nxt
        # Now walk forwards from `at` through `cur`, collecting.
        start_node = at
        chain = []
        node = start_node
        cur_id = cur
        seen = set()
        while True:
            ce = edges[cur_id]
            seen.add(cur_id)
            forward = ce.a == node
            chain.append((cur_id, forward))
            node = ce.b if forward else ce.a
            if not mergeable(node):
                break
            nxt = adj[node][0] if adj[node][1] == cur_id else adj[node][1]
            if nxt in seen:
                break
            cur_id = nxt
        if len(chain) == 1:
            dead[chain[0][0]] = True
            out.append(edges[chain[0][0]])
            continue
        first = edges[chain[0][0]]
        coords, xys = [], []
        m = Edge(start_node, node, [], *first.attrs()[:3], prow_type=first.prow_type,
                 is_access_land=first.is_access_land, is_trail=first.is_trail, is_coast=first.is_coast)
        for k, (eid, fwd) in enumerate(chain):
            ce = edges[eid]
            dead[eid] = True
            c = ce.coords if fwd else ce.coords[::-1]
            x = ce.xy if fwd else ce.xy[::-1]
            coords.extend(c if k == 0 else c[1:])
            xys.append(x if k == 0 else x[1:])
            m.stiles += ce.stiles
            m.gates += ce.gates
            m.length_m += ce.length_m
            m.ascent_m += ce.ascent_m if fwd else ce.descent_m
            m.descent_m += ce.descent_m if fwd else ce.ascent_m
        m.coords = coords
        m.xy = np.vstack(xys)
        out.append(m)
    return out


def prune_dead_ends(edges: list[Edge], keep_nodes: set, min_len=20.0) -> list[Edge]:
    deg = collections.Counter()
    for e in edges:
        deg[e.a] += 1
        deg[e.b] += 1
    out = []
    for e in edges:
        leaf = (deg[e.a] == 1 and e.a not in keep_nodes) or (deg[e.b] == 1 and e.b not in keep_nodes)
        if leaf and e.length_m < min_len and e.stiles == 0 and e.gates == 0:
            continue
        out.append(e)
    return out


def components(edges: list[Edge]) -> dict[int, int]:
    """Node id -> component id, numbered largest first by total edge length."""
    parent = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for e in edges:
        ra, rb = find(e.a), find(e.b)
        if ra != rb:
            parent[ra] = rb
    length = collections.Counter()
    for e in edges:
        length[find(e.a)] += e.length_m
    order = {root: i for i, (root, _) in enumerate(length.most_common())}
    return {n: order[find(n)] for n in parent}, [l for _, l in length.most_common()]


def simplify(edges: list[Edge], proj_inv, tol_m=2.0):
    """Douglas-Peucker in metres; keeps the end points."""
    for e in edges:
        if len(e.xy) <= 2:
            continue
        s = shapely.simplify(LineString(e.xy), tol_m, preserve_topology=False)
        keep = np.asarray(s.coords)
        # Map simplified points back to original lon/lat by matching projected coordinates.
        idx = {tuple(np.round(p, 6)): i for i, p in enumerate(e.xy)}
        ii = [idx[tuple(np.round(p, 6))] for p in keep]
        e.coords = [e.coords[i] for i in ii]
        e.xy = e.xy[ii]
