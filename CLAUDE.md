# Pathfinder

App Store name: **Pathfinder - Walks and Trails**. Part of the Orbit family (Orbit, Satellite, Binary). Use the same icon language and the same privacy approach as those apps.

## The one job

"Give me a circular walk of about N minutes, starting where I am." You can optionally ask for it to finish at a café or pub. That is the product. Every feature should be judged on whether it makes that answer quicker or better.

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
   - Include: footway, path, track, bridleway, steps, pedestrian, living_street, residential, service, unclassified, tertiary, and anything tagged foot=yes or foot=designated.
   - Exclude: foot=no, access=private (unless foot=yes), motorways and trunk roads. Exclude primary roads unless they have a pavement (sidewalk) tag.
   - Points of interest: cafés, pubs, toilets, benches, viewpoints, car parks, stiles, gates.
2. **East Sussex County Council public rights of way** from the council's WFS. Use it to mark graph edges as rights of way by buffer matching (about 10 m tolerance, tune with tests). The data is refreshed every six months. Check its licence before shipping and record the result in ATTRIBUTION.md.
3. **Natural England CRoW access layer** (GeoJSON). Mark edges and areas that are open access land.
4. **Natural England National Trails** (OGL). Mark edges on the South Downs Way and other trails.
5. **OS Terrain 50** (OS OpenData). Sample an elevation for each graph node, so the app can give ascent figures and an elevation profile.

Output tables: nodes (id, lat, lon, elevation), edges (from, to, length_m, ascent_m, surface class, is_prow, is_access_land, is_trail, is_road), pois (type, name, lat, lon, nearest node), meta (sources, build date, licences).

Size budget: under 40 MB per county. Simplify geometry and drop dead ends shorter than 20 m that have no POI.

## Router (on device, Swift)

- Load the region pack into an in-memory graph at launch. Use A* with a haversine heuristic.
- Edge cost is length multiplied by a preference factor: right of way or path 1.0, quiet road 1.5, road with a pavement 2.0, road without one 6.0. Add a penalty for steps if the user picks an "easy walk" option.
- Time: Naismith's rule, 5 km/h plus 1 minute per 10 m of ascent. Let the user change their pace in settings.
- Building loops: turn the target time into a distance D. Pick 2 or 3 waypoints about D/3 from the start at spread-out bearings, snap them to the graph, and route start, waypoint 1, waypoint 2, start. Penalise reusing edges heavily so it doesn't send you out and back on the same path. Try 12 to 20 bearing sets and score each by distance error, overlap, share of off-road path, and an optional POI near the end. Return the top 3.
- The café/pub option forces the last waypoint to be a matching POI that is open (use opening_hours where OSM has it and mark the rest as "hours unknown").
- Target: three options in under 1.5 seconds on an iPhone 12.

## App screens (V1)

1. **Home.** Map centred on the user, a time slider (20 to 180 minutes), a toggle for "end at café or pub", and a Go button.
2. **Results.** Three route cards showing distance, time, ascent, how much is off-road, and a count of stiles and gates. Selecting a card shows that route on the map.
3. **Walk.** Map that follows the user along the route, with progress and time left. No turn-by-turn voice in V1.
4. **Settings.** Pace, easy walk option, units, attribution and disclaimers.

Weather: use WeatherKit to show a one-line forecast for the walk window, and warn if sunset falls before the estimated finish.

## Legal text (must ship)

- Attribution screen: OpenStreetMap contributors (ODbL), East Sussex County Council, Natural England, and "Contains OS data © Crown copyright and database right".
- Disclaimer: routes are suggestions. Rights of way data is the council's interpretation, not the legal Definitive Map. Follow signs and closures on the ground.

## Not in V1

Accounts, sharing, social features, saved history synced to a server, turn-by-turn voice, OS Explorer-style map tiles, Android, any county other than East Sussex, CarPlay.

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
