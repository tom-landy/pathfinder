import Foundation

/// Sunrise and sunset from the NOAA solar position equations. Works offline; good to about a minute in the UK.
public enum Sun {
    /// Sunset on the UTC calendar day containing `date`, or nil in polar day or night.
    public static func sunset(on date: Date, at p: Coordinate) -> Date? { event(date, p, rising: false) }

    public static func sunrise(on date: Date, at p: Coordinate) -> Date? { event(date, p, rising: true) }

    static func event(_ date: Date, _ p: Coordinate, rising: Bool) -> Date? {
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = TimeZone(identifier: "UTC")!
        let midnight = cal.startOfDay(for: date)
        // Two passes: the second uses the time from the first for the solar position.
        var minutesUTC = 720.0
        for _ in 0..<2 {
            let jd = midnight.timeIntervalSince1970 / 86400 + 2_440_587.5 + minutesUTC / 1440
            let t = (jd - 2_451_545.0) / 36525
            let l0 = fmod(280.46646 + t * (36000.76983 + 0.0003032 * t), 360)
            let m = 357.52911 + t * (35999.05029 - 0.0001537 * t)
            let e = 0.016708634 - t * (0.000042037 + 0.0000001267 * t)
            let mr = m * .pi / 180
            let c = sin(mr) * (1.914602 - t * (0.004817 + 0.000014 * t)) + sin(2 * mr) * (0.019993 - 0.000101 * t)
                + sin(3 * mr) * 0.000289
            let trueLong = l0 + c
            let omega = 125.04 - 1934.136 * t
            let lambda = trueLong - 0.00569 - 0.00478 * sin(omega * .pi / 180)
            let eps0 = 23 + (26 + (21.448 - t * (46.815 + t * (0.00059 - t * 0.001813))) / 60) / 60
            let eps = (eps0 + 0.00256 * cos(omega * .pi / 180)) * .pi / 180
            let decl = asin(sin(eps) * sin(lambda * .pi / 180))
            let y = pow(tan(eps / 2), 2)
            let l0r = l0 * .pi / 180
            let eqTime = 4 * (180 / .pi) * (y * sin(2 * l0r) - 2 * e * sin(mr) + 4 * e * y * sin(mr) * cos(2 * l0r)
                - 0.5 * y * y * sin(4 * l0r) - 1.25 * e * e * sin(2 * mr))
            let latr = p.lat * .pi / 180
            let cosH = cos(90.833 * .pi / 180) / (cos(latr) * cos(decl)) - tan(latr) * tan(decl)
            guard cosH >= -1, cosH <= 1 else { return nil }
            let ha = acos(cosH) * 180 / .pi
            minutesUTC = 720 - 4 * (p.lon + (rising ? ha : -ha)) - eqTime
        }
        return midnight.addingTimeInterval(minutesUTC * 60)
    }
}
