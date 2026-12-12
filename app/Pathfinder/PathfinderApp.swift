import SwiftUI

@main
struct PathfinderApp: App {
    @State private var model = AppModel()
    @State private var location = LocationService()

    var body: some Scene {
        WindowGroup {
            RootView()
                .environment(model)
                .environment(location)
                .task { await model.loadPack() }
        }
    }
}

struct RootView: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        switch model.pack {
        case .loading:
            ProgressView("Loading East Sussex…")
        case .missing:
            ContentUnavailableView("No region pack",
                                   systemImage: "map",
                                   description: Text("Build it with the pipeline, then run app/scripts/install-pack.sh and build again."))
        case .failed(let message):
            ContentUnavailableView("Region pack could not be read", systemImage: "exclamationmark.triangle",
                                   description: Text(message))
        case .ready:
            HomeView()
        }
    }
}
