"""Comprehensive tests for Jaeger's extended phone WebSocket JSON-RPC handlers."""
from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

import pytest

from jaeger_gateway.contracts import ContractValidationError
from jaeger_gateway.phone_api_state import PhoneBridgeState
from jaeger_gateway.phone_ws_rpc_dispatch import (
    EXTENDED_PHONE_WS_METHODS,
    JAEGER_BACKED_WS_METHODS,
    POLICY_BLOCKED_WS_METHODS,
    UNSUPPORTED_WS_METHODS,
    dispatch_extended_phone_ws_rpc,
)


class _FakeStore:
    def __init__(self) -> None:
        self.sessions: dict[str, dict[str, Any]] = {
            "s1": {"session_id": "s1", "title": "Main", "status": "idle", "metadata": {}},
        }
        self.messages: dict[str, list[dict[str, Any]]] = {
            "s1": [
                {"id": "m1", "role": "user", "content": "Hello Jaeger"},
                {"id": "m2", "role": "assistant", "content": "Hi Matthew!"},
            ]
        }

    def health_check(self) -> dict[str, Any]:
        return {"ok": True}

    def get_session(self, sid: str) -> dict[str, Any] | None:
        return self.sessions.get(sid)

    def list_sessions(self, *, limit: int = 50) -> list[dict[str, Any]]:
        return list(self.sessions.values())[:limit]

    def create_session(self, *, title: str = "New Chat") -> dict[str, Any]:
        sid = f"s{len(self.sessions) + 1}"
        rec = {"session_id": sid, "title": title, "status": "idle", "metadata": {}}
        self.sessions[sid] = rec
        self.messages[sid] = []
        return rec

    def rename_session(self, sid: str, title: str) -> dict[str, Any] | None:
        if sid in self.sessions:
            self.sessions[sid]["title"] = title
            return self.sessions[sid]
        return None

    def history_page(self, sid: str, *, limit: int = 500) -> dict[str, Any]:
        return {"messages": list(self.messages.get(sid, []))[:limit]}

    def append_message(self, sid: str, *, role: str, content: str) -> None:
        self.messages.setdefault(sid, []).append({"id": f"m{len(self.messages[sid]) + 1}", "role": role, "content": content})

    def list_scheduled_jobs(self) -> list[dict[str, Any]]:
        return [{"job_id": "j1", "prompt": "daily check", "enabled": True}]


class _FakeAuthority:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def dispatch(self, method: str, params: dict[str, Any], _sub: Any, *, caller: Any = None) -> dict[str, Any]:
        self.calls.append((method, dict(params)))
        return {"ok": True, "dispatched": method}


def _call(
    method: str,
    params: dict[str, Any],
    *,
    store: _FakeStore,
    auth: _FakeAuthority,
    state: PhoneBridgeState,
    ws: Path,
) -> dict[str, Any]:
    res = dispatch_extended_phone_ws_rpc(
        method,
        params,
        store=store,
        authority=auth,
        caller=None,
        state=state,
        workspace_root=ws,
        tools_provider=lambda: {"read_file": {}, "search": {}},
    )
    assert res is not None, f"Method {method} returned None"
    return res


