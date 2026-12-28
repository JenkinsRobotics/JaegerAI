import AppKit
import WebKit

/// Thin-shell window chrome: native macOS window controls, drag/snap/tiling,
/// resize bounds, and the Jaeger Nexus canvas colour (#0b1018 dark, #eef1f6 light).
enum ShellChrome {
    /// Mac windows resize down to 480 px wide (spec §B desktop rule, P18/P19).
    /// 480×600 keeps the 480×800 and 720×800 checks reachable.
    static let minimumContentSize = NSSize(width: 480, height: 600)

    // Nexus canvas: frontend/nexus/src/app.css #eef1f6 light, #0b1018 dark.
    static let lightCanvas = NSColor(srgbRed: 0xEE / 255, green: 0xF1 / 255, blue: 0xF6 / 255, alpha: 1)
    static let darkCanvas = NSColor(srgbRed: 0x0B / 255, green: 0x10 / 255, blue: 0x18 / 255, alpha: 1)

    /// Resolves per appearance, so the window follows macOS light/dark switches.
    static let canvas = NSColor(name: NSColor.Name("JaegerCanvas")) { appearance in
        resolvedCanvas(for: appearance)
    }

    static func resolvedCanvas(for appearance: NSAppearance) -> NSColor {
        appearance.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua ? darkCanvas : lightCanvas
    }

    /// Apply full native macOS desktop window behavior (traffic-light sizing buttons,
    /// titlebar dragging, macOS Sequoia window snapping/tiling, and full screen).
    static func apply(to window: NSWindow, webView: WKWebView) {
        window.styleMask.formUnion([.titled, .closable, .miniaturizable])
        window.styleMask.insert(.resizable)
        window.collectionBehavior.formUnion([.fullScreenPrimary, .managed])
        // Do not pin the window to dark: follow the system appearance so the frame
        // matches a light Nexus page. The dynamic canvas resolves against it.
        window.appearance = nil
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
        // WKWebView resolves a dynamic under-page colour once, when it is set, so keep
        // it in step with the window appearance instead of assigning the dynamic colour.
        let sync = CanvasSync(window: window, webView: webView)
        sync.refresh()
        sync.observation = window.observe(\.effectiveAppearance, options: [.new]) { [weak sync] _, _ in
            sync?.refresh()
        }
        objc_setAssociatedObject(window, &CanvasSync.key, sync, .OBJC_ASSOCIATION_RETAIN_NONATOMIC)
    }
}

/// Keeps the web view's under-page background on the Nexus canvas for the window's appearance.
private final class CanvasSync: NSObject {
    static var key: UInt8 = 0
    private weak var window: NSWindow?
    private weak var webView: WKWebView?
    var observation: NSKeyValueObservation?

    init(window: NSWindow, webView: WKWebView) {
        self.window = window
        self.webView = webView
    }

    func refresh() {
        guard let window, let webView else { return }
        webView.underPageBackgroundColor = ShellChrome.resolvedCanvas(for: window.effectiveAppearance)
    }
}
