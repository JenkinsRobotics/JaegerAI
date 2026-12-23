"""Hermes-parity Mobile Connector API (/v1/mobile/*) backed by persistent SQLite.

Mirrors `hermes-mobile-app-connector/openapi.yaml`:
- Device pairing & APNs push token registration
- Lock Screen / Dynamic Island Live Activity snapshot (active bots & open tasks)
- Paired iPhone/iPad device request/claim/result queue (HealthKit, GPS, Alarms/Timers)
"""

from __future__ import annotations

import asyncio
import json
import hashlib
import logging
import os
import secrets
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from aiohttp import web

from ...routes_helpers import has_owner_access, owner_local_only
from .phone_transport import CHAT_WS, PHONE_SESSIONS, PhoneListener


class MobileBridgeStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS mobile_installation (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    install_id TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS mobile_devices (
                    device_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    platform TEXT NOT NULL DEFAULT 'ios',
                    apns_token TEXT NOT NULL DEFAULT '',
                    push_relay_url TEXT NOT NULL DEFAULT '',
                    capabilities_json TEXT NOT NULL DEFAULT '[]',
                    pair_token TEXT NOT NULL,
                    paired_at REAL NOT NULL,
                    last_seen_at REAL NOT NULL,
                    expires_at REAL NOT NULL DEFAULT 0,
                    revoked INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS mobile_requests (
                    request_id TEXT PRIMARY KEY,
                    device_id TEXT NOT NULL,
                    tool TEXT NOT NULL,
                    args_json TEXT NOT NULL DEFAULT '{}',
                    status TEXT NOT NULL DEFAULT 'pending',
                    result_json TEXT,
                    error TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_mob_req_dev_status
                    ON mobile_requests(device_id, status, created_at);
                """
            )
            cols = {r[1] for r in conn.execute("PRAGMA table_info(mobile_devices)").fetchall()}
            if "expires_at" not in cols:
                conn.execute("ALTER TABLE mobile_devices ADD COLUMN expires_at REAL NOT NULL DEFAULT 0")
            if "revoked" not in cols:
                conn.execute("ALTER TABLE mobile_devices ADD COLUMN revoked INTEGER NOT NULL DEFAULT 0")

    def phone_install_id(self) -> str:
        """Stable, opaque installation label for clients with several saved servers."""
        with self._connect() as conn:
            conn.execute("INSERT OR IGNORE INTO mobile_installation VALUES (1, ?)", (uuid.uuid4().hex,))
            return conn.execute("SELECT install_id FROM mobile_installation WHERE id=1").fetchone()[0]

    def pair_device(
        self,
        *,
        name: str,
        platform: str = "ios",
        apns_token: str = "",
        push_relay_url: str = "",
        capabilities: list[str] | None = None,
        device_id: str | None = None,
        ttl_days: int = 30,
    ) -> dict[str, Any]:
        now = time.time()
        expires_at = now + max(1, int(ttl_days)) * 86400.0
        did = (device_id or "").strip() or f"dev_{uuid.uuid4().hex[:12]}"
        token = secrets.token_urlsafe(24)
        caps = [str(c) for c in (capabilities or ["push", "live_activity", "voice"])]
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO mobile_devices
                    (device_id, name, platform, apns_token, push_relay_url, capabilities_json, pair_token, paired_at, last_seen_at, expires_at, revoked)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                ON CONFLICT(device_id) DO UPDATE SET
                    name=excluded.name,
                    platform=excluded.platform,
                    apns_token=excluded.apns_token,
                    push_relay_url=excluded.push_relay_url,
                    capabilities_json=excluded.capabilities_json,
                    last_seen_at=excluded.last_seen_at,
                    expires_at=excluded.expires_at,
                    pair_token=excluded.pair_token, paired_at=excluded.paired_at, revoked=0
                """,
                (did, name, platform, apns_token, push_relay_url, json.dumps(caps), hashlib.sha256(token.encode()).hexdigest(), now, now, expires_at),
            )
        return {
            "device_id": did,
            "name": name,
            "platform": platform,
            "capabilities": caps,
            "pair_token": token,
            "paired_at": now,
            "expires_at": expires_at,
            "revoked": False,
        }

    def authenticate_chat(self, device_id: str, token: str) -> str | None:
        digest = hashlib.sha256(token.encode()).hexdigest()
        return digest if self.valid_chat(device_id, digest) else None

    def chat_binding(self, device_id: str) -> str | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT pair_token, capabilities_json FROM mobile_devices WHERE device_id=? AND revoked=0 AND expires_at>?",
                (device_id, time.time()),
            ).fetchone()
            if row and "jaeger_chat" in json.loads(row["capabilities_json"]):
                return row["pair_token"] or None
            return None

    def valid_chat(self, device_id: str, binding: str) -> bool:
        active = self.chat_binding(device_id)
        return bool(active and secrets.compare_digest(active, binding))

    def revoke_device(self, device_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE mobile_devices SET revoked = 1, pair_token = '' WHERE device_id = ?",
                (device_id,),
            )
            conn.execute("UPDATE mobile_requests SET status='cancelled' WHERE device_id=? AND status IN ('pending','claimed')", (device_id,))
        return cur.rowcount > 0

    def list_devices(self) -> list[dict[str, Any]]:
        now = time.time()
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT device_id, name, platform, apns_token, push_relay_url, capabilities_json, paired_at, last_seen_at, expires_at, revoked FROM mobile_devices ORDER BY paired_at DESC"
            ).fetchall()
        out = []
        for r in rows:
            exp = float(r["expires_at"] or 0)
            out.append({
                "device_id": r["device_id"],
                "name": r["name"],
                "platform": r["platform"],
                "has_apns_token": bool(r["apns_token"]),
                "push_relay_url": r["push_relay_url"],
                "capabilities": json.loads(r["capabilities_json"] or "[]"),
                "expires_at": exp or None,
                "expired": bool(exp and exp < now),
                "revoked": bool(r["revoked"]),
                "paired_at": r["paired_at"],
                "last_seen_at": r["last_seen_at"],
            })
        return out

    def remove_device(self, device_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM mobile_devices WHERE device_id = ?", (device_id,))
            return cur.rowcount > 0

    def enqueue_request(self, device_id: str, tool: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        now = time.time()
        rid = f"mreq_{uuid.uuid4().hex[:12]}"
        with self._connect() as conn:
            dev = conn.execute("SELECT 1 FROM mobile_devices WHERE device_id = ? AND revoked=0 AND expires_at>?", (device_id, now)).fetchone()
            if dev is None:
                raise KeyError(f"Device '{device_id}' not paired")
            conn.execute(
                """
                INSERT INTO mobile_requests (request_id, device_id, tool, args_json, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'pending', ?, ?)
                """,
                (rid, device_id, tool, json.dumps(args or {}), now, now),
            )
        return {"request_id": rid, "device_id": device_id, "tool": tool, "args": args or {}, "status": "pending", "created_at": now}

    def claim_pending(self, device_id: str, limit: int = 10) -> list[dict[str, Any]]:
        now = time.time()
        with self._connect() as conn:
            if not conn.execute("UPDATE mobile_devices SET last_seen_at = ? WHERE device_id = ? AND revoked=0 AND expires_at>?", (now, device_id, now)).rowcount:
                return []
            rows = conn.execute(
                """
                SELECT request_id, device_id, tool, args_json, status, created_at
                FROM mobile_requests
                WHERE device_id = ? AND status = 'pending'
                ORDER BY created_at ASC LIMIT ?
                """,
                (device_id, max(1, min(limit, 50))),
            ).fetchall()
            out = []
            for r in rows:
                conn.execute("UPDATE mobile_requests SET status='claimed',updated_at=? WHERE request_id=?", (now, r["request_id"]))
                out.append({
                    "request_id": r["request_id"],
                    "device_id": r["device_id"],
                    "tool": r["tool"],
                    "args": json.loads(r["args_json"] or "{}"),
                    "status": "claimed",
                    "created_at": r["created_at"],
                })
        return out

    def submit_result(
        self, device_id: str, request_id: str, *, result: Any = None, error: str = ""
    ) -> dict[str, Any] | None:
        now = time.time()
        status = "failed" if error else "completed"
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE mobile_requests
                SET status = ?, result_json = ?, error = ?, updated_at = ?
                WHERE request_id = ? AND device_id = ? AND status='claimed'
                AND EXISTS (SELECT 1 FROM mobile_devices WHERE device_id=? AND revoked=0 AND expires_at>?)
                """,
                (status, json.dumps(result), error, now, request_id, device_id, device_id, now),
            )
            if cur.rowcount == 0:
                return None
        return self.get_request(request_id)

    def get_request(self, request_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            r = conn.execute(
                "SELECT request_id, device_id, tool, args_json, status, result_json, error, created_at, updated_at FROM mobile_requests WHERE request_id = ?",
                (request_id,),
            ).fetchone()
        if r is None:
            return None
        return {
            "request_id": r["request_id"],
            "device_id": r["device_id"],
            "tool": r["tool"],
            "args": json.loads(r["args_json"] or "{}"),
            "status": r["status"],
            "result": json.loads(r["result_json"]) if r["result_json"] is not None else None,
            "error": r["error"],
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }


def register_hermes_mobile_routes(
    app: web.Application,
    *,
    state_dir: Path,
    autonomy_subagents_handler: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
) -> MobileBridgeStore:
    store = MobileBridgeStore(state_dir / "mobile_bridge.sqlite3")

    # A local operator can explicitly link one existing pairing to one Hermes login.
    # Normal installations never look up another agent's configuration.
    listener = PhoneListener(
        store, app[CHAT_WS], session_list=app.get(PHONE_SESSIONS),
        login_config=os.environ.get("JAEGER_PHONE_HERMES_CONFIG", ""),
        login_device=os.environ.get("JAEGER_PHONE_HERMES_DEVICE", ""),
    ) if CHAT_WS in app else None
    if listener:
        async def restore(_app):
            if any("jaeger_chat" in d["capabilities"] and not d["expired"] and not d["revoked"]
                   for d in store.list_devices()):
                try:
                    await listener.start()
                except OSError:
                    logging.getLogger(__name__).exception("Phone listener unavailable")
        app.on_startup.append(restore)
        app.on_cleanup.append(listener.stop)

    async def mobile_setup_get(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            raise web.HTTPForbidden()
        devices = await asyncio.to_thread(store.list_devices)
        return web.json_response({
            "ok": True,
            "paired_count": sum(not d["revoked"] and not d["expired"] for d in devices),
            "experimental": True,
            "listener_active": bool(listener and listener.runner),
            "official_ios_app": "https://apps.apple.com/us/app/hermes-agent-by-nous-research/id6807440627",
            "connection_guides": {
                "home_wifi": {
                    "summary": "Connect on the same local Wi-Fi network without exposing any port to the internet.",
                    "steps": [
                        "Install Hermes Agent by Nous Research on your iPhone.",
                        "Use the private HTTPS phone address from Tailscale Serve on Wi-Fi and cellular.",
                        "Use the device ID and pairing secret from Jaeger.",
                    ],
                },
                "tailscale_serve": {
                    "summary": "Private encrypted HTTPS access away from home over your Tailscale tailnet (zero public port forwarding).",
                    "command": "tailscale serve --https=8445 http://127.0.0.1:33419",
                    "docs_url": "https://tailscale.com/docs/features/tailscale-serve",
                    "steps": [
                        "Install Tailscale on both this Mac and your iPhone and sign into the same tailnet.",
                        "Check tailscale serve status. Use an unused HTTPS port, such as 8445. Leave existing routes in place.",
                        "Use Direct in the self-hosted server setup. Include the port from Serve, for example https://<mac>.ts.net:8445. Keep Serve running for this test.",
                    ],
                },
            },
            "supported_tools": [
                "mobile_health_summary",
                "mobile_health_log",
                "mobile_location",
                "mobile_alarms_list",
                "mobile_alarm_create",
                "mobile_timer_start",
                "mobile_alarm_cancel",
            ],
            "devices": devices,
        })

    async def mobile_pair_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required."}, status=403)
        try:
            body = await request.json()
        except ValueError:
            return web.json_response({"ok": False, "error": "Invalid JSON body."}, status=400)
        name = str(body.get("name") or "iPhone").strip() if isinstance(body, dict) else "iPhone"
        platform = str(body.get("platform") or "ios").strip() if isinstance(body, dict) else "ios"
        apns = str(body.get("apns_token") or "").strip() if isinstance(body, dict) else ""
        relay = str(body.get("push_relay_url") or "").strip() if isinstance(body, dict) else ""
        caps = body.get("capabilities") if isinstance(body, dict) and isinstance(body.get("capabilities"), list) else None
        dev_id = str(body.get("device_id") or "").strip() if isinstance(body, dict) else ""
        if caps and "jaeger_chat" in caps:
            if not listener or not owner_local_only(request) or request.content_type != "application/json":
                raise web.HTTPForbidden()
            await listener.start()
        paired = await asyncio.to_thread(
            store.pair_device,
            name=name,
            platform=platform,
            apns_token=apns,
            push_relay_url=relay,
            capabilities=caps,
            device_id=dev_id or None,
        )
        return web.json_response({"ok": True, "device": paired})

    async def mobile_devices_get(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            raise web.HTTPForbidden()
        devices = await asyncio.to_thread(store.list_devices)
        return web.json_response({"ok": True, "devices": devices})

    async def mobile_device_delete(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required."}, status=403)
        did = request.match_info["device_id"]
        removed = await asyncio.to_thread(store.remove_device, did)
        if not removed:
            return web.json_response({"ok": False, "error": "Device not found."}, status=404)
        return web.json_response({"ok": True, "device_id": did})

    async def mobile_request_enqueue_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required."}, status=403)
        did = request.match_info["device_id"]
        try:
            body = await request.json()
        except ValueError:
            return web.json_response({"ok": False, "error": "Invalid JSON body."}, status=400)
        tool = str(body.get("tool") or "").strip() if isinstance(body, dict) else ""
        if not tool:
            return web.json_response({"ok": False, "error": "'tool' is required."}, status=400)
        args = body.get("args") if isinstance(body, dict) and isinstance(body.get("args"), dict) else {}
        try:
            rec = await asyncio.to_thread(store.enqueue_request, did, tool, args)
        except KeyError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=404)
        return web.json_response({"ok": True, "request": rec})

    async def mobile_pending_get(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            raise web.HTTPForbidden()
        did = request.match_info["device_id"]
        pending = await asyncio.to_thread(store.claim_pending, did)
        return web.json_response({"ok": True, "device_id": did, "requests": pending})

    async def mobile_result_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required."}, status=403)
        did = request.match_info["device_id"]
        rid = request.match_info["request_id"]
        try:
            body = await request.json()
        except ValueError:
            return web.json_response({"ok": False, "error": "Invalid JSON body."}, status=400)
        result = body.get("result") if isinstance(body, dict) else None
        error = str(body.get("error") or "").strip() if isinstance(body, dict) else ""
        updated = await asyncio.to_thread(store.submit_result, did, rid, result=result, error=error)
        if updated is None:
            return web.json_response({"ok": False, "error": "Request not found."}, status=404)
        return web.json_response({"ok": True, "request": updated})

    async def mobile_request_get(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            raise web.HTTPForbidden()
        rid = request.match_info["request_id"]
        rec = await asyncio.to_thread(store.get_request, rid)
        if rec is None:
            return web.json_response({"ok": False, "error": "Request not found."}, status=404)
        return web.json_response({"ok": True, "request": rec})

    async def mobile_live_activity_get(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            raise web.HTTPForbidden()
        """Privacy-safe Live Activity snapshot (counts & timestamps only, matching Hermes spec)."""
        working = 0
        ready = 0
        waiting = 0
        if autonomy_subagents_handler is not None:
            try:
                res = await asyncio.to_thread(autonomy_subagents_handler, "board_list", {})
                for it in (res.get("items") or []) if isinstance(res, dict) else []:
                    st = str(it.get("state") or "")
                    if st == "working":
                        working += 1
                    elif st == "ready":
                        ready += 1
                    elif st == "waiting":
                        waiting += 1
            except (OSError, RuntimeError, ValueError):
                working, ready, waiting = 0, 0, 0
        return web.json_response({
            "ok": True,
            "snapshot": {
                "active_bots": working,
                "queued_tasks": ready,
                "waiting_tasks": waiting,
                "updated_at": time.time(),
            },
        })

    async def mobile_device_revoke_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required."}, status=403)
        did = request.match_info["device_id"]
        ok = await asyncio.to_thread(store.revoke_device, did)
        if not ok:
            return web.json_response({"ok": False, "error": "Device not found."}, status=404)
        return web.json_response({"ok": True, "device_id": did, "revoked": True})

    app.router.add_get("/v1/mobile/setup", mobile_setup_get)
    app.router.add_post("/v1/mobile/pair", mobile_pair_post)
    app.router.add_get("/v1/mobile/devices", mobile_devices_get)
    app.router.add_delete("/v1/mobile/devices/{device_id}", mobile_device_delete)
    app.router.add_post("/v1/mobile/devices/{device_id}/revoke", mobile_device_revoke_post)
    app.router.add_post("/v1/mobile/devices/{device_id}/requests", mobile_request_enqueue_post)
    app.router.add_get("/v1/mobile/devices/{device_id}/pending", mobile_pending_get)
    app.router.add_post("/v1/mobile/devices/{device_id}/results/{request_id}", mobile_result_post)
    app.router.add_get("/v1/mobile/requests/{request_id}", mobile_request_get)
    app.router.add_get("/v1/mobile/live-activity", mobile_live_activity_get)
    return store
