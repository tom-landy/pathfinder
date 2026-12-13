"""Turn walkable OSM ways into a routing graph and flag edges from the overlay layers.

Order used by build.py:
  split_ways -> project_edges -> overlays (match_lines / match_polygons) -> pin_points (POIs)
  -> count_barriers -> merge_degree_two -> drop long connector lanes -> prune_dead_ends
  -> merge_degree_two -> components -> add_elevation -> simplify
"""
from __future__ import annotations

import collections
import itertools
from dataclasses import dataclass, field, replace

import numpy as np
import shapely
from pyproj import Transformer
from shapely.geometry import LineString
from shapely.strtree import STRtree

from .osm import OsmData, PATH


class NodeIds:
    """Hands out ids for nodes the pipeline creates. Negative so they never clash with OSM ids."""

    def __init__(self):
        self._next = itertools.count(-1, -1)

    def new(self) -> int:
        return next(self._next)


@dataclass
class Edge:
    a: int  # node id at the start (OSM id, or negative for created nodes)
    b: int
    nodes: list  # node ids along the edge, aligned with coords until simplify() runs
    coords: list  # [(lon, lat), ...] from a to b
    road_class: int
    surface: int
    is_steps: bool
    lane: str = ""
    prow_type: int = 0  # 0 none, 1 footpath, 2 bridleway, 3 restricted byway, 4 BOAT
    is_access_land: bool = False
    is_trail: bool = False
    is_coast: bool = False
    is_green: bool = False  # mostly inside a park, wood, nature reserve, common, heath, field...
    stiles: int = 0
    gates: int = 0
    length_m: float = 0.0
    ascent_m: float = 0.0
    descent_m: float = 0.0
    highway: str = ""
    foot_tagged: bool = False
    xy: np.ndarray | None = field(default=None, repr=False)  # projected coords, metres

    def attrs(self):
        """Edges merge only when these match."""
        return (self.road_class, self.surface, self.is_steps, self.lane, self.prow_type, self.is_access_land,
                self.is_trail, self.is_coast, self.is_green)


class Projector:
    """Local transverse Mercator on WGS84 centred on the region: metres, no datum shift."""

    def __init__(self, bbox):
        lon0 = (bbox[0] + bbox[2]) / 2
        lat0 = (bbox[1] + bbox[3]) / 2
        self.fwd = Transformer.from_crs(
            "EPSG:4326", f"+proj=tmerc +lat_0={lat0} +lon_0={lon0} +k=1 +x_0=0 +y_0=0 +ellps=WGS84 +units=m",
            always_xy=True)

    def xy(self, coords) -> np.ndarray:
        a = np.asarray(coords, dtype=float).reshape(-1, 2)
        x, y = self.fwd.transform(a[:, 0], a[:, 1])
        return np.column_stack([x, y])

    def geom(self, g):
        return shapely.transform(g, lambda c: self.xy(c))


# ---------------------------------------------------------------------------------------------- building


def split_ways(data: OsmData, ids: NodeIds) -> list[Edge]:
    """Split ways into edges at every node shared with another walkable way, at way ends and at blocked
    barriers. A blocked barrier (locked gate, fence with foot=no...) gets a separate node id on each side,
    so nothing can be routed through it. Closed segments are split in two so no edge starts and ends at
    the same node."""
    use = collections.Counter()
    for w in data.ways:
        use.update(w.nodes)
        use[w.nodes[0]] += 1
        use[w.nodes[-1]] += 1
    blocked = {n for n, k in data.barrier_nodes.items() if k == "blocked"}
    edges = []
    for w in data.ways:
        nodes = list(w.nodes)
        cut = [i for i in range(1, len(nodes) - 1) if use[nodes[i]] > 1 or nodes[i] in blocked]
        bounds = [0] + cut + [len(nodes) - 1]
        for s, t in zip(bounds, bounds[1:]):
            seg = nodes[s:t + 1]
            coords = w.coords[s:t + 1]
            # Disconnect at blocked barriers: this segment's end gets its own id.
            if seg[0] in blocked:
                seg[0] = ids.new()
            if seg[-1] in blocked:
                seg[-1] = ids.new()
            pieces = [(seg, coords)]
            if seg[0] == seg[-1]:
                if len(seg) < 3:
                    continue  # degenerate
                m = len(seg) // 2
                pieces = [(seg[:m + 1], coords[:m + 1]), (seg[m:], coords[m:])]
            for pn, pc in pieces:
                edges.append(Edge(pn[0], pn[-1], pn, pc, w.road_class, w.surface, w.is_steps, w.lane,
                                  prow_type=w.prow_designation, highway=w.highway, foot_tagged=w.foot_tagged))
    return edges