def test_session_extended_ws_rpcs(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "sub").mkdir()
    store, auth, state = _FakeStore(), _FakeAuthority(), PhoneBridgeState(tmp_path / "state")

    st = _call("session.status", {"session_id": "s1"}, store=store, auth=auth, state=state, ws=ws)
    assert st["session_id"] == "s1" and st["message_count"] == 2

    mr = _call("session.most_recent", {}, store=store, auth=auth, state=state, ws=ws)
    assert mr["session_id"] == "s1"

    sv = _call("session.save", {"session_id": "s1", "title": "Renamed"}, store=store, auth=auth, state=state, ws=ws)
    assert sv["ok"] is True and sv["title"] == "Renamed"

    hd = _call("session.set_hidden", {"session_id": "s1", "hidden": True}, store=store, auth=auth, state=state, ws=ws)
    assert hd["hidden"] is True

    cwd = _call("session.cwd.set", {"session_id": "s1", "cwd": "sub"}, store=store, auth=auth, state=state, ws=ws)
    assert cwd["cwd"].endswith("/sub")
    with pytest.raises(ContractValidationError) as exc:
        _call("session.cwd.set", {"session_id": "s1", "cwd": "../../etc"}, store=store, auth=auth, state=state, ws=ws)
    assert exc.value.code == 4003

    stats = _call("session.events.stats", {"session_id": "s1"}, store=store, auth=auth, state=state, ws=ws)
    assert stats["total_events"] == 2 and stats["by_role"]["user"] == 1

    ctx = _call("session.context_breakdown", {"session_id": "s1"}, store=store, auth=auth, state=state, ws=ws)
    assert ctx["message_count"] == 2 and ctx["total_chars"] > 0

    br = _call("session.branch", {"session_id": "s1", "up_to_index": 0}, store=store, auth=auth, state=state, ws=ws)
    assert br["ok"] is True and br["copied_messages"] == 1 and br["session_id"] != "s1"

    brw = _call("session.branch_whole", {"session_id": "s1"}, store=store, auth=auth, state=state, ws=ws)
    assert brw["copied_messages"] == 2

    intr = _call("session.interrupt", {"session_id": "s1"}, store=store, auth=auth, state=state, ws=ws)
    assert intr["interrupted"] is True and auth.calls[-1][0] == "prompt.stop"

    ctl = _call("session.control", {"session_id": "s1", "action": "lock"}, store=store, auth=auth, state=state, ws=ws)
    assert ctl["locked"] is True

    comp = _call("session.compress", {"session_id": "s1"}, store=store, auth=auth, state=state, ws=ws)
    assert comp["summarized_messages"] == 2

    undo = _call("session.undo", {"session_id": "s1"}, store=store, auth=auth, state=state, ws=ws)
    assert undo["ok"] is True and undo["non_destructive"] is True

    state.set_section("imported_sessions", {"f1": {"title": "Foreign", "messages": [{"role": "user", "content": "hi"}]}})
    fl = _call("session.foreign.list", {}, store=store, auth=auth, state=state, ws=ws)
    assert fl["count"] == 1
    fp = _call("session.foreign.preview", {"id": "f1"}, store=store, auth=auth, state=state, ws=ws)
    assert fp["title"] == "Foreign"
    fi = _call("session.foreign.import", {"id": "f1"}, store=store, auth=auth, state=state, ws=ws)
    assert fi["imported_messages"] == 1


def test_profiles_projects_rollback_and_groups_ws_rpcs(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "repo1" / ".git").mkdir(parents=True)
    store, auth, state = _FakeStore(), _FakeAuthority(), PhoneBridgeState(tmp_path / "state")

    # Profiles
    pc = _call("profiles.create", {"name": "Builder"}, store=store, auth=auth, state=state, ws=ws)
    pid = pc["profile"]["id"]
    assert _call("profiles.describe", {"id": pid}, store=store, auth=auth, state=state, ws=ws)["name"] == "Builder"
    assert _call("profiles.configure", {"id": pid, "description": "Coder"}, store=store, auth=auth, state=state, ws=ws)["profile"]["description"] == "Coder"
    with pytest.raises(ContractValidationError) as exc:
        _call("profiles.configure", {"id": pid, "api_key": "sk-bad"}, store=store, auth=auth, state=state, ws=ws)
    assert exc.value.code == 4003
    _call("profiles.set_asset", {"id": pid, "asset": "persona", "content": "concise"}, store=store, auth=auth, state=state, ws=ws)
    assert _call("profiles.get_asset", {"id": pid, "asset": "persona"}, store=store, auth=auth, state=state, ws=ws)["content"] == "concise"

    # Projects
    pr = _call("projects.create", {"name": "Repo1", "path": "repo1"}, store=store, auth=auth, state=state, ws=ws)
    pr_id = pr["project"]["id"]
    assert _call("projects.get", {"id": pr_id}, store=store, auth=auth, state=state, ws=ws)["project"]["name"] == "Repo1"
    assert _call("projects.set_active", {"id": pr_id}, store=store, auth=auth, state=state, ws=ws)["active_project_id"] == pr_id
    assert _call("projects.for_cwd", {"cwd": "repo1"}, store=store, auth=auth, state=state, ws=ws)["project"]["id"] == pr_id
    disc = _call("projects.discover_repos", {}, store=store, auth=auth, state=state, ws=ws)
    assert any(r["name"] == "repo1" for r in disc["repos"])
    assert _call("projects.archive", {"id": pr_id, "archived": True}, store=store, auth=auth, state=state, ws=ws)["project"]["archived"] is True
    assert _call("projects.delete", {"id": pr_id}, store=store, auth=auth, state=state, ws=ws)["files_deleted"] is False
    assert (ws / "repo1").exists()

    # Rollback
    state.set_section("checkpoints", {"cp1": {"diff": "+hello", "summary": "snap"}})
    assert _call("rollback.diff", {"id": "cp1"}, store=store, auth=auth, state=state, ws=ws)["diff"] == "+hello"
    assert _call("rollback.restore", {"id": "cp1"}, store=store, auth=auth, state=state, ws=ws)["ok"] is True

    # Groups
    gc = _call("groups.create", {"name": "Eng", "members": ["a", "b"]}, store=store, auth=auth, state=state, ws=ws)
    gid = gc["group"]["id"]
    assert _call("groups.list_all", {}, store=store, auth=auth, state=state, ws=ws)["count"] == 1
    assert _call("groups.send", {"group_id": gid, "text": "ship it"}, store=store, auth=auth, state=state, ws=ws)["message_count"] == 1
    assert _call("groups.stop", {"group_id": gid}, store=store, auth=auth, state=state, ws=ws)["status"] == "stopped"
    att = _call("groups.attachment.upload", {"group_id": gid, "filename": "note.txt", "content": "abc"}, store=store, auth=auth, state=state, ws=ws)
    dl = _call("groups.attachment.download", {"attachment_id": att["attachment"]["id"]}, store=store, auth=auth, state=state, ws=ws)
    assert dl["content"] == "abc"
    inv = _call("groups.peer.invite", {"group_id": gid}, store=store, auth=auth, state=state, ws=ws)
    iid = inv["invite"]["invite_id"]
    assert _call("groups.peer.register", {"invite_id": iid, "peer_name": "mac"}, store=store, auth=auth, state=state, ws=ws)["peer"]["peer_name"] == "mac"
    assert _call("groups.peer.revoke", {"invite_id": iid}, store=store, auth=auth, state=state, ws=ws)["peer"]["revoked"] is True
    assert _call("groups.disband", {"group_id": gid}, store=store, auth=auth, state=state, ws=ws)["disbanded"] == gid


