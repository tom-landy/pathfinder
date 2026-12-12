"""Elevation sampling. OS Terrain 50 for now; EA LIDAR tiles to follow as the primary source."""
from __future__ import annotations

import io
import math
import zipfile

import numpy as np
from pyproj import Transformer

LETTERS = "ABCDEFGHJKLMNOPQRSTUVWXYZ"  # OS grid letters, no I

_to_bng = Transformer.from_crs(4326, 27700, always_xy=True)


def grid_ref(e: float, n: float) -> str:
    """10 km OS tile name (e.g. TQ41) for a British National Grid point."""
    e100, n100 = int(e // 100000), int(n // 100000)
    l1 = (19 - n100) - (19 - n100) % 5 + (e100 + 10) // 5
    l2 = (19 - n100) * 5 % 25 + e100 % 5
    return f"{LETTERS[l1]}{LETTERS[l2]}{int(e % 100000 // 10000)}{int(n % 100000 // 10000)}"


class Terrain50:
    """A mosaic of OS Terrain 50 tiles covering a WGS84 bbox."""

    CELL = 50.0

    def __init__(self, zip_path: str, bbox):
        xs, ys = _to_bng.transform([bbox[0], bbox[2], bbox[0], bbox[2]], [bbox[1], bbox[1], bbox[3], bbox[3]])
        self.e0 = math.floor(min(xs) / 10000) * 10000
        self.n0 = math.floor(min(ys) / 10000) * 10000
        e1 = math.ceil(max(xs) / 10000) * 10000
        n1 = math.ceil(max(ys) / 10000) * 10000
        cols, rows = int((e1 - self.e0) / self.CELL), int((n1 - self.n0) / self.CELL)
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
                        continue  # sea
                    inner = zipfile.ZipFile(io.BytesIO(z.read(index[ref])))
                    asc = next(x for x in inner.namelist() if x.lower().endswith(".asc"))
                    self._load(inner.read(asc).decode())
                    self.tiles_loaded += 1

    def _load(self, text: str):
        lines = text.splitlines()
        hdr = {}
        i = 0
        while lines[i].split()[0].isalpha():
            k, v = lines[i].split()[:2]
            hdr[k.lower()] = float(v)
            i += 1
        ncols, nrows = int(hdr["ncols"]), int(hdr["nrows"])
        data = np.array(" ".join(lines[i:]).split(), dtype=np.float32).reshape(nrows, ncols)[::-1]
        if "nodata_value" in hdr:
            data[data == hdr["nodata_value"]] = np.nan
        c0 = int((hdr["xllcorner"] - self.e0) / self.CELL)
        r0 = int((hdr["yllcorner"] - self.n0) / self.CELL)
        self.grid[r0:r0 + nrows, c0:c0 + ncols] = data

    def sample(self, lon, lat) -> np.ndarray:
        """Bilinear elevation in metres at WGS84 points. NaN off the grid. Sea tiles read as 0."""
        e, n = _to_bng.transform(np.asarray(lon, dtype=float), np.asarray(lat, dtype=float))
        # Cell centres sit half a cell in from the lower-left corner.
        fx = (np.asarray(e) - self.e0) / self.CELL - 0.5
        fy = (np.asarray(n) - self.n0) / self.CELL - 0.5
        x0 = np.clip(np.floor(fx).astype(int), 0, self.grid.shape[1] - 2)
        y0 = np.clip(np.floor(fy).astype(int), 0, self.grid.shape[0] - 2)
        dx = np.clip(fx - x0, 0, 1)
        dy = np.clip(fy - y0, 0, 1)
        g = np.nan_to_num(self.grid, nan=0.0)
        z = (g[y0, x0] * (1 - dx) * (1 - dy) + g[y0, x0 + 1] * dx * (1 - dy)
             + g[y0 + 1, x0] * (1 - dx) * dy + g[y0 + 1, x0 + 1] * dx * dy)
        return z


def climb(profile: np.ndarray, threshold: float = 1.0) -> tuple[float, float]:
    """Total ascent and descent along a height profile, ignoring wiggles smaller than threshold metres."""
    if len(profile) < 2:
        return 0.0, 0.0
    up = down = 0.0
    ref = float(profile[0])
    for z in profile[1:]:
        d = float(z) - ref
        if d >= threshold:
            up += d
            ref = float(z)
        elif d <= -threshold:
            down -= d
            ref = float(z)
    return up, down
