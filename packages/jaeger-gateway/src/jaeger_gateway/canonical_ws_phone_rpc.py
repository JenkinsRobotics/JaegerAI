"""Phone-compatible JSON-RPC extension handlers for /v1/rpc/ws."""

from __future__ import annotations

import asyncio
from pathlib import Path
import logging
import time
import uuid

from typing import Any, Mapping

from aiohttp import web

from .contracts import (
    ContractValidationError,
)
from .compat.hermes.phone_protocol import (CHAT_READS, active_sessions, chat_read, model_options,
                             phone_probe, phone_result, post_rpc_push_event)
from .compat.hermes.phone_transport import PHONE_METHODS
from .compat.hermes.phone_api_state import PhoneBridgeState
from .compat.hermes.phone_ws_rpc_dispatch import (
    EXTENDED_PHONE_WS_METHODS,
    PHONE_BRIDGE_STATE_KEY,
    PHONE_EXECUTION_MODE_GETTER_KEY,
    PHONE_EXECUTION_MODE_SETTER_KEY,
    PHONE_INSTALL_ID_KEY,
    PHONE_MODEL_SELECTOR_KEY,
    PHONE_MODELS_PROVIDER_KEY,
    PHONE_RUNTIME_KEY,
    PHONE_ROUTING_PROVIDER_KEY,
    PHONE_ROUTING_UPDATER_KEY,
    PHONE_TOOLS_PROVIDER_KEY,
    PHONE_WORKSPACE_ROOT_KEY,
    dispatch_extended_phone_ws_rpc,
)

logger = logging.getLogger(__name__)


from .canonical_ws_authority import _now_ms

class _PhoneWsContext:
    """Closure state shared by the phone RPC and canonical WS helpers."""

    def __init__(self, **fields):
        self.__dict__.update(fields)


async def _resolve_phone_prompt_media_and_links(app: web.Application, params: dict[str, Any]) -> dict[str, Any]:
    """Resolve uploaded `attachment_id:` references and enrich public URLs in phone prompt.submit."""
    import base64
    from .link_context import enrich_prompt_with_links, extract_http_urls

    out = dict(params)
    images = list(out.get("images") or [])
    raw_atts = list(out.get("attachments") or [])
    pstate = app.get(PHONE_BRIDGE_STATE_KEY)
    ws_atts = (pstate.get_section("ws_attachments") or {}) if pstate is not None else {}
    kept_atts: list[dict[str, Any]] = []
    for att in raw_atts:
        if not isinstance(att, dict):
            continue
        raw_path = str(att.get("path") or "")
        if raw_path.startswith("attachment_id:"):
            att_id = raw_path.split(":", 1)[1].strip()
            rec = ws_atts.get(att_id)
            if isinstance(rec, dict) and rec.get("path"):
                fpath = Path(str(rec["path"]))
                if fpath.is_file():
                    raw_b = await asyncio.to_thread(fpath.read_bytes)
                    b64 = base64.b64encode(raw_b).decode("ascii")
                    mime = str(rec.get("mime_type") or att.get("mime_type") or "application/octet-stream")
                    if mime.lower().startswith("image/"):
                        images.append(f"data:{mime};base64,{b64}")
                    else:
                        kept_atts.append({"name": str(rec.get("name") or fpath.name), "mime_type": mime, "data_base64": b64})
            continue
        kept_atts.append(att)
    if images:
        out["images"] = images
    if kept_atts:
        out["attachments"] = kept_atts
    elif "attachments" in out:
        out.pop("attachments", None)
    prompt_str = str(out.get("prompt") or "")
    if prompt_str and extract_http_urls(prompt_str):
        out["prompt"] = await asyncio.to_thread(enrich_prompt_with_links, prompt_str)
    return out