def test_ops_media_system_and_honest_blocks(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "hello.txt").write_text("hello world", encoding="utf-8")
    (ws / "skills").mkdir()
    (ws / "skills" / "demo").mkdir()
    (ws / "plugins").mkdir()
    (ws / "plugins" / "plugA").mkdir()
    store, auth, state = _FakeStore(), _FakeAuthority(), PhoneBridgeState(tmp_path / "state")

    _check_config(store, auth, state, ws)
    _check_tools_and_commands(store, auth, state, ws)
    _check_attachments(store, auth, state, ws)
    _check_system(store, auth, state, ws)
    _check_rejected_methods(store, auth, state, ws)


def _check_config(store: _FakeStore, auth: _FakeAuthority, state: PhoneBridgeState, ws: Path) -> None:
    assert _call("config.set", {"key": "theme", "value": "dark"}, store=store, auth=auth, state=state, ws=ws)["ok"] is True
    assert _call("config.show", {}, store=store, auth=auth, state=state, ws=ws)["overrides"]["theme"] == "dark"
    with pytest.raises(ContractValidationError) as exc:
        _call("config.set", {"key": "openai_api_key", "value": "sk-123"}, store=store, auth=auth, state=state, ws=ws)
    assert exc.value.code == 4003


def _check_tools_and_commands(store: _FakeStore, auth: _FakeAuthority, state: PhoneBridgeState, ws: Path) -> None:
    assert "demo" in _call("skills.reload", {}, store=store, auth=auth, state=state, ws=ws)["skills"]
    assert "read_file" in _call("tools.show", {}, store=store, auth=auth, state=state, ws=ws)["tools"]
    assert _call("tools.configure", {"toolset": "web", "enabled": True}, store=store, auth=auth, state=state, ws=ws)["ok"] is True
    assert _call("cron.manage", {"action": "list"}, store=store, auth=auth, state=state, ws=ws)["count"] == 1
    assert "plugA" in _call("plugins.catalog.lookup", {"query": "plug"}, store=store, auth=auth, state=state, ws=ws)["plugins"]
    assert any(m["path"] == "hello.txt" for m in _call("complete.path", {"prefix": "hel"}, store=store, auth=auth, state=state, ws=ws)["matches"])
    assert any(m["name"] == "/status" for m in _call("complete.slash", {"prefix": "/st"}, store=store, auth=auth, state=state, ws=ws)["matches"])
    assert _call("command.dispatch", {"command": "/status"}, store=store, auth=auth, state=state, ws=ws)["status"] == "ok"
    assert _call("prompt.background", {"session_id": "s1", "text": "bg task"}, store=store, auth=auth, state=state, ws=ws)["ok"] is True
    react_res = _call("message.react", {"session_id": "s1", "message_id": "m1", "emoji": "👍"}, store=store, auth=auth, state=state, ws=ws)
    assert any((r == "👍" or (isinstance(r, dict) and r.get("emoji") == "👍")) for r in react_res["reactions"])


