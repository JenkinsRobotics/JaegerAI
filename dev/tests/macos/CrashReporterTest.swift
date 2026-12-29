import Foundation

@main
enum CrashReporterTest {
    static func expect(_ condition: @autoclosure () -> Bool, _ message: String) {
        if !condition() {
            fputs("FAIL: \(message)\n", stderr)
            exit(1)
        }
    }

    static func main() throws {
        let tempDir = FileManager.default.temporaryDirectory
            .appendingPathComponent("jaeger-crash-test-\(UUID().uuidString)", isDirectory: true)
        defer {
            do {
                if FileManager.default.fileExists(atPath: tempDir.path) {
                    try FileManager.default.removeItem(at: tempDir)
                }
            } catch {
                fputs("WARN: cleanup failed: \(error)\n", stderr)
            }
        }

        let suiteName = "com.jenkinsrobotics.jaeger.test.crash.\(UUID().uuidString)"
        guard let defaults = UserDefaults(suiteName: suiteName) else {
            fputs("FAIL: could not create test UserDefaults\n", stderr)
            exit(1)
        }
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let reporter = CrashReporter(
            logsDirectory: tempDir,
            defaults: defaults,
            appVersion: "0.0.9",
            buildVersion: "0.0.9"
        )

        // 1. Opt-in by default (off)
        expect(!reporter.isEnabled, "crash reporting must be off by default (opt-in)")
        expect(reporter.listReports().isEmpty, "new temp directory must have no reports")

        // 2. Toggle on installs handler and creates directory
        reporter.isEnabled = true
        expect(reporter.isEnabled, "isEnabled should be true after toggle")
        expect(FileManager.default.fileExists(atPath: tempDir.path), "logsDirectory must exist after install")

        // 3. Write a symbolicated report and inspect its contents
        let reportURL = try reporter.writeReport(
            name: "NSInternalInconsistencyException",
            reason: "Synthetic test crash"
        )
        let listed = reporter.listReports()
        expect(listed.count == 1, "expected 1 report, got \(listed.count)")
        expect(listed[0].lastPathComponent == reportURL.lastPathComponent, "listed report matches written URL")

        let text = try reporter.readReport(at: reportURL)
        expect(text.contains("App Version:   0.0.9 (0.0.9)"), "report includes app version")
        expect(text.contains("Build UUID:    "), "report includes Build UUID line")
        expect(!text.contains("Build UUID:    unknown"), "executable Mach-O Build UUID should resolve")
        expect(text.contains("Exception:     NSInternalInconsistencyException"), "report includes exception name")
        expect(text.contains("Reason:        Synthetic test crash"), "report includes reason")
        expect(text.contains("Local only (never uploaded)"), "report states local-only policy")
        expect(text.contains("Symbolicated Stack (dladdr):"), "report includes dladdr symbolicated stack")

        // 4. Prune keeps only the requested count
        for i in 0..<5 {
            _ = try reporter.writeReport(name: "Test\(i)", reason: "Prune test \(i)")
        }
        reporter.pruneReports(keep: 3)
        expect(reporter.listReports().count == 3, "pruneReports(keep: 3) should leave 3 reports")

        // 5. Toggle off cleanly uninstalls
        reporter.isEnabled = false
        expect(!reporter.isEnabled, "isEnabled should be false after disabling")

        print("CrashReporterTest: ALL PASSED")
    }
}
