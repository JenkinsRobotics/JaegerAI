import XCTest
@testable import JaegerIOSShellCore

final class GatewayURLTests: XCTestCase {
    func testMobileRequiresExplicitServerAndKeepsSavedAddress() throws {
        XCTAssertThrowsError(try GatewayURL.configuredServer(""))
        XCTAssertThrowsError(try GatewayURL.configuredServer("   "))
        XCTAssertThrowsError(try GatewayURL.configuredServer("http://remote.example.com"))
        XCTAssertThrowsError(try GatewayURL.configuredServer("https://name:pass@example.com"))
        let saved = "https://your-mac.example.ts.net:8443/?ui=apple"
        XCTAssertEqual(try GatewayURL.configuredServer("  " + saved).absoluteString, saved)
    }

    func testDefaultAddsHostMarker() throws {
        XCTAssertEqual(try GatewayURL.resolve(nil).absoluteString, "http://127.0.0.1:8790/?host=ios")
        XCTAssertEqual(try GatewayURL.resolve("  ").absoluteString, "http://127.0.0.1:8790/?host=ios")
    }

    func testReplacesExistingHostAndKeepsOtherQuery() throws {
        let url = try GatewayURL.resolve("http://localhost:8790/?host=macos&tab=chat")
        let items = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems ?? []
        XCTAssertEqual(items.filter { $0.name == "host" }.map(\.value), ["ios"])
        XCTAssertTrue(items.contains(URLQueryItem(name: "tab", value: "chat")))
    }

    func testTailscaleHTTPSAllowed() throws {
        let url = try GatewayURL.resolve("https://mac-studio.example-tailnet.ts.net/")
        XCTAssertEqual(url.absoluteString, "https://mac-studio.example-tailnet.ts.net/?host=ios")
    }

    func testRejectsPlainHTTPToRemoteHost() {
        XCTAssertThrowsError(try GatewayURL.resolve("http://mac-studio.example-tailnet.ts.net:8790/")) {
            XCTAssertEqual($0 as? GatewayURL.ValidationError, .insecureRemoteHost)
        }
    }

    func testRejectsCredentialsAndBadSchemes() {
        XCTAssertThrowsError(try GatewayURL.resolve("https://user:pw@example.com/")) {
            XCTAssertEqual($0 as? GatewayURL.ValidationError, .embeddedCredentials)
        }
        XCTAssertThrowsError(try GatewayURL.resolve("file:///etc/hosts")) {
            XCTAssertEqual($0 as? GatewayURL.ValidationError, .unsupportedScheme)
        }
        XCTAssertThrowsError(try GatewayURL.resolve("javascript:alert(1)")) {
            XCTAssertEqual($0 as? GatewayURL.ValidationError, .unsupportedScheme)
        }
    }

    func testSameOrigin() throws {
        let gateway = try GatewayURL.resolve(nil)
        XCTAssertTrue(GatewayURL.isSameOrigin(URL(string: "http://127.0.0.1:8790/chat")!, as: gateway))
        XCTAssertTrue(GatewayURL.isSameOrigin(URL(string: "http://127.0.0.1/x")!, as: URL(string: "http://127.0.0.1:80/")!))
        XCTAssertFalse(GatewayURL.isSameOrigin(URL(string: "http://127.0.0.1:9999/")!, as: gateway))
        XCTAssertFalse(GatewayURL.isSameOrigin(URL(string: "https://evil.example/")!, as: gateway))
    }
}

final class LayoutClassTests: XCTestCase {
    /// Spec §B device → class map.
    func testSpecDeviceMatrix() {
        let rows: [(Double, Double, LayoutClass, Bool)] = [
            (402, 874, .compact, false),   // 1a iPhone 18 portrait
            (874, 402, .regular, true),    // 1b iPhone 18 landscape (width 874 → regular; spec lists medium+short)
            (360, 780, .compact, false),   // 2a Duo cover portrait
            (780, 360, .medium, true),     // 2b Duo cover landscape
            (768, 840, .medium, false),    // 2c Duo inner portrait
            (840, 768, .regular, false),   // 2d Duo inner landscape
            (820, 1180, .medium, false),   // 3a iPad 11 portrait
            (1180, 820, .regular, false),  // 3b iPad 11 landscape
            (1024, 1366, .regular, false), // 3c iPad 13 portrait
            (1366, 1024, .expanded, false),// 3d iPad 13 landscape
            (375, 1024, .compact, false),  // 3e Split View 1/3
            (507, 1024, .compact, false),  // 3f Split View 1/2
            (320, 1024, .compact, false),  // Slide Over
        ]
        for (w, h, cls, short) in rows {
            let g = SceneGeometry(width: w, height: h)
            XCTAssertEqual(g.layoutClass, cls, "\(w)x\(h)")
            XCTAssertEqual(g.isShort, short, "\(w)x\(h)")
        }
    }

