import os
import sqlite3
import tempfile
import unittest

import check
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


class Nearest(unittest.TestCase):
    def test_cells_either_side_of_greenwich(self):
        g = check.Graph.__new__(check.Graph)
        g.cell = 0.004
        self.assertNotEqual(g._cell(51.0, -0.001), g._cell(51.0, 0.001))


if __name__ == "__main__":
    unittest.main()
