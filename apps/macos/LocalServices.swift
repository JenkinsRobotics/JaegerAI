import Foundation

/// Manage only the installed user's local launchd jobs. Remote and test clients
/// have no authority to start or stop this Mac's Gateway.
struct LocalServices {
    static let primary = "com.jenkinsrobotics.jaeger-gateway"
    private let domain = "gui/\(getuid())"
    private let jobs: [(label: String, path: String)]
    private let resumeKey: String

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
              env["JAEGER_STATE_DIR"] == home.appendingPathComponent(".jaeger").path,
              let command = primary["ProgramArguments"] as? [String],
              command.count == 2, command[0].hasSuffix("/jaeger"), command[1] == "start" else { return nil }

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
            if !run(["print", domain + "/" + job.label]) {
                _ = run(["bootstrap", domain, job.path])
            }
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
