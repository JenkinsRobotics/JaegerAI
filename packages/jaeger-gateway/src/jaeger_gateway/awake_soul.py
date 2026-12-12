"""Read-only patterns from current owner journal links. No profile writes or prompt use."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from sqlite3 import Connection, Row
from typing import Any

from .awake_journal import _evidence, journal_rows

WINDOW_DAYS = 90


@dataclass
class _Pattern:
    key: str
    confirmed: set[str] = field(default_factory=set)
    challenges: int = 0
    observations: int = 0
    latest: float = 0
    latest_source: dict[str, Any] | None = None
    examples: list[dict[str, Any]] = field(default_factory=list)
    challenge: dict[str, Any] | None = None
    supports: list[dict[str, Any]] = field(default_factory=list)

    def observe(self, row: Row) -> None:
        """One receipt per run, at most one endorsement per conversation."""
        source = {
            k: row[k]
            for k in ("request_id", "recorded_at", "assessment", "reviewed_at")
        }
        source["pinned"] = bool(row["pinned"])
        self.observations += 1
        stamp = row["reviewed_at"] or row["recorded_at"]
        if stamp > self.latest:
            self.latest = stamp
            self.latest_source = source
        if len(self.examples) < 3:
            self.examples.append(source)
        if row["assessment"] in ("needs review", "incorrect"):
            self.challenges += 1
            if self.challenge is None:
                self.challenge = source
        elif (
            row["assessment"] == "confirmed" and row["session_id"] not in self.confirmed
        ):
            self.confirmed.add(row["session_id"])
            if len(self.supports) < 2:
                self.supports.append(source)

    def render(self) -> dict[str, Any]:
        examples = []
        for source in [
            self.latest_source,
            self.challenge,
            *self.supports,
            *self.examples,
        ]:
            if source and source not in examples:
                examples.append(source)
        state = "learned" if len(self.confirmed) >= 2 else "tentative"
        return {
            "key": self.key,
            "state": "disputed" if self.challenges else state,
            "confirmed_chats": len(self.confirmed),
            "observations": self.observations,
            "challenges": self.challenges,
            "latest_evidence": self.latest,
            "sources": examples,
        }


def project(conn: Connection, agent: str, now: float) -> dict[str, Any]:
    checks = _Pattern("checks_results")
    recovery = _Pattern("recovers_after_failure")
    for row in journal_rows(conn, agent, now - WINDOW_DAYS * 86400, now + 1, soul=True):
        if (
            row["status"] != "completed"
            or not row["reported_complete"]
            or row["stopped"]
        ):
            continue
        verified, runs, errors, _ = _evidence(json.loads(row["receipt"]))
        if verified and runs:
            checks.observe(row)
            if errors:
                recovery.observe(row)
    return {
        "enabled": True,
        "window_days": WINDOW_DAYS,
        "traits": [p.render() for p in (checks, recovery) if p.observations],
    }
