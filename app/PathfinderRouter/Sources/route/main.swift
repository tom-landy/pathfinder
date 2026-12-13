// Plan walks from the command line and print them as GeoJSON, for checking routes by eye (geojson.io).
//   swift run route <pack.sqlite> <lat> <lon> <minutes> [loop|cafe|pub|viewpoint|station|place] [--strict]
import Foundation
import PathfinderRouter

let args = CommandLine.arguments
guard args.count >= 5, let lat = Double(args[2]), let lon = Double(args[3]), let minutes = Double(args[4]) else {
    FileHandle.standardError.write("usage: route <pack> <lat> <lon> <minutes> [loop|cafe|pub|viewpoint|station|place] [--strict]\n".data(using: .utf8)!)
    exit(2)
}
let kind = args.count > 5 && !args[5].hasPrefix("--") ? args[5] : "loop"
let target: WalkTarget = kind == "loop" ? .loop : .kind(POIKind(rawValue: kind) ?? .cafe)
let graph = try PackReader.load(path: args[1])
let router = Router(graph: graph, options: RouterOptions(pavementsOnly: args.contains("--strict")))
let t0 = Date()
let res = try router.plan(from: Coordinate(lat: lat, lon: lon), minutes: minutes, to: target)
let dt = Date().timeIntervalSince(t0)

var features: [[String: Any]] = []
for r in res.routes {
    let line = String(format: "#%d %.2f km %.0f min climb %.0f m off-road %.0f%% green %.0f%% overlap %.0f%% no-pavement %.0f m",
                      r.id, r.distanceMetres / 1000, r.minutes, r.ascentMetres, r.offRoadShare * 100, r.greenShare * 100,
                      r.overlapShare * 100, r.noPavementMetres)
    FileHandle.standardError.write((line + "\n").data(using: .utf8)!)
    features.append(["type": "Feature",
                     "properties": ["rank": r.id, "minutes": Int(r.minutes.rounded()), "offroad": Int((r.offRoadShare * 100).rounded()), "green": Int((r.greenShare * 100).rounded())],
                     "geometry": ["type": "LineString", "coordinates": r.coordinates.map { [$0.lon, $0.lat] }]])
}
FileHandle.standardError.write(String(format: "planned in %.3f s, start snapped %.0f m\n", dt, res.startSnapMetres).data(using: .utf8)!)
let out = try JSONSerialization.data(withJSONObject: ["type": "FeatureCollection", "features": features])
FileHandle.standardOutput.write(out)
