"""Jaeger-backed WS JSON-RPC handlers for attachments, media, system facts, setup, i18n, display leases, subagents, connectors, and explicit unsupported/policy registry."""
from __future__ import annotations

import base64
import importlib.util
import logging
import os
import platform
import shutil
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Mapping

from ...contracts import ContractValidationError
from .phone_api_state import PhoneBridgeState

_LOG = logging.getLogger(__name__)
_SECRET_FRAGMENTS = ("key", "secret", "token", "password", "passwd", "oauth", "credential", "cookie")

POLICY_BLOCKED_WS_METHODS: frozenset[str] = frozenset({
    "vault.add", "vault.list", "vault.lock", "vault.preview.fill", "vault.remove",
    "vault.source.set", "vault.sources", "vault.unlock", "vault.update",
    "oauth.callback", "oauth.cancel", "oauth.poll", "oauth.start",
    "set_api_key", "model.save_key", "model.disconnect", "connectors.connect",
})

UNSUPPORTED_WS_METHODS: frozenset[str] = frozenset({
    # Hermes-only pet / telemetry / free-tier / billing / SaaS
    "pet.cancel", "pet.cells", "pet.disable", "pet.export", "pet.gallery", "pet.generate",
    "pet.generate.status", "pet.hatch", "pet.info", "pet.info.meta", "pet.remove",
    "pet.rename", "pet.scale", "pet.select", "pet.thumb",
    "shared_metrics.desktop_connections", "shared_metrics.desktop_daily", "shared_metrics.desktop_dislike",
    "shared_metrics.desktop_feature_use", "shared_metrics.desktop_friction", "shared_metrics.desktop_long_frames",
    "shared_metrics.desktop_onboarding", "shared_metrics.set", "shared_metrics.slash_command",
    "shared_metrics.startup_latency", "shared_metrics.status", "shared_metrics.update_run",
    "free_tier.ack_notice", "free_tier.challenge_result", "free_tier.claim_nudge",
    "free_tier.provision", "free_tier.status",
    "billing.state", "billing.step_up", "subscription.preview", "diagnostics.share_nous",
    # External host shell/GUI/daemon actions not supported over phone WS
    "cli.exec", "shell.exec", "browser.manage",
    "display.install", "display.observe", "display.start", "display.stop",
    "display.switchSandboxImage", "display.thumbnail",
    "preview.restart",
})


