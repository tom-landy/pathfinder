import MapKit
import PathfinderRouter
import SwiftUI

/// Follows the walker along the route with progress and time left. No turn-by-turn in V1.
struct WalkView: View {
    let route: Route
    let paceKmh: Double

    @Environment(LocationService.self) private var location
    @Environment(\.dismiss) private var dismiss
    @State private var progress: WalkProgress
    @State private var camera: MapCameraPosition = .userLocation(followsHeading: true, fallback: .automatic)
    @State private var outlook: WalkOutlook?
    @State private var credit: WeatherCredit?
    @State private var confirmEnd = false

    init(route: Route, paceKmh: Double) {
        self.route = route
        self.paceKmh = paceKmh
        _progress = State(initialValue: WalkProgress(route: route, paceKmh: paceKmh))
    }

    private var done: Bool { progress.remainingMetres < 30 }
    private var offRoute: Bool { progress.offRouteMetres > 60 }

    var body: some View {
        NavigationStack {
            Map(position: $camera) {
                UserAnnotation()
                MapPolyline(coordinates: route.clCoordinates)
                    .stroke(Color.accentColor, style: StrokeStyle(lineWidth: 6, lineCap: .round, lineJoin: .round))
                if let end = route.endCoordinate, route.end != .loop {
                    Marker(route.title, systemImage: "flag.checkered", coordinate: end).tint(.red)
                }
            }
            .mapControls {
                MapUserLocationButton()
                MapCompass()
                MapScaleView()
            }
            .safeAreaInset(edge: .top) { status }
            .navigationTitle(route.title)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button("End") { confirmEnd = true }
                }
            }
            .confirmationDialog("End this walk?", isPresented: $confirmEnd, titleVisibility: .visible) {
                Button("End walk", role: .destructive) { dismiss() }
            }
        }
        .onAppear {
            UIApplication.shared.isIdleTimerDisabled = true
            location.start()
            if let c = location.coordinate { progress.update(c) }
        }
        .onDisappear { UIApplication.shared.isIdleTimerDisabled = false }
        .onChange(of: location.location) {
            if let c = location.coordinate { progress.update(c) }
        }
        .task {
            if let start = route.coordinates.first {
                outlook = await WalkWeather.outlook(at: start, minutes: route.minutes)
                if outlook?.forecast != nil { credit = await WeatherCredit.load() }
            }
        }
    }

    private var status: some View {
        VStack(alignment: .leading, spacing: 8) {
            ProgressView(value: progress.fraction)
            HStack(alignment: .firstTextBaseline) {
                if done {
                    Text(route.end == .loop ? "You're back" : "You've arrived").font(.title3.bold())
                } else {
                    Text("\(Format.duration(progress.minutesLeft)) left").font(.title3.bold()).monospacedDigit()
                    Text(Format.distance(progress.remainingMetres)).foregroundStyle(.secondary).monospacedDigit()
                }
                Spacer()
                if !done {
                    Text("\(route.end == .loop ? "Back" : "There") about \(Format.time(Date().addingTimeInterval(progress.minutesLeft * 60)))")
                        .font(.subheadline).foregroundStyle(.secondary)
                }
            }
            if offRoute {
                Label("You're \(Format.distance(progress.offRouteMetres)) off the route", systemImage: "exclamationmark.triangle.fill")
                    .font(.footnote).foregroundStyle(.orange)
            }
            if let warning = outlook?.sunsetWarning {
                Label(warning, systemImage: "sunset.fill").font(.footnote).foregroundStyle(.orange)
            }
            if let forecast = outlook?.forecast {
                HStack {
                    Label(forecast, systemImage: "cloud.sun").font(.footnote)
                    Spacer()
                    if let credit { WeatherMark(credit: credit) }
                }
            }
        }
        .padding()
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 16))
        .padding(.horizontal)
    }
}
