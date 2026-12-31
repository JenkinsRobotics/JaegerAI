import AppIntents
import Foundation
import UIKit

/// Notification posted when Siri, Spotlight, Shortcuts, Lock Screen Live Activities,
/// or the iPhone Action Button invokes a Jaeger App Intent.
extension Notification.Name {
    static let jaegerIntentAction = Notification.Name("com.jenkinsrobotics.jaeger.ios.intentAction")
}

struct AskJaegerIntent: AppIntent {
    static var title: LocalizedStringResource = "Ask Jaeger"
    static var description = IntentDescription("Open Jaeger and start a prompt.")
    static var openAppWhenRun: Bool = true

    @Parameter(title: "Prompt")
    var prompt: String?

    @MainActor
    func perform() async throws -> some IntentResult {
        var userInfo: [String: Any] = ["action": "ask"]
        if let prompt, !prompt.isEmpty { userInfo["prompt"] = prompt }
        NotificationCenter.default.post(name: .jaegerIntentAction, object: nil, userInfo: userInfo)
        return .result()
    }
}

struct OpenJaegerVoiceIntent: AppIntent {
    static var title: LocalizedStringResource = "Open Jaeger Voice"
    static var description = IntentDescription("Launch Jaeger ready for a voice conversation.")
    static var openAppWhenRun: Bool = true

    @MainActor
    func perform() async throws -> some IntentResult {
        NotificationCenter.default.post(name: .jaegerIntentAction, object: nil, userInfo: ["action": "voice"])
        return .result()
    }
}

struct RunJaegerRoutineIntent: AppIntent {
    static var title: LocalizedStringResource = "Run Jaeger Routine"
    static var description = IntentDescription("Trigger a named Jaeger routine from Shortcuts or Siri.")
    static var openAppWhenRun: Bool = true

    @Parameter(title: "Routine Name")
    var routineName: String

    @MainActor
    func perform() async throws -> some IntentResult {
        NotificationCenter.default.post(
            name: .jaegerIntentAction,
            object: nil,
            userInfo: ["action": "routine", "prompt": routineName]
        )
        return .result()
    }
}

struct ToggleJaegerEStopIntent: AppIntent {
    static var title: LocalizedStringResource = "Latch Jaeger E-Stop"
    static var description = IntentDescription("Immediately pause or stop active Jaeger agents and hardware.")
    static var openAppWhenRun: Bool = true

    @MainActor
    func perform() async throws -> some IntentResult {
        NotificationCenter.default.post(name: .jaegerIntentAction, object: nil, userInfo: ["action": "estop"])
        return .result()
    }
}

struct ApproveJaegerActionIntent: AppIntent {
    static var title: LocalizedStringResource = "Approve Pending Jaeger Action"
    static var description = IntentDescription("Approve the current pending Jaeger tool request.")
    static var openAppWhenRun: Bool = true

    @MainActor
    func perform() async throws -> some IntentResult {
        NotificationCenter.default.post(name: .jaegerIntentAction, object: nil, userInfo: ["action": "approve"])
        return .result()
    }
}

struct JaegerAppShortcuts: AppShortcutsProvider {
    static var appShortcuts: [AppShortcut] {
        AppShortcut(
            intent: AskJaegerIntent(),
            phrases: [
                "Ask \(.applicationName)",
                "Message \(.applicationName)",
            ],
            shortTitle: "Ask Jaeger",
            systemImageName: "message.fill"
        )
        AppShortcut(
            intent: OpenJaegerVoiceIntent(),
            phrases: [
                "Talk to \(.applicationName)",
                "Start \(.applicationName) voice",
            ],
            shortTitle: "Jaeger Voice",
            systemImageName: "waveform"
        )
        AppShortcut(
            intent: ToggleJaegerEStopIntent(),
            phrases: [
                "Stop \(.applicationName)",
                "Emergency stop \(.applicationName)",
            ],
            shortTitle: "Jaeger E-Stop",
            systemImageName: "hand.raised.fill"
        )
    }
}


@available(iOS 16.0, *)
struct TalkToJaegerIntent: AppIntent {
    static var title: LocalizedStringResource = "Talk to Jaeger"
    static var description = IntentDescription("Open or join the shared Jaeger voice session.")
    static var openAppWhenRun: Bool = true

    @MainActor
    func perform() async throws -> some IntentResult {
        if let url = URL(string: "jaeger://voice?door=ios_lock_widget") {
            await UIApplication.shared.open(url)
        }
        return .result()
    }
}
