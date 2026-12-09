import XCTest
@testable import AppleShellCore

final class VoiceBridgeTests: XCTestCase {
    func testDuplexBargeInMuteAndInterruptionTransitions() {
        var state = VoiceSessionState()
        XCTAssertFalse(state.isCaptureActive)

        state = VoiceSessionReducer.reduce(state, action: .startDuplex(sampleRate: 48_000))
        XCTAssertEqual(state.phase, .duplex)
        XCTAssertTrue(state.isCaptureActive)
        XCTAssertTrue(state.isPlaybackActive)

        state = VoiceSessionReducer.reduce(state, action: .updateInputLevel(rms: 0.5))
        XCTAssertEqual(state.inputRMS, 0.5, accuracy: 0.001)

        state = VoiceSessionReducer.reduce(state, action: .bargeInDetected)
        XCTAssertEqual(state.phase, .listening)
        XCTAssertEqual(state.outputRMS, 0)

        state = VoiceSessionReducer.reduce(state, action: .setMuted(true))
        XCTAssertFalse(state.isCaptureActive)
        XCTAssertEqual(state.inputRMS, 0)

        state = VoiceSessionReducer.reduce(state, action: .audioRouteInterrupted)
        XCTAssertEqual(state.phase, .interrupted)

        state = VoiceSessionReducer.reduce(state, action: .audioRouteResumed)
        XCTAssertEqual(state.phase, .duplex)

        state = VoiceSessionReducer.reduce(state, action: .stop)
        XCTAssertEqual(state.phase, .idle)
    }

    func testDecibelConversionBounds() {
        XCTAssertEqual(VoiceSessionReducer.normalizedDecibels(fromRMS: 1.0), 0.0, accuracy: 0.001)
        XCTAssertEqual(VoiceSessionReducer.normalizedDecibels(fromRMS: 0.0), -80.0, accuracy: 0.001)
    }
}
