import Darwin
import Foundation

/// Manage only the installed user's local launchd jobs. Remote and test clients
/// have no authority to start or stop this Mac's Gateway.
struct LocalServices {
    static let primary = "com.jenkinsrobotics.jaeger-gateway"
    let stateDirectory: URL
    private let domain = "gui/\(getuid())"
    private let jobs: [(label: String, path: String)]
    private let resumeKey: String

    /// Native requests only. WebKit always signs in through the browser form.
    static func authorize(_ request: inout URLRequest, stateDirectory: URL?) {
        guard let url = request.url, let port = url.port,
              ["127.0.0.1", "localhost", "::1", "[::1]"].contains(url.host ?? ""),
              stateDirectory != nil || port == 33418 else { return }
        let state = stateDirectory ?? FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".jaeger")
        let run = state.appendingPathComponent("run")
        struct Owner: Decodable { let pid: Int32; let port: Int }
        guard let data = try? Data(contentsOf: run.appendingPathComponent("gateway.lock")),
              let owner = try? JSONDecoder().decode(Owner.self, from: data),
              owner.port == port, owner.pid > 0, kill(owner.pid, 0) == 0,
              let key = try? String(contentsOf: run.appendingPathComponent("gateway-client.key"), encoding: .utf8),
              !key.isEmpty else { return }
        request.setValue("Bearer " + key, forHTTPHeaderField: "Authorization")
    }

    init?(gateway: URL, home: URL = FileManager.default.homeDirectoryForCurrentUser) {
        guard let port = gateway.port,
              ["127.0.0.1", "localhost", "::1", "[::1]"].contains(gateway.host ?? "") else { return nil }
        let directory = home.appendingPathComponent("Library/LaunchAgents")
        func plist(_ label: String) -> URL { directory.appendingPathComponent(label + ".plist") }
        func job(_ label: String) -> [String: Any]? {
            guard let data = try? Data(contentsOf: plist(label)),
                  let info = try? PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any],
                  info["Label"] as? String == label else { return nil }
            return info
        }
        guard let primary = job(Self.primary),
              let env = primary["EnvironmentVariables"] as? [String: String],
              env["JAEGER_GATEWAY_PORT"] == String(port),
              let command = primary["ProgramArguments"] as? [String],
              let resolvedState = Self.resolveStateDirectory(env: env, command: command, home: home) else { return nil }

        let workspace = home.appendingPathComponent("Jaeger Workspace").path
        var labels = [Self.primary]
        for suffix in ["astra", "omlx", "voice", "droid", "bridge", "mcp-http", "channels"] {
            let label = "com.jenkinsrobotics.jaeger-" + suffix
            if job(label) != nil { labels.append(label) }
        }
        // Legacy helpers are eligible only when they point to Jaeger's own workspace.
        for (label, script) in [("ai.hermes.remote-access-proxy", "remote_access_proxy.py"),
                                ("ai.hermes.a2a-push", "a2a_push_listener.py")] {
            if let args = job(label)?["ProgramArguments"] as? [String],
               args.dropFirst().first == workspace + "/" + script { labels.append(label) }
        }
        if let server = job("ai.hermes.live-mind"), server["WorkingDirectory"] as? String == workspace,
           let args = server["ProgramArguments"] as? [String],
           args.dropFirst().prefix(3).elementsEqual(["-m", "http.server", "33420"]) {
            labels.append("ai.hermes.live-mind")
        }
        jobs = labels.map { ($0, plist($0).path) }
        resumeKey = "JaegerLocalServices.\(port)"
        stateDirectory = resolvedState
    }

    /// Resolve a path to its kernel-canonical form (matching Python `Path.resolve()`),
    /// resolving symlinks on the longest existing prefix without Foundation's `/private` quirk.
    private static func canonicalPath(_ url: URL) -> String {
        let standardized = url.standardizedFileURL
        var current = standardized
        var tail: [String] = []
        while true {
            if let resolved = Darwin.realpath(current.path, nil) {
                defer { free(resolved) }
                let base = String(cString: resolved)
                if tail.isEmpty {
                    return base
                }
                let suffix = tail.reversed().joined(separator: "/")
                return base == "/" ? "/" + suffix : base + "/" + suffix
            }
            let parent = current.deletingLastPathComponent()
            if parent.path == current.path {
                return standardized.path
            }
            tail.append(current.lastPathComponent)
            current = parent
        }
    }

    /// True when `executable` names a Python interpreter (`python`, `python3`,
    /// or `python3.<minor>`), either bare or as the last component of a path.
    private static func isPythonInterpreter(_ executable: String) -> Bool {
        let name = executable.split(separator: "/", omittingEmptySubsequences: false).last.map(String.init) ?? ""
        if name == "python" || name == "python3" { return true }
        guard name.hasPrefix("python3."), name.count > "python3.".count else { return false }
        return name.dropFirst("python3.".count).allSatisfy { $0.isASCII && $0.isNumber }
    }

    /// Recognize the Gateway launch commands this app manages.
    ///
    /// - `[<path>/jaeger, "start"]` and the installed module form
    ///   `[<python>, "-B", "-m", "jaeger_ai", "start"]` (also without `-B`)
    ///   run the standard Gateway and return `false`.
    /// - `[<path>/jaeger, "core"]` runs the portable core and returns `true`.
    ///
    /// Anything else (wrong subcommand, extra arguments, another module, or a
    /// non-Python executable) returns `nil` so the app leaves that job alone.
    static func portableCoreCommand(_ command: [String]) -> Bool? {
        if command.count == 2, command[0].hasSuffix("/jaeger") {
            if command[1] == "start" { return false }
            if command[1] == "core" { return true }
            return nil
        }
        var rest = command[...]
        guard let executable = rest.first, isPythonInterpreter(executable) else { return nil }
        rest = rest.dropFirst()
        if rest.first == "-B" { rest = rest.dropFirst() }
        guard Array(rest) == ["-m", "jaeger_ai", "start"] else { return nil }
        return false
    }

    /// Resolve the canonical Gateway state directory matching Python's
    /// `resolve_effective_state_dir(..., portable_core=(command[1] == "core"))`,
    /// constrained strictly to `<home>/.jaeger` or `<home>/.jaeger/core`.
    static func resolveStateDirectory(
        env: [String: String],
        command: [String],
        home: URL
    ) -> URL? {
        guard let isPortableCore = Self.portableCoreCommand(command) else { return nil }
        let canonicalHomePath = canonicalPath(home)
        let standardRootPath = canonicalHomePath == "/" ? "/.jaeger" : canonicalHomePath + "/.jaeger"
        let coreRootPath = standardRootPath + "/core"
        let allowedRoots: Set<String> = [standardRootPath, coreRootPath]

        let rawState = (env["JAEGER_STATE_DIR"] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        if rawState.isEmpty {
            return URL(fileURLWithPath: isPortableCore ? coreRootPath : standardRootPath, isDirectory: true)
        }
        if rawState.split(separator: "/").contains("..") {
            return nil
        }
        let expanded: String
        if rawState == "~" {
            expanded = canonicalHomePath
        } else if rawState.hasPrefix("~/") {
            let rel = String(rawState.dropFirst(2))
            expanded = canonicalHomePath == "/" ? "/" + rel : canonicalHomePath + "/" + rel
        } else {
            expanded = rawState
        }
        let candidatePath = canonicalPath(URL(fileURLWithPath: expanded, isDirectory: true))
        guard allowedRoots.contains(candidatePath) else { return nil }
        return URL(fileURLWithPath: candidatePath, isDirectory: true)
    }

    static func launchctl(_ args: [String]) -> Bool {
        let task = Process()
        task.executableURL = URL(fileURLWithPath: "/bin/launchctl")
        task.arguments = args
        task.standardOutput = FileHandle.nullDevice
        task.standardError = FileHandle.nullDevice
        do { try task.run() } catch { return false }
        task.waitUntilExit()
        return task.terminationStatus == 0
    }

    func start(defaults: UserDefaults = .standard, run: ([String]) -> Bool = launchctl) {
        let resume = defaults.stringArray(forKey: resumeKey) ?? []
        for job in jobs.reversed() where job.label == Self.primary || resume.contains(job.label) {
            let target = domain + "/" + job.label
            if !run(["print", target]) {
                _ = run(["bootstrap", domain, job.path])
            }
            _ = run(["kickstart", target])
        }
    }

    func stop(defaults: UserDefaults = .standard, run: ([String]) -> Bool = launchctl) -> [String] {
        var stopped = [String]()
        var failures = [String]()
        for job in jobs {
            let target = domain + "/" + job.label
            guard run(["print", target]) else { continue }
            if run(["bootout", target]) || !run(["print", target]) {
                stopped.append(job.label)
            } else {
                failures.append(job.label)
            }
        }
        defaults.set(stopped, forKey: resumeKey)
        return failures
    }
}
