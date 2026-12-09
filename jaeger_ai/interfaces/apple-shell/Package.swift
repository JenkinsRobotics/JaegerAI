// swift-tools-version: 6.0
// Universal multiplatform Apple shell (iOS 18+/26+, iPadOS 18+/26+, macOS 14+/26+, foldable iPhone Duo)
// hosting the unified Jaeger SPA inside WKWebView with zero duplicated business logic.

import PackageDescription

let package = Package(
    name: "AppleShell",
    platforms: [
        .iOS(.v18),
        .macOS(.v14),
    ],
    products: [
        .library(name: "AppleShellCore", targets: ["AppleShellCore"]),
        .executable(name: "AppleShellApp", targets: ["AppleShellApp"]),
    ],
    targets: [
        .target(
            name: "AppleShellCore",
            path: "Sources/AppleShellCore",
            swiftSettings: [.swiftLanguageMode(.v6)]
        ),
        .executableTarget(
            name: "AppleShellApp",
            dependencies: ["AppleShellCore"],
            path: "Sources/AppleShellApp",
            exclude: ["Info.plist"],
            swiftSettings: [.swiftLanguageMode(.v6)]
        ),
        .testTarget(
            name: "AppleShellCoreTests",
            dependencies: ["AppleShellCore"],
            path: "Tests/AppleShellCoreTests",
            swiftSettings: [.swiftLanguageMode(.v6)]
        ),
    ]
)
