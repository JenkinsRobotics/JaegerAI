import Foundation

/// Persists the user's configured self-hosted Gateway URL in `UserDefaults`,
/// falling back to `Info.plist` (`JaegerGatewayURL`) and `GatewayURL.defaultGateway`.
public final class GatewayConfig {
    public static let configuredURLKey = "JaegerConfiguredGatewayURL"
    public static let savedURLsKey = "JaegerSavedGatewayURLs"

    private let defaults: UserDefaults
    private let defaultRaw: String?

    public init(defaults: UserDefaults = .standard, defaultRaw: String? = nil) {
        self.defaults = defaults
        self.defaultRaw = defaultRaw
    }

    /// Returns the active Gateway URL (with `?host=ios` marker).
    public func activeGatewayURL() throws -> URL {
        if let saved = defaults.string(forKey: Self.configuredURLKey),
           let parsed = try? GatewayURL.configuredServer(saved) {
            return GatewayURL.withHostMarker(parsed)
        }
        return try GatewayURL.resolve(defaultRaw)
    }

    /// Returns the raw display string (without the internal `?host=ios` marker) for editing.
    public func editableGatewayString() -> String {
        if let saved = defaults.string(forKey: Self.configuredURLKey),
           let parsed = try? GatewayURL.configuredServer(saved) {
            return parsed.absoluteString
        }
        if let raw = defaultRaw, let parsed = try? GatewayURL.configuredServer(raw) {
            return parsed.absoluteString
        }
        return GatewayURL.defaultGateway
    }

    /// Validates and saves a new self-hosted Gateway URL, returning the resolved URL with `?host=ios`.
    @discardableResult
    public func saveGateway(_ raw: String) throws -> URL {
        let server = try GatewayURL.configuredServer(raw)
        let normalized = server.absoluteString
        defaults.set(normalized, forKey: Self.configuredURLKey)
        var history = defaults.stringArray(forKey: Self.savedURLsKey) ?? []
        history.removeAll { $0 == normalized }
        history.insert(normalized, at: 0)
        if history.count > 8 {
            history = Array(history.prefix(8))
        }
        defaults.set(history, forKey: Self.savedURLsKey)
        return GatewayURL.withHostMarker(server)
    }

    /// Returns saved gateways in most-recent-first order.
    public func savedGateways() -> [String] {
        var list: [String] = []
        var seen = Set<String>()
        func add(_ raw: String?) {
            guard let raw, let parsed = try? GatewayURL.configuredServer(raw) else { return }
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

    /// Clears the user override so the app falls back to the bundled `Info.plist` default.
    public func resetToDefault() {
        defaults.removeObject(forKey: Self.configuredURLKey)
    }
}
