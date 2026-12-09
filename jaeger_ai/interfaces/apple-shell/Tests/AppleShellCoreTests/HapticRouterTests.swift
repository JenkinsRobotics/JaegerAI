import XCTest
@testable import AppleShellCore

final class HapticRouterTests: XCTestCase {
    func testEventToHapticPatternMapping() {
        XCTAssertEqual(HapticRouter.pattern(forEvent: "run.started"), .impactLight)
        XCTAssertEqual(HapticRouter.pattern(forEvent: "run.completed"), .notificationSuccess)
        XCTAssertEqual(HapticRouter.pattern(forEvent: "run.failed"), .notificationError)
        XCTAssertEqual(HapticRouter.pattern(forEvent: "approval.requested"), .notificationWarning)
        XCTAssertEqual(HapticRouter.pattern(forEvent: "approval.resolved"), .impactMedium)
        XCTAssertEqual(HapticRouter.pattern(forEvent: "tool.started"), .selection)
        XCTAssertEqual(HapticRouter.pattern(forEvent: "haptic.custom", payload: ["pattern": "impactHeavy"]), .impactHeavy)
        XCTAssertNil(HapticRouter.pattern(forEvent: "text.delta"))
    }
}
