import Darwin
import Foundation
import WebKit

/// Process-bound AF_UNIX WKWebView request proxy for the Jaeger-owned Mail Steward add-on.
///
/// Security invariants:
/// - Never reads a `0600` secret file on disk and never mints or returns any raw bearer
///   token to WKWebView JavaScript.
/// - Only active for loopback Gateway origins paired with a verified local Gateway
///   state directory (from `LocalServices`).
/// - Opens `<stateDirectory>` and `run` step-by-step using `open`/`openat` with
///   `O_NOFOLLOW | O_CLOEXEC`, verifies each opened directory fd with `fstat`
///   (directory, current UID, non-group/world-writable), and verifies
///   `mail-steward-native.sock` with `fstatat(..., AT_SYMLINK_NOFOLLOW)`
///   (`S_IFSOCK`, current UID, `0600`).
/// - Connects directly over `AF_UNIX` so the Gateway can verify this process via
///   macOS `LOCAL_PEERTOKEN` + `Security.framework` Apple-anchored code signing
///   and Hardened Runtime.
/// - Enforces a strict route allowlist limited to `/v1/addons/mail-steward/*`.
@MainActor
final class MailAuthBridge: NSObject, WKScriptMessageHandlerWithReply {
    nonisolated static let handlerName = "jaegerMailSteward"
    nonisolated static let socketDirectoryComponent = "run"
    nonisolated static let socketFileName = "mail-steward-native.sock"
    nonisolated static let socketRelativePath = "run/mail-steward-native.sock"
    nonisolated static let maxBodyBytes = 65_536
    nonisolated static let maxResponseBytes = 262_144

    struct ProxyResponse {
        let status: Int
        let data: [String: Any]
    }

    enum BridgeError: Error, Equatable {
        case nonLoopbackGateway
        case uninstalledLocalGateway
        case disallowedRoute
        case payloadTooLarge
        case socketUnavailable
        case requestFailed
    }

    private let gateway: URL
    private let stateDirectory: URL?

    init(gateway: URL, stateDirectory: URL?) {
        self.gateway = gateway
        self.stateDirectory = stateDirectory
    }

    func install(in view: WKWebView) {
        guard Self.isLoopback(gateway) else { return }
        view.configuration.userContentController.addScriptMessageHandler(
            self,
            contentWorld: .page,
            name: Self.handlerName
        )
    }

    nonisolated static func isLoopback(_ url: URL) -> Bool {
        guard let scheme = url.scheme?.lowercased(),
              scheme == "http" || scheme == "https",
              let host = url.host?.lowercased() else { return false }
        return ["127.0.0.1", "localhost", "::1", "[::1]"].contains(host)
    }

    nonisolated static func effectivePort(for url: URL) -> Int {
        if let port = url.port { return port }
        return url.scheme?.lowercased() == "https" ? 443 : 80
    }

    nonisolated static func matchesGatewayOrigin(
        protocol proto: String,
        host: String,
        port: Int,
        gateway: URL
    ) -> Bool {
        guard let gwScheme = gateway.scheme?.lowercased(),
              let gwHost = gateway.host?.lowercased() else { return false }
        let normalizedPort = port == 0 ? (proto.lowercased() == "https" ? 443 : 80) : port
        return proto.lowercased() == gwScheme
            && host.lowercased() == gwHost
            && normalizedPort == effectivePort(for: gateway)
    }

    nonisolated static func isAllowedRoute(method: String, path: String) -> Bool {
        let upper = method.uppercased()
        guard path.hasPrefix("/"),
              !path.contains(".."),
              !path.contains("%"),
              path.utf8.allSatisfy({ $0 >= 0x21 && $0 <= 0x7E }) else { return false }

        switch (upper, path) {
        case ("GET", "/v1/addons/mail-steward/status"),
             ("GET", "/v1/addons/mail-steward/settings"),
             ("PUT", "/v1/addons/mail-steward/settings"),
             ("POST", "/v1/addons/mail-steward/disable"),
             ("POST", "/v1/addons/mail-steward/run"),
             ("GET", "/v1/addons/mail-steward/accounts/discover"),
             ("GET", "/v1/addons/mail-steward/ledger"):
            return true
        default:
            break
        }

        if upper == "GET", path.hasPrefix("/v1/addons/mail-steward/ledger?limit=") {
            let suffix = path.dropFirst("/v1/addons/mail-steward/ledger?limit=".count)
            return !suffix.isEmpty && suffix.count <= 4 && suffix.allSatisfy({ $0 >= "0" && $0 <= "9" })
        }
        return false
    }

