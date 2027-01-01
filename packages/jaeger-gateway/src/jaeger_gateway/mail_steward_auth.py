"""Process-bound macOS AF_UNIX native authorization proxy for Mail Steward.

Security architecture:
- Replaces the legacy `0600` secret file + TCP loopback token-minting flow,
  which was vulnerable to same-UID secret reading and page-JS bearer exposure.
- No secret file is written on disk and no raw bearer token is ever minted or
  returned to WKWebView JavaScript.
- Instead, when enabled with a valid 10-character Apple Developer Team ID,
  `MailStewardNativeAuth` serves an allowlisted Mail Steward JSON proxy over an
  `AF_UNIX` domain socket (`<state_dir>/run/mail-steward-native.sock`, `0600`).
- Every connecting peer is verified via macOS kernel `LOCAL_PEERTOKEN`
  (`audit_token_t`) + `Security.framework`:
  1. Effective UID in `audit_token_t` MUST equal `os.geteuid()`.
  2. `SecCodeCopyGuestWithAttributes(kSecGuestAttributeAudit)` +
     `SecCodeCheckValidity` MUST satisfy the Apple-anchored designated
     requirement:
       `identifier "com.jenkinsrobotics.jaeger.app" and anchor apple generic
        and certificate leaf[subject.OU] = "<TEAM_ID>"`
  3. `SecCodeCopySigningInformation` MUST confirm Hardened Runtime
     (`CS_RUNTIME`, `0x10000`) and reject debug/injection entitlements
     (`com.apple.security.get-task-allow`,
      `com.apple.security.cs.allow-dyld-environment-variables`).
- Disabled by default (`enabled=False`) in this checkout because
  `jaeger_ai/macos_app.py` currently builds `JaegerAI.app` with ad-hoc signing
  (`codesign --force --deep --sign -`), which has no Apple Developer Team ID
  or Hardened Runtime.
"""

from __future__ import annotations

import asyncio
import ctypes
from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import re
import socket
import stat
import struct
import sys
from typing import Any, Callable
from urllib.parse import parse_qs, urlsplit

logger = logging.getLogger(__name__)

MAIL_STEWARD_NATIVE_ACTOR = "owner:native:mail-steward"
MAIL_STEWARD_SCOPE = "mail-steward"
MAIL_STEWARD_APP_BUNDLE_ID = "com.jenkinsrobotics.jaeger.app"
NATIVE_MAIL_SOCKET_RELPATH = Path("run") / "mail-steward-native.sock"
MAX_NATIVE_PROXY_HEADER_BYTES = 8_192
MAX_NATIVE_PROXY_BODY_BYTES = 65_536

# macOS <sys/un.h>, <Security/CSCommon.h>, <Security/SecCode.h>, and <CoreFoundation/CFNumber.h>
SOL_LOCAL = 0
LOCAL_PEERTOKEN = 0x006
AUDIT_TOKEN_SIZE = 32
CS_RUNTIME = 0x00010000  # kSecCodeSignatureRuntime
KSEC_CODE_STATUS_VALID = 0x00000001  # kSecCodeStatusValid
KSEC_CODE_STATUS_DEBUGGED = 0x10000000  # kSecCodeStatusDebugged
KSEC_CS_DEFAULT_FLAGS = 0
KSEC_CS_SIGNING_INFORMATION = 1 << 1  # kSecCSSigningInformation
KSEC_CS_DYNAMIC_INFORMATION = 1 << 3  # kSecCSDynamicInformation
KCF_STRING_ENCODING_UTF8 = 0x08000100
KCF_NUMBER_SINT64_TYPE = 4  # kCFNumberSInt64Type (avoids 32-bit sign issues on uint32 flags)

_TEAM_ID_RE = re.compile(r"^[A-Z0-9]{10}$")
_BUNDLE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.-]{2,127}$")
_FORBIDDEN_ENTITLEMENTS = (
    "com.apple.security.get-task-allow",
    "com.apple.security.cs.allow-dyld-environment-variables",
)

