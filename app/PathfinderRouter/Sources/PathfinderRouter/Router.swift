import Foundation

public struct RouterOptions: Sendable, Hashable {
    /// Flat walking pace. Naismith adds a minute per 10 m of climb on top.
    public var paceKmh: Double
    /// Skip roads without a pavement (road_class 3 and 4) altogether.
    public var pavementsOnly: Bool
    /// Penalise steps.
    public var easyWalk: Bool

    public init(paceKmh: Double = 5, pavementsOnly: Bool = false, easyWalk: Bool = false) {
        self.paceKmh = paceKmh
        self.pavementsOnly = pavementsOnly
        self.easyWalk = easyWalk
    }
}

public enum WalkTarget: Sendable, Hashable {
    case loop
    case kind(POIKind)            // café, pub, viewpoint, station, place
    case point(Coordinate)        // a place picked on the map
    case poi(POI)                 // one particular place, picked on the map
}

public enum RouteEnd: Sendable, Hashable {
    case loop
    case poi(POI)
    case point(Coordinate)
}

public struct Route: Sendable, Identifiable, Hashable {
    public var id: Int  // rank, 1 is best
    public var end: RouteEnd
    public var steps: [Step]
    public var coordinates: [Coordinate]
    /// Distance along the route at each coordinate, and climb so far, for progress on the walk screen.
    public var cumulativeMetres: [Double]
    public var cumulativeAscent: [Double]
    public var distanceMetres: Double
    public var ascentMetres: Double
    public var descentMetres: Double
    public var minutes: Double
    public var offRoadShare: Double
    public var rightOfWayShare: Double
    public var coastShare: Double
    public var trailShare: Double
    public var accessLandShare: Double
    /// Share on paths through parks, woods, fields and open access land.
    public var greenShare: Double
    public var noPavementMetres: Double
    public var longestNoPavementRun: Double
    public var stiles: Int
    public var gates: Int
    public var overlapShare: Double
    /// True when the nearest match was further than the time asked for and is offered anyway.
    public var longerThanTarget: Bool
    var score: Double
    var edgeSet: Set<Int>

    public static func == (a: Route, b: Route) -> Bool { a.id == b.id && a.steps == b.steps }
    public func hash(into h: inout Hasher) { h.combine(id); h.combine(steps.count) }
}

public struct PlanResult: Sendable {
    public var routes: [Route]
    public var start: Coordinate        // the graph node the walks start from
    public var startSnapMetres: Double
    public var note: String?
}

public enum PlanError: Error, Equatable, Sendable {
    case outsideNetwork(distanceMetres: Double)
    case noDestinations
    case noRoute
}

/// Builds loop and destination walks on a Graph. Safe to use from one thread at a time; make one per plan.
public final class Router {
    public let graph: Graph
    public let options: RouterOptions

    // CLAUDE.md, Router.
    public static let maxNoPavementMetres = 1000.0
    public static let maxNoPavementRun = 400.0
    static let reuse = 8.0
    static let stepsPenalty = 4.0           // easy walk
    static let minStartComponent = 500      // nodes; stops a start snapping onto an isolated scrap
    static let maxStartSnap = 2000.0
    static let detour = 1.35                // walked distance over straight-line distance, roughly
    static let loopBearings = 16
    static let offRoadWeight = 1.0
    static let greenWeight = 1.0
    static let nonGreenPathFactor = 1.2
    static let pullBack = [1.0, 0.85, 0.7, 0.55]
    static let greenSnapMax = 120.0           // metres from the ideal point for a green waypoint
    static let pathSnapSlack = 250.0         // metres further a waypoint may move to land on a path

    let cost: [Double]
    let scratch: SearchScratch
    var used: [UInt8]

