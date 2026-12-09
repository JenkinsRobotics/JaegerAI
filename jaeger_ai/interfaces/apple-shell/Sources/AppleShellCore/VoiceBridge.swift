import Foundation

public enum VoiceSessionPhase: String, Codable, Sendable, Equatable {
    case idle
    case requestingPermission
    case listening
    case speaking
    case duplex
    case interrupted
    case error
}

public struct VoiceSessionState: Equatable, Sendable {
    public let phase: VoiceSessionPhase
    public let isMuted: Bool
    public let inputRMS: Double
    public let outputRMS: Double
    public let sampleRate: Double
    public let lastError: String?

    public init(
        phase: VoiceSessionPhase = .idle,
        isMuted: Bool = false,
        inputRMS: Double = 0,
        outputRMS: Double = 0,
        sampleRate: Double = 48_000,
        lastError: String? = nil
    ) {
        self.phase = phase
        self.isMuted = isMuted
        self.inputRMS = inputRMS
        self.outputRMS = outputRMS
        self.sampleRate = sampleRate
        self.lastError = lastError
    }

    public var isCaptureActive: Bool {
        !isMuted && (phase == .listening || phase == .duplex)
    }

    public var isPlaybackActive: Bool {
        phase == .speaking || phase == .duplex
    }
}

public enum VoiceSessionAction: Equatable, Sendable {
    case requestPermission
    case startListening(sampleRate: Double)
    case startDuplex(sampleRate: Double)
    case beginSpeaking
    case finishSpeaking
    case bargeInDetected
    case setMuted(Bool)
    case updateInputLevel(rms: Double)
    case updateOutputLevel(rms: Double)
    case audioRouteInterrupted
    case audioRouteResumed
    case stop
    case fail(String)
}

public enum VoiceSessionReducer {
    public static func reduce(_ state: VoiceSessionState, action: VoiceSessionAction) -> VoiceSessionState {
        switch action {
        case .requestPermission:
            return VoiceSessionState(
                phase: .requestingPermission,
                isMuted: state.isMuted,
                inputRMS: 0,
                outputRMS: 0,
                sampleRate: state.sampleRate,
                lastError: nil
            )
        case .startListening(let sampleRate):
            return VoiceSessionState(
                phase: .listening,
                isMuted: state.isMuted,
                inputRMS: 0,
                outputRMS: state.outputRMS,
                sampleRate: max(8_000, sampleRate),
                lastError: nil
            )
        case .startDuplex(let sampleRate):
            return VoiceSessionState(
                phase: .duplex,
                isMuted: state.isMuted,
                inputRMS: 0,
                outputRMS: 0,
                sampleRate: max(8_000, sampleRate),
                lastError: nil
            )
        case .beginSpeaking:
            let nextPhase: VoiceSessionPhase = state.phase == .listening || state.phase == .duplex ? .duplex : .speaking
            return VoiceSessionState(
                phase: nextPhase,
                isMuted: state.isMuted,
                inputRMS: state.inputRMS,
                outputRMS: state.outputRMS,
                sampleRate: state.sampleRate,
                lastError: nil
            )
        case .finishSpeaking:
            let nextPhase: VoiceSessionPhase = state.phase == .duplex ? .listening : .idle
            return VoiceSessionState(
                phase: nextPhase,
                isMuted: state.isMuted,
                inputRMS: state.inputRMS,
                outputRMS: 0,
                sampleRate: state.sampleRate,
                lastError: state.lastError
            )
        case .bargeInDetected:
            guard state.phase == .speaking || state.phase == .duplex else { return state }
            return VoiceSessionState(
                phase: .listening,
                isMuted: false,
                inputRMS: state.inputRMS,
                outputRMS: 0,
                sampleRate: state.sampleRate,
                lastError: nil
            )
        case .setMuted(let muted):
            return VoiceSessionState(
                phase: state.phase,
                isMuted: muted,
                inputRMS: muted ? 0 : state.inputRMS,
                outputRMS: state.outputRMS,
                sampleRate: state.sampleRate,
                lastError: state.lastError
            )
        case .updateInputLevel(let rms):
            let clamped = state.isMuted ? 0 : min(1.0, max(0.0, rms))
            return VoiceSessionState(
                phase: state.phase,
                isMuted: state.isMuted,
                inputRMS: clamped,
                outputRMS: state.outputRMS,
                sampleRate: state.sampleRate,
                lastError: state.lastError
            )
        case .updateOutputLevel(let rms):
            let clamped = min(1.0, max(0.0, rms))
            return VoiceSessionState(
                phase: state.phase,
                isMuted: state.isMuted,
                inputRMS: state.inputRMS,
                outputRMS: clamped,
                sampleRate: state.sampleRate,
                lastError: state.lastError
            )
        case .audioRouteInterrupted:
            guard state.phase != .idle else { return state }
            return VoiceSessionState(
                phase: .interrupted,
                isMuted: state.isMuted,
                inputRMS: 0,
                outputRMS: 0,
                sampleRate: state.sampleRate,
                lastError: state.lastError
            )
        case .audioRouteResumed:
            guard state.phase == .interrupted else { return state }
            return VoiceSessionState(
                phase: .duplex,
                isMuted: state.isMuted,
                inputRMS: 0,
                outputRMS: 0,
                sampleRate: state.sampleRate,
                lastError: nil
            )
        case .stop:
            return VoiceSessionState(
                phase: .idle,
                isMuted: false,
                inputRMS: 0,
                outputRMS: 0,
                sampleRate: state.sampleRate,
                lastError: nil
            )
        case .fail(let message):
            return VoiceSessionState(
                phase: .error,
                isMuted: state.isMuted,
                inputRMS: 0,
                outputRMS: 0,
                sampleRate: state.sampleRate,
                lastError: message
            )
        }
    }

    public static func normalizedDecibels(fromRMS rms: Double) -> Double {
        let clamped = max(1e-7, min(1.0, rms))
        let db = 20.0 * log10(clamped)
        return max(-80.0, min(0.0, db))
    }
}
