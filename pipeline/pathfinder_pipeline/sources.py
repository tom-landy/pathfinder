"""Download and read the non-OSM sources. Every download is cached under pipeline/cache."""
from __future__ import annotations

import collections
import io
import json
import os
import time
import zipfile

import requests
from shapely.geometry import shape

UA = {"User-Agent": "pathfinder-pipeline/0.1"}


def _get(url, retries=4, **kw):
    """GET with retries and backoff on timeouts, connection errors, 429 and 5xx."""
    for attempt in range(retries + 1):
        try:
            r = requests.get(url, headers=UA, timeout=120, **kw)
            if r.status_code == 429 or r.status_code >= 500:
                raise requests.HTTPError(f"{r.status_code} from {url}", response=r)
            r.raise_for_status()
            return r
        except (requests.ConnectionError, requests.Timeout, requests.HTTPError) as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            transient = status is None or status == 429 or status >= 500
            if attempt == retries or not transient:
                raise
            time.sleep(2 ** attempt)


def download(url: str, dest: str, refresh: bool = False) -> str:
    if os.path.exists(dest) and not refresh:
        return dest
    os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
    tmp = dest + ".part"
    with _get(url, stream=True) as r:
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
    os.replace(tmp, dest)
    return dest


def fetch_arcgis(url: str, bbox, dest: str, refresh: bool = False) -> str:
    """Page through an ArcGIS FeatureServer layer, clipped to bbox, as WGS84 GeoJSON."""
    if os.path.exists(dest) and not refresh:
        return dest
    os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
    base = url.rstrip("/")
    info = _get(base, params={"f": "json"}).json()
    oid = info.get("objectIdField") or "OBJECTID"
    page = min(int(info.get("maxRecordCount") or 1000), 2000)
    feats, offset = [], 0
    while True:
        params = {
            "where": "1=1", "outFields": "*", "f": "geojson", "outSR": 4326, "inSR": 4326,
            "geometry": ",".join(str(v) for v in bbox), "geometryType": "esriGeometryEnvelope",
            "spatialRel": "esriSpatialRelIntersects", "resultOffset": offset, "resultRecordCount": page,
            "orderByFields": oid,
        }
        d = _get(base + "/query", params=params).json()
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


def read_rowmaps_zip(path: str, unknown: collections.Counter | None = None):
    """Yield (geometry, prow_type) for each right of way in a rowmaps GeoJSON zip.

    Paths with a type code that isn't recognised are skipped and counted in `unknown`.
    """
    with zipfile.ZipFile(path) as z:
        for name in sorted(z.namelist()):
            if not name.endswith(".json"):
                continue
            with z.open(name) as fh:
                d = json.load(io.TextIOWrapper(fh, encoding="utf-8-sig"))
            for f in d.get("features", []):
                if not f.get("geometry"):
                    continue
                code = (f.get("properties", {}).get("Description") or "").split("|")[0].strip()
                if code not in ROWMAPS_TYPE:
                    if unknown is not None:
                        unknown[code] += 1
                    continue
                yield shape(f["geometry"]), ROWMAPS_TYPE[code]


def read_geojson(path: str):
    with open(path) as f:
        d = json.load(f)
    for feat in d.get("features", []):
        if feat.get("geometry"):
            yield shape(feat["geometry"]), feat.get("properties", {})
