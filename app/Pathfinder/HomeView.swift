import MapKit
import PathfinderRouter
import SwiftUI

enum WalkMode: String, CaseIterable, Identifiable {
    case destination = "Destination"
    case loop = "Loop"
    var id: String { rawValue }
}

enum DestinationChoice: String, CaseIterable, Identifiable {
    case cafe, pub, viewpoint, place, station, pin
    var id: String { rawValue }

    var label: String {
        switch self {
        case .cafe: return "Café"
        case .pub: return "Pub"
        case .viewpoint: return "Viewpoint"
        case .place: return "Place"
        case .station: return "Station"
        case .pin: return "Pin"
        }
    }

    var symbol: String {
        switch self {
        case .cafe: return "cup.and.saucer.fill"
        case .pub: return "wineglass.fill"
        case .viewpoint: return "binoculars.fill"
        case .place: return "building.columns.fill"
        case .station: return "tram.fill"
        case .pin: return "mappin"
        }
    }

    var kind: POIKind? {
        switch self {
        case .cafe: return .cafe
        case .pub: return .pub
        case .viewpoint: return .viewpoint
        case .place: return .place
        case .station: return .station
        case .pin: return nil
        }
    }
}

enum StartChoice: String {
    case myLocation, mapCentre
}

/// Wraps a plan result so it can drive navigation.
struct PlanScreen: Hashable, Identifiable {
    let id = UUID()
    let result: PlanResult
    let minutes: Double
    let options: RouterOptions

    static func == (a: PlanScreen, b: PlanScreen) -> Bool { a.id == b.id }
    func hash(into h: inout Hasher) { h.combine(id) }
}

/// One sheet at a time on the home screen.
enum HomeSheet: Identifiable {
    case settings
    case walks
    case place(POI)

    var id: String {
        switch self {
        case .settings: return "settings"
        case .walks: return "walks"
        case .place(let p): return "place-\(p.id)"
        }
    }
}

struct HomeView: View {
    @Environment(AppModel.self) private var model
    @Environment(LocationService.self) private var location

    @AppStorage(SettingsKey.acceptedDisclaimer) private var acceptedDisclaimer = false
    @AppStorage(SettingsKey.showWalks) private var showWalks = true
    @AppStorage(SettingsKey.showPlaces) private var showPlaces = true
    @AppStorage(SettingsKey.showPaths) private var showPaths = true

    @State private var camera: MapCameraPosition = .userLocation(fallback: .automatic)
    @State private var mapCentre: CLLocationCoordinate2D?
    @State private var mode: WalkMode = .destination
    @State private var destination: DestinationChoice = .cafe
    @State private var pin: CLLocationCoordinate2D?
    @State private var minutes: Double = 60
    @State private var start: StartChoice = .myLocation
    @State private var planning = false
    @State private var errorText: String?
    @State private var screen: PlanScreen?
    @State private var sheet: HomeSheet?
    @State private var box: MapBox?
    @State private var selectedPlace: Int?
    @State private var focusedWalk: NamedWalk?
    @State private var pathLines: [[CLLocationCoordinate2D]] = []

    /// Paths and rights of way are drawn only when zoomed in this far (degrees of latitude across the map).
    static let pathSpan = 0.03
    static let maxPathEdges = 700
    static let maxPlaces = 150

