"""Jaeger-backed WS JSON-RPC handlers for extended session, profile, project, and rollback methods."""
from __future__ import annotations

import logging
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any, Mapping

from ...contracts import ContractValidationError
from .phone_api_state import PhoneBridgeState

_LOG = logging.getLogger(__name__)
_SECRET_KEY_FRAGMENTS = ("key", "secret", "token", "password", "passwd", "oauth", "credential", "cookie")


def _safe_workspace_path(workspace_root: Path, raw_path: str) -> Path:
    root = workspace_root.resolve()
    cand = (root / raw_path).resolve() if not Path(raw_path).is_absolute() else Path(raw_path).resolve()
    try:
        cand.relative_to(root)
    except ValueError as exc:
        raise ContractValidationError(4003, "Path must remain inside workspace.") from exc
    return cand


def _check_no_secret_keys(mapping: Mapping[str, Any]) -> None:
    for k in mapping:
        lk = str(k).lower()
        if any(frag in lk for frag in _SECRET_KEY_FRAGMENTS):
            raise ContractValidationError(4003, f"Setting secret field '{k}' is not permitted via phone WS.")


def _sid(params: Mapping[str, Any]) -> str:
    sid = str(params.get("session_id") or params.get("session_key") or "").strip()
    if not sid:
        raise ContractValidationError(4001, "session_id is required")
    return sid


def _norm_project(rec: Mapping[str, Any]) -> dict[str, Any]:
    pid = str(rec.get("id") or "default")
    name = str(rec.get("name") or pid)
    slug = str(rec.get("slug") or "".join(c if c.isalnum() or c in "-_" else "-" for c in name.lower()).strip("-") or pid)
    raw_folders = rec.get("folders") or ([rec["path"]] if rec.get("path") else [])
    folders = [
        f if isinstance(f, dict) else {"path": str(f), "label": Path(str(f)).name or str(f)}
        for f in raw_folders
    ]
    return {
        **dict(rec),
        "id": pid,
        "slug": slug,
        "name": name,
        "label": str(rec.get("label") or name),
        "created_at": int(rec.get("created_at") or time.time()),
        "folders": folders,
    }


def _resolve_projects_repo(projects_repo: Any, store: Any) -> Any:
    if projects_repo is not None:
        return projects_repo
    if store is not None and hasattr(store, "_connect") and hasattr(store, "db_path"):
        try:
            from ...projects_repo import ProjectsRepository

            return ProjectsRepository(store)
        except Exception:
            _LOG.debug("Could not initialize ProjectsRepository from store", exc_info=True)
    return None


def _project_from_repo(row: Mapping[str, Any]) -> dict[str, Any]:
    pid = str(row.get("project_id") or row.get("id") or "default")
    root_path = str(row.get("root_path") or row.get("path") or "")
    return _norm_project({
        **dict(row),
        "id": pid,
        "project_id": pid,
        "path": root_path,
        "root_path": root_path,
        "archived": bool(row.get("archived", False)),
    })


def _messages_for(store: Any, session_id: str, limit: int = 500) -> list[dict[str, Any]]:
    if store is None or not hasattr(store, "history_page"):
        return []
    page = store.history_page(session_id, limit=limit)
    if isinstance(page, dict):
        items = page.get("messages") or page.get("items") or []
        return [m for m in items if isinstance(m, dict)]
    return []


