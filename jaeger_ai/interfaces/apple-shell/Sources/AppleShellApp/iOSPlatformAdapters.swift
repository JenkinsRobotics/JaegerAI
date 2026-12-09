import AppleShellCore
import AVFoundation
import Foundation
import UserNotifications

enum PlatformAudioError: Error, LocalizedError {
    case unavailableInputFormat

    var errorDescription: String? {
        switch self {
        case .unavailableInputFormat:
            return "Audio input channel format is unavailable"
        }
    }
}

#if os(iOS)
import ActivityKit
import CoreHaptics
import UIKit

@available(iOS 16.2, *)
struct JaegerRunAttributes: ActivityAttributes {
    public struct ContentState: Codable, Hashable {
        var phase: String
        var statusSummary: String
        var tokenCount: Int
        var pendingApprovals: Int
        var activeToolName: String?
    }

    var sessionId: String
    var sessionTitle: String
}

@MainActor
final class PlatformCapabilitiesAdapter: NSObject, UNUserNotificationCenterDelegate {
    private var hapticEngine: CHHapticEngine?
    private var audioEngine: AVAudioEngine?
    private var liveActivityID: String?
    nonisolated(unsafe) private var interruptionObserver: NSObjectProtocol?
    nonisolated(unsafe) private var accessibilityObservers: [NSObjectProtocol] = []

    var onApprovalAction: ((String, String) -> Void)?
    var onAudioInterruption: ((Bool) -> Void)?
    var onAccessibilityChanged: (() -> Void)?

    override init() {
        super.init()
        configureNotifications()
        observeAccessibilityChanges()
    }

    deinit {
        if let interruptionObserver {
            NotificationCenter.default.removeObserver(interruptionObserver)
        }
        for observer in accessibilityObservers {
            NotificationCenter.default.removeObserver(observer)
        }
    }