    var body: some View {
        NavigationStack {
            MapReader { proxy in
                Map(position: $camera, selection: $selectedPlace) {
                    UserAnnotation()
                    layers
                    if let pin, mode == .destination, destination == .pin {
                        Marker("Destination", systemImage: "mappin", coordinate: pin).tint(.red)
                    }
                    if start == .mapCentre, let mapCentre {
                        Marker("Start", systemImage: "figure.walk", coordinate: mapCentre).tint(.green)
                    }
                }
                .mapStyle(.standard(pointsOfInterest: .excludingAll))
                .mapControls {
                    MapUserLocationButton()
                    MapCompass()
                    MapScaleView()
                }
                .onMapCameraChange(frequency: .onEnd) { ctx in
                    mapCentre = ctx.region.center
                    box = MapBox(ctx.region)
                    updatePaths()
                }
                .onTapGesture { point in
                    guard mode == .destination, destination == .pin,
                          let c = proxy.convert(point, from: .local) else { return }
                    pin = c
                }
            }
            .safeAreaInset(edge: .bottom) { panel }
            .safeAreaInset(edge: .top) { walkBanner }
            .navigationTitle("Pathfinder")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarLeading) { startMenu }
                ToolbarItemGroup(placement: .topBarTrailing) {
                    Button { sheet = .walks } label: { Image(systemName: "point.topleft.down.to.point.bottomright.curvepath") }
                        .accessibilityLabel("Named walks")
                    layersMenu
                    Button { sheet = .settings } label: { Image(systemName: "gearshape") }
                        .accessibilityLabel("Settings")
                }
            }
            .navigationDestination(item: $screen) { s in
                ResultsView(screen: s)
            }
            .sheet(item: $sheet) { s in
                switch s {
                case .settings:
                    SettingsView()
                case .walks:
                    WalkListSheet(walks: model.graph?.walks ?? [], near: startCoordinate ?? mapCentre.map(Coordinate.init)) { w in
                        focus(w)
                    }
                case .place(let p):
                    PlaceSheet(place: p, from: startCoordinate) {
                        sheet = nil
                        go(to: .poi(p))
                    }
                }
            }
            .onChange(of: selectedPlace) {
                guard let id = selectedPlace, let p = model.places.first(where: { $0.id == id }) else { return }
                sheet = .place(p)
                selectedPlace = nil
            }
            .onChange(of: showPaths) { updatePaths() }
            .alert("No walk", isPresented: Binding(get: { errorText != nil }, set: { if !$0 { errorText = nil } })) {
                Button("OK", role: .cancel) {}
            } message: {
                Text(errorText ?? "")
            }
        }
        // On the stack, not the map, so it doesn't clash with the settings sheet.
        .sheet(isPresented: Binding(get: { !acceptedDisclaimer }, set: { _ in })) {
            DisclaimerSheet { acceptedDisclaimer = true }
                .interactiveDismissDisabled()
        }
        .onAppear {
            location.start()
            camera = .userLocation(fallback: .region(sussex))
            if !location.isAllowed && location.authorization != .notDetermined {
                start = .mapCentre
                camera = .region(sussex)
            }
        }
    }

    private var sussex: MKCoordinateRegion {
        MKCoordinateRegion(center: model.regionCentre.cl, span: MKCoordinateSpan(latitudeDelta: 0.3, longitudeDelta: 0.3))
    }

    @MapContentBuilder
    private var layers: some MapContent {
        if showPaths {
            ForEach(pathLines.indices, id: \.self) { i in
                MapPolyline(coordinates: pathLines[i])
                    .stroke(MapStyleKit.footpath.opacity(0.8), style: StrokeStyle(lineWidth: 2, dash: [5, 3]))
            }
        }
        if showWalks {
            ForEach(visibleWalks) { w in
                let lines = model.walkLines[w.id] ?? []
                ForEach(lines.indices, id: \.self) { i in
                    MapPolyline(coordinates: lines[i])
                        .stroke(MapStyleKit.colour(w.network).opacity(focusedWalk == nil || focusedWalk == w ? 0.9 : 0.35),
                                style: StrokeStyle(lineWidth: focusedWalk == w ? 6 : 3.5, lineCap: .round, lineJoin: .round))
                }
            }
        }
        if showPlaces {
            ForEach(visiblePlaces) { p in
                Marker(p.displayName, systemImage: p.placeSymbol, coordinate: p.coordinate.cl)
                    .tint(p.placeTint)
                    .tag(p.id)
            }
        }
    }

    private var visibleWalks: [NamedWalk] {
        guard let box, let walks = model.graph?.walks else { return [] }
        return walks.filter { $0.intersects(minLat: box.minLat, minLon: box.minLon, maxLat: box.maxLat, maxLon: box.maxLon) }
    }

    private var visiblePlaces: [POI] {
        guard let box else { return [] }
        return Array(model.places.lazy.filter { box.contains($0.coordinate) }.prefix(Self.maxPlaces))
    }

    private func updatePaths() {
        guard showPaths, let box, box.latSpan <= Self.pathSpan, let g = model.graph else {
            pathLines = []
            return
        }
        guard let ids = g.pathEdges(minLat: box.minLat, minLon: box.minLon, maxLat: box.maxLat, maxLon: box.maxLon,
                                    limit: Self.maxPathEdges) else {
            pathLines = []
            return
        }
        pathLines = ids.map { g.edgeCoordinates($0, forward: true).map(\.cl) }
    }

    private func focus(_ w: NamedWalk) {
        focusedWalk = w
        showWalks = true
        withAnimation { camera = MapFit.position(for: (model.walkLines[w.id] ?? []).flatMap { $0 }) }
    }

    @ViewBuilder
    private var walkBanner: some View {
        if let w = focusedWalk {
            HStack(spacing: 10) {
                RoundedRectangle(cornerRadius: 2).fill(MapStyleKit.colour(w.network)).frame(width: 5, height: 34)
                VStack(alignment: .leading, spacing: 1) {
                    Text(w.name).font(.subheadline.bold()).lineLimit(1)
                    Text("\(MapStyleKit.label(w.network)) · \(Format.distance(w.lengthMetres)) in the county")
                        .font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                Button { focusedWalk = nil } label: { Image(systemName: "xmark.circle.fill").foregroundStyle(.secondary) }
                    .accessibilityLabel("Stop highlighting")
            }
            .padding(10)
            .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 14))
            .padding(.horizontal)
        }
    }

    private var layersMenu: some View {
        Menu {
            Toggle(isOn: $showWalks) { Label("Named walks", systemImage: "point.topleft.down.to.point.bottomright.curvepath") }
            Toggle(isOn: $showPlaces) { Label("Places", systemImage: "building.columns") }
            Toggle(isOn: $showPaths) { Label("Footpaths (zoom in)", systemImage: "figure.hiking") }
        } label: {
            Image(systemName: "square.3.layers.3d")
        }
        .accessibilityLabel("Map layers")
    }

    private var startMenu: some View {
        Menu {
            Picker("Start from", selection: $start) {
                Label("My location", systemImage: "location.fill").tag(StartChoice.myLocation)
                Label("Map centre", systemImage: "scope").tag(StartChoice.mapCentre)
            }
        } label: {
            Label(start == .myLocation ? "My location" : "Map centre",
                  systemImage: start == .myLocation ? "location.fill" : "scope")
                .labelStyle(.titleAndIcon)
                .font(.subheadline)
        }
    }

    private var panel: some View {
        VStack(spacing: 14) {
            Picker("Kind of walk", selection: $mode) {
                ForEach(WalkMode.allCases) { Text($0.rawValue).tag($0) }
            }
            .pickerStyle(.segmented)

            if mode == .destination {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 8) {
                        ForEach(DestinationChoice.allCases) { d in
                            Button {
                                destination = d
                            } label: {
                                Label(d.label, systemImage: d.symbol)
                                    .font(.subheadline.weight(.medium))
                                    .padding(.horizontal, 12)
                                    .padding(.vertical, 8)
                                    .background(destination == d ? Color.accentColor : Color(.secondarySystemFill),
                                                in: Capsule())
                                    .foregroundStyle(destination == d ? Color.white : Color.primary)
                            }
                            .buttonStyle(.plain)
                        }
                    }
                }
                if destination == .pin {
                    Text(pin == nil ? "Tap the map where you want to end up." : "Tap the map again to move the pin.")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
            }

            VStack(spacing: 4) {
                HStack {
                    Text("About")
                    Text(Format.duration(minutes)).bold().monospacedDigit()
                    Spacer()
                }
                Slider(value: $minutes, in: 20...180, step: 5) { Text("Minutes") }
            }

            Button(action: go) {
                Group {
                    if planning {
                        ProgressView().tint(.white)
                    } else {
                        Text("Go").font(.headline)
                    }
                }
                .frame(maxWidth: .infinity, minHeight: 30)
            }
            .buttonStyle(.borderedProminent)
            .disabled(planning || startCoordinate == nil || (mode == .destination && destination == .pin && pin == nil))

            if start == .myLocation && location.coordinate == nil {
                Text(location.isAllowed ? "Finding your location…" : "Location is off. Starting from the map centre instead works too.")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
        }
        .padding()
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 20))
        .padding(.horizontal)
        .padding(.bottom, 4)
    }

    private var startCoordinate: Coordinate? {
        switch start {
        case .myLocation: return location.coordinate
        case .mapCentre: return mapCentre.map(Coordinate.init)
        }
    }

    private var target: WalkTarget {
        switch mode {
        case .loop: return .loop
        case .destination:
            if let kind = destination.kind { return .kind(kind) }
            return pin.map { WalkTarget.point(Coordinate($0)) } ?? .loop
        }
    }

    private func go() { go(to: target) }

    private func go(to target: WalkTarget) {
        guard let from = startCoordinate else {
            errorText = "Waiting for your location. You can start from the map centre instead (top left)."
            return
        }
        let options = RouterOptions.fromDefaults()
        let minutes = self.minutes
        planning = true
        Task {
            let result = await model.plan(from: from, minutes: minutes, to: target, options: options)
            planning = false
            switch result {
            case .success(let r): screen = PlanScreen(result: r, minutes: minutes, options: options)
            case .failure(let e): errorText = e.localizedDescription
            }
        }
    }
}

struct DisclaimerSheet: View {
    var accept: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("Before you walk").font(.title2.bold())
            Text(Legal.disclaimer)
            Spacer()
            Button(action: accept) {
                Text("I understand").font(.headline).frame(maxWidth: .infinity, minHeight: 30)
            }
            .buttonStyle(.borderedProminent)
        }
        .padding(24)
        .presentationDetents([.medium, .large])
    }
}
