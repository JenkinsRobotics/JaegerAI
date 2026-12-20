import UIKit
import WebKit
import JaegerIOSShellCore

/// Receives `window.webkit.messageHandlers.jaegerIOS` messages and forwards
/// scene / safe-area facts to the page. Holds no UI.
final class JaegerBridge: NSObject, WKScriptMessageHandler {
    weak var webView: WKWebView?
    var onReload: (() -> Void)?
    private(set) var pageReady = false

    static func makeUserScripts() -> [WKUserScript] {
        [WKUserScript(source: BridgeCodec.viewportFitCoverScript,
                      injectionTime: .atDocumentStart,
                      forMainFrameOnly: true)]
    }

    func userContentController(_ userContentController: WKUserContentController,
                               didReceive message: WKScriptMessage) {
        guard message.name == BridgeCodec.handlerName,
              message.frameInfo.isMainFrame,
              let frameURL = message.frameInfo.request.url,
              let gateway = (webView?.navigationDelegate as? JaegerWebViewController)?.gateway,
              GatewayURL.isSameOrigin(frameURL, as: gateway) else { return }
        switch BridgeCodec.decode(message.body) {
        case .ready:
            pageReady = true
            (webView?.navigationDelegate as? JaegerWebViewController)?.forwardScene(force: true)
        case .reload:
            onReload?()
        case .unknown, .none:
            break
        }
    }

    func navigationStarted() {
        pageReady = false
    }

    func sendScene(_ payload: BridgeCodec.ScenePayload) {
        webView?.evaluateJavaScript(BridgeCodec.sceneScript(payload), completionHandler: nil)
    }
}
