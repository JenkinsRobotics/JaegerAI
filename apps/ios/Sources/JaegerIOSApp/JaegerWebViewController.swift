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
    let gateway: URL
    private(set) var webView: WKWebView!
    private let bridge = JaegerBridge()
    private var scene = SceneState()
    private var retry = StartupRetry()
    private var lastForwarded: String?

    init(gateway: URL) {
        self.gateway = gateway
        super.init(nibName: nil, bundle: nil)
    }

    required init?(coder: NSCoder) { fatalError("init(coder:) is not supported") }

    override func loadView() {
        let root = UIView()
        root.backgroundColor = JaegerShellChrome.background

        let configuration = WKWebViewConfiguration()
        configuration.allowsInlineMediaPlayback = true
        let content = configuration.userContentController
        JaegerBridge.makeUserScripts().forEach(content.addUserScript)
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
        view = root
    }

    override func viewDidLoad() {
        super.viewDidLoad()
        retry.begin(at: Date())
        webView.load(URLRequest(url: gateway))
        registerForTraitChanges([UITraitUserInterfaceStyle.self, UITraitHorizontalSizeClass.self,
                                 UITraitVerticalSizeClass.self]) { (self: Self, _) in
            self.applyChrome()
            self.forwardScene(force: true)
        }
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
        let insets = view.safeAreaInsets
        let safe = EdgeInsetsValue(top: insets.top, left: insets.left, bottom: insets.bottom, right: insets.right)
        if scene.update(width: view.bounds.width, height: view.bounds.height, safeArea: safe) {
            forwardScene(force: false)
        }
    }

    func forwardScene(force: Bool) {
        guard let geometry = scene.geometry, webView.url != nil || bridge.pageReady else { return }
        let payload = BridgeCodec.ScenePayload(
            geometry: geometry,
            safeArea: scene.safeArea,
            appearance: JaegerShellChrome.appearance(for: traitCollection))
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
        if webView.url == nil {
            webView.load(URLRequest(url: gateway))
        } else {
            webView.reload()
        }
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
        let cannotConnect = (error as? URLError)?.code == .cannotConnectToHost
        guard retry.shouldRetry(isCannotConnectToHost: cannotConnect, isLoading: webView.isLoading, at: Date()) else { return }
        DispatchQueue.main.asyncAfter(deadline: .now() + StartupRetry.delay) { [weak self] in
            guard let self,
                  self.retry.shouldRetry(isCannotConnectToHost: true, isLoading: self.webView.isLoading, at: Date())
            else { return }
            self.webView.load(URLRequest(url: self.gateway))
        }
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        retry.finish()
        applyChrome()
        forwardScene(force: true)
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
