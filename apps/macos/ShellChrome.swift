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

    /// Nexus in-app theme, posted as { "theme": "dark" | "light" | "system" }.
    enum NexusTheme: String {
        case dark, light, system
    }

    /// Accepts only a one-key dictionary whose theme is dark, light, or system.
    static func parseTheme(_ body: Any) -> NexusTheme? {
        guard let dict = body as? [String: Any], dict.count == 1,
              let raw = dict["theme"] as? String else { return nil }
        return NexusTheme(rawValue: raw)
    }

    /// Main frame and the loaded gateway origin only. Port 0 means the scheme default.
    static func acceptsThemeMessage(
        isMainFrame: Bool,
        originProtocol: String,
        originHost: String,
        originPort: Int,
        gateway: URL
    ) -> Bool {
        guard isMainFrame,
              let scheme = gateway.scheme?.lowercased(),
              let host = gateway.host?.lowercased() else { return false }
        let expectedPort = gateway.port ?? (scheme == "https" ? 443 : 80)
        let normalized = originPort == 0 ? (originProtocol.lowercased() == "https" ? 443 : 80) : originPort
        return originProtocol.lowercased() == scheme
            && originHost.lowercased() == host
            && normalized == expectedPort
    }

    /// Applies a Nexus theme to the native frame.
    /// dark and light pin the window appearance and both canvas colours.
    /// system clears the pin so the window follows macOS and the existing KVO sync.
    /// Unknown strings are ignored and return false.
    @discardableResult
    static func applyTheme(_ theme: String, to window: NSWindow, webView: WKWebView) -> Bool {
        guard let parsed = NexusTheme(rawValue: theme) else { return false }
        switch parsed {
        case .dark:
            window.appearance = NSAppearance(named: .darkAqua)
            window.backgroundColor = darkCanvas
            webView.underPageBackgroundColor = darkCanvas
        case .light:
            window.appearance = NSAppearance(named: .aqua)
            window.backgroundColor = lightCanvas
            webView.underPageBackgroundColor = lightCanvas
        case .system:
            window.appearance = nil
            window.backgroundColor = canvas
            refreshUnderPage(window: window, webView: webView)
        }
        return true
    }

    private static func refreshUnderPage(window: NSWindow, webView: WKWebView) {
        if let sync = objc_getAssociatedObject(window, &CanvasSync.key) as? CanvasSync {
            sync.refresh()
        } else {
            webView.underPageBackgroundColor = resolvedCanvas(for: window.effectiveAppearance)
        }
    }
}

/// Receives window.webkit.messageHandlers.jaegerTheme.postMessage({ theme }).
/// The user content controller retains the weak wrapper; the app retains this bridge.
@MainActor
final class ThemeBridge: NSObject, WKScriptMessageHandler {
    var gateway: URL
    private weak var window: NSWindow?

    init(gateway: URL) {
        self.gateway = gateway
    }

    func install(in view: WKWebView, window: NSWindow) {
        self.window = window
        let controller = view.configuration.userContentController
        controller.removeScriptMessageHandler(forName: "jaegerTheme", contentWorld: .page)
        controller.add(WeakThemeHandler(self), contentWorld: .page, name: "jaegerTheme")
    }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        let origin = message.frameInfo.securityOrigin
        guard let view = message.webView, let window = view.window ?? window,
              ShellChrome.acceptsThemeMessage(
                isMainFrame: message.frameInfo.isMainFrame,
                originProtocol: origin.protocol,
                originHost: origin.host,
                originPort: origin.port,
                gateway: gateway
              ),
              let current = view.url,
              ShellChrome.acceptsThemeMessage(
                isMainFrame: true,
                originProtocol: current.scheme ?? "",
                originHost: current.host ?? "",
                originPort: current.port ?? 0,
                gateway: gateway
              ),
              let theme = ShellChrome.parseTheme(message.body) else { return }
        ShellChrome.applyTheme(theme.rawValue, to: window, webView: view)
    }
}

/// Breaks the retain cycle from WKUserContentController to the script handler.
private final class WeakThemeHandler: NSObject, WKScriptMessageHandler {
    weak var target: WKScriptMessageHandler?

    init(_ target: WKScriptMessageHandler) {
        self.target = target
    }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        target?.userContentController(userContentController, didReceive: message)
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
