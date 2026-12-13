import CoreLocation
import Foundation
import Observation
import PathfinderRouter

/// App state: the loaded region and route planning. Routing runs off the main thread.
@Observable
@MainActor
final class AppModel {
    enum PackState {
        case loading
        case missing
        case failed(String)
        case ready
    }

    static let packName = "east-sussex"

    var pack: PackState = .loading
    private(set) var graph: Graph?
    /// Places to walk to (castles, reserves, National Trust...), and named walks ready for drawing.
    private(set) var places: [POI] = []
    private(set) var walkLines: [Int: [[CLLocationCoordinate2D]]] = [:]

    func loadPack() async {
        guard graph == nil else { return }
        guard let url = Bundle.main.url(forResource: Self.packName, withExtension: "sqlite") else {
            pack = .missing
            return
        }
        do {
            let path = url.path
            let g = try await Task.detached(priority: .userInitiated) { try PackReader.load(path: path) }.value
            graph = g
            places = g.pois.filter { $0.kind == .place }
            walkLines = Dictionary(uniqueKeysWithValues: g.walks.map { w in
                (w.id, w.pieces.map { $0.map { CLLocationCoordinate2D(latitude: $0.lat, longitude: $0.lon) } })
            })
            pack = .ready
        } catch {
            pack = .failed(String(describing: error))
        }
    }

    func plan(from start: Coordinate, minutes: Double, to target: WalkTarget,
              options: RouterOptions) async -> Result<PlanResult, Error> {
        guard let graph else { return .failure(PlanError.noRoute) }
        return await Task.detached(priority: .userInitiated) {
            Result { try Router(graph: graph, options: options).plan(from: start, minutes: minutes, to: target) }
        }.value
    }

    /// Region bounds from the pack, for the starting map view.
    var regionCentre: Coordinate {
        if let s = graph?.meta["bbox"], let data = s.data(using: .utf8),
           let b = try? JSONDecoder().decode([Double].self, from: data), b.count == 4 {
            return Coordinate(lat: (b[1] + b[3]) / 2, lon: (b[0] + b[2]) / 2)
        }
        return Coordinate(lat: 50.92, lon: 0.27)
    }

    var attributions: [String] {
        guard let s = graph?.meta["attributions"], let data = s.data(using: .utf8),
              let list = try? JSONDecoder().decode([String].self, from: data) else { return [] }
        return list
    }
}

extension PlanError: @retroactive LocalizedError {
    public var errorDescription: String? {
        switch self {
        case .outsideNetwork(let d):
            if d.isFinite {
                return "You're \(Format.distance(d)) from the nearest path in the region. Pathfinder covers East Sussex."
            }
            return "Pathfinder covers East Sussex. Move the map there and start from the map centre."
        case .noDestinations:
            return "No places of that kind can be reached from here."
        case .noRoute:
            return "No walk found from here. Try a different time or kind of walk."
        }
    }
}
