import AppleShellCore
import Foundation
import WebKit

@MainActor
final class ShellAppCoordinator: ObservableObject {
    @Published private(set) var registry: GatewayRegistry
    @Published private(set) var activeEndpoint: GatewayEndpoint?
    @Published private(set) var discoveredEndpoints: [GatewayEndpoint] = []
    @Published private(set) var liveActivity = LiveActivityState()
    @Published private(set) var voiceState = VoiceSessionState()
    @Published private(set) var navigationError: String?
    @Published private(set) var reloadToken = UUID()

    let keychain: any TokenStoring
    let bonjour = BonjourBrowserAdapter()
    let platform = PlatformCapabilitiesAdapter()
    weak var webView: WKWebView?

    private let defaults: UserDefaults
    private let endpointDefaultsKey = "jaeger.appleShell.endpointURL"
    private let session: URLSession
    private var sseTask: Task<Void, Never>?
    private var eventSeq = 0
    private var lastLevelEmitAt = Date.distantPast

    init(
        keychain: any TokenStoring = SecurityKeychainStore(),
        defaults: UserDefaults = .standard
    ) {
        self.keychain = keychain
        self.defaults = defaults
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = 30
        self.session = URLSession(configuration: config)

        #if os(iOS)
        let isIOS = true
        #else
        let isIOS = false
        #endif

        let savedURL = defaults.string(forKey: endpointDefaultsKey)
        let resolved = InitialEndpointPolicy.resolveInitialEndpoint(
            isIOS: isIOS,
            savedURL: savedURL,
            discovered: []
        )
        var initial = GatewayRegistry()
        if let resolved {
            initial.upsert(resolved)
        }
        self.registry = initial
        self.activeEndpoint = resolved

        wireCallbacks()
    }

    private func wireCallbacks() {
        bonjour.onEndpointsChanged = { [weak self] endpoints in
            guard let self else { return }
            self.discoveredEndpoints = endpoints
            for endpoint in endpoints {
                self.registry.upsert(endpoint)
            }
        }
        platform.onAudioInterruption = { [weak self] began in
            guard let self else { return }
            self.voiceState = VoiceSessionReducer.reduce(
                self.voiceState,
                action: began ? .audioRouteInterrupted : .audioRouteResumed
            )
            self.emitNativeEvent(
                event: "voice.state",
                payload: [
                    "phase": self.voiceState.phase.rawValue,
                    "interrupted": began,
                ]
            )
        }
        platform.onAccessibilityChanged = { [weak self] in
            guard let self else { return }
            self.emitNativeEvent(
                event: "accessibility.changed",
                payload: [
                    "reducedTransparency": self.platform.isReduceTransparencyEnabled(),
                    "reducedMotion": self.platform.isReduceMotionEnabled(),
                    "highContrast": self.platform.isHighContrastEnabled(),
                ]
            )
        }
        platform.onApprovalAction = { [weak self] approvalId, decision in
            guard let self else { return }
            Task { @MainActor in
                await self.forwardApproval(approvalId: approvalId, decision: decision, note: "notification") { _, _, _ in }
            }
        }
    }

    func startDiscovery() {
        bonjour.start()
        platform.requestNotificationAuthorization()
    }

    @discardableResult
    func selectEndpoint(_ rawURL: String, name: String? = nil) -> Bool {
        guard let endpoint = GatewayURLPolicy.validate(rawURL, name: name) else { return false }
        sseTask?.cancel()
        sseTask = nil
        navigationError = nil
        registry.upsert(endpoint)
        activeEndpoint = endpoint
        defaults.set(endpoint.url.absoluteString, forKey: endpointDefaultsKey)
        reloadToken = UUID()
        return true
    }

    func clearActiveEndpoint() {
        sseTask?.cancel()
        sseTask = nil
        navigationError = nil
        activeEndpoint = nil
        defaults.removeObject(forKey: endpointDefaultsKey)
    }

    func retryNavigation() {
        navigationError = nil
        reloadToken = UUID()
    }

    func reportNavigationLoadSucceeded() {
        navigationError = nil
    }

    func reportNavigationError(_ message: String) {
        navigationError = message
    }

