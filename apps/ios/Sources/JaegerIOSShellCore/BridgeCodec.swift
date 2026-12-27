import Foundation

/// Minimal bridge between the thin shell and `frontend/nexus`.
///
/// Web → native: `window.webkit.messageHandlers.jaegerIOS.postMessage({type: ...})`.
/// Native → web: a `CustomEvent` dispatched on `window` with a JSON detail.
/// The shell draws no UI; messages only carry shell facts (safe area, scene
/// geometry, appearance) or ask for a reload.
public enum BridgeCodec {
    public static let handlerName = "jaegerIOS"

    public enum Inbound: Equatable, Sendable {
        case ready
        case reload
        case haptic(String)
        case openGatewaySwitcher
        case notify(title: String, body: String)
        case appleIntelligence(requestId: String, prompt: String)
        case appleIntelligenceStream(requestId: String, prompt: String)
        case liveActivity(action: String, sessionId: String, title: String, step: String, progress: Double?, needsApproval: Bool)
        case audioSession(mode: String)
        case handoff(sessionId: String, title: String)
        case unknown(String)
    }

    /// Accepts a dictionary body or a JSON string body.
    public static func decode(_ body: Any) -> Inbound? {
        var dict: [String: Any]?
        if let d = body as? [String: Any] {
            dict = d
        } else if let s = body as? String, let data = s.data(using: .utf8) {
            dict = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
        }
        guard let type = dict?["type"] as? String else { return nil }
        switch type {
        case "ready":
            return .ready
        case "reload":
            return .reload
        case "haptic":
            let style = (dict?["style"] as? String) ?? "light"
            return .haptic(style)
        case "openGatewaySwitcher":
            return .openGatewaySwitcher
        case "notify":
            let title = (dict?["title"] as? String) ?? "Jaeger"
            let bodyText = (dict?["body"] as? String) ?? ""
            return .notify(title: title, body: bodyText)
        case "appleIntelligence":
            guard let requestId = dict?["requestId"] as? String,
                  let prompt = dict?["prompt"] as? String else { return nil }
            return .appleIntelligence(requestId: requestId, prompt: prompt)
        case "appleIntelligenceStream":
            guard let requestId = dict?["requestId"] as? String,
                  let prompt = dict?["prompt"] as? String else { return nil }
            return .appleIntelligenceStream(requestId: requestId, prompt: prompt)
        case "liveActivity":
            let action = (dict?["action"] as? String) ?? "update"
            let sessionId = (dict?["sessionId"] as? String) ?? "default"
            let title = (dict?["title"] as? String) ?? "Jaeger Agent"
            let step = (dict?["step"] as? String) ?? "Working…"
            let progress = dict?["progress"] as? Double
            let needsApproval = (dict?["needsApproval"] as? Bool) ?? false
            return .liveActivity(
                action: action,
                sessionId: sessionId,
                title: title,
                step: step,
                progress: progress,
                needsApproval: needsApproval
            )
        case "audioSession":
            let mode = (dict?["mode"] as? String) ?? "idle"
            return .audioSession(mode: mode)
        case "handoff":
            guard let sessionId = dict?["sessionId"] as? String else { return nil }
            let title = (dict?["title"] as? String) ?? "Jaeger Session"
            return .handoff(sessionId: sessionId, title: title)
        default:
            return .unknown(type)
        }
    }

    public struct ScenePayload: Equatable, Sendable {
        public var geometry: SceneGeometry
        public var safeArea: EdgeInsetsValue
        public var appearance: JaegerThemeTokens.Appearance
        public var statusTrailing: Double
        public var statusIslandBottom: Double

        public init(
            geometry: SceneGeometry,
            safeArea: EdgeInsetsValue,
            appearance: JaegerThemeTokens.Appearance,
            statusTrailing: Double = 0,
            statusIslandBottom: Double = 0
        ) {
            self.geometry = geometry
            self.safeArea = safeArea
            self.appearance = appearance
            self.statusTrailing = statusTrailing
            self.statusIslandBottom = statusIslandBottom
        }
    }

