import CryptoKit
import Foundation
import OSLog

/// Typed errors for Sparkle-compatible appcast parsing and Ed25519 verification.
enum AppUpdaterError: Error, LocalizedError, Equatable {
    case notConfigured(String)
    case invalidFeedURL(String)
    case malformedXML(String)
    case invalidBase64(String)
    case invalidPublicKey(String)
    case signatureMismatch
    case httpFailure(Int)
    case insecureURL(String)
    case insecureRedirect(String)
    case lengthMismatch(expected: Int64, actual: Int64)
    case downloadFailed(String)

    var errorDescription: String? {
        switch self {
        case .notConfigured(let detail): return "Updates are not configured: \(detail)"
        case .invalidFeedURL(let url): return "Invalid update feed URL: \(url)"
        case .malformedXML(let detail): return "Malformed appcast XML: \(detail)"
        case .invalidBase64(let field): return "Invalid base64 encoding in \(field)"
        case .invalidPublicKey(let detail): return "Invalid Ed25519 public key: \(detail)"
        case .signatureMismatch: return "Ed25519 signature verification failed"
        case .httpFailure(let status): return "Update feed returned HTTP \(status)"
        case .insecureURL(let url): return "Refusing non-HTTPS update URL: \(url)"
        case .insecureRedirect(let url): return "Refusing update redirect to non-HTTPS URL: \(url)"
        case .lengthMismatch(let expected, let actual):
            return "Downloaded update size \(actual) does not match the appcast length \(expected)"
        case .downloadFailed(let detail): return "Update download failed: \(detail)"
        }
    }
}

/// Transport policy for update feeds, enclosures, and redirects:
/// HTTPS anywhere, or plain HTTP only to a loopback host (local testing).
enum UpdateURLPolicy {
    static let loopbackHosts: Set<String> = ["127.0.0.1", "localhost", "::1", "[::1]"]

    static func isAllowed(_ url: URL) -> Bool {
        guard let scheme = url.scheme?.lowercased() else { return false }
        if scheme == "https" { return true }
        guard scheme == "http" else { return false }
        return loopbackHosts.contains((url.host ?? "").lowercased())
    }
}

/// Ed25519 signature format checks shared by the parser and the downloader.
enum Ed25519Format {
    static let signatureByteCount = 64

    /// True only when the signature is valid base64 decoding to exactly 64 bytes.
    static func isValidSignature(_ signature: String) -> Bool {
        let trimmed = signature.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, let data = Data(base64Encoded: trimmed) else { return false }
        return data.count == signatureByteCount
    }
}

/// Rejects HTTP redirects to non-HTTPS, non-loopback URLs (fails closed).
final class SecureRedirectDelegate: NSObject, URLSessionTaskDelegate {
    private let lock = NSLock()
    private var rejected: URL?

    var rejectedRedirect: URL? {
        lock.lock()
        defer { lock.unlock() }
        return rejected
    }

    func urlSession(
        _ session: URLSession,
        task: URLSessionTask,
        willPerformHTTPRedirection response: HTTPURLResponse,
        newRequest request: URLRequest,
        completionHandler: @escaping (URLRequest?) -> Void
    ) {
        guard let url = request.url, UpdateURLPolicy.isAllowed(url) else {
            lock.lock()
            rejected = request.url
            lock.unlock()
            completionHandler(nil)
            return
        }
        completionHandler(request)
    }
}

/// A parsed Sparkle-format appcast item.
struct AppcastItem: Equatable {
    let title: String
    let version: String
    let shortVersion: String
    let enclosureURL: URL
    let enclosureLength: Int64
    let edSignature: String
    let releaseNotes: String
}

/// Result of comparing an appcast against the running app version.
enum UpdateCheckResult: Equatable {
    case updateAvailable(AppcastItem)
    case upToDate(currentVersion: String, latestVersion: String?)
}

/// Dot-separated version comparison (e.g. "0.0.10" > "0.0.9", "0.1.0" > "0.0.9").
struct SemanticVersion: Comparable {
    let components: [Int]
    let raw: String

    init(_ raw: String) {
        self.raw = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        let base = self.raw.split(separator: "-", maxSplits: 1).first.map(String.init) ?? self.raw
        let parsed = base.split(separator: ".").map { Int($0) ?? 0 }
        self.components = parsed.isEmpty ? [0] : parsed
    }

