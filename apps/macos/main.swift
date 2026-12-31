import AppKit
import OSLog
import WebKit

final class JaegerApp: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate {
    private var gateway: URL
    private let services: LocalServices?
    private var startup: Task<Void, Never>?
    private var retryUntil = Date.distantPast
    private let log = Logger(subsystem: "com.jenkinsrobotics.jaeger.app", category: "window")
    private lazy var companion = CompanionMenu(gateway: gateway, stateDirectory: services?.stateDirectory) { [weak self] sessionID in
        self?.openChat(sessionID)
    }
    private var statusItem: NSStatusItem?
    private var window: NSWindow?
    private var webView: WKWebView?
    private var themeBridge: ThemeBridge?
    private var voiceHotkey: VoiceHotkey?
    private var gatewayStatusMenuItem: NSMenuItem?
    private var gatewayHealthMenuItem: NSMenuItem?
    private var restartGatewayMenuItem: NSMenuItem?
    private var saveCrashReportsMenuItems: [NSMenuItem] = []
    private var autoUpdateMenuItems: [NSMenuItem] = []
    private let crashReporter = CrashReporter()
    private lazy var crashViewer = CrashReportViewer(reporter: crashReporter)
    private let updater = AppUpdater()
    private var healthMonitor: GatewayHealthMonitor?
    private static let iconKey = "JaegerSelectedAppIcon"
    private static let iconChoices: [(title: String, resource: String)] = [
        ("Jenkins Shield (White)", "AppIcon"),
        ("Jenkins Shield (Dark)", "AppIconDark"),
        ("Jenkins Shield (Blue)", "AppIconBlue"),
        ("Ares Spartan (Desert)", "AppIconAresDesert"),
        ("Ares Spartan (Crest)", "AppIconAresCrest"),
    ]

    init(gateway: URL) {
        self.gateway = gateway
        self.services = LocalServices(gateway: gateway)
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        JumpAlerts.shared.start()
        NSApp.setActivationPolicy(.regular)
        crashReporter.installIfEnabled()
        applySavedAppIcon()
        installMainMenu()
        if let services {
            retryUntil = Date().addingTimeInterval(30)
            startup = Task.detached { services.start() }
            startHealthMonitor(services: services)
        }
        if updater.autoCheckEnabled && updater.isConfigured {
            checkForUpdates(interactive: false)
        }
        let statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        let image = NSImage(systemSymbolName: "j.circle.fill", accessibilityDescription: "JaegerAI")
        image?.isTemplate = true
        statusItem.button?.image = image
        statusItem.button?.toolTip = "Jaeger AI"
        statusItem.menu = makeStatusMenu(statusItem)
        self.statusItem = statusItem
        if statusItem.button != nil {
            log.notice("JaegerAI menu bar item installed")
        }
        showWindow()
    }

