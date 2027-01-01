// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "ResellClient",
    platforms: [.iOS(.v17), .macOS(.v13)],
    products: [.library(name: "ResellClient", targets: ["ResellClient"])],
    targets: [
        .target(name: "ResellClient"),
        .testTarget(name: "ResellClientTests", dependencies: ["ResellClient"]),
    ]
)
