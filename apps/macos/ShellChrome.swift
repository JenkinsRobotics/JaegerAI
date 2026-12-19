import AppKit
import WebKit

/// Thin-shell window chrome: resize bounds and the dark/light canvas colour.
///
/// Colours mirror the locked Jaeger design tokens v1.0.0 (jaeger-tokens.json):
/// color.light.bg "#fcfcfc" and color.dark.bg "#121212". The generated
/// JaegerTokens.swift does not exist yet, so the two canvas values live here.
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

    /// Apply to a freshly created window whose content view is the web view.
    static func apply(to window: NSWindow, webView: WKWebView) {
        window.styleMask.insert(.resizable)
        window.contentMinSize = minimumContentSize
        window.backgroundColor = canvas
        // The web view is the content view; keep it pinned to the content area
        // at every size so narrow windows never clip or letterbox it.
        webView.autoresizingMask = [.width, .height]
        webView.underPageBackgroundColor = canvas
    }
}