def project_edges(edges: list[Edge], proj: Projector):
    if not edges:
        return
    sizes = [len(e.coords) for e in edges]
    allxy = proj.xy([c for e in edges for c in e.coords])
    i = 0
    for e, n in zip(edges, sizes):
        e.xy = allxy[i:i + n]
        i += n
        e.length_m = float(np.hypot(*np.diff(e.xy, axis=0).T).sum())


def _cum(xy: np.ndarray) -> np.ndarray:
    return np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(xy, axis=0).T))])


def _split_edge(e: Edge, at: list[int]) -> list[Edge]:
    """Split an edge at the given interior vertex indices."""
    bounds = [0] + sorted(set(at)) + [len(e.nodes) - 1]
    out = []
    for s, t in zip(bounds, bounds[1:]):
        xy = e.xy[s:t + 1]
        out.append(replace(e, a=e.nodes[s], b=e.nodes[t], nodes=e.nodes[s:t + 1], coords=e.coords[s:t + 1],
                           xy=xy, length_m=float(_cum(xy)[-1]), stiles=0, gates=0))
    return out


def pin_points(edges: list[Edge], pts_xy: np.ndarray, ids: NodeIds, max_m=200.0, vertex_m=5.0):
    """Snap points (POIs) onto the nearest edge and make that spot a graph node.

    Returns (edges, node_ids, dist_m): node_ids[i] is the node for point i, or None if no edge is
    within max_m. A point within vertex_m of an existing vertex reuses it; otherwise a vertex is inserted.
    """
    node_ids = [None] * len(pts_xy)
    dist = [None] * len(pts_xy)
    if not edges or len(pts_xy) == 0:
        return edges, node_ids, dist
    lines = [LineString(e.xy) for e in edges]
    tree = STRtree(lines)
    P = shapely.points(np.asarray(pts_xy))
    (pi, li), d = tree.query_nearest(P, max_distance=max_m, return_distance=True, all_matches=False)
    along = shapely.line_locate_point(np.asarray(lines, dtype=object)[li], P[pi])
    per_edge = collections.defaultdict(list)
    for p, l, dd, al in zip(pi, li, d, along):
        per_edge[l].append((float(al), int(p)))
        dist[p] = float(dd)
    out = []
    for i, e in enumerate(edges):
        if i not in per_edge:
            out.append(e)
            continue
        cum = _cum(e.xy)
        nodes, coords, xy = list(e.nodes), list(e.coords), list(map(tuple, e.xy))
        cum_list = list(cum)
        for al, p in sorted(per_edge[i]):
            k = int(np.argmin(np.abs(np.asarray(cum_list) - al)))
            if abs(cum_list[k] - al) <= vertex_m:
                node_ids[p] = nodes[k]
                continue
            # Insert a vertex at distance `al`.
            j = int(np.searchsorted(cum_list, al))  # insert before index j
            j = min(max(j, 1), len(cum_list) - 1)
            f = (al - cum_list[j - 1]) / max(cum_list[j] - cum_list[j - 1], 1e-9)
            nx = xy[j - 1][0] + f * (xy[j][0] - xy[j - 1][0])
            ny = xy[j - 1][1] + f * (xy[j][1] - xy[j - 1][1])
            lon = coords[j - 1][0] + f * (coords[j][0] - coords[j - 1][0])
            lat = coords[j - 1][1] + f * (coords[j][1] - coords[j - 1][1])
            nid = ids.new()
            nodes.insert(j, nid)
            coords.insert(j, (lon, lat))
            xy.insert(j, (nx, ny))
            cum_list.insert(j, al)
            node_ids[p] = nid
        e2 = replace(e, nodes=nodes, coords=coords, xy=np.asarray(xy))
        pinned = {node_ids[p] for _, p in per_edge[i]}
        at = [k for k in range(1, len(nodes) - 1) if nodes[k] in pinned]
        out.extend(_split_edge(e2, at) if at else [e2])
    return out, node_ids, dist