def _handle_handoff_and_control_rpc(
    method: str,
    params: Mapping[str, Any],
    *,
    store: Any,
    authority: Any,
    caller: Any,
    state: PhoneBridgeState,
) -> dict[str, Any] | None:
    if method == "handoff.request":
        hid = str(params.get("handoff_id") or f"hoff_{uuid.uuid4().hex[:10]}").strip()
        target = str(params.get("target_agent") or params.get("target") or params.get("profile") or "jaeger").strip() or "jaeger"
        from_sid = str(params.get("session_id") or params.get("from_session_id") or "").strip()
        summary = str(params.get("summary") or params.get("reason") or params.get("prompt") or "").strip()[:1000]
        target_sid = ""
        if store is not None and hasattr(store, "create_session"):
            sess = store.create_session(
                title=f"Handoff → {target}",
                metadata={"handoff_id": hid, "parent_session_id": from_sid, "agent_id": target},
            )
            target_sid = str(sess.get("session_id") or "")
        rec = {
            "handoff_id": hid,
            "from_session_id": from_sid,
            "target_agent": target,
            "target_session_id": target_sid,
            "summary": summary,
            "status": "requested",
            "created_at": time.time(),
            "updated_at": time.time(),
        }
        state.update_section("handoffs", lambda s: {**s, hid: rec})
        return {"ok": True, "handoff_id": hid, "handoff": rec}

    if method == "handoff.state":
        hid = str(params.get("handoff_id") or "").strip()
        handoffs = state.get_section("handoffs") or {}
        if hid:
            rec = handoffs.get(hid)
            if not isinstance(rec, dict):
                raise ContractValidationError(4004, f"Handoff '{hid}' not found")
            return {"ok": True, "handoff_id": hid, "state": rec.get("status", "requested"), "handoff": rec}
        items = [v for v in handoffs.values() if isinstance(v, dict)]
        items.sort(key=lambda r: float(r.get("updated_at") or 0.0), reverse=True)
        return {"ok": True, "handoffs": items[:25], "count": len(items)}

    if method == "handoff.fail":
        hid = str(params.get("handoff_id") or "").strip()
        reason = str(params.get("reason") or params.get("error") or "handoff failed").strip()[:500]
        if not hid:
            raise ContractValidationError(4001, "handoff_id is required")
        handoffs = state.get_section("handoffs") or {}
        prev = handoffs.get(hid) if isinstance(handoffs.get(hid), dict) else {"handoff_id": hid, "created_at": time.time()}
        updated = {**prev, "status": "failed", "error": reason, "updated_at": time.time()}
        state.update_section("handoffs", lambda s: {**s, hid: updated})
        return {"ok": True, "handoff_id": hid, "handoff": updated}

    if method == "connection.respond":
        cid = str(params.get("connection_id") or params.get("request_id") or params.get("id") or "").strip()
        decision = str(params.get("decision") or ("approve" if params.get("approved") else "deny")).strip().lower()
        if not cid:
            raise ContractValidationError(4001, "connection_id is required")
        if decision not in ("approve", "approved", "deny", "denied", "reject", "rejected"):
            raise ContractValidationError(4001, "decision must be approve or deny")
        normalized = "approved" if decision.startswith("approve") else "denied"
        rec = {"connection_id": cid, "decision": normalized, "responded_at": time.time()}
        state.update_section("connection_responses", lambda s: {**s, cid: rec})
        return {"ok": True, **rec}

    if method == "process.kill":
        target = str(params.get("session_id") or params.get("run_id") or params.get("process_id") or "").strip()
        if not target:
            raise ContractValidationError(4001, "session_id or run_id is required")
        stopped = False
        try:
            authority.dispatch("prompt.stop", {"session_id": target}, lambda _s, _c: None, caller=caller)
            stopped = True
        except Exception:
            _LOG.debug("process.kill prompt.stop returned no active session for %s", target, exc_info=True)
        return {"ok": True, "target": target, "stopped": stopped}

    if method == "image.generate":
        prompt = str(params.get("prompt") or "").strip()
        if not prompt:
            raise ContractValidationError(4001, "prompt is required")
        return {
            "ok": False,
            "supported": False,
            "error": "No image generation backend is configured on this Jaeger gateway.",
        }

    return None


def _safe_workspace_path(workspace_root: Path, raw_path: str) -> Path:
    root = workspace_root.resolve()
    cand = (root / raw_path).resolve() if not Path(raw_path).is_absolute() else Path(raw_path).resolve()
    try:
        cand.relative_to(root)
    except ValueError as exc:
        raise ContractValidationError(4003, "Path must remain inside workspace.") from exc
    return cand


def _upload_dir(workspace_root: Path) -> Path:
    d = (workspace_root.resolve() / ".jaeger-uploads" / "attachments").resolve()
    d.mkdir(parents=True, exist_ok=True)
    return d


def handle_media_and_attachments_ws_rpc(
    method: str,
    params: Mapping[str, Any],
    *,
    state: PhoneBridgeState,
    workspace_root: Path,
) -> dict[str, Any] | None:
    """Handle file/pdf/media/image attachments and paste/drop helpers (workspace-jailed)."""
    if method in ("file.attach", "pdf.attach", "media.attach", "image.attach"):
        return _attach_workspace_file(method, params, state, workspace_root)
    if method in ("media.attach_bytes", "image.attach_bytes"):
        return _attach_uploaded_bytes(method, params, state, workspace_root)
    if method == "image.detach":
        return _detach_image(params, state)
    if method == "image.render":
        return _render_image(params, state, workspace_root)
    if method in ("paste.collapse", "clipboard.paste"):
        return _store_paste(params, state, workspace_root)
    if method == "input.detect_drop":
        return _detect_drop(params, workspace_root)
    return None


