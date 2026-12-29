import CryptoKit
import Foundation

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

    static func main() throws {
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

        print("AppUpdaterTest: ALL PASSED")
    }
}