    private func installMainMenu() {
        let mainMenu = NSMenu()

        // App menu (Jaeger AI)
        let appMenuItem = NSMenuItem()
        let appMenu = NSMenu(title: "Jaeger AI")
        appMenu.addItem(withTitle: "About Jaeger AI", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        let updateItem = appMenu.addItem(withTitle: "Check for Updates…", action: #selector(checkForUpdatesClicked), keyEquivalent: "")
        updateItem.target = self
        let autoUpdateItem = appMenu.addItem(withTitle: "Automatically Check for Updates", action: #selector(toggleAutoUpdates(_:)), keyEquivalent: "")
        autoUpdateItem.target = self
        autoUpdateItem.state = updater.autoCheckEnabled ? .on : .off
        autoUpdateMenuItems.append(autoUpdateItem)
        appMenu.addItem(.separator())
        let crashViewerItem = appMenu.addItem(withTitle: "Crash Reports…", action: #selector(showCrashReports), keyEquivalent: "")
        crashViewerItem.target = self
        let saveCrashItem = appMenu.addItem(withTitle: "Save Crash Reports (Local Only)", action: #selector(toggleCrashReports(_:)), keyEquivalent: "")
        saveCrashItem.target = self
        saveCrashItem.state = crashReporter.isEnabled ? .on : .off
        saveCrashReportsMenuItems.append(saveCrashItem)
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Hide Jaeger AI", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        let hideOthers = appMenu.addItem(withTitle: "Hide Others", action: #selector(NSApplication.hideOtherApplications(_:)), keyEquivalent: "h")
        hideOthers.keyEquivalentModifierMask = [.command, .option]
        appMenu.addItem(withTitle: "Show All", action: #selector(NSApplication.unhideAllApplications(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Quit Desktop Interface", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appMenuItem.submenu = appMenu
        mainMenu.addItem(appMenuItem)

        // File menu
        let fileMenuItem = NSMenuItem()
        let fileMenu = NSMenu(title: "File")
        let openItem = fileMenu.addItem(withTitle: "Show Jaeger AI Window", action: #selector(showWindow), keyEquivalent: "0")
        openItem.target = self
        let switchItem = fileMenu.addItem(withTitle: "Connect to Self-Hosted Gateway…", action: #selector(connectGateway), keyEquivalent: "G")
        switchItem.keyEquivalentModifierMask = [.command, .shift]
        switchItem.target = self
        let browserItem = fileMenu.addItem(withTitle: "Open in Browser", action: #selector(openBrowser), keyEquivalent: "o")
        browserItem.target = self
        fileMenu.addItem(.separator())
        fileMenu.addItem(withTitle: "Close Window", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        fileMenuItem.submenu = fileMenu
        mainMenu.addItem(fileMenuItem)

        // Edit menu (enables native Cmd+C/V/X/A/Z in WKWebView)
        let editMenuItem = NSMenuItem()
        let editMenu = NSMenu(title: "Edit")
        editMenu.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        let redo = editMenu.addItem(withTitle: "Redo", action: Selector(("redo:")), keyEquivalent: "Z")
        redo.keyEquivalentModifierMask = [.command, .shift]
        editMenu.addItem(.separator())
        editMenu.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editMenuItem.submenu = editMenu
        mainMenu.addItem(editMenuItem)

        // View menu
        let viewMenuItem = NSMenuItem()
        let viewMenu = NSMenu(title: "View")
        let reloadItem = viewMenu.addItem(withTitle: "Reload", action: #selector(reloadWindow), keyEquivalent: "r")
        reloadItem.target = self
        viewMenu.addItem(.separator())
        let fsItem = viewMenu.addItem(withTitle: "Enter Full Screen", action: #selector(NSWindow.toggleFullScreen(_:)), keyEquivalent: "f")
        fsItem.keyEquivalentModifierMask = [.command, .control]
        viewMenuItem.submenu = viewMenu
        mainMenu.addItem(viewMenuItem)

        // Window menu (required for macOS Sequoia Move & Resize / Tile snapping + green button menu)
        let windowMenuItem = NSMenuItem()
        let windowMenu = NSMenu(title: "Window")
        windowMenu.addItem(withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        windowMenu.addItem(withTitle: "Zoom", action: #selector(NSWindow.performZoom(_:)), keyEquivalent: "")
        windowMenu.addItem(.separator())
        windowMenu.addItem(withTitle: "Bring All to Front", action: #selector(NSApplication.arrangeInFront(_:)), keyEquivalent: "")
        windowMenuItem.submenu = windowMenu
        mainMenu.addItem(windowMenuItem)

        NSApp.mainMenu = mainMenu
        NSApp.windowsMenu = windowMenu
    }

    private func makeStatusMenu(_ statusItem: NSStatusItem) -> NSMenu {
        let menu = NSMenu()
        companion.views.onDashboard = { [weak self] in self?.showPanel("jaeger:activity") }
        companion.onSetup = { [weak self] in self?.showWindow() }
        companion.install(menu, button: statusItem.button)
        menu.addItem(VoiceMenuItem.make(target: self, action: #selector(talkToJaegerFromMenu)))
        if voiceHotkey == nil {
            let hk = VoiceHotkey { [weak self] in self?.openVoiceDoor("mac_hotkey") }
            hk.register()
            self.voiceHotkey = hk
        }
        let gwInfo = NSMenuItem(title: "Gateway: \(GatewayConfig.displayHost(for: gateway))", action: nil, keyEquivalent: "")
        gwInfo.isEnabled = false
        menu.addItem(gwInfo)
        self.gatewayStatusMenuItem = gwInfo
        let healthItem = NSMenuItem(
            title: services != nil ? GatewayHealthState.starting.menuTitle : "Health: Remote",
            action: nil,
            keyEquivalent: ""
        )
        healthItem.isEnabled = false
        if services != nil {
            healthItem.image = NSImage(systemSymbolName: GatewayHealthState.starting.symbolName, accessibilityDescription: "Gateway Health")
        }
        menu.addItem(healthItem)
        self.gatewayHealthMenuItem = healthItem
        let restartItem = menu.addItem(withTitle: "Restart Gateway", action: #selector(restartGatewayClicked), keyEquivalent: "")
        restartItem.target = self
        restartItem.isEnabled = (services != nil)
        self.restartGatewayMenuItem = restartItem
        menu.addItem(.separator())
        for (title, action, key) in [
            ("Open JaegerAI", #selector(showWindow), ""),
            ("Connect to Self-Hosted Gateway…", #selector(connectGateway), ""),
            ("Settings…", #selector(awakeSettings), ""),
            ("Crash Reports…", #selector(showCrashReports), ""),
            ("Check for Updates…", #selector(checkForUpdatesClicked), ""),
            ("Open in Browser", #selector(openBrowser), ""),
            ("Reload", #selector(reloadWindow), "r"),
        ] {
            let item = menu.addItem(withTitle: title, action: action, keyEquivalent: key)
            item.target = self
        }
        let iconMenuItem = NSMenuItem(title: "App Icon", action: nil, keyEquivalent: "")
        iconMenuItem.submenu = makeIconSubmenu()
        menu.addItem(iconMenuItem)
        menu.addItem(.separator())
        if services != nil {
            let shutdown = menu.addItem(withTitle: "Shut Down Local Services…", action: #selector(confirmShutdown), keyEquivalent: "")
            shutdown.target = self
        }
        menu.addItem(withTitle: "Quit Desktop Interface", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        return menu
    }

    @objc private func showWindow() {
        if window == nil {
            let view = WKWebView(frame: .zero)
            ProjectPicker(gateway: gateway, stateDirectory: services?.stateDirectory).install(in: view)
            MailAuthBridge(gateway: gateway, stateDirectory: services?.stateDirectory).install(in: view)
            view.navigationDelegate = self
            view.uiDelegate = self
            if #available(macOS 13.3, *) {
                #if DEBUG
                view.isInspectable = true
                #else
                view.isInspectable = false
                #endif
            }
            let window = NSWindow(
                contentRect: NSRect(x: 0, y: 0, width: 1440, height: 900),
                styleMask: [.titled, .closable, .miniaturizable, .resizable],
                backing: .buffered, defer: false
            )
            window.title = windowTitle(for: gateway)
            window.isReleasedWhenClosed = false
            window.contentView = view
            ShellChrome.apply(to: window, webView: view)
            let bridge = ThemeBridge(gateway: gateway)
            bridge.install(in: view, window: window)
            themeBridge = bridge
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
            // On a cold open the Nexus page may still be mounting. Only retry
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
            log.error("The Nexus page did not acknowledge menu navigation")
        }
    }

    private func makeIconSubmenu() -> NSMenu {
        let sub = NSMenu(title: "App Icon")
        let selected = UserDefaults.standard.string(forKey: Self.iconKey) ?? "AppIcon"
        for choice in Self.iconChoices {
            let item = sub.addItem(withTitle: choice.title, action: #selector(selectAppIcon(_:)), keyEquivalent: "")
            item.target = self
            item.representedObject = choice.resource
            item.state = (choice.resource == selected) ? .on : .off
        }
        return sub
    }

    private func applySavedAppIcon() {
        let selected = UserDefaults.standard.string(forKey: Self.iconKey) ?? "AppIcon"
        if let url = Bundle.main.url(forResource: selected, withExtension: "png", subdirectory: "Icons"),
           let img = NSImage(contentsOf: url) {
            NSApp.applicationIconImage = img
        } else if let appIcon = Bundle.main.image(forResource: NSImage.Name("AppIcon")) {
            NSApp.applicationIconImage = appIcon
        }
    }

    @objc private func selectAppIcon(_ sender: NSMenuItem) {
        guard let resource = sender.representedObject as? String else { return }
        UserDefaults.standard.set(resource, forKey: Self.iconKey)
        applySavedAppIcon()
        if let menu = sender.menu {
            for item in menu.items {
                item.state = ((item.representedObject as? String) == resource) ? .on : .off
            }
        }
    }

    private func windowTitle(for url: URL) -> String {
        GatewayConfig.isLoopback(url) ? "Jaeger AI" : "Jaeger AI — \(GatewayConfig.displayHost(for: url))"
    }

    @objc private func connectGateway() {
        guard let next = GatewayConfig.promptForGateway(current: gateway, parentWindow: window) else { return }
        switchGateway(to: next)
    }

    private func switchGateway(to next: URL) {
        gateway = next
        themeBridge?.gateway = next
        retryUntil = Date().addingTimeInterval(10)
        window?.title = windowTitle(for: next)
        gatewayStatusMenuItem?.title = "Gateway: \(GatewayConfig.displayHost(for: next))"
        statusItem?.button?.toolTip = windowTitle(for: next)
        showWindow()
        webView?.load(URLRequest(url: next))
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

    private func startHealthMonitor(services: LocalServices) {
        guard GatewayConfig.isLoopback(gateway) else { return }
        healthMonitor?.stop()
        let monitor = GatewayHealthMonitor(
            gateway: gateway,
            restartGateway: { services.start() },
            onStateChange: { [weak self] state in
                DispatchQueue.main.async {
                    self?.applyHealthState(state)
                }
            }
        )
        healthMonitor = monitor
        monitor.start()
    }

    private func applyHealthState(_ state: GatewayHealthState) {
        gatewayHealthMenuItem?.title = state.menuTitle
        gatewayHealthMenuItem?.image = NSImage(
            systemSymbolName: state.symbolName,
            accessibilityDescription: state.menuTitle
        )
        statusItem?.button?.toolTip = "\(windowTitle(for: gateway)) — \(state.menuTitle)"
    }

    @objc private func restartGatewayClicked() {
        guard let monitor = healthMonitor else { return }
        retryUntil = Date().addingTimeInterval(30)
        monitor.manualRestart()
    }

    @objc private func showCrashReports() {
        crashViewer.show()
    }

    @objc private func toggleCrashReports(_ sender: NSMenuItem) {
        let next = !crashReporter.isEnabled
        crashReporter.isEnabled = next
        for item in saveCrashReportsMenuItems {
            item.state = next ? .on : .off
        }
    }

    @objc private func toggleAutoUpdates(_ sender: NSMenuItem) {
        let next = !updater.autoCheckEnabled
        updater.autoCheckEnabled = next
        for item in autoUpdateMenuItems {
            item.state = next ? .on : .off
        }
    }

    @objc private func checkForUpdatesClicked() {
        checkForUpdates(interactive: true)
    }

    private func checkForUpdates(interactive: Bool) {
        guard updater.isConfigured else {
            if interactive {
                let alert = NSAlert()
                alert.messageText = "Updates Not Configured"
                alert.informativeText = "No update feed (SUFeedURL) or Ed25519 signing key (SUPublicEDKey) is configured in this build."
                alert.alertStyle = .informational
                alert.addButton(withTitle: "OK")
                alert.runModal()
            }
            return
        }
        Task { @MainActor in
            do {
                let result = try await updater.fetchAndCheck()
                switch result {
                case .updateAvailable(let item):
                    let alert = NSAlert()
                    alert.messageText = "Jaeger AI \(item.shortVersion) Available"
                    alert.informativeText = "\(item.releaseNotes.isEmpty ? "A newer release is available." : item.releaseNotes)\n\nJaeger AI will download it and verify its Ed25519 signature before showing it. It will not replace itself automatically."
                    alert.alertStyle = .informational
                    alert.addButton(withTitle: "Download and Verify…")
                    alert.addButton(withTitle: "Later")
                    if alert.runModal() == .alertFirstButtonReturn {
                        await downloadAndReveal(item)
                    }
                case .upToDate(let current, _):
                    if interactive {
                        let alert = NSAlert()
                        alert.messageText = "Jaeger AI is Up to Date"
                        alert.informativeText = "You are running version \(current)."
                        alert.alertStyle = .informational
                        alert.addButton(withTitle: "OK")
                        alert.runModal()
                    }
                }
            } catch {
                log.error("Update check failed: \(error.localizedDescription, privacy: .public)")
                if interactive {
                    let alert = NSAlert()
                    alert.messageText = "Update Check Failed"
                    alert.informativeText = error.localizedDescription
                    alert.alertStyle = .warning
                    alert.addButton(withTitle: "OK")
                    alert.runModal()
                }
            }
        }
    }

    /// Download the confirmed update, verify length and Ed25519 signature, and only
    /// then reveal the verified archive in Finder. Fails closed with an alert.
    private func downloadAndReveal(_ item: AppcastItem) async {
        do {
            let verified = try await updater.downloadAndVerify(item: item)
            log.notice("Verified update archive at \(verified.path, privacy: .public)")
            NSWorkspace.shared.activateFileViewerSelecting([verified])
        } catch {
            log.error("Update download or verification failed: \(error.localizedDescription, privacy: .public)")
            let alert = NSAlert()
            alert.messageText = "Update Verification Failed"
            alert.informativeText = "\(error.localizedDescription)\n\nThe download was discarded and nothing was installed."
            alert.alertStyle = .warning
            alert.addButton(withTitle: "OK")
            alert.runModal()
        }
    }

    private var shutdownRequested = false

    @objc private func confirmShutdown() {
        guard services != nil, !shutdownRequested else { return }
        let alert = NSAlert()
        alert.alertStyle = .warning
        alert.messageText = "Stop local JaegerAI services and quit?"
        alert.informativeText = "Active assignments may be interrupted and other clients disconnected. To keep services running, cancel and choose Quit Desktop Interface instead."
        alert.addButton(withTitle: "Cancel").keyEquivalent = "\r"
        alert.addButton(withTitle: "Stop Services and Quit").keyEquivalent = ""
        guard alert.runModal() == .alertSecondButtonReturn else { return }
        shutdownRequested = true
        NSApp.terminate(nil)
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        healthMonitor?.stop()
        guard shutdownRequested, let services else { return .terminateNow }
        retryUntil = .distantPast
        Task { @MainActor in
            await startup?.value
            let failures = await Task.detached { services.stop() }.value
            if !failures.isEmpty {
                log.error("Jaeger services still loaded after shutdown request: \(failures.joined(separator: ", "))")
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

    @objc private func talkToJaegerFromMenu() {
        openVoiceDoor("mac_menubar")
    }

    private func openVoiceDoor(_ door: String) {
        showWindow()
        webView?.callAsyncJavaScript(
            "window.dispatchEvent(new CustomEvent('jaeger:mac-open-voice', { cancelable: true, detail: { door } }))",
            arguments: ["door": door],
            in: nil,
            in: .page,
            completionHandler: nil
        )
    }

    @available(macOS 12.0, *)
    func webView(
        _ webView: WKWebView,
        requestMediaCapturePermissionFor origin: WKSecurityOrigin,
        initiatedByFrame frame: WKFrameInfo,
        type: WKMediaCaptureType,
        decisionHandler: @escaping (WKPermissionDecision) -> Void
    ) {
        guard type == .microphone,
              let originURL = URL(string: "\(origin.protocol)://\(origin.host)\(origin.port > 0 ? ":\(origin.port)" : "")"),
              isGateway(originURL) else {
            decisionHandler(.deny)
            return
        }
        decisionHandler(.grant)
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
        let code = (error as? URLError)?.code
        if code == .cannotConnectToHost, Date() < retryUntil {
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { [weak self] in
                guard let self, Date() < self.retryUntil, !webView.isLoading else { return }
                webView.load(URLRequest(url: self.gateway))
            }
            return
        }
        guard code != .cancelled, !GatewayConfig.isLoopback(gateway) else { return }
        let alert = NSAlert()
        alert.messageText = "Cannot Reach Jaeger Gateway"
        alert.informativeText = "\(gateway.absoluteString)\n\n\(error.localizedDescription)\n\nCheck that Tailscale is connected and the Gateway is running."
        alert.alertStyle = .warning
        alert.addButton(withTitle: "Retry")
        alert.addButton(withTitle: "Switch Gateway…")
        alert.addButton(withTitle: "Dismiss")
        let response = alert.runModal()
        if response == .alertFirstButtonReturn {
            reloadWindow()
        } else if response == .alertSecondButtonReturn {
            connectGateway()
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

if CommandLine.arguments.contains("--check-mail-automation") {
    let script = NSAppleScript(source: """
        tell application id "com.apple.mail"
            return {count of accounts, count of messages of inbox, unread count of inbox}
        end tell
        """)!
    var error: NSDictionary?
    let result = script.executeAndReturnError(&error)
    let values = result.numberOfItems > 0 ? (1...3).compactMap { result.atIndex($0)?.int32Value } : []
    if values.count != 3 {
        let code = (error?[NSAppleScript.errorNumber] as? NSNumber)?.intValue ?? -1
        FileHandle.standardOutput.write(Data("{\"ok\":false,\"error_code\":\(code)}\n".utf8))
        exit(1)
    }
    FileHandle.standardOutput.write(Data("{\"ok\":true,\"accounts\":\(values[0]),\"inbox\":\(values[1]),\"unread\":\(values[2])}\n".utf8))
    exit(0)
}

guard let gateway = GatewayConfig.activeGatewayURL() else {
    fatalError("JaegerAI needs a valid Gateway URL.")
}
let app = NSApplication.shared
let delegate = JaegerApp(gateway: gateway)
app.delegate = delegate
app.run()
