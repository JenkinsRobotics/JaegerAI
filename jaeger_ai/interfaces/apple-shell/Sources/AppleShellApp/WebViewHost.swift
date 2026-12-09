import AppleShellCore
import SwiftUI
import WebKit

@MainActor
final class WebViewBridgeCoordinator: NSObject, WKScriptMessageHandler, WKNavigationDelegate {
    private weak var coordinator: ShellAppCoordinator?
    weak var webView: WKWebView?
    private var lastLoadedURL: URL?
    private var lastReloadToken: UUID?

    init(coordinator: ShellAppCoordinator) {
        self.coordinator = coordinator
    }

    func loadIfNeeded(_ url: URL, reloadToken: UUID, into webView: WKWebView) {
        guard lastLoadedURL != url || lastReloadToken != reloadToken else { return }
        lastLoadedURL = url
        lastReloadToken = reloadToken
        webView.load(URLRequest(url: url))
    }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.name == BridgeScriptFactory.handlerName else { return }
        let origin = message.frameInfo.securityOrigin
        let frame = BridgeFrameOrigin(
            isMainFrame: message.frameInfo.isMainFrame,
            scheme: origin.protocol,
            host: origin.host,
            port: origin.port
        )
        guard BridgeOriginPolicy.accepts(frame, activeEndpoint: coordinator?.activeEndpoint) else {
            return
        }

        switch BridgeIncomingMessage.parse(body: message.body) {
        case .failure(let err):
            if let dict = message.body as? [String: Any], let id = dict["id"] as? String {
                evaluateReply(id: id, ok: false, result: nil, error: String(describing: err))
            }
        case .success(let parsed):
            guard let coordinator else {
                evaluateReply(id: parsed.id, ok: false, result: nil, error: "no_coordinator")
                return
            }
            coordinator.handleBridgeMessage(parsed) { [weak self] ok, result, error in
                self?.evaluateReply(id: parsed.id, ok: ok, result: result, error: error)
            }
        }
    }

    func webView(
        _ webView: WKWebView,
        decidePolicyFor navigationAction: WKNavigationAction,
        decisionHandler: @escaping @MainActor @Sendable (WKNavigationActionPolicy) -> Void
    ) {
        let isMainFrame = navigationAction.targetFrame?.isMainFrame ?? true
        let decision = BridgeOriginPolicy.navigationDecision(
            for: navigationAction.request.url,
            activeEndpoint: coordinator?.activeEndpoint,
            isMainFrame: isMainFrame
        )
        switch decision {
        case .allow:
            decisionHandler(.allow)
        case .openExternally:
            if let url = navigationAction.request.url,
               navigationAction.navigationType == .linkActivated || isMainFrame {
                openExternalURL(url)
            }
            decisionHandler(.cancel)
        case .cancel:
            decisionHandler(.cancel)
        }
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        coordinator?.reportNavigationLoadSucceeded()
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        handleNavigationFailure(error)
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        handleNavigationFailure(error)
    }

    private func handleNavigationFailure(_ error: Error) {
        let nsError = error as NSError
        if nsError.domain == NSURLErrorDomain && nsError.code == NSURLErrorCancelled {
            return
        }
        coordinator?.reportNavigationError(nsError.localizedDescription)
    }

    private func openExternalURL(_ url: URL) {
        #if os(iOS)
        UIApplication.shared.open(url)
        #elseif os(macOS)
        NSWorkspace.shared.open(url)
        #endif
    }

    private func evaluateReply(id: String, ok: Bool, result: Any?, error: String?) {
        guard let js = BridgeScriptFactory.replyJS(id: id, ok: ok, resultObject: result, error: error) else { return }
        webView?.evaluateJavaScript(js, completionHandler: nil)
    }

    func makeConfiguration(platform: String) -> WKWebViewConfiguration {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .default()
        config.defaultWebpagePreferences.allowsContentJavaScript = true
        let rt = coordinator?.platform.isReduceTransparencyEnabled() ?? false
        let rm = coordinator?.platform.isReduceMotionEnabled() ?? false
        let hc = coordinator?.platform.isHighContrastEnabled() ?? false
        let script = BridgeScriptFactory.bootstrapJS(
            platform: platform,
            reducedTransparency: rt,
            reducedMotion: rm,
            highContrast: hc
        )
        config.userContentController.addUserScript(
            WKUserScript(source: script, injectionTime: .atDocumentStart, forMainFrameOnly: true)
        )
        config.userContentController.add(self, name: BridgeScriptFactory.handlerName)
        return config
    }
}

#if canImport(UIKit)
import UIKit

struct WebViewHost: UIViewRepresentable {
    let url: URL
    let reloadToken: UUID
    @ObservedObject var coordinator: ShellAppCoordinator

    func makeCoordinator() -> WebViewBridgeCoordinator {
        WebViewBridgeCoordinator(coordinator: coordinator)
    }

    func makeUIView(context: Context) -> WKWebView {
        let config = context.coordinator.makeConfiguration(platform: "ios")
        let webView = WKWebView(frame: .zero, configuration: config)
        let darkBoot = UIColor(red: 11.0 / 255.0, green: 14.0 / 255.0, blue: 20.0 / 255.0, alpha: 1.0)
        webView.isOpaque = true
        webView.backgroundColor = darkBoot
        webView.scrollView.backgroundColor = darkBoot
        webView.scrollView.contentInsetAdjustmentBehavior = .never
        webView.underPageBackgroundColor = darkBoot
        webView.navigationDelegate = context.coordinator
        context.coordinator.webView = webView
        coordinator.webView = webView
        context.coordinator.loadIfNeeded(url, reloadToken: reloadToken, into: webView)
        return webView
    }

    func updateUIView(_ webView: WKWebView, context: Context) {
        context.coordinator.loadIfNeeded(url, reloadToken: reloadToken, into: webView)
    }
}
#elseif canImport(AppKit)
import AppKit

struct WebViewHost: NSViewRepresentable {
    let url: URL
    let reloadToken: UUID
    @ObservedObject var coordinator: ShellAppCoordinator

    func makeCoordinator() -> WebViewBridgeCoordinator {
        WebViewBridgeCoordinator(coordinator: coordinator)
    }

    func makeNSView(context: Context) -> WKWebView {
        let config = context.coordinator.makeConfiguration(platform: "macos")
        let webView = WKWebView(frame: .zero, configuration: config)
        let darkBoot = NSColor(srgbRed: 11.0 / 255.0, green: 14.0 / 255.0, blue: 20.0 / 255.0, alpha: 1.0)
        webView.underPageBackgroundColor = darkBoot
        if webView.responds(to: NSSelectorFromString("setDrawsBackground:"))
            || webView.responds(to: NSSelectorFromString("_setDrawsBackground:")) {
            webView.setValue(false, forKey: "drawsBackground")
        }
        webView.navigationDelegate = context.coordinator
        context.coordinator.webView = webView
        coordinator.webView = webView
        context.coordinator.loadIfNeeded(url, reloadToken: reloadToken, into: webView)
        return webView
    }

    func updateNSView(_ webView: WKWebView, context: Context) {
        context.coordinator.loadIfNeeded(url, reloadToken: reloadToken, into: webView)
    }
}
#endif
