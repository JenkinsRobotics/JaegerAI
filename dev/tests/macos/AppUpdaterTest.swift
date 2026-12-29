import CryptoKit
import Darwin
import Foundation


/// Minimal loopback HTTP/1.1 server for downloadAndVerify tests (127.0.0.1, ephemeral port).
final class LoopbackServer {
    struct Route {
        let status: Int
        let location: String?
        let body: Data
    }

    private let listenFD: Int32
    let port: UInt16
    private let lock = NSLock()
    private var routes: [String: Route] = [:]
    private var stopped = false

    init() throws {
        let fd = socket(AF_INET, SOCK_STREAM, 0)
        guard fd >= 0 else { throw POSIXError(.init(rawValue: errno) ?? .EIO) }
        var yes: Int32 = 1
        setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &yes, socklen_t(MemoryLayout<Int32>.size))
        var addr = sockaddr_in()
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = 0
        addr.sin_addr = in_addr(s_addr: inet_addr("127.0.0.1"))
        let bound = withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                Darwin.bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        guard bound == 0, listen(fd, 16) == 0 else {
            close(fd)
            throw POSIXError(.init(rawValue: errno) ?? .EIO)
        }
        var actual = sockaddr_in()
        var len = socklen_t(MemoryLayout<sockaddr_in>.size)
        let named = withUnsafeMutablePointer(to: &actual) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { getsockname(fd, $0, &len) }
        }
        guard named == 0 else {
            close(fd)
            throw POSIXError(.init(rawValue: errno) ?? .EIO)
        }
        listenFD = fd
        port = UInt16(bigEndian: actual.sin_port)
        let thread = Thread { [self] in serve() }
        thread.start()
    }

    func set(_ path: String, status: Int = 200, location: String? = nil, body: Data = Data()) {
        lock.lock()
        routes[path] = Route(status: status, location: location, body: body)
        lock.unlock()
    }

    func url(_ path: String) -> String { "http://127.0.0.1:\(port)\(path)" }

    func stop() {
        lock.lock()
        stopped = true
        lock.unlock()
        shutdown(listenFD, SHUT_RDWR)
        close(listenFD)
    }

    private func serve() {
        while true {
            let client = accept(listenFD, nil, nil)
            if client < 0 {
                lock.lock()
                let done = stopped
                lock.unlock()
                if done { return }
                continue
            }
            handle(client)
            close(client)
        }
    }

    private func handle(_ client: Int32) {
        var request = Data()
        var buffer = [UInt8](repeating: 0, count: 4096)
        while request.range(of: Data("\r\n\r\n".utf8)) == nil {
            let n = read(client, &buffer, buffer.count)
            if n <= 0 { return }
            request.append(buffer, count: n)
        }
        let firstLine = String(decoding: request, as: UTF8.self).split(separator: "\r\n").first ?? ""
        let parts = firstLine.split(separator: " ")
        let path = parts.count >= 2 ? String(parts[1]) : "/"
        lock.lock()
        let route = routes[path]
        lock.unlock()
        var response: Data
        if let route {
            var head = "HTTP/1.1 \(route.status) X\r\nContent-Length: \(route.body.count)\r\nConnection: close\r\n"
            if let location = route.location { head += "Location: \(location)\r\n" }
            head += "\r\n"
            response = Data(head.utf8) + route.body
        } else {
            response = Data("HTTP/1.1 404 X\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".utf8)
        }
        response.withUnsafeBytes { raw in
            var sent = 0
            while sent < raw.count {
                let n = write(client, raw.baseAddress!.advanced(by: sent), raw.count - sent)
                if n <= 0 { return }
                sent += n
            }
        }
    }
}

@main
enum AppUpdaterTest {
    static func expect(_ condition: @autoclosure () -> Bool, _ message: String) {
        if !condition() {
            fputs("FAIL: \(message)\n", stderr)
            exit(1)
        }
    }

