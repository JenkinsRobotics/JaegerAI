"""Pure translation, authorization context, and attachment helpers for `/v1/rpc/ws`."""

from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass
import hashlib
import logging
from pathlib import Path
import re
import time
from typing import Any, Mapping, Sequence

logger = logging.getLogger(__name__)

from .contracts.canonical import PromptAttachment
from .contracts.events import ExecutionState
from .routes_helpers import ApprovalAudience
from .routes_runs_ws import (
    MAX_INLINE_TEXT_BYTES,
    MAX_INLINE_TEXT_CHARS,
    MAX_RUN_FILE_BYTES,
    MAX_RUN_FILES,
    MAX_RUN_IMAGE_BYTES,
    MAX_RUN_IMAGES,
    _TEXT_FILE_EXTS,
    _uploads_root,
)


@dataclass(frozen=True)
class CallerContext:
    """Authenticated caller permissions carried from the WebSocket upgrade request."""

    actor: str = "owner:loopback"
    scopes: frozenset[str] = frozenset({"*"})
    is_owner: bool = True
    is_owner_local: bool = True

    @property
    def approvals(self) -> ApprovalAudience:
        if self.actor.startswith("owner:phone:") and "phone:approve" in self.scopes:
            return ApprovalAudience(self.is_owner, False, frozenset({"*"}))
        return ApprovalAudience(self.is_owner, self.is_owner_local, self.scopes)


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
            "choices": ["approve", "deny"] if tool_name == "schedule-proposal" or summary.startswith("[Worker @")
            else ["approve", "allow_session", "allow_always", "deny"],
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


def _translate_tool_hub_event(
    raw_event: str,
    rec: Mapping[str, Any],
    payload: Mapping[str, Any],
    sid: str,
    req_id: str,
    gen: int,
) -> tuple[str, dict[str, Any], int] | None:
    if raw_event == "tool.delta":
        delta = str(payload.get("delta") or "")
        if not sid or not delta:
            return None
        return (
            "tool.delta",
            {
                "session_id": sid,
                "request_id": req_id,
                "execution_generation": gen,
                "call_id": str(payload.get("call_id") or ""),
                "tool_name": str(payload.get("tool") or payload.get("tool_name") or ""),
                "step": int(payload.get("step") or 0),
                "delta": delta,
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
                **({"sender_id": str(payload["sender_id"])} if payload.get("sender_id") else {}),
                **({"sender_name": str(payload["sender_name"])} if payload.get("sender_name") else {}),
            },
            gen,
        )
    if raw_event == "tool.progress":
        raw_frac = payload.get("fraction")
        fraction = float(raw_frac) if isinstance(raw_frac, (int, float)) else None
        sub = payload.get("subagent_id")
        return (
            "tool.progress",
            {
                "session_id": sid,
                "request_id": req_id,
                "execution_generation": gen,
                "call_id": str(payload.get("call_id") or rec.get("seq") or ""),
                "message": str(payload.get("message") or "")[:300],
                "fraction": fraction,
                "subagent_id": str(sub) if sub else None,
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
                **({"sender_id": str(payload["sender_id"])} if payload.get("sender_id") else {}),
                **({"sender_name": str(payload["sender_name"])} if payload.get("sender_name") else {}),
            },
            gen,
        )
    return None