_HTTP_REASONS = {
    200: "OK",
    400: "Bad Request",
    403: "Forbidden",
    405: "Method Not Allowed",
    413: "Payload Too Large",
    415: "Unsupported Media Type",
    500: "Internal Server Error",
    503: "Service Unavailable",
}


@dataclass(frozen=True)
class PeerVerificationResult:
    allowed: bool
    reason: str
    pid: int | None = None
    euid: int | None = None


def validate_team_id(team_id: str | None) -> str:
    raw = str(team_id or "").strip().upper()
    if not _TEAM_ID_RE.fullmatch(raw):
        raise ValueError(
            "Valid 10-character Apple Developer team_id is required to enable Mail Steward native auth"
        )
    return raw


def _validate_bundle_id(bundle_id: str) -> str:
    raw = str(bundle_id or "").strip()
    if not _BUNDLE_ID_RE.fullmatch(raw):
        raise ValueError("Invalid macOS bundle identifier")
    return raw


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return obj


def verify_macos_peer_socket(
    sock: socket.socket | None,
    *,
    team_id: str,
    bundle_id: str = MAIL_STEWARD_APP_BUNDLE_ID,
) -> PeerVerificationResult:
    """Verify an AF_UNIX peer socket on macOS via LOCAL_PEERTOKEN + Security.framework."""
    if sys.platform != "darwin":
        return PeerVerificationResult(False, "macOS process-bound verification requires Darwin")
    if sock is None:
        return PeerVerificationResult(False, "missing peer socket")

    try:
        token_bytes = sock.getsockopt(SOL_LOCAL, LOCAL_PEERTOKEN, AUDIT_TOKEN_SIZE)
    except OSError as exc:
        return PeerVerificationResult(False, f"LOCAL_PEERTOKEN unavailable: {exc}")

    if len(token_bytes) != AUDIT_TOKEN_SIZE:
        return PeerVerificationResult(False, "invalid audit_token_t length")

    # Darwin audit_token_t layout: (auid, euid, egid, ruid, rgid, pid, asid, pidversion)
    _auid, euid, _egid, _ruid, _rgid, pid, _asid, _pidver = struct.unpack("8I", token_bytes)
    if euid != os.geteuid():
        return PeerVerificationResult(False, "peer euid mismatch", pid=pid, euid=euid)

    return _verify_macos_audit_token_codesign(
        token_bytes,
        team_id=team_id,
        bundle_id=bundle_id,
        pid=pid,
        euid=euid,
    )


