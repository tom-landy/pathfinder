import Foundation

/// Matches road_class in the region pack.
public enum RoadClass: UInt8, Sendable, CaseIterable {
    case path = 0
    case quietRoad = 1      // quiet road with a pavement
    case busyRoad = 2       // busier road with a pavement
    case lane = 3           // short lane without a pavement
    case fastRoad = 4       // short stretch of fast road without a pavement

    public var hasNoPavement: Bool { self == .lane || self == .fastRoad }
    public var isOffRoad: Bool { self == .path }

    /// Edge cost is length times this (CLAUDE.md, Router).
    public var costFactor: Double {
        switch self {
        case .path: return 1.0
        case .quietRoad: return 1.5
        case .busyRoad: return 2.0
        case .lane: return 6.0
        case .fastRoad: return 10.0
        }
    }
}

public struct EdgeFlags: OptionSet, Sendable, Hashable {
    public let rawValue: UInt8
    public init(rawValue: UInt8) { self.rawValue = rawValue }

    public static let prow = EdgeFlags(rawValue: 1 << 0)
    public static let accessLand = EdgeFlags(rawValue: 1 << 1)
    public static let trail = EdgeFlags(rawValue: 1 << 2)
    public static let coast = EdgeFlags(rawValue: 1 << 3)
    public static let steps = EdgeFlags(rawValue: 1 << 4)
    /// Mostly inside a park, wood, nature reserve, common, heath, meadow or field.
    public static let green = EdgeFlags(rawValue: 1 << 5)
}

public extension Edge {
    /// A path through a park, wood, field or open access land: the walking people come for.
    var isGreenPath: Bool { roadClass == .path && !flags.isDisjoint(with: [.green, .accessLand]) }
}

public struct Edge: Sendable {
    public var from: Int32
    public var to: Int32
    public var length: Double
    public var ascent: Double     // going from -> to
    public var descent: Double    // going from -> to
    public var roadClass: RoadClass
    public var flags: EdgeFlags
    public var stiles: Int16
    public var gates: Int16

    public init(from: Int, to: Int, length: Double, ascent: Double = 0, descent: Double = 0,
                roadClass: RoadClass = .path, flags: EdgeFlags = [], stiles: Int = 0, gates: Int = 0) {
        self.from = Int32(from)
        self.to = Int32(to)
        self.length = length
        self.ascent = ascent
        self.descent = descent
        self.roadClass = roadClass
        self.flags = flags
        self.stiles = Int16(stiles)
        self.gates = Int16(gates)
    }
}

public enum POIKind: String, Sendable, CaseIterable, Codable {
    case cafe, pub, viewpoint, station, place, toilets, bench, carPark = "car_park", busStop = "bus_stop", stile, gate

    /// Unnamed cafés, pubs and stations are not offered as destinations.
    public var needsName: Bool { self == .cafe || self == .pub || self == .station }
}

public struct POI: Sendable, Hashable, Identifiable {
    public var id: Int
    public var kind: POIKind
    public var name: String?
    public var coordinate: Coordinate
    public var node: Int
    public var openingHours: String?
    /// Places only: castle, abbey, historic, museum, nature_reserve, country_park, garden, attraction, wood, estate.
    public var subtype: String?
    /// Places only, when run by the National Trust, English Heritage, Woodland Trust, a Wildlife Trust or the RSPB.
    public var operatorName: String?

    public init(id: Int, kind: POIKind, name: String?, coordinate: Coordinate, node: Int, openingHours: String? = nil,
                subtype: String? = nil, operatorName: String? = nil) {
        self.id = id
        self.kind = kind
        self.name = name
        self.coordinate = coordinate
        self.node = node
        self.openingHours = openingHours
        self.subtype = subtype
        self.operatorName = operatorName
    }

    public var displayName: String {
        if let name, !name.isEmpty { return name }
        switch kind {
        case .cafe: return "Café"
        case .pub: return "Pub"
        case .viewpoint: return "Viewpoint"
        case .station: return "Station"
        case .place: return "Place"
        case .toilets: return "Toilets"
        case .bench: return "Bench"
        case .carPark: return "Car park"
        case .busStop: return "Bus stop"
        case .stile: return "Stile"
        case .gate: return "Gate"
        }
    }
}

/// A named walking route (National Trail, regional path, local waymarked walk), for drawing on the map.
public struct NamedWalk: Sendable, Identifiable, Hashable {
    public enum Network: String, Sendable {
        case international = "iwn", national = "nwn", regional = "rwn", local = "lwn", other = ""
    }

    public var id: Int
    public var name: String
    public var network: Network
    public var operatorName: String?
    public var ref: String?
    public var lengthMetres: Double
    /// min lon, min lat, max lon, max lat
    public var bbox: (Double, Double, Double, Double)
    /// Continuous pieces of the route inside the region.
    public var pieces: [[Coordinate]]

