import Darwin
import Foundation
import MachO
import OSLog

/// Opt-in, local-only crash reporting for Jaeger AI.
/// Reports are written under ~/Library/Logs/JaegerAI/ (or an injected test directory)
/// and are never uploaded.
final class CrashReporter {
    static let enabledDefaultsKey = "JaegerSaveCrashReports"
    static let defaultKeepCount = 20
    private static let log = Logger(subsystem: "com.jenkinsrobotics.jaeger.app", category: "crash")

    let logsDirectory: URL
    let defaults: UserDefaults
    let appVersion: String
    let buildVersion: String

    // Pre-allocated C path for async-signal-safe POSIX signal handler.
    private static var signalLogPathCString: UnsafeMutablePointer<CChar>?
    private static var activeInstance: CrashReporter?
    private static let handledSignals: [Int32] = [SIGABRT, SIGILL, SIGSEGV, SIGFPE, SIGBUS, SIGTRAP]

    var isEnabled: Bool {
        get { defaults.bool(forKey: Self.enabledDefaultsKey) }
        set {
            defaults.set(newValue, forKey: Self.enabledDefaultsKey)
            if newValue {
                install()
            } else {
                uninstall()
            }
        }
    }

    init(
        logsDirectory: URL? = nil,
        defaults: UserDefaults = .standard,
        appVersion: String? = nil,
        buildVersion: String? = nil
    ) {
        if let logsDirectory {
            self.logsDirectory = logsDirectory
        } else {
            let home = FileManager.default.homeDirectoryForCurrentUser
            self.logsDirectory = home.appendingPathComponent("Library/Logs/JaegerAI", isDirectory: true)
        }
        self.defaults = defaults
        let info = Bundle.main.infoDictionary ?? [:]
        self.appVersion = appVersion ?? (info["CFBundleShortVersionString"] as? String) ?? "unknown"
        self.buildVersion = buildVersion ?? (info["CFBundleVersion"] as? String) ?? "unknown"
    }

    /// Install handlers only when the user has opted in.
    func installIfEnabled() {
        guard isEnabled else { return }
        install()
    }

    func install() {
        do {
            try FileManager.default.createDirectory(at: logsDirectory, withIntermediateDirectories: true)
        } catch {
            Self.log.error("Could not create crash log directory: \(error.localizedDescription, privacy: .public)")
            return
        }
        Self.activeInstance = self

        let signalFile = logsDirectory.appendingPathComponent("jaeger-signal-last.crash.txt").path
        if let existing = Self.signalLogPathCString {
            free(existing)
        }
        Self.signalLogPathCString = strdup(signalFile)

        NSSetUncaughtExceptionHandler { exception in
            guard let reporter = CrashReporter.activeInstance, reporter.isEnabled else { return }
            do {
                _ = try reporter.writeReport(
                    name: exception.name.rawValue,
                    reason: exception.reason ?? "Uncaught NSException",
                    callStackAddresses: exception.callStackReturnAddresses.map { $0.uintValue },
                    callStackSymbols: exception.callStackSymbols
                )
            } catch {
                CrashReporter.log.error("Failed to write uncaught exception report: \(error.localizedDescription, privacy: .public)")
            }
        }

        var action = sigaction()
        action.__sigaction_u.__sa_handler = { sig in
            if let path = CrashReporter.signalLogPathCString {
                let fd = Darwin.open(path, O_WRONLY | O_CREAT | O_TRUNC, S_IRUSR | S_IWUSR)
                if fd >= 0 {
                    let header = "JaegerAI Fatal Signal Crash Report\nSignal: "
                    _ = header.withCString { Darwin.write(fd, $0, strlen($0)) }
                    var digits: [CChar] = [0, 0, 0, 0, 0, 0, 0, 0]
                    var value = sig
                    var idx = 0
                    if value <= 0 {
                        digits[0] = 48
                        idx = 1
                    } else {
                        while value > 0 && idx < 7 {
                            digits[idx] = CChar(48 + (value % 10))
                            value /= 10
                            idx += 1
                        }
                        for i in 0..<(idx / 2) {
                            let tmp = digits[i]
                            digits[i] = digits[idx - 1 - i]
                            digits[idx - 1 - i] = tmp
                        }
                    }
                    _ = Darwin.write(fd, &digits, idx)
                    let newline = "\nNote: Written by async-signal-safe handler.\n"
                    _ = newline.withCString { Darwin.write(fd, $0, strlen($0)) }
                    Darwin.close(fd)
                }
            }
            Darwin.signal(sig, SIG_DFL)
            Darwin.raise(sig)
        }
        sigemptyset(&action.sa_mask)
        action.sa_flags = Int32(SA_RESETHAND)
        for sig in Self.handledSignals {
            sigaction(sig, &action, nil)
        }
    }

    func uninstall() {
        NSSetUncaughtExceptionHandler(nil)
        for sig in Self.handledSignals {
            Darwin.signal(sig, SIG_DFL)
        }
        if Self.activeInstance === self {
            Self.activeInstance = nil
        }
    }