    public static let sceneEventName = "jaeger:ios-scene"
    public static let keyboardEventName = "jaeger:ios-keyboard"
    public static let networkEventName = "jaeger:ios-network"
    public static let capabilitiesEventName = "jaeger:ios-capabilities"
    public static let appleIntelligenceResultEventName = "jaeger:ios-ai-result"
    public static let appleIntelligenceChunkEventName = "jaeger:ios-ai-chunk"
    public static let intentActionEventName = "jaeger:ios-intent"
    public static let sharePayloadEventName = "jaeger:ios-share"

    /// JSON detail for the scene event. Keys are sorted for deterministic output.
    public static func sceneDetailJSON(_ payload: ScenePayload) -> String {
        let object: [String: Any] = [
            "width": payload.geometry.width,
            "height": payload.geometry.height,
            "layoutClass": payload.geometry.layoutClass.rawValue,
            "short": payload.geometry.isShort,
            "appearance": payload.appearance.rawValue,
            "background": JaegerThemeTokens.backgroundHex(for: payload.appearance),
            "safeArea": [
                "top": payload.safeArea.top,
                "right": payload.safeArea.right,
                "bottom": payload.safeArea.bottom,
                "left": payload.safeArea.left,
            ],
            "statusTrailing": payload.statusTrailing,
            "statusIslandBottom": payload.statusIslandBottom,
        ]
        guard let data = try? JSONSerialization.data(withJSONObject: object, options: [.sortedKeys]),
              let json = String(data: data, encoding: .utf8) else { return "{}" }
        return json
    }

    /// JavaScript that forwards safe-area insets as CSS custom properties and
    /// dispatches `jaeger:ios-scene`. The JSON is passed as a JS string literal via
    /// JSON encoding, never concatenated raw from untrusted input.
    public static func sceneScript(_ payload: ScenePayload) -> String {
        let json = sceneDetailJSON(payload)
        let literal = jsStringLiteral(json)
        return """
        (function () {
          var detail = JSON.parse(\(literal));
          var root = document.documentElement;
          var s = detail.safeArea;
          root.style.setProperty('--jaeger-native-safe-area-top', s.top + 'px');
          root.style.setProperty('--jaeger-native-safe-area-right', s.right + 'px');
          root.style.setProperty('--jaeger-native-safe-area-bottom', s.bottom + 'px');
          root.style.setProperty('--jaeger-native-safe-area-left', s.left + 'px');
          root.style.setProperty('--jaeger-status-trailing', (detail.statusTrailing || 0) + 'px');
          root.style.setProperty('--jaeger-status-island-bottom', (detail.statusIslandBottom || 0) + 'px');
          root.dataset.jaegerHost = 'ios';
          root.dataset.jaegerLayoutClass = detail.layoutClass;
          window.dispatchEvent(new CustomEvent('\(sceneEventName)', { detail: detail }));
        })();
        """
    }

