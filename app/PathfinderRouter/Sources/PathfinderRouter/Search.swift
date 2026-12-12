import Foundation

/// One edge of a route, in the direction walked.
public struct Step: Hashable, Sendable {
    public var edge: Int
    public var forward: Bool  // true: walked from edge.from to edge.to

    public init(edge: Int, forward: Bool) {
        self.edge = edge
        self.forward = forward
    }
}

/// Working memory for A*, reused between searches so a plan doesn't allocate per leg.
final class SearchScratch {
    var g: [Double]
    var prevEdge: [Int32]
    var stamp: [UInt32]
    var closed: [UInt32]
    var generation: UInt32 = 0
    var heap = MinHeap()

    init(nodeCount: Int) {
        g = Array(repeating: .infinity, count: nodeCount)
        prevEdge = Array(repeating: -1, count: nodeCount)
        stamp = Array(repeating: 0, count: nodeCount)
        closed = Array(repeating: 0, count: nodeCount)
    }

    func next() {
        generation &+= 1
        if generation == 0 {  // wrapped: clear so stale stamps can't match
            for i in stamp.indices { stamp[i] = 0; closed[i] = 0 }
            generation = 1
        }
        heap.removeAll()
    }
}

struct MinHeap {
    private var keys: [Double] = []
    private var vals: [Int32] = []

    var isEmpty: Bool { keys.isEmpty }

    mutating func removeAll() {
        keys.removeAll(keepingCapacity: true)
        vals.removeAll(keepingCapacity: true)
    }

    mutating func push(_ key: Double, _ val: Int32) {
        keys.append(key)
        vals.append(val)
        var i = keys.count - 1
        while i > 0 {
            let p = (i - 1) / 2
            if keys[p] <= keys[i] { break }
            keys.swapAt(p, i)
            vals.swapAt(p, i)
            i = p
        }
    }

    mutating func pop() -> Int32? {
        guard let top = vals.first else { return nil }
        let lastK = keys.removeLast(), lastV = vals.removeLast()
        if !keys.isEmpty {
            keys[0] = lastK
            vals[0] = lastV
            var i = 0
            let n = keys.count
            while true {
                let l = 2 * i + 1, r = l + 1
                var m = i
                if l < n && keys[l] < keys[m] { m = l }
                if r < n && keys[r] < keys[m] { m = r }
                if m == i { break }
                keys.swapAt(m, i)
                vals.swapAt(m, i)
                i = m
            }
        }
        return top
    }
}

extension Graph {
    /// A* from s to t. `cost` is the per-edge cost (infinite to skip an edge), `reuse` multiplies the cost of
    /// edges already in the walk. The haversine heuristic is admissible because no cost factor is below 1.
    func astar(from s: Int, to t: Int, cost: [Double], used: [UInt8], reuse: Double,
               scratch: SearchScratch) -> [Step]? {
        if s == t { return [] }
        scratch.next()
        let gen = scratch.generation
        let tl = lat[t], tn = lon[t]
        scratch.g[s] = 0
        scratch.stamp[s] = gen
        scratch.prevEdge[s] = -1
        scratch.heap.push(Geo.distance(lat[s], lon[s], tl, tn), Int32(s))
        var found = false
        while let ui = scratch.heap.pop() {
            let u = Int(ui)
            if u == t { found = true; break }
            if scratch.closed[u] == gen { continue }
            scratch.closed[u] = gen
            let gu = scratch.g[u]
            for k in Int(adjStart[u])..<Int(adjStart[u + 1]) {
                let eid = Int(adjEdge[k])
                var c = cost[eid]
                if c == .infinity { continue }
                if used[eid] != 0 { c *= reuse }
                let v = Int(adjNode[k])
                let ng = gu + c
                if scratch.stamp[v] != gen || ng < scratch.g[v] {
                    scratch.stamp[v] = gen
                    scratch.g[v] = ng
                    scratch.prevEdge[v] = Int32(eid)
                    scratch.heap.push(ng + Geo.distance(lat[v], lon[v], tl, tn), Int32(v))
                }
            }
        }
        guard found else { return nil }
        var steps: [Step] = []
        var u = t
        while u != s {
            let eid = Int(scratch.prevEdge[u])
            let e = edges[eid]
            let fromNode = Int(e.from) == u ? Int(e.to) : Int(e.from)
            steps.append(Step(edge: eid, forward: Int(e.from) == fromNode))
            u = fromNode
        }
        return steps.reversed()
    }
}
