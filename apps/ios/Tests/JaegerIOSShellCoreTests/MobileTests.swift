import XCTest
@testable import JaegerIOSShellCore

final class MobileTests: XCTestCase {
    func testStaleWidgetDoesNotClaimOnline() {
        let suite = UUID().uuidString
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        JaegerSharedStore.saveSnapshot(.init(gatewayOnline: true, activeAgents: 2, pendingApprovals: 1,
                                               updatedAt: Date(timeIntervalSince1970: 1)), defaults: defaults)
        let old = JaegerSharedStore.loadSnapshot(defaults: defaults)
        XCTAssertFalse(old.gatewayOnline)
        XCTAssertEqual(old.pendingApprovals, 0)
    }
}