    static func < (lhs: SemanticVersion, rhs: SemanticVersion) -> Bool {
        let count = max(lhs.components.count, rhs.components.count)
        for idx in 0..<count {
            let l = idx < lhs.components.count ? lhs.components[idx] : 0
            let r = idx < rhs.components.count ? rhs.components[idx] : 0
            if l != r { return l < r }
        }
        return false
    }

    static func == (lhs: SemanticVersion, rhs: SemanticVersion) -> Bool {
        !(lhs < rhs) && !(rhs < lhs)
    }
}

/// Parses Sparkle 2.x appcast RSS XML without vendoring Sparkle.
final class AppcastParser: NSObject, XMLParserDelegate {
    private var items: [AppcastItem] = []
    private var parseError: Error?
    private var sawRSSOrChannel = false

    private var inItem = false
    private var currentElement = ""
    private var currentText = ""
    private var itemTitle = ""
    private var itemVersion = ""
    private var itemShortVersion = ""
    private var itemDescription = ""
    private var enclosureURL: URL?
    private var enclosureLength: Int64 = 0
    private var enclosureSignature = ""

    static func parse(_ data: Data) throws -> [AppcastItem] {
        guard !data.isEmpty else {
            throw AppUpdaterError.malformedXML("empty XML payload")
        }
        let delegate = AppcastParser()
        let parser = XMLParser(data: data)
        parser.delegate = delegate
        parser.shouldProcessNamespaces = false
        let ok = parser.parse()
        if let err = delegate.parseError {
            throw AppUpdaterError.malformedXML(err.localizedDescription)
        }
        if !ok {
            let msg = parser.parserError?.localizedDescription ?? "unknown XML parse error"
            throw AppUpdaterError.malformedXML(msg)
        }
        guard delegate.sawRSSOrChannel else {
            throw AppUpdaterError.malformedXML("missing <rss> or <channel> root element")
        }
        return delegate.items
    }

    func parser(
        _ parser: XMLParser,
        didStartElement elementName: String,
        namespaceURI: String?,
        qualifiedName qName: String?,
        attributes attributeDict: [String: String] = [:]
    ) {
        let name = elementName.lowercased()
        if name == "rss" || name == "channel" {
            sawRSSOrChannel = true
        }
        if name == "item" {
            inItem = true
            itemTitle = ""
            itemVersion = ""
            itemShortVersion = ""
            itemDescription = ""
            enclosureURL = nil
            enclosureLength = 0
            enclosureSignature = ""
        } else if inItem && name == "enclosure" {
            if let rawURL = attributeDict["url"], let parsed = URL(string: rawURL),
               UpdateURLPolicy.isAllowed(parsed) {
                enclosureURL = parsed
            }
            if let rawLen = attributeDict["length"], let len = Int64(rawLen) {
                enclosureLength = len
            }
            if let sig = attributeDict["sparkle:edSignature"] ?? attributeDict["edSignature"],
               Ed25519Format.isValidSignature(sig) {
                enclosureSignature = sig.trimmingCharacters(in: .whitespacesAndNewlines)
            }
            if let ver = attributeDict["sparkle:version"], !ver.isEmpty {
                itemVersion = ver.trimmingCharacters(in: .whitespacesAndNewlines)
            }
            if let shortVer = attributeDict["sparkle:shortVersionString"], !shortVer.isEmpty {
                itemShortVersion = shortVer.trimmingCharacters(in: .whitespacesAndNewlines)
            }
        }
        currentElement = elementName
        currentText = ""
    }

    func parser(_ parser: XMLParser, foundCharacters string: String) {
        if inItem {
            currentText += string
        }
    }

    func parser(
        _ parser: XMLParser,
        didEndElement elementName: String,
        namespaceURI: String?,
        qualifiedName qName: String?
    ) {
        guard inItem else { return }
        let trimmed = currentText.trimmingCharacters(in: .whitespacesAndNewlines)
        switch elementName {
        case "title":
            itemTitle = trimmed
        case "sparkle:version":
            if !trimmed.isEmpty { itemVersion = trimmed }
        case "sparkle:shortVersionString":
            if !trimmed.isEmpty { itemShortVersion = trimmed }
        case "description":
            itemDescription = trimmed
        case "item":
            inItem = false
            if let url = enclosureURL, !itemVersion.isEmpty, !enclosureSignature.isEmpty {
                let shortVer = itemShortVersion.isEmpty ? itemVersion : itemShortVersion
                items.append(AppcastItem(
                    title: itemTitle.isEmpty ? "Jaeger AI \(shortVer)" : itemTitle,
                    version: itemVersion,
                    shortVersion: shortVer,
                    enclosureURL: url,
                    enclosureLength: enclosureLength,
                    edSignature: enclosureSignature,
                    releaseNotes: itemDescription
                ))
            }
        default:
            break
        }
        currentText = ""
    }