def _check_attachments(store: _FakeStore, auth: _FakeAuthority, state: PhoneBridgeState, ws: Path) -> None:
    fa = _call("file.attach", {"path": "hello.txt"}, store=store, auth=auth, state=state, ws=ws)
    assert fa["attachment"]["name"] == "hello.txt"
    b64 = base64.b64encode(b"PNGDATA").decode("ascii")
    ia = _call("image.attach_bytes", {"filename": "pic.png", "data_base64": b64, "mime_type": "image/png"}, store=store, auth=auth, state=state, ws=ws)
    aid = ia["attachment"]["id"]
    assert _call("image.render", {"id": aid}, store=store, auth=auth, state=state, ws=ws)["data_base64"] == b64
    det = _call("image.detach", {"id": aid}, store=store, auth=auth, state=state, ws=ws)
    assert det["detached"] in (True, aid)
    phone = _call("image.attach_bytes", {"filename": "pic.png", "content_base64": b64, "session_id": "s1"}, store=store, auth=auth, state=state, ws=ws)
    assert phone["attachment"]["session_id"] == "s1"
    assert Path(phone["attachment"]["path"]).read_bytes() == b"PNGDATA"
    assert _call("input.detect_drop", {"text": "hello.txt\n../../etc/passwd"}, store=store, auth=auth, state=state, ws=ws)["count"] == 1


def _check_system(store: _FakeStore, auth: _FakeAuthority, state: PhoneBridgeState, ws: Path) -> None:
    assert _call("machine.facts", {}, store=store, auth=auth, state=state, ws=ws)["jaeger_version"] == "0.0.9"
    assert _call("project.facts", {}, store=store, auth=auth, state=state, ws=ws)["workspace"] == str(ws.resolve())
    assert "present" in _call("system.battery", {}, store=store, auth=auth, state=state, ws=ws)
    assert _call("i18n.languages", {}, store=store, auth=auth, state=state, ws=ws)["default"] == "en"
    assert _call("setup.status", {}, store=store, auth=auth, state=state, ws=ws)["store_healthy"] is True
    assert _call("verification.status", {}, store=store, auth=auth, state=state, ws=ws)["verified"] is True
    assert _call("terminal.resize", {"cols": 120, "rows": 40}, store=store, auth=auth, state=state, ws=ws)["cols"] == 120
    assert _call("display.lease.acquire", {"holder": "iphone"}, store=store, auth=auth, state=state, ws=ws)["lease"]["active"] is True
    assert _call("onboarding.skip", {}, store=store, auth=auth, state=state, ws=ws)["skipped"] is True


def _check_rejected_methods(store: _FakeStore, auth: _FakeAuthority, state: PhoneBridgeState, ws: Path) -> None:
    # Policy-blocked secret/OAuth/vault methods MUST raise 4003
    for blocked in ("vault.list", "oauth.start", "set_api_key", "model.save_key", "connectors.connect"):
        with pytest.raises(ContractValidationError) as exc:
            _call(blocked, {}, store=store, auth=auth, state=state, ws=ws)
        assert exc.value.code == 4003, f"{blocked} expected 4003, got {exc.value.code}"

    # Hermes-only / unsupported methods MUST raise 4005 (never fake ok: true)
    for unsup in ("pet.info", "shared_metrics.status", "free_tier.status", "billing.state", "cli.exec", "shell.exec", "display.start"):
        with pytest.raises(ContractValidationError) as exc:
            _call(unsup, {}, store=store, auth=auth, state=state, ws=ws)
        assert exc.value.code == 4005, f"{unsup} expected 4005, got {exc.value.code}"


def test_extended_method_sets_are_disjoint_and_complete() -> None:
    from jaeger_gateway.phone_ws_rpc_parity import PARITY_UNSUPPORTED_BILLING_METHODS
    all_unsupported = UNSUPPORTED_WS_METHODS | PARITY_UNSUPPORTED_BILLING_METHODS
    assert not (JAEGER_BACKED_WS_METHODS & POLICY_BLOCKED_WS_METHODS)
    assert not (JAEGER_BACKED_WS_METHODS & all_unsupported)
    assert not (POLICY_BLOCKED_WS_METHODS & all_unsupported)
    assert EXTENDED_PHONE_WS_METHODS == (JAEGER_BACKED_WS_METHODS | POLICY_BLOCKED_WS_METHODS | all_unsupported)