    /// Document-start script: ensures `viewport-fit=cover` so `env(safe-area-inset-*)`
    /// is non-zero on notched / Dynamic Island devices (spec E11 compatibility).
    public static let viewportFitCoverScript = #"""
    (function () {
      function apply() {
        var meta = document.querySelector('meta[name="viewport"]');
        if (!meta) {
          meta = document.createElement('meta');
          meta.setAttribute('name', 'viewport');
          meta.setAttribute('content', 'width=device-width, initial-scale=1');
          (document.head || document.documentElement).appendChild(meta);
        }
        var content = meta.getAttribute('content') || '';
        if (!/viewport-fit\s*=\s*cover/.test(content)) {
          content = content.replace(/,?\s*viewport-fit\s*=\s*[a-z]+/i, '');
          meta.setAttribute('content', content + ', viewport-fit=cover');
        }
      }
      if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', apply, { once: true });
      }
      apply();
    })();
    """#

    /// Forwards native keyboard height into CSS `--jaeger-keyboard-height` and dispatches `jaeger:ios-keyboard`.
    public static func keyboardScript(height: Double, visible: Bool) -> String {
        let clamped = max(0, height)
        let object: [String: Any] = ["height": clamped, "visible": visible]
        let json = encodeJSON(object)
        let literal = jsStringLiteral(json)
        return """
        (function () {
          var detail = JSON.parse(\(literal));
          var root = document.documentElement;
          root.style.setProperty('--jaeger-keyboard-height', detail.height + 'px');
          root.dataset.jaegerKeyboard = detail.visible ? 'open' : 'closed';
          window.dispatchEvent(new CustomEvent('\(keyboardEventName)', { detail: detail }));
        })();
        """
    }

    /// Forwards `NWPathMonitor` network reachability & interface type (`wifi`, `cellular`, `wired`, `other`, `offline`).
    public static func networkScript(online: Bool, interface: String, constrained: Bool, expensive: Bool) -> String {
        let object: [String: Any] = [
            "online": online,
            "interface": interface,
            "constrained": constrained,
            "expensive": expensive,
        ]
        let json = encodeJSON(object)
        let literal = jsStringLiteral(json)
        return """
        (function () {
          var detail = JSON.parse(\(literal));
          document.documentElement.dataset.jaegerNetwork = detail.online ? detail.interface : 'offline';
          window.dispatchEvent(new CustomEvent('\(networkEventName)', { detail: detail }));
        })();
        """
    }

    /// Announces native capabilities available in the iOS/iPadOS shell.
    public static func capabilitiesScript(appleIntelligence: Bool, haptics: Bool, notifications: Bool) -> String {
        let object: [String: Any] = [
            "appleIntelligence": appleIntelligence,
            "haptics": haptics,
            "notifications": notifications,
        ]
        let json = encodeJSON(object)
        let literal = jsStringLiteral(json)
        return """
        (function () {
          var detail = JSON.parse(\(literal));
          var root = document.documentElement;
          root.dataset.jaegerAppleIntelligence = detail.appleIntelligence ? 'available' : 'unavailable';
          window.dispatchEvent(new CustomEvent('\(capabilitiesEventName)', { detail: detail }));
        })();
        """
    }

    /// Returns the result of an on-device Apple Intelligence prompt to the page.
    public static func appleIntelligenceResultScript(requestId: String, ok: Bool, text: String?, error: String?) -> String {
        var object: [String: Any] = ["requestId": requestId, "ok": ok]
        if let text { object["text"] = text }
        if let error { object["error"] = error }
        let json = encodeJSON(object)
        let literal = jsStringLiteral(json)
        return """
        (function () {
          var detail = JSON.parse(\(literal));
          window.dispatchEvent(new CustomEvent('\(appleIntelligenceResultEventName)', { detail: detail }));
        })();
        """
    }

    /// Streams incremental on-device Apple Intelligence tokens to the page.
    public static func appleIntelligenceChunkScript(requestId: String, chunk: String, done: Bool, error: String?) -> String {
        var object: [String: Any] = ["requestId": requestId, "chunk": chunk, "done": done]
        if let error { object["error"] = error }
        let json = encodeJSON(object)
        let literal = jsStringLiteral(json)
        return """
        (function () {
          var detail = JSON.parse(\(literal));
          window.dispatchEvent(new CustomEvent('\(appleIntelligenceChunkEventName)', { detail: detail }));
        })();
        """
    }

    /// Forwards content captured by the iOS Share Extension into the active chat.
    public static func sharePayloadScript(text: String?, url: String?) -> String {
        var object: [String: Any] = [:]
        if let text { object["text"] = text }
        if let url { object["url"] = url }
        let json = encodeJSON(object)
        let literal = jsStringLiteral(json)
        return """
        (function () {
          var detail = JSON.parse(\(literal));
          window.dispatchEvent(new CustomEvent('\(sharePayloadEventName)', { detail: detail }));
        })();
        """
    }

    /// Dispatches an App Intent / Siri / Action Button action into the WebUI.
    public static func intentActionScript(action: String, prompt: String?) -> String {
        var object: [String: Any] = ["action": action]
        if let prompt { object["prompt"] = prompt }
        let json = encodeJSON(object)
        let literal = jsStringLiteral(json)
        return """
        (function () {
          var detail = JSON.parse(\(literal));
          window.dispatchEvent(new CustomEvent('\(intentActionEventName)', { detail: detail }));
        })();
        """
    }

    static func encodeJSON(_ object: [String: Any]) -> String {
        guard let data = try? JSONSerialization.data(withJSONObject: object, options: [.sortedKeys]),
              let json = String(data: data, encoding: .utf8) else { return "{}" }
        return json
    }

    static func jsStringLiteral(_ value: String) -> String {
        let data = (try? JSONSerialization.data(withJSONObject: [value])) ?? Data("[\"\"]".utf8)
        let array = String(data: data, encoding: .utf8) ?? "[\"\"]"
        return String(array.dropFirst().dropLast())
    }
}
