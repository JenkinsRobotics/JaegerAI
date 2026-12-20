"""OpenAI-compatible API server routes: /v1/chat/completions, /v1/responses, and /v1/runs (H14)."""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import asyncio
import json
import time
import uuid
from typing import Any

from aiohttp import web

from jaeger_models import normalize_capability_tier

from .client_controls import ClientControls, restrictive_header_controls
from .routes_helpers import external_session_guard, owner_local_only
from .store_db import RequestConflictError



def _merge_tier_controls(controls: dict[str, Any] | None, model_name: str) -> dict[str, Any] | None:
    """When incoming OpenAI model is a canonical capability tier, pass it as capability_tier."""
    tier = normalize_capability_tier(model_name)
    if tier is None:
        return controls
    merged = dict(controls or {})
    merged.setdefault("capability_tier", tier)
    return merged


def _extract_text_from_content(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str) and item.strip():
                parts.append(item.strip())
            elif isinstance(item, dict):
                item_type = str(item.get("type") or "")
                if item_type in ("text", "input_text", "output_text", ""):
                    text = str(item.get("text") or item.get("content") or "").strip()
                    if text:
                        parts.append(text)
        return " ".join(parts).strip()
    return ""


def _extract_chat_prompt(messages: list[Any]) -> str:
    system_parts: list[str] = []
    user_prompt = ""
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        role = str(msg.get("role") or "").strip().lower()
        text = _extract_text_from_content(msg.get("content"))
        if not text:
            continue
        if role in ("system", "developer"):
            system_parts.append(text)
        elif role == "user":
            user_prompt = text
    if not user_prompt:
        return ""
    if system_parts:
        return "[System instructions]\n" + "\n".join(system_parts) + "\n\n" + user_prompt
    return user_prompt


# health: allow JH008 -- Responses input shapes parsed in one pass; flattening tracked separately
def _extract_responses_prompt(raw_input: Any, instructions: str = "") -> str:
    prompt = ""
    if isinstance(raw_input, str):
        prompt = raw_input.strip()
    elif isinstance(raw_input, list):
        user_turns: list[str] = []
        for item in raw_input:
            if isinstance(item, str) and item.strip():
                user_turns.append(item.strip())
            elif isinstance(item, dict):
                role = str(item.get("role") or "user").strip().lower()
                if role in ("user", ""):
                    text = _extract_text_from_content(item.get("content") if "content" in item else item.get("text"))
                    if text:
                        user_turns.append(text)
        if user_turns:
            prompt = user_turns[-1]
    elif isinstance(raw_input, dict):
        prompt = _extract_text_from_content(raw_input.get("content") if "content" in raw_input else raw_input.get("text"))
    if not prompt:
        return ""
    instr = instructions.strip()
    if instr:
        return f"[Instructions]\n{instr}\n\n{prompt}"
    return prompt


def _extract_usage(outcome: dict[str, Any]) -> dict[str, int]:
    raw = outcome.get("usage")
    if isinstance(raw, dict):
        inp = int(raw.get("prompt_tokens") or raw.get("input_tokens") or 0)
        out = int(raw.get("completion_tokens") or raw.get("output_tokens") or 0)
        tot = int(raw.get("total_tokens") or (inp + out))
        return {
            "prompt_tokens": inp,
            "completion_tokens": out,
            "input_tokens": inp,
            "output_tokens": out,
            "total_tokens": tot,
        }
    return {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "total_tokens": 0,
    }


def _resolve_target_session(
    store: Any,
    request: web.Request,
    *,
    requested_sid: str = "",
) -> tuple[str, web.Response | None]:
    explicit = requested_sid.strip()
    if explicit:
        guard = external_session_guard(store, request, explicit)
        if guard is not None:
            return "", guard
        if store.get_session(explicit) is not None:
            return explicit, None
    default_sid = store.main_chat_session()["session_id"]
    guard = external_session_guard(store, request, default_sid)
    if guard is not None:
        return "", guard
    return default_sid, None