    func handleBridgeMessage(_ message: BridgeIncomingMessage, reply: @escaping @MainActor (Bool, Any?, String?) -> Void) {
        switch message.method {
        case .gatewayDiscover:
            for endpoint in bonjour.discoveredEndpoints {
                registry.upsert(endpoint)
            }
            let payload = registry.endpoints.map {
                ["id": $0.id, "name": $0.name, "url": $0.url.absoluteString, "kind": $0.kind.rawValue, "port": $0.port]
            }
            reply(true, ["endpoints": payload], nil)

        case .gatewaySelect:
            guard let raw = message.params["url"], selectEndpoint(raw), let activeEndpoint else {
                reply(false, nil, "invalid_gateway_url")
                return
            }
            reply(true, ["selected": activeEndpoint.url.absoluteString, "kind": activeEndpoint.kind.rawValue], nil)

        case .authTokenGet:
            let account = message.params["account"] ?? activeEndpoint?.id ?? "default"
            do {
                let token = try keychain.loadToken(for: account)
                reply(true, ["hasToken": token != nil, "token": token ?? ""], nil)
            } catch {
                reply(false, nil, "keychain_read_failed")
            }

        case .authTokenSet:
            let account = message.params["account"] ?? activeEndpoint?.id ?? "default"
            guard let token = message.params["token"], !token.isEmpty else {
                reply(false, nil, "invalid_token")
                return
            }
            do {
                try keychain.saveToken(token, for: account)
                reply(true, ["saved": true], nil)
            } catch {
                reply(false, nil, "keychain_save_failed")
            }

        case .authTokenDelete:
            let account = message.params["account"] ?? activeEndpoint?.id ?? "default"
            do {
                try keychain.deleteToken(for: account)
                reply(true, ["deleted": true], nil)
            } catch {
                reply(false, nil, "keychain_delete_failed")
            }

        case .hapticsTrigger:
            let event = message.params["event"] ?? "haptic.custom"
            if let pattern = HapticRouter.pattern(forEvent: event, payload: message.params) {
                platform.triggerHaptic(pattern)
                reply(true, ["triggered": pattern.rawValue], nil)
            } else {
                reply(true, ["triggered": false], nil)
            }

        case .voiceStart:
            do {
                let rate = try platform.startDuplexAudio { [weak self] rms in
                    Task { @MainActor [weak self] in
                        guard let self else { return }
                        self.voiceState = VoiceSessionReducer.reduce(self.voiceState, action: .updateInputLevel(rms: rms))
                        let now = Date()
                        if now.timeIntervalSince(self.lastLevelEmitAt) >= 0.1 {
                            self.lastLevelEmitAt = now
                            self.emitNativeEvent(event: "voice.level", payload: ["rms": self.voiceState.inputRMS])
                        }
                    }
                }
                voiceState = VoiceSessionReducer.reduce(voiceState, action: .startDuplex(sampleRate: rate))
                platform.triggerHaptic(.impactMedium)
                emitNativeEvent(event: "voice.state", payload: ["phase": voiceState.phase.rawValue])
                reply(true, ["phase": voiceState.phase.rawValue, "sampleRate": voiceState.sampleRate], nil)
            } catch {
                voiceState = VoiceSessionReducer.reduce(voiceState, action: .fail(error.localizedDescription))
                emitNativeEvent(event: "voice.error", payload: ["message": error.localizedDescription])
                reply(false, nil, "voice_start_failed")
            }

        case .voiceStop:
            platform.stopDuplexAudio()
            voiceState = VoiceSessionReducer.reduce(voiceState, action: .stop)
            platform.triggerHaptic(.impactLight)
            emitNativeEvent(event: "voice.state", payload: ["phase": voiceState.phase.rawValue])
            reply(true, ["phase": voiceState.phase.rawValue], nil)

        case .voiceMute:
            let muted = message.params["muted"] == "true"
            voiceState = VoiceSessionReducer.reduce(voiceState, action: .setMuted(muted))
            emitNativeEvent(event: "voice.state", payload: ["phase": voiceState.phase.rawValue, "muted": muted])
            reply(true, ["muted": voiceState.isMuted], nil)

        case .liveActivityUpdate:
            let sessionId = message.params["sessionId"] ?? liveActivity.sessionId
            let eventName = message.params["event"] ?? "text.delta"
            let nextEvent: LiveActivityEvent
            switch eventName {
            case "run.started":
                nextEvent = .runStarted(sessionId: sessionId, title: message.params["title"] ?? "Jaeger")
            case "tool.started":
                nextEvent = .toolStarted(sessionId: sessionId, toolName: message.params["tool"] ?? "tool")
            case "tool.completed":
                nextEvent = .toolCompleted(sessionId: sessionId)
            case "approval.requested":
                nextEvent = .approvalRequested(sessionId: sessionId, toolName: message.params["tool"] ?? "action")
            case "approval.resolved":
                nextEvent = .approvalResolved(sessionId: sessionId)
            case "run.completed":
                nextEvent = .runCompleted(sessionId: sessionId)
            case "run.failed":
                nextEvent = .runFailed(sessionId: sessionId, reason: message.params["reason"] ?? "error")
            default:
                let inc = Int(message.params["tokens"] ?? "1") ?? 1
                nextEvent = .textDelta(sessionId: sessionId, tokenIncrement: inc)
            }
            liveActivity = LiveActivityReducer.reduce(liveActivity, event: nextEvent)
            platform.syncLiveActivity(liveActivity)
            if let pattern = HapticRouter.pattern(forEvent: eventName) {
                platform.triggerHaptic(pattern)
            }
            reply(true, ["phase": liveActivity.phase.rawValue, "summary": liveActivity.statusSummary], nil)

        case .appInfo:
            #if os(iOS)
            let platformName = "ios"
            #else
            let platformName = "macos"
            #endif
            reply(true, [
                "host": platformName,
                "bridgeVersion": 1,
                "endpoint": activeEndpoint?.url.absoluteString ?? "",
            ], nil)

        case .accessibilityState:
            reply(true, [
                "reducedTransparency": platform.isReduceTransparencyEnabled(),
                "reducedMotion": platform.isReduceMotionEnabled(),
                "highContrast": platform.isHighContrastEnabled(),
            ], nil)

        case .sessionsList:
            Task { @MainActor in
                await self.forwardSessionsList(reply: reply)
            }

        case .runsSubmit:
            let sessionId = message.params["sessionId"] ?? ""
            let prompt = message.params["prompt"] ?? ""
            let requestId = message.params["requestId"] ?? UUID().uuidString
            Task { @MainActor in
                await self.forwardRunSubmit(sessionId: sessionId, prompt: prompt, requestId: requestId, reply: reply)
            }

        case .approvalsResolve:
            let approvalId = message.params["approvalId"] ?? ""
            let decision = message.params["decision"] ?? ""
            let note = message.params["note"] ?? ""
            Task { @MainActor in
                await self.forwardApproval(approvalId: approvalId, decision: decision, note: note, reply: reply)
            }

        case .eventsSubscribe:
            let sessionId = message.params["sessionId"] ?? ""
            let afterSeq = Int(message.params["afterSeq"] ?? "0") ?? 0
            startEventSubscription(sessionId: sessionId, afterSeq: afterSeq, reply: reply)
        }
    }