def _handle_foreign_session_ws_rpc(
    method: str,
    params: Mapping[str, Any],
    *,
    store: Any,
    state: PhoneBridgeState,
) -> dict[str, Any] | None:
    if method == "session.foreign.list":
        imported = state.get_section("imported_sessions") or {}
        items = [{"id": k, "title": (v or {}).get("title") or k, "message_count": len((v or {}).get("messages") or [])} for k, v in imported.items() if isinstance(v, dict)]
        import socket
        return {"host": socket.gethostname(), "sessions": items, "count": len(items)}

    if method == "session.foreign.preview":
        fid = str(params.get("id") or params.get("session_id") or "").strip()
        imported = state.get_section("imported_sessions") or {}
        item = imported.get(fid)
        if not isinstance(item, dict):
            raise ContractValidationError(4004, f"Foreign session '{fid}' not found")
        return {"id": fid, "title": item.get("title") or fid, "messages": (item.get("messages") or [])[:50]}

    if method == "session.foreign.import":
        fid = str(params.get("id") or params.get("session_id") or "").strip()
        imported = state.get_section("imported_sessions") or {}
        item = imported.get(fid)
        if not isinstance(item, dict):
            raise ContractValidationError(4004, f"Foreign session '{fid}' not found")
        created = store.create_session(title=str(item.get("title") or f"Imported {fid}")[:200])
        new_sid = str(created.get("session_id"))
        count = 0
        for m in item.get("messages") or []:
            if isinstance(m, dict) and str(m.get("content") or ""):
                store.append_message(new_sid, role=str(m.get("role") or "user"), content=str(m.get("content")))
                count += 1
        return {"ok": True, "session_id": new_sid, "imported_messages": count, "source_id": fid}

    return None


def _handle_session_transcript_rpc(params: Mapping[str, Any], *, store: Any) -> dict[str, Any]:
    from .phone_protocol import transcript

    sid = _sid(params)
    row = store.get_session(sid) if store is not None else None
    if row is None:
        raise ContractValidationError(4004, f"Session '{sid}' not found")
    order = str(params.get("order") or "oldest").strip().lower()
    if order not in ("oldest", "latest"):
        raise ContractValidationError(-32602, "order must be 'oldest' or 'latest'")
    try:
        limit = min(500, max(1, int(params.get("limit") or 100)))
    except (TypeError, ValueError) as exc:
        raise ContractValidationError(-32602, "invalid limit") from exc
    raw_cursor = params.get("cursor")
    before_id: int | None = None
    offset = 0
    if isinstance(raw_cursor, str) and raw_cursor.strip():
        ctext = raw_cursor.strip()
        if ctext.startswith("b:"):
            try:
                before_id = int(ctext[2:])
            except ValueError as exc:
                raise ContractValidationError(-32602, "invalid cursor") from exc
        elif ctext.startswith("o:"):
            try:
                offset = max(0, int(ctext[2:]))
            except ValueError as exc:
                raise ContractValidationError(-32602, "invalid cursor") from exc
    if hasattr(store, "history_page"):
        page = store.history_page(
            sid,
            limit=limit,
            offset=offset if before_id is None else 0,
            order=order,
            before_id=before_id,
            around_id=None,
        )
        wire_rows = [dict(r, row_kind="message") for r in transcript(page["messages"])]
        if order == "latest":
            has_more = bool(page.get("has_older"))
            first_id = wire_rows[0].get("id") if wire_rows else None
            next_cursor = f"b:{first_id}" if (has_more and first_id is not None) else None
        else:
            next_off = int(page.get("offset", 0)) + len(wire_rows)
            next_cursor = f"o:{next_off}"
        return {
            "session_id": sid,
            "rows": wire_rows,
            "next_cursor": next_cursor,
            "reset": raw_cursor in (None, ""),
        }
    return {"session_id": sid, "rows": [], "next_cursor": None, "reset": True}


