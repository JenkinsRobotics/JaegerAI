"""Typed in-process Mail Management tools. Same add-on service; no second scheduler.

Cloud-facing results are aggregates (message_ref, flags, counts) unless include_content=True.
Writes require explicit account + RFC Message-ID and go through protection/policy.
Classifier labels never authorize a write.
"""
from __future__ import annotations

from typing import Any

from . import ToolRegFn


def _svc(runtime: Any) -> Any:
    return getattr(runtime, "mail_steward", None)


def _unavailable() -> dict[str, Any]:
    return {"ok": False, "reason": "mail_steward_unavailable", "live_operation": False}


def _mail_steward_write(runtime: Any, command: str, args: dict[str, Any]) -> dict[str, Any]:
    svc = _svc(runtime)
    if svc is None:
        return _unavailable()
    account = str(args.get("account") or "").strip()
    mid = str(args.get("rfc_message_id") or args.get("message_id") or "").strip()
    if not account or not mid:
        return {
            "ok": False,
            "reason": "account_and_rfc_message_id_required",
            "live_operation": False,
            "classifier_cannot_authorize_write": True,
        }
    out = dict(
        svc.execute_command(
            command,
            provider_or_account=account,
            rfc_message_id=mid,
            source=str(args.get("source") or "").strip() or None,
            destination=str(args.get("destination") or "").strip() or None,
            tag=str(args.get("tag") or "").strip() or None,
        )
    )
    out["classifier_cannot_authorize_write"] = True
    return out


def _register_mail_steward_write_tools(runtime: Any, reg: ToolRegFn, acct_mid: dict[str, Any]) -> None:
    write_props = {
        **acct_mid,
        "destination": {"type": "string"},
        "tag": {"type": "string"},
    }
    reg(
        "mail_move",
        "Bounded same-account file/move. Requires account + RFC Message-ID; protection/policy, not classifier labels.",
        {"type": "object", "properties": write_props, "required": ["account", "rfc_message_id", "destination"]},
        lambda args: _mail_steward_write(runtime, "move", args),
        read_only=False,
        source="jaeger-macos",
    )
    reg(
        "mail_archive",
        "Bounded same-account archive. Requires account + RFC Message-ID; policy/protection gated.",
        {"type": "object", "properties": write_props, "required": ["account", "rfc_message_id"]},
        lambda args: _mail_steward_write(runtime, "archive", args),
        read_only=False,
        source="jaeger-macos",
    )
    reg(
        "mail_delete",
        "Recoverable same-account Trash only (never permanent delete). Requires account + RFC Message-ID.",
        {"type": "object", "properties": write_props, "required": ["account", "rfc_message_id"]},
        lambda args: _mail_steward_write(runtime, "delete", args),
        read_only=False,
        source="jaeger-macos",
    )
    reg(
        "mail_tag",
        "Flag/unflag by RFC Message-ID. Protection/policy gated; classifier cannot authorize.",
        {"type": "object", "properties": {**write_props, "tag": {"type": "string", "enum": ["flagged", "unflagged"]}}, "required": ["account", "rfc_message_id", "tag"]},
        lambda args: _mail_steward_write(runtime, "tag", args),
        read_only=False,
        source="jaeger-macos",
    )


