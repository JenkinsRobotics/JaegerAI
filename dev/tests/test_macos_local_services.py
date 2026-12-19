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


def test_main_swift_stops_local_services_on_quit_after_startup():
    main = (MACOS / "main.swift").read_text()
    quit_ = _section(
        main,
        "func applicationShouldTerminate(",
        "func applicationShouldTerminateAfterLastWindowClosed",
    )
    assert "guard let services else { return .terminateNow }" in quit_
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
    assert "(error as? URLError)?.code == .cannotConnectToHost, Date() < retryUntil" in failed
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
    assert 'MACOS_APP_VERSION = "0.0.9-dev"' in source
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
    # Locked tokens v1.0.0: color.light.bg #fcfcfc, color.dark.bg #121212.
    assert "lightCanvas = NSColor(srgbRed: 0xFC / 255, green: 0xFC / 255, blue: 0xFC / 255, alpha: 1)" in chrome
    assert "darkCanvas = NSColor(srgbRed: 0x12 / 255, green: 0x12 / 255, blue: 0x12 / 255, alpha: 1)" in chrome
    assert "window.backgroundColor = canvas" in chrome
    assert "webView.underPageBackgroundColor = canvas" in chrome


@pytest.mark.skipif(sys.platform != "darwin", reason="AppKit dynamic colours")
def test_dynamic_canvas_resolves_token_colors_in_light_and_dark(tmp_path):
    harness = tmp_path / "main.swift"  # top-level code needs main.swift
    harness.write_text(
        """
import AppKit
func hex(_ color: NSColor, in name: NSAppearance.Name) -> String {
    var out = ""
    NSAppearance(named: name)!.performAsCurrentDrawingAppearance {
        let c = color.usingColorSpace(.sRGB)!
        out = String(format: "#%02x%02x%02x", Int((c.redComponent * 255).rounded()),
                     Int((c.greenComponent * 255).rounded()), Int((c.blueComponent * 255).rounded()))
    }
    return out
}
precondition(hex(ShellChrome.canvas, in: .aqua) == "#fcfcfc")
precondition(hex(ShellChrome.canvas, in: .darkAqua) == "#121212")
precondition(ShellChrome.minimumContentSize == NSSize(width: 480, height: 600))
print("chrome ok")
"""
    )
    executable = tmp_path / "chrome"
    subprocess.run(
        ["xcrun", "swiftc", "-module-cache-path", str(tmp_path / "swift-cache"),
         str(CHROME), str(harness), "-o", str(executable)],
        check=True, timeout=120,
    )
    result = subprocess.run([str(executable)], check=True, timeout=10, capture_output=True, text=True)
    assert result.stdout.strip() == "chrome ok"
