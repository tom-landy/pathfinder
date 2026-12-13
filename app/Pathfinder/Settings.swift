import Foundation
import PathfinderRouter

/// UserDefaults keys. Settings stay on the device.
enum SettingsKey {
    static let pace = "paceKmh"
    static let easyWalk = "easyWalk"
    static let pavementsOnly = "pavementsOnly"
    static let units = "units"
    static let acceptedDisclaimer = "acceptedDisclaimer"
    static let showWalks = "showWalks"
    static let showPlaces = "showPlaces"
    static let showPaths = "showPaths"
}

enum Units: String, CaseIterable, Identifiable {
    case metric, imperial
    var id: String { rawValue }
    var label: String { self == .metric ? "Kilometres" : "Miles" }
}

extension RouterOptions {
    static func fromDefaults(_ d: UserDefaults = .standard) -> RouterOptions {
        let pace = d.double(forKey: SettingsKey.pace)
        return RouterOptions(paceKmh: pace > 0 ? pace : 5,
                             pavementsOnly: d.bool(forKey: SettingsKey.pavementsOnly),
                             easyWalk: d.bool(forKey: SettingsKey.easyWalk))
    }
}

enum Format {
    static var units: Units {
        Units(rawValue: UserDefaults.standard.string(forKey: SettingsKey.units) ?? "") ?? .metric
    }

    static func distance(_ metres: Double) -> String {
        switch units {
        case .metric:
            return metres < 1000 ? "\(Int((metres / 10).rounded()) * 10) m" : String(format: "%.1f km", metres / 1000)
        case .imperial:
            let miles = metres / 1609.344
            return miles < 0.2 ? "\(Int((metres * 1.09361 / 10).rounded()) * 10) yd" : String(format: "%.1f mi", miles)
        }
    }

    static func height(_ metres: Double) -> String {
        units == .metric ? "\(Int(metres.rounded())) m" : "\(Int((metres * 3.28084).rounded())) ft"
    }

    static func duration(_ minutes: Double) -> String {
        let m = Int(minutes.rounded())
        if m < 60 { return "\(m) min" }
        return m % 60 == 0 ? "\(m / 60) h" : "\(m / 60) h \(m % 60) min"
    }

    static func pace(_ kmh: Double) -> String {
        units == .metric ? String(format: "%.1f km/h", kmh) : String(format: "%.1f mph", kmh / 1.609344)
    }

    static func percent(_ share: Double) -> String { "\(Int((share * 100).rounded()))%" }

    static func time(_ date: Date) -> String { date.formatted(date: .omitted, time: .shortened) }
}
