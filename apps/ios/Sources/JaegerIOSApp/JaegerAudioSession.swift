import AVFoundation
import Foundation

/// Manages native iOS/iPadOS `AVAudioSession` routing for live voice sessions
/// (AirPods / Bluetooth HFP + speakerphone fallback + clean deactivation when idle).
enum JaegerAudioSession {
    static func configure(mode: String) {
        let session = AVAudioSession.sharedInstance()
        if mode.lowercased() == "voice" {
            let activate = {
                do {
                    try session.setCategory(
                        .playAndRecord,
                        mode: .voiceChat,
                        options: [.defaultToSpeaker, .allowBluetoothHFP, .allowBluetoothA2DP]
                    )
                    try session.setActive(true)
                } catch {
                    // Audio session changes are best-effort (e.g., Simulator or backgrounded state).
                }
            }
            if AVAudioApplication.shared.recordPermission == .undetermined {
                AVAudioApplication.requestRecordPermission { granted in
                    if granted { activate() }
                }
            } else if AVAudioApplication.shared.recordPermission == .granted {
                activate()
            }
            return
        }
        do {
            try session.setActive(false, options: [.notifyOthersOnDeactivation])
        } catch {
            // Audio session changes are best-effort (e.g., Simulator or backgrounded state).
        }
    }
}
