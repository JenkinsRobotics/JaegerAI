"""Autonomous Lead post-report continuation and assignment -> work.* event bridge."""

from __future__ import annotations

import logging
import re
from typing import Any, Mapping

from jaeger_orchestration.assignment_states import assignment_to_work_event
from jaeger_orchestration.worker_promotion import WorkerPromotionService

logger = logging.getLogger(__name__)

_SHA_RE = re.compile(r"\b(?:commit|sha|head)\s+([0-9a-f]{7,40})\b", re.IGNORECASE)
_GAP_RE = re.compile(r"\b(?:gap|missing|remaining|todo|fixme|untested)\b", re.IGNORECASE)
_AUTO_KEY_PREFIX = "auto_lead:"


def _pick_peer_verifier(rt: Any, author_id: str) -> str:
    author = str(author_id or "").strip().lower()
    roster = getattr(rt, "bot_roster", None)
    if roster is not None and hasattr(roster, "list_bots"):
        for bot in roster.list_bots():
            bid = str(getattr(bot, "bot_id", "") or "").strip().lower()
            if bid and bid not in (author, "jaeger", "chief") and getattr(bot, "enabled", True):
                return bid
    return "swe" if author != "swe" else "verifier"


class LeadContinuationCoordinator:
    """Autonomous Lead hook: forwards commit SHAs for peer verification, fixes gaps, advances queue."""

    def __init__(self, rt: Any) -> None:
        self._rt = rt

    def on_worker_report(self, exchange: Mapping[str, Any]) -> dict[str, Any]:
        status = str(exchange.get("status") or "").strip().lower()
        src = str(exchange.get("from_bot") or exchange.get("source_bot_id") or "").strip().lower()
        worker = str(exchange.get("to_bot") or exchange.get("target_bot_id") or "").strip().lower()
        key = str(exchange.get("chain_id") or "")
        if status != "completed" or src not in ("jaeger", "chief") or not worker or worker in ("jaeger", "chief"):
            return {"handled": False}
        if key.startswith(_AUTO_KEY_PREFIX):
            return {"handled": False}

        reply = str(exchange.get("reply_text") or "").strip()
        ex_id = str(exchange.get("exchange_id") or "")
        actions: dict[str, Any] = {"handled": True, "forwarded_sha": None, "gap_dispatched": False, "next_item_id": None}

        # 1. Forward commit SHA to an independent peer verifier (never the author)
        sha_match = _SHA_RE.search(reply)
        if sha_match and getattr(self._rt, "bot_exchanges", None) is not None:
            sha = sha_match.group(1)
            verifier = _pick_peer_verifier(self._rt, worker)
            self._rt.bot_exchanges.enqueue(
                source_bot_id="jaeger",
                target_bot_id=verifier,
                text=f"Peer verification required for commit {sha} from @{worker}. Reply with captured command output.",
                reply_to_exchange_id=ex_id,
                chain_id=f"{_AUTO_KEY_PREFIX}verify:{sha}",
                priority="high",
            )
            actions["forwarded_sha"] = sha
            actions["verifier"] = verifier

        # 2. If report mentions remaining gaps, enqueue gap remediation
        if _GAP_RE.search(reply) and getattr(self._rt, "bot_exchanges", None) is not None:
            self._rt.bot_exchanges.enqueue(
                source_bot_id="jaeger",
                target_bot_id=worker,
                text=f"Follow-up gap remediation for {ex_id}: resolve remaining gap reported in: {reply[:400]}",
                reply_to_exchange_id=ex_id,
                chain_id=f"{_AUTO_KEY_PREFIX}gap:{ex_id}",
                priority="normal",
            )
            actions["gap_dispatched"] = True

        # 3. Advance the next queued ready item on the TaskBoard
        board = getattr(self._rt, "task_board", None)
        if board is not None:
            ready_items = [
                item for item in board.list_items()
                if item.state == "ready" and not item.waiting_on and item.for_bot != worker
            ]
            if not ready_items:
                ready_items = [item for item in board.list_items() if item.state == "ready" and not item.waiting_on]
            if ready_items:
                next_item = ready_items[0]
                assignee = next_item.for_bot or "worker"
                try:
                    board.move(next_item.item_id, "take", actor_kind="dispatcher", bot_id=assignee)
                    actions["next_item_id"] = next_item.item_id
                except (RuntimeError, ValueError) as exc:
                    logger.debug("Could not auto-advance board item %s: %s", next_item.item_id, exc)

        return actions


def wire_workstream_c_runtime(rt: Any) -> None:
    """Attach WorkerPromotionService, LeadContinuationCoordinator, and assignment->work.* bridge."""
    def _register_teammate(spec: dict[str, Any]) -> dict[str, Any]:
        roster = getattr(rt, "bot_roster", None)
        if roster is not None and hasattr(roster, "upsert"):
            bot = roster.upsert(
                bot_id=spec["bot_id"],
                name=spec["name"],
                role=spec["role"],
                instructions=f"Promoted Teammate ({spec['role']}); approved by {spec.get('approved_by', 'owner')}.",
            )
            return {"bot_id": bot.bot_id, "name": bot.name, "role": bot.role}
        return spec

    def _existing_roles() -> list[str]:
        roster = getattr(rt, "bot_roster", None)
        if roster is None or not hasattr(roster, "list_bots"):
            return []
        return [str(getattr(b, "bot_id", "") or "") for b in roster.list_bots()]

    rt.worker_promotion = WorkerPromotionService(
        rt.assignments,
        register_teammate=_register_teammate,
        existing_roles_fn=_existing_roles,
    )
    coordinator = LeadContinuationCoordinator(rt)
    rt.lead_continuation = coordinator
    rt.on_worker_report = coordinator.on_worker_report
    if getattr(rt, "bot_exchanges", None) is not None and hasattr(rt.bot_exchanges, "add_settle_listener"):
        rt.bot_exchanges.add_settle_listener(coordinator.on_worker_report)

    def _publish_assignment_event(rec: Any) -> None:
        bus = getattr(rt, "global_bus", None)
        if bus is None or not hasattr(bus, "publish"):
            return
        sub_resume = getattr(rt, "subagent_resume", None)
        spec = sub_resume.get_resume_spec(rec.assignment_id) if sub_resume is not None else None
        spec_dict = spec.to_dict() if spec is not None and hasattr(spec, "to_dict") else None
        ev_name, payload = assignment_to_work_event(rec, resume_spec=spec_dict)
        bus.publish(ev_name, payload)

    if hasattr(rt.assignments, "add_change_listener"):
        rt.assignments.add_change_listener(_publish_assignment_event)
