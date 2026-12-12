# Pipeline

Builds a region pack (SQLite) from the sources listed in `../regions/<region>.yaml`.

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python build.py --region east-sussex
.venv/bin/python check.py out/east-sussex.sqlite
```

- `build.py` downloads into `cache/`, writes `out/<region>.sqlite` and `out/<region>-report.json`.
  `--osm FILE` uses a local extract (Geofabrik can't be reached from the cloud sessions).
  `--pavement strict|connectors` overrides the region's pavement rule.
- `check.py --strict` skips roads without a pavement, like the app's "pavements only" mode.
- `check.py` prints graph stats and writes sample routes as GeoJSON to `out/samples/` (drop them on geojson.io).
- `out/` and `cache/` are git-ignored. Packs ship as release assets.

Tests: `.venv/bin/python -m unittest discover -s tests -t .` (standard library only).

The report's `prow_reach_km` says where the council's rights of way ended up: in the main network,
in smaller cut-off networks, only alongside roads left out for having no pavement, or not in OSM at all.
