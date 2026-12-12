# Pathfinder - Walks and Trails

An iPhone app that answers one question: "give me a walk of about N minutes, starting where I am". The walk either loops back to the start or ends at a destination (café, pub, viewpoint, station or a pin on the map). No backend, no accounts, no analytics, works offline. V1 covers East Sussex.

The full product brief and the rules for working on the code are in [CLAUDE.md](CLAUDE.md). Read that first.

## Status

| Milestone | State |
|---|---|
| 1. Pipeline builds the East Sussex pack, check script prints stats and sample routes | Done, ready for review |
| 2. Router as a Swift package with unit tests and a benchmark | Not started |
| 3. Home and Results screens on real data | Not started |
| 4. Walk screen, WeatherKit, sunset warning | Not started |
| 5. Attribution, disclaimer, icon, App Store metadata, TestFlight | Not started |

## Repo layout

```
CLAUDE.md                 Product brief and working rules
README.md                 This file
docs/data-sources-uk.md   Survey of open walking data across England, Wales, Scotland and Northern Ireland
regions/east-sussex.yaml  Region config: every source URL, licence, attribution, and when it was last checked
pipeline/                 Python data build (see pipeline/README.md)
  build.py                Builds pipeline/out/<region>.sqlite and a JSON report
  check.py                Prints graph stats and writes sample routes as GeoJSON
  pathfinder_pipeline/
    osm.py                Which OSM ways are walkable, road classes, the pavement rule, POIs
    sources.py            Downloads (cached) and readers for rowmaps zips and ArcGIS layers
    graph.py              Splits ways into edges, matches overlay layers, merges, prunes, finds components
    elevation.py          OS Terrain 50 sampling and ascent/descent along edges
    pack.py               SQLite schema and writer
app/                      Xcode project (not started)
fixtures/                 Small graphs for router tests (not started)
```

## Running the pipeline

Python 3.11 or later.

```bash
cd pipeline
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python build.py --region east-sussex --osm /path/to/east-sussex-latest.osm.pbf
.venv/bin/python check.py out/east-sussex.sqlite
```

- Without `--osm` the build downloads the extract from Geofabrik. Everything else is downloaded and cached in `pipeline/cache/` on the first run (about 170 MB, mostly the GB-wide OS Terrain 50 file).
- A build takes about 35 seconds. Outputs go to `pipeline/out/`, which is git-ignored. Packs ship as release assets, never in git.
- `--pavement strict|connectors` overrides the region's pavement rule (see open decisions below).
- `check.py` writes sample walks from seven towns to `pipeline/out/samples/*.geojson`. Drop them on geojson.io to look at them.

## Data sources (East Sussex)

| Source | What it gives | Licence |
|---|---|---|
| OpenStreetMap, Geofabrik East Sussex extract | Walking graph and points of interest | ODbL |
| East Sussex County Council rights of way, via rowmaps.com | Marks edges as footpath, bridleway or byway | OGL v3.0 |
| Natural England National Trails | South Downs Way | OGL v3.0 |
| Natural England King Charles III England Coast Path route | Coast path edges | OGL v3.0 |
| Natural England CRoW access land and Coast Path coastal margin | Open access land | OGL v3.0 |
| OS Terrain 50 | Elevation, ascent and descent | OGL v3.0 |

Exact URLs, attribution text and what was seen when each was last checked are in `regions/east-sussex.yaml`. The council's own website serves an incomplete TLS certificate chain, so its data is taken from the rowmaps.com copy, which carries the council's OGL licence.

## Region pack schema

SQLite, about 5.5 MB for East Sussex (budget 40 MB). Full schema with comments in `pipeline/pathfinder_pipeline/pack.py`.

- `nodes(id, lat, lon, elevation)`: ids are dense 0..N-1 so the app can use arrays.
- `edges(from_node, to_node, length_m, ascent_m, descent_m, road_class, surface, is_road, is_steps, is_prow, prow_type, is_access_land, is_trail, is_coast, stiles, gates, geom)`: ascent and descent are for travel from `from_node` to `to_node`. `geom` is an encoded polyline (precision 5).
- `pois(type, name, lat, lon, node_id, snap_m, opening_hours, osm)`: cafés, pubs, toilets, benches, viewpoints, car parks, stations, bus stops, stiles, gates. `opening_hours` is the raw OSM value.
- `meta(key, value)`: build date, OSM timestamp, attributions, licences.