    /// Read the Mach-O LC_UUID of the main executable image.
    static func executableBuildUUID() -> String {
        guard let rawHeader = _dyld_get_image_header(0) else { return "unknown" }
        let headerPtr = UnsafeRawPointer(rawHeader)
        let header64 = headerPtr.assumingMemoryBound(to: mach_header_64.self).pointee
        let ncmds = Int(header64.ncmds)
        var offset = MemoryLayout<mach_header_64>.size
        for _ in 0..<ncmds {
            let cmd = headerPtr.advanced(by: offset).assumingMemoryBound(to: load_command.self).pointee
            if cmd.cmd == LC_UUID {
                let uuidCmd = headerPtr.advanced(by: offset).assumingMemoryBound(to: uuid_command.self).pointee
                let u = uuidCmd.uuid
                let bytes: [UInt8] = [
                    u.0, u.1, u.2, u.3, u.4, u.5, u.6, u.7,
                    u.8, u.9, u.10, u.11, u.12, u.13, u.14, u.15,
                ]
                return UUID(uuid: (
                    bytes[0], bytes[1], bytes[2], bytes[3], bytes[4], bytes[5], bytes[6], bytes[7],
                    bytes[8], bytes[9], bytes[10], bytes[11], bytes[12], bytes[13], bytes[14], bytes[15]
                )).uuidString
            }
            if cmd.cmdsize == 0 { break }
            offset += Int(cmd.cmdsize)
        }
        return "unknown"
    }

    /// Symbolicate return addresses using dladdr, falling back to raw addresses.
    static func symbolicate(addresses: [UInt]) -> [String] {
        addresses.enumerated().map { idx, addr in
            var info = Dl_info()
            let ptr = UnsafeRawPointer(bitPattern: addr)
            if let ptr, dladdr(ptr, &info) != 0 {
                let image = info.dli_fname.map { URL(fileURLWithPath: String(cString: $0)).lastPathComponent } ?? "???"
                let symbol = info.dli_sname.map { String(cString: $0) } ?? "0x\(String(addr, radix: 16))"
                let offset: UInt
                if let saddr = info.dli_saddr {
                    let base = UInt(bitPattern: saddr)
                    offset = addr >= base ? addr - base : 0
                } else {
                    offset = 0
                }
                return String(format: "%-3d %-28@ 0x%016lx %@ + %lu", idx, image as NSString, addr, symbol, offset)
            }
            return String(format: "%-3d %-28@ 0x%016lx ???", idx, "???" as NSString, addr)
        }
    }

    /// Write a local symbolicated crash report and prune older reports.
    @discardableResult
    func writeReport(
        name: String,
        reason: String,
        callStackAddresses: [UInt] = Thread.callStackReturnAddresses.map { $0.uintValue },
        callStackSymbols: [String] = Thread.callStackSymbols,
        timestamp: Date = Date()
    ) throws -> URL {
        try FileManager.default.createDirectory(at: logsDirectory, withIntermediateDirectories: true)
        let iso = ISO8601DateFormatter()
        iso.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        let stamp = iso.string(from: timestamp)
        let safeStamp = stamp.replacingOccurrences(of: ":", with: "-")
        let filename = "JaegerAI-\(safeStamp)-\(UUID().uuidString.prefix(8)).crash.txt"
        let destination = logsDirectory.appendingPathComponent(filename)

        let uuid = Self.executableBuildUUID()
        let osVersion = ProcessInfo.processInfo.operatingSystemVersionString
        let dladdrFrames = Self.symbolicate(addresses: callStackAddresses)

        var lines: [String] = [
            "Jaeger AI Local Crash Report",
            "============================",
            "Timestamp:     \(stamp)",
            "App Version:   \(appVersion) (\(buildVersion))",
            "Build UUID:    \(uuid)",
            "OS Version:    \(osVersion)",
            "Exception:     \(name)",
            "Reason:        \(reason)",
            "Upload Policy: Local only (never uploaded)",
            "",
            "Symbolicated Stack (dladdr):",
        ]
        lines.append(contentsOf: dladdrFrames)
        if !callStackSymbols.isEmpty {
            lines.append("")
            lines.append("Runtime Stack Symbols:")
            lines.append(contentsOf: callStackSymbols)
        }
        lines.append("")

        let payload = lines.joined(separator: "\n")
        try Data(payload.utf8).write(to: destination, options: .atomic)
        pruneReports(keep: Self.defaultKeepCount)
        return destination
    }

    /// Return local crash reports sorted newest-first.
    func listReports() -> [URL] {
        let items: [URL]
        do {
            items = try FileManager.default.contentsOfDirectory(
                at: logsDirectory,
                includingPropertiesForKeys: [.contentModificationDateKey],
                options: [.skipsHiddenFiles]
            )
        } catch {
            if (error as NSError).code != NSFileReadNoSuchFileError {
                Self.log.error("Could not list crash reports: \(error.localizedDescription, privacy: .public)")
            }
            return []
        }
        return items
            .filter { $0.lastPathComponent.hasSuffix(".crash.txt") }
            .sorted { lhs, rhs in
                let lDate = Self.modificationDate(of: lhs)
                let rDate = Self.modificationDate(of: rhs)
                if lDate != rDate { return lDate > rDate }
                return lhs.lastPathComponent > rhs.lastPathComponent
            }
    }

    func readReport(at url: URL) throws -> String {
        try String(contentsOf: url, encoding: .utf8)
    }

    func pruneReports(keep: Int) {
        guard keep >= 0 else { return }
        let reports = listReports()
        guard reports.count > keep else { return }
        for stale in reports.dropFirst(keep) {
            do {
                try FileManager.default.removeItem(at: stale)
            } catch {
                Self.log.error("Could not remove stale crash report \(stale.lastPathComponent, privacy: .public): \(error.localizedDescription, privacy: .public)")
            }
        }
    }

    private static func modificationDate(of url: URL) -> Date {
        do {
            return try url.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate ?? .distantPast
        } catch {
            log.error("Could not read modification date for \(url.lastPathComponent, privacy: .public): \(error.localizedDescription, privacy: .public)")
            return .distantPast
        }
    }
}