    public init(graph: Graph, options: RouterOptions = RouterOptions()) {
        self.graph = graph
        self.options = options
        cost = graph.edges.map { e in
            if options.pavementsOnly && e.roadClass.hasNoPavement { return .infinity }
            var c = e.length * e.roadClass.costFactor
            // Paths outside green space (alleys, estate footways, paths beside roads) cost a little more than
            // paths through parks, woods and fields, still less than a road with a pavement.
            if e.roadClass == .path && !e.isGreenPath { c *= Router.nonGreenPathFactor }
            if options.easyWalk && e.flags.contains(.steps) { c *= Router.stepsPenalty }
            return max(c, 0.01)
        }
        scratch = SearchScratch(nodeCount: graph.nodeCount)
        used = Array(repeating: 0, count: graph.edges.count)
    }

    // MARK: Time

    /// Naismith: pace on the flat plus a minute per 10 m of ascent.
    public static func minutes(metres: Double, ascent: Double, paceKmh: Double) -> Double {
        metres / 1000 / paceKmh * 60 + ascent / 10
    }

    func targetMetres(_ minutes: Double) -> Double { minutes / 60 * options.paceKmh * 1000 }

    // MARK: Plan

    public func plan(from start: Coordinate, minutes target: Double, to walkTarget: WalkTarget) throws -> PlanResult {
        let strict = options.pavementsOnly
        guard let snap = graph.nearestNode(to: start, accept: { [graph] n in
            graph.componentSizeOf(n, strict: strict) >= Router.minStartComponent
        }), snap.distance <= Router.maxStartSnap else {
            let d = graph.nearestNode(to: start)?.distance ?? .infinity
            throw PlanError.outsideNetwork(distanceMetres: d)
        }
        var note: String?
        var routes: [Route]
        switch walkTarget {
        case .loop:
            routes = loops(start: snap.node, target: target)
        case .kind(let kind):
            (routes, note) = try destinations(start: snap.node, target: target, kind: kind)
        case .point(let p):
            (routes, note) = try toPoint(start: snap.node, target: target, point: p)
        case .poi(let p):
            guard graph.componentOf(p.node, strict: strict) == graph.componentOf(snap.node, strict: strict) else {
                throw PlanError.noRoute
            }
            (routes, note) = toNode(start: snap.node, target: target, node: p.node, end: .poi(p))
        }
        guard !routes.isEmpty else { throw PlanError.noRoute }
        for i in routes.indices { routes[i].id = i + 1 }
        return PlanResult(routes: routes, start: graph.coordinate(snap.node), startSnapMetres: snap.distance, note: note)
    }

    // MARK: Routing

    func route(via nodes: [Int]) -> [Step]? {
        var steps: [Step] = []
        defer { for s in steps { used[s.edge] = 0 } }
        for (a, b) in zip(nodes, nodes.dropFirst()) {
            guard let leg = graph.astar(from: a, to: b, cost: cost, used: used, reuse: Router.reuse, scratch: scratch) else {
                return nil
            }
            for s in leg { used[s.edge] = 1 }
            steps += leg
        }
        return steps
    }