    public init(id: Int, name: String, network: Network, operatorName: String? = nil, ref: String? = nil,
                lengthMetres: Double, pieces: [[Coordinate]]) {
        self.id = id
        self.name = name
        self.network = network
        self.operatorName = operatorName
        self.ref = ref
        self.lengthMetres = lengthMetres
        self.pieces = pieces
        let all = pieces.joined()
        bbox = (all.map(\.lon).min() ?? 0, all.map(\.lat).min() ?? 0, all.map(\.lon).max() ?? 0, all.map(\.lat).max() ?? 0)
    }

    public static func == (a: NamedWalk, b: NamedWalk) -> Bool { a.id == b.id }
    public func hash(into h: inout Hasher) { h.combine(id) }

    public func intersects(minLat: Double, minLon: Double, maxLat: Double, maxLon: Double) -> Bool {
        !(bbox.2 < minLon || bbox.0 > maxLon || bbox.3 < minLat || bbox.1 > maxLat)
    }

    /// Straight-line distance from p to the nearest point of the route's drawn vertices.
    public func distance(from p: Coordinate) -> Double {
        var best = Double.infinity
        for piece in pieces { for c in piece { best = min(best, Geo.distance(p, c)) } }
        return best
    }
}

/// The walking graph, held in memory. Immutable once built, so it can be shared across threads.
public final class Graph: Sendable {
    public let lat: [Double]
    public let lon: [Double]
    public let elevation: [Double]
    public let edges: [Edge]
    /// Encoded polyline per edge, from -> to, ends included. Empty means a straight line.
    let geometry: [String]
    public let pois: [POI]
    public let walks: [NamedWalk]
    public let meta: [String: String]

    // Adjacency in compressed rows: neighbours of node n are adjStart[n] ..< adjStart[n+1].
    let adjStart: [Int32]
    let adjNode: [Int32]
    let adjEdge: [Int32]

    // Connected components, with and without roads that have no pavement.
    let component: [Int32]
    let componentSize: [Int32]
    let componentStrict: [Int32]
    let componentSizeStrict: [Int32]

    let grid: SpatialGrid

    public var nodeCount: Int { lat.count }

    public init(lat: [Double], lon: [Double], elevation: [Double]? = nil, edges: [Edge], geometry: [String]? = nil,
                pois: [POI] = [], walks: [NamedWalk] = [], meta: [String: String] = [:]) {
        precondition(lat.count == lon.count)
        let n = lat.count
        self.lat = lat
        self.lon = lon
        self.elevation = elevation ?? Array(repeating: 0, count: n)
        self.edges = edges
        self.geometry = geometry ?? Array(repeating: "", count: edges.count)
        self.pois = pois
        self.walks = walks
        self.meta = meta

        var degree = [Int32](repeating: 0, count: n + 1)
        for e in edges {
            degree[Int(e.from)] += 1
            degree[Int(e.to)] += 1
        }
        var start = [Int32](repeating: 0, count: n + 1)
        for i in 0..<n { start[i + 1] = start[i] + degree[i] }
        var fill = start
        var nb = [Int32](repeating: 0, count: Int(start[n]))
        var ed = [Int32](repeating: 0, count: Int(start[n]))
        for (i, e) in edges.enumerated() {
            let a = Int(e.from), b = Int(e.to)
            nb[Int(fill[a])] = e.to; ed[Int(fill[a])] = Int32(i); fill[a] += 1
            nb[Int(fill[b])] = e.from; ed[Int(fill[b])] = Int32(i); fill[b] += 1
        }
        adjStart = start
        adjNode = nb
        adjEdge = ed

        (component, componentSize) = Graph.components(n: n, start: start, nb: nb, ed: ed, edges: edges, strict: false)
        (componentStrict, componentSizeStrict) = Graph.components(n: n, start: start, nb: nb, ed: ed, edges: edges, strict: true)
        grid = SpatialGrid(lat: lat, lon: lon)
    }

    private static func components(n: Int, start: [Int32], nb: [Int32], ed: [Int32], edges: [Edge],
                                   strict: Bool) -> ([Int32], [Int32]) {
        var comp = [Int32](repeating: -1, count: n)
        var sizes: [Int32] = []
        var stack: [Int32] = []
        for s in 0..<n where comp[s] < 0 {
            let c = Int32(sizes.count)
            var size: Int32 = 0
            comp[s] = c
            stack.append(Int32(s))
            while let u = stack.popLast() {
                size += 1
                for k in Int(start[Int(u)])..<Int(start[Int(u) + 1]) {
                    if strict && edges[Int(ed[k])].roadClass.hasNoPavement { continue }
                    let v = Int(nb[k])
                    if comp[v] < 0 {
                        comp[v] = c
                        stack.append(Int32(v))
                    }
                }
            }
            sizes.append(size)
        }
        return (comp, sizes)
    }

    public func coordinate(_ node: Int) -> Coordinate { Coordinate(lat: lat[node], lon: lon[node]) }

    func componentOf(_ node: Int, strict: Bool) -> Int32 { strict ? componentStrict[node] : component[node] }

