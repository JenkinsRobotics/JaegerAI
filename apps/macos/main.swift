import AppKit
import OSLog
import WebKit

final class JaegerApp: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate {
    private let gateway: URL
    private let log = Logger(subsystem: "com.jenkinsrobotics.jaeger.app", category: "window")
    private var statusItem: NSStatusItem?
    private var window: NSWindow?
    private var webView: WKWebView?

    init(gateway: URL) {
        self.gateway = gateway
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        let image = NSImage(systemSymbolName: "j.circle.fill", accessibilityDescription: "JaegerAI")
        image?.isTemplate = true
        statusItem.button?.image = image
        statusItem.button?.toolTip = "JaegerAI"
        statusItem.menu = makeStatusMenu()
        self.statusItem = statusItem
        if statusItem.button != nil {
            log.notice("JaegerAI menu bar item installed")
        }
        showWindow()
    }

    private func makeStatusMenu() -> NSMenu {
        let menu = NSMenu()
        for (title, action, key) in [
            ("Open JaegerAI", #selector(showWindow), ""),
            ("Open in Browser", #selector(openBrowser), ""),
            ("Reload", #selector(reloadWindow), "r"),
        ] {
            let item = menu.addItem(withTitle: title, action: action, keyEquivalent: key)
            item.target = self
        }
        menu.addItem(.separator())
        menu.addItem(withTitle: "Quit JaegerAI", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        return menu
    }

    @objc private func showWindow() {
        if window == nil {
            let view = WKWebView(frame: .zero)
            view.navigationDelegate = self
            view.uiDelegate = self
            if #available(macOS 13.3, *) {
                view.isInspectable = true
            }
            let window = NSWindow(
                contentRect: NSRect(x: 0, y: 0, width: 1380, height: 900),
                styleMask: [.titled, .closable, .miniaturizable, .resizable],
                backing: .buffered, defer: false
            )
            window.title = "JaegerAI"
            window.isReleasedWhenClosed = false
            window.minSize = NSSize(width: 480, height: 420)
            window.contentView = view
            window.center()
            window.setFrameAutosaveName("JaegerAI")
            self.window = window
            self.webView = view
            view.load(URLRequest(url: gateway))
        }
        NSApp.activate(ignoringOtherApps: true)
        window?.makeKeyAndOrderFront(nil)
    }

    @objc private func openBrowser() {
        NSWorkspace.shared.open(webView?.url ?? gateway)
    }

    @objc private func reloadWindow() {
        showWindow()
        if webView?.reloadFromOrigin() == nil {
            webView?.load(URLRequest(url: gateway))
        }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        false
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows: Bool) -> Bool {
        showWindow()
        return false
    }

    private func isGateway(_ url: URL) -> Bool {
        url.scheme == gateway.scheme && url.host == gateway.host && url.port == gateway.port
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = action.request.url else { decisionHandler(.cancel); return }
        if isGateway(url) || url.absoluteString == "about:blank" {
            decisionHandler(.allow)
            return
        }
        if action.navigationType == .linkActivated,
           action.targetFrame?.isMainFrame != false,
           ["https", "http"].contains(url.scheme) {
            NSWorkspace.shared.open(url)
        }
        decisionHandler(.cancel)
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        guard let url = action.request.url else { return nil }
        if isGateway(url) {
            webView.load(action.request)
        } else if ["https", "http"].contains(url.scheme) {
            NSWorkspace.shared.open(url)
        }
        return nil
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        log.notice("Gateway page loaded at \(self.gateway.absoluteString, privacy: .public)")
    }
}

guard let rawURL = Bundle.main.object(forInfoDictionaryKey: "JaegerGatewayURL") as? String,
      let gateway = URL(string: rawURL),
      ["http", "https"].contains(gateway.scheme),
      gateway.host != nil, gateway.user == nil, gateway.password == nil else {
    fatalError("JaegerAI needs a valid Gateway URL.")
}
let app = NSApplication.shared
let delegate = JaegerApp(gateway: gateway)
app.delegate = delegate
app.run()