    func requestNotificationAuthorization() {
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound, .badge]) { _, _ in }
    }

    func triggerHaptic(_ pattern: HapticPattern) {
        switch pattern {
        case .impactLight:
            UIImpactFeedbackGenerator(style: .light).impactOccurred()
        case .impactMedium:
            UIImpactFeedbackGenerator(style: .medium).impactOccurred()
        case .impactHeavy:
            UIImpactFeedbackGenerator(style: .heavy).impactOccurred()
        case .selection:
            UISelectionFeedbackGenerator().selectionChanged()
        case .notificationSuccess:
            UINotificationFeedbackGenerator().notificationOccurred(.success)
        case .notificationWarning:
            UINotificationFeedbackGenerator().notificationOccurred(.warning)
        case .notificationError:
            UINotificationFeedbackGenerator().notificationOccurred(.error)
        }
        if hapticEngine == nil, CHHapticEngine.capabilitiesForHardware().supportsHaptics {
            hapticEngine = try? CHHapticEngine()
            try? hapticEngine?.start()
        }
    }

    func syncLiveActivity(_ state: LiveActivityState) {
        guard #available(iOS 16.2, *), ActivityAuthorizationInfo().areActivitiesEnabled else { return }
        let contentState = JaegerRunAttributes.ContentState(
            phase: state.phase.rawValue,
            statusSummary: state.statusSummary,
            tokenCount: state.tokenCount,
            pendingApprovals: state.pendingApprovals,
            activeToolName: state.activeToolName
        )
        let currentID = liveActivityID
        let shouldShow = state.shouldShowDynamicIsland
        let sessionId = state.sessionId
        let sessionTitle = state.sessionTitle
        Task.detached { [weak self] in
            let nextID = await Self.applyActivityUpdate(
                currentID: currentID,
                shouldShow: shouldShow,
                contentState: contentState,
                sessionId: sessionId,
                sessionTitle: sessionTitle
            )
            await MainActor.run {
                self?.liveActivityID = nextID
            }
        }
    }

    @available(iOS 16.2, *)
    nonisolated private static func applyActivityUpdate(
        currentID: String?,
        shouldShow: Bool,
        contentState: JaegerRunAttributes.ContentState,
        sessionId: String,
        sessionTitle: String
    ) async -> String? {
        if let currentID,
           let existing = Activity<JaegerRunAttributes>.activities.first(where: { $0.id == currentID }) {
            if shouldShow {
                await existing.update(ActivityContent(state: contentState, staleDate: nil))
                return currentID
            } else {
                await existing.end(ActivityContent(state: contentState, staleDate: nil), dismissalPolicy: .default)
                return nil
            }
        } else if shouldShow {
            let attrs = JaegerRunAttributes(sessionId: sessionId, sessionTitle: sessionTitle)
            let activity = try? Activity.request(
                attributes: attrs,
                content: ActivityContent(state: contentState, staleDate: nil)
            )
            return activity?.id
        }
        return currentID
    }

    func startDuplexAudio(onLevel: @escaping @Sendable (Double) -> Void) throws -> Double {
        stopDuplexAudio()

        let session = AVAudioSession.sharedInstance()
        try session.setCategory(.playAndRecord, mode: .voiceChat, options: [.defaultToSpeaker, .allowBluetoothHFP])
        try session.setActive(true)
        observeAudioInterruptions(session: session)

        let engine = AVAudioEngine()
        let input = engine.inputNode
        let format = input.outputFormat(forBus: 0)
        guard format.channelCount > 0, format.sampleRate > 0 else {
            throw PlatformAudioError.unavailableInputFormat
        }
        input.installTap(onBus: 0, bufferSize: 1024, format: format) { buffer, _ in
            guard let channel = buffer.floatChannelData?[0] else { return }
            let count = Int(buffer.frameLength)
            guard count > 0 else { return }
            var sum: Float = 0
            for i in 0..<count { sum += channel[i] * channel[i] }
            onLevel(sqrt(Double(sum) / Double(count)))
        }
        try engine.start()
        audioEngine = engine
        return format.sampleRate
    }

    func stopDuplexAudio() {
        if let interruptionObserver {
            NotificationCenter.default.removeObserver(interruptionObserver)
            self.interruptionObserver = nil
        }
        if let engine = audioEngine {
            engine.inputNode.removeTap(onBus: 0)
            engine.stop()
            engine.reset()
            audioEngine = nil
        }
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
    }

    func isReduceTransparencyEnabled() -> Bool {
        UIAccessibility.isReduceTransparencyEnabled
    }

    func isReduceMotionEnabled() -> Bool {
        UIAccessibility.isReduceMotionEnabled
    }

    func isHighContrastEnabled() -> Bool {
        UIAccessibility.isDarkerSystemColorsEnabled
    }

    private func observeAudioInterruptions(session: AVAudioSession) {
        if let interruptionObserver {
            NotificationCenter.default.removeObserver(interruptionObserver)
        }
        interruptionObserver = NotificationCenter.default.addObserver(
            forName: AVAudioSession.interruptionNotification,
            object: session,
            queue: .main
        ) { [weak self] notification in
            let rawType = notification.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt
            let type = rawType.flatMap(AVAudioSession.InterruptionType.init(rawValue:))
            Task { @MainActor [weak self] in
                guard let self, let type else { return }
                switch type {
                case .began:
                    self.onAudioInterruption?(true)
                case .ended:
                    try? AVAudioSession.sharedInstance().setActive(true)
                    self.onAudioInterruption?(false)
                @unknown default:
                    break
                }
            }
        }
    }

    private func observeAccessibilityChanges() {
        let names: [Notification.Name] = [
            UIAccessibility.reduceTransparencyStatusDidChangeNotification,
            UIAccessibility.reduceMotionStatusDidChangeNotification,
            UIAccessibility.darkerSystemColorsStatusDidChangeNotification,
        ]
        for name in names {
            let token = NotificationCenter.default.addObserver(forName: name, object: nil, queue: .main) { [weak self] _ in
                Task { @MainActor [weak self] in
                    self?.onAccessibilityChanged?()
                }
            }
            accessibilityObservers.append(token)
        }
    }

    private func configureNotifications() {
        let center = UNUserNotificationCenter.current()
        center.delegate = self
        let approve = UNNotificationAction(identifier: "JAEGER_APPROVE", title: "Approve", options: [.authenticationRequired])
        let deny = UNNotificationAction(identifier: "JAEGER_DENY", title: "Deny", options: [.destructive])
        let category = UNNotificationCategory(
            identifier: "JAEGER_APPROVAL",
            actions: [approve, deny],
            intentIdentifiers: [],
            options: []
        )
        center.setNotificationCategories([category])
    }

    nonisolated func userNotificationCenter(
        _ center: UNUserNotificationCenter,
        willPresent notification: UNNotification,
        withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void
    ) {
        completionHandler([.banner, .sound])
    }

    nonisolated func userNotificationCenter(
        _ center: UNUserNotificationCenter,
        didReceive response: UNNotificationResponse,
        withCompletionHandler completionHandler: @escaping () -> Void
    ) {
        let action = response.actionIdentifier
        let approvalId = response.notification.request.content.userInfo["approval_id"] as? String
            ?? response.notification.request.identifier
        let decision: String?
        switch action {
        case "JAEGER_APPROVE":
            decision = "approve"
        case "JAEGER_DENY":
            decision = "deny"
        default:
            decision = nil
        }
        if let decision {
            Task { @MainActor [weak self] in
                self?.onApprovalAction?(approvalId, decision)
            }
        }
        completionHandler()
    }
}
#elseif os(macOS)
import AppKit

