import MapKit
import PathfinderRouter
import SwiftUI

/// Named walks, places and the path network drawn over the base map.
enum MapStyleKit {
    static func colour(_ network: NamedWalk.Network) -> Color {
        switch network {
        case .international, .national: return Color(red: 0.78, green: 0.20, blue: 0.16)  // National Trails
        case .regional: return Color(red: 0.50, green: 0.25, blue: 0.65)
        case .local, .other: return Color(red: 0.05, green: 0.45, blue: 0.70)
        }
    }

    static func label(_ network: NamedWalk.Network) -> String {
        switch network {
        case .international: return "International path"
        case .national: return "National Trail"
        case .regional: return "Regional path"
        case .local, .other: return "Local walk"
        }
    }

    static let footpath = Color(red: 0.55, green: 0.33, blue: 0.10)
}

extension POI {
    var placeLabel: String {
        switch subtype {
        case "castle": return "Castle"
        case "abbey": return "Abbey"
        case "historic": return "Historic site"
        case "museum": return "Museum"
        case "nature_reserve": return "Nature reserve"
        case "country_park": return "Country park"
        case "garden": return "Garden"
        case "wood": return "Wood"
        case "estate": return "Estate"
        default: return "Attraction"
        }
    }

    var placeSymbol: String {
        switch subtype {
        case "castle", "abbey", "historic": return "building.columns.fill"
        case "museum": return "building.2.fill"
        case "nature_reserve", "country_park": return "leaf.fill"
        case "garden": return "camera.macro"
        case "wood": return "tree.fill"
        case "estate": return "house.lodge.fill"
        default: return "star.fill"
        }
    }

    var placeTint: Color {
        let op = (operatorName ?? "").lowercased()
        if op.contains("national trust") { return Color(red: 0.0, green: 0.42, blue: 0.24) }
        if op.contains("english heritage") { return Color(red: 0.70, green: 0.10, blue: 0.15) }
        if op.contains("woodland") || op.contains("wildlife") || op.contains("rspb") { return Color(red: 0.30, green: 0.55, blue: 0.15) }
        return Color(red: 0.45, green: 0.35, blue: 0.25)
    }
}

/// A rectangle of the map in degrees.
struct MapBox: Equatable {
    var minLat, minLon, maxLat, maxLon: Double

    init(_ r: MKCoordinateRegion) {
        minLat = r.center.latitude - r.span.latitudeDelta / 2
        maxLat = r.center.latitude + r.span.latitudeDelta / 2
        minLon = r.center.longitude - r.span.longitudeDelta / 2
        maxLon = r.center.longitude + r.span.longitudeDelta / 2
    }

    var latSpan: Double { maxLat - minLat }

    func contains(_ c: Coordinate) -> Bool { c.lat >= minLat && c.lat <= maxLat && c.lon >= minLon && c.lon <= maxLon }
}

struct PlaceSheet: View {
    let place: POI
    let from: Coordinate?
    let walkHere: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .top) {
                Image(systemName: place.placeSymbol)
                    .font(.title2)
                    .foregroundStyle(.white)
                    .frame(width: 44, height: 44)
                    .background(place.placeTint, in: RoundedRectangle(cornerRadius: 10))
                VStack(alignment: .leading, spacing: 2) {
                    Text(place.displayName).font(.title3.bold())
                    Text([place.placeLabel, place.operatorName].compactMap { $0 }.joined(separator: " · "))
                        .font(.subheadline).foregroundStyle(.secondary)
                }
            }
            if let from {
                Text("\(Format.distance(Geo.distance(from, place.coordinate))) away in a straight line")
                    .font(.footnote).foregroundStyle(.secondary)
            }
            if let hours = place.openingHours {
                Text("Hours: \(hours)").font(.footnote).foregroundStyle(.secondary)
            }
            Button(action: walkHere) {
                Label("Walk here", systemImage: "figure.walk").frame(maxWidth: .infinity, minHeight: 30)
            }
            .buttonStyle(.borderedProminent)
            .disabled(from == nil)
            Spacer(minLength: 0)
        }
        .padding(20)
        .presentationDetents([.height(230)])
    }
}

struct WalkListSheet: View {
    let walks: [NamedWalk]
    let near: Coordinate?
    let pick: (NamedWalk) -> Void
    @Environment(\.dismiss) private var dismiss

    private var sorted: [(NamedWalk, Double?)] {
        let withDistance = walks.map { w in (w, near.map { w.distance(from: $0) }) }
        return withDistance.sorted { ($0.1 ?? 0) < ($1.1 ?? 0) }
    }

    var body: some View {
        NavigationStack {
            List(sorted, id: \.0.id) { item in
                let (w, d) = item
                Button {
                    pick(w)
                    dismiss()
                } label: {
                    HStack(spacing: 12) {
                        RoundedRectangle(cornerRadius: 2).fill(MapStyleKit.colour(w.network)).frame(width: 5, height: 40)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(w.name).font(.body).foregroundStyle(.primary).lineLimit(2)
                            Text([MapStyleKit.label(w.network), Format.distance(w.lengthMetres) + " in the county",
                                  w.operatorName].compactMap { $0 }.joined(separator: " · "))
                                .font(.caption).foregroundStyle(.secondary)
                        }
                        Spacer()
                        if let d {
                            Text(d < 100 ? "here" : Format.distance(d)).font(.caption).foregroundStyle(.secondary)
                        }
                    }
                }
            }
            .navigationTitle("Named walks")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } }
            }
        }
    }
}
