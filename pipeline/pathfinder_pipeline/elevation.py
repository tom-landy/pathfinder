"""Elevation sampling. OS Terrain 50 for now; EA LIDAR tiles to follow as the primary source."""
from __future__ import annotations

import io
import math
import zipfile

import numpy as np
from pyproj import Transformer

LETTERS = "ABCDEFGHJKLMNOPQRSTUVWXYZ"  # OS grid letters, no I

# Helmert only (pyproj has no OSTN15 grid here): within ~2 m. Fine on a 50 m grid; enable the
# OSTN15 shift grid before sampling 1 m LIDAR near cliffs and embankments.
_to_bng = Transformer.from_crs(4326, 27700, always_xy=True)


def grid_ref(e: float, n: float) -> str:
    """10 km OS tile name (e.g. TQ41) for a British National Grid point."""
    if not (0 <= e < 700000 and 0 <= n < 1300000):
        raise ValueError(f"({e}, {n}) is outside the British National Grid")
    e100, n100 = int(e // 100000), int(n // 100000)
    l1 = (19 - n100) - (19 - n100) % 5 + (e100 + 10) // 5
    l2 = (19 - n100) * 5 % 25 + e100 % 5
    return f"{LETTERS[l1]}{LETTERS[l2]}{int(e % 100000 // 10000)}{int(n % 100000 // 10000)}"


ASC_KEYS = {"ncols", "nrows", "xllcorner", "yllcorner", "xllcenter", "yllcenter", "cellsize", "nodata_value"}


def parse_asc(text: str):
    """Parse an ESRI ASCII grid. Returns (header dict with lower-case keys, array with row 0 at the north)."""
    lines = text.splitlines()
    hdr = {}
    i = 0
    while i < len(lines) and lines[i].split() and lines[i].split()[0].lower() in ASC_KEYS:
        k, v = lines[i].split()[:2]
        hdr[k.lower()] = float(v)
        i += 1
    ncols, nrows = int(hdr["ncols"]), int(hdr["nrows"])
    data = np.array(" ".join(lines[i:]).split(), dtype=np.float32).reshape(nrows, ncols)
    if "nodata_value" in hdr:
        data[data == hdr["nodata_value"]] = np.nan
    if "xllcenter" in hdr:  # convert to corner form
        hdr["xllcorner"] = hdr["xllcenter"] - hdr["cellsize"] / 2
        hdr["yllcorner"] = hdr["yllcenter"] - hdr["cellsize"] / 2
    return hdr, data


class Terrain50:
    """A mosaic of OS Terrain 50 tiles covering a WGS84 bbox.

    Grid cells inside the mosaic with no tile (open sea) read as 0 m. Points outside the mosaic read as NaN.
    """

    CELL = 50.0

    def __init__(self, zip_path: str, bbox):
        # Corners and edge midpoints: on a wide region the grid's curvature can put the extreme
        # easting or northing partway along an edge.
        lons = [bbox[0], bbox[2], bbox[0], bbox[2], (bbox[0] + bbox[2]) / 2, (bbox[0] + bbox[2]) / 2, bbox[0], bbox[2]]
        lats = [bbox[1], bbox[1], bbox[3], bbox[3], bbox[1], bbox[3], (bbox[1] + bbox[3]) / 2, (bbox[1] + bbox[3]) / 2]
        xs, ys = _to_bng.transform(lons, lats)
        self.e0 = math.floor(min(xs) / 10000) * 10000
        self.n0 = math.floor(min(ys) / 10000) * 10000
        e1 = math.ceil(max(xs) / 10000) * 10000
        n1 = math.ceil(max(ys) / 10000) * 10000
        cols, rows = int(round((e1 - self.e0) / self.CELL)), int(round((n1 - self.n0) / self.CELL))
        # Row 0 is the southern edge here (flipped from the file's north-first order).
        self.grid = np.full((rows, cols), np.nan, dtype=np.float32)
        self.tiles_loaded = 0
        with zipfile.ZipFile(zip_path) as z:
            index = {}
            for name in z.namelist():
                base = name.rsplit("/", 1)[-1]
                if base.endswith(".zip") and "_OST50GRID_" in base:
                    index[base.split("_")[0].upper()] = name
            for e in range(self.e0, e1, 10000):
                for n in range(self.n0, n1, 10000):
                    ref = grid_ref(e + 1, n + 1)
                    if ref not in index:
                        continue  # all sea
                    inner = zipfile.ZipFile(io.BytesIO(z.read(index[ref])))
                    asc = next(x for x in inner.namelist() if x.lower().endswith(".asc"))
                    self.load_tile(inner.read(asc).decode())
                    self.tiles_loaded += 1
        self.grid = np.nan_to_num(self.grid, nan=0.0)  # sea and NODATA inside the mosaic read as 0 m

    def load_tile(self, text: str):
        hdr, data = parse_asc(text)
        if hdr["cellsize"] != self.CELL:
            raise ValueError(f"expected {self.CELL} m cells, got {hdr['cellsize']}")
        data = data[::-1]
        c0 = int(round((hdr["xllcorner"] - self.e0) / self.CELL))
        r0 = int(round((hdr["yllcorner"] - self.n0) / self.CELL))
        nrows, ncols = data.shape
        self.grid[r0:r0 + nrows, c0:c0 + ncols] = data

    def sample(self, lon, lat) -> np.ndarray:
        """Bilinear elevation in metres at WGS84 points. NaN outside the mosaic."""
        e, n = _to_bng.transform(np.asarray(lon, dtype=float), np.asarray(lat, dtype=float))
        # Cell centres sit half a cell in from the lower-left corner.
        fx = (np.asarray(e) - self.e0) / self.CELL - 0.5
        fy = (np.asarray(n) - self.n0) / self.CELL - 0.5
        rows, cols = self.grid.shape
        inside = (fx >= -0.5) & (fy >= -0.5) & (fx <= cols - 0.5) & (fy <= rows - 0.5)
        x0 = np.clip(np.floor(fx).astype(int), 0, cols - 2)
        y0 = np.clip(np.floor(fy).astype(int), 0, rows - 2)
        dx = np.clip(fx - x0, 0, 1)
        dy = np.clip(fy - y0, 0, 1)
        g = self.grid
        z = (g[y0, x0] * (1 - dx) * (1 - dy) + g[y0, x0 + 1] * dx * (1 - dy)
             + g[y0 + 1, x0] * (1 - dx) * dy + g[y0 + 1, x0 + 1] * dx * dy)
        return np.where(inside, z, np.nan)
