import Foundation

/// Shared persistence bridge between the main Jaeger app, Widget Extension, and Share Extension.
/// Uses the shared App Group suite when entitled, falling back cleanly to `.standard` for
/// unsigned local Simulator builds.
public enum JaegerSharedStore {
    public static let appGroupID = "group.com.jenkinsrobotics.jaeger.ios"

    public struct WidgetSnapshot: Codable, Equatable, Sendable {
        public var gatewayOnline: Bool
        public var activeAgents: Int
        public var pendingApprovals: Int
        public var currentTask: String
        public var updatedAt: Date

        public init(
            gatewayOnline: Bool = false,
            activeAgents: Int = 0,
            pendingApprovals: Int = 0,
            currentTask: String = "Ready",
            updatedAt: Date = Date()
        ) {
            self.gatewayOnline = gatewayOnline
            self.activeAgents = activeAgents
            self.pendingApprovals = pendingApprovals
            self.currentTask = currentTask
            self.updatedAt = updatedAt
        }
    }

    public struct SharedCapture: Codable, Equatable, Sendable {
        public var text: String?
        public var url: String?
        public var createdAt: Date

        public init(text: String?, url: String?, createdAt: Date = Date()) {
            self.text = text
            self.url = url
            self.createdAt = createdAt
        }
    }

    private static let snapshotKey = "jaeger.widget.snapshot.v1"
    private static let captureKey = "jaeger.share.pending.v1"

    public static func defaults() -> UserDefaults {
        UserDefaults(suiteName: appGroupID) ?? .standard
    }

    public static func saveSnapshot(_ snapshot: WidgetSnapshot, defaults: UserDefaults = defaults()) {
        guard let data = try? JSONEncoder().encode(snapshot) else { return }
        defaults.set(data, forKey: snapshotKey)
    }

    public static func loadSnapshot(defaults: UserDefaults = defaults()) -> WidgetSnapshot {
        guard let data = defaults.data(forKey: snapshotKey),
              let snap = try? JSONDecoder().decode(WidgetSnapshot.self, from: data) else {
            return WidgetSnapshot()
        }
        return snap
    }

    public static func saveSharedCapture(_ capture: SharedCapture, defaults: UserDefaults = defaults()) {
        guard let data = try? JSONEncoder().encode(capture) else { return }
        defaults.set(data, forKey: captureKey)
    }

    public static func consumeSharedCapture(defaults: UserDefaults = defaults()) -> SharedCapture? {
        guard let data = defaults.data(forKey: captureKey),
              let capture = try? JSONDecoder().decode(SharedCapture.self, from: data) else {
            return nil
        }
        defaults.removeObject(forKey: captureKey)
        return capture
    }
}