    func summarise(_ steps: [Step], end: RouteEnd, target: Double, longer: Bool = false) -> Route {
        var length = 0.0, asc = 0.0, desc = 0.0, off = 0.0, prow = 0.0, coast = 0.0, trail = 0.0, access = 0.0
        var green = 0.0
        var noPave = 0.0, run = 0.0, longestRun = 0.0
        var stiles = 0, gates = 0
        var seen: [Int: Int] = [:]
        var coords: [Coordinate] = []
        var cumM: [Double] = []
        var cumA: [Double] = []
        for s in steps {
            let e = graph.edges[s.edge]
            seen[s.edge, default: 0] += 1
            let up = s.forward ? e.ascent : e.descent
            let pts = graph.edgeCoordinates(s.edge, forward: s.forward)
            // Spread the edge's length and climb over its points in proportion to the drawn geometry.
            var segs: [Double] = []
            var drawn = 0.0
            for (p, q) in zip(pts, pts.dropFirst()) {
                let d = Geo.distance(p, q)
                segs.append(d)
                drawn += d
            }
            if coords.isEmpty {
                coords.append(pts[0])
                cumM.append(0)
                cumA.append(0)
            }
            let baseM = length, baseA = asc
            var acc = 0.0
            for (k, q) in pts.dropFirst().enumerated() {
                acc += segs[k]
                let f = drawn > 0 ? acc / drawn : Double(k + 1) / Double(segs.count)
                coords.append(q)
                cumM.append(baseM + f * e.length)
                cumA.append(baseA + f * up)
            }
            length += e.length
            asc += up
            desc += s.forward ? e.descent : e.ascent
            if e.roadClass.isOffRoad { off += e.length }
            if e.flags.contains(.prow) { prow += e.length }
            if e.flags.contains(.coast) { coast += e.length }
            if e.flags.contains(.trail) { trail += e.length }
            if e.flags.contains(.accessLand) { access += e.length }
            if e.isGreenPath { green += e.length }
            if e.roadClass.hasNoPavement {
                noPave += e.length
                run += e.length
                longestRun = max(longestRun, run)
            } else {
                run = 0
            }
            stiles += Int(e.stiles)
            gates += Int(e.gates)
        }
        let overlap = seen.reduce(0.0) { $0 + ($1.value > 1 ? graph.edges[$1.key].length * Double($1.value - 1) : 0) }
        let L = max(length, 1)
        let mins = Router.minutes(metres: length, ascent: asc, paceKmh: options.paceKmh)
        var r = Route(id: 0, end: end, steps: steps, coordinates: coords, cumulativeMetres: cumM, cumulativeAscent: cumA,
                      distanceMetres: length, ascentMetres: asc, descentMetres: desc, minutes: mins,
                      offRoadShare: off / L, rightOfWayShare: prow / L, coastShare: coast / L, trailShare: trail / L,
                      accessLandShare: access / L, greenShare: green / L, noPavementMetres: noPave, longestNoPavementRun: longestRun,
                      stiles: stiles, gates: gates, overlapShare: overlap / L, longerThanTarget: longer,
                      score: 0, edgeSet: Set(seen.keys))
        r.score = Router.score(r, target: target)
        return r
    }

    /// Lower is better: time error, then overlap, then credit for off-road path, then road without a pavement.
    static func score(_ r: Route, target: Double) -> Double {
        let err = abs(r.minutes - target) / target
        return 3 * err + 2 * r.overlapShare - Router.offRoadWeight * r.offRoadShare - Router.greenWeight * r.greenShare
            + r.noPavementMetres / 5000
    }

    static func acceptable(_ r: Route) -> Bool {
        r.noPavementMetres <= maxNoPavementMetres && r.longestNoPavementRun <= maxNoPavementRun
    }

    /// Best k that pass the caps, are within 25% of the target time, and are not near-copies of each other.
    /// If none is that close, the best that pass the caps.
    static func pick(_ cands: [Route], target: Double, k: Int = 3) -> [Route] {
        let close = pick(cands.filter { abs($0.minutes - target) / target <= maxTimeError }, k: k)
        return close.isEmpty ? pick(cands, k: k) : close
    }

    static let maxTimeError = 0.25

    static func pick(_ cands: [Route], k: Int) -> [Route] {
        var out: [Route] = []
        for r in cands.sorted(by: { $0.score < $1.score }) where acceptable(r) {
            let distinct = out.allSatisfy { o in
                let inter = r.edgeSet.intersection(o.edgeSet).count
                let uni = max(1, r.edgeSet.union(o.edgeSet).count)
                return Double(inter) / Double(uni) < 0.5
            }
            if distinct { out.append(r) }
            if out.count == k { break }
        }
        return out
    }

    func snap(_ p: Coordinate, near start: Int) -> Int? {
        let strict = options.pavementsOnly
        let comp = graph.componentOf(start, strict: strict)
        return graph.nearestNode(to: p, accept: { [graph] n in graph.componentOf(n, strict: strict) == comp })?.node
    }