def _build_response_envelope(
    *,
    response_id: str,
    message_id: str,
    created_at: int,
    model: str,
    session_id: str,
    reply_text: str,
    status: str,
    usage: dict[str, int],
    previous_response_id: str | None = None,
    metadata: dict[str, Any] | None = None,
    error_message: str | None = None,
) -> dict[str, Any]:
    output = [
        {
            "id": message_id,
            "type": "message",
            "status": "completed" if status == "completed" else "incomplete",
            "role": "assistant",
            "content": [{"type": "output_text", "text": reply_text, "annotations": []}],
        }
    ]
    return {
        "id": response_id,
        "object": "response",
        "created_at": created_at,
        "status": status,
        "error": {"code": "turn_error", "message": error_message} if error_message else None,
        "incomplete_details": None,
        "model": model,
        "previous_response_id": previous_response_id,
        "session_id": session_id,
        "output": output,
        "output_text": reply_text,
        "usage": {
            "input_tokens": usage["input_tokens"],
            "output_tokens": usage["output_tokens"],
            "total_tokens": usage["total_tokens"],
        },
        "metadata": dict(metadata or {}),
    }


def _scrub_run_row(row: dict[str, Any]) -> dict[str, Any]:
    cleaned = dict(row)
    result = dict(cleaned.get("result") or {})
    result.pop("acp_continuation", None)
    cleaned["result"] = result
    cleaned["run_id"] = cleaned["request_id"]
    return cleaned