def count_barriers(edges: list[Edge], barrier_nodes: dict):
    """Count stiles and gates per edge. A barrier on a junction goes to one edge, preferring a path."""
    for e in edges:
        e.stiles = sum(1 for n in e.nodes[1:-1] if barrier_nodes.get(n) == "stile")
        e.gates = sum(1 for n in e.nodes[1:-1] if barrier_nodes.get(n) == "gate")
    at_end = collections.defaultdict(list)
    for e in edges:
        for n in (e.a, e.b):
            if barrier_nodes.get(n) in ("stile", "gate"):
                at_end[n].append(e)
    for n, es in at_end.items():
        best = min(es, key=lambda e: (e.road_class != PATH, -e.length_m))
        if barrier_nodes[n] == "stile":
            best.stiles += 1
        else:
            best.gates += 1


# ---------------------------------------------------------------------------------------------- overlays


def sample_points(xy: np.ndarray, step: float) -> np.ndarray:
    """Points every `step` metres along a polyline, including both ends."""
    cum = _cum(xy)
    total = cum[-1]
    if total == 0:
        return xy[:1]
    n = max(2, int(np.ceil(total / step)) + 1)
    d = np.linspace(0, total, n)
    return np.column_stack([np.interp(d, cum, xy[:, 0]), np.interp(d, cum, xy[:, 1])])


def _edge_samples(edges, step, with_along=False):
    """Sample points for all edges, the edge each belongs to, and (optionally) its distance along the edge."""
    if not edges:
        empty = (np.zeros((0, 2)), np.zeros(0, dtype=int))
        return empty + (np.zeros(0),) if with_along else empty
    pts, owner, along = [], [], []
    for i, e in enumerate(edges):
        p = sample_points(e.xy, step)
        pts.append(p)
        owner.append(np.full(len(p), i))
        along.append(np.linspace(0, e.length_m, len(p)))
    if with_along:
        return np.vstack(pts), np.concatenate(owner), np.concatenate(along)
    return np.vstack(pts), np.concatenate(owner)


def match_lines(edges, lines, values, tol_m, min_share=0.7, step=10.0, min_span=0.5):
    """For each edge, the value of the line layer that runs along it, or None.

    A sample point counts when it is within tol_m of a line that runs along the edge. "Along" means the
    points near that line, projected onto it, spread out over at least min_span of the distance they
    cover on the edge: a line that only crosses the edge projects them all onto one spot. An edge
    matches when min_share of its points count; its value is the one most of those points carry (so an
    edge that is part footpath, part bridleway still matches, as whichever is longer).
    """
    if not lines or not edges:
        return [None] * len(edges)
    lines_arr = np.asarray(lines, dtype=object)
    vals = np.asarray([int(v) for v in values])
    tree = STRtree(lines_arr)
    pts, owner, along = _edge_samples(edges, step, with_along=True)
    P = shapely.points(pts)
    pi, li = tree.query(P, predicate="dwithin", distance=tol_m)
    best = [None] * len(edges)
    if len(pi) == 0:
        return best
    loc = shapely.line_locate_point(lines_arr[li], P[pi])
    nl = len(lines_arr)
    key = owner[pi].astype(np.int64) * nl + li
    uniq, inv = np.unique(key, return_inverse=True)
    lo = np.full(len(uniq), np.inf)
    hi = np.full(len(uniq), -np.inf)
    np.minimum.at(lo, inv, loc)
    np.maximum.at(hi, inv, loc)
    elo = np.full(len(uniq), np.inf)
    ehi = np.full(len(uniq), -np.inf)
    np.minimum.at(elo, inv, along[pi])
    np.maximum.at(ehi, inv, along[pi])
    edge_span = ehi - elo
    aligned = (edge_span > 0) & ((hi - lo) >= min_span * edge_span)
    keep = aligned[inv]
    pi, li = pi[keep], li[keep]
    if len(pi) == 0:
        return best
    n_per_edge = np.bincount(owner, minlength=len(edges))
    pts_hit = np.unique(pi)
    share = np.bincount(owner[pts_hit], minlength=len(edges)) / np.maximum(n_per_edge, 1)
    pv = np.unique(np.column_stack([pi, vals[li]]), axis=0)  # one vote per point per value
    ev = np.column_stack([owner[pv[:, 0]], pv[:, 1]])
    (ue, counts) = np.unique(ev, axis=0, return_counts=True)
    best_count = collections.defaultdict(int)
    for (eidx, v), c in zip(ue, counts):
        if share[eidx] >= min_share and c > best_count[eidx]:
            best_count[eidx] = c
            best[eidx] = int(v)
    return best