    /// Verify `<stateDirectory>`, `run`, and `mail-steward-native.sock` using
    /// `O_NOFOLLOW` directory descriptors, `fstat`, and `fstatat(..., AT_SYMLINK_NOFOLLOW)`.
    nonisolated static func verifiedSocketPath(in stateDirectory: URL) -> String? {
        let uid = getuid()
        let stateFd = Darwin.open(stateDirectory.path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
        guard stateFd >= 0 else { return nil }
        defer { Darwin.close(stateFd) }

        var stateSt = stat()
        guard Darwin.fstat(stateFd, &stateSt) == 0,
              (stateSt.st_mode & S_IFMT) == S_IFDIR,
              stateSt.st_uid == uid,
              (stateSt.st_mode & 0o022) == 0 else { return nil }

        let runFd = Darwin.openat(stateFd, socketDirectoryComponent, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
        guard runFd >= 0 else { return nil }
        defer { Darwin.close(runFd) }

        var runSt = stat()
        guard Darwin.fstat(runFd, &runSt) == 0,
              (runSt.st_mode & S_IFMT) == S_IFDIR,
              runSt.st_uid == uid,
              (runSt.st_mode & 0o022) == 0 else { return nil }

        var sockSt = stat()
        guard Darwin.fstatat(runFd, socketFileName, &sockSt, AT_SYMLINK_NOFOLLOW) == 0,
              (sockSt.st_mode & S_IFMT) == S_IFSOCK,
              sockSt.st_uid == uid,
              (sockSt.st_mode & 0o077) == 0 else { return nil }

        let socketURL = stateDirectory
            .appendingPathComponent(socketDirectoryComponent, isDirectory: true)
            .appendingPathComponent(socketFileName, isDirectory: false)
        let path = socketURL.path
        let probe = sockaddr_un()
        let maxSunPath = MemoryLayout.size(ofValue: probe.sun_path)
        guard path.utf8.count > 0 && path.utf8.count < maxSunPath else { return nil }
        return path
    }

    nonisolated private static func writeAll(fd: Int32, data: Data) -> Bool {
        return data.withUnsafeBytes { rawBuf -> Bool in
            guard let base = rawBuf.baseAddress else { return true }
            var offset = 0
            while offset < rawBuf.count {
                let written = Darwin.write(fd, base.advanced(by: offset), rawBuf.count - offset)
                if written < 0 {
                    if errno == EINTR { continue }
                    return false
                }
                if written == 0 { return false }
                offset += written
            }
            return true
        }
    }

    nonisolated private static func readAll(fd: Int32, maxBytes: Int) -> Data? {
        var result = Data()
        var chunk = [UInt8](repeating: 0, count: 4096)
        while true {
            let n = chunk.withUnsafeMutableBytes { rawBuf -> Int in
                guard let base = rawBuf.baseAddress else { return -1 }
                return Darwin.read(fd, base, rawBuf.count)
            }
            if n < 0 {
                if errno == EINTR { continue }
                return nil
            }
            if n == 0 { break }
            if result.count + n > maxBytes { return nil }
            result.append(chunk, count: n)
        }
        return result
    }

    nonisolated static func sendProxyRequest(
        gateway: URL,
        stateDirectory: URL?,
        method: String,
        path: String,
        bodyData: Data? = nil
    ) throws -> ProxyResponse {
        guard isLoopback(gateway) else { throw BridgeError.nonLoopbackGateway }
        guard let stateDirectory else { throw BridgeError.uninstalledLocalGateway }
        let upperMethod = method.uppercased()
        guard isAllowedRoute(method: upperMethod, path: path) else { throw BridgeError.disallowedRoute }
        if let bodyData, bodyData.count > maxBodyBytes { throw BridgeError.payloadTooLarge }
        guard let socketPath = verifiedSocketPath(in: stateDirectory) else {
            throw BridgeError.socketUnavailable
        }

        let fd = Darwin.socket(AF_UNIX, SOCK_STREAM, 0)
        guard fd >= 0 else { throw BridgeError.requestFailed }
        defer { Darwin.close(fd) }

        var noSigPipe: Int32 = 1
        _ = Darwin.setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &noSigPipe, socklen_t(MemoryLayout<Int32>.size))
        var timeout = timeval(tv_sec: 5, tv_usec: 0)
        _ = Darwin.setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, socklen_t(MemoryLayout<timeval>.size))
        _ = Darwin.setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, socklen_t(MemoryLayout<timeval>.size))

        var addr = sockaddr_un()
        addr.sun_family = sa_family_t(AF_UNIX)
        let pathBytes = Array(socketPath.utf8)
        let maxLen = MemoryLayout.size(ofValue: addr.sun_path)
        guard pathBytes.count < maxLen else { throw BridgeError.socketUnavailable }
        withUnsafeMutableBytes(of: &addr.sun_path) { rawPath in
            rawPath.copyBytes(from: pathBytes)
            rawPath[pathBytes.count] = 0
        }
        let addrLen = socklen_t(MemoryLayout<sa_family_t>.size + MemoryLayout<UInt8>.size + pathBytes.count + 1)
        addr.sun_len = UInt8(addrLen)

