import PathfinderRouter
import SwiftUI

struct SettingsView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss

    @AppStorage(SettingsKey.pace) private var pace = 5.0
    @AppStorage(SettingsKey.easyWalk) private var easyWalk = false
    @AppStorage(SettingsKey.pavementsOnly) private var pavementsOnly = false
    @AppStorage(SettingsKey.units) private var units = Units.metric.rawValue

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    VStack(alignment: .leading) {
                        Text("Pace on the flat: \(Format.pace(pace))")
                        Slider(value: $pace, in: 3...7, step: 0.25)
                    }
                } footer: {
                    Text("Walk times add a minute for every 10 m of climb (Naismith's rule).")
                }
                Section {
                    Toggle("Easy walk", isOn: $easyWalk)
                    Toggle("Pavements only", isOn: $pavementsOnly)
                } footer: {
                    Text("Easy walk avoids steps where it can. Pavements only never uses roads without a pavement, which cuts some villages off.")
                }
                Section {
                    Picker("Units", selection: $units) {
                        ForEach(Units.allCases) { Text($0.label).tag($0.rawValue) }
                    }
                }
                Section {
                    NavigationLink("Attribution and disclaimer") { AttributionView() }
                }
                Section("Region") {
                    LabeledContent("Area", value: model.graph?.meta["name"] ?? "—")
                    LabeledContent("Map data from", value: shortDate(model.graph?.meta["osm_replication_timestamp"]))
                    LabeledContent("Built", value: shortDate(model.graph?.meta["build_date"]))
                    NavigationLink("Router benchmark") { BenchmarkView() }
                }
            }
            .navigationTitle("Settings")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } }
            }
        }
    }

    private func shortDate(_ iso: String?) -> String {
        guard let iso, let d = ISO8601DateFormatter().date(from: iso) else { return "—" }
        return d.formatted(date: .abbreviated, time: .omitted)
    }
}

enum Legal {
    static let disclaimer = """
        Routes are suggestions. Rights of way data is the council's interpretation, not the legal Definitive Map. \
        Follow signs and closures on the ground, and use your own judgement on roads, cliffs, tides and livestock.
        """

    static let sources: [(String, String)] = [
        ("OpenStreetMap", "Map data © OpenStreetMap contributors, available under the Open Database Licence (ODbL)."),
        ("East Sussex County Council", "Public rights of way. Contains data from East Sussex County Council, under the Open Government Licence v3.0."),
        ("rowmaps.com", "Rights of way data also provided by www.rowmaps.com © www.rowmaps.com copyright and database right."),
        ("Natural England", "National Trails, King Charles III England Coast Path and open access land. © Natural England, under the Open Government Licence v3.0."),
        ("Environment Agency", "Elevation. © Environment Agency copyright and/or database right. All rights reserved."),
        ("Ordnance Survey", "Contains OS data © Crown copyright and database right."),
    ]
}

struct AttributionView: View {
    @Environment(AppModel.self) private var model
    @State private var credit: WeatherCredit?

    var body: some View {
        List {
            Section("Disclaimer") {
                Text(Legal.disclaimer)
            }
            Section("Data") {
                ForEach(Legal.sources, id: \.0) { source in
                    VStack(alignment: .leading, spacing: 4) {
                        Text(source.0).font(.headline)
                        Text(source.1).font(.subheadline)
                    }
                }
            }
            if !model.attributions.isEmpty {
                Section("From this region pack") {
                    ForEach(model.attributions, id: \.self) { Text($0).font(.footnote) }
                }
            }
            Section("Weather") {
                if let credit {
                    WeatherMark(credit: credit)
                    Link("Weather data sources", destination: credit.legal)
                } else {
                    Text("Weather by Apple Weather.").font(.subheadline)
                }
            }
            Section("Privacy") {
                Text("Pathfinder has no accounts, no analytics and no servers. Your location is used on this iPhone to plan and follow walks and is never sent anywhere. Weather forecasts are fetched from Apple Weather for the area you start in.")
            }
        }
        .navigationTitle("Attribution")
        .task { credit = await WeatherCredit.load() }
    }
}

/// Times plans on this device from the sample towns the pipeline check uses. The target is under 1.5 s on an iPhone 12.
struct BenchmarkView: View {
    @Environment(AppModel.self) private var model
    @State private var lines: [String] = []
    @State private var running = false

    // nonisolated: read from the background task that runs the benchmark, not from the view.
    nonisolated static let samples: [(String, Coordinate)] = [
        ("Lewes", Coordinate(lat: 50.8737, lon: 0.0089)),
        ("Alfriston", Coordinate(lat: 50.8063, lon: 0.1579)),
        ("Seaford", Coordinate(lat: 50.7710, lon: 0.1020)),
        ("Hastings", Coordinate(lat: 50.8590, lon: 0.5930)),
        ("Rye", Coordinate(lat: 50.9502, lon: 0.7339)),
        ("Battle", Coordinate(lat: 50.9170, lon: 0.4840)),
        ("Forest Row", Coordinate(lat: 51.0640, lon: 0.0310)),
    ]

    var body: some View {
        List {
            Button(running ? "Running…" : "Run") { run() }.disabled(running || model.graph == nil)
            ForEach(lines, id: \.self) { Text($0).font(.caption.monospaced()) }
        }
        .navigationTitle("Benchmark")
    }

    private func run() {
        guard let graph = model.graph else { return }
        running = true
        lines = []
        Task.detached(priority: .userInitiated) {
            var out: [String] = []
            var times: [Double] = []
            let cases: [(Double, WalkTarget, String)] = [(60, .loop, "loop 60"), (60, .kind(.cafe), "café 60"),
                                                         (120, .kind(.pub), "pub 120"), (120, .loop, "loop 120")]
            for (name, p) in BenchmarkView.samples {
                for (minutes, target, label) in cases {
                    let t0 = Date()
                    let n = (try? Router(graph: graph).plan(from: p, minutes: minutes, to: target))?.routes.count ?? 0
                    let dt = Date().timeIntervalSince(t0)
                    times.append(dt)
                    out.append(String(format: "%@ %@: %.3f s, %d routes", name, label, dt, n))
                }
            }
            times.sort()
            out.insert(String(format: "slowest %.3f s, median %.3f s", times.last ?? 0, times[times.count / 2]), at: 0)
            let result = out
            await MainActor.run {
                lines = result
                running = false
            }
        }
    }
}
