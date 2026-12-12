import Foundation

/// A WGS84 position. Kept separate from CoreLocation so the router builds anywhere.
public struct Coordinate: Hashable, Sendable, Codable {
    public var lat: Double
    public var lon: Double

    public init(lat: Double, lon: Double) {
        self.lat = lat
        self.lon = lon
    }
}

public enum Geo {
    public static let earthRadius = 6_371_000.0

    @inline(__always)
    static func rad(_ d: Double) -> Double { d * .pi / 180 }

    @inline(__always)
    static func deg(_ r: Double) -> Double { r * 180 / .pi }

    /// Great circle distance in metres.
    @inline(__always)
    public static func distance(_ lat1: Double, _ lon1: Double, _ lat2: Double, _ lon2: Double) -> Double {
        let p1 = rad(lat1), p2 = rad(lat2)
        let dp = p2 - p1, dl = rad(lon2 - lon1)
        let s1 = sin(dp / 2), s2 = sin(dl / 2)
        let a = s1 * s1 + cos(p1) * cos(p2) * s2 * s2
        return 2 * earthRadius * asin(min(1, sqrt(a)))
    }

    public static func distance(_ a: Coordinate, _ b: Coordinate) -> Double {
        distance(a.lat, a.lon, b.lat, b.lon)
    }

    /// The point `metres` away from `from` along `bearing` (degrees clockwise from north).
    public static func offset(_ from: Coordinate, bearing: Double, metres: Double) -> Coordinate {
        let b = rad(bearing), d = metres / earthRadius
        let p1 = rad(from.lat), l1 = rad(from.lon)
        let p2 = asin(sin(p1) * cos(d) + cos(p1) * sin(d) * cos(b))
        let l2 = l1 + atan2(sin(b) * sin(d) * cos(p1), cos(d) - sin(p1) * sin(p2))
        return Coordinate(lat: deg(p2), lon: deg(l2))
    }

    /// Initial bearing from a to b, degrees clockwise from north.
    public static func bearing(_ a: Coordinate, _ b: Coordinate) -> Double {
        let p1 = rad(a.lat), p2 = rad(b.lat), dl = rad(b.lon - a.lon)
        let y = sin(dl) * cos(p2)
        let x = cos(p1) * sin(p2) - sin(p1) * cos(p2) * cos(dl)
        return deg(atan2(y, x))
    }

    /// Decode a Google encoded polyline (the pack stores precision 5).
    public static func decodePolyline(_ s: String, precision: Int = 5) -> [Coordinate] {
        let bytes = Array(s.utf8)
        let f = pow(10.0, Double(precision))
        var out: [Coordinate] = []
        out.reserveCapacity(bytes.count / 4)
        var i = 0, lat = 0, lon = 0
        func next() -> Int? {
            var shift = 0, result = 0
            while true {
                guard i < bytes.count else { return nil }
                let b = Int(bytes[i]) - 63
                i += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20 { break }
            }
            return (result & 1) != 0 ? ~(result >> 1) : result >> 1
        }
        while i < bytes.count {
            guard let dlat = next(), let dlon = next() else { break }
            lat += dlat
            lon += dlon
            out.append(Coordinate(lat: Double(lat) / f, lon: Double(lon) / f))
        }
        return out
    }
}
