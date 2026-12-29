"""Exercise Mac Quit and reopen using temporary plists and a fake launchctl."""

import plistlib
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.skipif(sys.platform != "darwin", reason="Mac launchd lifecycle")
def test_only_matching_local_jobs_stop_and_resume(tmp_path):
    agents = tmp_path / "Library/LaunchAgents"
    agents.mkdir(parents=True)
    label = "com.jenkinsrobotics.jaeger-gateway"
    jobs = {
        label: {
            "ProgramArguments": ["/installed/jaeger", "start"],
            "EnvironmentVariables": {
                "JAEGER_GATEWAY_PORT": "43121",
                "JAEGER_STATE_DIR": str(tmp_path / ".jaeger"),
            },
        },
        "com.jenkinsrobotics.jaeger-astra": {},
        "com.jenkinsrobotics.jaeger-omlx": {},
        "ai.hermes.remote-access-proxy": {
            "ProgramArguments": ["python", "/other/proxy.py"]
        },
        "ai.hermes.gateway": {},
    }
    for name, data in jobs.items():
        (agents / f"{name}.plist").write_bytes(plistlib.dumps({"Label": name, **data}))
    main = tmp_path / "main.swift"
    main.write_text(
        """
import Foundation
let home = URL(fileURLWithPath: CommandLine.arguments[1])
func services(_ url: String) -> LocalServices? {
    LocalServices(gateway: URL(string: url)!, home: home)
}
precondition(services("http://example.org:43121") == nil)
precondition(services("http://localhost:43999") == nil)
let owner = services("http://127.0.0.1:43121")!
let defaults = UserDefaults(suiteName: UUID().uuidString)!
let initial: Set<String> = [LocalServices.primary, "com.jenkinsrobotics.jaeger-astra",
                            "ai.hermes.gateway", "ai.hermes.remote-access-proxy"]
var running = initial
func mock(_ args: [String]) -> Bool {
    let label = URL(fileURLWithPath: args.last!).lastPathComponent
    switch args[0] {
    case "print": return running.contains(label)
    case "bootout": return running.remove(label) != nil
    case "bootstrap": return running.insert(String(label.dropLast(6))).inserted
    case "kickstart": return running.contains(label)
    default: fatalError()
    }
}
precondition(owner.stop(defaults: defaults, run: mock).isEmpty)
precondition(running == ["ai.hermes.gateway", "ai.hermes.remote-access-proxy"])
owner.start(defaults: defaults, run: mock)
precondition(running == initial)
let failed = owner.stop(defaults: defaults) { $0[0] == "bootout" ? false : mock($0) }
precondition(failed == [LocalServices.primary, "com.jenkinsrobotics.jaeger-astra"])
"""
    )
    executable = tmp_path / "lifecycle"
    subprocess.run(
        [
            "xcrun",
            "swiftc",
            "-module-cache-path",
            str(tmp_path / "swift-cache"),
            str(Path(__file__).resolve().parents[2] / "apps/macos/LocalServices.swift"),
            str(main),
            "-o",
            str(executable),
        ],
        check=True,
        timeout=90,
    )
    subprocess.run([str(executable), str(tmp_path)], check=True, timeout=10)


MACOS = Path(__file__).resolve().parents[2] / "apps/macos"


def _section(text, start, end):
    """Return the source between the first start marker and the next end marker."""
    begin = text.index(start)
    return text[begin : text.index(end, begin + len(start))]


def test_main_swift_starts_local_services_on_launch():
    main = (MACOS / "main.swift").read_text()
    assert "self.services = LocalServices(gateway: gateway)" in main
    launch = _section(main, "func applicationDidFinishLaunching", "private func makeStatusMenu")
    assert "if let services {" in launch
    assert "retryUntil = Date().addingTimeInterval(30)" in launch
    assert "startup = Task.detached { services.start() }" in launch


def test_only_confirmed_shutdown_stops_local_services_after_startup():
    main = (MACOS / "main.swift").read_text()
    quit_ = _section(
        main,
        "func applicationShouldTerminate(",
        "func applicationShouldTerminateAfterLastWindowClosed",
    )
    assert main.count('"Quit Desktop Interface", action: #selector(NSApplication.terminate(_:))') == 2
    assert 'private var shutdownRequested = false' in main
    assert main.count('shutdownRequested = true') == 1
    confirm = _section(main, 'private func confirmShutdown()', 'func applicationShouldTerminate(')
    assert confirm.index('guard alert.runModal() == .alertSecondButtonReturn else { return }') < confirm.index('shutdownRequested = true') < confirm.index('NSApp.terminate(nil)')
    assert main.count('services.stop()') == 1
    assert quit_.index('guard shutdownRequested, let services else { return .terminateNow }') < quit_.index('services.stop()')
    assert "retryUntil = .distantPast" in quit_
    # Quit waits for the launch-time start() before stopping, so a slow start
    # cannot re-bootstrap jobs after stop() ran.
    assert quit_.index("await startup?.value") < quit_.index("services.stop()")
    assert "sender.reply(toApplicationShouldTerminate: true)" in quit_
    assert "return .terminateLater" in quit_


def test_main_swift_retries_failed_load_only_during_startup_window():
    main = (MACOS / "main.swift").read_text()
    failed = _section(
        main,
        "didFailProvisionalNavigation",
        "func webView(_ webView: WKWebView, didFinish",
    )
    assert (
        "(error as? URLError)?.code == .cannotConnectToHost, Date() < retryUntil" in failed
        or (
            "let code = (error as? URLError)?.code" in failed
            and "code == .cannotConnectToHost, Date() < retryUntil" in failed
        )
    )
    assert "Date() < self.retryUntil, !webView.isLoading" in failed
    assert "webView.load(URLRequest(url: self.gateway))" in failed
    finished = _section(
        main,
        "func webView(_ webView: WKWebView, didFinish",
        "@objc private func updateSceneBudget",
    )
    assert "retryUntil = .distantPast" in finished


