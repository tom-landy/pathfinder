import CSQLite
import Foundation
import XCTest
@testable import PathfinderRouter

final class PackTests: XCTestCase {
    /// The schema the pipeline writes, read from pipeline/pathfinder_pipeline/pack.py so the two can't drift apart.
    func pipelineSchema() throws -> String {
        let src = try String(contentsOf: Repo.file("pipeline/pathfinder_pipeline/pack.py"), encoding: .utf8)
        guard let start = src.range(of: "SCHEMA = \"\"\""), let end = src.range(of: "\"\"\"", range: start.upperBound..<src.endIndex) else {
            throw XCTSkip("SCHEMA not found in pack.py")
        }
        return String(src[start.upperBound..<end.lowerBound])
    }

    func testLoadsPipelineSchema() throws {
        let path = NSTemporaryDirectory() + "pack-\(UUID().uuidString).sqlite"
        defer { try? FileManager.default.removeItem(atPath: path) }
        var db: OpaquePointer?
        XCTAssertEqual(sqlite3_open(path, &db), SQLITE_OK)
        let sql = try pipelineSchema() + """
            INSERT INTO nodes VALUES (0, 50.87, 0.01, 10), (1, 50.871, 0.01, 15), (2, 50.872, 0.011, NULL);
            INSERT INTO edges VALUES (0, 0, 1, 111.2, 5, 0, 0, 2, 0, 0, 1, 1, 0, 1, 0, 1, 1, 2, '_p~iF~ps|U_ulLnnqC'),
                                     (1, 1, 2, 130, 0, 0, 3, 1, 1, 1, 0, 0, 0, 0, 1, 0, 0, 0, '');
            INSERT INTO pois VALUES (0, 'cafe', 'Bean', 50.871, 0.01, 1, 2.0, 'Mo-Su 09:00-17:00', 'n1', NULL, NULL),
                                    (1, 'ruin', NULL, 50.871, 0.01, 1, 2.0, NULL, 'n2', NULL, NULL),
                                    (2, 'pub', NULL, 50.872, 0.011, 2, 0.0, NULL, 'n3', NULL, NULL),
                                    (3, 'place', 'Bodiam Castle', 50.872, 0.011, 2, 40.0, NULL, 'w4', 'castle', 'National Trust');
            INSERT INTO walks VALUES (0, 'Wealdway', 'rwn', NULL, NULL, 1200, '[0,0,0,0]', '["_p~iF~ps|U_ulLnnqC", ""]', 'r1'),
                                     (1, 'Broken', 'lwn', NULL, NULL, 10, '[0,0,0,0]', 'not json', 'r2');
            INSERT INTO meta VALUES ('region', 'test'), ('schema_version', '3');
            """
        var err: UnsafeMutablePointer<CChar>?
        XCTAssertEqual(sqlite3_exec(db, sql, nil, nil, &err), SQLITE_OK, err.map { String(cString: $0) } ?? "")
        sqlite3_close(db)

        let g = try PackReader.load(path: path)
        XCTAssertEqual(g.nodeCount, 3)
        XCTAssertEqual(g.elevation, [10, 15, 0])
        XCTAssertEqual(g.edges.count, 2)
        XCTAssertEqual(g.edges[0].roadClass, .path)
        XCTAssertEqual(g.edges[0].flags, [.prow, .trail, .green])
        XCTAssertEqual(g.edges[0].stiles, 1)
        XCTAssertEqual(g.edges[0].gates, 2)
        XCTAssertEqual(g.edges[1].roadClass, .lane)
        XCTAssertEqual(g.edges[1].flags, [.steps, .coast])
        XCTAssertEqual(g.edgeCoordinates(0, forward: true).count, 2)
        XCTAssertEqual(g.edgeCoordinates(1, forward: false), [g.coordinate(2), g.coordinate(1)])
        XCTAssertEqual(g.pois.map(\.kind), [.cafe, .pub, .place])  // unknown types dropped
        XCTAssertEqual(g.pois[0].openingHours, "Mo-Su 09:00-17:00")
        XCTAssertEqual(g.pois[2].subtype, "castle")
        XCTAssertEqual(g.pois[2].operatorName, "National Trust")
        XCTAssertNil(g.pois[0].operatorName)
        XCTAssertEqual(g.meta["region"], "test")
        XCTAssertEqual(g.walks.count, 1)  // the broken one is skipped
        XCTAssertEqual(g.walks[0].name, "Wealdway")
        XCTAssertEqual(g.walks[0].network, .regional)
        XCTAssertEqual(g.walks[0].pieces.count, 1)  // the empty piece is skipped
        XCTAssertEqual(g.walks[0].pieces[0].count, 2)
        XCTAssertEqual(g.walks[0].bbox.0, -120.95, accuracy: 1e-9)
    }

