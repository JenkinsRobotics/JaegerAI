from __future__ import annotations

import asyncio

import jaeger_cognition

from .contracts import ContractValidationError
from .phone_profiles import agent_rows, home_id, select_profile, session_profile
from .phone_session_usage import with_session_usage


class PhoneDirectory:
    def __init__(self, store, authority, model):
        self.store = store
        self.authority = authority
        self.model = model

    def rows(self):
        return agent_rows([a.to_dict() for a in jaeger_cognition.BUILTIN_SPECIALIST_AGENTS])

    def select(self, params, fallback="default"):
        try:
            return select_profile(params, self.rows(), fallback=fallback)
        except (TypeError, ValueError) as exc:
            raise ContractValidationError(4004, "Unknown phone profile or session") from exc

    def require_session(self, caller, sid, profile):
        try:
            if not self.authority._check_session_visible(caller, sid):
                raise ContractValidationError(4004, "Session not found")
            row = self.store.get_session(sid)
        except (TypeError, ValueError) as exc:
            raise ContractValidationError(4004, "Unknown phone profile or session") from exc
        if not isinstance(row, dict):
            raise ContractValidationError(4004, "session not found")
        if session_profile(row) != profile:
            raise ContractValidationError(4004, "session profile mismatch")
        if (row.get("metadata") or {}).get("source") == "external_channel":
            raise ContractValidationError(4004, "external session")
        return row

    def _bound(self, params, key, default, lo, hi):
        raw = default if not params else params.get(key, default)
        try:
            n = int(raw)
        except (TypeError, ValueError):
            raise ContractValidationError(4004, f"invalid {key}") from None
        if n < lo or n > hi:
            raise ContractValidationError(4004, f"invalid {key}")
        return n

    def listing(self, caller, profile, params):
        params = params or {}
        limit = self._bound(params, "limit", 50, 1, 500)
        cursor = self._bound(params, "cursor", params.get("offset", 0) or 0, 0, 1_000_000)
        search = params.get("search", params.get("q"))
        title = params.get("title", params.get("exact_title"))
        if search is not None and not isinstance(search, str):
            raise ContractValidationError(4004, "invalid search")
        if title is not None and not isinstance(title, str):
            raise ContractValidationError(4004, "invalid title")
        filtered = []
        start = 0
        while len(filtered) <= cursor + limit:
            raw = self.store.list_sessions_with_counts(
                limit=200, offset=start, search=search or "", include_archived=False,
                include_external=False, visibility=caller.approvals.sessions)
            for row in raw:
                if session_profile(row) != profile:
                    continue
                if title == "Bot Chat":
                    if row["session_id"] != home_id(profile):
                        continue
                    row = {**row, "title": "Bot Chat"}
                elif title and row.get("title") != title:
                    continue
                filtered.append(row)
            if len(raw) < 200:
                break
            start += len(raw)
        sessions = []
        for row in filtered[cursor:cursor + limit]:
            handle = self.authority._session_handle(row, caller=caller)
            if not isinstance(handle, dict):
                handle = dict(handle)
            handle["profile"] = profile
            sessions.append(handle)
        return {"sessions": sessions, "next_offset": cursor + limit if len(filtered) > cursor + limit else None}

    async def enrich(self, base_listing, device_id, session_list, include_sessions):
        profiles = list((base_listing or {}).get("profiles") or [])
        profiles.extend(self.rows().values())
        out = []
        for row in profiles:
            key = row["name"]
            if key == "default" or not include_sessions:
                out.append(dict(row))
                continue
            data = await asyncio.to_thread(session_list, device_id, "phone.home", dict(profile=key)) or {}
            item = dict(row)
            item["model"] = data.get("model")
            item["provider"] = data.get("provider")
            chat = data.get("chat")
            if chat:
                sid = chat.get("session_id")
                title = chat.get("title")
                item["canonical_session"] = {
                    "id": sid,
                    "resolved_id": sid,
                    "title": title,
                    "root_title": title,
                    "started_at": chat.get("created_at"),
                    "last_active": chat.get("updated_at"),
                    "message_count": chat.get("message_count"),
                    "preview": "",
                }
                item["canonical_session"] = with_session_usage(item["canonical_session"])
            if include_sessions:
                listed = await asyncio.to_thread(
                    session_list, device_id, "session.list", dict(profile=key, limit=1)
                ) or {}
                sess = (listed.get("sessions") or [None])[0]
                if sess:
                    item["last_session"] = dict(id=sess["session_id"], title=sess["title"], preview="",
                        message_count=sess.get("message_count") or 0, started_at=sess["created_at"],
                        last_active=sess["updated_at"])
                    item["last_session"] = with_session_usage(item["last_session"])
            out.append(item)
        return {**base_listing, "profiles": out}
