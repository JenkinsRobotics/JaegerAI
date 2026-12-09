import XCTest
@testable import AppleShellCore

final class BridgeProtocolTests: XCTestCase {
    func testParseValidAndInvalidBridgeMessages() {
        let valid: [String: Any] = [
            "id": "ab-1-100",
            "method": "gateway.select",
            "params": ["url": "http://127.0.0.1:8790", "auto": true],
        ]
        let parsed = BridgeIncomingMessage.parse(body: valid)
        XCTAssertEqual(
            parsed,
            .success(BridgeIncomingMessage(
                id: "ab-1-100",
                method: .gatewaySelect,
                params: ["url": "http://127.0.0.1:8790", "auto": "true"]
            ))
        )

        XCTAssertEqual(BridgeIncomingMessage.parse(body: nil), .failure(.invalidEnvelope))
        XCTAssertEqual(
            BridgeIncomingMessage.parse(body: ["id": "1", "method": "evil.eval"]),
            .failure(.unknownMethod("evil.eval"))
        )
    }

    func testBootstrapAndReplyScriptGeneration() {
        let boot = BridgeScriptFactory.bootstrapJS(
            platform: "ios",
            reducedTransparency: true,
            reducedMotion: false,
            highContrast: true
        )
        XCTAssertTrue(boot.contains("window.jaegerBridge"))
        XCTAssertTrue(boot.contains("data-jaeger-host', 'ios'"))
        XCTAssertTrue(boot.contains("data-reduced-transparency', 'true'"))
        XCTAssertTrue(boot.contains("data-high-contrast', 'true'"))

        let reply = BridgeScriptFactory.replyJS(id: "ab-1", ok: true, resultObject: ["saved": true])
        XCTAssertNotNil(reply)
        XCTAssertTrue(reply!.contains("__jaegerBridgeReceiveReply"))
        XCTAssertTrue(reply!.contains("\"saved\":true"))

        let event = BridgeScriptFactory.eventJS(
            seq: 7,
            event: "run.completed",
            sessionId: "sess_1",
            payload: ["ok": true]
        )
        XCTAssertNotNil(event)
        XCTAssertTrue(event!.contains("__jaegerBridgeEmitEvent"))
        XCTAssertTrue(event!.contains("\"session_id\":\"sess_1\""))
    }

    func testBridgeOriginPolicyAcceptsMainFrameMatchingActiveEndpointOnly() {
        let endpoint = GatewayURLPolicy.validate("https://studio.tail123.ts.net")!

        XCTAssertTrue(BridgeOriginPolicy.accepts(
            BridgeFrameOrigin(isMainFrame: true, scheme: "https", host: "studio.tail123.ts.net", port: 0),
            activeEndpoint: endpoint
        ))
        XCTAssertFalse(BridgeOriginPolicy.accepts(
            BridgeFrameOrigin(isMainFrame: false, scheme: "https", host: "studio.tail123.ts.net", port: 443),
            activeEndpoint: endpoint
        ))
        XCTAssertFalse(BridgeOriginPolicy.accepts(
            BridgeFrameOrigin(isMainFrame: true, scheme: "http", host: "studio.tail123.ts.net", port: 80),
            activeEndpoint: endpoint
        ))
        XCTAssertFalse(BridgeOriginPolicy.accepts(
            BridgeFrameOrigin(isMainFrame: true, scheme: "https", host: "evil.example.com", port: 443),
            activeEndpoint: endpoint
        ))
        XCTAssertFalse(BridgeOriginPolicy.accepts(
            BridgeFrameOrigin(isMainFrame: true, scheme: "https", host: "studio.tail123.ts.net", port: 443),
            activeEndpoint: nil
        ))
    }

    func testNavigationDecisionHandlesSameOriginExternalAndBlockedSchemes() {
        let endpoint = GatewayURLPolicy.validate("http://192.168.1.10:8790")!

        XCTAssertEqual(
            BridgeOriginPolicy.navigationDecision(for: URL(string: "about:blank"), activeEndpoint: endpoint, isMainFrame: true),
            .allow
        )
        XCTAssertEqual(
            BridgeOriginPolicy.navigationDecision(for: URL(string: "http://192.168.1.10:8790/#chat"), activeEndpoint: endpoint, isMainFrame: true),
            .allow
        )
        XCTAssertEqual(
            BridgeOriginPolicy.navigationDecision(for: URL(string: "https://github.com"), activeEndpoint: endpoint, isMainFrame: true),
            .openExternally
        )
        XCTAssertEqual(
            BridgeOriginPolicy.navigationDecision(for: URL(string: "file:///etc/passwd"), activeEndpoint: endpoint, isMainFrame: true),
            .cancel
        )
        XCTAssertEqual(
            BridgeOriginPolicy.navigationDecision(for: URL(string: "javascript:alert(1)"), activeEndpoint: endpoint, isMainFrame: true),
            .cancel
        )
    }

    func testInitialEndpointPolicyDoesNotForceLoopbackOnIOSWhenUnconfigured() {
        XCTAssertNil(InitialEndpointPolicy.resolveInitialEndpoint(isIOS: true, savedURL: nil, discovered: []))

        let macDefault = InitialEndpointPolicy.resolveInitialEndpoint(isIOS: false, savedURL: nil, discovered: [])
        XCTAssertEqual(macDefault?.url.absoluteString, "http://127.0.0.1:8790")

        let discovered = [GatewayURLPolicy.validate("http://192.168.1.25:33418", name: "Mac")!]
        let iosDiscovered = InitialEndpointPolicy.resolveInitialEndpoint(isIOS: true, savedURL: nil, discovered: discovered)
        XCTAssertEqual(iosDiscovered?.url.absoluteString, "http://192.168.1.25:33418")

        let iosSaved = InitialEndpointPolicy.resolveInitialEndpoint(
            isIOS: true,
            savedURL: "https://my-mac.tail1.ts.net",
            discovered: discovered
        )
        XCTAssertEqual(iosSaved?.url.absoluteString, "https://my-mac.tail1.ts.net")
    }
}
