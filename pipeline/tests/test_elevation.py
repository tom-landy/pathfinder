import io
import math
import os
import tempfile
import unittest
import zipfile

import numpy as np
from pyproj import Transformer

from pathfinder_pipeline import elevation as E

TO_LL = Transformer.from_crs(27700, 4326, always_xy=True)


class GridRef(unittest.TestCase):
    def test_letters(self):
        self.assertEqual(E.grid_ref(540000, 110000), "TQ41")
        self.assertEqual(E.grid_ref(0, 0), "SV00")
        self.assertEqual(E.grid_ref(599999, 99999), "TV99")
        self.assertEqual(E.grid_ref(460000, 1210000), "HP61")
        self.assertEqual(E.grid_ref(620000, 320000), "TG22")
        self.assertEqual(E.grid_ref(250000, 650000), "NS55")

    def test_outside_grid(self):
        for e, n in ((-1, 0), (700000, 0), (0, 1300000)):
            with self.assertRaises(ValueError):
                E.grid_ref(e, n)


def asc(ncols, nrows, x0, y0, rows, nodata=None):
    hdr = f"ncols {ncols}\nnrows {nrows}\nxllcorner {x0}\nyllcorner {y0}\ncellsize 50\n"
    if nodata is not None:
        hdr += f"NODATA_value {nodata}\n"
    return hdr + "\n".join(" ".join(str(v) for v in r) for r in rows) + "\n"


class ParseAsc(unittest.TestCase):
    def test_nodata_header(self):
        hdr, data = E.parse_asc(asc(2, 2, 0, 0, [[1, -9999], [3, 4]], nodata=-9999))
        self.assertEqual(hdr["nodata_value"], -9999)
        self.assertTrue(math.isnan(data[0, 1]))
        self.assertEqual(data[1, 0], 3)


class Terrain50Sampling(unittest.TestCase):
    """A fake TQ41 tile whose height is the column number: bilinear sampling must reproduce the plane."""

    @classmethod
    def setUpClass(cls):
        rows = [[c for c in range(200)] for _ in range(200)]
        inner = io.BytesIO()
        with zipfile.ZipFile(inner, "w") as z:
            z.writestr("TQ41.asc", asc(200, 200, 540000, 110000, rows))
        cls.tmp = tempfile.TemporaryDirectory()
        path = os.path.join(cls.tmp.name, "t50.zip")
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("data/tq/tq41_OST50GRID_20260529.zip", inner.getvalue())
        lon0, lat0 = TO_LL.transform(542000, 112000)
        lon1, lat1 = TO_LL.transform(546000, 116000)
        cls.dem = E.Terrain50(path, [lon0, lat0, lon1, lat1])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_tile_loaded(self):
        self.assertEqual(self.dem.tiles_loaded, 1)

    def test_bilinear_on_a_plane(self):
        for e in (540025.0, 542010.0, 545555.5, 549000.0):
            lon, lat = TO_LL.transform(e, 114000)
            z = float(self.dem.sample([lon], [lat])[0])
            self.assertAlmostEqual(z, (e - 540025) / 50, delta=0.05)  # within the Helmert round trip

    def test_outside_is_nan(self):
        lon, lat = TO_LL.transform(400000, 114000)
        self.assertTrue(np.isnan(self.dem.sample([lon], [lat])[0]))


if __name__ == "__main__":
    unittest.main()
