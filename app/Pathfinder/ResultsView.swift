import MapKit
import PathfinderRouter
import SwiftUI

struct ResultsView: View {
    let screen: PlanScreen

    @State private var selected: Int = 1
    @State private var camera: MapCameraPosition = .automatic
    @State private var outlook: WalkOutlook?
    @State private var credit: WeatherCredit?
    @State private var walking: Route?

    private var routes: [Route] { screen.result.routes }
    private var current: Route? { routes.first { $0.id == selected } }

    var body: some View {
        VStack(spacing: 0) {
            Map(position: $camera) {
                UserAnnotation()
                ForEach(routes) { r in
                    if r.id != selected {
                        MapPolyline(coordinates: r.clCoordinates)
                            .stroke(.gray.opacity(0.5), lineWidth: 3)
                    }
                }
                if let r = current {
                    MapPolyline(coordinates: r.clCoordinates)
                        .stroke(Color.accentColor, style: StrokeStyle(lineWidth: 5, lineCap: .round, lineJoin: .round))
                    if let end = r.endCoordinate, r.end != .loop {
                        Marker(r.title, systemImage: "flag.checkered", coordinate: end).tint(.red)
                    }
                }
                Marker("Start", systemImage: "figure.walk", coordinate: screen.result.start.cl).tint(.green)
            }
            .mapStyle(.standard(elevation: .realistic, pointsOfInterest: .excludingAll))

            VStack(alignment: .leading, spacing: 8) {
                if let note = screen.result.note {
                    Label(note, systemImage: "info.circle").font(.footnote)
                }
                if let warning = outlook?.sunsetWarning {
                    Label(warning, systemImage: "sunset.fill").font(.footnote).foregroundStyle(.orange)
                }
                if let forecast = outlook?.forecast {
                    HStack(spacing: 6) {
                        Label(forecast, systemImage: "cloud.sun").font(.footnote)
                        Spacer()
                        if let credit { WeatherMark(credit: credit) }
                    }
                }
                TabView(selection: $selected) {
                    ForEach(routes) { r in
                        RouteCard(route: r, rank: r.id, count: routes.count) { walking = r }
                            .padding(.horizontal, 4)
                            .tag(r.id)
                    }
                }
                .tabViewStyle(.page(indexDisplayMode: routes.count > 1 ? .always : .never))
                .indexViewStyle(.page(backgroundDisplayMode: .always))
                .frame(height: 250)
            }
            .padding()
        }
        .navigationTitle("\(Format.duration(screen.minutes)) walks")
        .navigationBarTitleDisplayMode(.inline)
        .onAppear { fit() }
        .onChange(of: selected) { fit() }
        .task {
            let minutes = current?.minutes ?? screen.minutes
            outlook = await WalkWeather.outlook(at: screen.result.start, minutes: minutes)
            if outlook?.forecast != nil { credit = await WeatherCredit.load() }
        }
        .fullScreenCover(item: $walking) { r in
            WalkView(route: r, paceKmh: screen.options.paceKmh)
        }
    }

    private func fit() {
        guard let r = current else { return }
        withAnimation { camera = MapFit.position(for: r.clCoordinates) }
    }
}

struct RouteCard: View {
    let route: Route
    let rank: Int
    let count: Int
    let start: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .firstTextBaseline) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(route.title).font(.headline).lineLimit(1)
                    Text(route.kindLabel).font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                Text("\(rank) of \(count)").font(.caption).foregroundStyle(.secondary)
            }
            HStack(spacing: 16) {
                Stat(value: Format.duration(route.minutes), label: "time")
                Stat(value: Format.distance(route.distanceMetres), label: "distance")
                Stat(value: Format.height(route.ascentMetres), label: "climb")
                Stat(value: Format.percent(route.offRoadShare), label: "off-road")
            }
            HStack(spacing: 12) {
                if route.stiles + route.gates > 0 {
                    Label("\(route.stiles) stiles, \(route.gates) gates", systemImage: "door.left.hand.open")
                }
                if route.noPavementMetres >= 50 {
                    Label("\(Format.distance(route.noPavementMetres)) of road without pavement", systemImage: "car")
                }
            }
            .font(.caption)
            .foregroundStyle(.secondary)
            if route.longerThanTarget {
                Label("Longer than you asked for", systemImage: "clock.badge.exclamationmark")
                    .font(.caption).foregroundStyle(.orange)
            }
            if case .poi(let p) = route.end, p.kind == .cafe || p.kind == .pub {
                Text(p.openingHours.map { "Hours: \($0)" } ?? "Hours unknown")
                    .font(.caption).foregroundStyle(.secondary).lineLimit(1)
            }
            Spacer(minLength: 0)
            Button(action: start) {
                Label("Start walk", systemImage: "figure.walk").frame(maxWidth: .infinity, minHeight: 28)
            }
            .buttonStyle(.borderedProminent)
        }
        .padding()
        .padding(.bottom, 14)
        .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 16))
    }
}

struct Stat: View {
    let value: String
    let label: String

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(value).font(.subheadline.bold()).monospacedDigit()
            Text(label).font(.caption2).foregroundStyle(.secondary)
        }
    }
}

struct WeatherMark: View {
    let credit: WeatherCredit
    @Environment(\.colorScheme) private var colorScheme

    var body: some View {
        Link(destination: credit.legal) {
            AsyncImage(url: colorScheme == .dark ? credit.markDark : credit.markLight) { image in
                image.resizable().scaledToFit()
            } placeholder: {
                Text("Weather").font(.caption2)
            }
            .frame(height: 12)
        }
        .accessibilityLabel("Weather data sources")
    }
}