def test_macos_app_stamps_bundle_version():
    source = (MACOS.parents[1] / "jaeger_ai/macos_app.py").read_text()
    assert 'MACOS_APP_VERSION = "0.0.9"' in source
    assert 'plist["CFBundleShortVersionString"] = MACOS_APP_VERSION' in source
    assert 'plist["CFBundleVersion"] = MACOS_APP_VERSION' in source


CHROME = MACOS / "ShellChrome.swift"


def test_window_resize_bounds_allow_compact_medium_and_desktop_sizes():
    main = (MACOS / "main.swift").read_text()
    chrome = CHROME.read_text()
    show = _section(main, "@objc private func showWindow", "@objc private func awakeSettings")
    assert ".resizable" in show
    assert "ShellChrome.apply(to: window, webView: view)" in show
    # No stale fixed minimum that disagrees with the chrome bounds.
    assert "window.minSize" not in show
    assert "static let minimumContentSize = NSSize(width: 480, height: 600)" in chrome
    assert "window.styleMask.insert(.resizable)" in chrome
    assert "window.contentMinSize = minimumContentSize" in chrome
    # The web view fills the content area at every size.
    assert "webView.autoresizingMask = [.width, .height]" in chrome


def test_dark_light_canvas_uses_dynamic_token_colors():
    chrome = CHROME.read_text()
    assert "NSColor(name: NSColor.Name(\"JaegerCanvas\"))" in chrome
    assert "bestMatch(from: [.aqua, .darkAqua]) == .darkAqua ? darkCanvas : lightCanvas" in chrome
    # Nexus canvas (frontend/nexus/src/app.css): #eef1f6 light, #0b1018 dark.
    assert "lightCanvas = NSColor(srgbRed: 0xEE / 255, green: 0xF1 / 255, blue: 0xF6 / 255, alpha: 1)" in chrome
    assert "darkCanvas = NSColor(srgbRed: 0x0B / 255, green: 0x10 / 255, blue: 0x18 / 255, alpha: 1)" in chrome
    assert "window.backgroundColor = canvas" in chrome
    # WKWebView resolves dynamic colours once, so the under-page colour is the resolved canvas,
    # refreshed whenever the window appearance changes.
    assert "webView.underPageBackgroundColor = ShellChrome.resolvedCanvas(for: window.effectiveAppearance)" in chrome
    assert "effectiveAppearance, options: [.new]" in chrome
    # Initial chrome must not pin the window to dark; it follows the system appearance.
    apply = _section(chrome, "static func apply(to window: NSWindow, webView: WKWebView)", "/// Nexus in-app theme")
    assert "window.appearance = nil" in apply
    assert "NSAppearance(named: .darkAqua)" not in apply
    assert "#0b0b18" not in chrome and "#121212" not in chrome and "#fcfcfc" not in chrome


@pytest.mark.skipif(sys.platform != "darwin", reason="AppKit dynamic colours")
def test_dynamic_canvas_resolves_token_colors_in_light_and_dark(tmp_path):
    harness = tmp_path / "main.swift"  # top-level code needs main.swift
    harness.write_text(
        """
import AppKit
import WebKit
func hex(_ color: NSColor, in name: NSAppearance.Name) -> String {
    var out = ""
    NSAppearance(named: name)!.performAsCurrentDrawingAppearance {
        let c = color.usingColorSpace(.sRGB)!
        out = String(format: "#%02x%02x%02x", Int((c.redComponent * 255).rounded()),
                     Int((c.greenComponent * 255).rounded()), Int((c.blueComponent * 255).rounded()))
    }
    return out
}
precondition(hex(ShellChrome.canvas, in: .aqua) == "#eef1f6")
precondition(hex(ShellChrome.canvas, in: .darkAqua) == "#0b1018")
precondition(ShellChrome.minimumContentSize == NSSize(width: 480, height: 600))
let app = NSApplication.shared
app.setActivationPolicy(.prohibited)
let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 800, height: 700),
                      styleMask: [.titled, .closable, .miniaturizable, .resizable],
                      backing: .buffered, defer: false)
window.isReleasedWhenClosed = false
let webView = WKWebView(frame: .zero)
ShellChrome.apply(to: window, webView: webView)
precondition(window.appearance == nil, "window appearance must not be forced")
for name in [NSAppearance.Name.aqua, .darkAqua] {
    window.appearance = NSAppearance(named: name)
    let expected = name == .darkAqua ? "#0b1018" : "#eef1f6"
    precondition(hex(window.backgroundColor!, in: name) == expected)
    precondition(hex(webView.underPageBackgroundColor!, in: name) == expected)
}
window.appearance = nil
print("chrome ok")
"""
    )
    executable = tmp_path / "chrome"
    subprocess.run(
        ["xcrun", "swiftc", "-module-cache-path", str(tmp_path / "swift-cache"),
         str(CHROME), str(harness), "-framework", "WebKit", "-o", str(executable)],
        check=True, timeout=120,
    )
    result = subprocess.run([str(executable)], check=True, timeout=10, capture_output=True, text=True)
    assert result.stdout.strip() == "chrome ok"


def test_main_swift_installs_mail_auth_bridge_with_verified_state_directory():
    main = (MACOS / "main.swift").read_text()
    show = _section(main, "@objc private func showWindow", "@objc private func awakeSettings")
    assert "MailAuthBridge(gateway: gateway, stateDirectory: services?.stateDirectory).install(in: view)" in show
    # Production builds MUST disable WKWebView inspectability.
    assert "#if DEBUG" in show
    assert "view.isInspectable = false" in show