    func parser(_ parser: XMLParser, parseErrorOccurred parseError: Error) {
        self.parseError = parseError
    }
}

/// Ed25519 signature verification using Apple CryptoKit.
enum Ed25519Verifier {
    static func verify(data: Data, signatureBase64: String, publicKeyBase64: String) throws -> Bool {
        guard let sigData = Data(base64Encoded: signatureBase64.trimmingCharacters(in: .whitespacesAndNewlines)),
              !sigData.isEmpty else {
            throw AppUpdaterError.invalidBase64("sparkle:edSignature")
        }
        guard let keyData = Data(base64Encoded: publicKeyBase64.trimmingCharacters(in: .whitespacesAndNewlines)),
              !keyData.isEmpty else {
            throw AppUpdaterError.invalidBase64("SUPublicEDKey")
        }
        let publicKey: Curve25519.Signing.PublicKey
        do {
            publicKey = try Curve25519.Signing.PublicKey(rawRepresentation: keyData)
        } catch {
            throw AppUpdaterError.invalidPublicKey(error.localizedDescription)
        }
        return publicKey.isValidSignature(sigData, for: data)
    }
}

/// Opt-in Sparkle-style appcast updater. Off by default; never auto-installs over a running app.
final class AppUpdater {
    static let autoCheckDefaultsKey = "JaegerAutoCheckUpdates"
    private static let log = Logger(subsystem: "com.jenkinsrobotics.jaeger.app", category: "updater")

    let feedURLString: String
    let publicEDKey: String
    let currentVersion: String
    let defaults: UserDefaults

    var autoCheckEnabled: Bool {
        get { defaults.bool(forKey: Self.autoCheckDefaultsKey) }
        set { defaults.set(newValue, forKey: Self.autoCheckDefaultsKey) }
    }

    var isConfigured: Bool {
        !feedURLString.isEmpty && !publicEDKey.isEmpty
    }

    init(
        feedURLString: String? = nil,
        publicEDKey: String? = nil,
        currentVersion: String? = nil,
        defaults: UserDefaults = .standard
    ) {
        let info = Bundle.main.infoDictionary ?? [:]
        self.feedURLString = (feedURLString ?? (info["SUFeedURL"] as? String) ?? "")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        self.publicEDKey = (publicEDKey ?? (info["SUPublicEDKey"] as? String) ?? "")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        self.currentVersion = (currentVersion ?? (info["CFBundleShortVersionString"] as? String) ?? "0.0.0")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        self.defaults = defaults
    }

    /// Evaluate an already-fetched appcast XML payload (pure/offline for tests).
    func evaluateAppcast(_ data: Data) throws -> UpdateCheckResult {
        let items = try AppcastParser.parse(data)
        let current = SemanticVersion(currentVersion)
        let sorted = items.sorted { SemanticVersion($0.version) > SemanticVersion($1.version) }
        guard let latest = sorted.first else {
            return .upToDate(currentVersion: currentVersion, latestVersion: nil)
        }
        if SemanticVersion(latest.version) > current {
            return .updateAvailable(latest)
        }
        return .upToDate(currentVersion: currentVersion, latestVersion: latest.shortVersion)
    }

    /// Verify a downloaded update archive against the configured SUPublicEDKey.
    func verifyArchive(_ archiveData: Data, for item: AppcastItem) throws {
        guard !publicEDKey.isEmpty else {
            throw AppUpdaterError.notConfigured("SUPublicEDKey is not set in Info.plist")
        }
        let valid = try Ed25519Verifier.verify(
            data: archiveData,
            signatureBase64: item.edSignature,
            publicKeyBase64: publicEDKey
        )
        guard valid else {
            throw AppUpdaterError.signatureMismatch
        }
    }

