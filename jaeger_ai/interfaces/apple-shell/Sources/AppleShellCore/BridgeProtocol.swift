import Foundation

public enum BridgeProtocolError: Error, Equatable, Sendable {
    case invalidEnvelope
    case unknownMethod(String)
    case invalidParams(String)
}

public enum BridgeMethod: String, Codable, Sendable, Equatable, CaseIterable {
    case sessionsList = "sessions.list"
    case runsSubmit = "runs.submit"
    case approvalsResolve = "approvals.resolve"
    case eventsSubscribe = "events.subscribe"
    case gatewayDiscover = "gateway.discover"
    case gatewaySelect = "gateway.select"
    case authTokenGet = "auth.token.get"
    case authTokenSet = "auth.token.set"
    case authTokenDelete = "auth.token.delete"
    case hapticsTrigger = "haptics.trigger"
    case voiceStart = "voice.start"
    case voiceStop = "voice.stop"
    case voiceMute = "voice.mute"
    case liveActivityUpdate = "liveActivity.update"
    case appInfo = "app.info"
    case accessibilityState = "accessibility.state"
}

public struct BridgeFrameOrigin: Equatable, Sendable {
    public let isMainFrame: Bool
    public let scheme: String
    public let host: String
    public let port: Int

    public init(isMainFrame: Bool, scheme: String, host: String, port: Int) {
        self.isMainFrame = isMainFrame
        self.scheme = scheme
        self.host = host
        self.port = port
    }
}

public enum BridgeNavigationDecision: Equatable, Sendable {
    case allow
    case openExternally
    case cancel
}

public enum BridgeOriginPolicy {
    public static func effectivePort(scheme: String, port: Int?) -> Int {
        if let port, port > 0 { return port }
        return scheme.lowercased() == "https" ? 443 : 80
    }

    /// Enforces main-frame origin parity with the active Gateway/UI endpoint.
    public static func accepts(_ frame: BridgeFrameOrigin, activeEndpoint: GatewayEndpoint?) -> Bool {
        guard frame.isMainFrame, let endpoint = activeEndpoint else { return false }
        let frameScheme = frame.scheme.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let endpointScheme = (endpoint.url.scheme ?? "").lowercased()
        guard !frameScheme.isEmpty, frameScheme == endpointScheme else { return false }

        let frameHost = frame.host.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let endpointHost = (endpoint.url.host ?? "").lowercased()
        guard !frameHost.isEmpty, frameHost == endpointHost else { return false }

        let framePort = effectivePort(scheme: frameScheme, port: frame.port > 0 ? frame.port : nil)
        let endpointPort = effectivePort(scheme: endpointScheme, port: endpoint.port)
        return framePort == endpointPort
    }

    /// Determines WKNavigationDelegate policy for main-frame and subframe navigations.
    public static func navigationDecision(
        for url: URL?,
        activeEndpoint: GatewayEndpoint?,
        isMainFrame: Bool
    ) -> BridgeNavigationDecision {
        guard let url else { return .cancel }
        let scheme = (url.scheme ?? "").lowercased()
        if url.absoluteString == "about:blank" || scheme == "about" {
            return .allow
        }
        guard scheme == "http" || scheme == "https" else {
            return .cancel
        }
        guard let endpoint = activeEndpoint,
              let host = url.host?.lowercased(), !host.isEmpty,
              let endpointHost = endpoint.url.host?.lowercased()
        else {
            return isMainFrame ? .openExternally : .cancel
        }
        let endpointScheme = (endpoint.url.scheme ?? "").lowercased()
        let urlPort = effectivePort(scheme: scheme, port: url.port)
        let endpointPort = effectivePort(scheme: endpointScheme, port: endpoint.port)
        if scheme == endpointScheme && host == endpointHost && urlPort == endpointPort {
            return .allow
        }
        return isMainFrame ? .openExternally : .allow
    }
}

public enum InitialEndpointPolicy {
    public static func resolveInitialEndpoint(
        isIOS: Bool,
        savedURL: String?,
        discovered: [GatewayEndpoint]
    ) -> GatewayEndpoint? {
        if let savedURL, let saved = GatewayURLPolicy.validate(savedURL, name: "Saved Gateway") {
            return saved
        }
        if let preferred = GatewayRegistry(endpoints: discovered).preferredEndpoint {
            return preferred
        }
        if !isIOS {
            return GatewayURLPolicy.validate(
                "http://127.0.0.1:\(GatewayURLPolicy.defaultWebUIPort)",
                name: "Local Jaeger"
            )
        }
        return nil
    }
}

public struct BridgeIncomingMessage: Equatable, Sendable {
    public let id: String
    public let method: BridgeMethod
    public let params: [String: String]

    public init(id: String, method: BridgeMethod, params: [String: String] = [:]) {
        self.id = id
        self.method = method
        self.params = params
    }