    /// Snap a waypoint, preferring a node on a green path, then any path, over a street node, if one is not much
    /// further away.
    /// Waypoints decide where a walk goes: one snapped onto a street pulls the walk out of the park or wood.
    func snapWaypoint(_ p: Coordinate, near start: Int) -> Int? {
        let strict = options.pavementsOnly
        let comp = graph.componentOf(start, strict: strict)
        guard let any = graph.nearestNode(to: p, accept: { [graph] n in graph.componentOf(n, strict: strict) == comp })
        else { return nil }
        if graph.touchesGreen(any.node) { return any.node }
        if let green = graph.nearestNode(to: p, accept: { [graph] n in
            graph.componentOf(n, strict: strict) == comp && graph.touchesGreen(n)
        }), green.distance <= any.distance + Router.pathSnapSlack {
            return green.node
        }
        if graph.touchesPath(any.node) { return any.node }
        if let path = graph.nearestNode(to: p, accept: { [graph] n in
            graph.componentOf(n, strict: strict) == comp && graph.touchesPath(n)
        }), path.distance <= any.distance + Router.pathSnapSlack {
            return path.node
        }
        return any.node
    }

    /// A loop waypoint along a bearing. If the point lands outside green space, try pulling it back towards the
    /// start before giving up on green: in a long, narrow park most bearings at full distance end up in the streets
    /// either side, but a slightly smaller loop fits inside.
    func loopWaypoint(from origin: Coordinate, bearing: Double, metres: Double, start: Int) -> Int? {
        let strict = options.pavementsOnly
        let comp = graph.componentOf(start, strict: strict)
        for f in Router.pullBack {
            let p = Geo.offset(origin, bearing: bearing, metres: metres * f)
            if let g = graph.nearestNode(to: p, accept: { [graph] n in
                graph.componentOf(n, strict: strict) == comp && graph.touchesGreen(n)
            }), g.distance <= Router.greenSnapMax {
                return g.node
            }
        }
        return snapWaypoint(Geo.offset(origin, bearing: bearing, metres: metres), near: start)
    }

    // MARK: Loops

    func loops(start: Int, target: Double) -> [Route] {
        let D = targetMetres(target)
        let origin = graph.coordinate(start)
        var cands: [Route] = []

        // Two shapes: a triangle (two waypoints 60 degrees apart) and a broader loop (three waypoints at 0, 45
        // and 90 degrees). Their perimeters are about 3 and 3.4 times the waypoint distance.
        let shapes: [(offsets: [Double], perimeter: Double)] = [([0, 60], 3.0), ([0, 45, 90], 3.4)]

        func attempt(_ bearing: Double, _ shape: [Double], _ side: Double) -> Route? {
            var w: [Int] = []
            for b in shape {
                guard let n = loopWaypoint(from: origin, bearing: bearing + b, metres: side, start: start) else {
                    return nil
                }
                if n != start && w.last != n { w.append(n) }
            }
            guard !w.isEmpty, let steps = route(via: [start] + w + [start]), !steps.isEmpty else { return nil }
            let r = summarise(steps, end: .loop, target: target)
            cands.append(r)
            return r
        }

        for shape in shapes {
            for i in 0..<Router.loopBearings {
                let bearing = Double(i) * 360 / Double(Router.loopBearings)
                let side = D / shape.perimeter / Router.detour
                if let r = attempt(bearing, shape.offsets, side), abs(r.minutes - target) / target > 0.1 {
                    // Once more, rescaled by how far the first try missed.
                    _ = attempt(bearing, shape.offsets, side * target / max(r.minutes, 1))
                }
            }
        }
        return Router.pick(cands, target: target)
    }

    // MARK: Destinations

