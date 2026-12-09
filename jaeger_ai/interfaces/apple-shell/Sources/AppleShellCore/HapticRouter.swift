import Foundation

public enum HapticPattern: String, Codable, Sendable, Equatable {
    case impactLight
    case impactMedium
    case impactHeavy
    case selection
    case notificationSuccess
    case notificationWarning
    case notificationError
}

public enum HapticRouter {
    public static func pattern(forEvent eventName: String, payload: [String: String] = [:]) -> HapticPattern? {
        switch eventName.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() {
        case "run.started", "voice.stop":
            return .impactLight
        case "run.completed":
            return .notificationSuccess
        case "run.failed":
            return .notificationError
        case "run.cancelled", "approval.requested":
            return .notificationWarning
        case "approval.resolved", "voice.start":
            return .impactMedium
        case "tool.started", "tab.switch":
            return .selection
        case "haptic.custom":
            if let raw = payload["pattern"], let custom = HapticPattern(rawValue: raw) {
                return custom
            }
            return .impactLight
        default:
            return nil
        }
    }
}