def match_polygons(edges, polys, min_share=0.5, step=20.0):
    if not polys or not edges:
        return [False] * len(edges)
    tree = STRtree(polys)
    pts, owner = _edge_samples(edges, step)
    pi, _ = tree.query(shapely.points(pts), predicate="within")
    inside = np.zeros(len(pts), dtype=bool)
    inside[np.unique(pi)] = True
    n = np.bincount(owner, minlength=len(edges))
    k = np.bincount(owner, weights=inside, minlength=len(edges))
    return list(k / np.maximum(n, 1) >= min_share)


# ---------------------------------------------------------------------------------------------- clean-up


def _join(chain, edges, start_node) -> Edge:
    """One edge from a chain of (edge index, forwards?) starting at start_node."""
    first = edges[chain[0][0]]
    nodes, coords, xys = [], [], []
    stiles = gates = 0
    length = 0.0
    for k, (eid, fwd) in enumerate(chain):
        ce = edges[eid]
        n = ce.nodes if fwd else ce.nodes[::-1]
        c = ce.coords if fwd else ce.coords[::-1]
        x = ce.xy if fwd else ce.xy[::-1]
        nodes.extend(n if k == 0 else n[1:])
        coords.extend(c if k == 0 else c[1:])
        xys.append(x if k == 0 else x[1:])
        stiles += ce.stiles
        gates += ce.gates
        length += ce.length_m
    return replace(first, a=start_node, b=nodes[-1], nodes=nodes, coords=coords, xy=np.vstack(xys),
                   stiles=stiles, gates=gates, length_m=length, ascent_m=0.0, descent_m=0.0)


def merge_degree_two(edges: list[Edge], keep: set = frozenset()) -> list[Edge]:
    """Join chains of edges through nodes that have exactly two edges with the same attributes.

    Nodes in `keep` (pinned POIs) are never merged away. A chain that would close on itself is
    split in two so the result never has an edge from a node to itself.
    """
    adj = collections.defaultdict(list)
    for i, e in enumerate(edges):
        adj[e.a].append(i)
        adj[e.b].append(i)

    def mergeable(n):
        ids = adj[n]
        return (n not in keep and len(ids) == 2 and ids[0] != ids[1]
                and edges[ids[0]].attrs() == edges[ids[1]].attrs())

    done = [False] * len(edges)
    out = []
    for i in range(len(edges)):
        if done[i]:
            continue
        # Walk back to the start of the chain.
        cur, at = i, edges[i].a
        seen = {i}
        while mergeable(at):
            nxt = adj[at][0] if adj[at][1] == cur else adj[at][1]
            if nxt in seen:
                break  # a ring: start anywhere
            seen.add(nxt)
            ne = edges[nxt]
            at = ne.a if ne.b == at else ne.b
            cur = nxt
        start = at
        chain, node, cid, used = [], start, cur, set()
        while True:
            ce = edges[cid]
            used.add(cid)
            fwd = ce.a == node
            chain.append((cid, fwd))
            node = ce.b if fwd else ce.a
            if not mergeable(node):
                break
            nxt = adj[node][0] if adj[node][1] == cid else adj[node][1]
            if nxt in used:
                break
            cid = nxt
        for cid, _ in chain:
            done[cid] = True
        if len(chain) == 1:
            out.append(edges[chain[0][0]])
            continue
        end = node
        if end == start:
            # Keep loops routable: two edges meeting at a node partway round.
            h = len(chain) // 2
            first = _join(chain[:h], edges, start)
            out.append(first)
            out.append(_join(chain[h:], edges, first.b))
        else:
            out.append(_join(chain, edges, start))
    return out


def prune_dead_ends(edges: list[Edge], keep: set, min_len=20.0) -> list[Edge]:
    """Drop dead-end edges shorter than min_len, repeatedly, unless they lead to a kept node or carry a barrier."""
    while True:
        deg = collections.Counter()
        for e in edges:
            deg[e.a] += 1
            deg[e.b] += 1
        out = []
        for e in edges:
            leaf = (deg[e.a] == 1 and e.a not in keep) or (deg[e.b] == 1 and e.b not in keep)
            if leaf and e.length_m < min_len and e.stiles == 0 and e.gates == 0:
                continue
            out.append(e)
        if len(out) == len(edges):
            return out
        edges = out