    public static func parse(body: Any?) -> Result<BridgeIncomingMessage, BridgeProtocolError> {
        guard let dict = body as? [String: Any],
              let id = dict["id"] as? String, !id.isEmpty, id.count <= 128,
              let rawMethod = dict["method"] as? String, !rawMethod.isEmpty
        else {
            return .failure(.invalidEnvelope)
        }
        guard let method = BridgeMethod(rawValue: rawMethod) else {
            return .failure(.unknownMethod(rawMethod))
        }
        var stringParams: [String: String] = [:]
        if let rawParams = dict["params"] as? [String: Any] {
            for (key, value) in rawParams {
                if let str = value as? String {
                    stringParams[key] = str
                } else if let num = value as? NSNumber {
                    if CFGetTypeID(num) == CFBooleanGetTypeID() {
                        stringParams[key] = num.boolValue ? "true" : "false"
                    } else {
                        stringParams[key] = num.stringValue
                    }
                }
            }
        }
        return .success(BridgeIncomingMessage(id: id, method: method, params: stringParams))
    }
}

public enum BridgeScriptFactory {
    public static let handlerName = "jaegerBridge"

    /// Document-start bootstrap implementing `window.jaegerBridge` matching `WkWebViewBridgeTransport`
    /// (`invoke(method, params) => Promise<T>` and `onEvent(listener) => () => void`), plus native
    /// host & accessibility markers.
    public static func bootstrapJS(
        platform: String,
        reducedTransparency: Bool,
        reducedMotion: Bool,
        highContrast: Bool = false
    ) -> String {
        let rt = reducedTransparency ? "true" : "false"
        let rm = reducedMotion ? "true" : "false"
        let hc = highContrast ? "true" : "false"
        return """
        (function () {
          var d = document.documentElement;
          try {
            d.setAttribute('data-jaeger-host', '\(platform)');
            d.setAttribute('data-reduced-transparency', '\(rt)');
            d.setAttribute('data-reduced-motion', '\(rm)');
            d.setAttribute('data-high-contrast', '\(hc)');
          } catch (e) {}
          if (window.jaegerBridge) { return; }
          var pending = {};
          var listeners = new Set();
          var seq = 0;
          window.__jaegerBridgeReceiveReply = function (msg) {
            if (!msg || !msg.id || !pending[msg.id]) { return; }
            var entry = pending[msg.id];
            delete pending[msg.id];
            if (msg.ok) { entry.resolve(msg.result); }
            else { entry.reject(new Error(msg.error || 'bridge_error')); }
          };
          window.__jaegerBridgeEmitEvent = function (envelope) {
            listeners.forEach(function (fn) {
              try { fn(envelope); } catch (e) {}
            });
            try {
              window.dispatchEvent(new CustomEvent('jaeger:bridge-event', { detail: envelope }));
            } catch (e) {}
          };
          window.jaegerBridge = Object.freeze({
            version: 1,
            platform: '\(platform)',
            invoke: function (method, params) {
              return new Promise(function (resolve, reject) {
                var id = 'ab-' + (++seq) + '-' + Date.now();
                pending[id] = { resolve: resolve, reject: reject };
                try {
                  window.webkit.messageHandlers.\(handlerName).postMessage({
                    id: id,
                    method: method,
                    params: params || {}
                  });
                } catch (err) {
                  delete pending[id];
                  reject(err);
                }
              });
            },
            onEvent: function (listener) {
              if (typeof listener !== 'function') { return function () {}; }
              listeners.add(listener);
              return function () { listeners.delete(listener); };
            }
          });
        })();
        """
    }

    public static func replyJS(id: String, ok: Bool, resultObject: Any? = nil, error: String? = nil) -> String? {
        var payload: [String: Any] = ["id": id, "ok": ok]
        if let resultObject {
            payload["result"] = resultObject
        } else if ok {
            payload["result"] = [String: Any]()
        }
        if let error {
            payload["error"] = error
        }
        guard JSONSerialization.isValidJSONObject(payload),
              let data = try? JSONSerialization.data(withJSONObject: payload, options: [.sortedKeys]),
              var json = String(data: data, encoding: .utf8)
        else { return nil }
        json = json.replacingOccurrences(of: "\u{2028}", with: "\\u2028")
            .replacingOccurrences(of: "\u{2029}", with: "\\u2029")
        return "window.__jaegerBridgeReceiveReply && window.__jaegerBridgeReceiveReply(\(json));"
    }

    public static func eventJS(seq: Int, event: String, sessionId: String, payload: [String: Any]) -> String? {
        let envelope: [String: Any] = [
            "seq": seq,
            "event": event,
            "session_id": sessionId,
            "payload": payload,
        ]
        guard JSONSerialization.isValidJSONObject(envelope),
              let data = try? JSONSerialization.data(withJSONObject: envelope, options: [.sortedKeys]),
              var json = String(data: data, encoding: .utf8)
        else { return nil }
        json = json.replacingOccurrences(of: "\u{2028}", with: "\\u2028")
            .replacingOccurrences(of: "\u{2029}", with: "\\u2029")
        return "window.__jaegerBridgeEmitEvent && window.__jaegerBridgeEmitEvent(\(json));"
    }
}
