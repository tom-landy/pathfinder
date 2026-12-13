import XCTest
@testable import PathfinderRouter

final class GeoTests: XCTestCase {
    func testDecodePolyline() {
        // The example from Google's polyline documentation.
        let c = Geo.decodePolyline("_p~iF~ps|U_ulLnnqC_mqNvxq`@")
        XCTAssertEqual(c.count, 3)
        XCTAssertEqual(c[0].lat, 38.5, accuracy: 1e-9)
        XCTAssertEqual(c[0].lon, -120.2, accuracy: 1e-9)
        XCTAssertEqual(c[2].lat, 43.252, accuracy: 1e-9)
        XCTAssertEqual(c[2].lon, -126.453, accuracy: 1e-9)
    }

    func testOffsetRoundTrip() {
        let a = Coordinate(lat: 50.87, lon: -0.01)
        let b = Geo.offset(a, bearing: 70, metres: 1234)
        XCTAssertEqual(Geo.distance(a, b), 1234, accuracy: 0.5)
        XCTAssertEqual(Geo.bearing(a, b), 70, accuracy: 0.1)
    }

    func testNaismith() {
        XCTAssertEqual(Router.minutes(metres: 5000, ascent: 100, paceKmh: 5), 70, accuracy: 1e-9)
        XCTAssertEqual(Router.minutes(metres: 4000, ascent: 0, paceKmh: 4), 60, accuracy: 1e-9)
    }
}

final class SearchTests: XCTestCase {
    func steps(_ options: RouterOptions) throws -> [Int]? {
        let g = try Fixture.load("choice")
        let r = Router(graph: g, options: options)
        return r.route(via: [0, 1])?.map(\.edge)
    }

    func testPrefersStepsWhenShortest() throws {
        // Steps 600 m beat path 900 m and lane 500 m x 6.
        XCTAssertEqual(try steps(RouterOptions()), [4, 5])
    }

    func testEasyWalkAvoidsSteps() throws {
        XCTAssertEqual(try steps(RouterOptions(easyWalk: true)), [1, 2, 3])
    }

    func testDirectionOfSteps() throws {
        let g = try Fixture.load("choice")
        let r = Router(graph: g)
        let back = r.route(via: [1, 0])!
        XCTAssertEqual(back.map(\.edge), [5, 4])
        XCTAssertEqual(back.map(\.forward), [false, false])
    }

    func testLaneUsedOnlyWhenNoOtherWay() throws {
        // Remove the path and steps: only the lane is left.
        let full = try Fixture.load("choice")
        let lane = Graph(lat: full.lat, lon: full.lon, edges: [full.edges[0]])
        XCTAssertEqual(Router(graph: lane).route(via: [0, 1])?.map(\.edge), [0])
        XCTAssertNil(Router(graph: lane, options: RouterOptions(pavementsOnly: true)).route(via: [0, 1]))
    }

    func testPrefersGreenPath() throws {
        // A to B: 600 m of alley (path, not green) or 660 m through a park. The park wins: 660 < 600 x 1.2.
        let lat = [50.80, 50.80, 50.801, 50.799], lon = [0.10, 0.108, 0.104, 0.104]
        let g = Graph(lat: lat, lon: lon, edges: [
            Edge(from: 0, to: 2, length: 300), Edge(from: 2, to: 1, length: 300),
            Edge(from: 0, to: 3, length: 330, flags: .green), Edge(from: 3, to: 1, length: 330, flags: .green),
        ])
        let r = Router(graph: g)
        XCTAssertEqual(r.route(via: [0, 1])?.map(\.edge), [2, 3])
        let s = r.summarise(r.route(via: [0, 1])!, end: .loop, target: 10)
        XCTAssertEqual(s.greenShare, 1, accuracy: 1e-9)
        // Open access land counts as green too.
        XCTAssertTrue(Edge(from: 0, to: 1, length: 1, flags: .accessLand).isGreenPath)
        XCTAssertFalse(Edge(from: 0, to: 1, length: 1, roadClass: .quietRoad, flags: .green).isGreenPath)
    }