    func destinations(start: Int, target: Double, kind: POIKind) throws -> ([Route], String?) {
        let D = targetMetres(target)
        let strict = options.pavementsOnly
        let comp = graph.componentOf(start, strict: strict)
        let origin = graph.coordinate(start)
        let matches = graph.pois.filter { p in
            p.kind == kind && (!kind.needsName || !(p.name ?? "").isEmpty) && graph.componentOf(p.node, strict: strict) == comp
        }
        guard !matches.isEmpty else { throw PlanError.noDestinations }
        let withDist = matches.map { ($0, Geo.distance(origin, $0.coordinate)) }
        let reach = D / Router.detour
        // Prefer places about 60% of the reach away, so there's room for a detour that isn't a doubling back.
        // Close ones are kept: a detour can still stretch them to the target.
        let inRange = withDist.filter { $0.1 < reach }
            .sorted { abs($0.1 - 0.6 * reach) < abs($1.1 - 0.6 * reach) }
        var cands: [Route] = []
        for (poi, L) in inRange.prefix(12) {
            cands += towards(start: start, node: poi.node, end: .poi(poi), straight: L, target: target)
        }
        var picked = Router.pick(cands, target: target)
        if !picked.isEmpty { return (picked, nil) }

        // Nothing within reach (or all too close): offer the nearest ones anyway, with their real time.
        cands = []
        for (poi, _) in withDist.sorted(by: { $0.1 < $1.1 }).prefix(3) {
            if let steps = route(via: [start, poi.node]) {
                let r = summarise(steps, end: .poi(poi), target: target)
                var r2 = r
                r2.longerThanTarget = r.minutes > target * 1.1
                cands.append(r2)
            }
        }
        // Don't pad the list with ones much further than the nearest.
        let nearest = cands.map(\.minutes).min() ?? 0
        picked = Router.pick(cands.filter { $0.minutes <= nearest * 1.5 }, k: 3)
        let note = picked.first.map { r in
            r.longerThanTarget ? "The nearest is \(Int(r.minutes.rounded())) minutes away, longer than you asked for."
                               : "Nothing at the right distance, so these are the nearest."
        }
        return (picked, note)
    }

    func toPoint(start: Int, target: Double, point: Coordinate) throws -> ([Route], String?) {
        guard let node = snap(point, near: start) else { throw PlanError.noRoute }
        return toNode(start: start, target: target, node: node, end: .point(point))
    }

    func toNode(start: Int, target: Double, node: Int, end: RouteEnd) -> ([Route], String?) {
        let L = Geo.distance(graph.coordinate(start), graph.coordinate(node))
        var cands = towards(start: start, node: node, end: end, straight: L, target: target)
        for i in cands.indices { cands[i].longerThanTarget = cands[i].minutes > target * 1.1 }
        let picked = Router.pick(cands, target: target)
        let note = picked.first.flatMap { r in
            r.longerThanTarget ? "That place is \(Int(r.minutes.rounded())) minutes away, longer than you asked for." : nil
        }
        return (picked, note)
    }

    /// The direct route to a node and, if that's short of the target, detours out to either side, rescaled once
    /// by the first result's real time because hills add Naismith minutes a distance target can't see.
    func towards(start: Int, node: Int, end: RouteEnd, straight L: Double, target: Double) -> [Route] {
        guard let direct = route(via: [start, node]), !direct.isEmpty else { return [] }
        let d = summarise(direct, end: end, target: target)
        var out = [d]
        guard d.minutes < 0.85 * target else { return out }
        let a = graph.coordinate(start), b = graph.coordinate(node)
        let mid = Coordinate(lat: (a.lat + b.lat) / 2, lon: (a.lon + b.lon) / 2)
        let brg = Geo.bearing(a, b)
        let k = Router.detour
        for side in [90.0, -90.0] {
            var want = targetMetres(target)
            for _ in 0..<2 {
                let h2 = pow(want / (2 * k), 2) - pow(L / 2, 2)
                if h2 <= 0 { break }
                guard let w = snapWaypoint(Geo.offset(mid, bearing: brg + side, metres: sqrt(h2)), near: start),
                      let steps = route(via: [start, w, node]), !steps.isEmpty else { break }
                let r = summarise(steps, end: end, target: target)
                out.append(r)
                if abs(r.minutes - target) / target <= 0.1 { break }
                want *= target / max(r.minutes, 1)
            }
        }
        return out
    }
}
