import CoreLocation
import Foundation
import PathfinderRouter
import WeatherKit

/// One line of forecast for the walk window, and the sunset check.
/// Sunset is worked out on the device, so the warning works offline; the forecast needs WeatherKit and a network.
struct WalkOutlook: Equatable {
    var forecast: String?
    var sunsetWarning: String?
}

enum WalkWeather {
    static func forecast(at c: Coordinate, from start: Date, minutes: Double) async -> String? {
        let end = start.addingTimeInterval(minutes * 60)
        do {
            let hourly = try await WeatherService.shared.weather(
                for: CLLocation(latitude: c.lat, longitude: c.lon), including: .hourly(startDate: start.addingTimeInterval(-3600),
                                                                                       endDate: end.addingTimeInterval(3600)))
            let hours = hourly.forecast.filter { $0.date >= start.addingTimeInterval(-3600) && $0.date <= end }
            guard let first = hours.first else { return nil }
            let temps = hours.map { $0.temperature.converted(to: .celsius).value }
            let rain = hours.map(\.precipitationChance).max() ?? 0
            let t = Measurement(value: (temps.min()! + temps.max()!) / 2, unit: UnitTemperature.celsius)
            var line = "\(first.condition.description), \(t.formatted(.measurement(width: .narrow, numberFormatStyle: .number.precision(.fractionLength(0)))))"
            if rain >= 0.2 { line += ", \(Int((rain * 100).rounded()))% chance of rain" }
            return line
        } catch {
            return nil  // no network or WeatherKit not set up: say nothing rather than guess
        }
    }

    static func sunsetWarning(at c: Coordinate, from start: Date, minutes: Double) -> String? {
        let finish = start.addingTimeInterval(minutes * 60)
        guard let sunset = Sun.sunset(on: start, at: c) else { return nil }
        if let sunrise = Sun.sunrise(on: start, at: c), start < sunrise {
            return "It's dark until \(Format.time(sunrise))."
        }
        if start >= sunset { return "The sun has set. Take a torch." }
        if finish > sunset { return "Sunset is at \(Format.time(sunset)), before you finish at about \(Format.time(finish))." }
        return nil
    }

    static func outlook(at c: Coordinate, minutes: Double) async -> WalkOutlook {
        let now = Date()
        return WalkOutlook(forecast: await forecast(at: c, from: now, minutes: minutes),
                           sunsetWarning: sunsetWarning(at: c, from: now, minutes: minutes))
    }
}

/// Apple requires the Weather mark and a link to its legal page wherever WeatherKit data is shown.
struct WeatherCredit: Equatable {
    var markLight: URL
    var markDark: URL
    var legal: URL

    static func load() async -> WeatherCredit? {
        guard let a = try? await WeatherService.shared.attribution else { return nil }
        return WeatherCredit(markLight: a.combinedMarkLightURL, markDark: a.combinedMarkDarkURL, legal: a.legalPageURL)
    }
}
