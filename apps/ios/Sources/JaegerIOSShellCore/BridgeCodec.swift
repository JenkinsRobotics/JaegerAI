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
        case "ready": return .ready
        case "reload": return .reload
        default: return .unknown(type)
        }
    }

    public struct ScenePayload: Equatable, Sendable {
        public var geometry: SceneGeometry
        public var safeArea: EdgeInsetsValue
        public var appearance: JaegerThemeTokens.Appearance

        public init(geometry: SceneGeometry, safeArea: EdgeInsetsValue, appearance: JaegerThemeTokens.Appearance) {
            self.geometry = geometry
            self.safeArea = safeArea
            self.appearance = appearance
        }
    }

    public static let sceneEventName = "jaeger:ios-scene"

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

    static func jsStringLiteral(_ value: String) -> String {
        let data = (try? JSONSerialization.data(withJSONObject: [value])) ?? Data("[\"\"]".utf8)
        let array = String(data: data, encoding: .utf8) ?? "[\"\"]"
        return String(array.dropFirst().dropLast())
    }
}