    func componentSizeOf(_ node: Int, strict: Bool) -> Int {
        Int(strict ? componentSizeStrict[Int(componentStrict[node])] : componentSize[Int(component[node])])
    }

    /// True if any edge at the node is a path (not a road).
    public func touchesPath(_ node: Int) -> Bool {
        for k in Int(adjStart[node])..<Int(adjStart[node + 1]) where edges[Int(adjEdge[k])].roadClass == .path {
            return true
        }
        return false
    }

    /// True if any edge at the node is a path through green space.
    public func touchesGreen(_ node: Int) -> Bool {
        for k in Int(adjStart[node])..<Int(adjStart[node + 1]) where edges[Int(adjEdge[k])].isGreenPath {
            return true
        }
        return false
    }

    /// Points along an edge in the direction of travel.
    public func edgeCoordinates(_ edge: Int, forward: Bool) -> [Coordinate] {
        let e = edges[edge]
        var pts = geometry[edge].isEmpty ? [] : Geo.decodePolyline(geometry[edge])
        if pts.count < 2 {
            pts = [coordinate(Int(e.from)), coordinate(Int(e.to))]
        }
        return forward ? pts : pts.reversed()
    }

    /// Edges with at least one end inside the box, for drawing the path network. Only paths and rights of way
    /// (roads are on the base map already). Returns nil when there are more than `limit`, so the caller can ask
    /// the user to zoom in rather than draw a random subset.
    public func pathEdges(minLat: Double, minLon: Double, maxLat: Double, maxLon: Double, limit: Int) -> [Int]? {
        var out = Set<Int>()
        for i in SpatialGrid.index(minLat)...SpatialGrid.index(maxLat) {
            for j in SpatialGrid.index(minLon)...SpatialGrid.index(maxLon) {
                guard let ids = grid.cells[SpatialGrid.key(i, j)] else { continue }
                for id in ids {
                    let n = Int(id)
                    guard lat[n] >= minLat, lat[n] <= maxLat, lon[n] >= minLon, lon[n] <= maxLon else { continue }
                    for k in Int(adjStart[n])..<Int(adjStart[n + 1]) {
                        let e = Int(adjEdge[k])
                        if edges[e].roadClass == .path || edges[e].flags.contains(.prow) {
                            out.insert(e)
                            if out.count > limit { return nil }
                        }
                    }
                }
            }
        }
        return out.sorted()
    }

    /// Nearest node to a point, optionally limited to nodes that pass `accept`. Searches up to about 3 km.
    public func nearestNode(to p: Coordinate, accept: ((Int) -> Bool)? = nil) -> (node: Int, distance: Double)? {
        grid.nearest(p, lat: lat, lon: lon, accept: accept)
    }
}

/// Fixed grid of node ids for snapping points to the graph.
struct SpatialGrid: Sendable {
    static let cell = 0.004  // degrees, about 450 m north-south and 280 m east-west in Sussex
    let cells: [Int64: [Int32]]
    let cellMinMetres: Double

    init(lat: [Double], lon: [Double]) {
        var cells: [Int64: [Int32]] = [:]
        for i in 0..<lat.count {
            cells[SpatialGrid.key(SpatialGrid.index(lat[i]), SpatialGrid.index(lon[i])), default: []].append(Int32(i))
        }
        self.cells = cells
        let midLat = lat.isEmpty ? 0 : (lat.min()! + lat.max()!) / 2
        cellMinMetres = SpatialGrid.cell * 111_320 * min(1, cos(midLat * .pi / 180))
    }

    // floor, not truncation: truncation merges the cells either side of longitude 0 (Lewes).
    @inline(__always) static func index(_ v: Double) -> Int { Int((v / cell).rounded(.down)) }
    @inline(__always) static func key(_ i: Int, _ j: Int) -> Int64 { (Int64(i) << 32) ^ Int64(UInt32(bitPattern: Int32(truncatingIfNeeded: j))) }

    func nearest(_ p: Coordinate, lat: [Double], lon: [Double], accept: ((Int) -> Bool)?) -> (node: Int, distance: Double)? {
        let ci = SpatialGrid.index(p.lat), cj = SpatialGrid.index(p.lon)
        var best = -1
        var bestD = Double.infinity
        for r in 0...10 {
            for di in -r...r {
                for dj in -r...r where max(abs(di), abs(dj)) == r {
                    guard let ids = cells[SpatialGrid.key(ci + di, cj + dj)] else { continue }
                    for id in ids {
                        let i = Int(id)
                        if let accept, !accept(i) { continue }
                        let d = Geo.distance(p.lat, p.lon, lat[i], lon[i])
                        if d < bestD {
                            bestD = d
                            best = i
                        }
                    }
                }
            }
            // Anything in ring r+1 or beyond is at least r cell widths away.
            if best >= 0 && bestD <= Double(r) * cellMinMetres { break }
        }
        return best >= 0 ? (best, bestD) : nil
    }
}
