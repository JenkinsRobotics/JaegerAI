"""HTTP routes for H23 LAN peer links between Jaeger gateways."""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

from typing import Any

from aiohttp import web

from .peer_links import PeerLinkService
from .routes_helpers import governor_estop_active, owner_local_only, strict_json_object
from .store import AGENT_SESSION_ID

PEER_LINKS_KEY: web.AppKey[PeerLinkService] = web.AppKey("peer_links", PeerLinkService)


def _extract_bearer(request: web.Request) -> str:
    auth = (request.headers.get("Authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return (request.headers.get("X-Jaeger-Peer-Token") or "").strip()


# health: allow JH007 -- pre-existing structure on master; split tracked separately
def register_peer_routes(
    app: web.Application,
    *,
    peer_links: PeerLinkService,
    store: Any = None,
    coordinator: Any = None,
    global_bus: Any = None,
    governor: Any = None,
) -> None:
    def _require_owner(request: web.Request) -> web.Response | None:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Peer management is owner-local only."}, status=403)
        return None

    def _emit(event: str, payload: dict[str, Any]) -> None:
        if global_bus is not None:
            try:
                global_bus.publish(event, payload)
            except Exception:
                logger.debug("handled exception in routes_peers", exc_info=True)
                pass

    async def list_peers(request: web.Request) -> web.Response:
        denied = _require_owner(request)
        if denied is not None:
            return denied
        peers = peer_links.list_peers()
        return web.json_response({"ok": True, "peers": peers, "summary": peer_links.summary()})

    async def create_peer(request: web.Request) -> web.Response:
        denied = _require_owner(request)
        if denied is not None:
            return denied
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            peer, inbound_token = peer_links.create_peer(
                name=str(body.get("name") or ""),
                base_url=str(body.get("base_url") or ""),
                remote_bot_id=str(body.get("remote_bot_id") or "jaeger"),
                local_bot_id=str(body.get("local_bot_id") or "jaeger"),
                scope=str(body.get("scope") or "message"),
                outbound_token=str(body.get("outbound_token") or ""),
                enabled=bool(body.get("enabled", True)),
                notes=str(body.get("notes") or ""),
                peer_id=str(body.get("peer_id")).strip() if body.get("peer_id") else None,
            )
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        except Exception as exc:  # noqa: BLE001
            logger.debug("handled exception in routes_peers", exc_info=True)
            return web.json_response({"ok": False, "error": str(exc)}, status=409)
        _emit("peer.updated", {"action": "created", "peer": peer})
        return web.json_response(
            {"ok": True, "peer": peer, "inbound_token_once": inbound_token},
            status=201,
        )

    async def get_peer(request: web.Request) -> web.Response:
        denied = _require_owner(request)
        if denied is not None:
            return denied
        peer = peer_links.get_peer(request.match_info["peer_id"])
        if peer is None:
            return web.json_response({"ok": False, "error": "Peer not found."}, status=404)
        return web.json_response({"ok": True, "peer": peer})

    async def patch_peer(request: web.Request) -> web.Response:
        denied = _require_owner(request)
        if denied is not None:
            return denied
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            peer = peer_links.update_peer(
                request.match_info["peer_id"],
                name=body.get("name"),
                base_url=body.get("base_url"),
                remote_bot_id=body.get("remote_bot_id"),
                local_bot_id=body.get("local_bot_id"),
                scope=body.get("scope"),
                outbound_token=body.get("outbound_token"),
                enabled=body.get("enabled"),
                notes=body.get("notes"),
            )
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        if peer is None:
            return web.json_response({"ok": False, "error": "Peer not found."}, status=404)
        _emit("peer.updated", {"action": "updated", "peer": peer})
        return web.json_response({"ok": True, "peer": peer})

    async def delete_peer(request: web.Request) -> web.Response:
        denied = _require_owner(request)
        if denied is not None:
            return denied
        pid = request.match_info["peer_id"]
        if not peer_links.delete_peer(pid):
            return web.json_response({"ok": False, "error": "Peer not found."}, status=404)
        _emit("peer.updated", {"action": "deleted", "peer_id": pid})
        return web.json_response({"ok": True, "peer_id": pid, "deleted": True})

    async def rotate_peer_token(request: web.Request) -> web.Response:
        denied = _require_owner(request)
        if denied is not None:
            return denied
        pid = request.match_info["peer_id"]
        rotated = peer_links.rotate_inbound_token(pid)
        if rotated is None:
            return web.json_response({"ok": False, "error": "Peer not found."}, status=404)
        peer, inbound_token = rotated
        _emit("peer.updated", {"action": "token_rotated", "peer": peer})
        return web.json_response({"ok": True, "peer": peer, "inbound_token_once": inbound_token})

    async def ping_peer(request: web.Request) -> web.Response:
        denied = _require_owner(request)
        if denied is not None:
            return denied
        pid = request.match_info["peer_id"]
        try:
            result = await peer_links.ping_peer(pid)
        except KeyError:
            return web.json_response({"ok": False, "error": "Peer not found."}, status=404)
        _emit("peer.health", {"peer_id": pid, "reachable": result["reachable"], "status": result["peer"]["status"]})
        return web.json_response(result)

    async def send_peer_message(request: web.Request) -> web.Response:
        denied = _require_owner(request)
        if denied is not None:
            return denied
        if governor_estop_active(governor):
            return web.json_response(
                {"ok": False, "error": "estop_active", "detail": "Peer messaging is paused while Emergency Stop is active."},
                status=409,
            )
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        pid = request.match_info["peer_id"]
        meta = body.get("metadata") if isinstance(body.get("metadata"), dict) else None
        try:
            exchange, peer = await peer_links.send_message(
                pid,
                content=str(body.get("content") or ""),
                from_bot=str(body.get("from_bot")).strip() if body.get("from_bot") else None,
                to_bot=str(body.get("to_bot")).strip() if body.get("to_bot") else None,
                dispatch=bool(body.get("dispatch", False)),
                metadata=meta,
            )
        except KeyError:
            return web.json_response({"ok": False, "error": "Peer not found."}, status=404)
        except PermissionError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=409)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        _emit("peer.exchange", {"exchange": exchange})
        ok = exchange["status"] != "failed"
        return web.json_response({"ok": ok, "exchange": exchange, "peer": peer}, status=200 if ok else 502)

    async def list_all_exchanges(request: web.Request) -> web.Response:
        denied = _require_owner(request)
        if denied is not None:
            return denied
        peer_id = str(request.query.get("peer_id") or "").strip() or None
        direction = str(request.query.get("direction") or "").strip() or None
        try:
            limit = int(request.query.get("limit") or "50")
        except ValueError:
            limit = 50
        exchanges = peer_links.list_exchanges(peer_id=peer_id, direction=direction, limit=limit)
        return web.json_response({"ok": True, "exchanges": exchanges, "count": len(exchanges)})

    async def list_peer_exchanges(request: web.Request) -> web.Response:
        denied = _require_owner(request)
        if denied is not None:
            return denied
        pid = request.match_info["peer_id"]
        if peer_links.get_peer(pid) is None:
            return web.json_response({"ok": False, "error": "Peer not found."}, status=404)
        direction = str(request.query.get("direction") or "").strip() or None
        try:
            limit = int(request.query.get("limit") or "50")
        except ValueError:
            limit = 50
        exchanges = peer_links.list_exchanges(peer_id=pid, direction=direction, limit=limit)
        return web.json_response({"ok": True, "exchanges": exchanges, "count": len(exchanges)})

    async def inbound_peer_message(request: web.Request) -> web.Response:
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        peer_id = (request.headers.get("X-Jaeger-Peer-Id") or str(body.get("peer_id") or "")).strip()
        token = _extract_bearer(request)
        if not peer_id or not token:
            return web.json_response({"ok": False, "error": "Missing peer credentials."}, status=401)
        peer, auth_err = peer_links.authenticate_inbound(peer_id, token)
        if auth_err == "unauthorized" or peer is None:
            return web.json_response({"ok": False, "error": "Invalid peer credentials."}, status=401)
        if auth_err == "peer_disabled":
            return web.json_response({"ok": False, "error": "Peer link is disabled."}, status=403)

        content = str(body.get("content") or "").strip()
        if not content:
            return web.json_response({"ok": False, "error": "Message content is required."}, status=400)
        from_bot = str(body.get("from_bot") or peer["remote_bot_id"] or "jaeger").strip()
        to_bot = str(body.get("to_bot") or peer["local_bot_id"] or "jaeger").strip()
        dispatch = bool(body.get("dispatch", False))
        meta = body.get("metadata") if isinstance(body.get("metadata"), dict) else {}

        # Fail-closed loop guard on external peer ingress (prevents unbounded ping-pong echoes)
        max_hops = 6
        hop_candidates: list[int] = []
        raw_hdr_hops = request.headers.get("X-Jaeger-Peer-Hops")
        for src_name, raw_val in (
            ("X-Jaeger-Peer-Hops", raw_hdr_hops),
            ("body.hop_count", body.get("hop_count")),
            ("metadata.hop_count", meta.get("hop_count")),
        ):
            if raw_val is None or raw_val == "":
                continue
            if isinstance(raw_val, bool):
                return web.json_response({"ok": False, "error": f"Invalid {src_name}."}, status=400)
            try:
                parsed_hop = int(raw_val)
            except (TypeError, ValueError):
                return web.json_response({"ok": False, "error": f"Invalid {src_name}."}, status=400)
            if parsed_hop < 0:
                return web.json_response({"ok": False, "error": f"Negative {src_name} is not allowed."}, status=400)
            hop_candidates.append(parsed_hop)
        hop_count = max(hop_candidates) if hop_candidates else 0
        if hop_count > max_hops:
            return web.json_response(
                {"ok": False, "error": "peer_loop_detected", "detail": f"Peer hop count {hop_count} exceeded max_hops={max_hops}."},
                status=409,
            )

        if dispatch and governor_estop_active(governor):
            return web.json_response(
                {"ok": False, "error": "estop_active", "detail": "Peer turn dispatch is paused while Emergency Stop is active."},
                status=409,
            )

        session_id: str | None = None
        run_id: str | None = None
        status = "received"

        if store is not None:
            try:
                store.agent_session()
                store.append_message(
                    AGENT_SESSION_ID,
                    "assistant",
                    f"[peer:{peer['name']}/{from_bot} -> {to_bot}] {content}",
                    metadata={
                        "source": "lan_peer",
                        "peer_id": peer_id,
                        "peer_name": peer["name"],
                        "from_bot": from_bot,
                        "to_bot": to_bot,
                    },
                )
            except Exception:
                logger.debug("handled exception in routes_peers", exc_info=True)
                pass

        if dispatch and coordinator is not None and store is not None:
            target_sid = f"sess_peer_{peer_id}"
            try:
                if store.get_session(target_sid) is None:
                    store.create_session(title=f"Peer · {peer['name']}", session_id=target_sid)
                prompt = f"[LAN Peer message from {peer['name']} ({from_bot} -> {to_bot}) | hop={hop_count}/{max_hops}]\n\n{content}"
                sub = coordinator.submit(target_sid, prompt)
                session_id = target_sid
                if isinstance(sub, tuple) and sub:
                    run_id = str(sub[0] or "") or None
                else:
                    run_id = (
                        str(getattr(sub, "request_id", None) or (sub.get("request_id") if isinstance(sub, dict) else ""))
                        or None
                    )
            except Exception:
                logger.debug("handled exception in routes_peers", exc_info=True)
                pass

        exchange = peer_links.record_exchange(
            peer_id=peer_id,
            direction="inbound",
            from_bot=from_bot,
            to_bot=to_bot,
            content=content,
            session_id=session_id,
            run_id=run_id,
            status=status,
            metadata={"dispatch": dispatch, "peer_name": peer["name"], **meta},
        )
        _emit("peer.exchange", {"exchange": exchange})
        return web.json_response(
            {"ok": True, "exchange": exchange, "session_id": session_id, "run_id": run_id},
            status=201,
        )

    app.router.add_get("/v1/peers", list_peers)
    app.router.add_post("/v1/peers", create_peer)
    app.router.add_get("/v1/peers/exchanges", list_all_exchanges)
    app.router.add_post("/v1/peers/inbound", inbound_peer_message)
    app.router.add_get("/v1/peers/{peer_id}", get_peer)
    app.router.add_patch("/v1/peers/{peer_id}", patch_peer)
    app.router.add_delete("/v1/peers/{peer_id}", delete_peer)
    app.router.add_post("/v1/peers/{peer_id}/rotate-token", rotate_peer_token)
    app.router.add_post("/v1/peers/{peer_id}/ping", ping_peer)
    app.router.add_post("/v1/peers/{peer_id}/message", send_peer_message)
    app.router.add_get("/v1/peers/{peer_id}/exchanges", list_peer_exchanges)


__all__ = ["PEER_LINKS_KEY", "register_peer_routes"]