def register_mail_steward_tools(runtime: Any, reg: ToolRegFn) -> None:
    from .tools_apple_pim import _register_apple_mail_tools

    _register_apple_mail_tools(runtime, reg)

    def _mail_steward_tool(args: dict[str, Any]) -> dict[str, Any]:
        svc = _svc(runtime)
        if svc is None:
            return _unavailable()
        action = str(args.get("action") or "").strip().lower()
        auth = getattr(runtime, "mail_steward_auth", None)
        if action == "readiness":
            snap = svc.readiness()
            snap["native_auth_enabled"] = bool(getattr(auth, "enabled", False)) if auth is not None else False
            snap["native_auth_team_id"] = getattr(auth, "team_id", None) if auth is not None else None
            return snap
        if action == "run":
            return dict(svc.run_once(force=bool(args.get("force", False))))
        if action == "stop":
            disabled = svc.disable()
            return {
                "ok": True,
                "stopped": True,
                "enabled": bool(disabled.get("enabled", False)),
                "execution_mode": disabled.get("execution_mode"),
                "backend": "none",
                "live_operation": False,
            }
        return {"ok": False, "reason": "unknown_action", "action": action}

    def _discover(args: dict[str, Any]) -> dict[str, Any]:
        svc = _svc(runtime)
        if svc is None:
            return _unavailable()
        out = svc.discover_accounts()
        return out

    def _list(args: dict[str, Any]) -> dict[str, Any]:
        svc = _svc(runtime)
        if svc is None:
            return _unavailable()
        return svc.list_messages(
            account=str(args.get("account") or "").strip(),
            mailbox=str(args.get("mailbox") or "INBOX").strip() or "INBOX",
            include_content=bool(args.get("include_content", False)),
            limit=int(args.get("limit") or 25),
        )

    def _read(args: dict[str, Any]) -> dict[str, Any]:
        svc = _svc(runtime)
        if svc is None:
            return _unavailable()
        mid = str(args.get("rfc_message_id") or args.get("message_id") or "").strip()
        account = str(args.get("account") or "").strip()
        if not account or not mid:
            return {"ok": False, "reason": "account_and_rfc_message_id_required", "live_operation": False}
        return svc.read_message(
            account=account,
            rfc_message_id=mid,
            mailbox=str(args.get("mailbox") or "INBOX").strip() or "INBOX",
            include_content=bool(args.get("include_content", False)),
        )

    def _plan(args: dict[str, Any]) -> dict[str, Any]:
        svc = _svc(runtime)
        if svc is None:
            return _unavailable()
        return svc.plan_messages(
            account=str(args.get("account") or "").strip(),
            mailbox=str(args.get("mailbox") or "INBOX").strip() or "INBOX",
            include_content=bool(args.get("include_content", False)),
            limit=int(args.get("limit") or 25),
        )

    acct_mid = {
        "account": {"type": "string"},
        "rfc_message_id": {"type": "string"},
        "message_id": {"type": "string"},
        "source": {"type": "string"},
        "mailbox": {"type": "string", "default": "INBOX"},
    }

    reg(
        "mail_steward",
        "Mail Management control: readiness, run (same scheduler), or stop. Writes use mail_move/mail_archive/mail_delete/mail_tag.",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["readiness", "run", "stop"]},
                "force": {"type": "boolean", "default": False},
            },
            "required": ["action"],
        },
        _mail_steward_tool,
        read_only=False,
        source="jaeger-macos",
    )
    reg(
        "mail_discover",
        "Discover connected Apple Mail accounts via the Jaeger Mail Management add-on (aggregate identities only).",
        {"type": "object", "properties": {}},
        _discover,
        read_only=True,
        source="jaeger-macos",
    )
    reg(
        "mail_list",
        "List mailbox messages. Default: aggregate refs/flags only (no subject/sender/body for cloud).",
        {
            "type": "object",
            "properties": {
                "account": {"type": "string"},
                "mailbox": {"type": "string", "default": "INBOX"},
                "limit": {"type": "integer", "default": 25, "minimum": 1, "maximum": 100},
                "include_content": {"type": "boolean", "default": False},
            },
            "required": ["account"],
        },
        _list,
        read_only=True,
        source="jaeger-macos",
    )
    reg(
        "mail_read",
        "Read one message by account + RFC Message-ID. Default omits subject/sender/body.",
        {
            "type": "object",
            "properties": {
                **acct_mid,
                "include_content": {"type": "boolean", "default": False},
            },
            "required": ["account"],
        },
        _read,
        read_only=True,
        source="jaeger-macos",
    )
    reg(
        "mail_plan",
        "On-device policy plan (proposal only). Classifier labels cannot authorize a write.",
        {
            "type": "object",
            "properties": {
                "account": {"type": "string"},
                "mailbox": {"type": "string", "default": "INBOX"},
                "limit": {"type": "integer", "default": 25},
                "include_content": {"type": "boolean", "default": False},
            },
            "required": ["account"],
        },
        _plan,
        read_only=True,
        source="jaeger-macos",
    )
    def _index(args: dict[str, Any]) -> dict[str, Any]:
        svc = _svc(runtime)
        if svc is None:
            return _unavailable()
        action = str(args.get("action") or "status").strip().lower()
        if action == "status":
            ready = svc.readiness()
            idx = dict(ready.get("indexing") or {})
            idx["ok"] = True
            if "live_operation" not in idx:
                idx["live_operation"] = bool(ready.get("live_operation", False))
            return idx
        if action == "apply":
            return svc.apply_index(
                account=str(args.get("account") or "").strip(),
                mailbox=str(args.get("mailbox") or "INBOX").strip() or "INBOX",
                limit=int(args.get("limit") or 25),
            )
        if action == "search":
            return svc.search_index(str(args.get("query") or ""), limit=int(args.get("limit") or 25))
        return {"ok": False, "reason": "unknown_index_action"}

    reg(
        "mail_index",
        "On-device Mail index hook (account+RFC-MID key, refs/flags only). apply/search on synthetic fixtures; live indexing is pending and never auto-started.",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["status", "apply", "search"]},
                "account": {"type": "string"},
                "mailbox": {"type": "string", "default": "INBOX"},
                "query": {"type": "string"},
                "limit": {"type": "integer", "default": 25},
            },
            "required": ["action"],
        },
        _index,
        read_only=True,
        source="jaeger-macos",
    )
    def _vip_diag(_args: dict[str, Any]) -> dict[str, Any]:
        svc = _svc(runtime)
        if svc is None:
            return _unavailable()
        return {"ok": True, "live_operation": False, **svc.vip_diagnostics()}

    def _pilot(_args: dict[str, Any]) -> dict[str, Any]:
        svc = _svc(runtime)
        if svc is None:
            return _unavailable()
        return svc.pilot_status()

    reg(
        "mail_vip_diagnostics",
        "Read-only VIP source probe under the Jaeger process (modes/uid/error; never addresses).",
        {"type": "object", "properties": {}},
        _vip_diag,
        read_only=True,
        source="jaeger-macos",
    )
    reg(
        "mail_pilot",
        "Read-only four-provider archive-pilot status: blockers, clip mailboxes, live path. Does not move mail.",
        {"type": "object", "properties": {}},
        _pilot,
        read_only=True,
        source="jaeger-macos",
    )
    _register_mail_steward_write_tools(runtime, reg, acct_mid)