    func testBreakpoints() {
        XCTAssertEqual(LayoutClass.classify(width: 599), .compact)
        XCTAssertEqual(LayoutClass.classify(width: 600), .medium)
        XCTAssertEqual(LayoutClass.classify(width: 839), .medium)
        XCTAssertEqual(LayoutClass.classify(width: 840), .regular)
        XCTAssertEqual(LayoutClass.classify(width: 1200), .expanded)
        XCTAssertEqual(LayoutClass.classify(width: 1600), .wide)
    }
}

final class SceneStateTests: XCTestCase {
    func testDuoFoldUnfoldNeverReloadsOrRecreatesWebView() {
        var s = SceneState()
        s.webViewCreated()
        s.update(width: 360, height: 780, safeArea: .zero)          // cover
        s.update(width: 768, height: 840, safeArea: .zero)          // unfolded inner
        s.update(width: 840, height: 768, safeArea: .zero)          // inner landscape
        s.update(width: 360, height: 780, safeArea: .zero)          // fold back
        XCTAssertEqual(s.webViewGeneration, 1)
        XCTAssertEqual(s.reloadRequests, 0)
        XCTAssertFalse(s.shouldReloadOnGeometryChange)
        XCTAssertEqual(s.geometryChanges, 3)
    }

    func testIPadSplitViewAndSlideOverSequence() {
        var s = SceneState()
        s.webViewCreated()
        for (w, h) in [(1180.0, 820.0), (507, 1024), (375, 1024), (320, 1024), (1180, 820)] {
            s.update(width: w, height: h, safeArea: .zero)
        }
        XCTAssertEqual(s.webViewGeneration, 1)
        XCTAssertEqual(s.reloadRequests, 0)
        XCTAssertEqual(s.geometry?.layoutClass, .regular)
    }

    func testSafeAreaOnlyChangeIsReported() {
        var s = SceneState()
        XCTAssertTrue(s.update(width: 402, height: 874, safeArea: .zero))
        XCTAssertFalse(s.update(width: 402, height: 874, safeArea: .zero))
        XCTAssertTrue(s.update(width: 402, height: 874, safeArea: EdgeInsetsValue(top: 59, left: 0, bottom: 34, right: 0)))
    }
}

final class BridgeCodecTests: XCTestCase {
    func testDecode() {
        XCTAssertEqual(BridgeCodec.decode(["type": "ready"]), .ready)
        XCTAssertEqual(BridgeCodec.decode("{\"type\":\"reload\"}"), .reload)
        XCTAssertEqual(BridgeCodec.decode(["type": "haptic", "style": "success"]), .haptic("success"))
        XCTAssertEqual(BridgeCodec.decode(["type": "openGatewaySwitcher"]), .openGatewaySwitcher)
        XCTAssertEqual(BridgeCodec.decode(["type": "notify", "title": "Approval", "body": "Run tests?"]), .notify(title: "Approval", body: "Run tests?"))
        XCTAssertEqual(BridgeCodec.decode(["type": "appleIntelligence", "requestId": "r1", "prompt": "Summarize"]), .appleIntelligence(requestId: "r1", prompt: "Summarize"))
        XCTAssertEqual(BridgeCodec.decode(["type": "appleIntelligenceStream", "requestId": "r2", "prompt": "Stream"]), .appleIntelligenceStream(requestId: "r2", prompt: "Stream"))
        XCTAssertEqual(
            BridgeCodec.decode(["type": "liveActivity", "action": "start", "sessionId": "s1", "title": "Build", "step": "Running tests", "progress": 0.5, "needsApproval": true]),
            .liveActivity(action: "start", sessionId: "s1", title: "Build", step: "Running tests", progress: 0.5, needsApproval: true)
        )
        XCTAssertEqual(BridgeCodec.decode(["type": "audioSession", "mode": "voice"]), .audioSession(mode: "voice"))
        XCTAssertEqual(BridgeCodec.decode(["type": "handoff", "sessionId": "s1", "title": "Refactor"]), .handoff(sessionId: "s1", title: "Refactor"))
        XCTAssertEqual(BridgeCodec.decode(["type": "launch"]), .unknown("launch"))
        XCTAssertNil(BridgeCodec.decode(["nope": 1]))
        XCTAssertNil(BridgeCodec.decode(42))
        XCTAssertEqual(BridgeCodec.handlerName, "jaegerIOS")
    }