def components(edges: list[Edge]) -> tuple[dict[int, int], list[float]]:
    """Node id -> component id (largest total length first), and each component's length in metres."""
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
    ranked = length.most_common()
    order = {root: i for i, (root, _) in enumerate(ranked)}
    return {n: order[find(n)] for n in parent}, [l for _, l in ranked]


# ---------------------------------------------------------------------------------------------- geometry


def dp_indices(x: np.ndarray, y: np.ndarray, eps: float, vertical: bool = False) -> np.ndarray:
    """Douglas-Peucker: indices of the points to keep (always the first and last).

    vertical=True measures the offset in y from the chord (for height profiles against distance);
    otherwise the perpendicular distance in the plane.
    """
    n = len(x)
    if n <= 2:
        return np.arange(n)
    keep = np.zeros(n, dtype=bool)
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    while stack:
        i, j = stack.pop()
        if j <= i + 1:
            continue
        xs, ys = x[i + 1:j], y[i + 1:j]
        dx, dy = x[j] - x[i], y[j] - y[i]
        if vertical:
            yi = y[i] + dy * (xs - x[i]) / dx if dx != 0 else np.full(len(xs), y[i])
            d = np.abs(ys - yi)
        else:
            norm = np.hypot(dx, dy)
            d = (np.abs(dy * (xs - x[i]) - dx * (ys - y[i])) / norm) if norm > 0 else np.hypot(xs - x[i], ys - y[i])
        k = int(np.argmax(d))
        if d[k] > eps:
            m = i + 1 + k
            keep[m] = True
            stack.append((i, m))
            stack.append((m, j))
    return np.flatnonzero(keep)


def climb(dist: np.ndarray, z: np.ndarray, eps: float = 1.0) -> tuple[float, float]:
    """Ascent and descent along a height profile.

    The profile is first simplified with Douglas-Peucker (eps metres, vertical offset), which drops
    noise but keeps steady climbs. Because the end points are kept, ascent - descent always equals
    z[-1] - z[0], and the reversed profile gives (descent, ascent).
    """
    if len(z) < 2:
        return 0.0, 0.0
    k = dp_indices(np.asarray(dist, float), np.asarray(z, float), eps, vertical=True)
    dz = np.diff(np.asarray(z, float)[k])
    return float(dz[dz > 0].sum()), float(-dz[dz < 0].sum())


def add_elevation(edges, dem, node_z: dict, step=15.0, eps=1.0):
    """Sample the DEM every `step` m along each edge; set ascent/descent and node heights."""
    if not edges:
        return
    profiles, dists = [], []
    for e in edges:
        ll = np.asarray(e.coords)
        cum = _cum(e.xy)
        n = max(2, int(np.ceil(cum[-1] / step)) + 1)
        d = np.linspace(0, cum[-1], n)
        profiles.append(np.column_stack([np.interp(d, cum, ll[:, 0]), np.interp(d, cum, ll[:, 1])]))
        dists.append(d)
    allp = np.vstack(profiles)
    z = dem.sample(allp[:, 0], allp[:, 1])
    i = 0
    for e, d in zip(edges, dists):
        prof = z[i:i + len(d)].astype(float)
        i += len(d)
        bad = np.isnan(prof)
        if bad.all():
            prof = np.zeros_like(prof)
        elif bad.any():
            good = np.flatnonzero(~bad)
            prof[bad] = np.interp(np.flatnonzero(bad), good, prof[good])
        e.ascent_m, e.descent_m = climb(d, prof, eps)
        node_z.setdefault(e.a, float(prof[0]))
        node_z.setdefault(e.b, float(prof[-1]))


def simplify(edges: list[Edge], tol_m=2.0):
    """Douglas-Peucker in metres on each edge's shape; keeps the end points.

    After this, e.nodes is no longer aligned with e.coords (it is only used as a set from here on).
    """
    for e in edges:
        if len(e.xy) <= 2:
            continue
        k = dp_indices(e.xy[:, 0], e.xy[:, 1], tol_m)
        e.coords = [e.coords[i] for i in k]
        e.xy = e.xy[k]
