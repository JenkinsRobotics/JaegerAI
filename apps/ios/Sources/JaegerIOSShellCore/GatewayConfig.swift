import Foundation

/// Minimal key-value backing protocol so `GatewayConfig` can sync with
/// `NSUbiquitousKeyValueStore` on Apple devices while staying 100% unit-testable.
public protocol GatewayCloudStore: AnyObject {
    func string(forKey aKey: String) -> String?
    func array(forKey aKey: String) -> [Any]?
    func set(_ aString: String?, forKey aKey: String)
    func set(_ anArray: [Any]?, forKey aKey: String)
    func removeObject(forKey aKey: String)
    @discardableResult func synchronize() -> Bool
}

extension NSUbiquitousKeyValueStore: GatewayCloudStore {}

/// Persists the user's configured self-hosted Gateway URL in `UserDefaults` AND
/// syncs it across iPhone/iPad devices via iCloud Key-Value Store (`NSUbiquitousKeyValueStore`),
/// falling back to `Info.plist` (`JaegerGatewayURL`) and `GatewayURL.defaultGateway`.
public final class GatewayConfig {
    public static let configuredURLKey = "JaegerConfiguredGatewayURL"
    public static let savedURLsKey = "JaegerSavedGatewayURLs"

    private let defaults: UserDefaults
    private let cloud: GatewayCloudStore?
    private let defaultRaw: String?

    public init(
        defaults: UserDefaults = .standard,
        cloud: GatewayCloudStore? = nil,
        defaultRaw: String? = nil
    ) {
        self.defaults = defaults
        self.cloud = cloud
        self.defaultRaw = defaultRaw
        pullFromCloud()
    }

    // A simulator preference can survive an in-place upgrade or return via iCloud.
    // Keep explicit remote choices, but never let loopback mask a real bundled hub.
    private func acceptedServer(_ raw: String) throws -> URL {
        let server = try GatewayURL.configuredServer(raw)
        if GatewayURL.isLoopback(server), let defaultRaw,
           let bundled = try? GatewayURL.configuredServer(defaultRaw),
           !GatewayURL.isLoopback(bundled) {
            throw GatewayURL.ValidationError.loopbackOnRemoteClient
        }
        return server
    }

    /// Convenience factory used by the iOS/iPadOS app with live iCloud Key-Value sync enabled.
    public static func withICloudSync(defaultRaw: String? = nil) -> GatewayConfig {
        GatewayConfig(defaults: .standard, cloud: NSUbiquitousKeyValueStore.default, defaultRaw: defaultRaw)
    }

    /// Pulls any newer Gateway URL & saved history from iCloud into local `UserDefaults`.
    /// Returns true if the active configured URL changed.
    @discardableResult
    public func pullFromCloud() -> Bool {
        guard let cloud else { return false }
        cloud.synchronize()
        var activeChanged = false

        if let cloudURL = cloud.string(forKey: Self.configuredURLKey),
           let parsed = try? acceptedServer(cloudURL) {
            let normalized = parsed.absoluteString
            let current = defaults.string(forKey: Self.configuredURLKey)
            if current != normalized {
                defaults.set(normalized, forKey: Self.configuredURLKey)
                activeChanged = true
            }
        } else if let localURL = defaults.string(forKey: Self.configuredURLKey),
                  let parsed = try? acceptedServer(localURL) {
            // Seed iCloud from an existing local configuration on first upgrade.
            cloud.set(parsed.absoluteString, forKey: Self.configuredURLKey)
            cloud.synchronize()
        }

        let cloudHistory = (cloud.array(forKey: Self.savedURLsKey) as? [String]) ?? []
        if !cloudHistory.isEmpty {
            let localHistory = defaults.stringArray(forKey: Self.savedURLsKey) ?? []
            var merged: [String] = []
            var seen = Set<String>()
            for raw in localHistory + cloudHistory {
                if let parsed = try? acceptedServer(raw),
                   seen.insert(parsed.absoluteString).inserted {
                    merged.append(parsed.absoluteString)
                }
            }
            defaults.set(Array(merged.prefix(8)), forKey: Self.savedURLsKey)
        }

        return activeChanged
    }

    /// Returns the active Gateway URL (with `?host=ios` marker).
    public func activeGatewayURL() throws -> URL {
        if let saved = defaults.string(forKey: Self.configuredURLKey),
           let parsed = try? acceptedServer(saved) {
            return GatewayURL.withHostMarker(parsed)
        }
        return try GatewayURL.resolve(defaultRaw)
    }

    /// Returns the raw display string (without the internal `?host=ios` marker) for editing.
    public func editableGatewayString() -> String {
        if let saved = defaults.string(forKey: Self.configuredURLKey),
           let parsed = try? acceptedServer(saved) {
            return parsed.absoluteString
        }
        if let raw = defaultRaw, let parsed = try? acceptedServer(raw) {
            return parsed.absoluteString
        }
        return GatewayURL.defaultGateway
    }

    /// Validates and saves a new self-hosted Gateway URL locally and to iCloud,
    /// returning the resolved URL with `?host=ios`.
    @discardableResult
    public func saveGateway(_ raw: String) throws -> URL {
        let server = try acceptedServer(raw)
        let normalized = server.absoluteString
        defaults.set(normalized, forKey: Self.configuredURLKey)
        var history = defaults.stringArray(forKey: Self.savedURLsKey) ?? []
        history.removeAll { $0 == normalized }
        history.insert(normalized, at: 0)
        if history.count > 8 {
            history = Array(history.prefix(8))
        }
        defaults.set(history, forKey: Self.savedURLsKey)

        if let cloud {
            cloud.set(normalized, forKey: Self.configuredURLKey)
            cloud.set(history, forKey: Self.savedURLsKey)
            cloud.synchronize()
        }
        return GatewayURL.withHostMarker(server)
    }

    /// Returns saved gateways in most-recent-first order.
    public func savedGateways() -> [String] {
        var list: [String] = []
        var seen = Set<String>()
        func add(_ raw: String?) {
            guard let raw, let parsed = try? acceptedServer(raw) else { return }
            let normalized = parsed.absoluteString
            if seen.insert(normalized).inserted {
                list.append(normalized)
            }
        }
        add(defaults.string(forKey: Self.configuredURLKey))
        for item in defaults.stringArray(forKey: Self.savedURLsKey) ?? [] {
            add(item)
        }
        add(defaultRaw)
        return list
    }

    /// Clears the user override locally and in iCloud so the app falls back to the bundled default.
    public func resetToDefault() {
        defaults.removeObject(forKey: Self.configuredURLKey)
        cloud?.removeObject(forKey: Self.configuredURLKey)
        cloud?.synchronize()
    }
}