    func testUnreachableIsNil() throws {
        let g = try Fixture.load("choice")
        XCTAssertNil(Router(graph: g).route(via: [0, 5]))
    }

    func testReuseIsPenalisedButAllowed() throws {
        let g = try Fixture.load("choice")
        let r = Router(graph: g)
        // There and back: the return leg avoids the steps already used and takes the path.
        let s = r.route(via: [0, 1, 0])!.map(\.edge)
        XCTAssertEqual(s, [4, 5, 3, 2, 1])
        // Used marks are cleared afterwards.
        XCTAssertTrue(r.used.allSatisfy { $0 == 0 })
    }

    func testSnapAcrossMeridian() throws {
        let g = try Fixture.load("grid")
        // Just west and just east of longitude 0, both must find their own nearby node.
        let west = g.nearestNode(to: Coordinate(lat: g.lat[Fixture.gridNode(12, 11)], lon: g.lon[Fixture.gridNode(12, 11)] + 0.00001))!
        XCTAssertEqual(west.node, Fixture.gridNode(12, 11))
        let east = g.nearestNode(to: Coordinate(lat: g.lat[Fixture.gridNode(12, 13)], lon: g.lon[Fixture.gridNode(12, 13)] - 0.00001))!
        XCTAssertEqual(east.node, Fixture.gridNode(12, 13))
    }
}

final class PlanTests: XCTestCase {
    var graph: Graph!
    var centre: Coordinate!

    override func setUpWithError() throws {
        graph = try Fixture.load("grid")
        centre = graph.coordinate(Fixture.gridNode(12, 12))
    }

    func testLoops() throws {
        let res = try Router(graph: graph).plan(from: centre, minutes: 60, to: .loop)
        XCTAssertFalse(res.routes.isEmpty)
        XCTAssertLessThanOrEqual(res.routes.count, 3)
        for r in res.routes {
            XCTAssertEqual(Geo.distance(r.coordinates.first!, centre), 0, accuracy: 1)
            XCTAssertEqual(Geo.distance(r.coordinates.last!, centre), 0, accuracy: 1)
            XCTAssertEqual(r.minutes, 60, accuracy: 15, "loop of \(r.minutes) min")
            XCTAssertLessThan(r.overlapShare, 0.5)
            XCTAssertEqual(r.cumulativeMetres.last!, r.distanceMetres, accuracy: 0.01)
            XCTAssertEqual(r.coordinates.count, r.cumulativeMetres.count)
        }
        XCTAssertEqual(res.routes.map(\.id), Array(1...res.routes.count))
    }

    func testCafeSkipsUnnamed() throws {
        let res = try Router(graph: graph).plan(from: centre, minutes: 60, to: .kind(.cafe))
        XCTAssertFalse(res.routes.isEmpty)
        for r in res.routes {
            guard case .poi(let p) = r.end else { return XCTFail("not a POI walk") }
            XCTAssertEqual(p.name, "The Corner Café")
            XCTAssertEqual(Geo.distance(r.coordinates.last!, p.coordinate), 0, accuracy: 1)
            XCTAssertFalse(r.longerThanTarget)
        }
        // A detour should stretch at least one option towards the target.
        XCTAssertTrue(res.routes.contains { abs($0.minutes - 60) < 12 }, res.routes.map(\.minutes).description)
    }

    func testUnnamedViewpointIsFine() throws {
        let res = try Router(graph: graph).plan(from: centre, minutes: 60, to: .kind(.viewpoint))
        XCTAssertFalse(res.routes.isEmpty)
    }

    func testFarDestinationOfferedWithRealTime() throws {
        // The station is about 1.7 km away; 20 minutes can't reach it.
        let res = try Router(graph: graph).plan(from: centre, minutes: 20, to: .kind(.station))
        XCTAssertEqual(res.routes.count, 1)
        XCTAssertTrue(res.routes[0].longerThanTarget)
        XCTAssertGreaterThan(res.routes[0].minutes, 25)
        XCTAssertNotNil(res.note)
    }