    func testNativeEventScripts() {
        let kb = BridgeCodec.keyboardScript(height: 312, visible: true)
        XCTAssertTrue(kb.contains("--jaeger-keyboard-height"))
        XCTAssertTrue(kb.contains("jaeger:ios-keyboard"))

        let net = BridgeCodec.networkScript(online: true, interface: "cellular", constrained: false, expensive: true)
        XCTAssertTrue(net.contains("jaeger:ios-network"))
        XCTAssertTrue(net.contains("cellular"))

        let cap = BridgeCodec.capabilitiesScript(appleIntelligence: true, haptics: true, notifications: true)
        XCTAssertTrue(cap.contains("jaeger:ios-capabilities"))
        XCTAssertTrue(cap.contains("jaegerAppleIntelligence"))

        let ai = BridgeCodec.appleIntelligenceResultScript(requestId: "r1", ok: true, text: "Hello", error: nil)
        XCTAssertTrue(ai.contains("jaeger:ios-ai-result"))
        XCTAssertTrue(ai.contains("Hello"))

        let intent = BridgeCodec.intentActionScript(action: "voice", prompt: nil)
        XCTAssertTrue(intent.contains("jaeger:ios-intent"))

        let chunk = BridgeCodec.appleIntelligenceChunkScript(requestId: "r2", chunk: "Hi ", done: false, error: nil)
        XCTAssertTrue(chunk.contains("jaeger:ios-ai-chunk"))
        XCTAssertTrue(chunk.contains("Hi "))

        let share = BridgeCodec.sharePayloadScript(text: "Check this", url: "https://example.com")
        XCTAssertTrue(share.contains("jaeger:ios-share"))
        XCTAssertTrue(share.contains("example.com"))
    }

    func testSharedStoreRoundTrip() {
        let suite = "com.jenkinsrobotics.jaeger.ios.shared.tests.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)

        let snap = JaegerSharedStore.WidgetSnapshot(
            gatewayOnline: true,
            activeAgents: 2,
            pendingApprovals: 1,
            currentTask: "Running verification"
        )
        JaegerSharedStore.saveSnapshot(snap, defaults: defaults)
        let loaded = JaegerSharedStore.loadSnapshot(defaults: defaults)
        XCTAssertEqual(loaded.gatewayOnline, true)
        XCTAssertEqual(loaded.activeAgents, 2)
        XCTAssertEqual(loaded.pendingApprovals, 1)
        XCTAssertEqual(loaded.currentTask, "Running verification")

        let capture = JaegerSharedStore.SharedCapture(text: "Note", url: "https://jaeger.ai")
        JaegerSharedStore.saveSharedCapture(capture, defaults: defaults)
        let first = JaegerSharedStore.consumeSharedCapture(defaults: defaults)
        XCTAssertEqual(first?.text, "Note")
        XCTAssertEqual(first?.url, "https://jaeger.ai")
        XCTAssertNil(JaegerSharedStore.consumeSharedCapture(defaults: defaults))
    }