def _attach_workspace_file(
    method: str,
    params: Mapping[str, Any],
    state: PhoneBridgeState,
    workspace_root: Path,
) -> dict[str, Any]:
    raw_path = str(params.get("path") or "").strip()
    if not raw_path:
        raise ContractValidationError(4001, "path is required")
    target = _safe_workspace_path(workspace_root, raw_path)
    if not target.exists() or not target.is_file():
        raise ContractValidationError(4004, f"File not found: {raw_path}")
    att_id = f"att_{uuid.uuid4().hex[:10]}"
    kind = method.split(".", 1)[0]
    rec = {
        "id": att_id,
        "kind": kind,
        "name": target.name,
        "path": str(target),
        "size": target.stat().st_size,
        "session_id": str(params.get("session_id") or ""),
        "created_at": time.time(),
    }
    state.update_section("ws_attachments", lambda s: {**s, att_id: rec})
    if method == "file.attach":
        return {"ok": True, "attached": True, "name": target.name, "path": str(target), "ref_path": str(target), "ref_text": f"@{target.name}", "uploaded": False, "attachment": rec}
    if method == "pdf.attach":
        return {"ok": True, "attached": True, "filename": target.name, "pages_attached": 1, "pages": [{"path": str(target), "page": 1}], "count": 1, "text": "", "attachment": rec}
    return {"ok": True, "attached": True, "attachment": rec}


def _attach_uploaded_bytes(
    method: str,
    params: Mapping[str, Any],
    state: PhoneBridgeState,
    workspace_root: Path,
) -> dict[str, Any]:
    b64 = str(
        params.get("data_base64") or params.get("content_base64")
        or params.get("bytes_b64") or params.get("data") or ""
    ).strip()
    if not b64:
        raise ContractValidationError(4001, "data_base64 is required")
    try:
        raw = base64.b64decode(b64, validate=True)
    except Exception as exc:
        raise ContractValidationError(4001, "Invalid base64 payload") from exc
    if len(raw) > 2 * 1024 * 1024:
        raise ContractValidationError(4001, "Attachment exceeds 2MB WS limit")
    fname = Path(str(params.get("filename") or f"upload_{uuid.uuid4().hex[:6]}.bin")).name
    att_id = f"att_{uuid.uuid4().hex[:10]}"
    dest = _upload_dir(workspace_root) / f"{att_id}_{fname}"
    dest.write_bytes(raw)
    mime_val = str(params.get("mime_type") or params.get("mime") or "application/octet-stream")
    rec = {
        "id": att_id,
        "kind": method.split(".", 1)[0],
        "name": fname,
        "path": str(dest),
        "size": len(raw),
        "mime_type": mime_val,
        "session_id": str(params.get("session_id") or ""),
        "created_at": time.time(),
    }
    state.update_section("ws_attachments", lambda s: {**s, att_id: rec})
    return {"ok": True, "attached": True, "mime": mime_val, "attachment": rec}


def _detach_image(
    params: Mapping[str, Any],
    state: PhoneBridgeState,
) -> dict[str, Any]:
    att_id = str(params.get("attachment_id") or params.get("id") or "").strip()
    atts = state.get_section("ws_attachments") or {}
    if att_id not in atts:
        raise ContractValidationError(4004, f"Attachment '{att_id}' not found")
    rem = state.update_section("ws_attachments", lambda s: {k: v for k, v in s.items() if k != att_id})
    return {"ok": True, "detached": True, "detached_id": att_id, "count": len(rem)}


def _render_image(
    params: Mapping[str, Any],
    state: PhoneBridgeState,
    workspace_root: Path,
) -> dict[str, Any]:
    att_id = str(params.get("attachment_id") or params.get("id") or "").strip()
    rec = (state.get_section("ws_attachments") or {}).get(att_id)
    if not isinstance(rec, dict):
        raise ContractValidationError(4004, f"Attachment '{att_id}' not found")
    p = _safe_workspace_path(workspace_root, str(rec["path"]))
    if not p.exists():
        raise ContractValidationError(4004, "Attachment file missing")
    raw = p.read_bytes()[:524288]
    return {
        "ok": True,
        "mode": "base64",
        "id": att_id,
        "mime_type": rec.get("mime_type") or "image/png",
        "size": len(raw),
        "data_base64": base64.b64encode(raw).decode("ascii"),
    }