def translate_hub_event(rec: Mapping[str, Any]) -> tuple[str, dict[str, Any], int] | None:
    """Map an internal SessionEventHub record onto a canonical `jaeger-gateway-v1` event."""
    raw_event = str(rec.get("event") or "")
    raw_payload = rec.get("payload")
    payload = raw_payload if isinstance(raw_payload, Mapping) else {}
    sid = str(rec.get("session_id") or payload.get("session_id") or "")
    req_id = str(payload.get("request_id") or "")
    gen = _event_generation(rec, payload)

    if raw_event == "avatar.action":
        from jaeger_cognition import AVATAR_EMOTIONS, AVATAR_GESTURES, AVATAR_MOVES

        if not sid or payload.get("session_id", sid) != sid:
            return None
        allowed = {"emotion": AVATAR_EMOTIONS, "gesture": AVATAR_GESTURES, "move": AVATAR_MOVES}
        action = {key: payload[key] for key, choices in allowed.items() if payload.get(key) in choices}
        return (raw_event, {"session_id": sid, **action}, gen) if action else None
    if raw_event == "browser.open":
        url = payload.get("url")
        action_id = payload.get("action_id")
        if not sid or not isinstance(url, str) or not url.startswith(("https://", "http://")) or not action_id:
            return None
        return raw_event, {"session_id": sid, "url": url, "action_id": str(action_id), "request_id": req_id}, gen
    if raw_event == "scheduled.result":
        if not sid or payload.get("session_id", sid) != sid:
            return None
        if type(payload.get("message_id")) is not int or payload["message_id"] < 1:
            return None
        if not all(isinstance(payload.get(k), str) and payload[k].strip() for k in ("job_id", "content")):
            return None
        if type(payload.get("created_at")) not in (int, float):
            return None
        fields = ("message_id", "job_id", "content", "created_at")
        return ("scheduled.result", {"session_id": sid, **{key: payload[key] for key in fields}}, gen)
    if raw_event == "session.updated":
        fields = ("revision", "title", "model", "archived", "pinned", "unread", "workspace", "execution_state")
        return ("session.updated", {"session_id": sid, **{key: payload.get(key) for key in fields}}, gen)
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
    if raw_event in ("run.completed", "run.failed", "run.cancelled"):
        err = payload.get("error")
        default_verdict = (
            "cancelled" if raw_event == "run.cancelled"
            else ("error" if raw_event == "run.failed" else "complete")
        )
        verdict = str(payload.get("verdict") or default_verdict)
        return (
            "message.complete",
            {
                "session_id": sid,
                "request_id": req_id,
                "execution_generation": gen,
                "message_id": payload.get("message_id"),
                "content": str(payload.get("content") or payload.get("answer") or ""),
                "verdict": verdict,
                **({"model_receipt": payload["model_receipt"]} if isinstance(payload.get("model_receipt"), Mapping) else {}),
                "error": str(err) if err else None,
                **({"retryable": payload["retryable"]} if isinstance(payload.get("retryable"), bool) else {}),
            },
            gen,
        )
    if raw_event in ("steer.applied", "run.steered"):
        prompt = str(payload.get("prompt") or "").strip()
        if not sid or not prompt:
            return None
        raw_mid = payload.get("message_id")
        msg_id = raw_mid if isinstance(raw_mid, int) and not isinstance(raw_mid, bool) else None
        raw_receipt = str(payload.get("receipt_id") or "").strip()
        raw_created = payload.get("created_at")
        created_at = float(raw_created) if isinstance(raw_created, (int, float)) else float(rec.get("ts") or time.time())
        return (
            "run.steered",
            {
                "session_id": sid,
                "request_id": req_id,
                "execution_generation": gen,
                "prompt": prompt,
                "message_id": msg_id,
                "receipt_id": raw_receipt or None,
                "created_at": created_at,
            },
            gen,
        )
    if raw_event in ("tool.delta", "tool.started", "tool.progress", "tool.completed", "tool.failed"):
        return _translate_tool_hub_event(raw_event, rec, payload, sid, req_id, gen)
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
        prompt_gen = payload.get("execution_generation", gen) if payload.get("worker_id") else gen
        prompt = approval_row_to_pending_prompt({**payload, "session_id": sid, "execution_generation": max(1, prompt_gen)})
        return ("request.open", {"prompt": prompt}, max(1, gen))
    if raw_event == "clarification.requested":
        return ("request.open", {"prompt": payload["prompt"]}, gen)
    if raw_event in ("approval.resolved", "clarification.closed"):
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
    if raw_event == "worldview.eventSelected":
        if not sid:
            return None
        allowed = {k: v for k, v in payload.items() if k in ("request_id", "event_id", "event", "camera")}
        return (raw_event, {"session_id": sid, **allowed}, gen)
    if raw_event == "worldview.command":
        if not sid:
            return None
        allowed = {
            k: v
            for k, v in payload.items()
            if k in ("request_id", "command_id", "command", "event_id", "event", "camera", "layer_id", "visible")
        }
        return (raw_event, {"session_id": sid, **allowed}, gen)
    if raw_event == "todo.updated":
        if not sid:
            return None
        raw_steps = payload.get("steps")
        steps: list[dict[str, Any]] = []
        if isinstance(raw_steps, (list, tuple)):
            for idx, item in enumerate(raw_steps[:12]):
                if not isinstance(item, Mapping):
                    continue
                title = str(item.get("title") or "").strip()
                if not title:
                    continue
                status = str(item.get("status") or "pending").strip().lower()
                if status not in ("pending", "in_progress", "done", "skipped", "failed"):
                    status = "pending"
                steps.append({
                    "id": str(item.get("id") or f"step_{idx + 1}"),
                    "title": title[:200],
                    "status": status,
                })
        return (
            "todo.updated",
            {
                "session_id": sid,
                "request_id": req_id,
                "execution_generation": gen,
                "steps": steps,
            },
            gen,
        )
    if raw_event == "session.mode_changed":
        if not sid:
            return None
        return (
            "session.mode_changed",
            {
                "session_id": sid,
                "mode": str(payload.get("mode") or "agent"),
                "override": bool(payload.get("override", False)),
                "global_mode": str(payload.get("global_mode") or "agent"),
            },
            gen,
        )
    if raw_event in ("group.typing", "group.speaker.completed", "group.speaker_completed", "group.reaction", "group.settings_updated"):
        return _translate_group_hub_event(raw_event, payload, sid, req_id, gen)
    if raw_event == "settings.updated":
        raw_keys = payload.get("changed_keys")
        keys = [str(k) for k in raw_keys if str(k).strip()] if isinstance(raw_keys, (list, tuple)) else []
        return (
            "settings.updated",
            {
                "session_id": sid or None,
                "revision_id": str(payload.get("revision_id") or ""),
                "changed_keys": keys,
                "actor": str(payload.get("actor") or "agent_tool"),
            },
            gen,
        )
    return None


