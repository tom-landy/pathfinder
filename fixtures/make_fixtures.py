"""Write the small test graphs the Swift router tests load. Run again after changing this file:

    python3 fixtures/make_fixtures.py

Format (JSON): nodes [[lat, lon, elevation]], edges [{a, b, rc, length, ascent, descent, flags, stiles, gates}],
pois [{type, name, node}]. flags is a list of prow, access, trail, coast, steps, green. No geometry: edges are straight.
Stdlib only.
"""
import json
import math
import os

HERE = os.path.dirname(os.path.abspath(__file__))


def hav(a, b):
    r = 6371000.0
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dp, dl = p2 - p1, math.radians(b[1] - a[1])
    x = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(x))


def edge(nodes, a, b, rc=0, flags=(), stiles=0, gates=0, length=None):
    dz = nodes[b][2] - nodes[a][2]
    return {"a": a, "b": b, "rc": rc, "length": round(length or hav(nodes[a], nodes[b]), 2),
            "ascent": max(dz, 0.0), "descent": max(-dz, 0.0), "flags": list(flags), "stiles": stiles, "gates": gates}


def grid():
    """A 25 x 25 grid of paths 100 m apart, centred on longitude 0 near Lewes so it crosses the meridian.
    Row 12 is a quiet road with a pavement. The ground rises 2 m per column to the east. North-south paths
    west of the middle column run through a park (green)."""
    n, step = 25, 100.0
    lat0, lon0 = 50.8737 - 12 * step / 111_320, -12 * step / (111_320 * math.cos(math.radians(50.8737)))
    dlat, dlon = step / 111_320, step / (111_320 * math.cos(math.radians(50.8737)))
    nodes = [[round(lat0 + r * dlat, 7), round(lon0 + c * dlon, 7), 2.0 * c] for r in range(n) for c in range(n)]
    idx = lambda r, c: r * n + c
    edges = []
    for r in range(n):
        for c in range(n):
            if c + 1 < n:
                edges.append(edge(nodes, idx(r, c), idx(r, c + 1), rc=1 if r == 12 else 0,
                                  flags=() if r == 12 else ("prow",)))
            if r + 1 < n:
                edges.append(edge(nodes, idx(r, c), idx(r + 1, c), flags=("prow", "green") if c < 12 else ("prow",),
                                  stiles=1 if c == 5 else 0))
    pois = [
        {"type": "cafe", "name": "The Corner Café", "node": idx(20, 20)},
        {"type": "cafe", "name": None, "node": idx(4, 4)},           # unnamed: never offered
        {"type": "pub", "name": "The Lamb", "node": idx(18, 6)},
        {"type": "station", "name": "Grid Halt", "node": idx(0, 24)},
        {"type": "viewpoint", "name": None, "node": idx(24, 24)},     # unnamed viewpoints are fine
        {"type": "bench", "name": None, "node": idx(13, 13)},
    ]
    return {"name": "grid", "nodes": nodes, "edges": edges, "pois": pois}


def choice():
    """Two ways from A (0) to B (1): a 500 m lane with no pavement, or 900 m of path via 2 and 3.
    A third way, 600 m via 4, has steps. An island (5, 6) is not connected to anything."""
    nodes = [[50.80, 0.10, 0], [50.80, 0.107, 0], [50.802, 0.1015, 0], [50.802, 0.1055, 0], [50.7985, 0.1035, 0],
             [50.81, 0.12, 0], [50.81, 0.121, 0]]
    edges = [
        edge(nodes, 0, 1, rc=3, length=500),
        edge(nodes, 0, 2, length=300, flags=("prow",)),
        edge(nodes, 2, 3, length=300, flags=("prow",)),
        edge(nodes, 3, 1, length=300, flags=("prow",)),
        edge(nodes, 0, 4, length=300, flags=("steps",)),
        edge(nodes, 4, 1, length=300),
        edge(nodes, 5, 6, length=70),
    ]
    return {"name": "choice", "nodes": nodes, "edges": edges, "pois": []}


def main():
    for g in (grid(), choice()):
        with open(os.path.join(HERE, g["name"] + ".json"), "w") as f:
            json.dump(g, f, ensure_ascii=False, separators=(",", ":"))
            f.write("\n")
        print(g["name"], len(g["nodes"]), "nodes", len(g["edges"]), "edges")


if __name__ == "__main__":
    main()
