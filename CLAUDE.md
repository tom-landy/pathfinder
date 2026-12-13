# Pathfinder

App Store name: **Pathfinder - Walks and Trails**. Part of the Orbit family (Orbit, Satellite, Binary). Use the same icon language and the same privacy approach as those apps.

## The one job

"Give me a walk of about N minutes, starting where I am." The walk either loops back to the start or ends at a destination: a café, a pub, a viewpoint, a station, or a place I pick on the map. Destination walks are the more common case and come first. That is the product. Every feature should be judged on whether it makes that answer quicker or better.

## Hard constraints

- iPhone first, iPad second. SwiftUI, iOS 17 minimum, MapKit for the map, no third-party UI frameworks.
- No backend, no accounts, no analytics. Location stays on the device. The app works fully offline once a region is installed.
- No paid services. Everything comes from open data or Apple frameworks covered by the developer membership.
- V1 covers East Sussex only. The pipeline must be built so adding a county means a config entry, not new code.
- All generated data comes from scripts that can be run again. Nothing is edited by hand.

## Repo layout

```
/app        Xcode project (Pathfinder)
/pipeline   Python data build, outputs region packs
/regions    Region config (one YAML per county)
/fixtures   Small test graphs for router unit tests
```

## Data pipeline (/pipeline)

Python 3, one command: `python build.py --region east-sussex`. It outputs a single region pack (SQLite) that the app ships with.

Sources:

1. **OpenStreetMap** from the Geofabrik England county extract for East Sussex. This is the base walking graph.
   - Include: footway, path, track, bridleway, steps, pedestrian, and anything tagged foot=yes or foot=designated.
   - Roads with a pavement are used normally. A road counts as having one if it has a sidewalk tag (both, left, right), or the pavement is mapped separately (sidewalk=separate, in which case the separate footway is used instead of the road). residential and living_street are assumed to have a pavement unless tagged sidewalk=no, because UK OSM rarely tags them.
   - Roads without a pavement (the `connectors` pavement rule, decided after the first review): quiet lanes are kept only as short connectors between paths, capped by length between junctions (400 m for residential, unclassified and service roads; 200 m for tertiary roads; 200 m for tertiary roads at the national limit or 50 mph and over). They are stored as road_class 3 (lane) and 4 (fast road), so the app can still offer a strict "pavements only" mode by skipping them. Service driveways, parking aisles and emergency access roads are never connectors. Secondary and primary roads without a pavement are never used. The strict rule cut Rye off and left only 20% of East Sussex rights of way in the main network.
   - Exclude: motorways and trunk roads (even with a pavement tag), foot=no/private/use_sidepath/customers/discouraged/permit, access=no/private/customers/permit/military unless foot=yes/designated/permissive, and indoor=yes. A public right of way designation counts as foot=designated.
   - Barriers: a locked gate, a gate with private/no access, or a fence/wall/hedge node without foot=yes blocks the way. Stiles and gates are counted per edge.
   - The build reports how many rights of way pieces end up cut off from the rest of the network, and how many km of tracks have no sign that walkers may use them, so the effect on rural routes can be checked.
   - Points of interest: cafés, pubs, toilets, benches, viewpoints, car parks, stiles, gates.
   - Places to walk to: castles, abbeys, notable historic sites, museums, nature reserves, country parks, attractions, and National Trust, English Heritage, Woodland Trust, Wildlife Trust and RSPB sites, with the operator kept for a badge.
   - Named walking routes (OSM route relations) for drawing on the map.