def _translate_group_hub_event(
    raw_event: str,
    payload: Mapping[str, Any],
    sid: str,
    req_id: str,
    gen: int,
) -> tuple[str, dict[str, Any], int] | None:
    if not sid:
        return None
    if raw_event == "group.typing":
        return (
            "group.typing",
            {
                "session_id": sid,
                "request_id": req_id,
                "execution_generation": gen,
                "mode": str(payload.get("mode") or "natural"),
                "typing_agents": list(payload.get("typing_agents") or []),
            },
            gen,
        )
    if raw_event in ("group.speaker.completed", "group.speaker_completed"):
        return (
            "group.speaker_completed",
            {
                "session_id": sid,
                "request_id": req_id,
                "execution_generation": gen,
                "sender_id": str(payload.get("sender_id") or ""),
                "sender_name": str(payload.get("sender_name") or ""),
                "sender_role": str(payload.get("sender_role") or ""),
                "model_id": str(payload.get("model_id") or ""),
                "hop_count": int(payload.get("hop_count") or 1),
                "consensus": bool(payload.get("consensus", False)),
                "content": str(payload.get("content") or ""),
            },
            gen,
        )
    if raw_event == "group.reaction":
        return (
            "group.reaction",
            {
                "session_id": sid,
                "request_id": req_id,
                "execution_generation": gen,
                "group_id": str(payload.get("group_id") or ""),
                "message_id": str(payload.get("message_id") or ""),
                "actor_id": str(payload.get("actor_id") or ""),
                "reactions": list(payload.get("reactions") or []),
            },
            gen,
        )
    raw_settings = payload.get("settings")
    return (
        "group.settings_updated",
        {
            "session_id": sid,
            "request_id": req_id,
            "execution_generation": gen,
            "group_id": str(payload.get("group_id") or ""),
            "settings": dict(raw_settings) if isinstance(raw_settings, Mapping) else {},
        },
        gen,
    )


@dataclass(frozen=True)
class ValidatedInlineFile:
    order_index: int
    orig_name: str
    safe_name: str
    mime_type: str | None
    raw_bytes: bytes
    sha256: str


@dataclass(frozen=True)
class ValidatedPathFile:
    order_index: int
    name: str
    mime_type: str | None
    resolved_path: str
    size: int


@dataclass(frozen=True)
class ValidatedImage:
    canonical_b64: str
    raw_bytes: bytes
    ext: str
    mime: str
    sha256: str


