# Pathfinder app

SwiftUI, iOS 17, MapKit, WeatherKit. No third-party code. The router is a local Swift package with no UI code, so it builds and tests on its own.

## Open and run in Xcode

Needs Xcode 16 or later (the project uses folder-synchronised groups, so new files in `Pathfinder/` are picked up without editing the project).

1. Build the region pack and copy it into the app. The pack is git-ignored, so do this once after cloning and after each pipeline build:

   ```bash
   cd pipeline && .venv/bin/python build.py --region east-sussex
   ```

   ```bash
   app/scripts/install-pack.sh
   ```

2. Open `app/Pathfinder.xcodeproj`.
3. Target Pathfinder, Signing & Capabilities: pick your team and change the bundle identifier from `com.example.pathfinder` to the Orbit family's prefix. Keep the WeatherKit capability. Xcode registers it on the App ID; WeatherKit can take up to 30 minutes to start answering for a new App ID. Until then the forecast line is simply not shown.
4. Run on an iPhone, or in the Simulator with Features, Location, Custom Location set to somewhere in East Sussex (Lewes is 50.8737, 0.0089). You can also start from the map centre with the button top left.
5. Product, Test (Cmd-U) runs the router tests, including a benchmark against the real pack if one is installed.

## Router tests from the command line

```bash
cd app/PathfinderRouter && swift test
```

Works on macOS and on Linux (needs `libsqlite3-dev`). Tests use the graphs in `/fixtures` (regenerate with `python3 fixtures/make_fixtures.py`) and read the pack schema straight from `pipeline/pathfinder_pipeline/pack.py`, so a schema change on either side fails a test. `BenchmarkTests` times 70 plans (7 towns, loops and café, pub and viewpoint walks, normal and pavements-only) on the real pack when it can find one, otherwise it is skipped. To time it on a phone, use Settings, Region, Router benchmark.

Benchmark on a Linux x86 build machine, release build: pack loads in 0.11 s, slowest plan 0.05 s. The target is 1.5 s on an iPhone 12.

## How the router works

Swift port of the Python sketch in `pipeline/check.py`, with the rules in CLAUDE.md:

- A* with a haversine heuristic over an in-memory graph (compressed adjacency arrays, reused search buffers). Cost is length times 1.0 path, 1.5 quiet road with pavement, 2.0 busier road with pavement, 6.0 lane without pavement, 10.0 fast road without pavement. Paths outside green space and access land cost 1.2. Pavements only skips the last two. Easy walk multiplies steps by 4. Edges already used in the walk cost 8 times more.
- Time is Naismith: pace (default 5 km/h, set in Settings) plus a minute per 10 m of climb.
- Loops: 16 bearings and two shapes (two or three waypoints), each tried once and once more rescaled by how far it missed. Waypoints snap to a green path node within 120 m if there is one, pulling back towards the start if needed, then to any path node, then to anything.
- Destinations: named cafés, pubs and stations only (unnamed viewpoints are fine). Up to 12 candidates within reach, preferring ones about 60% of the reach away; direct route plus detours to either side, rescaled once on real time. If nothing is within reach, the nearest are offered with their real time and a note.
- Every route must have at most 1 km of road without a pavement, and no single stretch over 400 m. The top 3 are picked by score (time error, overlap, off-road share, green share), preferring ones within 25% of the asked time, and no two may share half their edges.
- `swift run -c release route <pack> <lat> <lon> <minutes> [loop|cafe|pub|viewpoint|station|place]` prints routes as GeoJSON, for checking on geojson.io.
- The start snaps to the nearest node in a network of at least 500 nodes, within 2 km.

## Known gaps

- The app code has not been compiled yet: there was no Mac where it was written. The router package and the non-UI app files were compiled and type-checked; the SwiftUI, MapKit and WeatherKit files were only syntax-checked. Expect a few small fixes on the first Xcode build.
- Opening hours are shown as OSM has them ("Hours unknown" otherwise), not parsed. Parsing is out of scope for V1.
- The walk screen works while the app is open (the screen stays on). Background location is not set up.
- With pavements only on, Rye has no network: every way out uses a lane without a pavement.
- The icon is a placeholder drawn by `scripts/make_icon.py`. Replace it with one in the Orbit family style.
- App Store metadata and TestFlight are not done.
