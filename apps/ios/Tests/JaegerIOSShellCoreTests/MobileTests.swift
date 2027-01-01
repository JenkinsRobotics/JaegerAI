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

extension MobileTests {
    func testKeyboardCostsOnlyDockedIntersection() {
        let cover = CGRect(x: 0, y: 0, width: 293, height: 427)
        XCTAssertEqual(KeyboardBounds.overlap(cover, CGRect(x: 0, y: 193, width: 293, height: 234)), 234)
        XCTAssertEqual(KeyboardBounds.overlap(cover, CGRect(x: 300, y: 150, width: 293, height: 300)), 0)
        XCTAssertEqual(KeyboardBounds.overlap(cover, CGRect(x: 0, y: 50, width: 200, height: 175)), 0)
        XCTAssertEqual(KeyboardBounds.overlap(cover, CGRect(x: 0, y: 400, width: 293, height: 27)), 0)
    }
}