    func testNoDestinations() {
        XCTAssertThrowsError(try Router(graph: graph).plan(from: centre, minutes: 60, to: .kind(.toilets))) {
            XCTAssertEqual($0 as? PlanError, .noDestinations)
        }
    }

    func testPointOnMap() throws {
        let p = graph.coordinate(Fixture.gridNode(16, 8))
        let res = try Router(graph: graph).plan(from: centre, minutes: 45, to: .point(p))
        XCTAssertFalse(res.routes.isEmpty)
        for r in res.routes { XCTAssertEqual(Geo.distance(r.coordinates.last!, p), 0, accuracy: 1) }
    }

    func testWalkToOnePlace() throws {
        let p = POI(id: 99, kind: .place, name: "Grid Castle", coordinate: graph.coordinate(Fixture.gridNode(18, 18)),
                    node: Fixture.gridNode(18, 18), subtype: "castle", operatorName: "National Trust")
        let res = try Router(graph: graph).plan(from: centre, minutes: 60, to: .poi(p))
        XCTAssertFalse(res.routes.isEmpty)
        for r in res.routes {
            XCTAssertEqual(r.end, .poi(p))
            XCTAssertEqual(Geo.distance(r.coordinates.last!, p.coordinate), 0, accuracy: 1)
        }
    }

    func testPathEdgesInBox() throws {
        // A 300 m box around the centre: 4 x 4 nodes, all edges are paths except row 12 (a road).
        let c = graph.coordinate(Fixture.gridNode(12, 12)), d = graph.coordinate(Fixture.gridNode(15, 15))
        let edges = graph.pathEdges(minLat: c.lat - 1e-6, minLon: c.lon - 1e-6, maxLat: d.lat + 1e-6, maxLon: d.lon + 1e-6,
                                    limit: 1000)!
        XCTAssertFalse(edges.contains { graph.edges[$0].roadClass != .path && !graph.edges[$0].flags.contains(.prow) })
        // Every path edge between two nodes in the box is there.
        let inBox = Set((12...15).flatMap { r in (12...15).map { Fixture.gridNode(r, $0) } })
        let expected = graph.edges.indices.filter {
            let e = graph.edges[$0]
            return inBox.contains(Int(e.from)) && inBox.contains(Int(e.to)) && e.roadClass == .path
        }
        XCTAssertTrue(Set(expected).isSubset(of: Set(edges)))
        XCTAssertNil(graph.pathEdges(minLat: c.lat - 0.01, minLon: c.lon - 0.01, maxLat: c.lat + 0.01,
                                     maxLon: c.lon + 0.01, limit: 10))
    }

    func testOutsideNetwork() {
        let far = Coordinate(lat: 51.5, lon: -0.12)
        XCTAssertThrowsError(try Router(graph: graph).plan(from: far, minutes: 60, to: .loop)) {
            guard case .outsideNetwork = $0 as? PlanError else { return XCTFail("\($0)") }
        }
    }

    func testAscentCountsInTime() throws {
        // East is uphill (2 m per 100 m column). Walking east costs Naismith minutes; west does not.
        let r = Router(graph: graph)
        let east = r.summarise(r.route(via: [Fixture.gridNode(0, 0), Fixture.gridNode(0, 10)])!, end: .loop, target: 10)
        let west = r.summarise(r.route(via: [Fixture.gridNode(0, 10), Fixture.gridNode(0, 0)])!, end: .loop, target: 10)
        XCTAssertEqual(east.ascentMetres, 20, accuracy: 1e-6)
        XCTAssertEqual(west.ascentMetres, 0, accuracy: 1e-6)
        XCTAssertEqual(east.minutes - west.minutes, 2, accuracy: 1e-6)
        XCTAssertEqual(east.stiles, 0)
    }

