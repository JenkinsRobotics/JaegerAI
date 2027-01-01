"""Reconnect a short owner continuation to the last unfinished group review."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from ..client_controls import ClientControls, ClientToolGate
from ..coordinator import ACTIVE_RUN_CONTEXT
from .group_conversation_manager import TurnRoutingPlan


@dataclass
class Review:
    prompt: str
    plan: TurnRoutingPlan
    controls: ClientControls
    offline: str
    checkpoints: dict[str, dict[str, Any]]
    blocker: str = ""

    def assignment(self, member_id: str, current: str) -> str:
        if not (record := self.checkpoints.get(member_id)):
            return current
        reads = record.get("progress", {}).get("reads", [])
        prefix = "Review unattended. " if unattended_review(current) else ""
        return (
            f"{prefix}Original owner request: {current}\n"
            "The owner now asks you to continue your own paused review in read-only mode. "
            f"Your successful file reads so far (basenames only): {reads}. "
            "Use your last findings, check the outstanding evidence now, then give your own decision. "
            "Recheck only if the previous evidence is missing, ambiguous or stale. "
            "Do not retry any side effect. Identify anything still unverified."
        )

    def link(self, member_id, receipt, text, result):
        if record := self.checkpoints.get(member_id):
            receipt["resumed_from"] = record["checkpoint_id"]
            if "progress" in receipt:
                progress = receipt["progress"]
                old = record.get("progress", {}).get("reads", [])
                progress["reads"] = list(dict.fromkeys(old + progress["reads"]))[-16:]
            if receipt["verdict"] == "complete" and not result.get("ok_tool_calls"):
                receipt["verdict"] = "incomplete"
                return "No new evidence was verified on this continuation. " + text
        return text


def prepare_review(
    rt, session_id, group_id, request_id, prompt, plan, controls, offline, workspace,
    settings, members, stored, *, eligible: bool,
) -> Review:
    """Only the preceding owner turn can be resumed. History reset or a new task ends the chain."""
    if eligible and unattended_review(prompt):
        controls = replace(controls, read_only_tools=True, helpers_enabled=False)
    review = Review(prompt, plan, controls, offline, {})
    if not group_id or not hasattr(rt.store, "patch_session_metadata"):
        return review
    previous = stored.get("group_review") or {}
    origin = request_id
    continuing = prompt.strip().casefold().rstrip(".!") in {"continue", "continue please", "please continue"}
    if continuing and previous:
        rows = rt.store.list_messages(session_id, latest=True, limit=100)
        cursor = rt.store.get_context_reset_after_id(session_id) or 0
        rows = [row for row in rows if row["id"] > cursor]
        owners = {row["metadata"].get("request_id"): row["content"] for row in rows
                  if row["role"] == "user" and row["metadata"].get("request_id") != request_id}
        prior = previous.get("request_id")
        if prior and next(reversed(owners), None) == prior:
            entries = [row["metadata"] for row in rows if row["role"] == "assistant"
                       and row["metadata"].get("request_id") == prior]
            status = {meta.get("verdict") for meta in entries}
            if "outcome_unknown" in status or ("interrupted" in status and not previous.get("read_only")):
                review.blocker = "Check the uncertain outcome before starting another review."
                return review
            if "interrupted" in status or any(meta.get("checkpoint_id") for meta in entries):
                origin = previous["origin"]
                if (not eligible or previous.get("group_id") != group_id or origin not in owners
                        or previous.get("workspace") != str(workspace) or not controls.tools_enabled):
                    review.blocker = "The saved review context or permissions changed. Start a new scoped review."
                    return review
                by_id = {m.member_id: m for m in members}
                last = {meta.get("sender_id"): meta for meta in entries if meta.get("group_id") == group_id}
                pending = []
                for key in previous["speakers"]:
                    record = last.get(key, {})
                    if record and not record.get("checkpoint_id"):
                        continue
                    if key not in by_id or settings.agent_config(key).muted or settings.agent_config(key).tool_permission == "disabled":
                        review.blocker = "An unfinished reviewer is unavailable. Check the room roster and permissions."
                        return review
                    pending.append(by_id[key])
                    saved = stored.get("group_read_checkpoint") or {}
                    if not record and saved.get("request_id") == prior and saved.get("member_id") == key:
                        record = saved
                    review.checkpoints[key] = record or {"checkpoint_id": f"interrupted:{prior}:{key}"}
                if not pending:
                    review.blocker = "No unfinished reviewers remain on that assignment."
                    return review
                review.prompt = owners[origin]
                review.plan = replace(
                    plan, initial_speakers=pending, can_pass_ids=set(), max_total_turns=len(pending),
                    blind_parallel=False, consolidate_consensus=False, allow_followups=False,
                    next_round_robin_cursor=None, speaker_selection="checkpoint",
                    diagnostics={"trigger": "checkpoint", "selected": list(review.checkpoints)},
                )
                review.offline = offline or previous["offline"]
                review.controls = replace(
                    controls, read_only_tools=True, helpers_enabled=False,
                    disabled_tools=tuple(sorted(set(controls.disabled_tools) | set(previous["disabled"]))),
                )
    if eligible and review.plan.initial_speakers and not (review.plan.blind_parallel or review.plan.consolidate_consensus):
        marker = {
            "request_id": request_id, "origin": origin, "group_id": group_id,
            "workspace": str(workspace), "offline": review.offline,
            "disabled": list(review.controls.disabled_tools), "read_only": review.controls.read_only_tools,
            "speakers": [member.member_id for member in review.plan.initial_speakers],
        }
        if not rt.store.patch_session_metadata(session_id, {"group_review": marker}):
            review.blocker = "Could not save the review assignment. No work started."
    return review


def unattended_review(prompt: str) -> bool:
    """An explicit owner prefix opts a file review into bounded, read-only slices."""
    return bool(re.match(r"^(?:review unattended|run unattended|continue automatically)[.:!]\s+", prompt.strip(), re.IGNORECASE))


class ReviewReader(ClientToolGate):
    """Record successful reads only. The registry's original authority check still applies."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.reads: dict[tuple[str, str, str], str] = {}
        self.request_id = (ACTIVE_RUN_CONTEXT.get() or {}).get("request_id")
        self.saved_count = 0
        self.checkpoints = 0
        self.blocker = ""

    def execute(self, tool_name, arguments):
        result = super().execute(tool_name, arguments)
        if tool_name == "read_file" and result.ok and arguments.get("path"):
            path = Path(str(arguments["path"]))
            page = (str(path), str(arguments.get("offset", 1)), str(arguments.get("limit", "")))
            self.reads[page] = path.name[:96]
        return result

    def checkpoint(self, rt, member_id, stopped):
        if stopped():
            return True
        session = rt.store.get_session(self.session_id) or {}
        metadata = session.get("metadata") or {}
        marker = metadata.get("group_review") or {}
        if len(self.reads) <= self.saved_count:
            self.blocker = "Review paused because no new file evidence was obtained."
        elif (not self.request_id or self.request_id != marker.get("request_id")
              or not marker.get("read_only") or member_id not in marker.get("speakers", [])
              or marker.get("group_id") != metadata.get("group_id")
              or str(session.get("workspace") or rt.workspace) != marker.get("workspace")):
            self.blocker = "Review stopped because the original workspace or assignment changed."
        if self.blocker:
            return True
        record = {
            "member_id": member_id, "request_id": marker["request_id"],
            "checkpoint_id": "room_" + uuid.uuid4().hex,
            "progress": {"reads": list(self.reads.values())[-16:]},
        }
        if not rt.store.patch_session_metadata(self.session_id, {"group_read_checkpoint": record}):
            self.blocker = "Review stopped because the checkpoint could not be saved."
            return True
        self.saved_count = len(self.reads)
        self.checkpoints += 1
        return stopped()


def review_slices(rt, controls, budget, primary):
    """Use the original effort profile and hard client caps across all slices together."""
    from .turn_execution_settlement import turn_budget_profile

    profile = controls.budget(turn_budget_profile(rt))
    steps = min(profile["max_steps"], 40 if primary else 32)
    size = min(8, steps)
    if steps < 16 or not profile["extra_slices"]:
        return budget
    return {
        "max_steps": size,
        "extra_slices": min(steps // size - 1, profile["extra_slices"] + 1),
        "max_tool_calls": min(profile["max_tool_calls"], 32),
    }