def _session_effort_info(app: web.Application, session_id: str, active_model: str) -> dict[str, Any]:
    """Build Hermes-compatible reasoning/fast/approval fields for `session.resume` / `session.create`."""
    from jaeger_models import clamp_reasoning_effort, normalize_reasoning_effort

    state = app.get(PHONE_BRIDGE_STATE_KEY)
    rprov = app.get(PHONE_ROUTING_PROVIDER_KEY)
    em_get = app.get(PHONE_EXECUTION_MODE_GETTER_KEY)

    effort = None
    if state is not None and session_id:
        effort = (state.get_section("session_reasoning") or {}).get(session_id)
    if not effort and callable(rprov):
        try:
            snap = rprov() or {}
            routing = snap.get("routing") if isinstance(snap.get("routing"), dict) else snap
            if isinstance(routing, dict):
                effort = routing.get("reasoning_effort")
        except Exception:  # noqa: BLE001
            logger.debug("Could not read routing_effort in _session_effort_info", exc_info=True)
            effort = None
    if not effort and state is not None:
        effort = (state.get_section("config_overrides") or {}).get("reasoning_effort")
    norm_effort = normalize_reasoning_effort(effort, default="medium") or "medium"

    prov_slug, _, bare_model = str(active_model or "").partition(":")
    if not bare_model:
        prov_slug, bare_model = "", str(active_model or "")
    wire = "" if norm_effort == "none" else (clamp_reasoning_effort(norm_effort, provider=prov_slug, model=bare_model) or norm_effort)

    tier = None
    if state is not None and session_id:
        tier = (state.get_section("session_service_tier") or {}).get(session_id)
    if not tier and state is not None:
        tier = (state.get_section("config_overrides") or {}).get("service_tier")
    tier_val = str(tier or "").strip().lower()
    if tier_val == "normal":
        tier_val = ""
    is_fast = tier_val in ("fast", "priority", "ultrafast")

    approval_mode = None
    if callable(em_get):
        try:
            raw_exec = em_get()
            em = str(raw_exec.get("autonomy_mode") if isinstance(raw_exec, dict) else raw_exec or "").strip().lower()
            if em:
                approval_mode = "off" if em == "full_access" else ("manual" if em in ("ask_on_write", "supervised") else "smart")
        except Exception:  # noqa: BLE001
            logger.debug("Could not read execution mode in _session_effort_info", exc_info=True)
            approval_mode = None
    if not approval_mode and state is not None and session_id:
        approval_mode = (state.get_section("session_approval_mode") or {}).get(session_id)
    if not approval_mode and state is not None:
        approval_mode = (state.get_section("config_overrides") or {}).get("approval_mode")
    approval_val = str(approval_mode or "smart").strip().lower()
    return {
        "reasoning_effort": norm_effort,
        "reasoning_effort_wire": wire,
        "service_tier": tier_val,
        "fast": is_fast,
        "approval_mode": approval_val,
        "yolo": approval_val == "off",
    }


def _extract_group_send_text(params: Mapping[str, Any]) -> str:
    raw_payload = params.get("payload") if isinstance(params.get("payload"), Mapping) else {}
    return str(
        raw_payload.get("text")
        or raw_payload.get("content")
        or raw_payload.get("message")
        or params.get("text")
        or params.get("content")
        or params.get("message")
        or ""
    ).strip()