    func emitNativeEvent(event: String, sessionId: String = "shell", payload: [String: Any]) {
        eventSeq += 1
        guard let js = BridgeScriptFactory.eventJS(seq: eventSeq, event: event, sessionId: sessionId, payload: payload) else {
            return
        }
        webView?.evaluateJavaScript(js, completionHandler: nil)
    }

    private func authorizedRequest(path: String, method: String = "GET", body: [String: Any]? = nil) -> Result<URLRequest, BridgeProtocolError> {
        guard let endpoint = activeEndpoint,
              let url = URL(string: path, relativeTo: endpoint.url)?.absoluteURL else {
            return .failure(.invalidParams("no_active_gateway"))
        }
        var request = URLRequest(url: url)
        request.httpMethod = method
        if let token = try? keychain.loadToken(for: endpoint.id), !token.isEmpty {
            request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        }
        if let body {
            guard JSONSerialization.isValidJSONObject(body),
                  let data = try? JSONSerialization.data(withJSONObject: body) else {
                return .failure(.invalidParams("invalid_json_body"))
            }
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = data
        }
        return .success(request)
    }

    private func forwardSessionsList(reply: @escaping @MainActor (Bool, Any?, String?) -> Void) async {
        switch authorizedRequest(path: "/v1/sessions") {
        case .failure:
            reply(false, nil, "no_active_gateway")
        case .success(let request):
            do {
                let (data, response) = try await session.data(for: request)
                let code = (response as? HTTPURLResponse)?.statusCode ?? 0
                guard (200..<300).contains(code) else {
                    reply(false, nil, "http_\(code)")
                    return
                }
                let json = try JSONSerialization.jsonObject(with: data)
                if let dict = json as? [String: Any], let sessions = dict["sessions"] {
                    reply(true, sessions, nil)
                } else {
                    reply(true, json, nil)
                }
            } catch {
                reply(false, nil, "sessions_list_failed")
            }
        }
    }

