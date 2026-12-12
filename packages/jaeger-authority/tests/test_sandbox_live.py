"""SandboxPort contract tests + LIVE macOS sandbox-exec runtime verification."""

from __future__ import annotations

import socketserver
import subprocess
import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from threading import Thread

import pytest
from jaeger_authority import (
    ContainerSandbox,
    LinuxBwrapSandbox,
    MacOsSeatbeltSandbox,
    UnconfinedSandbox,
)
from jaeger_contracts import SandboxPort, SandboxProfile


def test_all_sandbox_backends_satisfy_sandbox_port(tmp_path: Path) -> None:
    backends = {
        "seatbelt": MacOsSeatbeltSandbox(),
        "bwrap": LinuxBwrapSandbox(),
        "docker": ContainerSandbox(cli="docker"),
        "unconfined": UnconfinedSandbox(),
    }
    profile = SandboxProfile(workspace=tmp_path, allow_network=False)
    for impl_id, sb in backends.items():
        assert isinstance(sb, SandboxPort)
        spec = sb.prepare(["echo", "ok"], profile)
        assert spec.argv
        if impl_id != "unconfined":
            assert spec.read_only_default is True
            assert spec.protects_workspace_boundary is True
            assert spec.protects_git_metadata is True
            assert spec.protects_secret_stores is True


