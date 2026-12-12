"""Download and read the non-OSM sources. Every download is cached under pipeline/cache."""
from __future__ import annotations

import io
import json
import os
import zipfile

import requests
from shapely.geometry import shape

UA = {"User-Agent": "pathfinder-pipeline/0.1"}


def download(url: str, dest: str, refresh: bool = False) -> str:
    if os.path.exists(dest) and not refresh:
        return dest
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = dest + ".part"
    with requests.get(url, headers=UA, stream=True, timeout=120) as r:
        r.raise_for_status()
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
    os.replace(tmp, dest)
    return dest


def fetch_arcgis(url: str, bbox, dest: str, refresh: bool = False) -> str:
    """Page through an ArcGIS FeatureServer layer, clipped to bbox, as WGS84 GeoJSON."""
    if os.path.exists(dest) and not refresh:
        return dest
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    feats, offset, page = [], 0, 1000
    while True:
        params = {
            "where": "1=1", "outFields": "*", "f": "geojson", "outSR": 4326, "inSR": 4326,
            "geometry": ",".join(str(v) for v in bbox), "geometryType": "esriGeometryEnvelope",
            "spatialRel": "esriSpatialRelIntersects", "resultOffset": offset, "resultRecordCount": page,
            "orderByFields": "OBJECTID",
        }
        r = requests.get(url.rstrip("/") + "/query", params=params, headers=UA, timeout=120)
        r.raise_for_status()
        d = r.json()
        if "error" in d:
            raise RuntimeError(f"{url}: {d['error']}")
        got = d.get("features", [])
        feats.extend(got)
        more = d.get("exceededTransferLimit") or d.get("properties", {}).get("exceededTransferLimit")
        if not got or (not more and len(got) < page):
            break
        offset += len(got)
    with open(dest + ".part", "w") as f:
        json.dump({"type": "FeatureCollection", "features": feats}, f)
    os.replace(dest + ".part", dest)
    return dest


# rowmaps Description field: first part is the path type.
ROWMAPS_TYPE = {"Fo": 1, "Br": 2, "Re": 3, "BO": 4}


def read_rowmaps_zip(path: str):
    """Yield (geometry, prow_type) for each right of way in a rowmaps GeoJSON zip."""
    with zipfile.ZipFile(path) as z:
        for name in sorted(z.namelist()):
            if not name.endswith(".json"):
                continue
            d = json.load(io.TextIOWrapper(z.open(name), encoding="utf-8"))
            for f in d.get("features", []):
                if not f.get("geometry"):
                    continue
                code = (f.get("properties", {}).get("Description") or "").split("|")[0]
                yield shape(f["geometry"]), ROWMAPS_TYPE.get(code, 1)


def read_geojson(path: str):
    with open(path) as f:
        d = json.load(f)
    for feat in d.get("features", []):
        if feat.get("geometry"):
            yield shape(feat["geometry"]), feat.get("properties", {})