@MainActor
final class PlatformCapabilitiesAdapter: NSObject, UNUserNotificationCenterDelegate {
    private var audioEngine: AVAudioEngine?
    nonisolated(unsafe) private var accessibilityObserver: NSObjectProtocol?

    var onApprovalAction: ((String, String) -> Void)?
    var onAudioInterruption: ((Bool) -> Void)?
    var onAccessibilityChanged: (() -> Void)?

    override init() {
        super.init()
        if Bundle.main.bundleIdentifier != nil {
            let center = UNUserNotificationCenter.current()
            center.delegate = self
            let approve = UNNotificationAction(identifier: "JAEGER_APPROVE", title: "Approve", options: [.authenticationRequired])
            let deny = UNNotificationAction(identifier: "JAEGER_DENY", title: "Deny", options: [.destructive])
            let category = UNNotificationCategory(
                identifier: "JAEGER_APPROVAL",
                actions: [approve, deny],
                intentIdentifiers: [],
                options: []
            )
            center.setNotificationCategories([category])
        }
        accessibilityObserver = NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.accessibilityDisplayOptionsDidChangeNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            Task { @MainActor [weak self] in
                self?.onAccessibilityChanged?()
            }
        }
    }

    deinit {
        if let accessibilityObserver {
            NSWorkspace.shared.notificationCenter.removeObserver(accessibilityObserver)
        }
    }

    func requestNotificationAuthorization() {
        guard Bundle.main.bundleIdentifier != nil else { return }
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound, .badge]) { _, _ in }
    }

    func triggerHaptic(_ pattern: HapticPattern) {
        NSHapticFeedbackManager.defaultPerformer.perform(.generic, performanceTime: .now)
    }

    func syncLiveActivity(_ state: LiveActivityState) {
        // Dynamic Island / ActivityKit is iOS-only; state remains tracked in ShellAppCoordinator.
    }

    func startDuplexAudio(onLevel: @escaping @Sendable (Double) -> Void) throws -> Double {
        stopDuplexAudio()
        let engine = AVAudioEngine()
        let input = engine.inputNode
        let format = input.outputFormat(forBus: 0)
        guard format.channelCount > 0, format.sampleRate > 0 else {
            throw PlatformAudioError.unavailableInputFormat
        }
        input.installTap(onBus: 0, bufferSize: 1024, format: format) { buffer, _ in
            guard let channel = buffer.floatChannelData?[0] else { return }
            let count = Int(buffer.frameLength)
            guard count > 0 else { return }
            var sum: Float = 0
            for i in 0..<count { sum += channel[i] * channel[i] }
            onLevel(sqrt(Double(sum) / Double(count)))
        }
        try engine.start()
        audioEngine = engine
        return format.sampleRate
    }

    func stopDuplexAudio() {
        if let engine = audioEngine {
            engine.inputNode.removeTap(onBus: 0)
            engine.stop()
            engine.reset()
            audioEngine = nil
        }
    }

    func isReduceTransparencyEnabled() -> Bool {
        NSWorkspace.shared.accessibilityDisplayShouldReduceTransparency
    }

    func isReduceMotionEnabled() -> Bool {
        NSWorkspace.shared.accessibilityDisplayShouldReduceMotion
    }

    func isHighContrastEnabled() -> Bool {
        NSWorkspace.shared.accessibilityDisplayShouldIncreaseContrast
    }

    nonisolated func userNotificationCenter(
        _ center: UNUserNotificationCenter,
        willPresent notification: UNNotification,
        withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void
    ) {
        completionHandler([.banner, .sound])
    }

    nonisolated func userNotificationCenter(
        _ center: UNUserNotificationCenter,
        didReceive response: UNNotificationResponse,
        withCompletionHandler completionHandler: @escaping () -> Void
    ) {
        let action = response.actionIdentifier
        let approvalId = response.notification.request.content.userInfo["approval_id"] as? String
            ?? response.notification.request.identifier
        let decision: String? = action == "JAEGER_APPROVE" ? "approve" : (action == "JAEGER_DENY" ? "deny" : nil)
        if let decision {
            Task { @MainActor [weak self] in
                self?.onApprovalAction?(approvalId, decision)
            }
        }
        completionHandler()
    }
}
#endif
