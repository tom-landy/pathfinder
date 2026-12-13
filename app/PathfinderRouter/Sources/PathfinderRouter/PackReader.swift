import CSQLite
import Foundation

public enum PackError: Error, CustomStringConvertible {
    case open(String)
    case query(String)
    case badData(String)

    public var description: String {
        switch self {
        case .open(let m): return "Could not open region pack: \(m)"
        case .query(let m): return "Region pack query failed: \(m)"
        case .badData(let m): return "Region pack is damaged: \(m)"
        }
    }
}

/// Reads a region pack (SQLite, written by pipeline/build.py) into a Graph.
public enum PackReader {
    /// The oldest pack schema this reader understands. 3 added is_green on edges.
    public static let schemaVersion = 3

    public static func load(path: String) throws -> Graph {
        var db: OpaquePointer?
        guard sqlite3_open_v2(path, &db, SQLITE_OPEN_READONLY, nil) == SQLITE_OK, let db else {
            let msg = db.map { String(cString: sqlite3_errmsg($0)) } ?? "unknown error"
            sqlite3_close(db)
            throw PackError.open("\(path): \(msg)")
        }
        defer { sqlite3_close(db) }

        func each(_ sql: String, _ row: (OpaquePointer) throws -> Void) throws {
            var stmt: OpaquePointer?
            guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK, let stmt else {
                throw PackError.query(String(cString: sqlite3_errmsg(db)))
            }
            defer { sqlite3_finalize(stmt) }
            while true {
                let rc = sqlite3_step(stmt)
                if rc == SQLITE_DONE { break }
                guard rc == SQLITE_ROW else { throw PackError.query(String(cString: sqlite3_errmsg(db))) }
                try row(stmt)
            }
        }
        func text(_ s: OpaquePointer, _ i: Int32) -> String? {
            guard sqlite3_column_type(s, i) != SQLITE_NULL, let c = sqlite3_column_text(s, i) else { return nil }
            return String(cString: c)
        }

        var meta: [String: String] = [:]
        try each("SELECT key, value FROM meta") { s in
            if let k = text(s, 0) { meta[k] = text(s, 1) ?? "" }
        }
        guard let version = Int(meta["schema_version"] ?? ""), version >= Self.schemaVersion else {
            throw PackError.badData("this pack is from an older pipeline (schema \(meta["schema_version"] ?? "?")). Rebuild it")
        }

        var lat: [Double] = [], lon: [Double] = [], ele: [Double] = []
        try each("SELECT id, lat, lon, elevation FROM nodes ORDER BY id") { s in
            let id = Int(sqlite3_column_int64(s, 0))
            guard id == lat.count else { throw PackError.badData("node ids are not dense (\(id))") }
            lat.append(sqlite3_column_double(s, 1))
            lon.append(sqlite3_column_double(s, 2))
            ele.append(sqlite3_column_type(s, 3) == SQLITE_NULL ? 0 : sqlite3_column_double(s, 3))
        }

        var edges: [Edge] = [], geometry: [String] = []
        let n = lat.count
        try each("""
            SELECT id, from_node, to_node, length_m, ascent_m, descent_m, road_class, is_steps, is_prow,
                   is_access_land, is_trail, is_coast, is_green, stiles, gates, geom FROM edges ORDER BY id
            """) { s in
            let id = Int(sqlite3_column_int64(s, 0))
            guard id == edges.count else { throw PackError.badData("edge ids are not dense (\(id))") }
            let a = Int(sqlite3_column_int64(s, 1)), b = Int(sqlite3_column_int64(s, 2))
            guard a >= 0, a < n, b >= 0, b < n else { throw PackError.badData("edge \(id) points at a missing node") }
            guard let rc = RoadClass(rawValue: UInt8(clamping: sqlite3_column_int(s, 6))) else {
                throw PackError.badData("edge \(id) has unknown road_class")
            }
            var flags: EdgeFlags = []
            if sqlite3_column_int(s, 7) != 0 { flags.insert(.steps) }
            if sqlite3_column_int(s, 8) != 0 { flags.insert(.prow) }
            if sqlite3_column_int(s, 9) != 0 { flags.insert(.accessLand) }
            if sqlite3_column_int(s, 10) != 0 { flags.insert(.trail) }
            if sqlite3_column_int(s, 11) != 0 { flags.insert(.coast) }
            if sqlite3_column_int(s, 12) != 0 { flags.insert(.green) }
            edges.append(Edge(from: a, to: b, length: sqlite3_column_double(s, 3),
                              ascent: sqlite3_column_double(s, 4), descent: sqlite3_column_double(s, 5),
                              roadClass: rc, flags: flags,
                              stiles: Int(sqlite3_column_int(s, 13)), gates: Int(sqlite3_column_int(s, 14))))
            geometry.append(text(s, 15) ?? "")
        }

        var pois: [POI] = []
        try each("SELECT id, type, name, lat, lon, node_id, opening_hours, subtype, operator FROM pois ORDER BY id") { s in
            guard let t = text(s, 1), let kind = POIKind(rawValue: t) else { return }  // types the app doesn't use
            let node = Int(sqlite3_column_int64(s, 5))
            guard node >= 0, node < n else { return }
            pois.append(POI(id: Int(sqlite3_column_int64(s, 0)), kind: kind, name: text(s, 2),
                            coordinate: Coordinate(lat: sqlite3_column_double(s, 3), lon: sqlite3_column_double(s, 4)),
                            node: node, openingHours: text(s, 6), subtype: text(s, 7), operatorName: text(s, 8)))
        }

        var walks: [NamedWalk] = []
        try each("SELECT id, name, network, operator, ref, length_m, geom FROM walks ORDER BY id") { s in
            guard let name = text(s, 1), let geom = text(s, 6), let data = geom.data(using: .utf8),
                  let encoded = try? JSONDecoder().decode([String].self, from: data) else { return }
            let pieces = encoded.map { Geo.decodePolyline($0) }.filter { $0.count >= 2 }
            guard !pieces.isEmpty else { return }
            walks.append(NamedWalk(id: Int(sqlite3_column_int64(s, 0)), name: name,
                                   network: NamedWalk.Network(rawValue: text(s, 2) ?? "") ?? .other,
                                   operatorName: text(s, 3), ref: text(s, 4),
                                   lengthMetres: sqlite3_column_double(s, 5), pieces: pieces))
        }

        return Graph(lat: lat, lon: lon, elevation: ele, edges: edges, geometry: geometry, pois: pois, walks: walks,
                     meta: meta)
    }
}
