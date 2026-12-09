import XCTest
@testable import AppleShellCore

final class LiveActivityStateTests: XCTestCase {
    func testRunLifecycleTransitionsAndDynamicIslandVisibility() {
        let t0 = Date(timeIntervalSince1970: 1_000)
        var state = LiveActivityState(updatedAt: t0)
        XCTAssertFalse(state.shouldShowDynamicIsland)
        XCTAssertEqual(state.compactBadgeLabel, "Ready")

        state = LiveActivityReducer.reduce(state, event: .runStarted(sessionId: "s1", title: "Refactor"), at: t0)
        XCTAssertEqual(state.phase, .thinking)
        XCTAssertTrue(state.shouldShowDynamicIsland)

        state = LiveActivityReducer.reduce(state, event: .textDelta(sessionId: "s1", tokenIncrement: 12), at: t0)
        XCTAssertEqual(state.phase, .streaming)
        XCTAssertEqual(state.tokenCount, 12)
        XCTAssertEqual(state.compactBadgeLabel, "12 tok")

        state = LiveActivityReducer.reduce(state, event: .toolStarted(sessionId: "s1", toolName: "shell"), at: t0)
        XCTAssertEqual(state.phase, .toolRunning)
        XCTAssertEqual(state.compactBadgeLabel, "shell")

        state = LiveActivityReducer.reduce(state, event: .approvalRequested(sessionId: "s1", toolName: "git_push"), at: t0)
        XCTAssertEqual(state.phase, .awaitingApproval)
        XCTAssertEqual(state.pendingApprovals, 1)
        XCTAssertTrue(state.shouldShowDynamicIsland)

        state = LiveActivityReducer.reduce(state, event: .approvalResolved(sessionId: "s1"), at: t0)
        XCTAssertEqual(state.phase, .streaming)
        XCTAssertEqual(state.pendingApprovals, 0)

        state = LiveActivityReducer.reduce(state, event: .runCompleted(sessionId: "s1"), at: t0)
        XCTAssertEqual(state.phase, .completed)
        XCTAssertFalse(state.shouldShowDynamicIsland)
        XCTAssertEqual(state.compactBadgeLabel, "Done")
    }
}
