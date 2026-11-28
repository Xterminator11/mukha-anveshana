// swift-tools-version:5.9
import PackageDescription
let package = Package(
    name: "Mukha",
    platforms: [.macOS(.v14)],
    targets: [.executableTarget(name: "Mukha", path: "Sources/Mukha")]
)
