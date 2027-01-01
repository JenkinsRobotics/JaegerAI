import Foundation

/// Resolves and validates the Gateway URL that the thin shell loads.
///
/// Rules (mirroring `apps/macos/main.swift`):
/// - only `http` / `https`, a host is required, no embedded user or password;
/// - loopback (`127.0.0.1`, `localhost`, `::1`) may use plain `http`;
/// - any other host (LAN, Tailscale MagicDNS) must use `https`;
/// - the loaded URL always carries `host=ios` so `frontend/nexus` can adapt.
public enum GatewayURL {
    public static let hostQueryName = "host"
    public static let hostQueryValue = "ios"
    /// Simulator / on-device loopback default. A physical device reaches the Mac
    /// through a Tailscale HTTPS URL set in `JaegerGatewayURL`.
    public static let defaultGateway = "http://127.0.0.1:8790/"

    public enum ValidationError: Error, Equatable {
        case malformed
        case unsupportedScheme
        case missingHost
        case embeddedCredentials
        case insecureRemoteHost
        case loopbackOnRemoteClient
    }

    static let loopbackHosts: Set<String> = ["127.0.0.1", "localhost", "::1", "[::1]"]

    public static func isLoopback(_ url: URL) -> Bool {
        guard let host = url.host?.lowercased() else { return false }
        return loopbackHosts.contains(host)
    }

    /// Validates `raw` (or the default when nil/empty) and returns the URL with `host=ios`.
    public static func resolve(_ raw: String?) throws -> URL {
        let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let source = trimmed.isEmpty ? defaultGateway : trimmed
        return withHostMarker(try configuredServer(source))
    }

    /// A user-supplied server must be explicit. An empty entry never connects to loopback.
    public static func configuredServer(_ raw: String) throws -> URL {
        let source = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !source.isEmpty, let components = URLComponents(string: source), let url = components.url else {
            throw ValidationError.malformed
        }
        guard let scheme = components.scheme?.lowercased(), ["http", "https"].contains(scheme) else {
            throw ValidationError.unsupportedScheme
        }
        guard let host = components.host, !host.isEmpty else {
            throw ValidationError.missingHost
        }
        if components.user != nil || components.password != nil {
            throw ValidationError.embeddedCredentials
        }
        if scheme == "http" && !isLoopback(url) {
            throw ValidationError.insecureRemoteHost
        }
        return url
    }

    /// Returns `url` with exactly one `host=ios` query item, keeping other query items.
    public static func withHostMarker(_ url: URL) -> URL {
        guard var components = URLComponents(url: url, resolvingAgainstBaseURL: false) else { return url }
        var items = (components.queryItems ?? []).filter { $0.name != hostQueryName }
        items.append(URLQueryItem(name: hostQueryName, value: hostQueryValue))
        components.queryItems = items
        return components.url ?? url
    }

    /// Same origin (scheme, host, port) as the configured gateway.
    public static func isSameOrigin(_ url: URL, as gateway: URL) -> Bool {
        func port(_ u: URL) -> Int? {
            if let p = u.port { return p }
            switch u.scheme?.lowercased() {
            case "http": return 80
            case "https": return 443
            default: return nil
            }
        }
        return url.scheme?.lowercased() == gateway.scheme?.lowercased()
            && url.host?.lowercased() == gateway.host?.lowercased()
            && port(url) == port(gateway)
    }
}
