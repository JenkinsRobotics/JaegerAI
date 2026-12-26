"""Autonomous fail-closed keeper for local loopback Hermes <-> Jaeger RoomLink group chats.

Keeps Jaeger's RoomLink member grant in a co-hosted local Hermes Gateway (`~/.hermes/state.db`)
healthy without manual password prompts by:
  1. Verifying E-Stop is disengaged, the room is active (not disbanded), and the link targets
     Jaeger's own local loopback endpoint.
  2. Refusing to auto-renew if the existing grant was explicitly revoked or if Jaeger's
     execution policy / catalog digest changed since pairing.
  3. Minting a fresh scoped grant (24h dispatch TTL, 30-day renewal horizon) directly from
     Jaeger's local `PhoneBridgeState` and registering it via Hermes's authenticated local
     loopback `groups.peer.register` RPC when the link needs reauthorization or nears expiry.
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import os
import shutil
import sqlite3
import subprocess
import time
import urllib.parse
from pathlib import Path
from typing import Any, Awaitable, Callable, Mapping

import aiohttp

from .phone_api_state import PhoneBridgeState
from .phone_roomlink_runtime import is_roomlink_estop_active
from .phone_ws_rpc_groups_relay import (
    build_room_link_catalog,
    mint_room_invite_grant,
    resolve_room_link_endpoint,
)

logger = logging.getLogger(__name__)

DEFAULT_DISPATCH_TTL_S = 86400.0
DEFAULT_STATUS_TTL_S = 30 * 86400.0
DISPATCH_RENEW_LEEWAY_S = 6 * 3600.0
HORIZON_RENEW_LEEWAY_S = 7 * 86400.0
KEEPER_INTERVAL_S = 1800.0
KEEPER_STARTUP_DELAY_S = 3.0

RpcCaller = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]


def _decode_grant_claims_unverified(token: str) -> dict[str, Any]:
    raw = str(token or "").strip()
    if "." not in raw:
        return {}
    part = raw.split(".", 1)[0]
    try:
        pad = "=" * ((4 - len(part) % 4) % 4)
        data = json.loads(base64.urlsafe_b64decode(part + pad).decode("ascii"))
        return data if isinstance(data, dict) else {}
    except (ValueError, UnicodeDecodeError, TypeError):
        logger.debug("Could not decode RoomLink grant payload", exc_info=True)
        return {}


def _normalize_loopback_url(url: str) -> str | None:
    raw = str(url or "").strip().rstrip("/")
    if not raw:
        return None
    parsed = urllib.parse.urlsplit(raw)
    if parsed.scheme.lower() != "http":
        return None
    host = (parsed.hostname or "").rstrip(".").lower()
    if host not in ("127.0.0.1", "localhost", "::1"):
        return None
    port = parsed.port or 80
    return f"http://127.0.0.1:{port}"


def _find_hermes_binary(hermes_bin: Path | str | None = None) -> str | None:
    if hermes_bin:
        cand = Path(hermes_bin).expanduser()
        return str(cand) if cand.is_file() else None
    local = Path.home() / ".local" / "bin" / "hermes"
    if local.is_file():
        return str(local)
    return shutil.which("hermes")


async def _local_hermes_rpc(
    method: str,
    params: dict[str, Any],
    *,
    hermes_bin: Path | str | None = None,
    timeout_s: float = 20.0,
) -> dict[str, Any]:
    binary = _find_hermes_binary(hermes_bin)
    if not binary:
        raise RuntimeError("hermes CLI binary not found")

    def _attach() -> dict[str, Any]:
        raw = subprocess.check_output([binary, "gateway", "attach", "--json"], timeout=15)
        parsed = json.loads(raw.decode("utf-8"))
        if not isinstance(parsed, dict):
            raise RuntimeError("hermes gateway attach returned non-object payload")
        return parsed

    attach = await asyncio.to_thread(_attach)
    ws_url = str(attach.get("url") or "").strip()
    parsed_url = urllib.parse.urlsplit(ws_url)
    host = (parsed_url.hostname or "").rstrip(".").lower()
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise RuntimeError(f"Refusing non-loopback Hermes gateway attach URL host: {host!r}")
    protocols = tuple(str(p) for p in (attach.get("protocols") or ()) if str(p))
    timeout = aiohttp.ClientTimeout(total=timeout_s)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.ws_connect(ws_url, protocols=protocols, max_msg_size=16 * 1024 * 1024) as ws:
            req_id = 1
            await ws.send_json({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
            deadline = time.monotonic() + timeout_s
            while True:
                remaining = max(0.1, deadline - time.monotonic())
                msg = await ws.receive_json(timeout=remaining)
                if isinstance(msg, Mapping) and msg.get("id") == req_id:
                    if "error" in msg:
                        err = msg["error"]
                        raise RuntimeError(f"{method} rejected: {err}")
                    res = msg.get("result")
                    return dict(res) if isinstance(res, Mapping) else {"result": res}


def _read_local_hermes_room_links(db_path: Path) -> list[dict[str, Any]]:
    if not db_path.is_file():
        return []
    uri = f"{db_path.resolve().as_uri()}?mode=ro"
    with sqlite3.connect(uri, uri=True, timeout=5.0) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT r.room_id, r.name, r.authority_gateway_id, r.authority_epoch,
                   l.member_id, l.target_url, l.target_profile, l.grant, l.catalog_json, l.status
              FROM hosted_rooms r
              JOIN hosted_room_links l ON r.room_id = l.room_id
             WHERE r.disbanded_at IS NULL
            """
        ).fetchall()
        return [dict(r) for r in rows]


