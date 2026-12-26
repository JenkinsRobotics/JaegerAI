import AVFoundation
import Foundation

/// Manages native iOS/iPadOS `AVAudioSession` routing for live voice sessions
/// (AirPods / Bluetooth HFP + speakerphone fallback + clean deactivation when idle).
enum JaegerAudioSession {
    static func configure(mode: String) {
        let session = AVAudioSession.sharedInstance()
        do {
            if mode.lowercased() == "voice" {
                try session.setCategory(
                    .playAndRecord,
                    mode: .voiceChat,
                    options: [.defaultToSpeaker, .allowBluetoothHFP, .allowBluetoothA2DP]
                )
                try session.setActive(true)
            } else {
                try session.setActive(false, options: [.notifyOthersOnDeactivation])
            }
        } catch {
            // Audio session changes are best-effort (e.g., Simulator or backgrounded state).
        }
    }
}