    private func forwardRunSubmit(
        sessionId: String,
        prompt: String,
        requestId: String,
        reply: @escaping @MainActor (Bool, Any?, String?) -> Void
    ) async {
        guard !sessionId.isEmpty, !prompt.isEmpty,
              let encoded = sessionId.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) else {
            reply(false, nil, "invalid_run_params")
            return
        }
        switch authorizedRequest(
            path: "/v1/sessions/\(encoded)/runs",
            method: "POST",
            body: ["prompt": prompt, "request_id": requestId]
        ) {
        case .failure:
            reply(false, nil, "no_active_gateway")
        case .success(let request):
            do {
                let (data, response) = try await session.data(for: request)
                let code = (response as? HTTPURLResponse)?.statusCode ?? 0
                guard (200..<300).contains(code) else {
                    reply(false, nil, "http_\(code)")
                    return
                }
                let json = try JSONSerialization.jsonObject(with: data)
                reply(true, json, nil)
            } catch {
                reply(false, nil, "run_submit_failed")
            }
        }
    }

    private func forwardApproval(
        approvalId: String,
        decision: String,
        note: String,
        reply: @escaping @MainActor (Bool, Any?, String?) -> Void
    ) async {
        guard !approvalId.isEmpty, decision == "approve" || decision == "deny",
              let encoded = approvalId.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) else {
            reply(false, nil, "invalid_approval_params")
            return
        }
        switch authorizedRequest(
            path: "/v1/approvals/\(encoded)/resolve",
            method: "POST",
            body: ["decision": decision, "note": note]
        ) {
        case .failure:
            reply(false, nil, "no_active_gateway")
        case .success(let request):
            do {
                let (_, response) = try await session.data(for: request)
                let code = (response as? HTTPURLResponse)?.statusCode ?? 0
                guard (200..<300).contains(code) else {
                    reply(false, nil, "http_\(code)")
                    return
                }
                emitNativeEvent(
                    event: "approval.resolved",
                    payload: ["approval_id": approvalId, "decision": decision]
                )
                reply(true, ["ok": true, "approvalId": approvalId, "decision": decision], nil)
            } catch {
                reply(false, nil, "approval_resolve_failed")
            }
        }
    }

    private func startEventSubscription(
        sessionId: String,
        afterSeq: Int,
        reply: @escaping @MainActor (Bool, Any?, String?) -> Void
    ) {
        guard !sessionId.isEmpty,
              let encoded = sessionId.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) else {
            reply(false, nil, "invalid_session_id")
            return
        }
        switch authorizedRequest(path: "/v1/sessions/\(encoded)/events?after_seq=\(max(0, afterSeq))") {
        case .failure:
            reply(false, nil, "no_active_gateway")
        case .success(var request):
            request.setValue("text/event-stream", forHTTPHeaderField: "Accept")
            request.setValue("no-cache", forHTTPHeaderField: "Cache-Control")
            if afterSeq > 0 {
                request.setValue("\(afterSeq)", forHTTPHeaderField: "Last-Event-ID")
            }
            sseTask?.cancel()
            let urlSession = session
            sseTask = Task { [weak self] in
                do {
                    let (bytes, response) = try await urlSession.bytes(for: request)
                    let code = (response as? HTTPURLResponse)?.statusCode ?? 0
                    guard (200..<300).contains(code) else {
                        await MainActor.run {
                            self?.emitNativeEvent(event: "stream.error", sessionId: sessionId, payload: ["status": code])
                        }
                        return
                    }
                    var currentEvent = "message"
                    var currentID: Int?
                    var dataLines: [String] = []
                    for try await line in bytes.lines {
                        if Task.isCancelled { break }
                        if line.isEmpty {
                            if !dataLines.isEmpty {
                                let raw = dataLines.joined(separator: "\n")
                                let payloadObj = (try? JSONSerialization.jsonObject(with: Data(raw.utf8))) as? [String: Any] ?? ["raw": raw]
                                let seq = currentID ?? (payloadObj["seq"] as? Int ?? 0)
                                let eventName = currentEvent
                                await MainActor.run {
                                    self?.emitNativeEvent(event: eventName, sessionId: sessionId, payload: payloadObj.merging(["seq": seq]) { cur, _ in cur })
                                }
                            }
                            currentEvent = "message"
                            currentID = nil
                            dataLines.removeAll(keepingCapacity: true)
                            continue
                        }
                        if line.hasPrefix("event:") {
                            currentEvent = String(line.dropFirst(6)).trimmingCharacters(in: .whitespaces)
                        } else if line.hasPrefix("id:") {
                            currentID = Int(String(line.dropFirst(3)).trimmingCharacters(in: .whitespaces))
                        } else if line.hasPrefix("data:") {
                            dataLines.append(String(line.dropFirst(5)).trimmingCharacters(in: .whitespaces))
                        }
                    }
                } catch {
                    if !Task.isCancelled {
                        await MainActor.run {
                            self?.emitNativeEvent(event: "stream.error", sessionId: sessionId, payload: ["message": error.localizedDescription])
                        }
                    }
                }
            }
            reply(true, ["subscribed": true, "sessionId": sessionId, "afterSeq": afterSeq], nil)
        }
    }
}
