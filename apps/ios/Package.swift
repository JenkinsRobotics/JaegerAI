// swift-tools-version: 5.9
// Jaeger iOS / iPadOS thin WKWebView shell.
// The pure core library builds and tests on macOS (`swift test`); the UIKit app
// sources in Sources/JaegerIOSApp are built by Xcode (see project.yml).
import PackageDescription

let package = Package(
    name: "JaegerIOS",
    platforms: [.iOS(.v17), .macOS(.v14)],
    products: [
        .library(name: "JaegerIOSShellCore", targets: ["JaegerIOSShellCore"]),
    ],
    targets: [
        .target(name: "JaegerIOSShellCore", path: "Sources/JaegerIOSShellCore"),
        .testTarget(
            name: "JaegerIOSShellCoreTests",
            dependencies: ["JaegerIOSShellCore"],
            path: "Tests/JaegerIOSShellCoreTests"
        ),
    ]
)
