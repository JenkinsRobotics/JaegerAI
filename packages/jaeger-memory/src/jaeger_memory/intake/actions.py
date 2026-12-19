"""Actions and draft cards.

* An actionable item becomes **exactly one** ``board_items`` row, idempotent on
  ``item_id``: the intake ``actions`` table is the ledger, and a second poll (or
  a retry after a board reset) never creates a duplicate task.
* A suggested reply becomes a **draft card** — a row in ``intake.drafts`` with
  ``status='draft'``.  Drafts are reviewed by the owner through the existing
  approval path.  **Intake has no send code path at all** (guarded by an AST
  test: this package imports no mail/iMessage/relay send helper).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol

from .store import IntakeStore, TRIAGE_ACTION

ACTION_PRIORITY = {"bill": 1, "deadline": 1, "meeting": 2, "reply": 2, "followup": 2, "promise": 2}
ORIGIN_LABEL = "intake"


class BoardSink(Protocol):
    """What intake needs from the task board (``jaeger_orchestration.TaskBoard`` satisfies it)."""

    def add_item(
        self,
        *,
        title: str,
        brief: str = "",
        needs: Any = (),
        for_bot: str = "",
        priority: int = 2,
        labels: Mapping[str, str] | None = None,
        goal_id: str = "",
        created_by: str = "owner",
    ) -> Any: ...

    def get(self, item_id: str) -> Any | None: ...


_DEFAULT_BOARD_FACTORY: Callable[[Path | str | None], BoardSink] | None = None


def register_default_board_factory(factory: Callable[[Path | str | None], BoardSink] | None) -> None:
    """Register an optional factory used when ``ActionSink`` is constructed without an explicit ``board``."""
    global _DEFAULT_BOARD_FACTORY
    _DEFAULT_BOARD_FACTORY = factory


def default_board(state_dir: Path | str | None = None) -> BoardSink:
    """Resolve a ``BoardSink`` via the registered factory without hard-importing ``jaeger_orchestration``."""
    if _DEFAULT_BOARD_FACTORY is None:
        raise RuntimeError(
            "ActionSink requires an injected BoardSink (pass board=... or call register_default_board_factory)."
        )
    return _DEFAULT_BOARD_FACTORY(state_dir)


@dataclass(frozen=True)
class ActionResult:
    item_id: str
    board_item_id: str
    kind: str
    created: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "item_id": self.item_id,
            "board_item_id": self.board_item_id,
            "kind": self.kind,
            "created": self.created,
        }


class ActionSink:
    """Turns triage verdicts into board items and draft cards."""

    def __init__(self, store: IntakeStore, board: BoardSink | None = None, *, state_dir: Path | str | None = None) -> None:
        self._store = store
        self._board = board
        self._state_dir = state_dir

    @property
    def board(self) -> BoardSink:
        if self._board is None:
            self._board = default_board(self._state_dir)
        return self._board

    # ------------------------------------------------------------------ tasks
    def apply(self, item: Mapping[str, Any], triage: Mapping[str, Any]) -> ActionResult | None:
        """Create the board item for an actionable item.  Returns None when there is no action."""
        item_id = str(item["item_id"])
        action = triage.get("action") if isinstance(triage, Mapping) else None
        if not isinstance(action, Mapping):
            return None
        kind = str(action.get("kind") or "").strip().lower()
        summary = str(action.get("summary") or "").strip() or str(item.get("title") or "")[:120]
        recorded = self._store.action_for_item(item_id)
        if recorded:
            board_item_id = str(recorded["board_item_id"])
            if self.board.get(board_item_id) is not None:
                return ActionResult(item_id, board_item_id, str(recorded.get("kind") or kind), False)
            # Board was reset underneath us: repair the ledger instead of duplicating the task.
            created = self._add_board_item(item, kind, summary)
            self._store.record_action(item_id, created.board_item_id, kind)
            return ActionResult(item_id, created.board_item_id, kind, True)
        created = self._add_board_item(item, kind, summary)
        self._store.record_action(item_id, created.board_item_id, kind)
        return ActionResult(item_id, created.board_item_id, kind, True)

    def _add_board_item(self, item: Mapping[str, Any], kind: str, summary: str) -> ActionResult:
        item_id = str(item["item_id"])
        link = str(item.get("link") or "")
        title = f"{kind or 'followup'}: {summary}"[:140]
        brief = "\n".join(
            line
            for line in (
                summary,
                "",
                f"Source: {item.get('source')} {link}".strip(),
                f"Intake item: {item_id}",
                "Created by local intake triage (local model, redacted text).",
            )
            if line is not None
        )[:3000]
        board_item = self.board.add_item(
            title=title,
            brief=brief,
            priority=ACTION_PRIORITY.get(kind, 2),
            labels={
                "origin": ORIGIN_LABEL,
                "source": str(item.get("source") or "")[:32],
                "item": item_id,
            },
            created_by=ORIGIN_LABEL,
        )
        return ActionResult(item_id, str(board_item.item_id), kind, True)

    # ------------------------------------------------------------------ drafts
    def create_reply_draft(
        self,
        item: Mapping[str, Any],
        body: str,
        *,
        channel: str = "mail",
        recipient: str = "",
    ) -> str:
        """Store a reply suggestion as a draft card.  Nothing here can send it."""
        recipient = recipient or _reply_recipient(item)
        return self._store.add_draft(
            str(item["item_id"]),
            channel=str(channel)[:24],
            recipient=str(recipient)[:200],
            body=str(body or "")[:8000],
        )


def _reply_recipient(item: Mapping[str, Any]) -> str:
    for person in item.get("people") or []:
        if not isinstance(person, Mapping):
            continue
        if str(person.get("role") or "") == "from":
            handle = str(person.get("handle") or "")
            if handle and handle != "me":
                return handle
    for person in item.get("people") or []:
        if isinstance(person, Mapping) and str(person.get("handle") or "") not in ("", "me"):
            return str(person["handle"])
    return ""


def action_kind(triage: Mapping[str, Any]) -> str:
    action = triage.get("action") if isinstance(triage, Mapping) else None
    return str(action.get("kind") or "").strip().lower() if isinstance(action, Mapping) else ""


def is_actionable(item: Mapping[str, Any]) -> bool:
    return str(item.get("triage_state") or "") == TRIAGE_ACTION and bool(item.get("triage", {}).get("action"))


__all__ = ["ACTION_PRIORITY", "ActionResult", "ActionSink", "BoardSink", "action_kind", "default_board", "is_actionable", "register_default_board_factory"]