def handle_session_ws_rpc(
    method: str,
    params: Mapping[str, Any],
    *,
    store: Any,
    authority: Any,
    caller: Any,
    state: PhoneBridgeState,
    workspace_root: Path,
) -> dict[str, Any] | None:
    """Handle extended session.* WS RPC methods backed by Jaeger store + PhoneBridgeState."""
    if method == "session.transcript":
        return _handle_session_transcript_rpc(params, store=store)

    if method == "session.status":
        sid = _sid(params)
        row = store.get_session(sid) if store is not None else None
        if row is None:
            raise ContractValidationError(4004, f"Session '{sid}' not found")
        flags = (state.get_section("session_flags") or {}).get(sid, {})
        cwds = state.get_section("session_cwds") or {}
        msgs = _messages_for(store, sid, limit=500)
        status_str = row.get("status") or "idle"
        title_str = row.get("title") or ""
        return {
            "session_id": sid,
            "title": title_str,
            "status": status_str,
            "output": f"Session {sid} ({title_str or 'Untitled'}): {status_str}, {len(msgs)} messages",
            "archived": bool((row.get("metadata") or {}).get("archived", False)),
            "hidden": bool(flags.get("hidden", False)),
            "cwd": row.get("workspace") or cwds.get(sid) or str(workspace_root),
            "message_count": len(msgs),
        }

    if method == "session.most_recent":
        rows = store.list_sessions(limit=50) if store is not None else []
        for row in rows or []:
            if isinstance(row, dict) and not (row.get("metadata") or {}).get("archived"):
                return {"session_id": row.get("session_id"), "session": row}
        return {"session_id": None, "session": None}

    if method == "session.save":
        sid = _sid(params)
        row = store.get_session(sid) if store is not None else None
        if row is None:
            raise ContractValidationError(4004, f"Session '{sid}' not found")
        title = params.get("title")
        if isinstance(title, str) and title.strip():
            row = store.rename_session(sid, title.strip()[:200]) or row
        return {"ok": True, "session_id": sid, "title": row.get("title") or "", "saved_at": time.time()}

    if method == "session.set_hidden":
        sid = _sid(params)
        if store is not None and store.get_session(sid) is None:
            raise ContractValidationError(4004, f"Session '{sid}' not found")
        hidden = bool(params.get("hidden", True))
        state.update_section("session_flags", lambda sec: {**sec, sid: {**(sec.get(sid) or {}), "hidden": hidden}})
        return {"ok": True, "session_id": sid, "session_key": sid, "hidden": hidden}

    if method in ("session.cwd.set", "session.workspace.move"):
        sid = _sid(params)
        raw = str(params.get("cwd") or params.get("workspace") or params.get("path") or "").strip()
        if not raw:
            raise ContractValidationError(4001, "cwd/workspace path is required")
        target = _safe_workspace_path(workspace_root, raw)
        if not target.exists() or not target.is_dir():
            raise ContractValidationError(4004, f"Directory not found: {raw}")
        state.update_section("session_cwds", lambda sec: {**sec, sid: str(target)})
        if store is not None:
            try:
                if callable(getattr(store, "update_session", None)):
                    store.update_session(sid, workspace=str(target))
                elif callable(getattr(store, "update_session_preferences", None)):
                    store.update_session_preferences(sid, model=None, workspace=str(target))
            except Exception:
                _LOG.debug("Failed to persist session workspace to store for %s", sid, exc_info=True)
        return {"ok": True, "session_id": sid, "cwd": str(target), "workspace": str(target)}

    if method == "session.events.stats":
        sid = _sid(params)
        msgs = _messages_for(store, sid, limit=1000)
        counts = {"user": 0, "assistant": 0, "tool": 0, "system": 0}
        for m in msgs:
            role = str(m.get("role") or "user").lower()
            counts[role] = counts.get(role, 0) + 1
        total_bytes = sum(len(str(m.get("content") or "").encode("utf-8")) for m in msgs)
        return {
            "session_id": sid,
            "total_events": len(msgs),
            "by_role": counts,
            "sessions": 1,
            "events": len(msgs),
            "bytes": total_bytes,
            "max_per_session": 50000,
            "max_bytes_per_session": 16 * 1024 * 1024,
            "max_bytes_process": 64 * 1024 * 1024,
        }

    if method == "session.context_breakdown":
        sid = _sid(params)
        msgs = _messages_for(store, sid, limit=1000)
        by_role: dict[str, int] = {}
        total_chars = 0
        for m in msgs:
            role = str(m.get("role") or "user").lower()
            chars = len(str(m.get("content") or ""))
            by_role[role] = by_role.get(role, 0) + chars
            total_chars += chars
        est_tokens = max(0, total_chars // 4)
        ctx_max = 128000
        categories = [
            {"id": role, "label": role.title(), "tokens": chars // 4, "color": "#4f8ef7"}
            for role, chars in sorted(by_role.items())
        ]
        return {
            "session_id": sid,
            "message_count": len(msgs),
            "total_chars": total_chars,
            "estimated_tokens": est_tokens,
            "chars_by_role": by_role,
            "tokens_by_role": {k: v // 4 for k, v in by_role.items()},
            "categories": categories,
            "context_max": ctx_max,
            "context_used": est_tokens,
            "context_percent": min(100, int((est_tokens * 100) / ctx_max)),
            "estimated_total": est_tokens,
            "context_estimated": True,
            "context_source": "char_estimate",
            "model": "jaeger",
        }

    if method in ("session.branch", "session.branch_stored", "session.branch_whole"):
        sid = _sid(params)
        src_row = store.get_session(sid) if store is not None else None
        if src_row is None:
            raise ContractValidationError(4004, f"Session '{sid}' not found")
        msgs = _messages_for(store, sid, limit=1000)
        up_to = params.get("up_to_index")
        if method != "session.branch_whole" and isinstance(up_to, int) and up_to >= 0:
            msgs = msgs[: up_to + 1]
        new_title = str(params.get("title") or f"{src_row.get('title') or 'Chat'} (branch)").strip()[:200]
        created = store.create_session(title=new_title)
        new_sid = str(created.get("session_id"))
        copied_rows: list[dict[str, Any]] = []
        for m in msgs:
            role = str(m.get("role") or "user")
            content = str(m.get("content") or "")
            if content:
                store.append_message(new_sid, role=role, content=content)
                copied_rows.append({"role": role, "content": content})
        copied = len(copied_rows)
        state.update_section("session_branches", lambda sec: {**sec, new_sid: {"parent_session_id": sid, "copied": copied, "created_at": time.time()}})
        return {
            "ok": True,
            "session_id": new_sid,
            "stored_session_id": new_sid,
            "parent": sid,
            "parent_session_id": sid,
            "copied_messages": copied,
            "message_count": copied,
            "messages": copied_rows,
            "messages_omitted": method == "session.branch_stored",
            "title": new_title,
            "info": {"title": new_title, "profile": "default", "stored_session_id": new_sid},
        }

    if method == "session.interrupt":
        sid = _sid(params)
        if authority is not None:
            try:
                coord = getattr(authority, "_coordinator", None)
                active_gen = int(coord.active_generation(sid) or 0) if coord is not None else 1
                if active_gen > 0:
                    authority.dispatch(
                        "prompt.stop",
                        {"session_id": sid, "execution_generation": active_gen},
                        lambda _s, _c: None,
                        caller=caller,
                    )
            except Exception:
                _LOG.debug('session.interrupt prompt.stop fallback', exc_info=True)
        epoch = int(getattr(authority, "authority_epoch", 1) or 1)
        inst_id = str(getattr(authority, "instance_id", "jaeger-local") or "jaeger-local")
        return {
            "ok": True,
            "status": "interrupted",
            "session_id": sid,
            "interrupted": True,
            "ref": {"profile_id": "default", "session_id": sid},
            "instance_id": inst_id,
            "authority_epoch": epoch,
            "revision": 1,
            "execution_generation": 0,
            "execution_state": "idle",
        }

    if method == "session.control":
        sid = _sid(params)
        action = str(params.get("action") or "read").strip().lower()
        sec = dict((state.get_section("session_control") or {}).get(sid) or {"locked": False, "controller": "phone"})
        if action in ("claim", "lock"):
            sec = {"locked": True, "controller": str(params.get("controller") or "phone"), "updated_at": time.time()}
            state.update_section("session_control", lambda s: {**s, sid: sec})
        elif action in ("release", "unlock"):
            sec = {"locked": False, "controller": "", "updated_at": time.time()}
            state.update_section("session_control", lambda s: {**s, sid: sec})
        ctrl_obj = {
            "goal": sec.get("goal"),
            "loop": sec.get("loop"),
            "heartbeat": sec.get("heartbeat"),
            "revision": str(sec.get("revision") or "1"),
            "updated_at": float(sec.get("updated_at") or 0.0),
        }
        return {
            "session_id": sid,
            **sec,
            "control": ctrl_obj,
            "dispatch": {"type": action, "output": "", "notice": "", "message": "", "display": ""},
        }

    if method == "session.compress":
        sid = _sid(params)
        msgs = _messages_for(store, sid, limit=1000)
        if not msgs:
            return {"ok": True, "session_id": sid, "summarized_messages": 0, "summary_chars": 0}
        snippets = [f"{m.get('role', 'user')}: {str(m.get('content') or '')[:120]}" for m in msgs[:40]]
        summary = "\n".join(snippets)
        state.update_section("session_summaries", lambda s: {**s, sid: {"summary": summary, "count": len(msgs), "updated_at": time.time()}})
        return {"ok": True, "session_id": sid, "summarized_messages": len(msgs), "summary_chars": len(summary)}

    if method == "session.undo":
        sid = _sid(params)
        msgs = _messages_for(store, sid, limit=1000)
        if not msgs:
            raise ContractValidationError(4004, "No turns available to undo.")
        last = msgs[-1]
        entry = {"message_id": last.get("id") or last.get("message_id") or f"idx_{len(msgs)-1}", "role": last.get("role"), "at": time.time()}
        state.update_section("session_undo_stack", lambda s: {**s, sid: [*(s.get(sid) or []), entry]})
        return {"ok": True, "session_id": sid, "undone": entry, "removed": 1, "non_destructive": True}

    if method.startswith("session.foreign."):
        return _handle_foreign_session_ws_rpc(method, params, store=store, state=state)

    return None


def _list_merged_projects(state: PhoneBridgeState, projects_repo: Any, store: Any) -> dict[str, Any]:
    repo = _resolve_projects_repo(projects_repo, store)
    by_id: dict[str, dict[str, Any]] = {}
    state_projs = state.get_section("projects") or {}
    if repo is not None and callable(getattr(repo, "list_projects", None)):
        try:
            for row in repo.list_projects() or []:
                if not isinstance(row, Mapping):
                    continue
                norm = _project_from_repo(row)
                st_row = state_projs.get(norm["id"])
                if isinstance(st_row, Mapping):
                    if st_row.get("archived"):
                        continue
                    if st_row.get("primary"):
                        norm["primary"] = True
                    if st_row.get("active"):
                        norm["active"] = True
                by_id[norm["id"]] = norm
        except Exception:
            _LOG.debug("Failed to list projects from ProjectsRepository", exc_info=True)
    for v in state_projs.values():
        if isinstance(v, Mapping) and not v.get("archived"):
            norm = _norm_project(v)
            by_id.setdefault(norm["id"], norm)
    items = list(by_id.values())
    meta_active = str((state.get_section("project_meta") or {}).get("active_project_id") or "").strip() or None
    active_id = meta_active or next((str(p.get("id") or "") for p in items if p.get("primary") or p.get("active")), None) or None
    return {"projects": items, "active_id": active_id}


def handle_profiles_projects_rollback_ws_rpc(
    method: str,
    params: Mapping[str, Any],
    *,
    store: Any,
    state: PhoneBridgeState,
    workspace_root: Path,
    caller: Any = None,
    projects_repo: Any = None,
) -> dict[str, Any] | None:
    """Handle profiles.*, projects.*, and rollback.{diff,restore} WS RPC methods."""
    if method == "profiles.describe":
        pid = str(params.get("profile") or params.get("id") or "default").strip()
        profs = state.get_section("profiles") or {}
        if pid == "default" and pid not in profs:
            return {"id": "default", "name": "default", "model": {"provider": "", "default": ""}, "description": "Jaeger default profile", "backend": "jaeger"}
        item = profs.get(pid)
        if not isinstance(item, dict):
            raise ContractValidationError(4004, f"Profile '{pid}' not found")
        raw_mdl = item.get("model")
        if isinstance(raw_mdl, dict):
            mdl = {"provider": str(raw_mdl.get("provider") or ""), "default": str(raw_mdl.get("default") or "")}
        elif isinstance(raw_mdl, str) and raw_mdl.strip():
            prov, sep, mname = raw_mdl.partition(":")
            mdl = {"provider": prov if sep else "", "default": mname if sep else raw_mdl}
        else:
            mdl = {"provider": "", "default": ""}
        return {**item, "id": pid, "name": str(item.get("name") or pid), "model": mdl}

    if method == "profiles.create":
        actor = str(getattr(caller, "actor", "") or "")
        scopes = getattr(caller, "scopes", frozenset()) or frozenset()
        if actor.startswith("owner:phone:") and "phone:specialist" not in scopes:
            raise ContractValidationError(4003, "Phone pairing cannot create profiles.")
        name = str(params.get("name") or "").strip()
        if not name:
            raise ContractValidationError(4001, "Profile name is required")
        _check_no_secret_keys(params)
        pid = str(params.get("id") or f"prof_{uuid.uuid4().hex[:8]}").strip()
        rec = {"id": pid, "name": name[:120], "description": str(params.get("description") or "")[:500], "created_at": time.time()}
        state.update_section("profiles", lambda s: {**s, pid: rec})
        return {"ok": True, "name": rec["name"], "path": str(workspace_root), "mirrored": {}, "profile": rec}

    if method == "profiles.configure":
        pid = str(params.get("profile") or params.get("id") or "default").strip()
        patch = params.get("config") if isinstance(params.get("config"), Mapping) else {k: v for k, v in params.items() if k not in ("profile", "id")}
        _check_no_secret_keys(patch)
        allowed = {k: v for k, v in patch.items() if k in ("name", "description", "model", "system_prompt", "skills", "theme", "soul", "toolsets", "mcp_servers")}
        updated = state.update_section("profiles", lambda s: {**s, pid: {**(s.get(pid) or {"id": pid}), **allowed, "updated_at": time.time()}})
        applied_flags = {k: True for k in allowed if k in ("ui_meta", "soul", "description", "model", "skills", "toolsets", "mcp_servers")}
        return {"ok": True, "applied": applied_flags, "profile": updated[pid]}

    if method == "profiles.get_asset":
        pid = str(params.get("profile") or params.get("id") or "default").strip()
        asset = str(params.get("asset") or params.get("name") or "").strip()
        if not asset:
            raise ContractValidationError(4001, "asset name is required")
        assets = (state.get_section("profile_assets") or {}).get(pid) or {}
        if asset not in assets:
            raise ContractValidationError(4004, f"Asset '{asset}' not found for profile '{pid}'")
        return {"found": True, "profile": pid, "asset": asset, "content": assets[asset]}

    if method == "profiles.set_asset":
        pid = str(params.get("profile") or params.get("id") or "default").strip()
        asset = str(params.get("asset") or params.get("name") or "").strip()
        if not asset:
            raise ContractValidationError(4001, "asset name is required")
        if any(f in asset.lower() for f in _SECRET_KEY_FRAGMENTS):
            raise ContractValidationError(4003, "Cannot store secret assets via phone WS.")
        content = str(params.get("content") or "")[:32768]
        state.update_section("profile_assets", lambda s: {**s, pid: {**(s.get(pid) or {}), asset: content}})
        return {"ok": True, "profile": pid, "asset": asset, "bytes": len(content.encode("utf-8"))}

    if method == "projects.list":
        return _list_merged_projects(state, projects_repo, store)

    if method == "projects.create":
        name = str(params.get("name") or "").strip()
        if not name:
            raise ContractValidationError(4001, "Project name is required")
        raw_path = str(params.get("path") or params.get("cwd") or ".").strip()
        resolved = _safe_workspace_path(workspace_root, raw_path)
        pid = str(params.get("id") or f"proj_{uuid.uuid4().hex[:8]}").strip()
        rec = _norm_project({"id": pid, "project_id": pid, "name": name[:120], "path": str(resolved), "root_path": str(resolved), "archived": False, "created_at": int(time.time())})
        repo = _resolve_projects_repo(projects_repo, store)
        if repo is not None and callable(getattr(repo, "create_project", None)):
            try:
                created_row = repo.create_project(name=name[:120], root_path=str(resolved), project_id=pid)
                if isinstance(created_row, Mapping):
                    rec = _project_from_repo(created_row)
            except Exception:
                _LOG.debug("Failed to persist project %s to ProjectsRepository", pid, exc_info=True)
        state.update_section("projects", lambda s: {**s, rec["id"]: rec})
        return {"ok": True, "project": rec}

    if method == "projects.get":
        pid = str(params.get("id") or params.get("project_id") or "").strip()
        repo = _resolve_projects_repo(projects_repo, store)
        if repo is not None and pid and callable(getattr(repo, "get_project", None)):
            try:
                row = repo.get_project(pid)
                if isinstance(row, Mapping):
                    return {"project": _project_from_repo(row)}
            except Exception:
                _LOG.debug("Failed to fetch project %s from ProjectsRepository", pid, exc_info=True)
        item = (state.get_section("projects") or {}).get(pid)
        if not isinstance(item, dict):
            raise ContractValidationError(4004, f"Project '{pid}' not found")
        return {"project": _norm_project(item)}

    if method == "projects.archive":
        pid = str(params.get("id") or params.get("project_id") or "").strip()
        archived = bool(params.get("archived", True))
        projs = state.get_section("projects") or {}
        base_proj = projs.get(pid)
        if not isinstance(base_proj, dict):
            repo = _resolve_projects_repo(projects_repo, store)
            if repo is not None and pid and callable(getattr(repo, "get_project", None)):
                row = repo.get_project(pid)
                if isinstance(row, Mapping):
                    base_proj = _project_from_repo(row)
        if not isinstance(base_proj, dict):
            raise ContractValidationError(4004, f"Project '{pid}' not found")
        updated = state.update_section("projects", lambda s: {**s, pid: _norm_project({**(s.get(pid) or base_proj), "archived": archived})})
        return {"ok": True, "project": updated[pid], "projects": [_norm_project(v) for v in updated.values() if isinstance(v, dict)]}

    if method == "projects.delete":
        pid = str(params.get("id") or params.get("project_id") or "").strip()
        projs = state.get_section("projects") or {}
        repo = _resolve_projects_repo(projects_repo, store)
        deleted_repo = False
        if repo is not None and pid and callable(getattr(repo, "delete_project", None)):
            try:
                deleted_repo = bool(repo.delete_project(pid))
            except Exception:
                _LOG.debug("Failed to delete project %s from ProjectsRepository", pid, exc_info=True)
        if pid not in projs and not deleted_repo:
            raise ContractValidationError(4004, f"Project '{pid}' not found")
        updated = state.update_section("projects", lambda s: {k: v for k, v in s.items() if k != pid})
        return {"ok": True, "deleted": pid, "files_deleted": False, "projects": [_norm_project(v) for v in updated.values() if isinstance(v, dict)]}

    if method == "projects.set_active":
        pid = str(params.get("id") or params.get("project_id") or "").strip()
        projs = state.get_section("projects") or {}
        exists_in_repo = False
        if pid and pid not in projs:
            repo = _resolve_projects_repo(projects_repo, store)
            if repo is not None and callable(getattr(repo, "get_project", None)):
                exists_in_repo = isinstance(repo.get_project(pid), Mapping)
        if pid and pid not in projs and not exists_in_repo:
            raise ContractValidationError(4004, f"Project '{pid}' not found")
        state.update_section("project_meta", lambda s: {**s, "active_project_id": pid})
        return {"ok": True, "active_project_id": pid}

    if method == "projects.for_cwd":
        raw_cwd = str(params.get("cwd") or ".").strip()
        target = str(_safe_workspace_path(workspace_root, raw_cwd))
        merged = _list_merged_projects(state, projects_repo, store).get("projects") or []
        for p in merged:
            if isinstance(p, dict) and p.get("path") and target.startswith(str(p["path"])):
                return {"cwd": target, "project": _norm_project(p)}
        return {"cwd": target, "project": None}

    if method == "projects.project_sessions":
        from .phone_session_usage import with_session_usage

        pid = str(params.get("id") or params.get("project_id") or "").strip()
        proj = (state.get_section("projects") or {}).get(pid)
        if not isinstance(proj, dict):
            repo = _resolve_projects_repo(projects_repo, store)
            if repo is not None and pid and callable(getattr(repo, "get_project", None)):
                row = repo.get_project(pid)
                if isinstance(row, Mapping):
                    proj = _project_from_repo(row)
        if not isinstance(proj, dict):
            raise ContractValidationError(4004, f"Project '{pid}' not found")
        cwds = state.get_section("session_cwds") or {}
        rows = store.list_sessions(limit=200) if store is not None else []
        matched = [
            with_session_usage({
                **r,
                "id": str(r.get("session_id") or r.get("id") or ""),
                "resolved_id": str(r.get("session_id") or r.get("id") or ""),
                "_lineage_root_id": str(r.get("session_id") or r.get("id") or ""),
                "root_title": str(r.get("title") or ""),
            })
            for r in (rows or [])
            if isinstance(r, dict) and str(cwds.get(r.get("session_id"), "")).startswith(str(proj.get("path", "")))
        ]
        return {"project_id": pid, "sessions": matched, "count": len(matched)}

    if method == "projects.discover_repos":
        root = workspace_root.resolve()
        repos: list[dict[str, str]] = []
        if (root / ".git").exists():
            repos.append({"name": root.name, "path": str(root), "root": str(root)})
        if root.exists():
            for child in sorted(root.iterdir()):
                if child.is_dir() and not child.name.startswith(".") and (child / ".git").exists():
                    repos.append({"name": child.name, "path": str(child), "root": str(child)})
                if len(repos) >= 64:
                    break
        return {"repos": repos, "count": len(repos)}

    if method == "projects.record_repos":
        raw_repos = params.get("repos") or []
        if not isinstance(raw_repos, list):
            raise ContractValidationError(4001, "repos must be a list")
        saved = []
        for r in raw_repos[:64]:
            rpath = str(r.get("path") or r.get("root") if isinstance(r, dict) else r).strip()
            if rpath:
                resolved = _safe_workspace_path(workspace_root, rpath)
                saved.append({"name": resolved.name, "path": str(resolved), "root": str(resolved)})
        state.update_section("project_meta", lambda s: {**s, "recorded_repos": saved})
        return {"ok": True, "accepted": True, "repos": saved, "count": len(saved)}

    if method == "rollback.diff":
        cid = str(params.get("checkpoint_id") or params.get("id") or "").strip()
        if cid:
            cps = state.get_section("checkpoints") or {}
            cp = cps.get(cid)
            if not isinstance(cp, dict):
                raise ContractValidationError(4004, f"Checkpoint '{cid}' not found")
            return {"checkpoint_id": cid, "diff": str(cp.get("diff") or ""), "summary": cp.get("summary") or ""}
        proc = subprocess.run(["git", "-C", str(workspace_root), "diff", "--stat"], capture_output=True, text=True, timeout=5, check=False)
        return {"checkpoint_id": None, "diff": proc.stdout[:16384], "git_ok": proc.returncode == 0}

    if method == "rollback.restore":
        cid = str(params.get("checkpoint_id") or params.get("id") or "").strip()
        cps = state.get_section("checkpoints") or {}
        cp = cps.get(cid)
        if not isinstance(cp, dict):
            raise ContractValidationError(4004, f"Checkpoint '{cid}' not found")
        state.update_section("rollback_history", lambda s: {**s, "last_restored": {"checkpoint_id": cid, "at": time.time()}})
        return {"ok": True, "success": True, "checkpoint_id": cid, "restored_at": time.time()}

    return None