@dataclass(frozen=True)
class ValidatedCanonicalSubmission:
    """Validated logical submission ready for fingerprint admission BEFORE writing any files."""

    admission_prompt: str
    model: str | None
    client_controls: dict[str, Any] | None
    inline_files: tuple[ValidatedInlineFile, ...]
    path_files: tuple[ValidatedPathFile, ...]
    images: tuple[ValidatedImage, ...]
    admission_extra: dict[str, Any]


def _decode_b64_payload(raw_data: str) -> bytes:
    cleaned = (raw_data or "").strip()
    if not cleaned:
        raise ValueError("empty base64 payload")
    b64_payload = (cleaned.split(",", 1)[1] if cleaned.startswith("data:") and "," in cleaned else cleaned).strip()
    if not b64_payload:
        raise ValueError("empty base64 payload")
    try:
        return base64.b64decode(b64_payload, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ValueError("invalid base64 payload") from exc


def _decode_validated_image(raw_item: str) -> ValidatedImage:
    try:
        raw_bytes = _decode_b64_payload(raw_item)
    except ValueError as exc:
        raise ValueError("invalid_image_attachment: image must be valid base64 PNG or JPEG within size limit") from exc
    if not raw_bytes or len(raw_bytes) > MAX_RUN_IMAGE_BYTES:
        raise ValueError("invalid_image_attachment: image must be valid base64 PNG or JPEG within size limit")
    is_png = raw_bytes[:8] == b"\x89PNG\r\n\x1a\n"
    is_jpg = raw_bytes[:3] == b"\xff\xd8\xff"
    is_webp = len(raw_bytes) >= 12 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP"
    is_gif = raw_bytes[:6] in (b"GIF87a", b"GIF89a")
    is_heif = len(raw_bytes) >= 12 and raw_bytes[4:8] == b"ftyp" and raw_bytes[8:12] in (
        b"heic", b"heix", b"hevc", b"hevx", b"mif1", b"msf1",
    )
    if is_heif:
        import subprocess
        import tempfile

        with tempfile.TemporaryDirectory(prefix="jaeger_heif_") as tmpdir:
            src_path = Path(tmpdir) / "in.heic"
            dst_path = Path(tmpdir) / "out.jpg"
            src_path.write_bytes(raw_bytes)
            proc = subprocess.run(
                ["sips", "-s", "format", "jpeg", "-s", "formatOptions", "85", str(src_path), "--out", str(dst_path)],
                capture_output=True,
                timeout=15,
                check=False,
            )
            if proc.returncode == 0 and dst_path.is_file():
                converted = dst_path.read_bytes()
                if converted and len(converted) <= MAX_RUN_IMAGE_BYTES and converted[:3] == b"\xff\xd8\xff":
                    raw_bytes = converted
                    is_jpg = True
    if not (is_png or is_jpg or is_webp or is_gif):
        raise ValueError("invalid_image_attachment: image must be valid base64 PNG, JPEG, WebP, or GIF within size limit")
    ext = "png" if is_png else ("jpg" if is_jpg else ("webp" if is_webp else "gif"))
    mime = "image/png" if is_png else ("image/jpeg" if is_jpg else ("image/webp" if is_webp else "image/gif"))
    return ValidatedImage(
        canonical_b64=base64.b64encode(raw_bytes).decode("ascii"),
        raw_bytes=raw_bytes,
        ext=ext,
        mime=mime,
        sha256=hashlib.sha256(raw_bytes).hexdigest(),
    )


def _decode_validated_inline_file(att: PromptAttachment, order_index: int) -> ValidatedInlineFile:
    orig_name = Path(str(att.name or f"attachment_{order_index + 1}")).name
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", orig_name).strip("._") or f"attachment_{order_index + 1}"
    try:
        file_bytes = _decode_b64_payload(att.data_base64 or "")
    except ValueError as exc:
        raise ValueError("invalid_attachment_payload: base64 file decode failed or exceeded size limit") from exc
    if not file_bytes or len(file_bytes) > MAX_RUN_FILE_BYTES:
        raise ValueError("invalid_attachment_payload: base64 file decode failed or exceeded size limit")
    return ValidatedInlineFile(
        order_index=order_index,
        orig_name=orig_name,
        safe_name=safe_name,
        mime_type=(att.mime_type or "").strip() or None,
        raw_bytes=file_bytes,
        sha256=hashlib.sha256(file_bytes).hexdigest(),
    )


def _extract_text_excerpt(safe_name: str, file_bytes: bytes) -> str:
    ext = Path(safe_name).suffix.lower()
    if len(file_bytes) <= MAX_INLINE_TEXT_BYTES and (ext in _TEXT_FILE_EXTS or b"\x00" not in file_bytes[:4096]):
        try:
            decoded = file_bytes.decode("utf-8")
            if decoded.strip():
                excerpt = decoded[:MAX_INLINE_TEXT_CHARS]
                if len(decoded) > MAX_INLINE_TEXT_CHARS:
                    excerpt += "\n... [truncated; full file saved on disk]"
                return excerpt
        except UnicodeDecodeError:
            logger.debug("Skipping non-UTF-8 text excerpt for attachment %s", safe_name)
            return ""
    return ""


def validate_canonical_submission(
    *,
    prompt: str,
    attachments: Sequence[PromptAttachment],
    images: Sequence[str],
    model: str | None,
    offline_only: bool = False,
) -> ValidatedCanonicalSubmission:
    """Validate and fingerprint a canonical submission purely in memory (zero disk writes)."""
    from .client_controls import ClientControls

    cleaned_prompt = (prompt or "").strip()
    cleaned_model: str | None = None
    client_controls: dict[str, Any] | None = None
    if model is not None:
        cleaned_model = model.strip()
        if not cleaned_model:
            raise ValueError("model override must not be empty")
        client_controls = {"model": cleaned_model}
    if offline_only:
        client_controls = {**(client_controls or {}), "offline_only": True}
    ClientControls.parse(client_controls)

    if len(images) > MAX_RUN_IMAGES:
        raise ValueError(f"invalid_image_attachment: at most {MAX_RUN_IMAGES} images allowed")
    validated_images = tuple(_decode_validated_image(item) for item in images)

    inline_files: list[ValidatedInlineFile] = []
    path_files: list[ValidatedPathFile] = []
    attachment_fingerprints: list[dict[str, Any]] = []
    for idx, att in enumerate(attachments):
        mime = (att.mime_type or "").strip() or None
        if att.data_base64:
            decoded = _decode_validated_inline_file(att, idx)
            inline_files.append(decoded)
            attachment_fingerprints.append(
                {
                    "kind": "inline",
                    "name": decoded.orig_name,
                    "mime_type": decoded.mime_type,
                    "size": len(decoded.raw_bytes),
                    "sha256": decoded.sha256,
                }
            )
        elif att.path:
            resolved = Path(att.path).expanduser()
            if not resolved.is_file():
                raise ValueError(f"attachment_path_not_found: {att.name}")
            size_bytes = int(resolved.stat().st_size)
            pf = ValidatedPathFile(
                order_index=idx,
                name=att.name,
                mime_type=mime,
                resolved_path=str(resolved),
                size=size_bytes,
            )
            path_files.append(pf)
            attachment_fingerprints.append(
                {
                    "kind": "path",
                    "name": pf.name,
                    "mime_type": pf.mime_type,
                    "path": pf.resolved_path,
                    "size": pf.size,
                }
            )
        else:
            raise ValueError(f"attachment_missing_payload: {att.name}")

    if len(inline_files) > MAX_RUN_FILES:
        raise ValueError(f"invalid_attachment_payload: at most {MAX_RUN_FILES} inline files allowed")

    has_attachments = bool(inline_files or path_files)
    if not cleaned_prompt and not validated_images and not has_attachments:
        raise ValueError("prompt or attachment is required")
    admission_prompt = cleaned_prompt
    if not admission_prompt:
        if has_attachments and validated_images:
            admission_prompt = "Please inspect the attached images and files."
        elif has_attachments:
            admission_prompt = "Please inspect the attached file(s)."
        else:
            admission_prompt = "Please inspect the attached image(s)."

    admission_extra: dict[str, Any] = {
        "canonical_v": 1,
        "model": cleaned_model,
        "attachments": attachment_fingerprints,
        "images": [{"sha256": img.sha256, "size": len(img.raw_bytes), "mime": img.mime} for img in validated_images],
    }
    return ValidatedCanonicalSubmission(
        admission_prompt=admission_prompt,
        model=cleaned_model,
        client_controls=client_controls,
        inline_files=tuple(inline_files),
        path_files=tuple(path_files),
        images=validated_images,
        admission_extra=admission_extra,
    )


def materialize_canonical_submission(
    store: Any,
    session_id: str,
    validated: ValidatedCanonicalSubmission,
    *,
    request_id: str,
) -> tuple[str, list[str], list[dict[str, Any]]]:
    """Persist validated attachments & images once for a newly admitted request_id."""
    safe_sid = re.sub(r"[^A-Za-z0-9._-]+", "_", session_id or "session")[:80] or "session"
    safe_req = re.sub(r"[^A-Za-z0-9._-]+", "_", request_id or "req").strip("._")[:48] or "req"
    session_dir: Path | None = None

    def _ensure_session_dir() -> Path:
        nonlocal session_dir
        if session_dir is None:
            session_dir = _uploads_root(store) / safe_sid
            session_dir.mkdir(parents=True, exist_ok=True)
        return session_dir

    saved_images: list[dict[str, Any]] = []
    cleaned_images = [img.canonical_b64 for img in validated.images]
    written_paths: list[Path] = []
    ordered_blocks: list[tuple[int, str]] = []
    try:
        if validated.images:
            target_dir = _ensure_session_dir()
            for idx, img in enumerate(validated.images):
                fname = f"{safe_req}_img_{idx + 1}.{img.ext}"
                dest = target_dir / fname
                dest.write_bytes(img.raw_bytes)
                written_paths.append(dest)
                saved_images.append(
                    {
                        "index": idx + 1,
                        "name": fname,
                        "session_id": safe_sid,
                        "size": len(img.raw_bytes),
                        "mime": img.mime,
                        "path": str(dest),
                    }
                )

        for pf in validated.path_files:
            size_kb = max(1, round(pf.size / 1024))
            ordered_blocks.append((pf.order_index, f"[Attached file: {pf.name} ({size_kb} KB) — at {pf.resolved_path}]"))

        if validated.inline_files:
            target_dir = _ensure_session_dir()
            for idx, item in enumerate(validated.inline_files):
                dest = target_dir / f"{safe_req}_{idx}_{item.safe_name[:120]}"
                dest.write_bytes(item.raw_bytes)
                written_paths.append(dest)
                excerpt = _extract_text_excerpt(item.safe_name, item.raw_bytes)
                kb = max(1, round(len(item.raw_bytes) / 1024))
                header = f"[Attached file: {item.orig_name} ({kb} KB) — saved at {dest}]"
                block = f"{header}\n```\n{excerpt}\n```" if excerpt else header
                ordered_blocks.append((item.order_index, block))
    except Exception:
        for orphan in written_paths:
            try:
                orphan.unlink(missing_ok=True)
            except OSError:
                logger.debug("Failed to clean up partial upload %s after materialization error", orphan)
        raise

    ordered_blocks.sort(key=lambda pair: pair[0])
    effective_prompt = validated.admission_prompt
    if ordered_blocks:
        effective_prompt = f"{effective_prompt}\n\n" + "\n\n".join(block for _, block in ordered_blocks)
    return effective_prompt, cleaned_images, saved_images


def prepare_canonical_submission(
    store: Any,
    session_id: str,
    *,
    prompt: str,
    attachments: Sequence[PromptAttachment],
    images: Sequence[str],
    model: str | None,
    request_id: str = "",
) -> tuple[str, list[str], list[dict[str, Any]], dict[str, Any] | None]:
    """Validate and materialize a canonical submission in one call."""
    validated = validate_canonical_submission(
        prompt=prompt, attachments=attachments, images=images, model=model
    )
    effective_prompt, cleaned_images, saved_images = materialize_canonical_submission(
        store, session_id, validated, request_id=request_id or str(int(time.time() * 1000))
    )
    return effective_prompt, cleaned_images, saved_images, validated.client_controls


__all__ = [
    "CallerContext",
    "ValidatedCanonicalSubmission",
    "ValidatedImage",
    "ValidatedInlineFile",
    "ValidatedPathFile",
    "approval_row_to_pending_prompt",
    "materialize_canonical_submission",
    "prepare_canonical_submission",
    "translate_hub_event",
    "validate_canonical_submission",
]
