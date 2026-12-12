import Foundation

/// Where the walker is along a route, for the walk screen.
public struct WalkProgress: Sendable {
    public let route: Route
    public private(set) var alongMetres: Double = 0
    public private(set) var offRouteMetres: Double = 0
    let paceKmh: Double

    public init(route: Route, paceKmh: Double) {
        self.route = route
        self.paceKmh = paceKmh
    }

    public var totalMetres: Double { route.cumulativeMetres.last ?? 0 }
    public var remainingMetres: Double { max(0, totalMetres - alongMetres) }
    public var fraction: Double { totalMetres > 0 ? min(1, alongMetres / totalMetres) : 0 }

    public var remainingAscent: Double {
        let total = route.cumulativeAscent.last ?? 0
        return max(0, total - ascent(at: alongMetres))
    }

    public var minutesLeft: Double {
        Router.minutes(metres: remainingMetres, ascent: remainingAscent, paceKmh: paceKmh)
    }

    /// Move to the closest point on the route. Loops and out-and-back stretches pass the same place twice, so among
    /// near-equal candidates take the one closest to where the walker was last time.
    public mutating func update(_ p: Coordinate) {
        let c = route.coordinates
        guard c.count >= 2 else { return }
        var cands: [(d: Double, along: Double)] = []
        var best = Double.infinity
        // Flat projection around p is fine at walking scale.
        let kx = 111_320 * cos(p.lat * .pi / 180), ky = 110_540.0
        for i in 0..<(c.count - 1) {
            let ax = (c[i].lon - p.lon) * kx, ay = (c[i].lat - p.lat) * ky
            let bx = (c[i + 1].lon - p.lon) * kx, by = (c[i + 1].lat - p.lat) * ky
            let dx = bx - ax, dy = by - ay
            let len2 = dx * dx + dy * dy
            let t = len2 > 0 ? max(0, min(1, -(ax * dx + ay * dy) / len2)) : 0
            let qx = ax + t * dx, qy = ay + t * dy
            let d = (qx * qx + qy * qy).squareRoot()
            let along = route.cumulativeMetres[i] + t * (route.cumulativeMetres[i + 1] - route.cumulativeMetres[i])
            cands.append((d, along))
            best = min(best, d)
        }
        let near = cands.filter { $0.d <= best + 15 }
        let last = alongMetres
        let pick = near.min { abs($0.along - last) < abs($1.along - last) }!
        alongMetres = pick.along
        offRouteMetres = pick.d
    }

    func ascent(at along: Double) -> Double {
        let m = route.cumulativeMetres, a = route.cumulativeAscent
        guard let hi = m.firstIndex(where: { $0 >= along }) else { return a.last ?? 0 }
        if hi == 0 { return a[0] }
        let lo = hi - 1
        let span = m[hi] - m[lo]
        let f = span > 0 ? (along - m[lo]) / span : 1
        return a[lo] + f * (a[hi] - a[lo])
    }
}
