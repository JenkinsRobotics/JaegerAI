import AppIntents
import Foundation
import UIKit

/// Deliver once to the unlocked foreground scene, including a cold start.
@MainActor enum ShortcutInbox {
    private static var pending: (String, String?, Date)?
    static func send(_ action: String, _ prompt: String? = nil) {
        pending = (action, prompt, Date())
        for case let scene as UIWindowScene in UIApplication.shared.connectedScenes
            where scene.activationState == .foregroundActive {
            if let controller = scene.keyWindow?.rootViewController as? JaegerWebViewController {
                drain(controller)
                break
            }
        }
    }
    static func drain(_ controller: JaegerWebViewController) {
        guard let (action, prompt, time) = pending else { return }
        pending = nil
        if Date().timeIntervalSince(time) < 30 { controller.receiveShortcut(action, prompt: prompt) }
    }
}

struct AskJaegerIntent: AppIntent {
    static var title: LocalizedStringResource = "Ask Jaeger"
    static var description = IntentDescription("Open Jaeger and start a prompt.")
    static var openAppWhenRun: Bool = true

    @Parameter(title: "Prompt")
    var prompt: String?

    @MainActor
    func perform() async throws -> some IntentResult {
        ShortcutInbox.send("ask", prompt)
        return .result()
    }
}

struct OpenJaegerVoiceIntent: AppIntent {
    static var title: LocalizedStringResource = "Open Jaeger Voice"
    static var description = IntentDescription("Launch Jaeger ready for a voice conversation.")
    static var openAppWhenRun: Bool = true

    @MainActor
    func perform() async throws -> some IntentResult {
        ShortcutInbox.send("voice")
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
        ShortcutInbox.send("routine", routineName)
        return .result()
    }
}

struct ToggleJaegerEStopIntent: AppIntent {
    static var title: LocalizedStringResource = "Latch Jaeger E-Stop"
    static var description = IntentDescription("Immediately pause or stop active Jaeger agents and hardware.")
    static var openAppWhenRun: Bool = true

    @MainActor
    func perform() async throws -> some IntentResult {
        ShortcutInbox.send("estop")
        return .result()
    }
}

struct ApproveJaegerActionIntent: AppIntent {
    static var title: LocalizedStringResource = "Review Pending Jaeger Action"
    static var description = IntentDescription("Open Jaeger to review a pending tool request.")
    static var openAppWhenRun: Bool = true

    @MainActor
    func perform() async throws -> some IntentResult {
        ShortcutInbox.send("approve")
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
