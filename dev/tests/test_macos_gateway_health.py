"""Tests for macOS GatewayHealthMonitor self-recovery, backoff, circuit breaker, and LocalServices rules."""

from __future__ import annotations

import json
import plistlib
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LOCAL_SERVICES_SWIFT = ROOT / "apps" / "macos" / "LocalServices.swift"
HEALTH_MONITOR_SWIFT = ROOT / "apps" / "macos" / "GatewayHealthMonitor.swift"


class _HealthState:
    def __init__(self) -> None:
        self.status_code = 200
        self.requests = 0


def _start_fake_health_server(state: _HealthState) -> tuple[HTTPServer, int]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/health":
                state.requests += 1
                self.send_response(state.status_code)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                body = json.dumps({"ok": state.status_code == 200}).encode()
                self.wfile.write(body)
            else:
                self.send_response(404)
                self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port


def _write_fake_gateway_plist(home: Path, port: int) -> Path:
    agents = home / "Library" / "LaunchAgents"
    agents.mkdir(parents=True, exist_ok=True)
    plist_path = agents / "com.jenkinsrobotics.jaeger-gateway.plist"
    payload = {
        "Label": "com.jenkinsrobotics.jaeger-gateway",
        "ProgramArguments": ["/Users/example/.jaeger/venv/bin/python", "-B", "-m", "jaeger_ai", "start"],
        "EnvironmentVariables": {
            "JAEGER_GATEWAY_PORT": str(port),
        },
        "KeepAlive": False,
        "RunAtLoad": False,
    }
    plist_path.write_bytes(plistlib.dumps(payload))
    return plist_path


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS Swift compiler required")
def test_gateway_health_monitor_self_recovery_and_circuit_breaker(tmp_path: Path) -> None:
    """Verify real /health probing, fake launchctl restart with backoff, circuit breaker, and manual reset."""
    state = _HealthState()
    server, port = _start_fake_health_server(state)
    try:
        fake_home = tmp_path / "home"
        _write_fake_gateway_plist(fake_home, port)
        harness = tmp_path / "HealthHarness.swift"
        binary = tmp_path / "health-harness"

        harness.write_text(
            f"""
import Foundation

@main
enum HealthHarness {{
    static func expect(_ cond: @autoclosure () -> Bool, _ msg: String) {{
        if !cond() {{
            fputs("FAIL: \\(msg)\\n", stderr)
            exit(1)
        }}
    }}

    static func main() {{
        let home = URL(fileURLWithPath: "{fake_home}", isDirectory: true)
        let gateway = URL(string: "http://127.0.0.1:{port}/")!
        guard let services = LocalServices(gateway: gateway, home: home) else {{
            fputs("FAIL: LocalServices rejected valid plist\\n", stderr)
            exit(1)
        }}

        var launchctlCalls: [[String]] = []
        let fakeRun: ([String]) -> Bool = {{ args in
            launchctlCalls.append(args)
            if args.first == "print" {{ return false }}
            return true
        }}

        var states: [GatewayHealthState] = []
        var simulatedHealthy = true
        let monitor = GatewayHealthMonitor(
            gateway: gateway,
            pollInterval: 0.1,
            baseBackoff: 2.0,
            maxBackoff: 8.0,
            maxAttempts: 2,
            failureThreshold: 2,
            checkHealth: {{ url in
                if simulatedHealthy {{
                    return GatewayHealthMonitor.defaultHealthCheck(url)
                }}
                return false
            }},
            restartGateway: {{
                services.start(defaults: UserDefaults(suiteName: "test.health.\\(UUID().uuidString)")!, run: fakeRun)
            }},
            onStateChange: {{ st in
                states.append(st)
            }}
        )

        // 1. Live HTTP 200 /health check transitions to .healthy
        let t0 = Date(timeIntervalSince1970: 1000)
        monitor.probeOnce(now: t0)
        expect(states.last == .healthy, "expected .healthy after HTTP 200 /health")
        expect(launchctlCalls.isEmpty, "healthy probe must not call launchctl")

        // 2. Backoff calculation is bounded exponential: 2s, 4s, 8s, 8s
        expect(monitor.backoffDelay(forAttempt: 1) == 2.0, "attempt 1 backoff should be 2s")
        expect(monitor.backoffDelay(forAttempt: 2) == 4.0, "attempt 2 backoff should be 4s")
        expect(monitor.backoffDelay(forAttempt: 3) == 8.0, "attempt 3 backoff should be 8s")
        expect(monitor.backoffDelay(forAttempt: 4) == 8.0, "attempt 4 backoff should cap at 8s")

        // 3. Single failure below threshold (2) does not restart
        simulatedHealthy = false
        monitor.probeOnce(now: t0.addingTimeInterval(1))
        expect(launchctlCalls.isEmpty, "single failure must not trigger restart")

        // 4. Second failure triggers attempt 1/2 via fake launchctl
        monitor.probeOnce(now: t0.addingTimeInterval(2))
        expect(states.last == .restarting(attempt: 1, maxAttempts: 2), "expected restarting 1/2")
        let callsAfter1 = launchctlCalls.count
        expect(callsAfter1 >= 2, "expected bootstrap + kickstart calls")

        // 5. Failure inside backoff window (t0+3 < t0+4) is suppressed
        monitor.probeOnce(now: t0.addingTimeInterval(3))
        expect(launchctlCalls.count == callsAfter1, "backoff window must suppress duplicate restart")

        // 6. Failure after backoff window (t0+5 >= t0+4) triggers attempt 2/2
        monitor.probeOnce(now: t0.addingTimeInterval(5))
        expect(states.last == .restarting(attempt: 2, maxAttempts: 2), "expected restarting 2/2")
        let callsAfter2 = launchctlCalls.count
        expect(callsAfter2 > callsAfter1, "expected second restart attempt")

        // 7. Failure after maxAttempts opens circuit breaker (.down) and stops restarting
        monitor.probeOnce(now: t0.addingTimeInterval(10))
        expect(states.last == .down(reason: "circuit breaker open"), "expected circuit breaker .down")
        expect(launchctlCalls.count == callsAfter2, "open circuit breaker must not restart")

        // 8. Recovery: HTTP 200 resets circuit breaker back to .healthy
        simulatedHealthy = true
        monitor.probeOnce(now: t0.addingTimeInterval(12))
        expect(states.last == .healthy, "expected .healthy after gateway recovers")

        print("HEALTH_HARNESS_OK")
    }}
}}
""",
            encoding="utf-8",
        )

        subprocess.run(
            [
                "xcrun",
                "swiftc",
                str(LOCAL_SERVICES_SWIFT),
                str(HEALTH_MONITOR_SWIFT),
                str(harness),
                "-o",
                str(binary),
            ],
            check=True,
            timeout=60.0,
        )
        proc = subprocess.run([str(binary)], capture_output=True, text=True, check=True, timeout=30.0)
        assert "HEALTH_HARNESS_OK" in proc.stdout
        assert state.requests >= 2
    finally:
        server.shutdown()
        server.server_close()