    func testCapsRejectLongRoadWithoutPavement() throws {
        let r = Router(graph: graph)
        var route = r.summarise(r.route(via: [0, 1])!, end: .loop, target: 10)
        XCTAssertTrue(Router.acceptable(route))
        route.longestNoPavementRun = 450
        XCTAssertFalse(Router.acceptable(route))
        route.longestNoPavementRun = 300
        route.noPavementMetres = 1100
        XCTAssertFalse(Router.acceptable(route))
    }
}

final class WalkTests: XCTestCase {
    func testProgressAlongStraightRoute() throws {
        let g = try Fixture.load("grid")
        let r = Router(graph: g)
        let route = r.summarise(r.route(via: [Fixture.gridNode(0, 0), Fixture.gridNode(0, 10)])!, end: .loop, target: 10)
        var p = WalkProgress(route: route, paceKmh: 5)
        XCTAssertEqual(p.minutesLeft, route.minutes, accuracy: 1e-6)
        let mid = g.coordinate(Fixture.gridNode(0, 5))
        p.update(Coordinate(lat: mid.lat + 0.0001, lon: mid.lon))  // about 11 m off the line
        XCTAssertEqual(p.alongMetres, route.distanceMetres / 2, accuracy: 2)
        XCTAssertEqual(p.offRouteMetres, 11, accuracy: 1)
        XCTAssertEqual(p.remainingAscent, 10, accuracy: 0.5)
        XCTAssertEqual(p.fraction, 0.5, accuracy: 0.01)
    }

    func testProgressOnOutAndBackPrefersCurrentLeg() throws {
        let g = try Fixture.load("choice")
        // Lane there and back: the same place is passed twice.
        let lane = Graph(lat: g.lat, lon: g.lon, edges: [g.edges[0]])
        let r = Router(graph: lane)
        let route = r.summarise([Step(edge: 0, forward: true), Step(edge: 0, forward: false)], end: .loop, target: 10)
        var p = WalkProgress(route: route, paceKmh: 5)
        let a = lane.coordinate(0), b = lane.coordinate(1)
        func at(_ f: Double) -> Coordinate { Coordinate(lat: a.lat + f * (b.lat - a.lat), lon: a.lon + f * (b.lon - a.lon)) }
        p.update(at(0.3))
        XCTAssertEqual(p.alongMetres, 150, accuracy: 3)
        p.update(at(0.9))
        p.update(at(0.99))
        p.update(Coordinate(lat: b.lat, lon: b.lon))
        p.update(at(0.7))  // walking back
        XCTAssertEqual(p.alongMetres, 650, accuracy: 3)
    }
}

final class SunTests: XCTestCase {
    func date(_ s: String) -> Date {
        let f = ISO8601DateFormatter()
        return f.date(from: s)!
    }

    func testLondonSunset() {
        let london = Coordinate(lat: 51.5074, lon: -0.1278)
        // Published times: 21 Dec 2024 sunset 15:53 GMT; 21 Jun 2024 sunset 21:21 BST (20:21 UTC).
        let winter = Sun.sunset(on: date("2024-12-21T12:00:00Z"), at: london)!
        XCTAssertEqual(winter.timeIntervalSince(date("2024-12-21T15:53:00Z")), 0, accuracy: 180)
        let summer = Sun.sunset(on: date("2024-06-21T12:00:00Z"), at: london)!
        XCTAssertEqual(summer.timeIntervalSince(date("2024-06-21T20:21:00Z")), 0, accuracy: 180)
        let sunrise = Sun.sunrise(on: date("2024-06-21T12:00:00Z"), at: london)!
        XCTAssertEqual(sunrise.timeIntervalSince(date("2024-06-21T03:43:00Z")), 0, accuracy: 180)
    }

    func testPolarNight() {
        XCTAssertNil(Sun.sunset(on: date("2024-12-21T12:00:00Z"), at: Coordinate(lat: 80, lon: 0)))
    }
}
