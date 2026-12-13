# Pathfinder - Walks and Trails

An iPhone app that answers one question: "give me a walk of about N minutes, starting where I am". The walk either loops back to the start or ends at a destination (café, pub, viewpoint, station or a pin on the map). No backend, no accounts, no analytics, works offline. V1 covers East Sussex.

The full product brief and the rules for working on the code are in [CLAUDE.md](CLAUDE.md). Read that first.

## Status

| Milestone | State |
|---|---|
| 1. Pipeline builds the East Sussex pack, check script prints stats and sample routes | Done. First review's fixes applied |
| 2. Router as a Swift package with unit tests and a benchmark | Done. 26 tests pass; benchmark on the real pack below |
| 3. Home and Results screens on real data | Written, not yet built in Xcode (no Mac in the build environment) |
| 4. Walk screen, WeatherKit, sunset warning | Written, not yet built in Xcode |
| 5. Attribution, disclaimer, icon, App Store metadata, TestFlight | Attribution, disclaimer, privacy manifest and a placeholder icon done. Store metadata and TestFlight not started |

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
  tests/                  Unit tests (standard library unittest)
app/                      iOS app (see app/README.md)
  Pathfinder.xcodeproj    Open this in Xcode
  Pathfinder/             SwiftUI app sources, assets, privacy manifest; Packs/ holds the region pack (git-ignored)
  PathfinderRouter/       Swift package: pack reader, A* router, loops, destinations, walk progress, sunset. No UI code
  scripts/                install-pack.sh (copies the built pack into the app), make_icon.py (placeholder icon)
fixtures/                 Small test graphs for the router, written by make_fixtures.py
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
- `check.py` writes sample walks from seven towns to `pipeline/out/samples/*.geojson`. Drop them on geojson.io to look at them. `--strict` tries the app's "pavements only" mode by skipping roads without a pavement.

Tests (no extra dependencies, about a second):

```bash
cd pipeline
.venv/bin/python -m unittest discover -s tests -t .
```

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

SQLite, about 8 MB for East Sussex (budget 40 MB). Full schema with comments in `pipeline/pathfinder_pipeline/pack.py`.

- `nodes(id, lat, lon, elevation)`: ids are dense 0..N-1 so the app can use arrays.
- `edges(from_node, to_node, length_m, ascent_m, descent_m, road_class, surface, is_road, is_steps, is_prow, prow_type, is_access_land, is_trail, is_coast, is_green, stiles, gates, geom)`:
  - ascent and descent are for travel from `from_node` to `to_node`; going the other way they swap.
  - `road_class`: 0 path, 1 quiet road with pavement, 2 busier road with pavement, 3 short lane without pavement, 4 short stretch of fast road without pavement.
  - `is_green`: the edge runs through a park, wood, common, nature reserve, heath, meadow, farmland or beach mapped in OSM (not private ones or house gardens).
  - `geom` is an encoded polyline (precision 5).
- `pois(type, name, lat, lon, node_id, snap_m, opening_hours, osm, subtype, operator)`: cafés, pubs, toilets, benches, viewpoints, car parks, stations, bus stops, places, plus stiles and gates that sit on a graph edge. Destination POIs are pinned into the graph, so `node_id` is the point on the path nearest the POI. `opening_hours` is the raw OSM value.
  - Places (`type = 'place'`) are castles, abbeys, notable historic sites (only those with a Wikipedia or Wikidata link or a heritage listing), museums, nature reserves, country parks, gardens, attractions, and anything run by the National Trust, English Heritage, Woodland Trust, a Wildlife Trust or the RSPB. `subtype` says which; `operator` is set when OSM tags one of those bodies, which it often doesn't (Bodiam Castle has no operator tag). Places are not pinned: they get the nearest node within 1.5 km, because big areas like nature reserves have no single entrance. Duplicates with the same name within 1.5 km, and parts like "Battle Abbey Dormitory", are dropped. East Sussex: 149 places.
- `walks(name, network, operator, ref, length_m, bbox, geom, osm)`: named walking routes from OSM route relations (route=hiking, foot or walking), for drawing on the map. National Trails, regional paths like the Wealdway and Vanguard Way, and local waymarked walks, about 20 of them National Trust walks. `geom` is a JSON list of encoded polylines, one per continuous piece inside the region. East Sussex: 52 walks, 865 km. Schema version 2; the app refuses older packs.
- `meta(key, value)`: build date, OSM timestamp, pavement rule and caps, attributions, licences.

## Current East Sussex build

From `pipeline/out/east-sussex-report.json`, connectors rule:

- 65,754 nodes, 80,816 edges, 8,050 km, 10,758 POIs (149 places), 52 named walks, 8.2 MB. Build takes about 50 seconds.
- 3,007 km of edges are rights of way (2,247 km footpath, 633 km bridleway, 53 km restricted byway, 75 km byway open to all traffic).
- 1,337 km of lanes without a pavement and 69 km of fast road without a pavement, all in short stretches between junctions.
- The largest connected network is 6,736 km, and holds 2,488 km of the council's 3,544 km of rights of way.
- 438 km of council rights of way have nothing walkable in OSM near them. 645 km of tracks have no right of way, no access land and no foot tag.

## Decisions made so far, and why

- **Pavement rule: connectors.** Strict "pavements only" split the county into 3,693 pieces, left 704 km of rights of way in the main network and cut Rye off. Connectors keep short lanes without pavements (capped by length) and store them as road classes 3 and 4, so the app can still offer strict mode at runtime. Each fast-road cap was tested: 100 m or 150 m for fast tertiary roads cuts the main network from 6,736 km to about 4,800 km, because one 150 to 200 m stretch joins two halves of the county.
- **Matching overlays.** Council rights of way are matched to OSM edges when 70% of points sampled every 10 m along the edge lie within 20 m of a council path that runs along the edge (points near a line that only crosses the edge don't count). Tested against East Sussex: 64% of council path length is within 5 m of an OSM way, 80% within 10 m, 88% within 20 m. The council data is drawn for 1:10,000 maps, so the 10 m in the original brief was too tight. An edge that is part footpath, part bridleway takes the longer type.
- **Council paths missing from OSM are not added.** Their position is only good to tens of metres, and joining them up could send people across hedges, ditches or railways.
- **Projection.** All matching runs in a local transverse Mercator projection built directly from WGS84. Going through British National Grid without the OSTN15 grid file can be a couple of metres out.
- **Rights of way on private tracks.** A way with `designation=public_footpath` (or bridleway etc.) counts as open on foot even if it says `access=private`.
- **Barriers.** Locked or private gates and fences without foot access cut the graph. Stiles and gates on a junction are counted on the path, not the road.
- **POIs.** Destination POIs are pinned onto the nearest edge (up to 200 m away) before clean-up, so routes end beside them and merging or pruning can't remove them.
- **Elevation.** Sampled every 15 m along each final edge. Ascent and descent come from a Douglas-Peucker simplified height profile (1 m tolerance), so noise is ignored, gentle steady climbs are kept, and ascent minus descent always equals the height difference between the ends. Terrain 50 is a 50 m grid and smooths short steep slopes; the Environment Agency 1 m LIDAR is the planned replacement for England.
- **Clean-up order.** Merge, drop over-long connector lanes, pin POIs, count barriers, prune dead ends under 20 m (repeatedly), merge again, drop networks under 1 km, add elevation, simplify.
- **Unnamed cafés, pubs and stations** stay in the pack but are not offered as destinations.

## Open questions

1. **Tracks.** 645 km of `highway=track` has no right of way, no access land and no foot tag. Many will be private farm tracks. Options: a routing penalty, or leaving them out unless they link two rights of way.
2. **LIDAR.** Wire up the Environment Agency 5 km tile downloads, and enable the OSTN15 grid in pyproj before sampling 1 m data.
3. **Per-route caps** on road without a pavement (1 km total, 400 m in one stretch) are in `check.py`; check them against real walks before the Swift router copies them.

## Things a reviewer should look at

- `osm.py` `classify_way` and `barrier_kind`: the walking rules. This decides what is in the graph.
- `graph.py` `split_ways`, `pin_points` and `merge_degree_two`: graph topology, blocked barriers, POI pinning and loops.
- `graph.py` `match_lines`: overlay matching and the alignment check.
- `graph.py` `climb` and `dp_indices`: ascent and descent.
- `elevation.py`: OS grid letters, tile placement and bilinear sampling (cell centres are half a cell in from the lower-left corner).
- `build.py` `main`: the order of the clean-up steps.
- `check.py` is a Python sketch of the router for checking data by eye, not the product router. The real one will be Swift (milestone 2).

Known gaps: multipolygon relations (some large car parks and stations) are skipped as POIs. `prow_reach` works on proximity, so it slightly over-credits the main network where a path crosses it.

## Licences and legal text

Attribution and disclaimer requirements are in CLAUDE.md under "Legal text". The pack's `meta.attributions` holds the attribution string for every source used in a build.
