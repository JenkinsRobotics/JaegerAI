import AVFoundation
import UIKit
import WebKit
import JaegerIOSShellCore

/// The whole iOS/iPadOS UI: one full-bleed `WKWebView` loading `frontend/nexus`
/// through the Gateway. No native chat, navigation, menus or tabs.
///
/// The web view is created exactly once (`loadView`) and is never recreated or
/// reloaded on rotation, iPhone Duo fold/unfold, iPad Split View / Slide Over or
/// any other scene resize (§D.3 state preservation). Those changes only forward
/// the new geometry and safe-area insets to the page.
final class JaegerWebViewController: UIViewController, WKNavigationDelegate, WKUIDelegate {
    private(set) var gateway: URL
    private let config: GatewayConfig
    private(set) var webView: WKWebView!
    private let bridge = JaegerBridge()
    private let deviceActions = DeviceActions()
    private var scene = SceneState()
    private var retry = StartupRetry()
    private var lastForwarded: String?
    private weak var connectionAlert: UIAlertController?
    private var lastTermination = Date.distantPast
    private var showingConnectionAlert = false
    private var keyboardObserver: JaegerKeyboardObserver?
    private var networkMonitor: JaegerNetworkMonitor?
    private var micObservation: NSKeyValueObservation?
    private var foregroundObserver: NSObjectProtocol?
    private var cloudObserver: NSObjectProtocol?
    private let liveActivityManager = JaegerLiveActivityManager()
    private let handoffManager = JaegerHandoffManager()
    private var wasOffline = false

    init(gateway: URL, config: GatewayConfig = GatewayConfig()) {
        self.gateway = gateway
        self.config = config
        super.init(nibName: nil, bundle: nil)
    }

    required init?(coder: NSCoder) { fatalError("init(coder:) is not supported") }

