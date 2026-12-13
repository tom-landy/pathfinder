"""Write the region pack (SQLite)."""
from __future__ import annotations

import json
import os
import sqlite3

SCHEMA = """
CREATE TABLE nodes (
  id INTEGER PRIMARY KEY,          -- 0..N-1, dense so the app can use arrays
  lat REAL NOT NULL,
  lon REAL NOT NULL,
  elevation REAL                   -- metres
);
CREATE TABLE edges (
  id INTEGER PRIMARY KEY,
  from_node INTEGER NOT NULL,
  to_node INTEGER NOT NULL,
  length_m REAL NOT NULL,
  ascent_m REAL NOT NULL,          -- going from_node -> to_node
  descent_m REAL NOT NULL,         -- going from_node -> to_node (equals ascent the other way)
  road_class INTEGER NOT NULL,     -- 0 path, 1 quiet road with pavement, 2 busier road with pavement,
                                   -- 3 short lane without pavement, 4 short stretch of fast road (national limit or
                                   -- 50 mph+) without pavement. 3 and 4 exist only in connectors builds.
  surface INTEGER NOT NULL,        -- 0 unknown, 1 paved, 2 unpaved
  is_road INTEGER NOT NULL,
  is_steps INTEGER NOT NULL,
  is_prow INTEGER NOT NULL,
  prow_type INTEGER NOT NULL,      -- 0 none, 1 footpath, 2 bridleway, 3 restricted byway, 4 byway open to all traffic
  is_access_land INTEGER NOT NULL,
  is_trail INTEGER NOT NULL,
  is_coast INTEGER NOT NULL,
  is_green INTEGER NOT NULL,       -- mostly inside a park, wood, nature reserve, common, heath, meadow or field
  stiles INTEGER NOT NULL,
  gates INTEGER NOT NULL,
  geom TEXT NOT NULL               -- encoded polyline (precision 5), from_node to to_node, ends included
);
CREATE TABLE pois (
  id INTEGER PRIMARY KEY,
  type TEXT NOT NULL,              -- cafe, pub, toilets, bench, viewpoint, car_park, station, bus_stop, place,
                                   -- stile, gate. Stiles and gates are only those on a graph edge
  name TEXT,
  lat REAL NOT NULL,
  lon REAL NOT NULL,
  node_id INTEGER NOT NULL,        -- nearest graph node
  snap_m REAL NOT NULL,            -- distance to that node
  opening_hours TEXT,              -- raw OSM value, NULL if not mapped
  osm TEXT NOT NULL,               -- n123, w456 or r789
  subtype TEXT,                    -- places only: castle, abbey, historic, museum, nature_reserve, country_park,
                                   -- garden, attraction, wood, estate
  operator TEXT                    -- places only, when run by the National Trust, English Heritage, Woodland Trust,
                                   -- a Wildlife Trust or the RSPB
);
CREATE TABLE walks (               -- named walking routes from OSM route relations, for drawing on the map
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  network TEXT NOT NULL,           -- iwn international, nwn national, rwn regional, lwn local, or empty
  operator TEXT,
  ref TEXT,
  length_m REAL NOT NULL,          -- the part inside the region
  bbox TEXT NOT NULL,              -- JSON [min_lon, min_lat, max_lon, max_lat]
  geom TEXT NOT NULL,              -- JSON list of encoded polylines (precision 5), one per continuous piece
  osm TEXT NOT NULL                -- r123
);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def encode_polyline(coords, precision=5) -> str:
    """Google encoded polyline of (lon, lat) pairs."""
    f = 10 ** precision
    out = []
    plat = plon = 0
    for lon, lat in coords:
        ilat, ilon = round(lat * f), round(lon * f)
        for d in (ilat - plat, ilon - plon):
            v = ~(d << 1) if d < 0 else d << 1
            while v >= 0x20:
                out.append(chr((0x20 | (v & 0x1F)) + 63))
                v >>= 5
            out.append(chr(v + 63))
        plat, plon = ilat, ilon
    return "".join(out)


def write(path: str, nodes, edges, pois, meta: dict, walks=()):
    """Write the pack to path.part, then move it into place, so a failed build never leaves a half pack."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".part"
    if os.path.exists(tmp):
        os.remove(tmp)
    db = sqlite3.connect(tmp)
    db.executescript(SCHEMA)
    db.executemany("INSERT INTO nodes VALUES (?,?,?,?)", nodes)
    db.executemany("INSERT INTO edges VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", edges)
    # Rows without subtype and operator get NULLs, so older callers keep working.
    db.executemany("INSERT INTO pois VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                   [tuple(r) + (None,) * (11 - len(r)) for r in pois])
    db.executemany("INSERT INTO walks VALUES (?,?,?,?,?,?,?,?,?)", walks)
    db.executemany("INSERT INTO meta VALUES (?,?)",
                   [(k, v if isinstance(v, str) else json.dumps(v)) for k, v in meta.items()])
    db.execute("CREATE INDEX pois_type ON pois(type)")
    db.commit()
    db.execute("VACUUM")
    db.close()
    os.replace(tmp, path)