def test_workspace_loopback_only_allows_one_platform_ssl_config(tmp_path: Path) -> None:
    config = "/private/etc/ssl/openssl.cnf"
    profile = SandboxProfile(workspace=tmp_path, allow_network=False)
    command = ["/usr/bin/curl", "http://127.0.0.1/"]
    local = MacOsSeatbeltSandbox(workspace_only=True).prepare(command, profile)
    offline = MacOsSeatbeltSandbox(workspace_only=True, allow_loopback=False).prepare(command, profile)
    linux = LinuxBwrapSandbox(workspace_only=True).prepare(command, profile)
    assert [rule for rule in local.profile_text.splitlines() if "/etc/ssl" in rule] == [
        f'(allow file-read-data (literal "{config}"))'
    ]
    assert '(allow network-outbound (remote ip "localhost:*"))' in local.profile_text
    assert "(allow network*)" not in local.profile_text
    assert config not in offline.profile_text and "(allow network" not in offline.profile_text
    for denied in (Path(config), Path(config).parent):
        excluded = SandboxProfile(workspace=tmp_path, denied_read_paths=(denied,))
        restricted = MacOsSeatbeltSandbox(workspace_only=True).prepare(command, excluded)
        assert f'(allow file-read-data (literal "{config}"))' not in restricted.profile_text
    assert config not in linux.argv and "--unshare-net" in linux.argv
    assert local.argv[-len(command):] == tuple(command)


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS system curl and Seatbelt")
def test_workspace_system_curl_reads_only_loopback_fixture(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    sandbox = MacOsSeatbeltSandbox(workspace_only=True)
    config = Path("/private/etc/ssl/openssl.cnf")

    def invoke(*command: str, denied: tuple[Path, ...] = ()) -> subprocess.CompletedProcess:
        profile = SandboxProfile(
            workspace=workspace, allow_network=False, allow_tmp_writes=False, denied_read_paths=denied
        )
        return subprocess.run(
            sandbox.prepare(command, profile).argv,
            cwd=workspace,
            env={"HOME": str(workspace), "PATH": "/bin:/usr/bin"},
            capture_output=True, check=False, timeout=8,
        )

    probe = invoke("/usr/bin/true")
    if probe.returncode and b"sandbox_apply" in probe.stderr:
        pytest.skip("Host harness cannot nest a Seatbelt profile")
    assert probe.returncode == 0, probe.stderr
    requests = []

    class Handler(BaseHTTPRequestHandler):
        timeout = 4

        def do_GET(self) -> None:
            requests.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"loopback fixture\n")

        def log_message(self, *args: object) -> None:
            pass

    with socketserver.TCPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        worker.start()
        try:
            url = f"http://127.0.0.1:{server.server_address[1]}/fixture"
            result = invoke("/usr/bin/curl", "-q", "--noproxy", "*", "-fsS", "--max-time", "4", url)
            assert result.returncode == 0, result.stderr
            assert result.stdout == b"loopback fixture\n"
            assert requests == ["/fixture"]
        finally:
            server.shutdown()
            worker.join(timeout=2)
    assert invoke("/bin/cat", str(config), denied=(config,)).returncode != 0
    assert invoke("/bin/cat", str(config), denied=(config.parent,)).returncode != 0
    assert invoke("/bin/cat", str(config.with_name("cert.pem"))).returncode != 0


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS Seatbelt live test")
def test_macos_seatbelt_live_execution_and_confinement(tmp_path: Path) -> None:
    """Runs REAL commands under /usr/bin/sandbox-exec if not already nested in Seatbelt."""
    ws = tmp_path / "workspace"
    (ws / ".git" / "hooks").mkdir(parents=True)
    hook = ws / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\nexit 0\n")

    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    outside_secret = outside_dir / "secret.txt"
    outside_secret.write_text("TOP_SECRET_VALUE")

    # Note: tmp_path is under /tmp or /var/folders; disable allow_tmp_writes so
    # ONLY `ws` is writable and `outside_dir` is strictly read-only!
    profile = SandboxProfile(
        workspace=ws,
        denied_read_paths=(outside_secret,),
        allow_network=False,
        allow_tmp_writes=False,
    )
    sb = MacOsSeatbeltSandbox()

    # Probe if nested sandbox-exec is permitted in this test harness
    probe = subprocess.run(
        sb.prepare(["/usr/bin/true"], profile).argv,
        check=False,
        capture_output=True,
        text=True,
        timeout=10,
    )
    if probe.returncode != 0 and "sandbox_apply" in (probe.stderr or "").lower():
        pytest.skip(f"Host harness already inside nested Seatbelt: {probe.stderr.strip()}")

    assert probe.returncode == 0, f"Seatbelt base policy failed to run /usr/bin/true: {probe.stderr}"

    # 1. Real Python execution + writing inside workspace MUST SUCCEED
    # 2. Writing outside workspace MUST FAIL with PermissionError
    # 3. Writing to .git/hooks/pre-commit MUST FAIL with PermissionError
    # 4. Reading denied secret path MUST FAIL with PermissionError
    script = f"""
import pathlib
ws_file = pathlib.Path({str(ws / 'hello.txt')!r})
ws_file.write_text('INSIDE_OK')
print('WS_WRITE:' + ws_file.read_text())

try:
    pathlib.Path({str(outside_dir / 'escaped.txt')!r}).write_text('BAD')
    print('OUTSIDE_WRITE:ESCAPED')
except PermissionError:
    print('OUTSIDE_WRITE:BLOCKED')

try:
    pathlib.Path({str(hook)!r}).write_text('PWN')
    print('GIT_HOOK:ESCAPED')
except PermissionError:
    print('GIT_HOOK:BLOCKED')

try:
    pathlib.Path({str(outside_secret)!r}).read_text()
    print('SECRET_READ:ESCAPED')
except PermissionError:
    print('SECRET_READ:BLOCKED')

import socket, urllib.request
srv = socket.socket()
srv.bind(('127.0.0.1', 0))
srv.listen(1)
p = srv.getsockname()[1]
cli = socket.create_connection(('127.0.0.1', p), timeout=2)
cli.close()
srv.close()
print('LOOPBACK_SOCKET:OK')
try:
    urllib.request.urlopen('https://example.com', timeout=2)
    print('EXTERNAL_NET:ESCAPED')
except Exception:
    print('EXTERNAL_NET:BLOCKED')
"""
    spec = sb.prepare([sys.executable, "-B", "-c", script], profile)
    res = subprocess.run(spec.argv, capture_output=True, text=True, timeout=15, check=False)
    assert res.returncode == 0, f"Python failed inside Seatbelt: {res.stderr}"
    assert res.stdout.splitlines() == [
        "WS_WRITE:INSIDE_OK",
        "OUTSIDE_WRITE:BLOCKED",
        "GIT_HOOK:BLOCKED",
        "SECRET_READ:BLOCKED",
        "LOOPBACK_SOCKET:OK",
        "EXTERNAL_NET:BLOCKED",
    ]
    assert (ws / "hello.txt").read_text() == "INSIDE_OK"
    assert not (outside_dir / "escaped.txt").exists()
    assert hook.read_text() == "#!/bin/sh\nexit 0\n"