    func testOldPackRefused() throws {
        let path = NSTemporaryDirectory() + "pack-\(UUID().uuidString).sqlite"
        defer { try? FileManager.default.removeItem(atPath: path) }
        var db: OpaquePointer?
        XCTAssertEqual(sqlite3_open(path, &db), SQLITE_OK)
        XCTAssertEqual(sqlite3_exec(db, try pipelineSchema() + "INSERT INTO meta VALUES ('schema_version', '2');",
                                    nil, nil, nil), SQLITE_OK)
        sqlite3_close(db)
        XCTAssertThrowsError(try PackReader.load(path: path)) {
            XCTAssertTrue("\($0)".contains("older pipeline"), "\($0)")
        }
    }

    func testMissingFileThrows() {
        XCTAssertThrowsError(try PackReader.load(path: "/nonexistent/pack.sqlite"))
    }
}

/// Times plans on the real East Sussex pack. Skipped when no pack has been built.
/// Set PATHFINDER_PACK to a pack path, or build one into pipeline/out/ first.
final class BenchmarkTests: XCTestCase {
    static let samples: [(String, Coordinate)] = [
        ("lewes", Coordinate(lat: 50.8737, lon: 0.0089)),
        ("alfriston", Coordinate(lat: 50.8063, lon: 0.1579)),
        ("seaford", Coordinate(lat: 50.7710, lon: 0.1020)),
        ("hastings-old-town", Coordinate(lat: 50.8590, lon: 0.5930)),
        ("rye", Coordinate(lat: 50.9502, lon: 0.7339)),
        ("battle", Coordinate(lat: 50.9170, lon: 0.4840)),
        ("forest-row", Coordinate(lat: 51.0640, lon: 0.0310)),
    ]

    func packPath() -> String? {
        if let p = ProcessInfo.processInfo.environment["PATHFINDER_PACK"] { return p }
        for rel in ["app/Pathfinder/Packs/east-sussex.sqlite", "pipeline/out/east-sussex.sqlite"] {
            let p = Repo.file(rel).path
            if FileManager.default.fileExists(atPath: p) { return p }
        }
        return nil
    }

    func testRealPack() throws {
        guard let path = packPath() else { throw XCTSkip("no East Sussex pack built") }
        var t0 = Date()
        let g = try PackReader.load(path: path)
        print(String(format: "loaded %d nodes, %d edges, %d pois in %.2fs", g.nodeCount, g.edges.count, g.pois.count,
                     Date().timeIntervalSince(t0)))
        var worst = 0.0
        var empty: [String] = []
        for strict in [false, true] {
            for (name, p) in Self.samples {
                for (minutes, target) in [(60.0, WalkTarget.loop), (60, .kind(.cafe)), (120, .kind(.pub)),
                                          (90, .kind(.viewpoint)), (120, .loop),
                                          (90, .kind(.place))] {
                    t0 = Date()
                    let router = Router(graph: g, options: RouterOptions(pavementsOnly: strict))
                    let res = try? router.plan(from: p, minutes: minutes, to: target)
                    let dt = Date().timeIntervalSince(t0)
                    worst = max(worst, dt)
                    let desc = res?.routes.map { String(format: "%.1fkm/%.0fmin", $0.distanceMetres / 1000, $0.minutes) }
                        .joined(separator: " ") ?? "none"
                    print(String(format: "%@%@ %@ %.0f min: %.3fs  %@", strict ? "strict " : "", name, "\(target)",
                                 minutes, dt, desc))
                    if res == nil || res!.routes.isEmpty { empty.append("\(strict ? "strict " : "")\(name) \(target)") }
                }
            }
        }
        print(String(format: "slowest plan %.3fs; no result for: %@", worst, empty.joined(separator: ", ")))
    }
}