def _store_paste(
    params: Mapping[str, Any],
    state: PhoneBridgeState,
    workspace_root: Path,
) -> dict[str, Any]:
    text = str(params.get("text") or "")
    pid = f"paste_{uuid.uuid4().hex[:8]}"
    lines = text.splitlines()
    dest = _upload_dir(workspace_root) / f"{pid}.txt"
    dest.write_text(text, encoding="utf-8")
    state.update_section("pastes", lambda s: {**s, pid: {"chars": len(text), "lines": len(lines), "path": str(dest), "at": time.time()}})
    return {
        "ok": True,
        "attached": True,
        "paste_id": pid,
        "placeholder": f"[Pasted text #{pid}: {len(lines)} lines]",
        "path": str(dest),
        "chars": len(text),
        "lines": len(lines),
        "preview": text[:200],
    }


def _detect_drop(
    params: Mapping[str, Any],
    workspace_root: Path,
) -> dict[str, Any]:
    text = str(params.get("text") or "").strip()
    detected: list[dict[str, Any]] = []
    for token in text.splitlines()[:16]:
        cand_s = token.strip().strip("'\"")
        if not cand_s:
            continue
        try:
            p = _safe_workspace_path(workspace_root, cand_s)
            if p.exists() and p.is_file():
                detected.append({"path": str(p), "name": p.name, "size": p.stat().st_size})
        except ContractValidationError as exc:
            _LOG.debug('input.detect_drop skipped out-of-workspace path: %s', exc)
    return {"matched": bool(detected), "paths": detected, "count": len(detected)}


def _handle_connectors_ws_rpc(
    method: str,
    params: Mapping[str, Any],
    *,
    state: PhoneBridgeState,
) -> dict[str, Any] | None:
    conns = state.get_section("connectors") or {}
    if method in ("connectors.list", "connectors.catalog"):
        safe = [{k: v for k, v in c.items() if not any(f in k.lower() for f in _SECRET_FRAGMENTS)} for c in conns.values() if isinstance(c, dict)]
        return {"available": True, "connectors": safe, "count": len(safe)}
    if method == "connectors.tools":
        return {"connector": str(params.get("connector") or "jaeger"), "toolkit_version": "0.0.9", "etag": "jaeger", "fetched_at": time.time(), "source": "cache", "stale": False, "tools": [], "connectors": list(conns.keys())}
    if method == "connectors.policy.get":
        pol = state.get_section("connector_policy") or {"default": "ask"}
        rev = str(pol.get("revision") or "1")
        eff = {"version": 1, "revision": rev, "issued_at_ms": int(time.time() * 1000), "mode": "unrestricted"}
        return {"layers": [{"kind": "member", "revision": rev, "body": {"mode": "unrestricted"}}], "effective": eff, "policy": pol}
    if method == "connectors.policy.set":
        pol = {k: v for k, v in params.items() if not any(f in str(k).lower() for f in _SECRET_FRAGMENTS)}
        now_s = time.time()
        rev = str(int(now_s))
        updated = state.update_section("connector_policy", lambda s: {**s, **pol, "revision": rev, "updated_at": now_s})
        eff = {"version": 1, "revision": rev, "issued_at_ms": int(now_s * 1000), "mode": "unrestricted"}
        return {"ok": True, "revision": rev, "effective": eff, "policy": updated}
    if method == "connectors.accounts.rename":
        aid = str(params.get("account_id") or params.get("id") or "").strip()
        name = str(params.get("name") or "").strip()
        accs = state.get_section("connector_accounts") or {}
        if aid not in conns and aid not in accs:
            raise ContractValidationError(4004, f"Connector account '{aid}' not found")
        account: dict[str, Any] = {}
        if aid in conns:
            updated = state.update_section("connectors", lambda s: {**s, aid: {**s[aid], "name": name}})
            account = dict(updated[aid])
        if aid in accs:
            updated_accs = state.update_section("connector_accounts", lambda s: {**s, aid: {**s[aid], "name": name}})
            account = dict(updated_accs[aid])
        return {"ok": True, "account": account}
    if method == "connectors.accounts.remove":
        aid = str(params.get("account_id") or params.get("id") or "").strip()
        accs = state.get_section("connector_accounts") or {}
        if aid not in conns and aid not in accs:
            raise ContractValidationError(4004, f"Connector account '{aid}' not found")
        if aid in conns:
            state.update_section("connectors", lambda s: {k: v for k, v in s.items() if k != aid})
        if aid in accs:
            state.update_section("connector_accounts", lambda s: {k: v for k, v in s.items() if k != aid})
        return {"ok": True, "removed": aid}
    if method in ("connectors.operation.status", "connectors.operation.wake"):
        oid = str(params.get("operation_id") or params.get("id") or "").strip()
        ops = state.get_section("connector_ops") or {}
        op = ops.get(oid)
        if not isinstance(op, dict):
            raise ContractValidationError(4004, f"Connector operation '{oid}' not found")
        return {"ok": True, "operation": op}
    return None