def test_mail_auth_bridge_source_uses_fd_o_nofollow_and_fstat_not_lstat():
    src = (MACOS / "MailAuthBridge.swift").read_text()
    verify_fn = _section(
        src,
        "nonisolated static func verifiedSocketPath",
        "nonisolated private static func writeAll",
    )
    assert "O_NOFOLLOW" in verify_fn
    assert "Darwin.openat" in verify_fn
    assert "Darwin.fstat" in verify_fn
    assert "Darwin.fstatat" in verify_fn
    assert "AT_SYMLINK_NOFOLLOW" in verify_fn
    assert "S_IFSOCK" in verify_fn
    assert "lstat(" not in verify_fn
    assert "Data(contentsOf:" not in src
    assert "mail-steward-native.secret" not in src
    assert '"token":' not in src


@pytest.mark.skipif(sys.platform != "darwin", reason="Mac LocalServices state dir alignment")
def test_local_services_state_directory_aligns_with_standard_and_portable_core(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    symlink_home = tmp_path / "symlink_home"
    symlink_home.mkdir()
    (symlink_home / ".jaeger").symlink_to(outside)

    harness = tmp_path / "main.swift"
    harness.write_text(
        """
import Foundation
let home = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
let symlinkHome = URL(fileURLWithPath: CommandLine.arguments[2], isDirectory: true)
let canonicalHome = home.resolvingSymlinksInPath().standardizedFileURL
let stdRoot = canonicalHome.appendingPathComponent(".jaeger", isDirectory: true).standardizedFileURL
let coreRoot = stdRoot.appendingPathComponent("core", isDirectory: true).standardizedFileURL

// Standard start with explicit or omitted JAEGER_STATE_DIR
precondition(
    LocalServices.resolveStateDirectory(
        env: ["JAEGER_STATE_DIR": stdRoot.path],
        command: ["/installed/jaeger", "start"],
        home: home
    )?.path == stdRoot.path
)
precondition(
    LocalServices.resolveStateDirectory(
        env: [:],
        command: ["/installed/jaeger", "start"],
        home: home
    )?.path == stdRoot.path
)

// Portable core with omitted or explicit ~/.jaeger/core
precondition(
    LocalServices.resolveStateDirectory(
        env: [:],
        command: ["/installed/jaeger", "core"],
        home: home
    )?.path == coreRoot.path
)
precondition(
    LocalServices.resolveStateDirectory(
        env: ["JAEGER_STATE_DIR": coreRoot.path],
        command: ["/installed/jaeger", "core"],
        home: home
    )?.path == coreRoot.path
)
precondition(
    LocalServices.resolveStateDirectory(
        env: ["JAEGER_STATE_DIR": "~/.jaeger/core"],
        command: ["/installed/jaeger", "core"],
        home: home
    )?.path == coreRoot.path
)

// Out-of-root, traversal, symlinked ~/.jaeger, and invalid subcommands fail closed
precondition(
    LocalServices.resolveStateDirectory(
        env: ["JAEGER_STATE_DIR": "/tmp/evil"],
        command: ["/installed/jaeger", "start"],
        home: home
    ) == nil
)
precondition(
    LocalServices.resolveStateDirectory(
        env: ["JAEGER_STATE_DIR": stdRoot.path + "/../outside"],
        command: ["/installed/jaeger", "start"],
        home: home
    ) == nil
)
precondition(
    LocalServices.resolveStateDirectory(
        env: ["JAEGER_STATE_DIR": symlinkHome.appendingPathComponent(".jaeger").path],
        command: ["/installed/jaeger", "start"],
        home: symlinkHome
    ) == nil
)
precondition(
    LocalServices.resolveStateDirectory(
        env: [:],
        command: ["/installed/jaeger", "other"],
        home: home
    ) == nil
)
print("state-dir-align ok")
"""
    )
    executable = tmp_path / "state_dir_align"
    subprocess.run(
        [
            "xcrun",
            "swiftc",
            "-module-cache-path",
            str(tmp_path / "swift-cache"),
            str(MACOS / "LocalServices.swift"),
            str(harness),
            "-o",
            str(executable),
        ],
        check=True,
        timeout=90,
    )
    result = subprocess.run(
        [str(executable), str(tmp_path / "normal_home"), str(symlink_home)],
        check=True,
        timeout=10,
        capture_output=True,
        text=True,
    )
    assert result.stdout.strip() == "state-dir-align ok"


@pytest.mark.skipif(sys.platform != "darwin", reason="Mac WKWebView MailAuthBridge AF_UNIX proxy")
def test_mail_auth_bridge_enforces_0600_socket_allowlist_and_af_unix_proxy(tmp_path):
    import json
    import os
    import socket
    import tempfile
    import threading

    seen_requests = []

    with tempfile.TemporaryDirectory(prefix="ms-sw-", dir="/tmp") as short_root:
        root = Path(short_root)
        good_state = root / "g"
        (good_state / "run").mkdir(parents=True)
        os.chmod(good_state, 0o700)
        os.chmod(good_state / "run", 0o700)
        good_sock_path = good_state / "run/mail-steward-native.sock"

        srv_sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv_sock.bind(str(good_sock_path))
        os.chmod(good_sock_path, 0o600)
        srv_sock.listen(4)
        srv_sock.settimeout(0.5)
        stop_evt = threading.Event()

        def serve():
            while not stop_evt.is_set():
                try:
                    conn, _ = srv_sock.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break
                with conn:
                    raw = conn.recv(65536)
                    head, _, body = raw.partition(b"\r\n\r\n")
                    req_line = head.decode("ascii", errors="replace").splitlines()[0]
                    parts = req_line.split(" ")
                    method, path = parts[0], parts[1]
                    parsed_body = json.loads(body.decode("utf-8")) if body else None
                    seen_requests.append((method, path, parsed_body))
                    if method == "GET" and path == "/v1/addons/mail-steward/status":
                        resp = {"ok": True, "settings": {"enabled": False}}
                        code, reason = 200, "OK"
                    elif method == "PUT" and path == "/v1/addons/mail-steward/settings":
                        resp = {"ok": True, "settings": {"cadence_seconds": parsed_body["cadence_seconds"]}}
                        code, reason = 200, "OK"
                    else:
                        resp = {"ok": False, "error": "Forbidden"}
                        code, reason = 403, "Forbidden"
                    payload = json.dumps(resp).encode("utf-8")
                    wire = (
                        f"HTTP/1.1 {code} {reason}\r\n"
                        f"Content-Type: application/json\r\n"
                        f"Content-Length: {len(payload)}\r\n"
                        f"Connection: close\r\n\r\n"
                    ).encode("ascii") + payload
                    conn.sendall(wire)

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()

        bad_perm_state = root / "bp"
        (bad_perm_state / "run").mkdir(parents=True)
        os.chmod(bad_perm_state, 0o700)
        os.chmod(bad_perm_state / "run", 0o700)
        bp_sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        bp_sock.bind(str(bad_perm_state / "run/mail-steward-native.sock"))
        os.chmod(bad_perm_state / "run/mail-steward-native.sock", 0o644)

        reg_file_state = root / "rf"
        (reg_file_state / "run").mkdir(parents=True)
        os.chmod(reg_file_state, 0o700)
        os.chmod(reg_file_state / "run", 0o700)
        rf_path = reg_file_state / "run/mail-steward-native.sock"
        rf_path.write_text("not-a-socket", encoding="ascii")
        os.chmod(rf_path, 0o600)

        symlink_state = root / "sl"
        (symlink_state / "run").mkdir(parents=True)
        os.chmod(symlink_state, 0o700)
        os.chmod(symlink_state / "run", 0o700)
        (symlink_state / "run/mail-steward-native.sock").symlink_to(good_sock_path)

        symlink_run_state = root / "sr"
        symlink_run_state.mkdir(parents=True)
        os.chmod(symlink_run_state, 0o700)
        (symlink_run_state / "run").symlink_to(good_state / "run")

        symlink_root_state = root / "sroot"
        symlink_root_state.symlink_to(good_state)

        group_writable_run_state = root / "gw"
        (group_writable_run_state / "run").mkdir(parents=True)
        os.chmod(group_writable_run_state, 0o700)
        os.chmod(group_writable_run_state / "run", 0o770)
        gw_sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        gw_sock.bind(str(group_writable_run_state / "run/mail-steward-native.sock"))
        os.chmod(group_writable_run_state / "run/mail-steward-native.sock", 0o600)

        try:
            harness = tmp_path / "main.swift"
            harness.write_text(
                """
import Foundation

let gateway = URL(string: "http://127.0.0.1:8790")!
let remoteGateway = URL(string: "https://example.org:8790")!
let goodState = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
let badPermState = URL(fileURLWithPath: CommandLine.arguments[2], isDirectory: true)
let regFileState = URL(fileURLWithPath: CommandLine.arguments[3], isDirectory: true)
let symlinkState = URL(fileURLWithPath: CommandLine.arguments[4], isDirectory: true)
let symlinkRunState = URL(fileURLWithPath: CommandLine.arguments[5], isDirectory: true)
let symlinkRootState = URL(fileURLWithPath: CommandLine.arguments[6], isDirectory: true)
let groupWritableRunState = URL(fileURLWithPath: CommandLine.arguments[7], isDirectory: true)

// Origin, loopback, and route allowlist checks
precondition(MailAuthBridge.handlerName == "jaegerMailSteward")
precondition(MailAuthBridge.isLoopback(gateway))
precondition(!MailAuthBridge.isLoopback(remoteGateway))
precondition(MailAuthBridge.matchesGatewayOrigin(protocol: "http", host: "127.0.0.1", port: 8790, gateway: gateway))
precondition(!MailAuthBridge.matchesGatewayOrigin(protocol: "http", host: "127.0.0.1", port: 8791, gateway: gateway))
precondition(!MailAuthBridge.matchesGatewayOrigin(protocol: "http", host: "evil.example", port: 8790, gateway: gateway))

precondition(MailAuthBridge.isAllowedRoute(method: "GET", path: "/v1/addons/mail-steward/status"))
precondition(MailAuthBridge.isAllowedRoute(method: "GET", path: "/v1/addons/mail-steward/ledger?limit=25"))
precondition(MailAuthBridge.isAllowedRoute(method: "PUT", path: "/v1/addons/mail-steward/settings"))
precondition(!MailAuthBridge.isAllowedRoute(method: "GET", path: "/v1/sessions"))
precondition(!MailAuthBridge.isAllowedRoute(method: "POST", path: "/v1/addons/mail-steward/auth/session"))
precondition(!MailAuthBridge.isAllowedRoute(method: "GET", path: "/v1/addons/mail-steward/../sessions"))
precondition(!MailAuthBridge.isAllowedRoute(method: "GET", path: "/v1/addons/mail-steward/ledger?limit=abc"))

// File descriptor O_NOFOLLOW + fstat + fstatat checks
precondition(MailAuthBridge.verifiedSocketPath(in: goodState) != nil)
precondition(MailAuthBridge.verifiedSocketPath(in: badPermState) == nil)
precondition(MailAuthBridge.verifiedSocketPath(in: regFileState) == nil)
precondition(MailAuthBridge.verifiedSocketPath(in: symlinkState) == nil)
precondition(MailAuthBridge.verifiedSocketPath(in: symlinkRunState) == nil)
precondition(MailAuthBridge.verifiedSocketPath(in: symlinkRootState) == nil)
precondition(MailAuthBridge.verifiedSocketPath(in: groupWritableRunState) == nil)

// Fail-closed error checks
do {
    _ = try MailAuthBridge.sendProxyRequest(
        gateway: remoteGateway, stateDirectory: goodState, method: "GET", path: "/v1/addons/mail-steward/status"
    )
    fatalError("remote gateway must fail closed")
} catch let err as MailAuthBridge.BridgeError {
    precondition(err == .nonLoopbackGateway)
}

do {
    _ = try MailAuthBridge.sendProxyRequest(
        gateway: gateway, stateDirectory: nil, method: "GET", path: "/v1/addons/mail-steward/status"
    )
    fatalError("uninstalled gateway must fail closed")
} catch let err as MailAuthBridge.BridgeError {
    precondition(err == .uninstalledLocalGateway)
}

do {
    _ = try MailAuthBridge.sendProxyRequest(
        gateway: gateway, stateDirectory: goodState, method: "GET", path: "/v1/sessions"
    )
    fatalError("disallowed route must fail closed")
} catch let err as MailAuthBridge.BridgeError {
    precondition(err == .disallowedRoute)
}

do {
    _ = try MailAuthBridge.sendProxyRequest(
        gateway: gateway, stateDirectory: badPermState, method: "GET", path: "/v1/addons/mail-steward/status"
    )
    fatalError("0644 socket must fail closed")
} catch let err as MailAuthBridge.BridgeError {
    precondition(err == .socketUnavailable)
}

// End-to-end AF_UNIX GET and PUT JSON proxy (no bearer tokens)
let r1 = try MailAuthBridge.sendProxyRequest(
    gateway: gateway, stateDirectory: goodState, method: "GET", path: "/v1/addons/mail-steward/status"
)
precondition(r1.status == 200)
precondition((r1.data["ok"] as? Bool) == true)

let putBody = try JSONSerialization.data(withJSONObject: ["cadence_seconds": 480], options: [])
let r2 = try MailAuthBridge.sendProxyRequest(
    gateway: gateway,
    stateDirectory: goodState,
    method: "PUT",
    path: "/v1/addons/mail-steward/settings",
    bodyData: putBody
)
precondition(r2.status == 200)
precondition(((r2.data["settings"] as? [String: Any])?["cadence_seconds"] as? Int) == 480)
print("mail-auth-bridge ok")
"""
            )
            executable = tmp_path / "mail_auth_bridge_test"
            subprocess.run(
                [
                    "xcrun",
                    "swiftc",
                    "-module-cache-path",
                    str(tmp_path / "swift-cache"),
                    str(MACOS / "MailAuthBridge.swift"),
                    str(harness),
                    "-o",
                    str(executable),
                ],
                check=True,
                timeout=120,
            )
            result = subprocess.run(
                [
                    str(executable),
                    str(good_state),
                    str(bad_perm_state),
                    str(reg_file_state),
                    str(symlink_state),
                    str(symlink_run_state),
                    str(symlink_root_state),
                    str(group_writable_run_state),
                ],
                check=True,
                timeout=15,
                capture_output=True,
                text=True,
            )
            assert result.stdout.strip() == "mail-auth-bridge ok"
            assert seen_requests == [
                ("GET", "/v1/addons/mail-steward/status", None),
                ("PUT", "/v1/addons/mail-steward/settings", {"cadence_seconds": 480}),
            ]
        finally:
            stop_evt.set()
            srv_sock.close()
            bp_sock.close()
            gw_sock.close()
            thread.join(timeout=2.0)


@pytest.mark.skipif(sys.platform != "darwin", reason="Mac launchd lifecycle")
def test_local_services_accepts_python_module_form_and_rejects_lookalikes(tmp_path):
    """Both managed command forms resolve; lookalikes and bad state dirs fail closed.

    Pure: compiles LocalServices.swift and calls the static resolver only. It
    never constructs launchctl calls, reads the real LaunchAgents, or touches
    the live state directory.
    """
    outside = tmp_path / "outside"
    outside.mkdir()
    symlink_home = tmp_path / "symlink_home"
    symlink_home.mkdir()
    (symlink_home / ".jaeger").symlink_to(outside)

    harness = tmp_path / "main.swift"
    harness.write_text(
        r"""
import Foundation
let home = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
let symlinkHome = URL(fileURLWithPath: CommandLine.arguments[2], isDirectory: true)
let canonicalHome = home.resolvingSymlinksInPath().standardizedFileURL
let stdRoot = canonicalHome.appendingPathComponent(".jaeger", isDirectory: true).standardizedFileURL
let coreRoot = stdRoot.appendingPathComponent("core", isDirectory: true).standardizedFileURL
let venvPython = "/Users/example/.jaeger/venv/bin/python"

func resolved(_ command: [String], env: [String: String] = [:], home h: URL = home) -> String? {
    LocalServices.resolveStateDirectory(env: env, command: command, home: h)?.path
}

// Existing jaeger-binary forms still resolve exactly as before.
precondition(resolved(["/installed/jaeger", "start"]) == stdRoot.path)
precondition(resolved(["/installed/jaeger", "core"]) == coreRoot.path)
precondition(LocalServices.portableCoreCommand(["/installed/jaeger", "core"]) == true)
precondition(LocalServices.portableCoreCommand(["/installed/jaeger", "start"]) == false)

// Installed plist form: python -B -m jaeger_ai start, and the same without -B.
let installed = [venvPython, "-B", "-m", "jaeger_ai", "start"]
precondition(resolved(installed) == stdRoot.path)
precondition(resolved(installed, env: ["JAEGER_STATE_DIR": stdRoot.path]) == stdRoot.path)
precondition(resolved(installed, env: ["JAEGER_STATE_DIR": "~/.jaeger"]) == stdRoot.path)
precondition(resolved([venvPython, "-m", "jaeger_ai", "start"]) == stdRoot.path)
precondition(resolved(["python", "-B", "-m", "jaeger_ai", "start"]) == stdRoot.path)
precondition(resolved(["/usr/bin/python3", "-B", "-m", "jaeger_ai", "start"]) == stdRoot.path)
precondition(resolved(["/opt/py/bin/python3.12", "-m", "jaeger_ai", "start"]) == stdRoot.path)
precondition(LocalServices.portableCoreCommand(installed) == false)

// Lookalikes are rejected.
let rejected: [[String]] = [
    [venvPython, "-B", "-m", "jaeger_ai", "stop"],          // wrong subcommand
    [venvPython, "-B", "-m", "jaeger_ai", "core"],          // core is only the jaeger-binary form
    [venvPython, "-B", "-m", "jaeger_ai"],                  // missing subcommand
    [venvPython, "-B", "-m", "jaeger_ai", "start", "--x"],  // extra args
    [venvPython, "-B", "-B", "-m", "jaeger_ai", "start"],   // repeated flag
    [venvPython, "-u", "-m", "jaeger_ai", "start"],         // other interpreter flag
    [venvPython, "-m", "-B", "jaeger_ai", "start"],         // -B after -m
    [venvPython, "-B", "-m", "jaeger_gateway", "start"],    // wrong module
    [venvPython, "-B", "-m", "jaeger", "start"],            // wrong module
    [venvPython, "-B", "jaeger_ai", "start"],               // missing -m
    [venvPython, "-B", "-c", "jaeger_ai", "start"],         // not -m
    ["/bin/sh", "-B", "-m", "jaeger_ai", "start"],          // not python
    ["/usr/bin/pythonw", "-m", "jaeger_ai", "start"],       // not python
    ["python3.", "-m", "jaeger_ai", "start"],               // malformed version
    ["jaeger", "start"],                                   // bare binary, no path
    ["/installed/jaeger", "stop"],                          // wrong subcommand
    ["/installed/jaeger", "start", "--x"],                  // extra args
    ["/installed/jaeger"],
    [],
]
for command in rejected {
    precondition(LocalServices.portableCoreCommand(command) == nil, "accepted \(command)")
    precondition(resolved(command) == nil, "resolved \(command)")
}

// State-directory restrictions still hold for the module form.
precondition(resolved(installed, env: ["JAEGER_STATE_DIR": "/tmp/evil"]) == nil)
precondition(resolved(installed, env: ["JAEGER_STATE_DIR": stdRoot.path + "/../outside"]) == nil)
precondition(resolved(installed, env: ["JAEGER_STATE_DIR": home.deletingLastPathComponent().appendingPathComponent("outside").path]) == nil)
precondition(
    resolved(installed, env: ["JAEGER_STATE_DIR": symlinkHome.appendingPathComponent(".jaeger").path],
             home: symlinkHome) == nil
)
precondition(resolved(["/installed/jaeger", "start"], env: ["JAEGER_STATE_DIR": "/tmp/evil"]) == nil)
print("module-form-match ok")
"""
    )
    executable = tmp_path / "module_form_match"
    subprocess.run(
        [
            "xcrun",
            "swiftc",
            "-module-cache-path",
            str(tmp_path / "swift-cache"),
            str(MACOS / "LocalServices.swift"),
            str(harness),
            "-o",
            str(executable),
        ],
        check=True,
        timeout=90,
    )
    result = subprocess.run(
        [str(executable), str(tmp_path / "normal_home"), str(symlink_home)],
        check=True,
        timeout=10,
        capture_output=True,
        text=True,
    )
    assert result.stdout.strip() == "module-form-match ok"


@pytest.mark.skipif(sys.platform != "darwin", reason="Mac launchd lifecycle")
def test_module_form_plist_initializes_and_starts_and_stops_with_fake_launchctl(tmp_path):
    """A plist using python -B -m jaeger_ai start yields LocalServices, and the
    launch/quit paths bootstrap+kickstart and bootout through an injected fake
    launchctl. No real launchctl call is made."""
    agents = tmp_path / "Library/LaunchAgents"
    agents.mkdir(parents=True)
    (tmp_path / ".jaeger").mkdir()
    label = "com.jenkinsrobotics.jaeger-gateway"
    (agents / f"{label}.plist").write_bytes(
        plistlib.dumps(
            {
                "Label": label,
                "ProgramArguments": [
                    "/Users/example/.jaeger/venv/bin/python",
                    "-B",
                    "-m",
                    "jaeger_ai",
                    "start",
                ],
                "EnvironmentVariables": {
                    "JAEGER_GATEWAY_PORT": "43121",
                    "JAEGER_STATE_DIR": str(tmp_path / ".jaeger"),
                },
            }
        )
    )
    lookalike = tmp_path / "lookalike"
    look_agents = lookalike / "Library/LaunchAgents"
    look_agents.mkdir(parents=True)
    (look_agents / f"{label}.plist").write_bytes(
        plistlib.dumps(
            {
                "Label": label,
                "ProgramArguments": [
                    "/Users/example/.jaeger/venv/bin/python",
                    "-B",
                    "-m",
                    "jaeger_ai",
                    "stop",
                ],
                "EnvironmentVariables": {"JAEGER_GATEWAY_PORT": "43121"},
            }
        )
    )
    harness = tmp_path / "main.swift"
    harness.write_text(
        r"""
import Foundation
let home = URL(fileURLWithPath: CommandLine.arguments[1])
let lookalike = URL(fileURLWithPath: CommandLine.arguments[2])
let owner = LocalServices(gateway: URL(string: "http://127.0.0.1:43121")!, home: home)!
precondition(LocalServices(gateway: URL(string: "http://127.0.0.1:43121")!, home: lookalike) == nil)
precondition(LocalServices(gateway: URL(string: "http://example.org:43121")!, home: home) == nil)
let defaults = UserDefaults(suiteName: UUID().uuidString)!
var calls: [[String]] = []
var loaded = false
func mock(_ args: [String]) -> Bool {
    calls.append(args)
    switch args[0] {
    case "print": return loaded
    case "bootstrap": loaded = true; return true
    case "kickstart": return loaded
    case "bootout": loaded = false; return true
    default: fatalError()
    }
}
owner.start(defaults: defaults, run: mock)
precondition(calls.map { $0[0] } == ["print", "bootstrap", "kickstart"], "\(calls)")
precondition(loaded)
calls.removeAll()
precondition(owner.stop(defaults: defaults, run: mock).isEmpty)
precondition(calls.map { $0[0] } == ["print", "bootout"], "\(calls)")
precondition(!loaded)
print("module-form-lifecycle ok")
"""
    )
    executable = tmp_path / "module_form_lifecycle"
    subprocess.run(
        [
            "xcrun",
            "swiftc",
            "-module-cache-path",
            str(tmp_path / "swift-cache"),
            str(MACOS / "LocalServices.swift"),
            str(harness),
            "-o",
            str(executable),
        ],
        check=True,
        timeout=90,
    )
    result = subprocess.run(
        [str(executable), str(tmp_path), str(lookalike)],
        check=True,
        timeout=10,
        capture_output=True,
        text=True,
    )
    assert result.stdout.strip() == "module-form-lifecycle ok"


def test_status_menu_labels_match_nexus_and_keep_native_controls():
    main = (MACOS / "main.swift").read_text()
    views = (MACOS / "SceneViews.swift").read_text()
    work = (MACOS / "WorkMenu.swift").read_text()
    # Old workbench panel names are gone; the items keep their actions.
    assert "Awake Settings and Journal" not in main
    assert "Activity Dashboard" not in views
    assert '("Settings…", #selector(awakeSettings), "")' in main
    assert 'dashboard.title = "Work…"' in views
    # Native controls that Nexus does not provide stay in place.
    for label in ('"New Chat"', '"Assignments"', '"Review Requests"', '"Stop Run"'):
        assert label in work
    for label in ('"Miniature Scene"', '"Floating Companion"'):
        assert label in views
    for label in ('"Open JaegerAI"', '"Connect to Self-Hosted Gateway…"', '"Open in Browser"', '"Quit Desktop Interface"'):
        assert label in main


def test_native_to_webui_bridge_contract_is_unchanged():
    main = (MACOS / "main.swift").read_text()
    picker = (MACOS / "ProjectPicker.swift").read_text()
    assert 'companion.views.onDashboard = { [weak self] in self?.showPanel("jaeger:activity") }' in main
    assert 'showPanel("jaeger:awake")' in main
    assert 'showPanel("jaeger:menu", action: sessionID == nil ? "new" : "open", sessionID: sessionID ?? "")' in main
    assert (
        "return !window.dispatchEvent(new CustomEvent(eventName, { cancelable: true, detail: { action, sessionId } }))"
        in main
    )
    assert "for _ in 0..<24 {" in main
    assert "try? await Task.sleep(nanoseconds: 250_000_000)" in main
    assert "window.dispatchEvent(new Event(\'jaeger:scene-budget\'))" in main
    assert "root.dataset.jaegerSceneBudget = mode" in main
    assert 'addScriptMessageHandler(self, contentWorld: .page, name: "jaegerProject")' in picker
    assert "ProjectPicker(gateway: gateway, stateDirectory: services?.stateDirectory).install(in: view)" in main
    assert "MailAuthBridge(gateway: gateway, stateDirectory: services?.stateDirectory).install(in: view)" in main


PROBE = Path(__file__).resolve().parent / "macos" / "InstalledMenuProbe.swift"


def test_installed_menu_probe_targets_current_nexus_pages():
    probe = PROBE.read_text()
    for retired in ("dialog.ja-awake", "ja-awake", "Ready to wake Jaeger", "Wake Up Jaeger", "Close Awake"):
        assert retired not in probe
    assert 'data-slot=\\"settings-home-heading\\"' in probe
    assert "jg-work-shell h1.jg-page-header-title" in probe
    assert "textarea.nx-chat-input" in probe
    assert 'perform(menu, "Settings…")' in probe
    assert 'perform(views, "Work…")' in probe


def test_theme_bridge_is_registered_with_a_weak_handler():
    chrome = CHROME.read_text()
    main = (MACOS / "main.swift").read_text()
    assert 'name: "jaegerTheme"' in chrome
    assert "WeakThemeHandler" in chrome
    assert "weak var target" in chrome
    assert "ThemeBridge(gateway: gateway)" in chrome or "let bridge = ThemeBridge(gateway: gateway)" in main
    assert "bridge.install(in: view, window: window)" in main
    assert "themeBridge?.gateway = next" in main
    assert "message.frameInfo.isMainFrame" in chrome


@pytest.mark.skipif(sys.platform != "darwin", reason="AppKit theme bridge")
def test_installed_menu_probe_compiles_with_the_mac_app(tmp_path):
    sources = tmp_path / "sources"
    sources.mkdir()
    for source in sorted(MACOS.glob("*.swift")):
        (sources / source.name).write_text(source.read_text())
    main = sources / "main.swift"
    main.write_text(main.read_text() + "\n" + PROBE.read_text())
    subprocess.run(
        ["xcrun", "swiftc", "-module-cache-path", str(tmp_path / "swift-cache"),
         "-typecheck", *map(str, sorted(sources.glob("*.swift")))],
        check=True, timeout=180,
    )


@pytest.mark.skipif(sys.platform != "darwin", reason="AppKit theme bridge")
def test_jaeger_theme_switches_dark_light_system_and_rejects_bad_payloads(tmp_path):
    harness = tmp_path / "main.swift"
    harness.write_text(r"""
import AppKit
import WebKit

func hex(_ color: NSColor?, in appearance: NSAppearance) -> String {
    guard let color else { return "nil" }
    var out = ""
    appearance.performAsCurrentDrawingAppearance {
        let c = color.usingColorSpace(.sRGB)!
        out = String(format: "#%02x%02x%02x", Int((c.redComponent * 255).rounded()),
                     Int((c.greenComponent * 255).rounded()), Int((c.blueComponent * 255).rounded()))
    }
    return out
}

let app = NSApplication.shared
app.setActivationPolicy(.prohibited)
let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 800, height: 700),
                      styleMask: [.titled, .closable, .miniaturizable, .resizable],
                      backing: .buffered, defer: false)
window.isReleasedWhenClosed = false
let webView = WKWebView(frame: .zero)
ShellChrome.apply(to: window, webView: webView)
precondition(window.appearance == nil)

precondition(ShellChrome.applyTheme("dark", to: window, webView: webView))
precondition(window.appearance?.name == .darkAqua)
precondition(hex(window.backgroundColor, in: window.effectiveAppearance) == "#0b1018")
precondition(hex(webView.underPageBackgroundColor, in: window.effectiveAppearance) == "#0b1018")

precondition(ShellChrome.applyTheme("light", to: window, webView: webView))
precondition(window.appearance?.name == .aqua)
precondition(hex(window.backgroundColor, in: window.effectiveAppearance) == "#eef1f6")
precondition(hex(webView.underPageBackgroundColor, in: window.effectiveAppearance) == "#eef1f6")

precondition(ShellChrome.applyTheme("system", to: window, webView: webView))
precondition(window.appearance == nil)
app.appearance = NSAppearance(named: .darkAqua)
RunLoop.main.run(until: Date().addingTimeInterval(0.05))
precondition(hex(window.backgroundColor, in: window.effectiveAppearance) == "#0b1018")
precondition(hex(webView.underPageBackgroundColor, in: window.effectiveAppearance) == "#0b1018")
app.appearance = NSAppearance(named: .aqua)
RunLoop.main.run(until: Date().addingTimeInterval(0.05))
precondition(hex(window.backgroundColor, in: window.effectiveAppearance) == "#eef1f6")
precondition(hex(webView.underPageBackgroundColor, in: window.effectiveAppearance) == "#eef1f6")

precondition(ShellChrome.applyTheme("dark", to: window, webView: webView))
precondition(!ShellChrome.applyTheme("sepia", to: window, webView: webView))
precondition(window.appearance?.name == .darkAqua)
precondition(hex(window.backgroundColor, in: window.effectiveAppearance) == "#0b1018")
precondition(ShellChrome.parseTheme(["theme": "light"]) == .light)
precondition(ShellChrome.parseTheme(["theme": "dark"]) == .dark)
precondition(ShellChrome.parseTheme(["theme": "system"]) == .system)
precondition(ShellChrome.parseTheme(["theme": "sepia"]) == nil)
precondition(ShellChrome.parseTheme(["theme": "dark", "extra": "1"]) == nil)
precondition(ShellChrome.parseTheme("dark") == nil)
precondition(ShellChrome.parseTheme(["theme": 1]) == nil)

let gateway = URL(string: "http://127.0.0.1:33418/")!
precondition(ShellChrome.acceptsThemeMessage(isMainFrame: true, originProtocol: "http", originHost: "127.0.0.1", originPort: 33418, gateway: gateway))
precondition(!ShellChrome.acceptsThemeMessage(isMainFrame: false, originProtocol: "http", originHost: "127.0.0.1", originPort: 33418, gateway: gateway))
precondition(!ShellChrome.acceptsThemeMessage(isMainFrame: true, originProtocol: "http", originHost: "example.com", originPort: 33418, gateway: gateway))
precondition(!ShellChrome.acceptsThemeMessage(isMainFrame: true, originProtocol: "https", originHost: "127.0.0.1", originPort: 33418, gateway: gateway))
precondition(!ShellChrome.acceptsThemeMessage(isMainFrame: true, originProtocol: "http", originHost: "127.0.0.1", originPort: 8790, gateway: gateway))
print("theme bridge ok")
""")
    executable = tmp_path / "theme"
    subprocess.run(
        ["xcrun", "swiftc", "-module-cache-path", str(tmp_path / "swift-cache"),
         str(CHROME), str(harness), "-framework", "WebKit", "-o", str(executable)],
        check=True, timeout=120,
    )
    result = subprocess.run([str(executable)], check=True, timeout=20, capture_output=True, text=True)
    assert result.stdout.strip() == "theme bridge ok"


def test_installed_menu_driver_wakes_loopback_gateway_after_setup_confirmed():
    driver = (Path(__file__).resolve().parents[1] / "scripts" / "check_installed_menu.py").read_text()
    probe = PROBE.read_text()
    confirmed = driver.index('(scratch / "setup-confirmed").touch(exist_ok=False)')
    wake = driver.index('"/v1/awake"', confirmed)
    closed = driver.index('scratch / "window-closed"', confirmed)
    assert confirmed < wake < closed
    wake_block = driver[confirmed:closed]
    assert '"action": "wake"' in wake_block
    assert '"operation_id": str(uuid.uuid4())' in wake_block
    assert '"revision": confirmed["revision"]' in wake_block
    assert "smoke.HOST" in driver
    setup_wait = probe.index('FileManager.default.fileExists(atPath: "setup-confirmed")')
    sleep_wait = probe.index('menu.item(withTitle: "Sleep")?.action != nil', setup_wait)
    assert setup_wait < sleep_wait
    assert 'waitFor("Sleep", seconds: 30)' in probe
