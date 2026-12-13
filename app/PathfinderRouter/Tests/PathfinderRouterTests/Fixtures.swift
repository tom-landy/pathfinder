import Foundation
@testable import PathfinderRouter

/// Paths in the repo, found from this file's location so tests run from anywhere.
enum Repo {
    static let root: URL = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent()  // PathfinderRouterTests
        .deletingLastPathComponent()  // Tests
        .deletingLastPathComponent()  // PathfinderRouter
        .deletingLastPathComponent()  // app
        .deletingLastPathComponent()  // repo root

    static func file(_ relative: String) -> URL { root.appendingPathComponent(relative) }
}

struct FixtureFile: Decodable {
    struct E: Decodable {
        var a: Int, b: Int, rc: UInt8, length: Double, ascent: Double, descent: Double
        var flags: [String], stiles: Int, gates: Int
    }
    struct P: Decodable {
        var type: String, name: String?, node: Int
    }
    var nodes: [[Double]]
    var edges: [E]
    var pois: [P]
}

enum Fixture {
    static func load(_ name: String) throws -> Graph {
        let data = try Data(contentsOf: Repo.file("fixtures/\(name).json"))
        let f = try JSONDecoder().decode(FixtureFile.self, from: data)
        let flagMap: [String: EdgeFlags] = ["prow": .prow, "access": .accessLand, "trail": .trail, "coast": .coast,
                                            "steps": .steps, "green": .green]
        let edges = f.edges.map { e in
            Edge(from: e.a, to: e.b, length: e.length, ascent: e.ascent, descent: e.descent,
                 roadClass: RoadClass(rawValue: e.rc)!,
                 flags: EdgeFlags(e.flags.map { flagMap[$0]! }), stiles: e.stiles, gates: e.gates)
        }
        let pois = f.pois.enumerated().map { i, p in
            POI(id: i, kind: POIKind(rawValue: p.type)!, name: p.name,
                coordinate: Coordinate(lat: f.nodes[p.node][0], lon: f.nodes[p.node][1]), node: p.node)
        }
        return Graph(lat: f.nodes.map { $0[0] }, lon: f.nodes.map { $0[1] }, elevation: f.nodes.map { $0[2] },
                     edges: edges, pois: pois)
    }

    /// Grid fixture helpers: 25 x 25, node = row * 25 + col, centre (12, 12).
    static func gridNode(_ r: Int, _ c: Int) -> Int { r * 25 + c }
}