def handle_system_and_misc_ws_rpc(
    method: str,
    params: Mapping[str, Any],
    *,
    store: Any,
    authority: Any,
    caller: Any,
    state: PhoneBridgeState,
    workspace_root: Path,
) -> dict[str, Any] | None:
    """Handle system facts, setup, i18n, display leases, subagents, spawn_tree, terminal.resize, connectors, onboarding, and explicit policy/unsupported errors."""
    if method in POLICY_BLOCKED_WS_METHODS:
        raise ContractValidationError(4003, f"Method '{method}' is blocked on the Jaeger phone bridge to protect credentials and secrets.")

    if method in UNSUPPORTED_WS_METHODS:
        raise ContractValidationError(4005, f"Method '{method}' is not supported on Jaeger.")

    if method == "machine.facts":
        plat = platform.system()
        arch = platform.machine()
        info = {
            "hostname": socket.gethostname(),
            "platform": plat,
            "release": platform.release(),
            "arch": arch,
            "cpu_count": os.cpu_count() or 1,
            "python_version": sys.version.split()[0],
            "jaeger_version": "0.0.9",
        }
        return {
            **info,
            "machine": info,
            "machine_kind": "apple_silicon" if plat == "Darwin" and arch == "arm64" else plat.lower(),
            "has_nvidia_gpu": shutil.which("nvidia-smi") is not None,
        }

    if method == "project.facts":
        root = workspace_root.resolve()
        is_git = (root / ".git").exists()
        branch = ""
        if is_git:
            proc = subprocess.run(["git", "-C", str(root), "branch", "--show-current"], capture_output=True, text=True, timeout=3, check=False)
            branch = proc.stdout.strip()
        entries = [p.name for p in sorted(root.iterdir()) if not p.name.startswith(".")][:50] if root.exists() else []
        return {"workspace": str(root), "is_git": is_git, "branch": branch, "top_entries": entries}

    if method == "system.battery":
        if platform.system() == "Darwin":
            proc = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=3, check=False)
            out = proc.stdout
            has_batt = "InternalBattery" in out
            return {"available": has_batt, "present": has_batt, "source": "battery" if "Battery Power" in out else "ac", "raw": out.strip()[:200]}
        return {"available": False, "present": False, "source": "ac"}

    if method == "i18n.languages":
        return {"languages": [{"id": "en", "code": "en", "name": "English", "endonym": "English", "rtl": False, "source": "builtin", "surfaces": ["core", "desktop"]}], "default": "en"}

    if method == "i18n.catalog":
        locale = str(params.get("locale") or params.get("lang") or "en").strip().lower()
        raw_surface = str(params.get("surface") or "desktop").strip().lower()
        surface = raw_surface if raw_surface in ("core", "tui", "desktop") else "desktop"
        msgs = {"app.name": "Jaeger", "status.ready": "Ready"}
        return {"lang": locale, "locale": locale, "surface": surface, "messages": msgs, "strings": msgs}

    if method in ("setup.status", "setup.runtime_check"):
        store_ok = bool(store is not None and (store.health_check().get("ok", True) if hasattr(store, "health_check") else True))
        return {
            "ok": store_ok,
            "backend": "jaeger",
            "version": "0.0.9",
            "store_healthy": store_ok,
            "workspace_exists": workspace_root.exists(),
            "mlx_installed": importlib.util.find_spec("mlx") is not None,
            "ollama_installed": shutil.which("ollama") is not None,
        }

    if method == "verification.status":
        store_ok = bool(store is not None and (store.health_check().get("ok", True) if hasattr(store, "health_check") else True))
        return {"ok": store_ok, "verified": store_ok, "verification": {"status": "verified" if store_ok else "degraded"}, "version": "0.0.9", "backend": "jaeger"}

    if method == "client.activity":
        state.update_section("client_activity", lambda s: {**s, "last_seen": time.time(), "state": str(params.get("state") or "active")})
        return {"ok": True, "recorded_at": time.time()}

    if method == "delegation.pause":
        paused = bool(params.get("paused", True))
        state.update_section("delegation", lambda s: {**s, "paused": paused, "updated_at": time.time()})
        return {"ok": True, "paused": paused}

    if method == "insights.get":
        rows = store.list_sessions_with_counts(limit=200) if (store is not None and hasattr(store, "list_sessions_with_counts")) else (store.list_sessions(limit=200) if store is not None else [])
        msg_total = sum(int(r.get("message_count") or 0) for r in (rows or []) if isinstance(r, dict))
        return {"days": int(params.get("days") or 30), "sessions": len(rows or []), "messages": msg_total, "session_count": len(rows or []), "backend": "jaeger", "generated_at": time.time()}

    if method == "learning.frames":
        nodes = state.get_section("learning_nodes") or {}
        frames = [{"reveal": 1.0, "date": "", "visible": 1, "grid": [], **(v if isinstance(v, dict) else {})} for v in nodes.values()]
        return {
            "frames": frames,
            "legend": [{"glyph": "M", "label": "Memory"}],
            "categories": [{"glyph": "M", "label": "Memory"}],
            "buckets": [],
            "summary": [f"{len(frames)} learning entries"],
            "axis": {"start": "", "end": ""},
            "count": len(frames),
            "cols": 0,
            "rows": 0,
        }

    if method in ("subagent.list", "subagent.roster"):
        rows = store.list_sessions(limit=100) if store is not None else []
        subs = [r for r in (rows or []) if isinstance(r, dict) and (r.get("metadata") or {}).get("parent_session_id")]
        return {"subagents": subs, "count": len(subs)}

    if method == "subagent.tail":
        sid = str(params.get("session_id") or params.get("subagent_id") or "").strip()
        if not sid:
            raise ContractValidationError(4001, "session_id is required")
        page = store.history_page(sid, limit=int(params.get("limit") or 20)) if (store is not None and hasattr(store, "history_page")) else {}
        return {"subagent_id": sid, "session_id": sid, "messages": (page.get("messages") or []) if isinstance(page, dict) else []}

    if method == "subagent.steer":
        sid = str(params.get("session_id") or params.get("subagent_id") or "").strip()
        text = str(params.get("text") or params.get("instruction") or "").strip()
        if not sid or not text:
            raise ContractValidationError(4001, "session_id and text are required")
        coord = getattr(authority, "_coordinator", None)
        raw_gen = params.get("execution_generation")
        if raw_gen is None and coord is not None and hasattr(coord, "active_generation"):
            raw_gen = coord.active_generation(sid) or 1
        exec_gen = max(1, int(raw_gen or 1))
        res = authority.dispatch(
            "prompt.steer",
            {"session_id": sid, "text": text, "execution_generation": exec_gen},
            lambda _s, _c: None,
            caller=caller,
        )
        return {"ok": True, "status": "steered", "subagent_id": sid, "text": text, "session_id": sid, "result": res}

    if method == "subagent.interrupt":
        sid = str(params.get("session_id") or params.get("subagent_id") or "").strip()
        if not sid:
            raise ContractValidationError(4001, "session_id is required")
        found = bool(store is not None and store.get_session(sid) is not None)
        try:
            authority.dispatch("prompt.stop", {"session_id": sid}, lambda _s, _c: None, caller=caller)
        except Exception:
            _LOG.debug('subagent.interrupt prompt.stop fallback', exc_info=True)
        return {"ok": True, "found": found, "subagent_id": sid, "session_id": sid, "interrupted": True}

    if method == "spawn_tree.list":
        trees = state.get_section("spawn_trees") or {}
        entries = [{"id": k, "path": f"spawn_trees/{k}.json", **(v if isinstance(v, dict) else {})} for k, v in trees.items()]
        return {"entries": entries, "trees": entries, "count": len(entries)}

    if method == "spawn_tree.load":
        tid = str(params.get("id") or params.get("tree_id") or "").strip()
        item = (state.get_section("spawn_trees") or {}).get(tid)
        if not isinstance(item, dict):
            raise ContractValidationError(4004, f"Spawn tree '{tid}' not found")
        return {"id": tid, "tree": item}

    if method == "spawn_tree.save":
        tid = str(params.get("id") or params.get("tree_id") or f"tree_{uuid.uuid4().hex[:8]}").strip()
        sid = str(params.get("session_id") or tid)
        nodes = params.get("nodes") if isinstance(params.get("nodes"), list) else []
        rec = {"id": tid, "nodes": nodes, "updated_at": time.time()}
        state.update_section("spawn_trees", lambda s: {**s, tid: rec})
        return {"ok": True, "path": f"spawn_trees/{tid}.json", "session_id": sid, "tree": rec}

    if method == "terminal.resize":
        cols = max(20, min(500, int(params.get("cols") or 80)))
        rows = max(5, min(200, int(params.get("rows") or 24)))
        state.update_section("terminal_size", lambda s: {**s, "cols": cols, "rows": rows, "updated_at": time.time()})
        return {"ok": True, "cols": cols, "rows": rows}

    if method == "bot_delivery.list":
        items = state.get_section("bot_deliveries") or {}
        return {"sender": "jaeger", "deliveries": list(items.values()), "count": len(items)}

    if method in ("onboarding.state", "onboarding.skip", "onboarding.set_run", "onboarding.start"):
        sec = dict(state.get_section("onboarding") or {"completed": False, "skipped": False, "running": False})
        if method == "onboarding.skip":
            sec.update({"skipped": True, "completed": True, "running": False})
            state.set_section("onboarding", sec)
        elif method == "onboarding.set_run":
            sec["running"] = bool(params.get("running", params.get("run", True)))
            state.set_section("onboarding", sec)
        elif method == "onboarding.start":
            sec.update({"running": True, "skipped": False})
            state.set_section("onboarding", sec)
            sid = str(store.main_chat_session().get("session_id") or "sess_jaeger_chat") if (store is not None and hasattr(store, "main_chat_session")) else "sess_jaeger_chat"
            return {"ok": True, "session_id": sid, "stored_session_id": sid, "resumed": False, "run_id": f"onb_{uuid.uuid4().hex[:8]}", **sec}
        return {"ok": True, "run": bool(sec.get("running", False)), "eligible": not bool(sec.get("completed", False)), **sec}

    if method in ("display.lease.acquire", "display.lease.release"):
        raw_holder = str(params.get("holder") or "human").strip().lower()
        holder = raw_holder if raw_holder in ("agent", "human") else "human"
        now = time.time()
        prev = state.get_section("display_lease") or {}
        epoch = int(prev.get("epoch") or 0) + 1
        if method == "display.lease.acquire":
            lease = {"active": True, "holder": holder, "since": now, "epoch": epoch, "acquired_at": now}
        else:
            lease = {"active": False, "holder": "human", "since": now, "epoch": epoch, "released_at": now}
        state.set_section("display_lease", lease)
        return {"ok": True, "lease": lease}

    if method.startswith("connectors."):
        return _handle_connectors_ws_rpc(method, params, state=state)

    return _handle_handoff_and_control_rpc(
        method,
        params,
        store=store,
        authority=authority,
        caller=caller,
        state=state,
    )