2. **Public rights of way** from the highway authority, under OGL v3.0. Use it to mark graph edges as rights of way by buffer matching (20 m for East Sussex, set per region; lines that only cross an edge don't count). Don't add council paths that are missing from OSM: their position is only good to tens of metres. For England and Wales, rowmaps.com republishes 149 authorities' data as GeoJSON in one consistent format; use that, with each authority's own download recorded in the region config as the upstream source. East Sussex data is refreshed every six months. Brighton and Hove is a separate authority and needs its own entry. See docs/data-sources-uk.md.
3. **Natural England CRoW access layer** (GeoJSON). Mark edges and areas that are open access land.
4. **Natural England National Trails** (OGL). Mark edges on the South Downs Way and other trails.
5. **Coast.** King Charles III England Coast Path route and coastal margin (Natural England), and the Wales Coast Path (Natural Resources Wales, OGL). Mark coast path edges, and treat the coastal margin as access land.
6. **Elevation.** Use the most accurate open source for each area: Environment Agency LIDAR Composite DTM 1 m (OGL) for England, falling back to OS Terrain 50 where LIDAR has gaps. Sample elevation along each edge (every 10 to 20 m), not only at its ends, so simplified geometry does not lose climb.

Output tables: nodes (id, lat, lon, elevation), edges (from, to, length_m, ascent_m, surface class, is_prow, is_access_land, is_trail, is_coast, is_green, is_road), pois (type, name, lat, lon, nearest node, and for places a subtype and operator), walks (named walking routes from OSM, for the map), meta (sources, build date, licences).

Size budget: under 40 MB per county. Simplify geometry and drop dead ends shorter than 20 m that have no POI.

## Router (on device, Swift)

- Load the region pack into an in-memory graph at launch. Use A* with a haversine heuristic.
- Edge cost is length multiplied by a preference factor: right of way or path 1.0, quiet road with a pavement 1.5, busier road with a pavement 2.0, lane without a pavement 6.0, fast road without a pavement 10.0. A path outside parks, woods, commons and other green space (and not on access land) costs 1.2, so walks stay in green space where they can. Reject any route with more than 1 km of road without a pavement in total, or more than 400 m in one stretch. A "pavements only" setting skips road_class 3 and 4 altogether. Add a penalty for steps if the user picks an "easy walk" option.
- Time: Naismith's rule, 5 km/h plus 1 minute per 10 m of ascent. Let the user change their pace in settings.
- Building loops: turn the target time into a distance D. Pick 2 or 3 waypoints about D/3 from the start at spread-out bearings, snap them to the graph, and route start, waypoint 1, waypoint 2, start. Penalise reusing edges heavily so it doesn't send you out and back on the same path. Try 12 to 20 bearing sets and score each by distance error, overlap, share of off-road path, and an optional POI near the end. Return the top 3.
- Destination walks: pick matching destinations whose walking time is no more than the target, then add one or two waypoints off to the side to stretch the route towards the target time without doubling back. Rescale the detour once using the first result's real time, because hills add Naismith minutes. If the nearest match is further than the target, say so and offer it anyway with its real time. Score the same way as loops. Don't offer unnamed cafés, pubs or stations.
- Café and pub destinations should be open on arrival (use opening_hours where OSM has it and mark the rest as "hours unknown").
- Target: three options in under 1.5 seconds on an iPhone 12.

## App screens (V1)

1. **Home.** Map centred on the user, a time slider (20 to 180 minutes), a choice of loop or destination (café, pub, viewpoint, station, or a pin on the map), and a Go button.
2. **Results.** Three route cards showing distance, time, ascent, how much is off-road, and a count of stiles and gates. Selecting a card shows that route on the map.
3. **Walk.** Map that follows the user along the route, with progress and time left. No turn-by-turn voice in V1.
4. **Settings.** Pace, easy walk option, units, attribution and disclaimers.

Weather: use WeatherKit to show a one-line forecast for the walk window, and warn if sunset falls before the estimated finish.

## Legal text (must ship)

- Attribution screen: OpenStreetMap contributors (ODbL), East Sussex County Council, rowmaps.com, Natural England, Environment Agency, Natural Resources Wales (when Wales is covered), and "Contains OS data © Crown copyright and database right".
- Disclaimer: routes are suggestions. Rights of way data is the council's interpretation, not the legal Definitive Map. Follow signs and closures on the ground.

## Not in V1

Accounts, sharing, social features, saved history synced to a server, turn-by-turn voice, OS Explorer-style map tiles, Android, any county other than East Sussex, CarPlay, opening hours parsing beyond the basics.

## Milestones

1. Pipeline builds the East Sussex pack, and a test script prints graph stats and some sample routes as GeoJSON for checking by eye.
2. Router in a Swift package with unit tests against /fixtures, plus a benchmark.
3. Home and Results screens on real data.
4. Walk screen, WeatherKit, sunset warning.
5. Attribution, disclaimer, icon, App Store metadata, TestFlight.

## Working rules for Claude Code

- Before writing pipeline code, check that the Geofabrik extract URL and the council WFS endpoint are live, and log the exact URLs in /regions/east-sussex.yaml.
- Keep the router free of UI code so it can be tested on its own.
- Commit the pipeline output to the repo only as a release asset, not in git history.
- Ask before adding any dependency.