def _verify_macos_audit_token_codesign(
    token_bytes: bytes,
    *,
    team_id: str,
    bundle_id: str,
    pid: int,
    euid: int,
) -> PeerVerificationResult:
    """Validate an audit_token_t against Apple-anchored code signing + Hardened Runtime."""
    cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    sec = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")

    c_void_p = ctypes.c_void_p
    c_char_p = ctypes.c_char_p
    c_int32 = ctypes.c_int32
    c_int64 = ctypes.c_int64
    c_uint32 = ctypes.c_uint32
    c_long = ctypes.c_long

    cf.CFDataCreate.argtypes = [c_void_p, c_char_p, c_long]
    cf.CFDataCreate.restype = c_void_p
    cf.CFStringCreateWithCString.argtypes = [c_void_p, c_char_p, c_uint32]
    cf.CFStringCreateWithCString.restype = c_void_p
    cf.CFDictionaryCreate.argtypes = [
        c_void_p,
        ctypes.POINTER(c_void_p),
        ctypes.POINTER(c_void_p),
        c_long,
        c_void_p,
        c_void_p,
    ]
    cf.CFDictionaryCreate.restype = c_void_p
    cf.CFDictionaryGetValue.argtypes = [c_void_p, c_void_p]
    cf.CFDictionaryGetValue.restype = c_void_p
    cf.CFNumberGetValue.argtypes = [c_void_p, c_long, c_void_p]
    cf.CFNumberGetValue.restype = ctypes.c_bool
    cf.CFBooleanGetValue.argtypes = [c_void_p]
    cf.CFBooleanGetValue.restype = ctypes.c_bool
    cf.CFGetTypeID.argtypes = [c_void_p]
    cf.CFGetTypeID.restype = ctypes.c_ulong
    cf.CFBooleanGetTypeID.argtypes = []
    cf.CFBooleanGetTypeID.restype = ctypes.c_ulong
    cf.CFNumberGetTypeID.argtypes = []
    cf.CFNumberGetTypeID.restype = ctypes.c_ulong
    cf.CFDictionaryGetTypeID.argtypes = []
    cf.CFDictionaryGetTypeID.restype = ctypes.c_ulong
    cf.CFRelease.argtypes = [c_void_p]
    cf.CFRelease.restype = None

    sec.SecCodeCopyGuestWithAttributes.argtypes = [c_void_p, c_void_p, c_uint32, ctypes.POINTER(c_void_p)]
    sec.SecCodeCopyGuestWithAttributes.restype = c_int32
    sec.SecRequirementCreateWithString.argtypes = [c_void_p, c_uint32, ctypes.POINTER(c_void_p)]
    sec.SecRequirementCreateWithString.restype = c_int32
    sec.SecCodeCheckValidity.argtypes = [c_void_p, c_uint32, c_void_p]
    sec.SecCodeCheckValidity.restype = c_int32
    sec.SecCodeCopySigningInformation.argtypes = [c_void_p, c_uint32, ctypes.POINTER(c_void_p)]
    sec.SecCodeCopySigningInformation.restype = c_int32

    k_type_dict_key_cb = ctypes.c_void_p.in_dll(cf, "kCFTypeDictionaryKeyCallBacks")
    k_type_dict_val_cb = ctypes.c_void_p.in_dll(cf, "kCFTypeDictionaryValueCallBacks")
    k_guest_audit = ctypes.c_void_p.in_dll(sec, "kSecGuestAttributeAudit")
    k_code_info_flags = ctypes.c_void_p.in_dll(sec, "kSecCodeInfoFlags")
    k_code_info_status = ctypes.c_void_p.in_dll(sec, "kSecCodeInfoStatus")
    k_code_info_entitlements = ctypes.c_void_p.in_dll(sec, "kSecCodeInfoEntitlementsDict")

    refs: list[int] = []
    try:
        audit_data = cf.CFDataCreate(None, token_bytes, len(token_bytes))
        if not audit_data:
            return PeerVerificationResult(False, "CFDataCreate failed", pid=pid, euid=euid)
        refs.append(audit_data)

        keys = (c_void_p * 1)(k_guest_audit.value)
        vals = (c_void_p * 1)(audit_data)
        attrs = cf.CFDictionaryCreate(
            None,
            keys,
            vals,
            1,
            ctypes.byref(k_type_dict_key_cb),
            ctypes.byref(k_type_dict_val_cb),
        )
        if not attrs:
            return PeerVerificationResult(False, "CFDictionaryCreate failed", pid=pid, euid=euid)
        refs.append(attrs)

        code_ref = c_void_p()
        rc = sec.SecCodeCopyGuestWithAttributes(None, attrs, KSEC_CS_DEFAULT_FLAGS, ctypes.byref(code_ref))
        if rc != 0 or not code_ref.value:
            return PeerVerificationResult(
                False,
                f"SecCodeCopyGuestWithAttributes failed ({rc})",
                pid=pid,
                euid=euid,
            )
        refs.append(code_ref.value)

        req_expr = (
            f'identifier "{bundle_id}" and anchor apple generic '
            f'and certificate leaf[subject.OU] = "{team_id}"'
        )
        req_cfstr = cf.CFStringCreateWithCString(None, req_expr.encode("utf-8"), KCF_STRING_ENCODING_UTF8)
        if not req_cfstr:
            return PeerVerificationResult(False, "CFStringCreateWithCString failed", pid=pid, euid=euid)
        refs.append(req_cfstr)

        req_ref = c_void_p()
        rc = sec.SecRequirementCreateWithString(req_cfstr, KSEC_CS_DEFAULT_FLAGS, ctypes.byref(req_ref))
        if rc != 0 or not req_ref.value:
            return PeerVerificationResult(
                False,
                f"SecRequirementCreateWithString failed ({rc})",
                pid=pid,
                euid=euid,
            )
        refs.append(req_ref.value)

        rc = sec.SecCodeCheckValidity(code_ref, KSEC_CS_DEFAULT_FLAGS, req_ref)
        if rc != 0:
            return PeerVerificationResult(
                False,
                f"peer code signature rejected ({rc})",
                pid=pid,
                euid=euid,
            )

        info_dict = c_void_p()
        rc = sec.SecCodeCopySigningInformation(
            code_ref,
            KSEC_CS_SIGNING_INFORMATION | KSEC_CS_DYNAMIC_INFORMATION,
            ctypes.byref(info_dict),
        )
        if rc != 0 or not info_dict.value:
            return PeerVerificationResult(
                False,
                f"SecCodeCopySigningInformation failed ({rc})",
                pid=pid,
                euid=euid,
            )
        refs.append(info_dict.value)

        flags_val = cf.CFDictionaryGetValue(info_dict, k_code_info_flags.value)
        if not flags_val or cf.CFGetTypeID(flags_val) != cf.CFNumberGetTypeID():
            return PeerVerificationResult(False, "missing code signing flags", pid=pid, euid=euid)
        cs_flags = c_int64(0)
        if not cf.CFNumberGetValue(flags_val, KCF_NUMBER_SINT64_TYPE, ctypes.byref(cs_flags)):
            return PeerVerificationResult(False, "unreadable code signing flags", pid=pid, euid=euid)
        if (cs_flags.value & CS_RUNTIME) == 0:
            return PeerVerificationResult(False, "peer missing Hardened Runtime (CS_RUNTIME)", pid=pid, euid=euid)

        status_val = cf.CFDictionaryGetValue(info_dict, k_code_info_status.value)
        if not status_val or cf.CFGetTypeID(status_val) != cf.CFNumberGetTypeID():
            return PeerVerificationResult(False, "missing dynamic code signing status", pid=pid, euid=euid)
        cs_status = c_int64(0)
        if not cf.CFNumberGetValue(status_val, KCF_NUMBER_SINT64_TYPE, ctypes.byref(cs_status)):
            return PeerVerificationResult(False, "unreadable dynamic code signing status", pid=pid, euid=euid)
        if (cs_status.value & KSEC_CODE_STATUS_VALID) == 0:
            return PeerVerificationResult(False, "peer dynamic code signing status not valid", pid=pid, euid=euid)
        if (cs_status.value & KSEC_CODE_STATUS_DEBUGGED) != 0:
            return PeerVerificationResult(False, "peer process is debugged", pid=pid, euid=euid)

        ent_dict = cf.CFDictionaryGetValue(info_dict, k_code_info_entitlements.value)
        if ent_dict and cf.CFGetTypeID(ent_dict) == cf.CFDictionaryGetTypeID():
            for ent_key in _FORBIDDEN_ENTITLEMENTS:
                key_cf = cf.CFStringCreateWithCString(None, ent_key.encode("utf-8"), KCF_STRING_ENCODING_UTF8)
                if not key_cf:
                    return PeerVerificationResult(False, "entitlement key check failed", pid=pid, euid=euid)
                refs.append(key_cf)
                ent_val = cf.CFDictionaryGetValue(ent_dict, key_cf)
                if ent_val and cf.CFGetTypeID(ent_val) == cf.CFBooleanGetTypeID():
                    if cf.CFBooleanGetValue(ent_val):
                        return PeerVerificationResult(
                            False,
                            f"peer has forbidden entitlement {ent_key}",
                            pid=pid,
                            euid=euid,
                        )

        return PeerVerificationResult(True, "verified", pid=pid, euid=euid)
    finally:
        for ref in reversed(refs):
            try:
                cf.CFRelease(ref)
            except Exception:  # noqa: BLE001
                logger.debug("CFRelease cleanup failed for native Mail auth ref", exc_info=True)


