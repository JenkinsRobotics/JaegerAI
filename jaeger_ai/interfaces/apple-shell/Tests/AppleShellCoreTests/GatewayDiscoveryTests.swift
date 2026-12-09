import XCTest
@testable import AppleShellCore

final class GatewayDiscoveryTests: XCTestCase {
    func testClassifyHostAcrossLoopbackBonjourTailscaleAndRemote() {
        XCTAssertEqual(GatewayURLPolicy.classifyHost("127.0.0.1"), .loopback)
        XCTAssertEqual(GatewayURLPolicy.classifyHost("localhost"), .loopback)
        XCTAssertEqual(GatewayURLPolicy.classifyHost("mac-studio.local"), .bonjourLAN)
        XCTAssertEqual(GatewayURLPolicy.classifyHost("192.168.1.42"), .bonjourLAN)
        XCTAssertEqual(GatewayURLPolicy.classifyHost("10.0.4.12"), .bonjourLAN)
        XCTAssertEqual(GatewayURLPolicy.classifyHost("172.20.10.2"), .bonjourLAN)
        XCTAssertEqual(GatewayURLPolicy.classifyHost("100.64.0.12"), .tailscale)
        XCTAssertEqual(GatewayURLPolicy.classifyHost("100.127.255.1"), .tailscale)
        XCTAssertEqual(GatewayURLPolicy.classifyHost("studio-node.tailnet.ts.net"), .tailscale)
        XCTAssertEqual(GatewayURLPolicy.classifyHost("api.example.com"), .remoteHTTPS)
        XCTAssertNil(GatewayURLPolicy.classifyHost("   "))
    }

    func testValidateAllowsSecureRemoteAndRejectsInsecureRemoteOrCredentials() {
        XCTAssertNotNil(GatewayURLPolicy.validate("http://127.0.0.1:8790"))
        XCTAssertNotNil(GatewayURLPolicy.validate("http://mac-mini.local:33418"))
        XCTAssertNotNil(GatewayURLPolicy.validate("http://100.88.12.4:33418"))
        XCTAssertNotNil(GatewayURLPolicy.validate("https://studio.tail123.ts.net"))
        XCTAssertNotNil(GatewayURLPolicy.validate("https://gateway.example.com:8443"))

        XCTAssertNil(GatewayURLPolicy.validate("http://gateway.example.com:33418"))
        XCTAssertNil(GatewayURLPolicy.validate("http://user:pass@127.0.0.1:8790"))
        XCTAssertNil(GatewayURLPolicy.validate("ftp://127.0.0.1:8790"))
        XCTAssertNil(GatewayURLPolicy.validate("not a url"))
    }

    func testBonjourResolutionAndRegistryPriorityOrdering() {
        let remote = GatewayURLPolicy.validate("https://gw.example.com", name: "Cloud")!
        let tailscale = GatewayURLPolicy.validate("http://100.75.1.10:33418", name: "Tailnet")!
        let bonjour = GatewayURLPolicy.resolveFromBonjour(
            name: "Studio Mac",
            host: "studio-mac.local.",
            port: 33418,
            txt: ["version": "1.0.9"]
        )!
        let loopback = GatewayURLPolicy.validate("http://127.0.0.1:8790", name: "Local")!

        var registry = GatewayRegistry()
        registry.upsert(remote)
        registry.upsert(tailscale)
        registry.upsert(bonjour)
        registry.upsert(loopback)

        XCTAssertEqual(registry.endpoints.map(\.kind), [.loopback, .bonjourLAN, .tailscale, .remoteHTTPS])
        XCTAssertEqual(registry.preferredEndpoint?.kind, .loopback)
        XCTAssertEqual(bonjour.txtMetadata["version"], "1.0.9")

        registry.remove(id: loopback.id)
        XCTAssertEqual(registry.preferredEndpoint?.kind, .bonjourLAN)
    }
}