def _read_room_link_status(db_path: Path, room_id: str, member_id: str) -> str:
    if not db_path.is_file():
        return ""
    uri = f"{db_path.resolve().as_uri()}?mode=ro"
    with sqlite3.connect(uri, uri=True, timeout=5.0) as conn:
        row = conn.execute(
            "SELECT status FROM hosted_room_links WHERE room_id = ? AND member_id = ?",
            (room_id, member_id),
        ).fetchone()
        return str(row[0]) if row else ""


def should_run_auto_keeper(state: PhoneBridgeState) -> bool:
    """Only run the automatic local Hermes keeper on the real user home Gateway (never in tests)."""
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    if os.environ.get("JAEGER_ROOMLINK_AUTO_RENEW", "1").strip().lower() in ("0", "false", "no", "off"):
        return False
    if state.state_dir is None:
        return False
    try:
        return state.state_dir.resolve() == (Path.home() / ".jaeger").resolve()
    except OSError:
        logger.debug("Could not resolve Jaeger state_dir for RoomLink auto-keeper", exc_info=True)
        return False


async def renew_local_hermes_room_links(
    *,
    state: PhoneBridgeState,
    install_id: str,
    governor: Any = None,
    hermes_home: Path | None = None,
    hermes_bin: Path | str | None = None,
    endpoint_url: str | None = None,
    rpc_caller: RpcCaller | None = None,
    force: bool = False,
    now: float | None = None,
) -> dict[str, Any]:
    """Inspect active local loopback Hermes rooms and autonomously renew expiring/expired Jaeger grants."""
    if is_roomlink_estop_active(state.state_dir, governor=governor):
        return {"ok": True, "renewed": [], "skipped": [{"reason": "estop_active"}], "errors": []}

    h_home = Path(hermes_home).expanduser() if hermes_home is not None else (Path.home() / ".hermes")
    db_path = h_home / "state.db"
    if not db_path.is_file():
        return {"ok": True, "renewed": [], "skipped": [{"reason": "no_hermes_db"}], "errors": []}

    ep = resolve_room_link_endpoint(endpoint_url)
    if not ep.get("available"):
        return {"ok": True, "renewed": [], "skipped": [{"reason": "endpoint_unavailable"}], "errors": []}
    local_norm = _normalize_loopback_url(str(ep.get("url") or ""))
    if not local_norm:
        return {"ok": True, "renewed": [], "skipped": [{"reason": "non_loopback_endpoint"}], "errors": []}

    try:
        links = await asyncio.to_thread(_read_local_hermes_room_links, db_path)
    except sqlite3.Error as exc:
        logger.debug("Could not read local Hermes hosted_room_links: %s", exc)
        return {"ok": False, "renewed": [], "skipped": [], "errors": [{"error": f"sqlite_error: {exc}"}]}

    ts = time.time() if now is None else float(now)
    revoked = state.get_section("revoked_room_grants") or {}
    call_rpc: RpcCaller = rpc_caller or (lambda m, p: _local_hermes_rpc(m, p, hermes_bin=hermes_bin))

    renewed: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []

    for row in links:
        room_id = str(row.get("room_id") or "")
        member_id = str(row.get("member_id") or "")
        target_profile = str(row.get("target_profile") or "default")
        target_url = str(row.get("target_url") or "")
        status = str(row.get("status") or "")

        if _normalize_loopback_url(target_url) != local_norm:
            skipped.append({"room_id": room_id, "member_id": member_id, "reason": "different_target"})
            continue

        claims = _decode_grant_claims_unverified(str(row.get("grant") or ""))
        prev_gid = str(claims.get("grant_id") or "")
        if prev_gid and prev_gid in revoked:
            skipped.append({"room_id": room_id, "member_id": member_id, "reason": "revoked"})
            continue

        try:
            stored_cat = json.loads(str(row.get("catalog_json") or "{}"))
        except ValueError:
            stored_cat = {}
        current_cat = build_room_link_catalog(install_id, target_profile, endpoint_url=str(ep["url"]))
        stored_digest = str(stored_cat.get("catalog_digest") or "")
        if stored_digest and stored_digest != str(current_cat.get("catalog_digest") or ""):
            skipped.append({"room_id": room_id, "member_id": member_id, "reason": "policy_changed"})
            continue

        exp = float(claims.get("expires_at") or 0.0)
        st_exp = float(claims.get("status_expires_at") or exp or 0.0)
        needs_renew = (
            force
            or status == "needs_reauthorization"
            or exp <= ts + DISPATCH_RENEW_LEEWAY_S
            or st_exp <= ts + HORIZON_RENEW_LEEWAY_S
        )
        if not needs_renew:
            skipped.append({"room_id": room_id, "member_id": member_id, "reason": "healthy"})
            continue

        try:
            inv = mint_room_invite_grant(
                state,
                room_id=room_id,
                authority_gateway_id=str(row.get("authority_gateway_id") or ""),
                target_install_id=install_id,
                home_install_id=str(claims.get("home_install_id") or row.get("authority_gateway_id") or ""),
                authority_epoch=int(row.get("authority_epoch") or 1),
                member_id=member_id or "jaeger",
                profile=target_profile,
                ttl_seconds=DEFAULT_DISPATCH_TTL_S,
                status_ttl_seconds=DEFAULT_STATUS_TTL_S,
                endpoint_url=str(ep["url"]),
            )
            res = await call_rpc(
                "groups.peer.register",
                {
                    "room_id": room_id,
                    "member_id": member_id,
                    "target_url": target_url,
                    "target_profile": target_profile,
                    "grant": inv["grant"],
                    "catalog": inv["catalog"],
                },
            )
            post_status = await asyncio.to_thread(_read_room_link_status, db_path, room_id, member_id)
            if not res.get("registered"):
                errors.append({"room_id": room_id, "member_id": member_id, "error": f"register_not_confirmed: {res}"})
                continue
            logger.info(
                "Autonomously renewed local Hermes RoomLink grant for room=%s member=%s (status=%s -> %s)",
                room_id,
                member_id,
                status,
                post_status or "ready",
            )
            renewed.append({
                "room_id": room_id,
                "name": str(row.get("name") or ""),
                "member_id": member_id,
                "previous_status": status,
                "status": post_status or "ready",
                "grant_id": inv["grant_id"],
                "expires_at": inv["claims"]["expires_at"],
                "status_expires_at": inv["claims"]["status_expires_at"],
            })
        except Exception as exc:
            logger.warning(
                "Local Hermes RoomLink renewal failed for room=%s member=%s: %s",
                room_id,
                member_id,
                exc,
                exc_info=True,
            )
            errors.append({"room_id": room_id, "member_id": member_id, "error": str(exc)})

    return {"ok": not errors, "renewed": renewed, "skipped": skipped, "errors": errors}


async def run_roomlink_keeper_loop(
    *,
    state: PhoneBridgeState,
    install_id: str,
    governor: Any = None,
    startup_delay_s: float = KEEPER_STARTUP_DELAY_S,
    interval_s: float = KEEPER_INTERVAL_S,
) -> None:
    """Background asyncio task keeping local Hermes RoomLink authorizations continuously valid."""
    with contextlib.suppress(asyncio.CancelledError):
        if startup_delay_s > 0:
            await asyncio.sleep(startup_delay_s)
        while True:
            try:
                await renew_local_hermes_room_links(state=state, install_id=install_id, governor=governor)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.debug("RoomLink keeper cycle failed", exc_info=True)
            await asyncio.sleep(max(60.0, interval_s))