## Current East Sussex build (strict pavement rule)

From `pipeline/out/east-sussex-report.json`:

- 42,092 nodes, 51,504 edges, 6,165 km, 13,594 POIs, 5.5 MB.
- 2,737 km of edges are rights of way (2,029 km footpath, 592 km bridleway, 49 km restricted byway, 66 km byway open to all traffic).
- 3,693 separate networks. The largest is 1,946 km.

## Decisions made so far, and why

- **Matching overlays.** Council rights of way are matched to OSM edges if 70% of points sampled every 10 m along the edge lie within 20 m of a council path. Tested against East Sussex: 64% of council path length is within 5 m of an OSM way, 80% within 10 m, 88% within 20 m. The council data is drawn for 1:10,000 maps, so the 10 m in the original brief was too tight.
- **Projection.** All matching runs in a local transverse Mercator projection built directly from WGS84. Going through British National Grid without the OSTN15 grid file can be a few metres out, which matters at a 20 m tolerance.
- **Rights of way on private tracks.** An OSM way with `designation=public_footpath` (or bridleway etc.) counts as open on foot even if it says `access=private`.
- **Elevation.** Sampled every 15 m along each edge, with a 1 m threshold so noise doesn't add up to fake climb. Terrain 50 is a 50 m grid and smooths short steep slopes. The Environment Agency 1 m LIDAR is the planned replacement for England; its web service rate limits (HTTP 429), so it needs their 5 km tile downloads.
- **Clean-up.** Chains of edges with the same attributes are merged. Dead ends under 20 m with no stile or gate are dropped. Networks under 1 km in total are dropped.

## Open decisions

1. **Pavement rule.** CLAUDE.md says roads are only used where there is a pavement (`strict`). In rural East Sussex this cuts the network apart, because country lanes without pavements join most footpaths together. The `connectors` option also allows quiet lanes without a pavement for up to 400 m between junctions, at 6 times the routing cost of a footpath, and reports the metres used so the app can warn.

   | | strict | connectors |
   |---|---|---|
   | Largest network you can walk across | 1,946 km | 7,706 km |
   | Council rights of way in that network | 704 of 3,544 km | 2,695 km |
   | Rye | No network within ~2 km | Routes found |
   | Pack size | 5.5 MB | 9.1 MB |

   The region config is set to `strict` until this is decided.
2. **Rights of way missing from OSM.** About 650 council paths (roughly 300 km) have no OSM way near them. They could be added to the graph from the council geometry, accepting positions that are only accurate to tens of metres.
3. **Unnamed destinations.** Some cafés and pubs have no name in OSM. The app should probably not offer them as destinations.

## Things a reviewer should look at

- `osm.py` `classify_way`: the walking rules. This decides what is in the graph.
- `graph.py` `split_ways` and `merge_degree_two`: graph topology, stile and gate counting, and ascent/descent when an edge is reversed during a merge.
- `graph.py` `match_lines` and `match_polygons`: overlay matching thresholds.
- `elevation.py` `grid_ref` and `Terrain50.sample`: OS grid letters, tile placement and bilinear sampling (cell centres are assumed to be half a cell in from the lower-left corner).
- `build.py` `prow_reach`: the report that says where the council's rights of way end up.
- `check.py` is a Python sketch of the router for checking data by eye, not the product router. The real one will be Swift (milestone 2).

Known gaps: there are no automated tests for the pipeline yet, the dead-end pruning can drop a short spur that leads to a POI (the POI then snaps to the next node), and the ArcGIS reader assumes each layer has an `OBJECTID` field.

## Licences and legal text

Attribution and disclaimer requirements are in CLAUDE.md under "Legal text". The pack's `meta.attributions` holds the attribution string for every source used in a build.
