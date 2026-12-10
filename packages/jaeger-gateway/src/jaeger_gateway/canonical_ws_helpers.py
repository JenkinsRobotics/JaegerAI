"""Pure translation, authorization context, and attachment helpers for `/v1/rpc/ws`."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import time
from typing import Any, Mapping, Sequence

from .contracts.canonical import PromptAttachment
from .contracts.events import ExecutionState
from .routes_runs_ws import _clean_image_list, _save_run_files, _save_run_images


@dataclass(frozen=True)
class CallerContext:
    """Authenticated caller permissions carried from the WebSocket upgrade request."""

    actor: str = "owner:loopback"
    scopes: frozenset[str] = frozenset({"*"})
    is_owner: bool = True
    is_owner_local: bool = True


def approval_row_to_pending_prompt(row: Mapping[str, Any]) -> dict[str, Any]:
    aid = str(row.get("approval_id") or row.get("id") or "")
    sid = str(row.get("session_id") or "")
    tool_name = str(row.get("tool_name") or "tool")
    summary = str(row.get("prompt") or row.get("summary") or f"Approve {tool_name}")
    created_at = float(row.get("created_at") or time.time())
    gen = max(1, int(row.get("execution_generation") or 1))
    return {
        "kind": "approval",
        "prompt_id": aid,
        "session_id": sid,
        "execution_generation": gen,
        "created_at": created_at,
        "approval": {
            "prompt_id": aid,
            "session_id": sid,
            "execution_generation": gen,
            "tool_name": tool_name,
            "summary": summary,
            "command": row.get("command"),
            "arguments": {},
            "choices": ["approve", "allow_always", "deny"],
            "timeout_s": 300,
        },
        "clarify": None,
    }


def _event_generation(rec: Mapping[str, Any], payload: Mapping[str, Any]) -> int:
    """Read the exact recorded writer generation of an event (never overwrite from live hub)."""
    raw_rec_gen = rec.get("generation")
    if isinstance(raw_rec_gen, int) and raw_rec_gen > 0:
        return raw_rec_gen
    raw_payload_gen = payload.get("execution_generation") or payload.get("generation")
    if isinstance(raw_payload_gen, int) and raw_payload_gen > 0:
        return raw_payload_gen
    return 0


def translate_hub_event(rec: Mapping[str, Any]) -> tuple[str, dict[str, Any], int] | None:
    """Map an internal SessionEventHub record onto a canonical `jaeger-gateway-v1` event."""
    raw_event = str(rec.get("event") or "")
    payload = rec.get("payload") if isinstance(rec.get("payload"), Mapping) else {}
    sid = str(rec.get("session_id") or payload.get("session_id") or "")
    req_id = str(payload.get("request_id") or "")
    gen = _event_generation(rec, payload)

    if raw_event in ("text.delta", "thinking.delta"):
        channel = "reasoning" if raw_event == "thinking.delta" else "answer"
        return (
            "message.delta",
            {
                "session_id": sid,
                "request_id": req_id,
                "execution_generation": gen,
                "delta": str(payload.get("delta") or ""),
                "channel": channel,
            },
            gen,
        )
    if raw_event in ("run.completed", "run.failed"):
        err = payload.get("error")
        verdict = str(payload.get("verdict") or ("error" if raw_event == "run.failed" else "complete"))
        return (
            "message.complete",
            {
                "session_id": sid,
                "request_id": req_id,
                "execution_generation": gen,
                "message_id": payload.get("message_id"),
                "content": str(payload.get("content") or payload.get("answer") or ""),
                "verdict": verdict,
                "error": str(err) if err else None,
            },
            gen,
        )
    if raw_event == "tool.started":
        return (
            "tool.start",
            {
                "session_id": sid,
                "request_id": req_id,
                "execution_generation": gen,
                "call_id": str(payload.get("call_id") or rec.get("seq") or ""),
                "tool_name": str(payload.get("tool") or payload.get("tool_name") or "tool"),
                "step": int(payload.get("step") or 0),
                "summary": str(payload.get("summary") or ""),
                "arguments": dict(payload.get("arguments") or {}) if isinstance(payload.get("arguments"), Mapping) else {},
            },
            gen,
        )
    if raw_event in ("tool.completed", "tool.failed"):
        ok = raw_event == "tool.completed"
        return (
            "tool.complete",
            {
                "session_id": sid,
                "request_id": req_id,
                "execution_generation": gen,
                "call_id": str(payload.get("call_id") or rec.get("seq") or ""),
                "tool_name": str(payload.get("tool") or payload.get("tool_name") or "tool"),
                "step": int(payload.get("step") or 0),
                "ok": ok,
                "output_preview": str(payload.get("output") or "")[:1000],
                "error": str(payload.get("error")) if payload.get("error") else None,
                "duration_ms": int(payload.get("duration_ms") or 0),
            },
            gen,
        )
    if raw_event == "turn.recovery_wait":
        return (
            "turn.recovery_wait",
            {
                "session_id": sid,
                "request_id": req_id,
                "execution_generation": gen,
                "cycle": int(payload.get("cycle") or 1),
                "total_cycles": int(payload.get("total_cycles") or 1),
                "wait_seconds": float(payload.get("wait_seconds") or 0.0),
                "reason": str(payload.get("reason") or "transient"),
                "notice": str(payload.get("notice") or ""),
            },
            gen,
        )
    if raw_event in ("run.started", "run.finished", "queue.updated"):
        state = ExecutionState.RUNNING if raw_event == "run.started" else ExecutionState.IDLE
        if raw_event == "queue.updated":
            state = ExecutionState.RUNNING if payload.get("active") else ExecutionState.IDLE
        return (
            "turn.state",
            {
                "session_id": sid,
                "request_id": req_id or payload.get("active_request_id"),
                "execution_generation": gen,
                "state": state.value,
                "phase": raw_event,
                "queued_count": int(payload.get("count") or 0),
            },
            gen,
        )
    if raw_event == "approval.requested":
        prompt = approval_row_to_pending_prompt({**payload, "session_id": sid, "execution_generation": max(1, gen)})
        return ("request.open", {"prompt": prompt}, max(1, gen))
    if raw_event == "approval.resolved":
        return (
            "request.cancel",
            {
                "session_id": sid,
                "prompt_id": str(payload.get("approval_id") or payload.get("prompt_id") or ""),
                "execution_generation": max(1, gen),
                "reason": str(payload.get("decision") or "resolved"),
            },
            max(1, gen),
        )
    return None


def prepare_canonical_submission(
    store: Any,
    session_id: str,
    *,
    prompt: str,
    attachments: Sequence[PromptAttachment],
    images: Sequence[str],
    model: str | None,
) -> tuple[str, list[str], list[dict[str, Any]], dict[str, Any] | None]:
    """Validate and materialize attachments, images, and model override — fail closed on bad input."""
    from .client_controls import ClientControls

    cleaned_prompt = (prompt or "").strip()
    client_controls: dict[str, Any] | None = None
    if model is not None:
        cleaned_model = model.strip()
        if not cleaned_model:
            raise ValueError("model override must not be empty")
        ClientControls.parse({"model": cleaned_model})
        client_controls = {"model": cleaned_model}

    cleaned_images: list[str] = []
    saved_images: list[dict[str, Any]] = []
    if images:
        cleaned_images = _clean_image_list(list(images))
        if len(cleaned_images) != len(images):
            raise ValueError("invalid_image_attachment: image must be valid base64 PNG or JPEG within size limit")
        saved_images = _save_run_images(store, session_id, cleaned_images)

    attachment_blocks: list[str] = []
    inline_files: list[dict[str, str]] = []
    for att in attachments:
        if att.data_base64:
            inline_files.append({"name": att.name, "data": att.data_base64})
        elif att.path:
            resolved = Path(att.path).expanduser()
            if not resolved.is_file():
                raise ValueError(f"attachment_path_not_found: {att.name}")
            size_kb = max(1, round(resolved.stat().st_size / 1024))
            attachment_blocks.append(f"[Attached file: {att.name} ({size_kb} KB) — at {resolved}]")
        else:
            raise ValueError(f"attachment_missing_payload: {att.name}")

    if inline_files:
        saved_files = _save_run_files(store, session_id, inline_files)
        if len(saved_files) != len(inline_files):
            raise ValueError("invalid_attachment_payload: base64 file decode failed or exceeded size limit")
        for f in saved_files:
            kb = max(1, round(f["size"] / 1024))
            header = f"[Attached file: {f['name']} ({kb} KB) — saved at {f['path']}]"
            attachment_blocks.append(f"{header}\n```\n{f['excerpt']}\n```" if f["excerpt"] else header)

    if not cleaned_prompt and not cleaned_images and not attachment_blocks:
        raise ValueError("prompt or attachment is required")
    if not cleaned_prompt:
        if attachment_blocks and cleaned_images:
            cleaned_prompt = "Please inspect the attached images and files."
        elif attachment_blocks:
            cleaned_prompt = "Please inspect the attached file(s)."
        else:
            cleaned_prompt = "Please inspect the attached image(s)."
    if attachment_blocks:
        cleaned_prompt = f"{cleaned_prompt}\n\n" + "\n\n".join(attachment_blocks)

    return cleaned_prompt, cleaned_images, saved_images, client_controls


__all__ = [
    "CallerContext",
    "approval_row_to_pending_prompt",
    "prepare_canonical_submission",
    "translate_hub_event",
]
