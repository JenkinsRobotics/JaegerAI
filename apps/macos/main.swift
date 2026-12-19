import AppKit
import OSLog
import WebKit

final class JaegerApp: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate {
    private let gateway: URL
    private let services: LocalServices?
    private var startup: Task<Void, Never>?
    private var retryUntil = Date.distantPast
    private let log = Logger(subsystem: "com.jenkinsrobotics.jaeger.app", category: "window")
    private lazy var companion = CompanionMenu(gateway: gateway) { [weak self] sessionID in
        self?.openChat(sessionID)
    }
    private var statusItem: NSStatusItem?
    private var window: NSWindow?
    private var webView: WKWebView?

    init(gateway: URL) {
        self.gateway = gateway
        self.services = LocalServices(gateway: gateway)
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        if let services {
            retryUntil = Date().addingTimeInterval(30)
            startup = Task.detached { services.start() }
        }
        let statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        let image = NSImage(systemSymbolName: "j.circle.fill", accessibilityDescription: "JaegerAI")
        image?.isTemplate = true
        statusItem.button?.image = image
        statusItem.button?.toolTip = "JaegerAI"
        statusItem.menu = makeStatusMenu(statusItem)
        self.statusItem = statusItem
        if statusItem.button != nil {
            log.notice("JaegerAI menu bar item installed")
        }
        showWindow()
    }

    private func makeStatusMenu(_ statusItem: NSStatusItem) -> NSMenu {
        let menu = NSMenu()
        companion.views.onDashboard = { [weak self] in self?.showPanel("jaeger:activity") }
        companion.onSetup = { [weak self] in self?.showWindow() }
        companion.install(menu, button: statusItem.button)
        for (title, action, key) in [
            ("Open JaegerAI", #selector(showWindow), ""),
            ("Awake Settings and Journal…", #selector(awakeSettings), ""),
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
            ProjectPicker(gateway: gateway).install(in: view)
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
            NotificationCenter.default.addObserver(self, selector: #selector(updateSceneBudget),
                name: NSWindow.didChangeOcclusionStateNotification, object: window)
            NotificationCenter.default.addObserver(self, selector: #selector(updateSceneBudget),
                name: .NSProcessInfoPowerStateDidChange, object: nil)
            view.load(URLRequest(url: gateway))
        }
        NSApp.activate(ignoringOtherApps: true)
        window?.makeKeyAndOrderFront(nil)
    }

    @objc private func awakeSettings() {
        showPanel("jaeger:awake")
    }

    private func openChat(_ sessionID: String?) {
        showPanel("jaeger:menu", action: sessionID == nil ? "new" : "open", sessionID: sessionID ?? "")
    }

    private func showPanel(_ event: String, action: String = "", sessionID: String = "") {
        showWindow()
        guard !companion.needsSetup, let view = webView else { return }
        let arguments = ["eventName": event, "action": action, "sessionId": sessionID]
        Task { @MainActor in
            // On a cold open the workbench may still be mounting. Only retry
            // unhandled navigation. Never interpolate an identifier into script.
            for _ in 0..<24 {
                if let url = view.url, isGateway(url), !view.isLoading {
                    do {
                        let handled = try await view.callAsyncJavaScript(
                            "return !window.dispatchEvent(new CustomEvent(eventName, { cancelable: true, detail: { action, sessionId } }))",
                            arguments: arguments, in: nil, contentWorld: .page)
                        if handled as? Bool == true { return }
                    } catch { break }
                }
                try? await Task.sleep(nanoseconds: 250_000_000)
            }
            NSSound.beep()
            log.error("The local workbench did not acknowledge menu navigation")
        }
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

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard let services else { return .terminateNow }
        retryUntil = .distantPast
        Task { @MainActor in
            await startup?.value
            let failures = await Task.detached { services.stop() }.value
            if !failures.isEmpty {
                log.error("Jaeger services still loaded after Quit: \(failures.joined(separator: ", "))")
            }
            sender.reply(toApplicationShouldTerminate: true)
        }
        return .terminateLater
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

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!,
                 withError error: Error) {
        guard (error as? URLError)?.code == .cannotConnectToHost, Date() < retryUntil else { return }
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { [weak self] in
            guard let self, Date() < self.retryUntil, !webView.isLoading else { return }
            webView.load(URLRequest(url: self.gateway))
        }
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        retryUntil = .distantPast
        updateSceneBudget()
        log.notice("Gateway page loaded at \(self.gateway.absoluteString, privacy: .public)")
    }

    @objc private func updateSceneBudget() {
        guard let view = webView, let url = view.url, isGateway(url),
              ["127.0.0.1", "localhost", "::1", "[::1]"].contains(url.host ?? "") else { return }
        let visible = window?.occlusionState.contains(.visible) == true
        let mode = visible ? (ProcessInfo.processInfo.isLowPowerModeEnabled ? "low-power" : "active") : "hidden"
        view.callAsyncJavaScript("""
            const root = document.documentElement
            if (root.dataset.jaegerSceneBudget !== mode) {
                root.dataset.jaegerSceneBudget = mode
                window.dispatchEvent(new Event('jaeger:scene-budget'))
            }
            """, arguments: ["mode": mode], in: nil, in: .page, completionHandler: nil)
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
