"""Security regression tests for Mail Steward native authorization.

Guards against the two Independent QA launch blockers:
1. Same-UID impersonation: no 0600 secret file on disk, no loopback TCP token
   minting, and AF_UNIX peer verification via macOS LOCAL_PEERTOKEN +
   Security.framework Apple-anchored designated requirement + Hardened Runtime
   rejects unsigned/ad-hoc same-UID processes.
2. JS token exposure: WKWebView page JS never receives or holds raw bearer
   tokens; MailAuthBridge acts as a native-owned request proxy.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

from jaeger_gateway.auth import GatewayAuthPolicy
from jaeger_gateway.mail_steward_auth import MailStewardNativeAuth
from jaeger_gateway.runtime import ModularGatewayRuntime

REPO_ROOT = Path(__file__).resolve().parents[3]


def test_native_auth_never_writes_0600_secret_file_or_allows_missing_team_id(tmp_path: Path) -> None:
    """Same-UID impersonation regression: no 0600 secret file on disk and no unsigned enablement."""
    state_dir = tmp_path / "state"
    # Enabling without a valid 10-char Apple Developer Team ID MUST fail closed.
    with pytest.raises(ValueError, match="team_id"):
        MailStewardNativeAuth(state_dir, enabled=True)

    # Even when enabled with a valid Team ID, NO 0600 secret file may exist on disk.
    auth = MailStewardNativeAuth(state_dir, enabled=True, team_id="ABCD123456")
    try:
        assert not (state_dir / "run" / "mail-steward-native.secret").exists()
        assert not hasattr(auth, "mint_scoped_token")
        assert not hasattr(auth, "verify_native_secret")
    finally:
        auth.close()


@pytest.mark.asyncio
async def test_same_uid_process_cannot_mint_token_via_loopback_tcp(tmp_path: Path) -> None:
    """Same-UID impersonation regression: loopback TCP token minting endpoint is permanently disabled."""
    from aiohttp.test_utils import make_mocked_request

    state_dir = tmp_path / "state"
    auth_policy = GatewayAuthPolicy(
        tokens={"owner-secret": "owner:local"},
        allow_loopback_unauthenticated=True,
    )
    rt = ModularGatewayRuntime(state_dir=state_dir, workspace=tmp_path)
    rt.plugin_runtime.install("mail-manager")
    assert rt.plugin_runtime.set_enabled("mail-manager", True)["loaded"]
    rt.mail_steward_auth = MailStewardNativeAuth(state_dir, enabled=True, team_id="ABCD123456")
    app = rt.build_app(auth=auth_policy)
    try:
        req = make_mocked_request(
            "POST",
            "/v1/addons/mail-steward/auth/session",
            headers={"Authorization": "Bearer owner-secret"},
        )
        resp = await app._handle(req)
        assert resp.status in (404, 410)
        body_text = resp.text or ""
        assert '"token"' not in body_text
    finally:
        rt.close()


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS LOCAL_PEERTOKEN + Security.framework")
@pytest.mark.asyncio
async def test_macos_af_unix_proxy_rejects_same_uid_unsigned_process(tmp_path: Path) -> None:
    """Same-UID impersonation regression: real macOS AF_UNIX proxy rejects current same-UID python process."""
    import tempfile

    state_dir = tmp_path / "state"
    rt = ModularGatewayRuntime(state_dir=state_dir, workspace=tmp_path)
    rt.plugin_runtime.install("mail-manager")
    assert rt.plugin_runtime.set_enabled("mail-manager", True)["loaded"]
    with tempfile.TemporaryDirectory(prefix="ms-", dir="/tmp") as short_dir:
        sock_file = Path(short_dir) / "ms.sock"
        native_auth = MailStewardNativeAuth(
            state_dir,
            enabled=True,
            team_id="ABCD123456",
            service=rt.mail_steward,
            socket_path=sock_file,
        )
        try:
            sock_path = await native_auth.start_unix_proxy()
            assert sock_path.exists()

            # Connect as the current same-UID (non-JaegerAI.app) process over AF_UNIX
            reader, writer = await asyncio.open_unix_connection(str(sock_path))
            try:
                writer.write(
                    b"GET /v1/addons/mail-steward/status HTTP/1.1\r\n"
                    b"Host: localhost\r\n"
                    b"Connection: close\r\n\r\n"
                )
                await writer.drain()
                raw = await asyncio.wait_for(reader.read(4096), timeout=3.0)
                # Must either close immediately or return 403 Forbidden with zero settings data.
                if raw:
                    first_line = raw.splitlines()[0].decode("ascii", errors="ignore")
                    assert "403" in first_line
                    assert b'"settings"' not in raw
            finally:
                writer.close()
                await writer.wait_closed()
        finally:
            await native_auth.stop_unix_proxy()
            native_auth.close()
            rt.close()


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS LOCAL_PEERTOKEN + Security.framework")
def test_macos_peer_verifier_constants_and_socketpair_no_ctypes_crash() -> None:
    """Validate actual macOS SDK constants and run Security.framework ctypes on a real AF_UNIX socketpair."""
    import os
    import socket

    from jaeger_gateway import mail_steward_auth as msa

    # Verified against MacOSX.sdk <sys/un.h>, <Security/CSCommon.h>, <Security/SecCode.h>, <CoreFoundation/CFNumber.h>
    assert msa.SOL_LOCAL == 0
    assert msa.LOCAL_PEERTOKEN == 0x006
    assert msa.AUDIT_TOKEN_SIZE == 32
    assert msa.CS_RUNTIME == 0x00010000
    assert msa.KSEC_CODE_STATUS_VALID == 0x00000001
    assert msa.KSEC_CODE_STATUS_DEBUGGED == 0x10000000
    assert msa.KSEC_CS_SIGNING_INFORMATION == (1 << 1)
    assert msa.KSEC_CS_DYNAMIC_INFORMATION == (1 << 3)
    assert msa.KCF_NUMBER_SINT64_TYPE == 4

    s1, s2 = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        res = msa.verify_macos_peer_socket(s1, team_id="ABCD123456")
        assert res.allowed is False
        assert res.pid == os.getpid()
        assert res.euid == os.geteuid()
        assert "rejected" in res.reason or "Hardened Runtime" in res.reason or "failed" in res.reason
    finally:
        s1.close()
        s2.close()


def test_swift_bridge_and_nexus_never_expose_raw_bearer_token_to_page_js() -> None:
    """JS token exposure regression: native bridge proxies requests instead of returning bearer tokens to JS."""
    swift_src = (REPO_ROOT / "apps" / "macos" / "MailAuthBridge.swift").read_text(encoding="utf-8")
    nexus_auth_src = (REPO_ROOT / "frontend" / "nexus" / "src" / "gateway" / "mail-steward-auth.ts").read_text(
        encoding="utf-8"
    )

    # Swift bridge MUST NOT return a raw bearer token to WKWebView page JS
    assert '"token":' not in swift_src
    assert "exchangeScopedToken" not in swift_src
    assert 'handlerName = "jaegerMailSteward"' in swift_src
    assert "mail-steward-native.secret" not in swift_src

    # Nexus mail-steward-auth.ts MUST NOT request or cache bearer tokens from WKWebView
    assert "createNativeMailStewardProxy" in nexus_auth_src
    assert "jaegerMailSteward" in nexus_auth_src
    assert "jaegerMailAuth" not in nexus_auth_src
    assert "cachedToken" not in nexus_auth_src