        let rc = withUnsafePointer(to: &addr) { ptr -> Int32 in
            ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) { sockPtr in
                Darwin.connect(fd, sockPtr, addrLen)
            }
        }
        guard rc == 0 else { throw BridgeError.socketUnavailable }

        var headerText = "\(upperMethod) \(path) HTTP/1.1\r\n"
        headerText += "Host: localhost\r\n"
        headerText += "Accept: application/json\r\n"
        if let bodyData, !bodyData.isEmpty {
            headerText += "Content-Type: application/json\r\n"
            headerText += "Content-Length: \(bodyData.count)\r\n"
        } else {
            headerText += "Content-Length: 0\r\n"
        }
        headerText += "Connection: close\r\n\r\n"

        var wire = Data(headerText.utf8)
        if let bodyData, !bodyData.isEmpty {
            wire.append(bodyData)
        }
        guard writeAll(fd: fd, data: wire) else { throw BridgeError.requestFailed }

        guard let rawResponse = readAll(fd: fd, maxBytes: maxResponseBytes) else {
            throw BridgeError.requestFailed
        }
        let separator = Data("\r\n\r\n".utf8)
        guard let splitRange = rawResponse.range(of: separator) else {
            throw BridgeError.requestFailed
        }
        let headData = rawResponse[..<splitRange.lowerBound]
        let responseBody = rawResponse[splitRange.upperBound...]
        guard let headStr = String(data: headData, encoding: .utf8),
              let firstLine = headStr.components(separatedBy: "\r\n").first else {
            throw BridgeError.requestFailed
        }
        let parts = firstLine.split(separator: " ")
        guard parts.count >= 2,
              parts[0].hasPrefix("HTTP/1."),
              let statusCode = Int(parts[1]) else {
            throw BridgeError.requestFailed
        }
        guard let parsedObj = try? JSONSerialization.jsonObject(with: Data(responseBody), options: []),
              let dict = parsedObj as? [String: Any] else {
            throw BridgeError.requestFailed
        }
        return ProxyResponse(status: statusCode, data: dict)
    }

    func userContentController(
        _ userContentController: WKUserContentController,
        didReceive message: WKScriptMessage,
        replyHandler: @escaping @MainActor (Any?, String?) -> Void
    ) {
        let origin = message.frameInfo.securityOrigin
        guard message.frameInfo.isMainFrame,
              let view = message.webView,
              let currentURL = view.url,
              Self.matchesGatewayOrigin(
                  protocol: origin.protocol,
                  host: origin.host,
                  port: origin.port,
                  gateway: gateway
              ),
              Self.matchesGatewayOrigin(
                  protocol: currentURL.scheme ?? "",
                  host: currentURL.host ?? "",
                  port: Self.effectivePort(for: currentURL),
                  gateway: gateway
              ),
              let req = message.body as? [String: Any],
              let method = req["method"] as? String,
              let path = req["path"] as? String else {
            replyHandler(nil, "Mail Steward native proxy is only available from the main local Jaeger workbench.")
            return
        }

        let allowedKeys: Set<String> = ["method", "path", "body"]
        guard Set(req.keys).isSubset(of: allowedKeys),
              Self.isAllowedRoute(method: method, path: path) else {
            replyHandler(nil, "Route not allowed on Mail Steward native proxy.")
            return
        }

        var bodyData: Data? = nil
        if let rawBody = req["body"], !(rawBody is NSNull) {
            guard JSONSerialization.isValidJSONObject(rawBody),
                  let encoded = try? JSONSerialization.data(withJSONObject: rawBody, options: []),
                  encoded.count <= Self.maxBodyBytes else {
                replyHandler(nil, "Invalid Mail Steward native proxy request payload.")
                return
            }
            bodyData = encoded
        }

        guard let stateDirectory else {
            replyHandler(nil, "Mail Steward native proxy requires an installed local Gateway configuration.")
            return
        }

        let gatewayURL = self.gateway
        DispatchQueue.global(qos: .userInitiated).async {
            do {
                let resp = try Self.sendProxyRequest(
                    gateway: gatewayURL,
                    stateDirectory: stateDirectory,
                    method: method,
                    path: path,
                    bodyData: bodyData
                )
                Task { @MainActor in
                    replyHandler([
                        "status": resp.status,
                        "data": resp.data,
                    ], nil)
                }
            } catch BridgeError.socketUnavailable {
                Task { @MainActor in
                    replyHandler(nil, "Mail Steward native AF_UNIX proxy is unavailable (disabled or not signed with an Apple Developer Team ID).")
                }
            } catch {
                Task { @MainActor in
                    replyHandler(nil, "Mail Steward native proxy request failed.")
                }
            }
        }
    }
}
