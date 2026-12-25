import AppKit
import Foundation

/// Persists and validates the active Jaeger Gateway URL for the macOS thin shell.
///
/// Mirrors `apps/ios/Sources/JaegerIOSShellCore/GatewayURL.swift`:
/// - `http` is permitted only on loopback (`127.0.0.1`, `localhost`, `::1`);
/// - any remote host (LAN, Tailscale MagicDNS) must use `https`;
/// - embedded credentials (`user:pass@host`) are always rejected.
enum GatewayConfig {
    static let configuredURLKey = "JaegerConfiguredGatewayURL"
    static let savedURLsKey = "JaegerSavedGatewayURLs"
    static let loopbackHosts: Set<String> = ["127.0.0.1", "localhost", "::1", "[::1]"]

    enum ValidationError: LocalizedError, Equatable {
        case malformed
        case unsupportedScheme
        case missingHost
        case embeddedCredentials
        case insecureRemoteHost

        var errorDescription: String? {
            switch self {
            case .malformed:
                return "Enter a valid URL (for example, https://your-mac.tailnet.ts.net:8445)."
            case .unsupportedScheme:
                return "Only http:// (local Mac) and https:// (self-hosted remote) URLs are supported."
            case .missingHost:
                return "The Gateway URL must include a hostname."
            case .embeddedCredentials:
                return "Do not put a username or password in the Gateway URL."
            case .insecureRemoteHost:
                return "Remote Gateways must use https:// (for example, via Tailscale Serve)."
            }
        }
    }

    static func isLoopback(_ url: URL) -> Bool {
        guard let host = url.host?.lowercased() else { return false }
        return loopbackHosts.contains(host)
    }

    static func validate(_ raw: String) throws -> URL {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty,
              let components = URLComponents(string: trimmed),
              let url = components.url else {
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

    static func defaultGatewayURL(bundle: Bundle = .main) -> URL? {
        guard let raw = bundle.object(forInfoDictionaryKey: "JaegerGatewayURL") as? String else {
            return nil
        }
        return try? validate(raw)
    }

    static func activeGatewayURL(defaults: UserDefaults = .standard, bundle: Bundle = .main) -> URL? {
        if let saved = defaults.string(forKey: configuredURLKey),
           let url = try? validate(saved) {
            return url
        }
        return defaultGatewayURL(bundle: bundle)
    }

    static func savedGatewayURLs(defaults: UserDefaults = .standard, bundle: Bundle = .main) -> [String] {
        var result: [String] = []
        var seen = Set<String>()
        func add(_ raw: String?) {
            guard let raw, let url = try? validate(raw) else { return }
            let normalized = url.absoluteString
            if seen.insert(normalized).inserted {
                result.append(normalized)
            }
        }
        add(defaults.string(forKey: configuredURLKey))
        for item in defaults.stringArray(forKey: savedURLsKey) ?? [] {
            add(item)
        }
        add(defaultGatewayURL(bundle: bundle)?.absoluteString)
        add("http://127.0.0.1:33418")
        return result
    }

    static func saveActiveGateway(_ url: URL, defaults: UserDefaults = .standard) {
        let normalized = url.absoluteString
        defaults.set(normalized, forKey: configuredURLKey)
        var history = defaults.stringArray(forKey: savedURLsKey) ?? []
        history.removeAll { $0 == normalized }
        history.insert(normalized, at: 0)
        if history.count > 8 {
            history = Array(history.prefix(8))
        }
        defaults.set(history, forKey: savedURLsKey)
    }

    static func displayHost(for url: URL) -> String {
        guard let host = url.host else { return url.absoluteString }
        if isLoopback(url) {
            return "Local Mac"
        }
        if let port = url.port, port != 443, port != 80 {
            return "\(host):\(port)"
        }
        return host
    }

    @MainActor
    static func promptForGateway(current: URL, parentWindow: NSWindow? = nil) -> URL? {
        let alert = NSAlert()
        alert.messageText = "Connect to Self-Hosted Gateway"
        alert.informativeText = "Enter your Jaeger Gateway URL (use https:// over Tailscale for remote Macs, or http://127.0.0.1:33418 for this Mac)."
        alert.alertStyle = .informational
        alert.addButton(withTitle: "Connect")
        alert.addButton(withTitle: "Cancel")

        let combo = NSComboBox(frame: NSRect(x: 0, y: 0, width: 420, height: 26))
        combo.usesDataSource = false
        combo.completes = true
        combo.isEditable = true
        combo.stringValue = current.absoluteString
        combo.placeholderString = "https://your-mac.tailnet.ts.net:8445"
        for item in savedGatewayURLs() {
            combo.addItem(withObjectValue: item)
        }
        alert.accessoryView = combo
        alert.window.initialFirstResponder = combo

        while true {
            NSApp.activate(ignoringOtherApps: true)
            let response = alert.runModal()
            guard response == .alertFirstButtonReturn else { return nil }
            do {
                let chosen = try validate(combo.stringValue)
                saveActiveGateway(chosen)
                return chosen
            } catch {
                let errAlert = NSAlert()
                errAlert.messageText = "Invalid Gateway URL"
                errAlert.informativeText = error.localizedDescription
                errAlert.alertStyle = .warning
                errAlert.runModal()
            }
        }
    }
}
