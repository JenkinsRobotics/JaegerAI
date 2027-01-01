import Foundation

public enum JaegerSharedStore {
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

    private static let widget = DeviceItem(.widgets, key: snapshotKey)
    private static let share = DeviceItem(.share, key: captureKey)

    @discardableResult
    public static func saveSnapshot(_ snapshot: WidgetSnapshot, defaults: UserDefaults? = nil) -> Bool {
        guard let data = try? JSONEncoder().encode(snapshot) else { return false }
        if let defaults { defaults.set(data, forKey: snapshotKey); return true }
        return widget.write(data)
    }

    public static func loadSnapshot(defaults: UserDefaults? = nil) -> WidgetSnapshot {
        let data = defaults.map { $0.data(forKey: snapshotKey) } ?? widget.read()
        guard let data, let snap = try? JSONDecoder().decode(WidgetSnapshot.self, from: data),
              abs(snap.updatedAt.timeIntervalSinceNow) < 900 else {
            return WidgetSnapshot(currentTask: "Open Jaeger to refresh")
        }
        return snap
    }

    @discardableResult
    public static func saveSharedCapture(_ capture: SharedCapture, defaults: UserDefaults? = nil) -> Bool {
        guard let data = try? JSONEncoder().encode(capture), data.count <= 32768 else { return false }
        if let defaults { defaults.set(data, forKey: captureKey); return true }
        return share.write(data)
    }

    public static func pending(defaults: UserDefaults? = nil) -> SharedCapture? {
        let data = defaults.map { $0.data(forKey: captureKey) } ?? share.read()
        guard let data, let capture = try? JSONDecoder().decode(SharedCapture.self, from: data) else { return nil }
        return capture
    }

    public static func consumeSharedCapture(defaults: UserDefaults? = nil) -> SharedCapture? {
        guard let capture = pending(defaults: defaults) else { return nil }
        if let defaults { defaults.removeObject(forKey: captureKey) }
        else if !share.write(nil) { return nil }
        return capture
    }
}