    override func loadView() {
        let root = UIView()
        root.backgroundColor = JaegerShellChrome.background

        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .default()
        configuration.applicationNameForUserAgent = "JaegerIOS/" + DeviceAccess.label
        configuration.allowsInlineMediaPlayback = true
        configuration.mediaTypesRequiringUserActionForPlayback = []
        let content = configuration.userContentController
        JaegerBridge.makeUserScripts().forEach(content.addUserScript)
        deviceActions.host = self
        content.addScriptMessageHandler(deviceActions, contentWorld: .page, name: "jaegerDeviceActions")
        content.add(WeakScriptMessageHandler(bridge), name: BridgeCodec.handlerName)

        let webView = WKWebView(frame: root.bounds, configuration: configuration)
        scene.webViewCreated()
        webView.translatesAutoresizingMaskIntoConstraints = false
        webView.navigationDelegate = self
        webView.uiDelegate = self
        webView.isOpaque = false
        webView.backgroundColor = JaegerShellChrome.background
        webView.underPageBackgroundColor = JaegerShellChrome.background
        webView.scrollView.backgroundColor = JaegerShellChrome.background
        webView.scrollView.contentInsetAdjustmentBehavior = .never
        webView.scrollView.automaticallyAdjustsScrollIndicatorInsets = false
        webView.allowsBackForwardNavigationGestures = false

        let refresh = UIRefreshControl()
        refresh.addTarget(self, action: #selector(pullToReload(_:)), for: .valueChanged)
        webView.scrollView.refreshControl = refresh

        let switcherGesture = UILongPressGestureRecognizer(target: self, action: #selector(handleGatewaySwitcherGesture(_:)))
        switcherGesture.numberOfTouchesRequired = 3
        switcherGesture.minimumPressDuration = 0.6
        root.addGestureRecognizer(switcherGesture)

        root.addSubview(webView)
        NSLayoutConstraint.activate([
            webView.topAnchor.constraint(equalTo: root.topAnchor),
            webView.bottomAnchor.constraint(equalTo: root.bottomAnchor),
            webView.leadingAnchor.constraint(equalTo: root.leadingAnchor),
            webView.trailingAnchor.constraint(equalTo: root.trailingAnchor),
        ])
        self.webView = webView
        bridge.webView = webView
        bridge.onReload = { [weak self] in self?.reloadGateway() }
        bridge.onOpenGatewaySwitcher = { [weak self] in self?.presentGatewaySwitcher() }
        bridge.onLiveActivity = { [weak self] action, sessionId, title, step, progress, needsApproval in
            Task { @MainActor in
                self?.liveActivityManager.handle(
                    action: action,
                    sessionId: sessionId,
                    title: title,
                    step: step,
                    progress: progress,
                    needsApproval: needsApproval
                )
            }
        }
        bridge.onHandoff = { [weak self] sessionId, title in
            guard let self else { return }
            Task { @MainActor in
                self.handoffManager.update(sessionId: sessionId, title: title, gateway: self.gateway, responder: self)
            }
        }
        view = root
    }

    override func viewDidLoad() {
        super.viewDidLoad()
        JaegerNotifications.requestAuthorizationIfNeeded()
        keyboardObserver = JaegerKeyboardObserver(hostView: view) { [weak self] height, visible in
            self?.bridge.sendKeyboard(height: height, visible: visible)
        }
        networkMonitor = JaegerNetworkMonitor { [weak self] snap in
            guard let self else { return }
            self.bridge.sendNetwork(snap)
            if !snap.online {
                self.wasOffline = true
            } else if self.wasOffline {
                self.wasOffline = false
                if self.webView.url == nil || self.showingConnectionAlert {
                    self.connectionAlert?.dismiss(animated: false)
                    self.showingConnectionAlert = false
                    self.reloadGateway()
                }
            }
        }
        micObservation = webView.observe(\.microphoneCaptureState, options: [.new]) { _, change in
            if change.newValue == WKMediaCaptureState.none {
                DispatchQueue.main.async { JaegerAudioSession.configure(mode: "idle") }
            }
        }
        foregroundObserver = NotificationCenter.default.addObserver(
            forName: UIApplication.willEnterForegroundNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            self?.deliverPendingSharedCapture()
            self?.syncGatewayFromCloud()
        }
        cloudObserver = NotificationCenter.default.addObserver(
            forName: NSUbiquitousKeyValueStore.didChangeExternallyNotification,
            object: NSUbiquitousKeyValueStore.default,
            queue: .main
        ) { [weak self] _ in
            self?.syncGatewayFromCloud()
        }
        retry.begin(at: Date())
        webView.load(URLRequest(url: gateway))
        registerForTraitChanges([UITraitUserInterfaceStyle.self, UITraitHorizontalSizeClass.self,
                                 UITraitVerticalSizeClass.self]) { (self: Self, _) in
            self.applyChrome()
            self.forwardScene(force: true)
        }
    }

    deinit {
        if let foregroundObserver {
            NotificationCenter.default.removeObserver(foregroundObserver)
        }
        if let cloudObserver {
            NotificationCenter.default.removeObserver(cloudObserver)
        }
    }

    private func syncGatewayFromCloud() {
        if config.pullFromCloud(), let next = try? config.activeGatewayURL(), next != gateway {
            switchGateway(to: next)
        }
    }

    // MARK: iPad Hardware Keyboard Shortcuts

    override var keyCommands: [UIKeyCommand]? {
        [
            UIKeyCommand(title: "Reload Gateway", action: #selector(handleKeyReload), input: "r", modifierFlags: .command),
            UIKeyCommand(title: "Switch Gateway", action: #selector(handleKeyGatewaySwitcher), input: ",", modifierFlags: [.command, .shift]),
            UIKeyCommand(title: "New Chat", action: #selector(handleKeyNewChat), input: "n", modifierFlags: .command),
            UIKeyCommand(title: "Search", action: #selector(handleKeySearch), input: "k", modifierFlags: .command),
        ]
    }

    @objc private func handleKeyReload() { reloadGateway() }
    @objc private func handleKeyGatewaySwitcher() { presentGatewaySwitcher() }
    @objc private func handleKeyNewChat() { bridge.sendIntentAction(action: "new_chat", prompt: nil) }
    @objc private func handleKeySearch() { bridge.sendIntentAction(action: "search", prompt: nil) }

    func receiveShortcut(_ action: String, prompt: String?) {
        bridge.sendIntentAction(action: action, prompt: prompt)
    }

    func handleDeepLink(_ url: URL) {
        guard url.scheme?.lowercased() == "jaeger" else { return }
        let host = (url.host ?? "").lowercased()
        let query = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems ?? []
        let prompt = query.first(where: { $0.name == "prompt" })?.value
        switch host {
        case "connect":
            if let raw = query.first(where: { $0.name == "url" })?.value,
               let server = try? GatewayURL.configuredServer(raw), let host = server.host,
               presentedViewController == nil {
                let prompt = UIAlertController(title: "Switch Gateway?", message: server.absoluteString, preferredStyle: .alert)
                prompt.addAction(UIAlertAction(title: "Cancel", style: .cancel))
                prompt.addAction(UIAlertAction(title: "Connect to " + host, style: .default) { [weak self] _ in
                    if let saved = try? self?.config.saveGateway(raw) { self?.switchGateway(to: saved) }
                })
                present(prompt, animated: true)
            }
        case "review":
            if let sid = query.first(where: { $0.name == "session" })?.value,
               sid.range(of: "^[A-Za-z0-9_-]{1,128}$", options: .regularExpression) != nil {
                bridge.sendIntentAction(action: "review", prompt: sid)
            }
        case "estop":
            guard presentedViewController == nil else { return }
            let alert = UIAlertController(title: "Emergency stop all agents and hardware?", message: nil, preferredStyle: .alert)
            alert.addAction(UIAlertAction(title: "Cancel", style: .cancel))
            alert.addAction(UIAlertAction(title: "Stop all", style: .destructive) { [weak self] _ in
                self?.bridge.sendIntentAction(action: "estop", prompt: nil)
            })
            present(alert, animated: true)
        case "share":
            deliverPendingSharedCapture()
        case "voice":
            // Any application can open a URL scheme. Only a native intent can start hands-free.
            guard presentedViewController == nil else { return }
            let alert = UIAlertController(title: "Start live voice?", message: "Jaeger will use the microphone.", preferredStyle: .alert)
            alert.addAction(UIAlertAction(title: "Cancel", style: .cancel))
            alert.addAction(UIAlertAction(title: "Start", style: .default) { [weak self] _ in
                self?.receiveShortcut("voice", prompt: "ios_lock_widget")
            })
            present(alert, animated: true)
        case "new", "work", "approve", "ask":
            bridge.sendIntentAction(action: host, prompt: prompt)
        default:
            break
        }
    }

    func deliverPendingSharedCapture() {
        guard bridge.pageReady, let page = webView.url, isGateway(page),
              presentedViewController == nil, view.window != nil,
              let capture = JaegerSharedStore.pending() else { return }
        let alert = UIAlertController(title: "Shared with Jaeger", message: "Add to the draft on " + (page.host ?? "") + "?",
                                      preferredStyle: .alert)
        alert.addAction(UIAlertAction(title: "Later", style: .cancel))
        alert.addAction(UIAlertAction(title: "Discard", style: .destructive) { _ in
            if JaegerSharedStore.pending() == capture { _ = JaegerSharedStore.consumeSharedCapture() }
        })
        alert.addAction(UIAlertAction(title: "Add to draft", style: .default) { [weak self] _ in
            guard let self, self.bridge.pageReady, self.isGateway(page), self.webView.url == page,
                  JaegerSharedStore.pending() == capture else { return }
            self.webView.evaluateJavaScript(BridgeCodec.sharePayloadScript(text: capture.text, url: capture.url)) { _, error in
                if error == nil, JaegerSharedStore.pending() == capture { _ = JaegerSharedStore.consumeSharedCapture() }
            }
        })
        present(alert, animated: true)
    }

    override func viewDidLayoutSubviews() {
        super.viewDidLayoutSubviews()
        recordGeometry()
    }

    override func viewSafeAreaInsetsDidChange() {
        super.viewSafeAreaInsetsDidChange()
        recordGeometry()
    }

    override func viewWillTransition(to size: CGSize,
                                     with coordinator: UIViewControllerTransitionCoordinator) {
        super.viewWillTransition(to: size, with: coordinator)
        coordinator.animate(alongsideTransition: nil) { [weak self] _ in
            self?.recordGeometry()
            self?.forwardScene(force: true)
        }
    }

    private func applyChrome() {
        view.backgroundColor = JaegerShellChrome.background
        view.window?.backgroundColor = JaegerShellChrome.background
        webView.backgroundColor = JaegerShellChrome.background
        webView.underPageBackgroundColor = JaegerShellChrome.background
        webView.scrollView.backgroundColor = JaegerShellChrome.background
    }

    private func recordGeometry() {
        let resolved = measuredSafeArea()
        if scene.update(
            width: view.bounds.width,
            height: view.bounds.height,
            safeArea: resolved.insets,
            statusTrailing: resolved.statusTrailing,
            statusIslandBottom: resolved.statusIslandBottom
        ) {
            forwardScene(force: false)
        }
    }

    /// `view.safeAreaInsets` plus the scene status-bar frame in view coordinates.
    /// Duo external displays put the status cluster on the trailing edge; UIKit
    /// often leaves `safeAreaInsets.right` at 0 for that overlay.
    private func measuredSafeArea() -> SafeAreaResolver.Result {
        let insets = view.safeAreaInsets
        let safe = EdgeInsetsValue(
            top: Double(insets.top),
            left: Double(insets.left),
            bottom: Double(insets.bottom),
            right: Double(insets.right)
        )
        guard let window = view.window, let manager = window.windowScene?.statusBarManager else {
            return SafeAreaResolver.resolve(
                viewWidth: view.bounds.width, viewHeight: view.bounds.height, safeArea: safe,
                statusBarHidden: true, statusBarX: 0, statusBarY: 0, statusBarWidth: 0, statusBarHeight: 0)
        }
        // statusBarFrame is in the scene screen's coordinate space.
        let inWindow = window.convert(manager.statusBarFrame, from: nil)
        let local = view.convert(inWindow, from: window)
        return SafeAreaResolver.resolve(
            viewWidth: Double(view.bounds.width),
            viewHeight: Double(view.bounds.height),
            safeArea: safe,
            statusBarHidden: manager.isStatusBarHidden,
            statusBarX: Double(local.origin.x),
            statusBarY: Double(local.origin.y),
            statusBarWidth: Double(local.size.width),
            statusBarHeight: Double(local.size.height)
        )
    }

    func forwardScene(force: Bool) {
        guard let geometry = scene.geometry, webView.url != nil || bridge.pageReady else { return }
        let payload = BridgeCodec.ScenePayload(
            geometry: geometry,
            safeArea: scene.safeArea,
            appearance: JaegerShellChrome.appearance(for: traitCollection),
            statusTrailing: scene.statusTrailing,
            statusIslandBottom: scene.statusIslandBottom)
        let json = BridgeCodec.sceneDetailJSON(payload)
        if !force && json == lastForwarded { return }
        lastForwarded = json
        bridge.sendScene(payload)
    }

    @objc private func pullToReload(_ sender: UIRefreshControl) {
        reloadGateway()
        sender.endRefreshing()
    }

    func reloadGateway() {
        retry.begin(at: Date())
        if !bridge.pageReady || webView.url == nil {
            webView.load(URLRequest(url: gateway))
        } else {
            webView.reload()
        }
    }

    func switchGateway(to next: URL) {
        gateway = next
        lastForwarded = nil
        retry.begin(at: Date())
        webView.load(URLRequest(url: next))
    }

    @objc private func handleGatewaySwitcherGesture(_ recognizer: UILongPressGestureRecognizer) {
        guard recognizer.state == .began else { return }
        presentGatewaySwitcher()
    }

    func presentGatewaySwitcher() {
        guard presentedViewController == nil else { return }
        let modal = GatewayConnectViewController(config: config) { [weak self] next in
            self?.switchGateway(to: next)
        }
        present(modal, animated: true)
    }

    // MARK: Navigation

    private func isGateway(_ url: URL) -> Bool { GatewayURL.isSameOrigin(url, as: gateway) }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = action.request.url else { decisionHandler(.cancel); return }
        if isGateway(url) || url.absoluteString == "about:blank" {
            decisionHandler(.allow)
        } else {
            if ["https", "http", "mailto"].contains(url.scheme?.lowercased() ?? "") {
                UIApplication.shared.open(url)
            }
            decisionHandler(.cancel)
        }
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        guard let url = action.request.url else { return nil }
        if isGateway(url) {
            webView.load(URLRequest(url: url))
        } else if ["https", "http"].contains(url.scheme?.lowercased() ?? "") {
            UIApplication.shared.open(url)
        }
        return nil
    }

    func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
        bridge.navigationStarted()
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!,
                 withError error: Error) {
        let code = (error as? URLError)?.code
        let cannotConnect = code == .cannotConnectToHost || code == .cannotFindHost ||
            code == .networkConnectionLost || code == .notConnectedToInternet
        if retry.shouldRetry(isCannotConnectToHost: cannotConnect, isLoading: webView.isLoading, at: Date()) {
            DispatchQueue.main.asyncAfter(deadline: .now() + StartupRetry.delay) { [weak self] in
                guard let self,
                      self.retry.shouldRetry(isCannotConnectToHost: true, isLoading: self.webView.isLoading, at: Date())
                else { return }
                self.webView.load(URLRequest(url: self.gateway))
            }
            return
        }
        guard code != .cancelled, !showingConnectionAlert, presentedViewController == nil else { return }
        showingConnectionAlert = true
        let alert = UIAlertController(
            title: "Cannot Reach Jaeger Gateway",
            message: "\(gateway.host ?? gateway.absoluteString)\n\n\(error.localizedDescription)\n\nCheck that Tailscale is enabled and your Primary Mac Gateway is running.",
            preferredStyle: .alert
        )
        connectionAlert = alert
        alert.addAction(UIAlertAction(title: "Retry", style: .default) { [weak self] _ in
            self?.showingConnectionAlert = false
            self?.reloadGateway()
        })
        alert.addAction(UIAlertAction(title: "Switch Gateway…", style: .default) { [weak self] _ in
            self?.showingConnectionAlert = false
            self?.presentGatewaySwitcher()
        })
        alert.addAction(UIAlertAction(title: "Dismiss", style: .cancel) { [weak self] _ in
            self?.showingConnectionAlert = false
        })
        present(alert, animated: true)
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        bridge.navigationStarted()
        if Date().timeIntervalSince(lastTermination) < 30 {
            self.webView(webView, didFailProvisionalNavigation: nil, withError: URLError(.cannotLoadFromNetwork))
            return
        }
        lastTermination = Date()
        reloadGateway()
    }

    func forwardCapabilitiesAndNetwork() {
        bridge.sendCapabilities()
        if let snap = networkMonitor?.current {
            bridge.sendNetwork(snap)
        }
        deliverPendingSharedCapture()
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        retry.finish()
        connectionAlert?.dismiss(animated: false)
        showingConnectionAlert = false
        #if DEBUG
        MobileCheck.record(webView, gateway: gateway)
        #endif
        applyChrome()
        forwardScene(force: true)
        forwardCapabilitiesAndNetwork()
    }

    func webView(
        _ webView: WKWebView,
        requestMediaCapturePermissionFor origin: WKSecurityOrigin,
        initiatedByFrame frame: WKFrameInfo,
        type: WKMediaCaptureType,
        decisionHandler: @escaping (WKPermissionDecision) -> Void
    ) {
        let expectedHost = gateway.host?.lowercased()
        let actualHost = origin.host.lowercased()
        guard frame.isMainFrame, expectedHost == actualHost,
              origin.protocol == gateway.scheme, (origin.port == 0 ? (origin.protocol == "https" ? 443 : 80) : origin.port)
                == (gateway.port ?? (gateway.scheme == "https" ? 443 : 80)) else {
            decisionHandler(.deny)
            return
        }

        let needsAudio = (type == .microphone || type == .cameraAndMicrophone)
        let needsVideo = (type == .camera || type == .cameraAndMicrophone)

        let finish: (Bool, Bool) -> Void = { audioOk, videoOk in
            DispatchQueue.main.async {
                if (!needsAudio || audioOk) && (!needsVideo || videoOk) {
                    if needsAudio { JaegerAudioSession.configure(mode: "voice") }
                    decisionHandler(.grant)
                } else {
                    decisionHandler(.deny)
                }
            }
        }

        let checkVideo: (Bool) -> Void = { audioOk in
            guard needsVideo else {
                finish(audioOk, true)
                return
            }
            AVCaptureDevice.requestAccess(for: .video) { videoOk in
                finish(audioOk, videoOk)
            }
        }

        if needsAudio {
            AVAudioApplication.requestRecordPermission { audioOk in
                checkVideo(audioOk)
            }
        } else {
            checkVideo(true)
        }
    }
}

/// Avoids the retain cycle `WKUserContentController` creates by strongly holding handlers.
private final class WeakScriptMessageHandler: NSObject, WKScriptMessageHandler {
    weak var target: WKScriptMessageHandler?
    init(_ target: WKScriptMessageHandler) { self.target = target }
    func userContentController(_ userContentController: WKUserContentController,
                               didReceive message: WKScriptMessage) {
        target?.userContentController(userContentController, didReceive: message)
    }
}
