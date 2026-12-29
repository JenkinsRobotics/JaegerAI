"""Modular aiohttp routes for Bot Routines, Follow-Ups, Bot Exchanges, Live Pages, Sync Badges & Provider Rests."""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import asyncio
from collections.abc import Mapping
from functools import wraps
import inspect
import json
from typing import Any

from aiohttp import web
from jaeger_orchestration import RoutineError, collapse_consecutive_exchanges
from jaeger_orchestration.routines import EVENT_SOURCE_CATALOG

from .live_pages import LivePageStore
from .routes_helpers import (
    emit_global,
    governor_estop_active,
    has_owner_access,
    optional_json_body,
    strict_json_object,
)


def _err_resp(exc: Exception) -> web.Response:
    if isinstance(exc, RoutineError):
        return web.json_response({"ok": False, "code": exc.code, "error": str(exc)}, status=exc.status)
    return web.json_response({"ok": False, "error": str(exc)}, status=400)


def register_grokbot_routes(
    app: web.Application,
    *,
    grokbot_team: Mapping[str, Any] | None = None,
    global_bus: Any = None,
    governor: Any = None,
) -> None:
    """Register `/v1/routines*`, `/v1/follow-ups*`, `/v1/bots/*/exchanges/*`, `/v1/pages*`, `/v1/sync/*`."""
    ctx = dict(grokbot_team or {})
    routines = ctx.get("routines")
    follow_ups = ctx.get("follow_ups")
    bot_exchanges = ctx.get("bot_exchanges")
    live_pages = ctx.get("live_pages")
    provider_rests = ctx.get("provider_rests")
    webhook_trigger = ctx.get("trigger_routine_webhook")
    webhook_rotator = ctx.get("rotate_routine_webhook_token")
    event_activator = ctx.get("activate_event_routines")
    routine_runner = ctx.get("run_routine_now")
    bot_messenger = ctx.get("send_async_bot_message")
    _roster = ctx.get("roster") or getattr(ctx.get("agent_runtime"), "bot_roster", None)
    if _roster is not None:
        from .routes_helpers import BOT_ROSTER_KEY
        app[BOT_ROSTER_KEY] = _roster

    # These stores hold private work, including messages, revision history
    # and bot badges. Webhooks retain their separate per-routine token.
    def owner_required(handler):
        @wraps(handler)
        async def checked(request: web.Request) -> web.Response:
            if not has_owner_access(request):
                return web.json_response({"ok": False, "error": "Owner authentication required"}, status=403)
            return await handler(request)

        return checked

    @owner_required
    async def agent_workspace(request: web.Request) -> web.Response:
        from .specialist_workspace import workspace

        runtime = ctx.get('agent_runtime')
        roster = getattr(runtime, 'bot_roster', None)
        if roster is None:
            raise web.HTTPServiceUnavailable()
        patch = None
        if request.method == 'POST':
            patch = await strict_json_object(request)
            if isinstance(patch, web.Response):
                return patch
        try:
            agent = await asyncio.to_thread(roster.resolve, request.match_info['bot_id'])
            if agent is None or agent.kind != 'agent':
                raise web.HTTPNotFound()
            result = await asyncio.to_thread(workspace, runtime.state_dir, agent, patch)
            return web.json_response(result, headers={'Cache-Control': 'no-store'})
        except ValueError as exc:
            return _err_resp(exc)

    app.router.add_get('/v1/bots/{bot_id}/workspace', agent_workspace)
    app.router.add_post('/v1/bots/{bot_id}/workspace', agent_workspace)

    # ── Per-Bot Routines + Progress Notes ────────────────────────────────────
    @owner_required
    async def list_routines_route(request: web.Request) -> web.Response:
        if routines is None:
            return web.json_response({"ok": False, "error": "Routines store unavailable"}, status=503)
        bot_id = (request.query.get("bot_id") or "").strip() or None
        enabled_only = (request.query.get("enabled_only") or "").strip().lower() in ("1", "true", "yes")
        items = [r.to_dict() for r in routines.list_routines(bot_id=bot_id, enabled_only=enabled_only)]
        return web.json_response({"ok": True, "routines": items, "count": len(items)})

    @owner_required
    async def save_routine_route(request: web.Request) -> web.Response:
        if routines is None:
            return web.json_response({"ok": False, "error": "Routines store unavailable"}, status=503)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            if "enabled" in body and not isinstance(body["enabled"], bool):
                return web.json_response({"ok": False, "error": "enabled must be a boolean"}, status=400)
            # The store upserts full definitions. Only an omitted ID means create.
            if "routine_id" in body:
                rid = body["routine_id"]
                if not isinstance(rid, str) or not rid.strip():
                    return web.json_response({"ok": False, "error": "Invalid routine_id"}, status=400)
                existing = routines.get(rid)
                if existing is None:
                    return web.json_response({"ok": False, "error": "Routine not found"}, status=404)
                if str(body.get("bot_id", existing.bot_id)).strip().lower() != existing.bot_id:
                    return web.json_response({"ok": False, "error": "Routine bot mismatch"}, status=403)
                body = {**existing.to_dict(), **body}
            r = routines.save_routine(
                bot_id=str(body.get("bot_id") or "chief"),
                name=str(body.get("name") or ""),
                instruction=str(body.get("instruction") or ""),
                trigger_type=str(body.get("trigger_type") or "cron"),
                cron_expr=str(body.get("cron_expr") or ""),
                interval_s=body.get("interval_s"),
                timezone=str(body.get("timezone") or "local"),
                deliver_to=str(body.get("deliver_to") or "bot_dm"),
                delivery_channel=str(body.get("delivery_channel") or ""),
                delivery_recipient=str(body.get("delivery_recipient") or ""),
                folder=str(body.get("folder") or ""),
                event_source=str(body.get("event_source") or ""),
                event_filter=str(body.get("event_filter") or ""),
                timeout_s=float(body.get("timeout_s") or 900.0),
                enabled=body.get("enabled", False),
                routine_id=str(body.get("routine_id") or ""),
                paused_until=body.get("paused_until"),
                expires_at=body.get("expires_at"),
                max_runs=body.get("max_runs"),
                active_hours=str(body.get("active_hours") or ""),
                active_days=str(body.get("active_days") or ""),
                cooldown_s=body.get("cooldown_s"),
            )
            emit_global(global_bus, "routine.updated", {"routine_id": r.routine_id, "bot_id": r.bot_id})
            return web.json_response(
                {"ok": True, "routine": r.to_dict(include_secret=(r.trigger_type == "webhook"))},
                status=201,
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            return _err_resp(exc)

    @owner_required
    async def list_event_sources_route(request: web.Request) -> web.Response:
        sources = [dict(item) for item in EVENT_SOURCE_CATALOG]
        return web.json_response({"ok": True, "sources": sources, "count": len(sources)})

    @owner_required
    async def patch_routine_route(request: web.Request) -> web.Response:
        if routines is None:
            return web.json_response({"ok": False, "error": "Routines store unavailable"}, status=503)
        rid = request.match_info["routine_id"]
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            bot_id = str(body.get("bot_id") or "")
            if body.get("resume") is True:
                r = routines.resume_routine(
                    rid,
                    clear_expiry=bool(body.get("clear_expiry", False)),
                    bot_id=bot_id,
                )
                emit_global(global_bus, "routine.updated", {"routine_id": r.routine_id, "enabled": r.enabled})
                return web.json_response({"ok": True, "routine": r.to_dict()})
            if "pause_for_s" in body:
                r = routines.pause_routine(rid, duration_s=float(body["pause_for_s"]), bot_id=bot_id)
                emit_global(global_bus, "routine.updated", {"routine_id": r.routine_id, "paused_until": r.paused_until})
                return web.json_response({"ok": True, "routine": r.to_dict()})
            control_keys = (
                "enabled",
                "paused_until",
                "expires_at",
                "max_runs",
                "active_hours",
                "active_days",
                "cooldown_s",
                "event_source",
                "event_filter",
            )
            if not any(k in body for k in control_keys):
                return web.json_response(
                    {"ok": False, "error": "At least one routine control field is required"},
                    status=400,
                )
            if "enabled" in body and not isinstance(body["enabled"], bool):
                return web.json_response({"ok": False, "error": "enabled must be a boolean"}, status=400)
            kwargs: dict[str, Any] = {"bot_id": bot_id}
            if "enabled" in body:
                kwargs["enabled"] = body["enabled"]
            for key in control_keys[1:]:
                if key in body:
                    kwargs[key] = body[key]
            r = routines.update_controls(rid, **kwargs)
            emit_global(global_bus, "routine.updated", {"routine_id": r.routine_id, "enabled": r.enabled})
            return web.json_response({"ok": True, "routine": r.to_dict()})
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            return _err_resp(exc)

    @owner_required
    async def pause_routine_route(request: web.Request) -> web.Response:
        if routines is None:
            return web.json_response({"ok": False, "error": "Routines store unavailable"}, status=503)
        rid = request.match_info["routine_id"]
        body = await optional_json_body(request)
        try:
            dur = body.get("duration_s")
            until = body.get("paused_until")
            r = routines.pause_routine(
                rid,
                duration_s=float(dur) if dur is not None else None,
                paused_until=float(until) if until is not None else None,
                bot_id=str(body.get("bot_id") or ""),
            )
            emit_global(
                global_bus,
                "routine.updated",
                {"routine_id": r.routine_id, "enabled": r.enabled, "paused_until": r.paused_until},
            )
            return web.json_response({"ok": True, "routine": r.to_dict()})
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            return _err_resp(exc)

    @owner_required
    async def resume_routine_route(request: web.Request) -> web.Response:
        if routines is None:
            return web.json_response({"ok": False, "error": "Routines store unavailable"}, status=503)
        rid = request.match_info["routine_id"]
        body = await optional_json_body(request)
        try:
            r = routines.resume_routine(
                rid,
                clear_expiry=bool(body.get("clear_expiry", False)),
                bot_id=str(body.get("bot_id") or ""),
            )
            emit_global(global_bus, "routine.updated", {"routine_id": r.routine_id, "enabled": r.enabled})
            return web.json_response({"ok": True, "routine": r.to_dict()})
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            return _err_resp(exc)

    @owner_required
    async def delete_routine_route(request: web.Request) -> web.Response:
        if routines is None:
            return web.json_response({"ok": False, "error": "Routines store unavailable"}, status=503)
        rid = request.match_info["routine_id"]
        try:
            deleted = routines.delete_routine(rid, bot_id=(request.query.get("bot_id") or "").strip())
            if not deleted:
                return web.json_response({"ok": False, "error": "Routine not found"}, status=404)
            emit_global(global_bus, "routine.deleted", {"routine_id": rid})
            return web.json_response({"ok": True, "deleted": True, "routine_id": rid})
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            return _err_resp(exc)

    @owner_required
    async def progress_route(request: web.Request) -> web.Response:
        if routines is None:
            return web.json_response({"ok": False, "error": "Routines store unavailable"}, status=503)
        rid = request.match_info["routine_id"]
        try:
            if request.method == "GET":
                r = routines.get(rid)
                if r is None:
                    return web.json_response({"ok": False, "error": "Routine not found"}, status=404)
                return web.json_response({"ok": True, "routine_id": rid, "bot_id": r.bot_id, "content": r.progress_note})
            body = await strict_json_object(request)
            if isinstance(body, web.Response):
                return body
            r = routines.get(rid)
            if r is None:
                return web.json_response({"ok": False, "error": "Routine not found"}, status=404)
            bid = str(body.get("bot_id") or r.bot_id)
            res = routines.save_progress(rid, bot_id=bid, content=str(body.get("content") or ""))
            return web.json_response(res)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            return _err_resp(exc)

    async def webhook_route(request: web.Request) -> web.Response:
        if webhook_trigger is None:
            return web.json_response({"ok": False, "error": "Webhook trigger unavailable"}, status=503)
        if governor_estop_active(governor):
            return web.json_response(
                {"ok": False, "error": "estop_active", "detail": "Routine execution is paused while Emergency Stop is active."},
                status=409,
            )
        rid = request.match_info["routine_id"]
        auth_hdr = (request.headers.get("Authorization") or "").strip()
        bearer = auth_hdr[7:].strip() if auth_hdr.lower().startswith("bearer ") else ""
        token = (request.headers.get("X-Routine-Token") or bearer or request.query.get("token") or "").strip()
        signature = (
            request.headers.get("X-Jaeger-Signature-256")
            or request.headers.get("X-Hub-Signature-256")
            or ""
        ).strip()
        raw_body = await request.read()
        payload: dict[str, Any] = {}
        if raw_body.strip():
            try:
                parsed = json.loads(raw_body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return web.json_response({"ok": False, "error": "Invalid JSON body"}, status=400)
            if isinstance(parsed, Mapping):
                payload = dict(parsed)
            else:
                return web.json_response({"ok": False, "error": "JSON body must be an object"}, status=400)
        try:
            params = inspect.signature(webhook_trigger).parameters
            accepts_sig = any(
                p.kind == inspect.Parameter.VAR_KEYWORD or name in ("raw_body", "signature")
                for name, p in params.items()
            )
            if accepts_sig:
                res = await asyncio.to_thread(
                    webhook_trigger, rid, token, payload, raw_body=raw_body, signature=signature
                )
            else:
                res = await asyncio.to_thread(webhook_trigger, rid, token, payload)
            return web.json_response(res)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            return _err_resp(exc)

    @owner_required
    async def rotate_webhook_token_route(request: web.Request) -> web.Response:
        rid = request.match_info["routine_id"]
        try:
            if webhook_rotator is not None:
                res = await asyncio.to_thread(webhook_rotator, rid)
                return web.json_response(res)
            if routines is None:
                return web.json_response({"ok": False, "error": "Routines store unavailable"}, status=503)
            r = routines.rotate_webhook_token(rid)
            return web.json_response({"ok": True, "routine": r.to_dict(include_secret=True)})
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            return _err_resp(exc)

    @owner_required
    async def activate_event_route(request: web.Request) -> web.Response:
        if event_activator is None:
            return web.json_response({"ok": False, "error": "Event activation unavailable"}, status=503)
        if governor_estop_active(governor):
            return web.json_response(
                {"ok": False, "error": "estop_active", "detail": "Routine execution is paused while Emergency Stop is active."},
                status=409,
            )
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        event_source = str(body.get("event_source") or "").strip()
        event_type = str(body.get("event_type") or "").strip()
        raw_payload = body.get("payload")
        if raw_payload is not None and not isinstance(raw_payload, Mapping):
            return web.json_response({"ok": False, "error": "payload must be a JSON object"}, status=400)
        dry_run = bool(body.get("dry_run", False))
        try:
            res = await asyncio.to_thread(
                event_activator,
                event_source,
                event_type=event_type,
                payload=dict(raw_payload) if isinstance(raw_payload, Mapping) else {},
                dry_run=dry_run,
            )
            return web.json_response(res)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            return _err_resp(exc)

    @owner_required
    async def run_routine_now_route(request: web.Request) -> web.Response:
        if routine_runner is None:
            return web.json_response({"ok": False, "error": "Routine runner unavailable"}, status=503)
        if governor_estop_active(governor):
            return web.json_response(
                {"ok": False, "error": "estop_active", "detail": "Routine execution is paused while Emergency Stop is active."},
                status=409,
            )
        rid = request.match_info["routine_id"]
        payload = await optional_json_body(request)
        try:
            res = await asyncio.to_thread(routine_runner, rid, payload)
            return web.json_response(res)
        except Exception as exc:  # noqa: BLE001
            logger.debug("handled exception in routes_grokbot", exc_info=True)
            return _err_resp(exc)

    # ── Follow-Ups ───────────────────────────────────────────────────────────
    @owner_required
    async def list_follow_ups_route(request: web.Request) -> web.Response:
        if follow_ups is None:
            return web.json_response({"ok": False, "error": "Follow-up store unavailable"}, status=503)
        bot_id = (request.query.get("bot_id") or "").strip() or None
        items = [f.to_dict() for f in follow_ups.list_pending(bot_id=bot_id)]
        return web.json_response({"ok": True, "follow_ups": items, "count": len(items)})

    @owner_required
    async def create_follow_up_route(request: web.Request) -> web.Response:
        if follow_ups is None:
            return web.json_response({"ok": False, "error": "Follow-up store unavailable"}, status=503)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            item = follow_ups.schedule(
                bot_id=str(body.get("bot_id") or "chief"),
                minutes=float(body.get("minutes") or 10.0),
                note=str(body.get("note") or ""),
                chain=int(body.get("chain") or 0),
            )
            return web.json_response({"ok": True, "follow_up": item.to_dict()}, status=201)
        except Exception as exc:  # noqa: BLE001
            logger.debug("handled exception in routes_grokbot", exc_info=True)
            return _err_resp(exc)

    @owner_required
    async def cancel_follow_up_route(request: web.Request) -> web.Response:
        if follow_ups is None:
            return web.json_response({"ok": False, "error": "Follow-up store unavailable"}, status=503)
        fid = request.match_info["follow_up_id"]
        cancelled = follow_ups.cancel(fid)
        if not cancelled:
            return web.json_response({"ok": False, "error": "Pending follow-up not found"}, status=404)
        return web.json_response({"ok": True, "cancelled": True, "follow_up_id": fid})

    # ── Async Bot-to-Bot Exchanges ───────────────────────────────────────────
    def _bot_created_since(request: web.Request, *bot_ids: str) -> float | None:
        roster = (
            ctx.get("bot_roster")
            or getattr(ctx.get("agent_runtime"), "bot_roster", None)
            or getattr(request.app.get("runtime"), "bot_roster", None)
        )
        if roster is None:
            return None
        epochs: list[float] = []
        for bid in bot_ids:
            bot = roster.get(bid)
            ts = float(getattr(bot, "created_at", 0.0) or 0.0) if bot is not None else 0.0
            if ts > 0.0:
                epochs.append(ts)
        return max(epochs) if epochs else None

    @owner_required
    async def agent_history_route(request: web.Request) -> web.Response:
        if bot_exchanges is None:
            return web.json_response({"ok": False, "error": "Bot exchange store unavailable"}, status=503)
        bot_id = request.match_info["bot_id"]
        since = _bot_created_since(request, bot_id)
        rows = bot_exchanges.agent_history(bot_id, since=since)
        return web.json_response({"ok": True, "exchanges": rows}, headers={"Cache-Control": "no-store"})

    @owner_required
    async def pair_exchanges_route(request: web.Request) -> web.Response:
        if bot_exchanges is None:
            return web.json_response({"ok": False, "error": "Bot exchange store unavailable"}, status=503)
        bot_a = request.match_info["bot_id"]
        bot_b = request.match_info["peer_id"]
        limit = int(request.query.get("limit") or "100")
        since = _bot_created_since(request, bot_a, bot_b)
        rows = bot_exchanges.pair_conversation(bot_a, bot_b, limit=limit, since=since)
        collapsed = collapse_consecutive_exchanges(bot_a, rows)
        return web.json_response({"ok": True, "exchanges": rows, "collapsed": collapsed, "count": len(rows)})

    @owner_required
    async def message_bot_route(request: web.Request) -> web.Response:
        if bot_messenger is None:
            return web.json_response({"ok": False, "error": "Bot messaging unavailable"}, status=503)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            raw_chain = body.get("hop_chain")
            msg_kwargs: dict[str, Any] = {
                "source_bot_id": str(body.get("source_bot_id") or body.get("from_bot") or "chief"),
                "target_bot_id": str(body.get("target_bot_id") or body.get("to_bot") or ""),
                "text": str(body.get("text") or ""),
                "hops": int(body.get("hops") or 0),
                "hop_chain": raw_chain if isinstance(raw_chain, list) else None,
                "max_hops": int(body["max_hops"]) if body.get("max_hops") is not None else None,
                "dispatch": bool(body.get("dispatch", True)),
                "wait": bool(body.get("wait", False)),
            }
            if body.get("origin_session"):
                msg_kwargs["origin_session"] = str(body["origin_session"])
            if body.get("chain_id"):
                msg_kwargs["chain_id"] = str(body["chain_id"])
            if "priority" in body:
                msg_kwargs["priority"] = body["priority"]
            reply_ref = str(body.get("reply_to_exchange_id") or body.get("replying_to") or "").strip()
            if reply_ref:
                msg_kwargs["reply_to_exchange_id"] = reply_ref
            res = await asyncio.to_thread(bot_messenger, **msg_kwargs)
            return web.json_response(res, status=201)
        except Exception as exc:  # noqa: BLE001
            logger.debug("handled exception in routes_grokbot", exc_info=True)
            return _err_resp(exc)

    # ── Live Pages (Versioned Markdown / Sandboxed HTML) ─────────────────────
    @owner_required
    async def list_pages_route(request: web.Request) -> web.Response:
        if live_pages is None:
            return web.json_response({"ok": False, "error": "Live Pages unavailable"}, status=503)
        bot_id = (request.query.get("bot_id") or "").strip() or None
        limit = int(request.query.get("limit") or "50")
        pages = [p.to_dict() for p in live_pages.list_pages(bot_id=bot_id, limit=limit)]
        return web.json_response({"ok": True, "pages": pages, "count": len(pages)})

    @owner_required
    async def upsert_page_route(request: web.Request) -> web.Response:
        if live_pages is None:
            return web.json_response({"ok": False, "error": "Live Pages unavailable"}, status=503)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            page = live_pages.upsert_page(
                title=str(body.get("title") or ""),
                content=str(body.get("content") or ""),
                slug=str(body.get("slug") or ""),
                bot_id=str(body.get("bot_id") or "chief"),
                fmt=str(body.get("format") or body.get("fmt") or "markdown"),
                summary=str(body.get("summary") or ""),
                pinned=body.get("pinned") if "pinned" in body else None,
            )
            emit_global(global_bus, "page.updated", {"page_id": page.page_id, "slug": page.slug, "bot_id": page.bot_id})
            return web.json_response({"ok": True, "page": page.to_dict()}, status=201)
        except Exception as exc:  # noqa: BLE001
            logger.debug("handled exception in routes_grokbot", exc_info=True)
            return _err_resp(exc)

    @owner_required
    async def get_page_route(request: web.Request) -> web.Response:
        if live_pages is None:
            return web.json_response({"ok": False, "error": "Live Pages unavailable"}, status=503)
        page = live_pages.get(request.match_info["slug"])
        if page is None:
            return web.json_response({"ok": False, "error": "Page not found"}, status=404)
        return web.json_response({"ok": True, "page": page.to_dict()})

    @owner_required
    async def delete_page_route(request: web.Request) -> web.Response:
        if live_pages is None:
            return web.json_response({"ok": False, "error": "Live Pages unavailable"}, status=503)
        slug = request.match_info["slug"]
        if not live_pages.delete_page(slug):
            return web.json_response({"ok": False, "error": "Page not found"}, status=404)
        emit_global(global_bus, "page.deleted", {"slug": slug})
        return web.json_response({"ok": True, "deleted": True, "slug": slug})

    @owner_required
    async def render_page_route(request: web.Request) -> web.Response:
        if live_pages is None:
            return web.json_response({"ok": False, "error": "Live Pages unavailable"}, status=503)
        page = live_pages.get(request.match_info["slug"])
        if page is None:
            return web.Response(text="Page not found", status=404)
        ctype = "text/html" if page.format == "html" else "text/markdown"
        return web.Response(text=page.content, content_type=ctype, headers=LivePageStore.safe_render_headers())

    @owner_required
    async def page_revisions_route(request: web.Request) -> web.Response:
        if live_pages is None:
            return web.json_response({"ok": False, "error": "Live Pages unavailable"}, status=503)
        page = live_pages.get(request.match_info["slug"])
        if page is None:
            return web.json_response({"ok": False, "error": "Page not found"}, status=404)
        revs = live_pages.list_revisions(page.page_id)
        return web.json_response({"ok": True, "page_id": page.page_id, "slug": page.slug, "revisions": revs})

    # ── Monotonic Rev Sync Badges & Shared Provider Rests ────────────────────
    @owner_required
    async def sync_badges_route(_request: web.Request) -> web.Response:
        if global_bus is None:
            return web.json_response({"ok": True, "rev": 0, "badges": {}})
        return web.json_response({"ok": True, "rev": global_bus.latest_seq(), "badges": global_bus.all_badges()})

    @owner_required
    async def sync_read_route(request: web.Request) -> web.Response:
        if global_bus is None:
            return web.json_response({"ok": False, "error": "Global event bus unavailable"}, status=503)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        cid = str(body.get("chat_id") or "").strip()
        if not cid:
            return web.json_response({"ok": False, "error": "chat_id is required"}, status=400)
        rev = body.get("rev")
        badge = global_bus.mark_read(cid, rev=int(rev) if rev is not None else None)
        return web.json_response({"ok": True, "badge": badge})

    async def provider_rests_route(_request: web.Request) -> web.Response:
        rests = provider_rests.snapshot() if provider_rests is not None else []
        return web.json_response({"ok": True, "rests": rests, "count": len(rests)})

    app.router.add_get("/v1/routines", list_routines_route)
    app.router.add_get("/v1/routines/event-sources", list_event_sources_route)
    app.router.add_post("/v1/routines", save_routine_route)
    app.router.add_patch("/v1/routines/{routine_id}", patch_routine_route)
    app.router.add_post("/v1/routines/{routine_id}/pause", pause_routine_route)
    app.router.add_post("/v1/routines/{routine_id}/resume", resume_routine_route)
    app.router.add_delete("/v1/routines/{routine_id}", delete_routine_route)
    app.router.add_get("/v1/routines/{routine_id}/progress", progress_route)
    app.router.add_put("/v1/routines/{routine_id}/progress", progress_route)
    app.router.add_post("/v1/routines/{routine_id}/webhook", webhook_route)
    app.router.add_post("/v1/routines/{routine_id}/webhook/rotate", rotate_webhook_token_route)
    app.router.add_post("/v1/routines/{routine_id}/run", run_routine_now_route)
    app.router.add_post("/v1/events/activate", activate_event_route)
    app.router.add_get("/v1/follow-ups", list_follow_ups_route)
    app.router.add_post("/v1/follow-ups", create_follow_up_route)
    app.router.add_post("/v1/follow-ups/{follow_up_id}/cancel", cancel_follow_up_route)
    app.router.add_get("/v1/bots/{bot_id}/exchanges", agent_history_route)
    app.router.add_get("/v1/bots/{bot_id}/exchanges/{peer_id}", pair_exchanges_route)
    app.router.add_post("/v1/bots/message", message_bot_route)
    app.router.add_get("/v1/pages", list_pages_route)
    app.router.add_post("/v1/pages", upsert_page_route)
    app.router.add_get("/v1/pages/{slug}", get_page_route)
    app.router.add_delete("/v1/pages/{slug}", delete_page_route)
    app.router.add_get("/v1/pages/{slug}/render", render_page_route)
    app.router.add_get("/v1/pages/{slug}/revisions", page_revisions_route)
    app.router.add_get("/v1/sync/badges", sync_badges_route)
    app.router.add_post("/v1/sync/read", sync_read_route)
    app.router.add_get("/v1/models/rests", provider_rests_route)


__all__ = ["register_grokbot_routes"]
