"""Draw the placeholder app icon (1024 x 1024 PNG) into the asset catalog.

    pipeline/.venv/bin/python app/scripts/make_icon.py

Placeholder until the Orbit-family icon is drawn: a winding white path to an end point on a green field,
inside a faint orbit ring. Needs numpy (already in the pipeline venv); writes the PNG with zlib.
"""
import os
import struct
import zlib

import numpy as np

S = 1024
SS = 3  # supersampling for smooth edges
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "Pathfinder", "Assets.xcassets",
                   "AppIcon.appiconset", "AppIcon.png")


def seg_dist(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    t = np.clip(((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy), 0, 1)
    return np.hypot(px - (ax + t * dx), py - (ay + t * dy))


def main():
    n = S * SS
    y, x = np.mgrid[0:n, 0:n].astype(np.float32) / SS
    # Background: vertical gradient, deep green to teal.
    top, bottom = np.array([28, 92, 70]), np.array([14, 52, 60])
    f = (y / S)[..., None]
    img = top * (1 - f) + bottom * f

    def paint(mask, colour, alpha=1.0):
        nonlocal img
        a = (mask * alpha)[..., None]
        img = img * (1 - a) + np.array(colour) * a

    # Orbit ring.
    r = np.hypot(x - 512, y - 512)
    paint((np.abs(r - 360) < 10).astype(np.float32), (255, 255, 255), 0.18)

    # Winding path: a sampled curve from bottom left to top right.
    t = np.linspace(0, 1, 120)
    # Cubic Bezier S-curve.
    p0, p1, p2, p3 = np.array([250, 800]), np.array([760, 830]), np.array([260, 250]), np.array([790, 225])
    pts = ((1 - t) ** 3)[:, None] * p0 + (3 * (1 - t) ** 2 * t)[:, None] * p1 + (3 * (1 - t) * t ** 2)[:, None] * p2 \
        + (t ** 3)[:, None] * p3
    cx, cy = pts[:, 0], pts[:, 1]
    d = np.full((n, n), np.inf, dtype=np.float32)
    for i in range(len(t) - 1):
        lo_x, hi_x = min(cx[i], cx[i + 1]) - 60, max(cx[i], cx[i + 1]) + 60
        lo_y, hi_y = min(cy[i], cy[i + 1]) - 60, max(cy[i], cy[i + 1]) + 60
        sl = (slice(int(lo_y * SS), int(hi_y * SS)), slice(int(lo_x * SS), int(hi_x * SS)))
        d[sl] = np.minimum(d[sl], seg_dist(x[sl], y[sl], cx[i], cy[i], cx[i + 1], cy[i + 1]))
    paint((d < 34).astype(np.float32), (255, 255, 255))
    # Start dot and end marker.
    paint((np.hypot(x - cx[0], y - cy[0]) < 54).astype(np.float32), (255, 255, 255))
    paint((np.hypot(x - cx[-1], y - cy[-1]) < 78).astype(np.float32), (255, 196, 61))
    paint((np.hypot(x - cx[-1], y - cy[-1]) < 30).astype(np.float32), (255, 255, 255))

    small = img.reshape(S, SS, S, SS, 3).mean(axis=(1, 3)).round().clip(0, 255).astype(np.uint8)
    raw = b"".join(b"\x00" + small[row].tobytes() for row in range(S))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", S, S, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))
    with open(OUT, "wb") as fh:
        fh.write(png)
    print("wrote", os.path.normpath(OUT), len(png), "bytes")


if __name__ == "__main__":
    main()
