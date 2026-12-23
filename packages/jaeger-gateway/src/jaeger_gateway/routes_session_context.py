"""Active Context Drawer API (`GET/PUT /v1/sessions/{session_id}/context`).

Exposes every rule, skill, memory block, attached file, and history window
injected into a session so the user can inspect and toggle per-session context
items without invisible background instructions silently steering the agent.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import tempfile
from pathlib import Path
from typing import Any, Mapping

from aiohttp import web

from .routes_helpers import has_owner_access
from .workspace_intelligence import (
    WorkspaceSafetyBlockedError,
    WorkspaceValidationError,
    ensure_workspace_intelligence,
)

logger = logging.getLogger(__name__)

_OVERRIDES_FILE = "session_context_overrides.json"
_RULE_FILENAMES = ("AGENTS.md", "CLAUDE.md", ".cursorrules", "CONSTRAINTS.md")


def _est_tokens(text: str) -> int:
    s = (text or "").strip()
    return max(1, len(s) // 4) if s else 0


def _load_all_overrides(state_dir: Path | None) -> dict[str, dict[str, list[str]]]:
    if state_dir is None:
        return {}
    path = Path(state_dir) / _OVERRIDES_FILE
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.debug("Could not read %s; using empty overrides", path, exc_info=True)
        return {}
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, dict[str, list[str]]] = {}
    for sid, entry in raw.items():
        if not isinstance(sid, str) or not isinstance(entry, Mapping):
            continue
        disabled = [str(v).strip() for v in (entry.get("disabled_ids") or ()) if isinstance(v, str) and v.strip()]
        attached = [str(v).strip() for v in (entry.get("attached_files") or ()) if isinstance(v, str) and v.strip()]
        out[sid] = {"disabled_ids": sorted(set(disabled)), "attached_files": list(dict.fromkeys(attached))}
    return out


def _save_all_overrides(state_dir: Path, data: Mapping[str, Any]) -> None:
    path = Path(state_dir) / _OVERRIDES_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as fp:
        json.dump(data, fp, indent=2)
        fp.write("\n")
        tmp = fp.name
    os.replace(tmp, path)


def session_disabled_context_ids(state_dir: Path | None, session_id: str) -> set[str]:
    """Return the set of context item IDs disabled for `session_id`."""
    entry = _load_all_overrides(state_dir).get(session_id) or {}
    return set(entry.get("disabled_ids") or ())


def build_session_context_snapshot(
    *,
    session_id: str,
    state_dir: Path,
    workspace: Path | None,
    store: Any = None,
    runtime: Any = None,
) -> dict[str, Any]:
    """Build the full transparent Active Context inventory for `session_id`."""
    overrides = _load_all_overrides(state_dir).get(session_id) or {}
    disabled_ids = set(overrides.get("disabled_ids") or ())
    attached_files = list(overrides.get("attached_files") or ())
    items: list[dict[str, Any]] = []

    # 1. Core runtime truth / base prompt (always active, visible for transparency)
    items.append({
        "id": "system:core",
        "kind": "system",
        "label": "Jaeger Core Identity & Runtime Truth",
        "est_tokens": 380,
        "enabled": True,
        "removable": False,
    })

    # 2. Workspace rules files (AGENTS.md, CLAUDE.md, etc.)
    ws = Path(workspace).resolve() if workspace else None
    if ws and ws.is_dir():
        for fname in _RULE_FILENAMES:
            fpath = ws / fname
            if fpath.is_file():
                try:
                    body = fpath.read_text(encoding="utf-8", errors="ignore")[:32_000]
                except OSError:
                    logger.debug("Could not read workspace rule file %s", fpath, exc_info=True)
                    body = ""
                item_id = f"rule:{fname}"
                items.append({
                    "id": item_id,
                    "kind": "rule",
                    "label": fname,
                    "path": str(fpath),
                    "est_tokens": _est_tokens(body),
                    "enabled": item_id not in disabled_ids,
                    "removable": True,
                })

    # 3. Memory & shared lessons recall
    mem_id = "memory:recall"
    items.append({
        "id": mem_id,
        "kind": "memory",
        "label": "Memory & Shared Lessons Recall",
        "est_tokens": 220,
        "enabled": mem_id not in disabled_ids,
        "removable": True,
    })

    # 4. Active workspace skills (on-demand index)
    from jaeger_skills import is_boilerplate_auto_skill

    skills_dir = state_dir / "skills"
    if skills_dir.is_dir():
        for skill_md in sorted(skills_dir.glob("*/SKILL.md"))[:32]:
            sname = skill_md.parent.name
            try:
                body = skill_md.read_text(encoding="utf-8", errors="ignore")[:8_000]
            except OSError:
                logger.debug("Could not read skill %s", skill_md, exc_info=True)
                body = ""
            if is_boilerplate_auto_skill(sname, body):
                continue
            sid_key = f"skill:{sname}"
            items.append({
                "id": sid_key,
                "kind": "skill",
                "label": sname,
                "path": str(skill_md),
                "est_tokens": min(120, _est_tokens(body)),
                "enabled": sid_key not in disabled_ids,
                "removable": True,
            })

    # 5. Session-attached files
    for rel in attached_files:
        fid = f"file:{rel}"
        est = 0
        if ws is not None:
            cand = (ws / rel).resolve()
            if cand.is_relative_to(ws) and cand.is_file():
                try:
                    est = _est_tokens(cand.read_text(encoding="utf-8", errors="ignore")[:64_000])
                except OSError:
                    logger.debug("Could not read attached file %s", cand, exc_info=True)
        items.append({
            "id": fid,
            "kind": "file",
            "label": rel,
            "path": rel,
            "est_tokens": est,
            "enabled": fid not in disabled_ids,
            "removable": True,
        })

    # 5b. Active Workspace Intelligence context (Phase 8D — toggleable per session)
    if runtime is not None or state_dir is not None:
        try:
            wi_svc = ensure_workspace_intelligence(runtime, state_dir=state_dir, workspace=workspace)
            wi_note = wi_svc.format_volatile_workspace_note(session_id)
            if wi_note:
                wi_id = "workspace:intelligence"
                items.append({
                    "id": wi_id,
                    "kind": "workspace",
                    "label": "Active Nexus Workspace Context",
                    "est_tokens": _est_tokens(wi_note),
                    "enabled": wi_id not in disabled_ids,
                    "removable": True,
                })
        except Exception:  # noqa: BLE001
            logger.debug("Workspace intelligence snapshot skipped for %s", session_id, exc_info=True)

    # 6. History summary
    msg_count = 0
    hist_tokens = 0
    if store is not None and hasattr(store, "list_messages"):
        try:
            msgs = store.list_messages(session_id, latest=True, limit=64)
            msg_count = len(msgs)
            hist_tokens = sum(_est_tokens(str(m.get("content") or "")) for m in msgs if isinstance(m, Mapping))
        except Exception:  # noqa: BLE001
            logger.debug("Could not count session history for %s", session_id, exc_info=True)

    active_tokens = sum(int(i["est_tokens"]) for i in items if i["enabled"]) + hist_tokens
    active_count = sum(1 for i in items if i["enabled"])
    return {
        "ok": True,
        "session_id": session_id,
        "items": items,
        "disabled_ids": sorted(disabled_ids),
        "attached_files": attached_files,
        "history_messages": msg_count,
        "history_est_tokens": hist_tokens,
        "total_est_tokens": active_tokens,
        "active_count": active_count,
        "total_count": len(items),
    }


def register_session_context_routes(
    app: web.Application,
    *,
    state_dir: Path,
    workspace: Path | None = None,
    store: Any = None,
    runtime: Any = None,
) -> None:
    """Register `GET/PUT /v1/sessions/{session_id}/context` for the Active Context Drawer."""

    async def get_context(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            raise web.HTTPForbidden()
        sid = request.match_info["session_id"].strip()
        snap = await asyncio.to_thread(
            build_session_context_snapshot,
            session_id=sid,
            state_dir=state_dir,
            workspace=workspace,
            store=store,
            runtime=runtime,
        )
        return web.json_response(snap, headers={"Cache-Control": "no-store"})

    async def put_context(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            raise web.HTTPForbidden()
        sid = request.match_info["session_id"].strip()
        try:
            body = await request.json()
        except ValueError:
            return web.json_response({"ok": False, "error": "Invalid JSON body."}, status=400)
        if not isinstance(body, Mapping):
            return web.json_response({"ok": False, "error": "JSON object required."}, status=400)

        def _update() -> dict[str, Any]:
            all_ov = _load_all_overrides(state_dir)
            cur = dict(all_ov.get(sid) or {"disabled_ids": [], "attached_files": []})
            if "disabled_ids" in body:
                vals = body["disabled_ids"]
                if not isinstance(vals, list) or not all(isinstance(v, str) for v in vals):
                    raise ValueError("disabled_ids must be a list of strings")
                cur["disabled_ids"] = sorted({v.strip() for v in vals if v.strip() and v.strip() != "system:core"})
            if "attached_files" in body:
                vals = body["attached_files"]
                if not isinstance(vals, list) or not all(isinstance(v, str) for v in vals):
                    raise ValueError("attached_files must be a list of strings")
                cur["attached_files"] = list(dict.fromkeys(v.strip() for v in vals if v.strip() and ".." not in v))
            all_ov[sid] = cur
            _save_all_overrides(state_dir, all_ov)
            return build_session_context_snapshot(
                session_id=sid, state_dir=state_dir, workspace=workspace, store=store, runtime=runtime,
            )

        try:
            snap = await asyncio.to_thread(_update)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response(snap, headers={"Cache-Control": "no-store"})

    app.router.add_get("/v1/sessions/{session_id}/context", get_context)
    app.router.add_put("/v1/sessions/{session_id}/context", put_context)

    wi_svc = ensure_workspace_intelligence(runtime, state_dir=state_dir, workspace=workspace)
    hub = getattr(runtime, "hub", None) if runtime is not None else None

    async def get_workspace_context(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            raise web.HTTPForbidden()
        sid = request.match_info["session_id"].strip()
        state = await asyncio.to_thread(wi_svc.get_state, sid)
        return web.json_response({"ok": True, **state}, headers={"Cache-Control": "no-store"})

    async def put_workspace_context(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            raise web.HTTPForbidden()
        sid = request.match_info["session_id"].strip()
        try:
            body = await request.json()
        except ValueError:
            return web.json_response({"ok": False, "error": "Invalid JSON body."}, status=400)
        if not isinstance(body, Mapping):
            return web.json_response({"ok": False, "error": "JSON object required."}, status=400)
        try:
            state = await asyncio.to_thread(wi_svc.update_state, sid, body)
        except WorkspaceValidationError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        if hub is not None:
            hub.publish(sid, "workspace.contextUpdated", state)
        return web.json_response({"ok": True, **state}, headers={"Cache-Control": "no-store"})

    async def post_workspace_command(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            raise web.HTTPForbidden()
        sid = request.match_info["session_id"].strip()
        try:
            body = await request.json()
        except ValueError:
            return web.json_response({"ok": False, "error": "Invalid JSON body."}, status=400)
        if not isinstance(body, Mapping):
            return web.json_response({"ok": False, "error": "JSON object required."}, status=400)
        kind = str(body.get("command") or body.get("kind") or "").strip()
        payload = body.get("payload") if isinstance(body.get("payload"), Mapping) else {}
        try:
            receipt, event_payload = await asyncio.to_thread(
                wi_svc.dispatch_command, sid, kind=kind, payload=payload
            )
        except WorkspaceSafetyBlockedError as exc:
            return web.json_response({"ok": False, "error": str(exc), "code": "estop_blocked"}, status=423)
        except WorkspaceValidationError as exc:
            return web.json_response({"ok": False, "error": str(exc), "code": "invalid_request"}, status=400)
        if hub is not None:
            hub.publish(sid, "workspace.command", event_payload)
        return web.json_response(
            {"ok": True, "receipt": receipt.to_dict(), "event": event_payload},
            headers={"Cache-Control": "no-store"},
        )

    app.router.add_get("/v1/sessions/{session_id}/workspace-context", get_workspace_context)
    app.router.add_put("/v1/sessions/{session_id}/workspace-context", put_workspace_context)
    app.router.add_post("/v1/sessions/{session_id}/workspace-command", post_workspace_command)
