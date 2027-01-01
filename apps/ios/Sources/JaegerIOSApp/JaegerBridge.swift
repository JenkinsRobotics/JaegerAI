import UIKit
import WebKit
import JaegerIOSShellCore

/// Receives `window.webkit.messageHandlers.jaegerIOS` messages and forwards
/// scene / safe-area / keyboard / network / Apple Intelligence facts to the page. Holds no UI.
final class JaegerBridge: NSObject, WKScriptMessageHandler {
    weak var webView: WKWebView?
    var onReload: (() -> Void)?
    var onOpenGatewaySwitcher: (() -> Void)?
    var onLiveActivity: ((String, String, String, String, Double?, Bool) -> Void)?
    var onHandoff: ((String, String) -> Void)?
    private(set) var pageReady = false
    private var pendingIntent: (action: String, prompt: String?, queued: Date)?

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
            let controller = webView?.navigationDelegate as? JaegerWebViewController
            controller?.forwardScene(force: true)
            controller?.forwardCapabilitiesAndNetwork()
            if let queued = pendingIntent {
                pendingIntent = nil
                if Date().timeIntervalSince(queued.queued) < 30 {
                    sendIntentAction(action: queued.action, prompt: queued.prompt)
                }
            }
        case .reload:
            onReload?()
        case .haptic(let style):
            Task { @MainActor in JaegerHaptics.trigger(style) }
        case .openGatewaySwitcher:
            onOpenGatewaySwitcher?()
        case .notify(let title, let body):
            JaegerNotifications.post(title: title, body: body)
        case .appleIntelligence(let requestId, let prompt):
            Task { [weak self] in
                let result = await JaegerAppleIntelligence.respond(to: prompt)
                await MainActor.run {
                    self?.sendAppleIntelligenceResult(
                        requestId: requestId,
                        ok: result.ok,
                        text: result.text,
                        error: result.error
                    )
                }
            }
        case .appleIntelligenceStream(let requestId, let prompt):
            Task { [weak self] in
                await JaegerAppleIntelligence.stream(prompt: prompt) { chunk, done, error in
                    await MainActor.run {
                        self?.sendAppleIntelligenceChunk(
                            requestId: requestId,
                            chunk: chunk,
                            done: done,
                            error: error
                        )
                    }
                }
            }
        case .liveActivity(let action, let sessionId, let title, let step, let progress, let needsApproval):
            onLiveActivity?(action, sessionId, title, step, progress, needsApproval)
        case .audioSession(let mode):
            JaegerAudioSession.configure(mode: mode)
        case .handoff(let sessionId, let title):
            onHandoff?(sessionId, title)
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

    func sendKeyboard(height: Double, visible: Bool) {
        webView?.evaluateJavaScript(BridgeCodec.keyboardScript(height: height, visible: visible), completionHandler: nil)
    }

    func sendNetwork(_ snap: JaegerNetworkMonitor.Snapshot) {
        webView?.evaluateJavaScript(
            BridgeCodec.networkScript(
                online: snap.online,
                interface: snap.interface,
                constrained: snap.constrained,
                expensive: snap.expensive
            ),
            completionHandler: nil
        )
    }

    func sendCapabilities() {
        webView?.evaluateJavaScript(
            BridgeCodec.capabilitiesScript(
                appleIntelligence: JaegerAppleIntelligence.isAvailable,
                haptics: true,
                notifications: true
            ),
            completionHandler: nil
        )
    }

    func sendAppleIntelligenceResult(requestId: String, ok: Bool, text: String?, error: String?) {
        webView?.evaluateJavaScript(
            BridgeCodec.appleIntelligenceResultScript(requestId: requestId, ok: ok, text: text, error: error),
            completionHandler: nil
        )
    }

    func sendAppleIntelligenceChunk(requestId: String, chunk: String, done: Bool, error: String?) {
        webView?.evaluateJavaScript(
            BridgeCodec.appleIntelligenceChunkScript(requestId: requestId, chunk: chunk, done: done, error: error),
            completionHandler: nil
        )
    }

    func sendSharedPayload(text: String?, url: String?) {
        webView?.evaluateJavaScript(BridgeCodec.sharePayloadScript(text: text, url: url), completionHandler: nil)
    }

    func sendIntentAction(action: String, prompt: String?) {
        guard pageReady, let webView else {
            pendingIntent = (action, prompt, Date())
            return
        }
        webView.evaluateJavaScript(BridgeCodec.intentActionScript(action: action, prompt: prompt), completionHandler: nil)
    }
}