    static func makeFeedXML(
        version: String,
        shortVersion: String,
        url: String,
        length: Int,
        signature: String
    ) -> Data {
        let xml = """
        <?xml version="1.0" encoding="utf-8"?>
        <rss version="2.0" xmlns:sparkle="http://www.andymatuschak.org/xml-namespaces/sparkle">
          <channel>
            <title>Jaeger AI Releases</title>
            <item>
              <title>Version \(shortVersion)</title>
              <sparkle:version>\(version)</sparkle:version>
              <sparkle:shortVersionString>\(shortVersion)</sparkle:shortVersionString>
              <description>Stability improvements.</description>
              <enclosure url="\(url)" length="\(length)" type="application/octet-stream" sparkle:edSignature="\(signature)" />
            </item>
          </channel>
        </rss>
        """
        return Data(xml.utf8)
    }

    static func main() async throws {
        let suiteName = "com.jenkinsrobotics.jaeger.test.updater.\(UUID().uuidString)"
        guard let defaults = UserDefaults(suiteName: suiteName) else {
            fputs("FAIL: could not create test UserDefaults\n", stderr)
            exit(1)
        }
        defer { defaults.removePersistentDomain(forName: suiteName) }

        // Generate an ephemeral Ed25519 keypair in memory for testing (never production keys).
        let privateKey = Curve25519.Signing.PrivateKey()
        let publicKeyBase64 = privateKey.publicKey.rawRepresentation.base64EncodedString()
        let archivePayload = Data("synthetic-jaeger-archive-bytes-v0.0.10".utf8)
        let validSig = try privateKey.signature(for: archivePayload).base64EncodedString()

        // 1. Default opt-in state is OFF
        let unconfigured = AppUpdater(feedURLString: "", publicEDKey: "", currentVersion: "0.0.9", defaults: defaults)
        expect(!unconfigured.autoCheckEnabled, "auto-update check must be off by default")
        expect(!unconfigured.isConfigured, "empty feed/key must report not configured")

        // 2. Valid signature + newer version
        let updater = AppUpdater(
            feedURLString: "https://example.invalid/appcast.xml",
            publicEDKey: publicKeyBase64,
            currentVersion: "0.0.9",
            defaults: defaults
        )
        let newerXML = makeFeedXML(
            version: "0.0.10",
            shortVersion: "0.0.10",
            url: "https://example.invalid/JaegerAI-0.0.10.zip",
            length: archivePayload.count,
            signature: validSig
        )
        let result = try updater.evaluateAppcast(newerXML)
        guard case .updateAvailable(let item) = result else {
            fputs("FAIL: expected updateAvailable for 0.0.10 > 0.0.9\n", stderr)
            exit(1)
        }
        expect(item.version == "0.0.10", "parsed version mismatch")
        expect(item.shortVersion == "0.0.10", "parsed shortVersion mismatch")
        expect(item.enclosureLength == Int64(archivePayload.count), "parsed enclosure length mismatch")
        try updater.verifyArchive(archivePayload, for: item)

        // 3. Tampered archive fails Ed25519 verification
        let tamperedPayload = Data("tampered-jaeger-archive-bytes".utf8)
        do {
            try updater.verifyArchive(tamperedPayload, for: item)
            fputs("FAIL: tampered archive should not verify\n", stderr)
            exit(1)
        } catch AppUpdaterError.signatureMismatch {
            // expected
        }

        // 4. Bad signature from a different key fails verification
        let otherKey = Curve25519.Signing.PrivateKey()
        let badSig = try otherKey.signature(for: archivePayload).base64EncodedString()
        let badSigXML = makeFeedXML(
            version: "0.0.10",
            shortVersion: "0.0.10",
            url: "https://example.invalid/JaegerAI-0.0.10.zip",
            length: archivePayload.count,
            signature: badSig
        )
        guard case .updateAvailable(let badItem) = try updater.evaluateAppcast(badSigXML) else {
            fputs("FAIL: expected parsed item for bad signature test\n", stderr)
            exit(1)
        }
        do {
            try updater.verifyArchive(archivePayload, for: badItem)
            fputs("FAIL: wrong-key signature should not verify\n", stderr)
            exit(1)
        } catch AppUpdaterError.signatureMismatch {
            // expected
        }

        // 5. Older version reports up-to-date
        let olderXML = makeFeedXML(
            version: "0.0.8",
            shortVersion: "0.0.8",
            url: "https://example.invalid/JaegerAI-0.0.8.zip",
            length: archivePayload.count,
            signature: validSig
        )
        let olderResult = try updater.evaluateAppcast(olderXML)
        expect(olderResult == .upToDate(currentVersion: "0.0.9", latestVersion: "0.0.8"), "older version should be up-to-date")

        // 6. Equal version reports up-to-date
        let sameXML = makeFeedXML(
            version: "0.0.9",
            shortVersion: "0.0.9",
            url: "https://example.invalid/JaegerAI-0.0.9.zip",
            length: archivePayload.count,
            signature: validSig
        )
        let sameResult = try updater.evaluateAppcast(sameXML)
        expect(sameResult == .upToDate(currentVersion: "0.0.9", latestVersion: "0.0.9"), "equal version should be up-to-date")

        // 7. Malformed XML throws AppUpdaterError.malformedXML
        let brokenXML = Data("<rss><channel><item><title>unclosed".utf8)
        do {
            _ = try updater.evaluateAppcast(brokenXML)
            fputs("FAIL: malformed XML should throw\n", stderr)
            exit(1)
        } catch AppUpdaterError.malformedXML {
            // expected
        }


        // 8. D-1(c): garbage non-base64 signature is rejected at parse time
        let garbageXML = makeFeedXML(
            version: "0.0.10", shortVersion: "0.0.10",
            url: "https://example.invalid/JaegerAI-0.0.10.zip",
            length: archivePayload.count, signature: "!!!not-base64-sig"
        )
        let garbageResult = try updater.evaluateAppcast(garbageXML)
        expect(garbageResult == .upToDate(currentVersion: "0.0.9", latestVersion: nil),
               "garbage signature must not yield updateAvailable, got \(garbageResult)")

        // 8b. Wrong-length (but valid base64) signature is rejected at parse time
        let shortSigXML = makeFeedXML(
            version: "0.0.10", shortVersion: "0.0.10",
            url: "https://example.invalid/JaegerAI-0.0.10.zip",
            length: archivePayload.count, signature: Data("short".utf8).base64EncodedString()
        )
        let shortSigResult = try updater.evaluateAppcast(shortSigXML)
        expect(shortSigResult == .upToDate(currentVersion: "0.0.9", latestVersion: nil),
               "wrong-length signature must not yield updateAvailable")

        // 9. D-2: plain http enclosure to a non-loopback host is rejected at parse time
        for badURL in ["http://evil.example/a.zip", "file:///tmp/a.zip", "ftp://example.invalid/a.zip"] {
            let badURLXML = makeFeedXML(
                version: "0.0.10", shortVersion: "0.0.10", url: badURL,
                length: archivePayload.count, signature: validSig
            )
            let badURLResult = try updater.evaluateAppcast(badURLXML)
            expect(badURLResult == .upToDate(currentVersion: "0.0.9", latestVersion: nil),
                   "insecure enclosure \(badURL) must not yield updateAvailable")
        }
        expect(UpdateURLPolicy.isAllowed(URL(string: "http://127.0.0.1:1234/a.zip")!), "loopback http allowed")
        expect(UpdateURLPolicy.isAllowed(URL(string: "http://localhost/a.zip")!), "localhost http allowed")
        expect(!UpdateURLPolicy.isAllowed(URL(string: "http://evil.example/a.zip")!), "remote http rejected")

        // 10. downloadAndVerify against a loopback server
        let server = try LoopbackServer()
        defer { server.stop() }
        server.set("/valid.zip", body: archivePayload)
        server.set("/short.zip", body: archivePayload.prefix(5))
        server.set("/redirect-evil.zip", status: 302, location: "http://evil.example/a.zip")
        server.set("/redirect-ok.zip", status: 302, location: server.url("/valid.zip"))
        server.set("/feed-redirect-evil.xml", status: 302, location: "http://evil.example/appcast.xml")

        let workDir = FileManager.default.temporaryDirectory
            .appendingPathComponent("jaeger-updater-test-\(UUID().uuidString)", isDirectory: true)
        defer {
            do {
                if FileManager.default.fileExists(atPath: workDir.path) {
                    try FileManager.default.removeItem(at: workDir)
                }
            } catch {
                fputs("WARN: cleanup failed: \(error)\n", stderr)
            }
        }
        func leftovers() -> [String] {
            do {
                guard FileManager.default.fileExists(atPath: workDir.path) else { return [] }
                return try FileManager.default.contentsOfDirectory(atPath: workDir.path)
            } catch {
                fputs("FAIL: could not list \(workDir.path): \(error)\n", stderr)
                exit(1)
            }
        }
        func makeItem(_ path: String, length: Int, signature: String, absolute: String? = nil) -> AppcastItem {
            AppcastItem(
                title: "t", version: "0.0.10", shortVersion: "0.0.10",
                enclosureURL: URL(string: absolute ?? server.url(path))!,
                enclosureLength: Int64(length), edSignature: signature, releaseNotes: ""
            )
        }
        func expectFailure(_ label: String, _ body: () async throws -> URL) async {
            do {
                let url = try await body()
                fputs("FAIL: \(label) should fail closed, got \(url.path)\n", stderr)
                exit(1)
            } catch let error as AppUpdaterError {
                print("  \(label): failed closed with \(error)")
            } catch {
                fputs("FAIL: \(label) threw unexpected \(error)\n", stderr)
                exit(1)
            }
            expect(leftovers().isEmpty, "\(label) must remove temp files, found \(leftovers())")
        }

        // (a) valid signature + matching length succeeds
        let verified = try await updater.downloadAndVerify(
            item: makeItem("/valid.zip", length: archivePayload.count, signature: validSig),
            directory: workDir
        )
        expect(FileManager.default.fileExists(atPath: verified.path), "verified archive must exist")
        let verifiedBytes = try Data(contentsOf: verified)
        expect(verifiedBytes == archivePayload, "verified archive bytes must match")
        expect(verified.lastPathComponent == "valid.zip", "verified archive keeps enclosure name")
        try FileManager.default.removeItem(at: verified.deletingLastPathComponent())

        // (a2) loopback redirect to loopback is allowed and verifies
        let viaRedirect = try await updater.downloadAndVerify(
            item: makeItem("/redirect-ok.zip", length: archivePayload.count, signature: validSig),
            directory: workDir
        )
        let redirectBytes = try Data(contentsOf: viaRedirect)
        expect(redirectBytes == archivePayload, "loopback redirect archive must verify")
        try FileManager.default.removeItem(at: viaRedirect.deletingLastPathComponent())

        // (b) wrong-key signature fails closed and removes temp file
        await expectFailure("wrong-key signature") {
            try await updater.downloadAndVerify(
                item: makeItem("/valid.zip", length: archivePayload.count, signature: badSig),
                directory: workDir
            )
        }

        // (c) garbage signature fails closed in downloadAndVerify
        await expectFailure("garbage signature") {
            try await updater.downloadAndVerify(
                item: makeItem("/valid.zip", length: archivePayload.count, signature: "!!!not-base64-sig"),
                directory: workDir
            )
        }

        // (d) length mismatch fails closed and removes temp file
        await expectFailure("length mismatch") {
            try await updater.downloadAndVerify(
                item: makeItem("/short.zip", length: archivePayload.count, signature: validSig),
                directory: workDir
            )
        }

        // (e) D-2: redirect to http://evil.example is rejected and removes temp file
        await expectFailure("redirect to evil http") {
            try await updater.downloadAndVerify(
                item: makeItem("/redirect-evil.zip", length: archivePayload.count, signature: validSig),
                directory: workDir
            )
        }

        // (f) D-2: directly constructed insecure enclosure URL fails closed before download
        await expectFailure("insecure enclosure URL") {
            try await updater.downloadAndVerify(
                item: makeItem("", length: archivePayload.count, signature: validSig, absolute: "http://evil.example/a.zip"),
                directory: workDir
            )
        }

        // (g) feed redirect to http://evil.example fails closed
        let feedUpdater = AppUpdater(
            feedURLString: server.url("/feed-redirect-evil.xml"),
            publicEDKey: publicKeyBase64, currentVersion: "0.0.9", defaults: defaults
        )
        do {
            _ = try await feedUpdater.fetchAndCheck()
            fputs("FAIL: feed redirect to evil http should fail closed\n", stderr)
            exit(1)
        } catch let error as AppUpdaterError {
            print("  feed redirect to evil http: failed closed with \(error)")
        }

        print("AppUpdaterTest: ALL PASSED")
    }
}
