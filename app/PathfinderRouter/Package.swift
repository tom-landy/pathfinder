// swift-tools-version:6.0
// The on-device router. No UI code here, so it builds and tests on its own (swift test), on a Mac or on Linux.
import PackageDescription

let package = Package(
    name: "PathfinderRouter",
    platforms: [.iOS(.v17), .macOS(.v14)],
    products: [
        .library(name: "PathfinderRouter", targets: ["PathfinderRouter"]),
    ],
    targets: [
        // SQLite ships with iOS and macOS. On Linux it needs libsqlite3-dev.
        .systemLibrary(name: "CSQLite", path: "Sources/CSQLite", providers: [.apt(["libsqlite3-dev"])]),
        .target(name: "PathfinderRouter", dependencies: ["CSQLite"]),
        .testTarget(name: "PathfinderRouterTests", dependencies: ["PathfinderRouter"]),
        // Command-line tool for checking routes: swift run route <pack> <lat> <lon> <minutes> [kind]
        .executableTarget(name: "route", dependencies: ["PathfinderRouter"]),
    ]
)