class MailStewardNativeAuth:
    """Process-bound AF_UNIX native request proxy for Mail Steward.

    Disabled by default (`enabled=False`) until `JaegerAI.app` is signed with a
    real Apple Developer certificate + Hardened Runtime and `team_id` is configured.
    Never writes a secret file on disk and never mints bearer tokens.
    """

    plugin_enabled = None

    def __init__(
        self,
        state_dir: Path | None = None,
        *,
        enabled: bool = False,
        team_id: str | None = None,
        bundle_id: str = MAIL_STEWARD_APP_BUNDLE_ID,
        service: Any = None,
        socket_path: Path | None = None,
        peer_verifier: Callable[[socket.socket | None], PeerVerificationResult] | None = None,
    ) -> None:
        self._enabled = bool(enabled)
        self._state_dir = Path(state_dir).expanduser().resolve() if state_dir is not None else None
        self._bundle_id = _validate_bundle_id(bundle_id)
        self._team_id = validate_team_id(team_id) if self._enabled else (str(team_id or "").strip().upper() or None)
        self._service = service
        self._socket_path = (
            Path(socket_path).expanduser().resolve()
            if socket_path is not None
            else (self._state_dir / NATIVE_MAIL_SOCKET_RELPATH if self._state_dir is not None else None)
        )
        self._peer_verifier = peer_verifier
        self._server: asyncio.AbstractServer | None = None

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def team_id(self) -> str | None:
        return self._team_id

    @property
    def bundle_id(self) -> str:
        return self._bundle_id

    @property
    def socket_path(self) -> Path | None:
        return self._socket_path

    def attach_service(self, service: Any) -> None:
        self._service = service

    def _verify_peer(self, sock: socket.socket | None) -> PeerVerificationResult:
        if not self._enabled or not self._team_id:
            return PeerVerificationResult(False, "Mail Steward native auth is disabled")
        if self._peer_verifier is not None:
            return self._peer_verifier(sock)
        return verify_macos_peer_socket(sock, team_id=self._team_id, bundle_id=self._bundle_id)

    async def start_unix_proxy(self) -> Path:
        """Bind and start the process-bound AF_UNIX Mail Steward proxy server."""
        if not self._enabled:
            raise RuntimeError("Mail Steward native auth is disabled")
        if self._socket_path is None:
            raise RuntimeError("Mail Steward native auth requires state_dir or socket_path")
        if self._service is None:
            raise RuntimeError("Mail Steward native auth requires MailStewardAddonService")
        if self._server is not None:
            return self._socket_path

        sock_path = self._socket_path
        parent = sock_path.parent
        parent.mkdir(parents=True, exist_ok=True)
        if parent.is_symlink():
            raise RuntimeError("Refusing to bind AF_UNIX socket inside symlinked directory")
        os.chmod(parent, 0o700)

        try:
            st = os.lstat(sock_path)
        except FileNotFoundError:
            st = None
        if st is not None:
            if stat.S_ISLNK(st.st_mode):
                raise RuntimeError("Refusing to unlink symlink at AF_UNIX socket path")
            os.unlink(sock_path)

        server = await asyncio.start_unix_server(self._handle_unix_client, path=str(sock_path))
        os.chmod(sock_path, 0o600)
        self._server = server
        return sock_path

    async def stop_unix_proxy(self) -> None:
        server = self._server
        self._server = None
        if server is not None:
            server.close()
            await server.wait_closed()
        self._unlink_socket()

    def _unlink_socket(self) -> None:
        sock_path = self._socket_path
        if sock_path is None:
            return
        try:
            st = os.lstat(sock_path)
            if stat.S_ISSOCK(st.st_mode):
                os.unlink(sock_path)
        except OSError:
            logger.debug("Ignoring stale Mail Steward socket unlink failure", exc_info=True)

    def close(self) -> None:
        if self._server is not None:
            try:
                self._server.close()
            except Exception:  # noqa: BLE001
                logger.debug("Mail Steward AF_UNIX server close failed", exc_info=True)
            self._server = None
        self._unlink_socket()

    async def _handle_unix_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        try:
            raw_sock = writer.get_extra_info("socket")
            peer = self._verify_peer(raw_sock)
            if not peer.allowed:
                logger.warning("Rejected Mail Steward AF_UNIX peer: %s", peer.reason)
                await self._write_json_response(
                    writer,
                    403,
                    {"ok": False, "error": "Peer process code-signature verification failed"},
                )
                # RFC 7230 §6.6: half-close and drain unread request bytes so Linux AF_UNIX
                # delivers the 403 payload cleanly instead of resetting the peer with ECONNRESET.
                if writer.can_write_eof():
                    writer.write_eof()
                try:
                    await asyncio.wait_for(reader.read(MAX_NATIVE_PROXY_HEADER_BYTES), timeout=0.05)
                except (TimeoutError, OSError):
                    logger.debug("Unverified Mail Steward AF_UNIX peer drain timed out or closed", exc_info=True)
                return

            status, payload = await self._read_and_dispatch(reader)
            await self._write_json_response(writer, status, payload)
        except asyncio.TimeoutError:
            await self._write_json_response(writer, 400, {"ok": False, "error": "Request timeout"})
        except Exception as exc:  # noqa: BLE001
            logger.debug("Mail Steward AF_UNIX proxy error: %s", exc, exc_info=True)
            await self._write_json_response(writer, 500, {"ok": False, "error": "Internal proxy error"})
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:  # noqa: BLE001
                logger.debug("Mail Steward AF_UNIX writer close failed", exc_info=True)

    async def _read_and_dispatch(self, reader: asyncio.StreamReader) -> tuple[int, dict[str, Any]]:
        try:
            header_block = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=5.0)
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            return 400, {"ok": False, "error": "Malformed HTTP request"}
        if len(header_block) > MAX_NATIVE_PROXY_HEADER_BYTES:
            return 400, {"ok": False, "error": "Headers too large"}

        lines = header_block.decode("iso-8859-1", errors="replace").split("\r\n")
        if not lines:
            return 400, {"ok": False, "error": "Empty HTTP request"}
        req_parts = lines[0].split(" ")
        if len(req_parts) != 3 or not req_parts[2].startswith("HTTP/1."):
            return 400, {"ok": False, "error": "Invalid HTTP request line"}
        method, raw_target = req_parts[0].upper(), req_parts[1]

        headers: dict[str, str] = {}
        for line in lines[1:]:
            if not line:
                continue
            if ":" not in line:
                return 400, {"ok": False, "error": "Malformed HTTP header"}
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()

        content_length = 0
        if "content-length" in headers:
            try:
                content_length = int(headers["content-length"])
            except ValueError:
                return 400, {"ok": False, "error": "Invalid Content-Length"}
            if content_length < 0 or content_length > MAX_NATIVE_PROXY_BODY_BYTES:
                return 413, {"ok": False, "error": "Payload too large"}

        raw_body = b""
        if content_length > 0:
            try:
                raw_body = await asyncio.wait_for(reader.readexactly(content_length), timeout=5.0)
            except asyncio.IncompleteReadError:
                return 400, {"ok": False, "error": "Incomplete HTTP body"}

        return await self._dispatch_mail_steward_route(method, raw_target, headers, raw_body)

    async def _dispatch_mail_steward_route(
        self,
        method: str,
        raw_target: str,
        headers: dict[str, str],
        raw_body: bytes,
    ) -> tuple[int, dict[str, Any]]:
        if self.plugin_enabled is not None and not self.plugin_enabled():
            return 403, {"ok": False, "code": "plugin_disabled", "error": "Mail Manager is disabled"}
        if self._service is None:
            return 503, {"ok": False, "error": "Mail Steward add-on service unavailable"}
        if not raw_target.startswith("/") or ".." in raw_target or "%" in raw_target:
            return 403, {"ok": False, "error": "Route not allowed on Mail Steward native proxy"}

        parsed_url = urlsplit(raw_target)
        path = parsed_url.path
        query = parse_qs(parsed_url.query, keep_blank_values=True)

        if path == "/v1/addons/mail-steward/status" and method == "GET" and not query:
            snap = await asyncio.to_thread(self._service.snapshot)
            return 200, {"ok": True, **snap}

        if path == "/v1/addons/mail-steward/settings" and method == "GET" and not query:
            settings = await asyncio.to_thread(self._service.get_settings)
            return 200, {"ok": True, "settings": settings}

        if path == "/v1/addons/mail-steward/settings" and method == "PUT" and not query:
            body_or_err = self._parse_json_body(headers, raw_body, allow_empty=False)
            if isinstance(body_or_err, tuple):
                return body_or_err
            try:
                saved = await asyncio.to_thread(self._service.update_settings, body_or_err)
            except ValueError as exc:
                return 400, {"ok": False, "error": str(exc)}
            state = await asyncio.to_thread(self._service.get_state)
            return 200, {"ok": True, "settings": saved, "state": state}

        if path == "/v1/addons/mail-steward/disable" and method == "POST" and not query:
            saved = await asyncio.to_thread(self._service.disable)
            state = await asyncio.to_thread(self._service.get_state)
            return 200, {"ok": True, "settings": saved, "state": state}

        if path == "/v1/addons/mail-steward/run" and method == "POST" and not query:
            body_or_err = self._parse_json_body(headers, raw_body, allow_empty=True)
            if isinstance(body_or_err, tuple):
                return body_or_err
            if "force" in body_or_err:
                return 400, {"ok": False, "error": "force is not supported; disabled state cannot be bypassed"}
            run_res = await asyncio.to_thread(self._service.run_once)
            state = await asyncio.to_thread(self._service.get_state)
            return 200, {"ok": bool(run_res.get("ok", False)), "run": run_res, "state": state}

        if path == "/v1/addons/mail-steward/ledger" and method == "GET":
            if any(k != "limit" for k in query):
                return 400, {"ok": False, "error": "Only limit query parameter is allowed"}
            raw_limit = (query.get("limit") or ["50"])[0]
            try:
                limit = int(raw_limit)
            except ValueError:
                return 400, {"ok": False, "error": "limit must be an integer"}
            data = await asyncio.to_thread(self._service.list_ledger_records, limit=limit)
            return 200, {"ok": True, **data}

        if path == "/v1/addons/mail-steward/accounts/discover" and method == "GET" and not query:
            data = await asyncio.to_thread(self._service.discover_accounts)
            return 200, data

        return 403, {"ok": False, "error": "Route not allowed on Mail Steward native proxy"}

    @staticmethod
    def _parse_json_body(
        headers: dict[str, str],
        raw_body: bytes,
        *,
        allow_empty: bool,
    ) -> dict[str, Any] | tuple[int, dict[str, Any]]:
        if not raw_body or not raw_body.strip():
            if allow_empty:
                return {}
            return 400, {"ok": False, "error": "Expected JSON body"}
        content_type = headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            return 415, {"ok": False, "error": "Expected application/json"}
        if len(raw_body) > MAX_NATIVE_PROXY_BODY_BYTES:
            return 413, {"ok": False, "error": "Payload too large"}
        try:
            parsed = json.loads(raw_body.decode("utf-8"), object_pairs_hook=_unique_pairs)
        except (ValueError, RecursionError):
            return 400, {"ok": False, "error": "Invalid JSON body"}
        if not isinstance(parsed, dict):
            return 400, {"ok": False, "error": "Expected JSON object"}
        return parsed

    @staticmethod
    async def _write_json_response(
        writer: asyncio.StreamWriter,
        status: int,
        payload: dict[str, Any],
    ) -> None:
        reason = _HTTP_REASONS.get(status, "Error")
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        head = (
            f"HTTP/1.1 {status} {reason}\r\n"
            f"Content-Type: application/json\r\n"
            f"Cache-Control: no-store\r\n"
            f"Content-Length: {len(body)}\r\n"
            f"Connection: close\r\n\r\n"
        ).encode("ascii")
        writer.write(head + body)
        await writer.drain()


__all__ = [
    "AUDIT_TOKEN_SIZE",
    "CS_RUNTIME",
    "LOCAL_PEERTOKEN",
    "MAIL_STEWARD_APP_BUNDLE_ID",
    "MAIL_STEWARD_NATIVE_ACTOR",
    "MAIL_STEWARD_SCOPE",
    "MAX_NATIVE_PROXY_BODY_BYTES",
    "MailStewardNativeAuth",
    "NATIVE_MAIL_SOCKET_RELPATH",
    "PeerVerificationResult",
    "SOL_LOCAL",
    "validate_team_id",
    "verify_macos_peer_socket",
]
