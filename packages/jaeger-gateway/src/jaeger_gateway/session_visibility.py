"""Shared visibility for Gateway session routes and paged SQLite transcript reads."""

from __future__ import annotations

from dataclasses import dataclass

from .store_db import AGENT_SESSION_ID, TEST_LOG_SESSION_ID

_INTERNAL_PREFIXES = ("sess_bot_", "sess_subagent_", "sess_agent_", "sess_auto_")
_INTERNAL_IDS = (AGENT_SESSION_ID, TEST_LOG_SESSION_ID)


@dataclass(frozen=True)
class SessionVisibility:
    internal: bool = False
    scheduled: bool = False


    def permits(self, sid: str) -> bool:

        if sid.startswith("sess_job_"):
            return self.scheduled
        if sid in _INTERNAL_IDS or sid.startswith(_INTERNAL_PREFIXES):
            return self.internal
        return True

    def sql(self, table: str) -> str:
        """Filter before ranking, counting or applying the page's limit and offset.

        Only fixed, internal aliases and constants are used as SQL identifiers
        and literals. Session ids, search strings and cursors stay bound.
        """
        if table not in ("s", "m", "hit", "messages"):
            raise ValueError("Unknown session or message table")
        sid = f"{table}.session_id"
        meta = f"{table}.metadata_json"
        terms = []

        if not self.scheduled:
            terms.append(f"{sid} NOT GLOB 'sess_job_*'")
            if table != "s":
                terms.append(f"json_extract({meta}, '$.background_session_id') IS NULL")
        if not self.internal:
            terms.extend(f"{sid} != '{value}'" for value in _INTERNAL_IDS)
            terms.extend(f"{sid} NOT GLOB '{prefix}*'" for prefix in _INTERNAL_PREFIXES)
            if table != "s":
                terms.append(
                    f"coalesce(json_extract({meta}, '$.source'), '') "
                    "NOT IN ('autonomous_briefing', 'agent_to_agent', 'bot_dm', 'delegate_task', 'subagent_handoff')"
                )
        return " AND ".join(terms) or "1"


# Trusted in-process store callers retain their full journal. Routes select
# visibility from the authenticated caller on every request.
FULL_JOURNAL = SessionVisibility(internal=True, scheduled=True)
