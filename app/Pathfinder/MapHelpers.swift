import CoreLocation
import MapKit
import PathfinderRouter
import SwiftUI

extension Coordinate {
    var cl: CLLocationCoordinate2D { CLLocationCoordinate2D(latitude: lat, longitude: lon) }
    init(_ c: CLLocationCoordinate2D) { self.init(lat: c.latitude, lon: c.longitude) }
}

extension Route {
    var clCoordinates: [CLLocationCoordinate2D] { coordinates.map(\.cl) }

    var endCoordinate: CLLocationCoordinate2D? { coordinates.last?.cl }

    var title: String {
        switch end {
        case .loop: return "Loop"
        case .poi(let p): return p.displayName
        case .point: return "Your pin"
        }
    }

    var kindLabel: String {
        switch end {
        case .loop: return "Back to the start"
        case .poi(let p): return p.kind == .place ? [p.placeLabel, p.operatorName].compactMap { $0 }.joined(separator: " · ")
                                                  : label(for: p.kind)
        case .point: return "To the place you picked"
        }
    }

    private func label(for kind: POIKind) -> String {
        switch kind {
        case .cafe: return "Café"
        case .pub: return "Pub"
        case .viewpoint: return "Viewpoint"
        case .station: return "Station"
        default: return kind.rawValue.capitalized
        }
    }
}

enum MapFit {
    /// A camera that shows all the points with some margin.
    static func position(for coords: [CLLocationCoordinate2D]) -> MapCameraPosition {
        guard let first = coords.first else { return .automatic }
        var rect = MKMapRect(origin: MKMapPoint(first), size: MKMapSize(width: 0, height: 0))
        for c in coords.dropFirst() {
            rect = rect.union(MKMapRect(origin: MKMapPoint(c), size: MKMapSize(width: 0, height: 0)))
        }
        let pad = max(rect.size.width, rect.size.height) * 0.15 + 200
        return .rect(rect.insetBy(dx: -pad, dy: -pad))
    }
}