    func testSceneDetailJSON() throws {
        let payload = BridgeCodec.ScenePayload(
            geometry: SceneGeometry(width: 402, height: 874),
            safeArea: EdgeInsetsValue(top: 59, left: 0, bottom: 34, right: 0),
            appearance: .dark)
        let json = BridgeCodec.sceneDetailJSON(payload)
        let obj = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(json.utf8)) as? [String: Any])
        XCTAssertEqual(obj["layoutClass"] as? String, "compact")
        XCTAssertEqual(obj["background"] as? String, "#121212")
        XCTAssertEqual((obj["safeArea"] as? [String: Any])?["top"] as? Double, 59)
        XCTAssertEqual(obj["statusTrailing"] as? Double, 0)
        let script = BridgeCodec.sceneScript(payload)
        XCTAssertTrue(script.contains("jaeger:ios-scene"))
        XCTAssertTrue(script.contains("--jaeger-native-safe-area-top"))
        XCTAssertTrue(script.contains("--jaeger-status-trailing"))
        XCTAssertTrue(script.contains("--jaeger-status-island-bottom"))
    }

    func testDuoExternalStatusIslandStaysOffTheRightInset() {
        // 466×678 cover, clock/signal cluster on the trailing edge, UIKit insets still zero.
        let resolved = SafeAreaResolver.resolve(
            viewWidth: 466, viewHeight: 678,
            safeArea: .zero,
            statusBarHidden: false,
            statusBarX: 394, statusBarY: 28, statusBarWidth: 72, statusBarHeight: 124)
        XCTAssertEqual(resolved.insets, .zero)
        XCTAssertEqual(resolved.statusTrailing, 72, accuracy: 0.001)
        XCTAssertEqual(resolved.statusIslandBottom, 152, accuracy: 0.001)
        let payload = BridgeCodec.ScenePayload(
            geometry: SceneGeometry(width: 466, height: 678),
            safeArea: resolved.insets,
            appearance: .dark,
            statusTrailing: resolved.statusTrailing,
            statusIslandBottom: resolved.statusIslandBottom)
        let script = BridgeCodec.sceneScript(payload)
        XCTAssertTrue(script.contains("--jaeger-status-trailing"))
        XCTAssertFalse(script.contains("--jaeger-native-safe-area-right', s.right + 'px');\n          root.style.setProperty('--jaeger-status-trailing', 0"))
    }

    func testPortraitStatusBarGrowsTopInsetOnly() {
        let resolved = SafeAreaResolver.resolve(
            viewWidth: 402, viewHeight: 874,
            safeArea: EdgeInsetsValue(top: 47, left: 0, bottom: 34, right: 0),
            statusBarHidden: false,
            statusBarX: 0, statusBarY: 0, statusBarWidth: 402, statusBarHeight: 54)
        XCTAssertEqual(resolved.insets.top, 54, accuracy: 0.001)
        XCTAssertEqual(resolved.insets.right, 0, accuracy: 0.001)
        XCTAssertEqual(resolved.statusTrailing, 0, accuracy: 0.001)
        XCTAssertEqual(resolved.statusIslandBottom, 0, accuracy: 0.001)
    }

    func testFullHeightTrailingBarIsARightInsetNotAnIsland() {
        let resolved = SafeAreaResolver.resolve(
            viewWidth: 780, viewHeight: 360,
            safeArea: .zero,
            statusBarHidden: false,
            statusBarX: 730, statusBarY: 0, statusBarWidth: 50, statusBarHeight: 360)
        XCTAssertEqual(resolved.insets.right, 50, accuracy: 0.001)
        XCTAssertEqual(resolved.statusTrailing, 0, accuracy: 0.001)
    }

    func testViewportScriptAddsCover() {
        XCTAssertTrue(BridgeCodec.viewportFitCoverScript.contains("viewport-fit=cover"))
    }
}

final class ThemeAndRetryTests: XCTestCase {
    func testTokens() {
        XCTAssertEqual(JaegerThemeTokens.backgroundHex(for: .light), "#fcfcfc")
        XCTAssertEqual(JaegerThemeTokens.backgroundHex(for: .dark), "#121212")
        let light = JaegerThemeTokens.rgb("#fcfcfc")!
        XCTAssertEqual(light.red, 252.0 / 255.0, accuracy: 0.0001)
        XCTAssertNil(JaegerThemeTokens.rgb("#xyz"))
    }

    func testStartupRetryWindow() {
        var r = StartupRetry()
        let t0 = Date()
        XCTAssertFalse(r.shouldRetry(isCannotConnectToHost: true, isLoading: false, at: t0))
        r.begin(at: t0)
        XCTAssertTrue(r.shouldRetry(isCannotConnectToHost: true, isLoading: false, at: t0.addingTimeInterval(5)))
        XCTAssertFalse(r.shouldRetry(isCannotConnectToHost: false, isLoading: false, at: t0.addingTimeInterval(5)))
        XCTAssertFalse(r.shouldRetry(isCannotConnectToHost: true, isLoading: true, at: t0.addingTimeInterval(5)))
        XCTAssertFalse(r.shouldRetry(isCannotConnectToHost: true, isLoading: false, at: t0.addingTimeInterval(31)))
        r.finish()
        XCTAssertFalse(r.shouldRetry(isCannotConnectToHost: true, isLoading: false, at: t0.addingTimeInterval(1)))
    }
}


