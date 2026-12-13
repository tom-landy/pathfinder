import json
import os
import sqlite3
import tempfile
import unittest

import build
import check
from tests.helpers import PROJ, pt
from pathfinder_pipeline import osm as O
from pathfinder_pipeline import pack


class Polyline(unittest.TestCase):
    def test_round_trip(self):
        coords = [(0.0089, 50.8737), (-0.13679, 50.70001), (0.86946, 51.14781), (0.0, 0.0)]
        out = check.decode_polyline(pack.encode_polyline(coords))
        for (a, b), (c, d) in zip(coords, out):
            self.assertAlmostEqual(a, c, places=5)
            self.assertAlmostEqual(b, d, places=5)

    def test_known_value(self):
        # Google's documented example.
        self.assertEqual(pack.encode_polyline([(-120.2, 38.5), (-120.95, 40.7), (-126.453, 43.252)]),
                         "_p~iF~ps|U_ulLnnqC_mqNvxq`@")


class Write(unittest.TestCase):
    def test_atomic_write(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "x.sqlite")
            pack.write(path, [(0, 51.0, 0.0, 10.0)], [], [], {"region": "t"})
            self.assertTrue(os.path.exists(path))
            self.assertFalse(os.path.exists(path + ".part"))
            db = sqlite3.connect(path)
            self.assertEqual(db.execute("SELECT value FROM meta WHERE key='region'").fetchone()[0], "t")


    def test_places_and_walks(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "x.sqlite")
            pois = [(0, "cafe", "Bean", 51.0, 0.0, 0, 1.0, None, "n1"),
                    (1, "place", "Bodiam Castle", 51.0, 0.0, 0, 50.0, None, "w2", "castle", "National Trust")]
            walks = [(0, "Wealdway", "rwn", None, None, 1200, "[0,51,0.01,51.01]", '["_p~iF~ps|U"]', "r3")]
            pack.write(path, [(0, 51.0, 0.0, 10.0)], [], pois, {"region": "t"}, walks)
            db = sqlite3.connect(path)
            self.assertEqual(db.execute("SELECT subtype, operator FROM pois ORDER BY id").fetchall(),
                             [(None, None), ("castle", "National Trust")])
            self.assertEqual(db.execute("SELECT name, network, length_m FROM walks").fetchall(),
                             [("Wealdway", "rwn", 1200.0)])


def place(name, x, y, osm="n1", operator=None, subtype="castle"):
    lon, lat = pt(x, y)
    return O.Poi("place", name, lon, lat, None, osm, subtype, operator)


class Places(unittest.TestCase):
    def test_same_name_nearby_is_one_place(self):
        out = build.dedupe_places([place("Pevensey Castle", 0, 0, "n1"),
                                   place("Pevensey Castle", 100, 0, "w2", operator="English Heritage"),
                                   place("Pevensey Castle", 5000, 0, "n3")], PROJ)
        self.assertEqual(sorted(p.osm for p in out), ["n3", "w2"])

    def test_operator_carried_over(self):
        out = build.dedupe_places([place("Bateman's", 0, 0, "r1"), place("Bateman's", 50, 0, "n2", "National Trust")],
                                  PROJ)
        self.assertEqual([(p.osm, p.operator) for p in out], [("n2", "National Trust")])

    def test_parts_dropped(self):
        out = build.dedupe_places([place("Battle Abbey", 0, 0), place("Battle Abbey Dormitory", 80, 0, "n2"),
                                   place("Lewes Castle", 9000, 0, "n3"), place("Lewes Castle - Shell Keep", 9050, 0, "n4"),
                                   place("Battle Abbey Dormitory", 20000, 0, "n5")], PROJ)
        self.assertEqual(sorted(p.osm for p in out), ["n1", "n3", "n5"])


class Walks(unittest.TestCase):
    def test_pieces_merged_and_short_routes_dropped(self):
        data = O.OsmData()
        data.walks = [O.WalkRoute(1, "Long Walk", "rwn", None, None, [10, 11, 12]),
                      O.WalkRoute(2, "Stub", "lwn", None, None, [13]),
                      O.WalkRoute(3, "Gone", "lwn", None, None, [99])]
        data.way_coords = {10: [pt(0, 0), pt(400, 0)], 11: [pt(400, 0), pt(800, 0)],  # one piece
                           12: [pt(2000, 0), pt(2600, 0)],                             # a second piece
                           13: [pt(0, 0), pt(100, 0)]}
        rows = build.walk_rows(data, PROJ)
        self.assertEqual(len(rows), 1)
        _id, name, network, _op, _ref, length, bbox, geom, osm = rows[0]
        self.assertEqual((name, network, osm), ("Long Walk", "rwn", "r1"))
        self.assertAlmostEqual(length, 1400, delta=20)
        self.assertEqual(len(json.loads(geom)), 2)


class Nearest(unittest.TestCase):
    def test_cells_either_side_of_greenwich(self):
        g = check.Graph.__new__(check.Graph)
        g.cell = 0.004
        self.assertNotEqual(g._cell(51.0, -0.001), g._cell(51.0, 0.001))


if __name__ == "__main__":
    unittest.main()
