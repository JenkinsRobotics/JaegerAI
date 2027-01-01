from __future__ import annotations

import asyncio

import jaeger_cognition

from ...agent_registry import list_canonical_agents
from ...contracts import ContractValidationError
from .phone_profiles import agent_rows, home_id, select_profile, session_profile
from .phone_session_usage import with_session_usage


class PhoneDirectory:
    def __init__(self, store, authority, model):
        self.store = store
        self.authority = authority
        self.model = model

    def rows(self):
        canonical_by_id = {
            entry["agent_id"]: entry
            for entry in list_canonical_agents(store=self.store)
        }
        enriched = []
        for a in jaeger_cognition.BUILTIN_SPECIALIST_AGENTS:
            item = a.to_dict()
            canon = canonical_by_id.get(a.agent_id)
            if canon:
                callsign = str(canon.get("callsign") or "").strip()
                role = str(canon.get("role") or a.name).strip()
                item["name"] = callsign or role
                item["description"] = role
            enriched.append(item)
        return agent_rows(enriched)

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
        if not profile or session_profile(row) != profile:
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

    def _decode_cursor(self, params) -> int:
        raw_cursor = (params or {}).get("cursor")
        if raw_cursor not in (None, ""):
            if isinstance(raw_cursor, str):
                text = raw_cursor.strip()
                if text.startswith("off:"):
                    text = text[4:]
                try:
                    val = int(text)
                except ValueError as exc:
                    raise ContractValidationError(4004, "invalid cursor") from exc
                if 0 <= val <= 1_000_000:
                    return val
                raise ContractValidationError(4004, "invalid cursor")
            return self._bound({"cursor": raw_cursor}, "cursor", 0, 0, 1_000_000)
        return self._bound(params, "offset", 0, 0, 1_000_000)

    @staticmethod
    def _is_group_room_session(row: dict) -> bool:
        from ...session_listing_policy import is_group_room_carrier

        return is_group_room_carrier(row)

    @staticmethod
    def _is_automated_probe(row: dict) -> bool:
        from ...session_listing_policy import is_automated_probe_session

        return is_automated_probe_session(row)

    def listing(self, caller, profile, params):
        params = params or {}
        limit = self._bound(params, "limit", 50, 1, 500)
        cursor = self._decode_cursor(params)
        scope = str(params.get("scope") or "stored").strip().lower()
        if scope not in ("stored", "live"):
            scope = "stored"
        include_hidden = bool(params.get("include_hidden"))
        archived_mode = str(params.get("archived") or "exclude").strip().lower()
        if archived_mode not in ("exclude", "only", "include"):
            archived_mode = "exclude"
        min_messages = self._bound(params, "min_messages", 0, 0, 100_000)
        source_filter = str(params.get("source") or "").strip()
        raw_sources = params.get("sources")
        sources_filter: set[str] = set()
        if isinstance(raw_sources, str):
            sources_filter = {s.strip() for s in raw_sources.split(",") if s.strip()}
        elif isinstance(raw_sources, (list, tuple)):
            sources_filter = {str(s).strip() for s in raw_sources if str(s).strip()}
        if source_filter:
            sources_filter.add(source_filter)
        raw_excl = params.get("exclude_sources")
        exclude_sources: set[str] = set()
        if isinstance(raw_excl, str):
            exclude_sources = {s.strip() for s in raw_excl.split(",") if s.strip()}
        elif isinstance(raw_excl, (list, tuple)):
            exclude_sources = {str(s).strip() for s in raw_excl if str(s).strip()}
        search = params.get("search")
        if search is None:
            search = params.get("q")
        if search is None:
            search = params.get("query")
        title = params.get("title", params.get("exact_title"))
        if search is not None and not isinstance(search, str):
            raise ContractValidationError(4004, "invalid search")
        if title is not None and not isinstance(title, str):
            raise ContractValidationError(4004, "invalid title")
        home = home_id(profile, self.store)
        filtered = []
        start = 0
        while True:
            raw = self.store.list_sessions_with_counts(
                limit=200, offset=start, search=search or "", include_archived=(archived_mode != "exclude"),
                include_external=False, visibility=caller.approvals.sessions)
            for row in raw:
                if not profile or session_profile(row) != profile:
                    continue
                is_arch = bool(row.get("archived") or (row.get("metadata") or {}).get("archived") or row.get("status") == "archived")
                if archived_mode == "exclude" and is_arch:
                    continue
                if archived_mode == "only" and not is_arch:
                    continue
                if int(row.get("message_count") or 0) < min_messages:
                    continue
                row_src = "bot_room" if self._is_group_room_session(row) else str((row.get("metadata") or {}).get("source") or "local")
                if sources_filter and row_src not in sources_filter:
                    continue
                if exclude_sources and row_src in exclude_sources:
                    continue
                if title == "Bot Chat":
                    if row["session_id"] != home:
                        continue
                    row = {**row, "title": "Bot Chat"}
                elif title and row.get("title") != title:
                    continue
                if not include_hidden and not title and (
                    row["session_id"] == home
                    or self._is_group_room_session(row)
                    or self._is_automated_probe(row)
                ):
                    continue
                filtered.append(row)
            if len(raw) < 200 or start >= 2000:
                break
            start += len(raw)
        if scope == "live":
            live_sessions = []
            for row in filtered:
                handle = self.authority._session_handle(row, caller=caller)
                if not isinstance(handle, dict):
                    handle = dict(handle)
                if handle.get("execution_state", "idle") == "idle":
                    continue
                is_home = row["session_id"] == home
                handle = dict(handle, profile=profile, is_home=is_home,
                              is_dispatch=profile == "default" and is_home)
                if is_home:
                    handle["title"] = "Bot Chat"
                    handle["hidden"] = True
                handle["source"] = "bot_room" if self._is_group_room_session(row) else str((row.get("metadata") or {}).get("source") or "local")
                live_sessions.append(handle)
            return {"sessions": live_sessions[:limit], "scope": "live", "next_offset": None, "next_cursor": None, "total": len(live_sessions)}
        sessions = []
        for row in filtered[cursor:cursor + limit]:
            handle = self.authority._session_handle(row, caller=caller)
            if not isinstance(handle, dict):
                handle = dict(handle)
            is_home = row["session_id"] == home
            handle = dict(handle, profile=profile, is_home=is_home,
                          is_dispatch=profile == "default" and is_home)
            if is_home:
                handle["title"] = "Bot Chat"
                handle["hidden"] = True
            handle["source"] = "bot_room" if self._is_group_room_session(row) else str((row.get("metadata") or {}).get("source") or "local")
            sessions.append(handle)
        next_offset = cursor + limit if len(filtered) > cursor + limit else None
        return {
            "sessions": sessions,
            "scope": "stored",
            "next_offset": next_offset,
            "next_cursor": f"off:{next_offset}" if next_offset is not None else None,
            "total": len(filtered),
        }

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
                msg_cnt = chat.get("message_count") or 0
                item["canonical_session"] = {
                    "id": sid,
                    "resolved_id": sid,
                    "is_home": True,
                    "is_dispatch": key == "default",
                    "hidden": True,
                    "title": title,
                    "root_title": title,
                    "started_at": chat.get("created_at"),
                    "last_active": chat.get("updated_at"),
                    "message_count": msg_cnt,
                    "live_message_count": msg_cnt,
                    "preview": "",
                }
                item["canonical_session"] = with_session_usage(item["canonical_session"])
            if include_sessions:
                listed = await asyncio.to_thread(
                    session_list, device_id, "session.list", dict(profile=key, limit=10, min_messages=1)
                ) or {}
                canon_id = (item.get("canonical_session") or {}).get("id")
                cands = listed.get("sessions") or []
                sess = next((s for s in cands if s.get("session_id") != canon_id), None)
                if sess:
                    item["last_session"] = dict(id=sess["session_id"], title=sess["title"], preview=str(sess.get("preview") or ""),
                        message_count=sess.get("message_count") or 0, started_at=sess["created_at"],
                        last_active=sess["updated_at"])
                    item["last_session"] = with_session_usage(item["last_session"])
            out.append(item)
        return {**base_listing, "profiles": out}