final class GatewayConfigTests: XCTestCase {
    private func makeDefaults() -> UserDefaults {
        let suite = "com.jenkinsrobotics.jaeger.ios.tests.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        return defaults
    }

    func testFallsBackToBundleDefaultThenPersistsOverride() throws {
        let defaults = makeDefaults()
        let config = GatewayConfig(defaults: defaults, defaultRaw: "https://hub.example.ts.net:8445/")
        XCTAssertEqual(try config.activeGatewayURL().absoluteString, "https://hub.example.ts.net:8445/?host=ios")
        XCTAssertEqual(config.editableGatewayString(), "https://hub.example.ts.net:8445/")

        let saved = try config.saveGateway("https://mac-studio.tailnet.ts.net:8445")
        XCTAssertEqual(saved.absoluteString, "https://mac-studio.tailnet.ts.net:8445?host=ios")
        XCTAssertEqual(try config.activeGatewayURL().absoluteString, "https://mac-studio.tailnet.ts.net:8445?host=ios")
        XCTAssertEqual(config.savedGateways().first, "https://mac-studio.tailnet.ts.net:8445")

        config.resetToDefault()
        XCTAssertEqual(try config.activeGatewayURL().absoluteString, "https://hub.example.ts.net:8445/?host=ios")
    }

    func testRemoteBundleIgnoresOldSimulatorPreference() throws {
        let defaults = makeDefaults()
        defaults.set(GatewayURL.defaultGateway, forKey: GatewayConfig.configuredURLKey)
        let config = GatewayConfig(defaults: defaults, defaultRaw: "https://hub.example.ts.net:8445/")
        XCTAssertEqual(try config.activeGatewayURL().host, "hub.example.ts.net")
        XCTAssertEqual(config.editableGatewayString(), "https://hub.example.ts.net:8445/")
        XCTAssertThrowsError(try config.saveGateway(GatewayURL.defaultGateway))
        let simulator = GatewayConfig(defaults: makeDefaults())
        XCTAssertTrue(GatewayURL.isLoopback(try simulator.activeGatewayURL()))
    }

    func testRejectsInsecureRemoteSave() {
        let defaults = makeDefaults()
        let config = GatewayConfig(defaults: defaults)
        XCTAssertThrowsError(try config.saveGateway("http://mac-studio.tailnet.ts.net:8445")) {
            XCTAssertEqual($0 as? GatewayURL.ValidationError, .insecureRemoteHost)
        }
    }

    func testICloudKeyValueSyncPropagatesAcrossDevices() throws {
        final class InMemoryCloud: GatewayCloudStore {
            var storage: [String: Any] = [:]
            func string(forKey aKey: String) -> String? { storage[aKey] as? String }
            func array(forKey aKey: String) -> [Any]? { storage[aKey] as? [Any] }
            func set(_ aString: String?, forKey aKey: String) { storage[aKey] = aString }
            func set(_ anArray: [Any]?, forKey aKey: String) { storage[aKey] = anArray }
            func removeObject(forKey aKey: String) { storage.removeValue(forKey: aKey) }
            @discardableResult func synchronize() -> Bool { true }
        }

        let cloud = InMemoryCloud()
        let duoDefaults = makeDefaults()
        let ipadDefaults = makeDefaults()

        // Device 1 (iPhone Duo) saves its Tailscale Gateway URL -> pushes to iCloud
        let duoConfig = GatewayConfig(defaults: duoDefaults, cloud: cloud)
        try duoConfig.saveGateway("https://my-mac.example.ts.net:8445")

        // Device 2 (iPad mini) boots fresh -> automatically pulls from iCloud
        let ipadConfig = GatewayConfig(defaults: ipadDefaults, cloud: cloud)
        XCTAssertEqual(try ipadConfig.activeGatewayURL().absoluteString, "https://my-mac.example.ts.net:8445?host=ios")
        XCTAssertTrue(ipadConfig.savedGateways().contains("https://my-mac.example.ts.net:8445"))

        // A stale simulator record from another device must not replace a real hub.
        cloud.set(GatewayURL.defaultGateway, forKey: GatewayConfig.configuredURLKey)
        let upgraded = GatewayConfig(defaults: ipadDefaults, cloud: cloud, defaultRaw: "https://hub.example.ts.net:8445/")
        XCTAssertEqual(try upgraded.activeGatewayURL().host, "my-mac.example.ts.net")
        XCTAssertFalse(upgraded.pullFromCloud())
    }
}
