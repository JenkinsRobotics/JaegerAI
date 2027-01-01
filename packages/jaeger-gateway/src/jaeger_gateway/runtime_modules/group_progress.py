"""Group execution receipts. The attributed transcript row is the durable checkpoint."""

from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any


def progress_for(calls: list[dict[str, Any]]) -> dict[str, Any]:
    """Only share bounded operation labels. Never copy commands, file bodies or private prompts."""
    reads: list[str] = []
    failed: list[str] = []
    for call in calls:
        name = str(call.get("tool") or "tool")
        if call.get("ok") is not True:
            failed.append(name[:64])
        elif name == "read_file" and isinstance(args := call.get("arguments"), Mapping):
            leaf = Path(str(args.get("path") or "")).name
            if leaf and leaf not in reads:
                reads.append(leaf[:96])
    return {"calls": len(calls), "failed": len(failed), "failures": failed[-5:], "reads": reads[-8:]}


def member_receipt(result: Mapping[str, Any], text: str) -> tuple[dict[str, Any], str]:
    verdict = str(result.get("verdict") or ("error" if result.get("ok") is False else "complete"))
    if not text and verdict == "complete":
        verdict = "incomplete"
    if result.get("unattended_review") and verdict == "complete":
        if not result.get("ok_tool_calls"):
            verdict, text = "incomplete", "No successful read was recorded for the unattended review."
        elif re.search(r"\b(?:audit|review|investigation)\s+(?:is\s+)?(?:incomplete|paused)\b"
                       r"|\bnext unchecked file[:\s*]*\x60?[\w./-]+\.[a-z0-9]{1,10}\b", text, re.IGNORECASE):
            verdict = "incomplete"
    receipt: dict[str, Any] = {"verdict": verdict}
    if result.get("review_checkpoints"):
        receipt["review_checkpoints"] = result["review_checkpoints"]
    if result.get("usage"):
        receipt["model_calls"] = int(result["usage"].get("model_calls") or 1)
    if verdict == "complete":
        return receipt, text
    progress = progress_for(result.get("tool_calls") or [])
    receipt["progress"] = progress
    if verdict == "budget_exhausted" or (verdict == "incomplete" and result.get("unattended_review") and progress["reads"]):
        receipt["checkpoint_id"] = "room_" + uuid.uuid4().hex
        if verdict == "budget_exhausted" and not text.startswith("Paused"):
            text = f"Paused at the turn limit. {text}"
        text += "\n\nReply `continue` to resume this review."
    return receipt, text or "No verified answer was returned."


def group_verdict(replies: list[dict[str, Any]]) -> str:
    verdicts = {r.get("verdict", "complete") for r in replies}
    for status in ("outcome_unknown", "error", "failed", "loop_halted", "budget_exhausted", "incomplete"):
        if status in verdicts:
            return status
    return "complete" if verdicts == {"complete"} else "incomplete"


def publish_member_reply(
    hub, session_id, generation, member, receipt, model_id, hop, reply_text, member_tools,
    replies, streamed_chunks, stopped,
):
    """Publish an attributed speaker only after both history writes have succeeded."""
    replies.append({
        **receipt,
        "sender_id": member.member_id, "sender_name": member.display_name, "sender_role": member.role,
        "model_id": model_id, "hop_count": hop + 1, "content": reply_text, "tool_calls": member_tools,
    })
    chunk = f"**{member.display_name}** *({member.role})*\n\n{reply_text}"
    delta = chunk if not streamed_chunks else f"\n\n---\n\n{chunk}"
    streamed_chunks.append(chunk)
    if not stopped():
        hub.publish(session_id, "group.speaker_completed", {
            **receipt,
            "sender_id": member.member_id, "sender_name": member.display_name, "sender_role": member.role,
            "model_id": model_id, "hop_count": hop + 1, "content": reply_text,
        }, generation=generation)
        hub.publish(session_id, "text.delta", {"delta": delta}, generation=generation)


logger = logging.getLogger(__name__)


def _is_aborted(rt: Any, session_id: str) -> bool:
    coord = getattr(rt, "coordinator", None)
    mailboxes = getattr(coord, "_mailboxes", None) if coord is not None else None
    if isinstance(mailboxes, Mapping):
        mb = mailboxes.get(session_id)
        abort_ev = getattr(mb, "abort_event", None)
        if abort_ev is not None and abort_ev.is_set():
            return True
    return False


def _drain_steered_owner_prompt(rt: Any, session_id: str) -> str:
    coord = getattr(rt, "coordinator", None)
    mailboxes = getattr(coord, "_mailboxes", None) if coord is not None else None
    if not isinstance(mailboxes, Mapping):
        return ""
    mb = mailboxes.get(session_id)
    drain_fn = getattr(mb, "drain_steering", None) if mb is not None else None
    if not callable(drain_fn):
        return ""
    try:
        items = drain_fn() or []
        return "\n".join(str(getattr(it, "text", it) or "").strip() for it in items if str(getattr(it, "text", it) or "").strip()).strip()
    except Exception:
        logger.debug("drain_steering check skipped in group turn", exc_info=True)
        return ""
