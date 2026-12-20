import AppKit
import WebKit

/// Thin-shell window chrome: native macOS window controls, drag/snap/tiling,
/// resize bounds, and dark obsidian canvas colour matching Jaeger Nexus (#0b0b18).
enum ShellChrome {
    /// Mac windows resize down to 480 px wide (spec §B desktop rule, P18/P19).
    /// 480×600 keeps the 480×800 and 720×800 checks reachable.
    static let minimumContentSize = NSSize(width: 480, height: 600)

    static let lightCanvas = NSColor(srgbRed: 0xFC / 255, green: 0xFC / 255, blue: 0xFC / 255, alpha: 1)
    static let darkCanvas = NSColor(srgbRed: 0x12 / 255, green: 0x12 / 255, blue: 0x12 / 255, alpha: 1)

    /// Resolves per appearance, so the window follows macOS light/dark switches.
    static let canvas = NSColor(name: NSColor.Name("JaegerCanvas")) { appearance in
        appearance.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua ? darkCanvas : lightCanvas
    }

    /// Apply full native macOS desktop window behavior (traffic-light sizing buttons,
    /// titlebar dragging, macOS Sequoia window snapping/tiling, and full screen).
    static func apply(to window: NSWindow, webView: WKWebView) {
        window.styleMask.formUnion([.titled, .closable, .miniaturizable])
        window.styleMask.insert(.resizable)
        window.collectionBehavior.formUnion([.fullScreenPrimary, .managed])
        window.appearance = NSAppearance(named: .darkAqua)
        window.titlebarAppearsTransparent = true
        window.titleVisibility = .visible
        window.isMovable = true
        window.isMovableByWindowBackground = true
        window.contentMinSize = minimumContentSize
        window.contentMaxSize = NSSize(width: CGFloat.greatestFiniteMagnitude, height: CGFloat.greatestFiniteMagnitude)
        window.backgroundColor = canvas
        window.standardWindowButton(.closeButton)?.isEnabled = true
        window.standardWindowButton(.miniaturizeButton)?.isEnabled = true
        window.standardWindowButton(.zoomButton)?.isEnabled = true
        // Pin the web view to the content area so resizing, tiling, and snapping stay crisp.
        webView.autoresizingMask = [.width, .height]
        webView.underPageBackgroundColor = canvas
    }
}