# health: allow JH007 -- route registration closure table kept together; split tracked separately
def register_openai_api_routes(
    app: web.Application,
    *,
    store: Any,
    coordinator: Any,
) -> None:
    """Register OpenAI-compatible /v1/chat/completions, /v1/responses*, and /v1/runs* routes."""

    async def openai_chat_completions(request: web.Request) -> web.StreamResponse:
        try:
            body = await request.json()
        except Exception:
            logger.debug("OpenAI-compatible request JSON body invalid", exc_info=True)
            return web.json_response(
                {"error": {"message": "invalid JSON body", "type": "invalid_request_error"}},
                status=400,
            )
        if not isinstance(body, dict):
            return web.json_response(
                {"error": {"message": "JSON object body is required", "type": "invalid_request_error"}},
                status=400,
            )
        messages = body.get("messages")
        if not isinstance(messages, list) or not messages:
            return web.json_response(
                {"error": {"message": "messages list is required", "type": "invalid_request_error"}},
                status=400,
            )
        prompt = _extract_chat_prompt(messages)
        if not prompt:
            return web.json_response(
                {"error": {"message": "non-empty user message is required", "type": "invalid_request_error"}},
                status=400,
            )

        try:
            header_controls = restrictive_header_controls(request.headers.get("X-Jaeger-Client-Controls"))
        except ValueError as exc:
            return web.json_response(
                {"error": {"message": str(exc), "type": "invalid_request_error"}},
                status=400,
            )

        meta = body.get("metadata") if isinstance(body.get("metadata"), dict) else {}
        req_sid = str(
            request.headers.get("X-Jaeger-Session-Id")
            or body.get("session_id")
            or meta.get("session_id")
            or ""
        ).strip()
        sid, guard = _resolve_target_session(store, request, requested_sid=req_sid)
        if guard is not None:
            return guard

        model_name = str(body.get("model") or "jaeger")
        want_stream = bool(body.get("stream", False))
        completion_id = f"chatcmpl-{uuid.uuid4().hex[:12]}"
        created = int(time.time())

        submit_controls = _merge_tier_controls(header_controls, model_name)
        _, fut = coordinator.submit(
            sid,
            prompt,
            owner_schedule_proposal_allowed=owner_local_only(request) and header_controls is None,
            client_controls=submit_controls,
        )
        outcome = await asyncio.to_thread(fut.result, 180.0)
        reply_text = str(outcome.get("content") or "")
        usage = _extract_usage(outcome)

        if not want_stream:
            return web.json_response({
                "id": completion_id,
                "object": "chat.completion",
                "created": created,
                "model": model_name,
                "session_id": sid,
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": reply_text},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": usage["prompt_tokens"],
                    "completion_tokens": usage["completion_tokens"],
                    "total_tokens": usage["total_tokens"],
                },
            })

        resp = web.StreamResponse(
            status=200,
            headers={
                "Content-Type": "text/event-stream",
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Jaeger-Session-Id": sid,
            },
        )
        await resp.prepare(request)
        chunk1 = {
            "id": completion_id,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model_name,
            "choices": [{"index": 0, "delta": {"role": "assistant", "content": reply_text}, "finish_reason": None}],
        }
        chunk2 = {
            "id": completion_id,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model_name,
            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
        }
        await resp.write(f"data: {json.dumps(chunk1)}\n\n".encode("utf-8"))
        await resp.write(f"data: {json.dumps(chunk2)}\n\n".encode("utf-8"))
        await resp.write(b"data: [DONE]\n\n")
        await resp.write_eof()
        return resp

    async def create_openai_response(request: web.Request) -> web.StreamResponse:
        try:
            body = await request.json()
        except Exception:
            logger.debug("OpenAI-compatible request JSON body invalid", exc_info=True)
            return web.json_response(
                {"error": {"message": "invalid JSON body", "type": "invalid_request_error"}},
                status=400,
            )
        if not isinstance(body, dict):
            return web.json_response(
                {"error": {"message": "JSON object body is required", "type": "invalid_request_error"}},
                status=400,
            )

        instructions = str(body.get("instructions") or "")
        prompt = _extract_responses_prompt(body.get("input"), instructions=instructions)
        if not prompt:
            return web.json_response(
                {"error": {"message": "non-empty input is required", "type": "invalid_request_error"}},
                status=400,
            )

        try:
            header_controls = restrictive_header_controls(request.headers.get("X-Jaeger-Client-Controls"))
        except ValueError as exc:
            return web.json_response(
                {"error": {"message": str(exc), "type": "invalid_request_error"}},
                status=400,
            )

        prev_id_raw = body.get("previous_response_id")
        prev_id = str(prev_id_raw).strip() if isinstance(prev_id_raw, str) and prev_id_raw.strip() else None
        chained_sid = ""
        if prev_id:
            prev_record = store.get_openai_response(prev_id)
            if prev_record is None:
                return web.json_response(
                    {"error": {"message": f"previous_response_id '{prev_id}' not found", "type": "invalid_request_error"}},
                    status=404,
                )
            chained_sid = str(prev_record.get("session_id") or "")

        meta = body.get("metadata") if isinstance(body.get("metadata"), dict) else {}
        req_sid = str(
            chained_sid
            or request.headers.get("X-Jaeger-Session-Id")
            or body.get("session_id")
            or meta.get("session_id")
            or ""
        ).strip()
        sid, guard = _resolve_target_session(store, request, requested_sid=req_sid)
        if guard is not None:
            return guard

        model_name = str(body.get("model") or "jaeger")
        want_stream = bool(body.get("stream", False))
        should_store = bool(body.get("store", True))
        response_id = f"resp_{uuid.uuid4().hex[:16]}"
        message_id = f"msg_{uuid.uuid4().hex[:16]}"
        created_at = int(time.time())

        submit_controls = _merge_tier_controls(header_controls, model_name)
        _, fut = coordinator.submit(
            sid,
            prompt,
            owner_schedule_proposal_allowed=owner_local_only(request) and header_controls is None,
            client_controls=submit_controls,
        )
        outcome = await asyncio.to_thread(fut.result, 180.0)
        reply_text = str(outcome.get("content") or "")
        err_msg = str(outcome.get("error") or "").strip() or None
        status = "failed" if err_msg and not reply_text else "completed"
        usage = _extract_usage(outcome)

        envelope = _build_response_envelope(
            response_id=response_id,
            message_id=message_id,
            created_at=created_at,
            model=model_name,
            session_id=sid,
            reply_text=reply_text,
            status=status,
            usage=usage,
            previous_response_id=prev_id,
            metadata=meta,
            error_message=err_msg,
        )
        if should_store:
            store.save_openai_response(
                response_id=response_id,
                session_id=sid,
                model=model_name,
                status=status,
                payload=envelope,
                previous_response_id=prev_id,
            )

        if not want_stream:
            return web.json_response(envelope)

        resp = web.StreamResponse(
            status=200,
            headers={
                "Content-Type": "text/event-stream",
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Jaeger-Session-Id": sid,
                "X-Jaeger-Response-Id": response_id,
            },
        )
        await resp.prepare(request)

        async def _emit(event_name: str, payload: dict[str, Any]) -> None:
            await resp.write(f"event: {event_name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8"))

        created_env = dict(envelope, status="in_progress", output=[], output_text="")
        await _emit("response.created", {"type": "response.created", "response": created_env})
        await _emit("response.in_progress", {"type": "response.in_progress", "response": created_env})
        item_open = {"id": message_id, "type": "message", "status": "in_progress", "role": "assistant", "content": []}
        await _emit("response.output_item.added", {"type": "response.output_item.added", "output_index": 0, "item": item_open})
        part_open = {"type": "output_text", "text": "", "annotations": []}
        await _emit(
            "response.content_part.added",
            {"type": "response.content_part.added", "item_id": message_id, "output_index": 0, "content_index": 0, "part": part_open},
        )
        if reply_text:
            await _emit(
                "response.output_text.delta",
                {"type": "response.output_text.delta", "item_id": message_id, "output_index": 0, "content_index": 0, "delta": reply_text},
            )
        await _emit(
            "response.output_text.done",
            {"type": "response.output_text.done", "item_id": message_id, "output_index": 0, "content_index": 0, "text": reply_text},
        )
        part_done = {"type": "output_text", "text": reply_text, "annotations": []}
        await _emit(
            "response.content_part.done",
            {"type": "response.content_part.done", "item_id": message_id, "output_index": 0, "content_index": 0, "part": part_done},
        )
        await _emit("response.output_item.done", {"type": "response.output_item.done", "output_index": 0, "item": envelope["output"][0]})
        terminal_event = "response.failed" if status == "failed" else "response.completed"
        await _emit(terminal_event, {"type": terminal_event, "response": envelope})
        await resp.write(b"data: [DONE]\n\n")
        await resp.write_eof()
        return resp

    async def list_openai_responses_route(request: web.Request) -> web.Response:
        sid = str(request.query.get("session_id") or "").strip() or None
        if sid:
            guard = external_session_guard(store, request, sid)
            if guard is not None:
                return guard
        try:
            limit = max(1, min(int(request.query.get("limit") or "50"), 200))
        except ValueError:
            limit = 50
        rows = store.list_openai_responses(session_id=sid, limit=limit)
        visible = [
            row for row in rows
            if external_session_guard(store, request, str(row.get("session_id") or "")) is None
        ]
        return web.json_response({"object": "list", "data": visible, "count": len(visible)})

    async def get_openai_response_route(request: web.Request) -> web.Response:
        rid = request.match_info["response_id"]
        record = store.get_openai_response(rid)
        if record is None:
            return web.json_response(
                {"error": {"message": f"response '{rid}' not found", "type": "invalid_request_error"}},
                status=404,
            )
        guard = external_session_guard(store, request, str(record.get("session_id") or ""))
        if guard is not None:
            return guard
        return web.json_response(record)

    async def delete_openai_response_route(request: web.Request) -> web.Response:
        rid = request.match_info["response_id"]
        record = store.get_openai_response(rid)
        if record is None:
            return web.json_response(
                {"error": {"message": f"response '{rid}' not found", "type": "invalid_request_error"}},
                status=404,
            )
        guard = external_session_guard(store, request, str(record.get("session_id") or ""))
        if guard is not None:
            return guard
        store.delete_openai_response(rid)
        return web.json_response({"id": rid, "object": "response.deleted", "deleted": True})

    async def submit_top_level_run(request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except Exception:
            logger.debug("top-level run JSON body invalid", exc_info=True)
            return web.json_response({"ok": False, "error": "invalid JSON body"}, status=400)
        if not isinstance(body, dict):
            return web.json_response({"ok": False, "error": "JSON object body is required"}, status=400)

        prompt = str(body.get("prompt") or "").strip()
        if not prompt and "input" in body:
            prompt = _extract_responses_prompt(body.get("input"), instructions=str(body.get("instructions") or ""))
        if not prompt:
            return web.json_response({"ok": False, "error": "prompt or input is required"}, status=400)

        req_sid = str(body.get("session_id") or request.headers.get("X-Jaeger-Session-Id") or "").strip()
        if req_sid and store.get_session(req_sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        sid, guard = _resolve_target_session(store, request, requested_sid=req_sid)
        if guard is not None:
            return guard

        try:
            header_controls = restrictive_header_controls(request.headers.get("X-Jaeger-Client-Controls"))
            if body.get("client_controls") is not None:
                ClientControls.parse(body.get("client_controls"))
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

        base_controls = body.get("client_controls") if body.get("client_controls") is not None else header_controls
        run_model_name = str(body.get("model") or body.get("capability_tier") or "").strip()
        controls = _merge_tier_controls(base_controls, run_model_name)
        req_id = body.get("request_id") or body.get("idempotency_key")
        strategy = str(body.get("multitask_strategy") or "enqueue")
        try:
            rid, fut = coordinator.submit(
                sid,
                prompt,
                request_id=str(req_id).strip() if isinstance(req_id, str) and req_id.strip() else None,
                multitask_strategy=strategy,
                owner_schedule_proposal_allowed=owner_local_only(request) and header_controls is None,
                client_controls=controls,
            )
        except (RequestConflictError, RuntimeError) as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=409)

        if bool(body.get("wait", False)):
            res = await asyncio.to_thread(fut.result, 180.0)
            row = store.get_request(rid) or {"request_id": rid, "session_id": sid, "status": "completed", "result": res}
            cleaned = _scrub_run_row(row)
            return web.json_response({"ok": True, **cleaned})

        q_state = coordinator.queue_state(sid)
        return web.json_response(
            {
                "ok": True,
                "run_id": rid,
                "request_id": rid,
                "session_id": sid,
                "status": "queued",
                "queue": q_state["queue"],
            },
            status=202,
        )

    async def list_top_level_runs(request: web.Request) -> web.Response:
        sid = str(request.query.get("session_id") or "").strip() or None
        if sid:
            guard = external_session_guard(store, request, sid)
            if guard is not None:
                return guard
        status = str(request.query.get("status") or "").strip() or None
        try:
            limit = max(1, min(int(request.query.get("limit") or "50"), 200))
        except ValueError:
            limit = 50
        rows = store.list_requests(session_id=sid, status=status, limit=limit)
        visible = [
            _scrub_run_row(row)
            for row in rows
            if external_session_guard(store, request, str(row.get("session_id") or "")) is None
        ]
        return web.json_response({"ok": True, "runs": visible, "count": len(visible)})

    async def get_top_level_run(request: web.Request) -> web.Response:
        run_id = request.match_info["run_id"]
        row = store.get_request(run_id)
        if row is None:
            return web.json_response({"ok": False, "error": "Run not found"}, status=404)
        guard = external_session_guard(store, request, str(row["session_id"]))
        if guard is not None:
            return guard
        return web.json_response({"ok": True, **_scrub_run_row(row)})

    async def cancel_top_level_run(request: web.Request) -> web.Response:
        run_id = request.match_info["run_id"]
        row = store.get_request(run_id)
        if row is None:
            return web.json_response({"ok": False, "error": "Run not found"}, status=404)
        sid = str(row["session_id"])
        guard = external_session_guard(store, request, sid)
        if guard is not None:
            return guard
        if coordinator.cancel_queued(sid, run_id):
            return web.json_response({"ok": True, "run_id": run_id, "session_id": sid, "cancelled": True, "scope": "queued"})
        if row["status"] in ("queued", "running"):
            res = coordinator.cancel_active(sid, reason="Cancelled via /v1/runs")
            return web.json_response(
                {"ok": True, "run_id": run_id, "session_id": sid, "cancelled": bool(res.get("cancelled", True)), "scope": "active", "detail": res}
            )
        return web.json_response({"ok": True, "run_id": run_id, "session_id": sid, "cancelled": False, "status": row["status"]})

    app.router.add_post("/v1/chat/completions", openai_chat_completions)
    app.router.add_post("/v1/responses", create_openai_response)
    app.router.add_get("/v1/responses", list_openai_responses_route)
    app.router.add_get("/v1/responses/{response_id}", get_openai_response_route)
    app.router.add_delete("/v1/responses/{response_id}", delete_openai_response_route)
    app.router.add_post("/v1/runs", submit_top_level_run)
    app.router.add_get("/v1/runs", list_top_level_runs)
    app.router.add_get("/v1/runs/{run_id}", get_top_level_run)
    app.router.add_post("/v1/runs/{run_id}/cancel", cancel_top_level_run)


__all__ = ["register_openai_api_routes"]
