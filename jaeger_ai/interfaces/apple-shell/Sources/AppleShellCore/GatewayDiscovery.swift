import Foundation

public enum GatewayTransportKind: String, Codable, Sendable, Equatable, Comparable {
    case loopback
    case bonjourLAN
    case tailscale
    case remoteHTTPS

    private var priority: Int {
        switch self {
        case .loopback: return 0
        case .bonjourLAN: return 1
        case .tailscale: return 2
        case .remoteHTTPS: return 3
        }
    }

    public static func < (lhs: GatewayTransportKind, rhs: GatewayTransportKind) -> Bool {
        lhs.priority < rhs.priority
    }
}

public struct GatewayEndpoint: Codable, Equatable, Hashable, Sendable {
    public let id: String
    public let name: String
    public let url: URL
    public let kind: GatewayTransportKind
    public let port: Int
    public let txtMetadata: [String: String]

    public init(
        id: String,
        name: String,
        url: URL,
        kind: GatewayTransportKind,
        port: Int,
        txtMetadata: [String: String] = [:]
    ) {
        self.id = id
        self.name = name
        self.url = url
        self.kind = kind
        self.port = port
        self.txtMetadata = txtMetadata
    }
}

public enum GatewayURLPolicy {
    public static let bonjourServiceType = "_jaeger-gw._tcp."
    public static let defaultGatewayPort = 33418
    public static let defaultWebUIPort = 8790

    public static func classifyHost(_ rawHost: String) -> GatewayTransportKind? {
        let host = rawHost.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard !host.isEmpty else { return nil }

        if host == "127.0.0.1" || host == "localhost" || host == "::1" || host == "[::1]" {
            return .loopback
        }
        if host.hasSuffix(".local") || host.hasSuffix(".local.") || isRFC1918IPv4(host) {
            return .bonjourLAN
        }
        if host.hasSuffix(".ts.net") || isTailscaleCGNATIPv4(host) {
            return .tailscale
        }
        return .remoteHTTPS
    }

    /// Validates Gateway/UI endpoint URLs:
    /// - Rejects credentials (`user`/`password`) and non-http(s) schemes.
    /// - Loopback, Bonjour LAN (`.local` / RFC1918), and Tailscale (`100.64.0.0/10` / `.ts.net`) allow `http` or `https`.
    /// - Any public/remote host strictly requires `https`.
    public static func validate(_ rawURL: String, name: String? = nil, txtMetadata: [String: String] = [:]) -> GatewayEndpoint? {
        let trimmed = rawURL.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, trimmed.count <= 2048,
              let components = URLComponents(string: trimmed),
              let scheme = components.scheme?.lowercased(),
              scheme == "http" || scheme == "https",
              components.user == nil,
              components.password == nil,
              let host = components.host, !host.isEmpty,
              let kind = classifyHost(host)
        else { return nil }

        if kind == .remoteHTTPS && scheme != "https" {
            return nil
        }

        let resolvedPort = components.port ?? (scheme == "https" ? 443 : 80)
        guard (1...65535).contains(resolvedPort) else { return nil }

        var canonical = URLComponents()
        canonical.scheme = scheme
        canonical.host = host.lowercased()
        canonical.port = components.port
        canonical.path = components.path == "/" ? "" : components.path
        guard let url = canonical.url else { return nil }

        return GatewayEndpoint(
            id: url.absoluteString,
            name: name ?? host,
            url: url,
            kind: kind,
            port: resolvedPort,
            txtMetadata: txtMetadata
        )
    }

    public static func resolveFromBonjour(
        name: String,
        host: String,
        port: Int,
        txt: [String: String] = [:]
    ) -> GatewayEndpoint? {
        guard (1...65535).contains(port) else { return nil }
        let scheme = (txt["tls"] == "1" || txt["scheme"] == "https") ? "https" : "http"
        let cleanHost = host.hasSuffix(".") ? String(host.dropLast()) : host
        return validate("\(scheme)://\(cleanHost):\(port)", name: name, txtMetadata: txt)
    }

    private static func ipv4Octets(_ host: String) -> [Int]? {
        let parts = host.split(separator: ".", omittingEmptySubsequences: false)
        guard parts.count == 4 else { return nil }
        var octets: [Int] = []
        octets.reserveCapacity(4)
        for part in parts {
            guard let value = Int(part), (0...255).contains(value) else { return nil }
            octets.append(value)
        }
        return octets
    }

    private static func isRFC1918IPv4(_ host: String) -> Bool {
        guard let o = ipv4Octets(host) else { return false }
        if o[0] == 10 { return true }
        if o[0] == 172 && (16...31).contains(o[1]) { return true }
        if o[0] == 192 && o[1] == 168 { return true }
        return false
    }

    private static func isTailscaleCGNATIPv4(_ host: String) -> Bool {
        guard let o = ipv4Octets(host) else { return false }
        // Tailscale CGNAT range: 100.64.0.0/10 (100.64.0.0 - 100.127.255.255)
        return o[0] == 100 && (64...127).contains(o[1])
    }
}

public struct GatewayRegistry: Sendable, Equatable {
    public private(set) var endpoints: [GatewayEndpoint] = []

    public init(endpoints: [GatewayEndpoint] = []) {
        for endpoint in endpoints {
            upsert(endpoint)
        }
    }

    public mutating func upsert(_ endpoint: GatewayEndpoint) {
        if let idx = endpoints.firstIndex(where: { $0.id == endpoint.id }) {
            endpoints[idx] = endpoint
        } else {
            endpoints.append(endpoint)
        }
        endpoints.sort { lhs, rhs in
            if lhs.kind != rhs.kind { return lhs.kind < rhs.kind }
            return lhs.name.localizedCaseInsensitiveCompare(rhs.name) == .orderedAscending
        }
    }

    public mutating func remove(id: String) {
        endpoints.removeAll { $0.id == id }
    }

    public var preferredEndpoint: GatewayEndpoint? {
        endpoints.first
    }
}