def _record_group_member_reply(
    state: Any,
    gid: str,
    reply_text: str,
    *,
    authority_gateway_id: str,
    member: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Append a Hermes-compatible `message.member` reply event into the group log & messages."""
    from .compat.hermes.phone_ws_rpc_groups_ops import _room_event
    from .compat.hermes.phone_ws_rpc_groups_relay import format_hermes_room

    text = str(reply_text or "").strip()
    if not text or state is None:
        return None
    groups = state.get_section("groups") or {}
    grp = groups.get(gid)
    if not isinstance(grp, dict):
        return None
    members = grp.get("members") or []
    chosen = dict(member) if isinstance(member, Mapping) else (dict(members[0]) if members and isinstance(members[0], Mapping) else {})
    profile = str(chosen.get("profile") or "default").strip() or "default"
    member_id = str(chosen.get("member_id") or profile).strip() or "jaeger"
    display_name = str(chosen.get("display_name") or ("Jaeger" if profile in ("default", "jaeger") else profile))
    now = time.time()
    next_seq = int(grp.get("latest_seq") or len(grp.get("messages") or [])) + 1
    msg = {
        "id": f"gmsg_{uuid.uuid4().hex[:8]}",
        "seq": next_seq,
        "sender": member_id,
        "text": text[:16384],
        "ts": now,
    }
    actor = {
        "kind": "member",
        "id": member_id,
        "profile": profile,
        "display_name": display_name,
    }
    ev = _room_event(
        gid,
        next_seq,
        "message.member",
        {"text": msg["text"], "message_id": msg["id"], "member_id": member_id, "profile": profile},
        actor=actor,
        authority_epoch=int(grp.get("authority_epoch") or 1),
    )
    updated = state.update_section(
        "groups",
        lambda s: {
            **s,
            gid: {
                **s[gid],
                "messages": [*(s[gid].get("messages") or [])[-199:], msg],
                "log": [*(s[gid].get("log") or [])[-499:], ev],
                "latest_seq": next_seq,
                "revision": int(s[gid].get("revision") or 1) + 1,
                "status": "idle",
                "updated_at": now,
            },
        },
    )
    return {
        "room_id": gid,
        "event": ev,
        "room": format_hermes_room(updated[gid], authority_gateway_id=authority_gateway_id),
    }


async def _relay_group_turn_reply(
    *,
    gid: str,
    group_sid: str,
    baseline_count: int,
    store: Any,
    state: Any,
    authority: Any,
    subscriptions: Any,
    authority_gateway_id: str,
    timeout_s: float = 120.0,
) -> None:
    """Wait for the assistant reply on `sess_group_<gid>`, persist `message.member`, and push `groups.changed`."""
    deadline = time.monotonic() + timeout_s
    reply_text = ""
    while time.monotonic() < deadline:
        try:
            rows = await asyncio.to_thread(store.list_messages, group_sid)
        except Exception:
            logger.debug("Stopped polling group session %s", group_sid, exc_info=True)
            break
        if isinstance(rows, list) and len(rows) > baseline_count:
            for row in reversed(rows[baseline_count:]):
                if isinstance(row, Mapping) and str(row.get("role") or "").lower() == "assistant":
                    candidate = str(row.get("content") or "").strip()
                    if candidate:
                        reply_text = candidate
                        break
            if reply_text:
                break
        await asyncio.sleep(0.25)
    if not reply_text:
        return
    recorded = _record_group_member_reply(state, gid, reply_text, authority_gateway_id=authority_gateway_id)
    if recorded is None or subscriptions is None:
        return
    try:
        await subscriptions.send({
            "jsonrpc": "2.0",
            "method": "event",
            "params": {
                "event": "groups.changed",
                "type": "groups.changed",
                "authority_epoch": getattr(authority, "authority_epoch", 1),
                "timestamp_ms": _now_ms(),
                "payload": {
                    "room_ids": [gid],
                    "room_id": gid,
                    "action": "message.member",
                    "event": recorded["event"],
                    "room": recorded["room"],
                },
            },
        })
    except Exception:
        logger.debug("Could not push groups.changed after member reply for %s", gid, exc_info=True)


_GROUP_RELAY_TASKS: set[asyncio.Task[Any]] = set()


def _dispatch_group_send_turn(
    ext: Mapping[str, Any],
    params: Mapping[str, Any],
    *,
    store: Any,
    authority: Any,
    caller: Any,
    pending: list[tuple[str, int]],
    state: Any = None,
    subscriptions: Any = None,
    authority_gateway_id: str = "jaeger-local",
) -> None:
    """Dispatch a `groups.send` message into its dedicated sanitized `sess_group_*` session and relay its reply."""
    if ext.get("replayed") or params.get("no_reply") or store is None:
        return
    gid = str(ext.get("room_id") or ext.get("group_id") or "").strip()
    user_text = _extract_group_send_text(params)
    if not gid or not user_text:
        return
    safe_gid = "".join(c if (c.isalnum() or c in "-_") else "_" for c in gid).strip("_") or "default"
    grp = ((state.get_section("groups") or {}).get(gid) if state is not None else None)
    linked_sid = str(grp.get("session_id") or "").strip() if isinstance(grp, Mapping) else ""
    group_sid = linked_sid if (linked_sid and not linked_sid.startswith("group:")) else f"sess_group_{safe_gid}"
    idem = str(params.get("idempotency_key") or params.get("event_id") or "").strip()
    input_id = f"grp_{safe_gid}_{idem[:32]}" if idem else f"grp_{uuid.uuid4().hex[:10]}"
    try:
        member_ids = [
            str(m.get("member_id") or m.get("profile") or "").strip()
            for m in ((grp.get("members") or ()) if isinstance(grp, Mapping) else ())
            if isinstance(m, Mapping) and str(m.get("member_id") or m.get("profile") or "").strip()
        ] or ["jaeger"]
        if hasattr(store, "get_session") and hasattr(store, "create_session") and store.get_session(group_sid) is None:
            store.create_session(
                title=str((grp.get("title") or grp.get("name") or f"Group · {gid}") if isinstance(grp, Mapping) else f"Group · {gid}"),
                session_id=group_sid,
                metadata={"kind": "group", "group_id": gid, "agent_ids": member_ids},
            )
        baseline_count = len(store.list_messages(group_sid) or []) if hasattr(store, "list_messages") else 0
        prompt_prefix = ""
        if isinstance(grp, Mapping):
            ctx = grp.get("context") if isinstance(grp.get("context"), Mapping) else {}
            purpose = str(ctx.get("purpose") or "").strip()
            notes = str(ctx.get("notes") or "").strip()
            if purpose or notes:
                bits = [b for b in (f"Purpose: {purpose}" if purpose else "", f"Notes: {notes}" if notes else "") if b]
                prompt_prefix = f"[Group {gid} | {' ; '.join(bits)}] "
        sub = authority.dispatch(
            "prompt.submit",
            {
                "input_id": input_id,
                "session_id": group_sid,
                "prompt": f"{prompt_prefix}{user_text}",
            },
            lambda s, c: pending.append((s, c)),
            caller=caller,
        )
        if isinstance(sub, Mapping) and sub.get("admitted") is False:
            logging.getLogger(__name__).warning(
                "groups.send prompt.submit refused for %s: %s",
                gid,
                sub.get("refusal_reason"),
            )
            return
        if state is not None and hasattr(store, "list_messages"):
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None
            if loop is not None:
                relay_task = loop.create_task(
                    _relay_group_turn_reply(
                        gid=gid,
                        group_sid=group_sid,
                        baseline_count=baseline_count,
                        store=store,
                        state=state,
                        authority=authority,
                        subscriptions=subscriptions,
                        authority_gateway_id=authority_gateway_id,
                    )
                )
                _GROUP_RELAY_TASKS.add(relay_task)
                relay_task.add_done_callback(_GROUP_RELAY_TASKS.discard)
    except Exception:
        logging.getLogger(__name__).warning("Could not dispatch group turn for %s", gid, exc_info=True)


async def _phone_model_options(listener, directory, caller, profile, params, phone_model, method, *, app=None):
    has_specialist = "phone:specialist" in caller.scopes
    inv = None
    if has_specialist and hasattr(listener, "model_inventory"):
        inv = await listener.model_inventory()
    elif caller.is_owner and app is not None:
        mprov = app.get(PHONE_MODELS_PROVIDER_KEY)
        if callable(mprov):
            inv = await asyncio.to_thread(mprov)
    if not isinstance(inv, dict) or not inv.get("models"):
        if not has_specialist:
            return model_options(phone_model())
        inv = inv if isinstance(inv, dict) else {}
    from .compat.hermes.phone_catalog import picker
    selected = phone_model()
    if params.get("session_id"):
        row = directory.require_session(caller, params["session_id"], profile)
        selected = (row.get("metadata") or {}).get("model") or selected
    if not selected or str(selected).strip().lower() == "default":
        selected = str(inv.get("active") or inv.get("selected_model") or "")
    include_unconfigured = bool(params.get("include_unconfigured"))
    picked = picker(inv, selected, include_unconfigured=include_unconfigured)
    if method == "models.list":
        from .compat.hermes.phone_catalog import listed_models
        return {**picked, "active": inv.get("active") or selected, "models": listed_models(inv)}
    return picked


def _phone_clarify_rpc(method, params, app, store, authority, caller, pending):
    if method == "clarify.lock":
        sid = str(params.get("session_id") or "")
        rid = str(params.get("request_id") or params.get("clarify_id") or "default")
        if not sid:
            raise ContractValidationError(4000, "session_id is required", field_path="session_id")
        locks = app.setdefault("_phone_clarify_locks", {})
        key = f"{sid}:{rid}"
        owner = str(getattr(caller, "actor_id", "") or "phone")
        existing = locks.get(key)
        if existing and existing != owner:
            raise ContractValidationError(4009, f"Clarify lock already held by {existing}")
        if params.get("unlock") is True:
            locks.pop(key, None)
            return {"ok": True, "locked": False, "session_id": sid, "request_id": rid}
        locks[key] = owner
        return {"ok": True, "locked": True, "session_id": sid, "request_id": rid, "owner": owner}
    sid = str(params.get("session_id") or "")
    rid = str(params.get("prompt_id") or params.get("request_id") or params.get("clarify_id") or "")
    (app.get("_phone_clarify_locks") or {}).pop(f"{sid}:{rid or 'default'}", None)
    row = store.clarifications.get(rid) if (store is not None and rid) else None
    if not sid and row is not None:
        sid = str(row.get("session_id") or "")
    raw_gen = params.get("execution_generation")
    gen = int(raw_gen) if isinstance(raw_gen, int) and raw_gen > 0 else int((row or {}).get("generation") or 1)
    raw_payload = params.get("payload")
    if isinstance(raw_payload, dict):
        resp_payload = dict(raw_payload)
    else:
        sel = params.get("selected_ids")
        selected_ids = [str(x) for x in sel if str(x).strip()] if isinstance(sel, (list, tuple)) else []
        text_ans = params.get("freeform_text")
        if text_ans is None:
            text_ans = params.get("response") if "response" in params else params.get("answer", "")
        if isinstance(text_ans, dict):
            selected_ids = [str(x) for x in (text_ans.get("selected_ids") or selected_ids) if str(x).strip()]
            text_ans = text_ans.get("freeform_text") or text_ans.get("text") or ""
        resp_payload = {"selected_ids": selected_ids, "freeform_text": str(text_ans or "")}
    return authority.dispatch(
        "request.respond",
        {"prompt_id": rid, "session_id": sid, "execution_generation": max(1, gen), "payload": resp_payload},
        lambda s, c: pending.append((s, c)),
        caller=caller,
    )


async def _phone_rpc(ctx, listener, device_id, method, params, caller, subscriptions, pending, profile):
    directory = ctx.directory
    authority = ctx.authority
    phone_model = ctx.phone_model
    phone_message_count = ctx.phone_message_count
    app = ctx.app
    specialist_methods = ctx.specialist_methods
    store = ctx.store
    if method == "session.list":
        listing = directory.listing(caller, profile, params)
        return phone_result(method, listing, hermes_wire=subscriptions.hermes_wire)
    if method == "client.capabilities":
        subscriptions.hermes_wire = True
        subscriptions.jaeger_extensions = params.get("jaeger_extensions") is True
    elif method == "client.hello" and not subscriptions.hermes_wire and "capabilities" not in (params if isinstance(params, dict) else {}):
        subscriptions.hermes_wire = False
    if method == "session.activate":
        act = authority.dispatch(
            "session.resume",
            dict(session_id=params.get("session_id"), include_messages=False, subscribe=True),
            lambda s, c: pending.append((s, c)),
            caller=caller,
        )
        act_model = (act.get("handle") or {}).get("model") or phone_model()
        resp = phone_result(
            "session.resume",
            act,
            model=phone_model(),
            hermes_wire=subscriptions.hermes_wire,
            effort_info=_session_effort_info(app, str((act.get("handle") or {}).get("session_id") or ""), act_model),
        )
        resp["info"]["profile"] = profile
        return resp
    if method == "approval.respond":
        return authority.dispatch("request.respond", params, lambda s, c: pending.append((s, c)), caller=caller)
    if method == "prompt.replace_queued":
        return authority.dispatch(
            "prompt.queue_replace",
            {
                "session_id": params.get("session_id"),
                "input_id": params.get("input_id") or params.get("queue_id") or "",
                "text": params.get("text") if "text" in params else params.get("prompt", ""),
            },
            lambda s, c: pending.append((s, c)),
            caller=caller,
        )
    if method in ("clarify.lock", "clarify.respond"):
        return _phone_clarify_rpc(method, params, app, store, authority, caller, pending)
    if method == "session.close":
        # The phone releases only its own subscription. A Mac can still be following the turn.
        return await subscriptions.detach(params.get("session_id"))
    if method in CHAT_READS:
        model = phone_model()
        if params.get("session_id") is not None or method not in {"commands.catalog", "config.get"}:
            snapshot = authority.dispatch("session.resume", dict(session_id=params.get("session_id"),
                                          include_messages=False, subscribe=False), lambda *_: None, caller=caller)
            model = snapshot["handle"].get("model") or model
        if method == "config.get" and params.get("key") == "provider" and "phone:specialist" in caller.scopes:
            from .compat.hermes.phone_catalog import picker, provider_config
            return provider_config(picker(await listener.model_inventory(), model))
        return chat_read(
            method,
            params,
            model,
            state=app.get(PHONE_BRIDGE_STATE_KEY),
            store=store,
            workspace_root=app.get(PHONE_WORKSPACE_ROOT_KEY),
            routing_provider=app.get(PHONE_ROUTING_PROVIDER_KEY),
            execution_mode_getter=app.get(PHONE_EXECUTION_MODE_GETTER_KEY),
        )
    if method in ("session.title", "session.archive"):
        from .compat.hermes.phone_mutations import mutate
        return mutate(directory, caller, method, params, profile)
    if method == "config.set":
        from .compat.hermes.phone_switch import switch_local
        res = switch_local(
            directory,
            caller,
            profile,
            params,
            await listener.model_inventory(),
            state=app.get(PHONE_BRIDGE_STATE_KEY),
            routing_provider=app.get(PHONE_ROUTING_PROVIDER_KEY),
            routing_updater=app.get(PHONE_ROUTING_UPDATER_KEY),
            model_selector=app.get(PHONE_MODEL_SELECTOR_KEY),
            execution_mode_getter=app.get(PHONE_EXECUTION_MODE_GETTER_KEY),
            execution_mode_setter=app.get(PHONE_EXECUTION_MODE_SETTER_KEY),
        )
        if isinstance(res, dict) and res.get("autonomy_mode"):
            from .routes_nexus_v1 import sync_approval_mode_from_autonomy

            sdir = Path(store.db_path).parent if getattr(store, "db_path", None) is not None else None
            sync_approval_mode_from_autonomy(app, sdir, str(res["autonomy_mode"]))
        push = post_rpc_push_event(method, res, params if isinstance(params, dict) else {})
        if push is not None:
            ev_name, ev_payload = push
            await subscriptions.send({
                "jsonrpc": "2.0",
                "method": "event",
                "params": {
                    "event": ev_name,
                    "type": ev_name,
                    "authority_epoch": authority.authority_epoch,
                    "timestamp_ms": _now_ms(),
                    "payload": ev_payload,
                },
            })
        return res
    if method in ("model.options", "models.list"):
        return await _phone_model_options(listener, directory, caller, profile, params, phone_model, method, app=app)
    if method == "session.active_list":
        listing = directory.listing(caller, profile, {"limit": 100, "include_hidden": True})
        return active_sessions(listing["sessions"], params.get("current_session_id"),
                               subscriptions.attached(), phone_model())
    if method == "profiles.list":
        include = params.get("include_sessions", True) not in (False, "false", "0")
        return await listener.profile_listing(device_id, include_sessions=include)
    if method in EXTENDED_PHONE_WS_METHODS:
        _pstate = app.get(PHONE_BRIDGE_STATE_KEY) or PhoneBridgeState()
        _ws_root = app.get(PHONE_WORKSPACE_ROOT_KEY) or Path.cwd()
        _tprov = app.get(PHONE_TOOLS_PROVIDER_KEY)
        _mprov = app.get(PHONE_MODELS_PROVIDER_KEY)
        ext = dispatch_extended_phone_ws_rpc(
            method,
            params,
            store=store,
            authority=authority,
            caller=caller,
            state=_pstate,
            workspace_root=_ws_root,
            tools_provider=_tprov if callable(_tprov) else None,
            models_provider=_mprov if callable(_mprov) else None,
            install_id=str(app.get(PHONE_INSTALL_ID_KEY) or getattr(listener, "install_id", "") or ""),
            runtime=app.get(PHONE_RUNTIME_KEY),
            subscribe=lambda s, c: pending.append((s, c)),
        )
        if ext is not None:
            if method == "groups.send" and isinstance(params, Mapping):
                _dispatch_group_send_turn(
                    ext,
                    params,
                    store=store,
                    authority=authority,
                    caller=caller,
                    pending=pending,
                    state=_pstate,
                    subscriptions=subscriptions,
                    authority_gateway_id=str(app.get(PHONE_INSTALL_ID_KEY) or getattr(listener, "install_id", "") or "jaeger-local"),
                )
            push = post_rpc_push_event(method, ext, params if isinstance(params, dict) else {})
            if push is not None:
                ev_name, ev_payload = push
                await subscriptions.send({
                    "jsonrpc": "2.0",
                    "method": "event",
                    "params": {
                        "event": ev_name,
                        "type": ev_name,
                        "authority_epoch": authority.authority_epoch,
                        "timestamp_ms": _now_ms(),
                        "payload": ev_payload,
                    },
                })
            return ext
    result = phone_probe(method)
    if result is not None:
        return result
    if method in ("prompt.stop", "prompt.steer") and isinstance(params, Mapping) and not params.get("execution_generation"):
        from .compat.hermes.phone_prompt_truncation import dispatch_phone_prompt_control

        return dispatch_phone_prompt_control(authority, caller, method, params, pending)
    trunc_fields: dict[str, Any] = {}
    if method == "prompt.submit" and isinstance(params, dict):
        params = dict(params)
        trunc_spec = params.pop("_phone_truncation", None)
        if isinstance(trunc_spec, Mapping):
            from .compat.hermes.phone_prompt_truncation import apply_phone_prompt_truncation

            trunc_fields = await asyncio.to_thread(
                apply_phone_prompt_truncation,
                store,
                authority._coordinator,  # noqa: SLF001
                str(params.get("session_id") or ""),
                trunc_spec,
            )
        params = await _resolve_phone_prompt_media_and_links(app, params)
    result = authority.dispatch(method, params, lambda s, c: pending.append((s, c)), caller=caller)
    if method == "runtime.describe":
        allowed = PHONE_METHODS | specialist_methods if "phone:specialist" in caller.scopes else PHONE_METHODS
        sorted_allowed = sorted(allowed)
        return {
            **result,
            "profile_id": profile,
            "capabilities": sorted_allowed,
            "session_create": {
                "sources": ["web", "phone", "cli"],
                "parameters": ["title", "cwd", "model", "profile"],
            },
            "methods": sorted_allowed,
        }
    if method == "session.resume" and params.get("include_messages") is False:
        # A deferred resume still needs the visible count for its transcript.
        handle = result["handle"]
        handle["message_count"] = phone_message_count(caller, handle["session_id"])
        result["messages_omitted"] = True
    model = phone_model() if method in ("session.create", "session.resume") else ""
    effort_info = None
    if method in ("session.create", "session.resume"):
        handle = result.get("handle") or {}
        effort_info = _session_effort_info(
            app,
            str(handle.get("session_id") or ""),
            str(handle.get("model") or model),
        )
    response = phone_result(method, result, model=model, hermes_wire=subscriptions.hermes_wire, effort_info=effort_info)
    if trunc_fields and isinstance(response, dict):
        response = {**response, **trunc_fields}
    if method in ("session.create", "session.resume"):
        response["info"]["profile"] = profile
    return response