    /// Fetch the configured SUFeedURL and check for a newer release.
    func fetchAndCheck(session: URLSession = .shared) async throws -> UpdateCheckResult {
        guard !feedURLString.isEmpty else {
            throw AppUpdaterError.notConfigured("SUFeedURL is not set in Info.plist")
        }
        guard !publicEDKey.isEmpty else {
            throw AppUpdaterError.notConfigured("SUPublicEDKey is not set in Info.plist")
        }
        guard let url = URL(string: feedURLString), UpdateURLPolicy.isAllowed(url) else {
            throw AppUpdaterError.invalidFeedURL(feedURLString)
        }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 10)
        request.httpMethod = "GET"
        let redirects = SecureRedirectDelegate()
        let (data, response) = try await session.data(for: request, delegate: redirects)
        if let rejected = redirects.rejectedRedirect {
            throw AppUpdaterError.insecureRedirect(rejected.absoluteString)
        }
        if let finalURL = response.url, !UpdateURLPolicy.isAllowed(finalURL) {
            throw AppUpdaterError.insecureRedirect(finalURL.absoluteString)
        }
        if let http = response as? HTTPURLResponse, http.statusCode != 200 {
            Self.log.error("Appcast feed HTTP \(http.statusCode)")
            throw AppUpdaterError.httpFailure(http.statusCode)
        }
        return try evaluateAppcast(data)
    }

    /// Download an update enclosure and verify it before it is shown to the user.
    ///
    /// Fails closed (and deletes any partial download) when the enclosure URL or a
    /// redirect is not HTTPS/loopback, the signature is malformed, the byte length
    /// differs from a declared enclosure length, or the Ed25519 signature does not
    /// verify against SUPublicEDKey. Never installs anything.
    func downloadAndVerify(
        item: AppcastItem,
        session: URLSession = .shared,
        directory: URL = FileManager.default.temporaryDirectory
            .appendingPathComponent("JaegerAI-Updates", isDirectory: true)
    ) async throws -> URL {
        guard !publicEDKey.isEmpty else {
            throw AppUpdaterError.notConfigured("SUPublicEDKey is not set in Info.plist")
        }
        guard UpdateURLPolicy.isAllowed(item.enclosureURL) else {
            throw AppUpdaterError.insecureURL(item.enclosureURL.absoluteString)
        }
        guard Ed25519Format.isValidSignature(item.edSignature) else {
            throw AppUpdaterError.invalidBase64("sparkle:edSignature")
        }

        var request = URLRequest(url: item.enclosureURL, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 60)
        request.httpMethod = "GET"
        let redirects = SecureRedirectDelegate()
        let downloaded: URL
        let response: URLResponse
        do {
            (downloaded, response) = try await session.download(for: request, delegate: redirects)
        } catch let error as URLError {
            if let rejected = redirects.rejectedRedirect {
                throw AppUpdaterError.insecureRedirect(rejected.absoluteString)
            }
            throw AppUpdaterError.downloadFailed(error.localizedDescription)
        }

        let destination = directory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        do {
            if let rejected = redirects.rejectedRedirect {
                throw AppUpdaterError.insecureRedirect(rejected.absoluteString)
            }
            if let finalURL = response.url, !UpdateURLPolicy.isAllowed(finalURL) {
                throw AppUpdaterError.insecureRedirect(finalURL.absoluteString)
            }
            guard let http = response as? HTTPURLResponse else {
                throw AppUpdaterError.downloadFailed("non-HTTP response")
            }
            guard http.statusCode == 200 else {
                throw AppUpdaterError.httpFailure(http.statusCode)
            }
            try FileManager.default.createDirectory(at: destination, withIntermediateDirectories: true)
            let name = Self.safeArchiveName(item.enclosureURL.lastPathComponent)
            let archive = destination.appendingPathComponent(name)
            try FileManager.default.moveItem(at: downloaded, to: archive)

            let attributes = try FileManager.default.attributesOfItem(atPath: archive.path)
            let actual = (attributes[.size] as? NSNumber)?.int64Value ?? -1
            if item.enclosureLength > 0, actual != item.enclosureLength {
                throw AppUpdaterError.lengthMismatch(expected: item.enclosureLength, actual: actual)
            }
            try verifyArchive(try Data(contentsOf: archive), for: item)
            return archive
        } catch {
            Self.removeIfPresent(downloaded)
            Self.removeIfPresent(destination)
            throw error
        }
    }

    private static func safeArchiveName(_ raw: String) -> String {
        let allowed = CharacterSet.alphanumerics.union(CharacterSet(charactersIn: "._-"))
        let cleaned = String(raw.unicodeScalars.map { allowed.contains($0) ? Character($0) : "_" })
        if cleaned.isEmpty || cleaned.hasPrefix(".") { return "JaegerAI-update.zip" }
        return cleaned
    }

    private static func removeIfPresent(_ url: URL) {
        guard FileManager.default.fileExists(atPath: url.path) else { return }
        do {
            try FileManager.default.removeItem(at: url)
        } catch {
            log.error("Could not remove update temp file \(url.lastPathComponent, privacy: .public): \(error.localizedDescription, privacy: .public)")
        }
    }
}
