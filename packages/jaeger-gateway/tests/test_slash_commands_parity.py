"""Parity tests for expanded runtime slash commands and honest Phone WS slash.exec."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import time

from jaeger_gateway.compat.hermes.phone_api_state import PhoneBridgeState
from jaeger_gateway.compat.hermes.phone_ws_rpc_dispatch import dispatch_extended_phone_ws_rpc
from jaeger_gateway.runtime_modules.turn_context_builder import try_slash_command
from jaeger_gateway.store import GatewayStore, MAIN_CHAT_SESSION_ID


class _RecordingHub:
    def __init__(self) -> None:
        self.events: list[tuple[str, str, dict]] = []

    def publish(self, session_id: str, event: str, payload: dict, *, generation: int = 0) -> None:
        self.events.append((session_id, event, dict(payload)))


class _FakeRouting:
    def __init__(self, primary: str = "codex:gpt-5.4", effort: str = "medium") -> None:
        self.primary = primary
        self.fallback = "omlx:qwen3"
        self.reasoning_effort = effort

    def load(self):
        return SimpleNamespace(
            primary=self.primary,
            fallback=self.fallback,
            reasoning_effort=self.reasoning_effort,
        )

    def update(self, **kwargs):
        if kwargs.get("reasoning_effort"):
            self.reasoning_effort = str(kwargs["reasoning_effort"])
        if kwargs.get("primary"):
            self.primary = str(kwargs["primary"])
        return SimpleNamespace(
            to_dict=lambda: {
                "primary": self.primary,
                "fallback": self.fallback,
                "reasoning_effort": self.reasoning_effort,
            }
        )


def _make_runtime(tmp_path: Path):
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    store.main_chat_session()
    store.append_message(MAIN_CHAT_SESSION_ID, "user", "Remember the orbital launch checklist alpha-9.")
    store.create_scheduled_job(session_id=MAIN_CHAT_SESSION_ID, prompt="Check nightly backups", due_at=time.time() + 300)

    routing = _FakeRouting()
    memory = SimpleNamespace(
        list_facts=lambda limit=25: [
            {"subject": "user", "key": "favorite_editor", "value": "Neovim"},
            {"subject": "project", "key": "db_engine", "value": "SQLite WAL"},
        ]
    )
    mcp = SimpleNamespace(
        list_servers_health=lambda: [{"name": "context7", "status": "connected", "connected": True}]
    )
    governor = SimpleNamespace(snapshot=lambda: {"estop_active": False})
    sandbox = SimpleNamespace(name="seatbelt")
    rt = SimpleNamespace(
        store=store,
        workspace=tmp_path,
        state_dir=tmp_path,
        routing=routing,
        model=SimpleNamespace(model_id="codex:gpt-5.4", name="codex:gpt-5.4"),
        _build_active_model=lambda: SimpleNamespace(model_id=routing.primary, name=routing.primary),
        _autonomy_mode=SimpleNamespace(value="workspace_sandbox"),
        sandbox=sandbox,
        governor=governor,
        memory=memory,
        mcp=mcp,
        routines=None,
        _started_at=time.time() - 42,
    )
    return rt, store


def test_try_slash_command_expanded_handlers(tmp_path: Path, monkeypatch) -> None:
    rt, _store = _make_runtime(tmp_path)
    hub = _RecordingHub()

    monkeypatch.setattr(
        "jaeger_gateway.runtime_modules.memory_wiki_service.discover_skills",
        lambda _rt: [{"name": "git-review", "description": "Audit git diffs cleanly."}],
    )
    monkeypatch.setattr(
        "jaeger_gateway.runtime_modules.memory_wiki_service.list_memory_facts",
        lambda _rt, limit=25: {"facts": [{"subject": "user", "key": "favorite_editor", "value": "Neovim"}]},
    )

    for cmd, expected in [
        ("/help", "/status"),
        ("/status", "JaegerAI Gateway Status"),
        ("/model", "codex:gpt-5.4"),
        ("/effort", "medium"),
        ("/effort high", "Updated reasoning effort to `high`"),
        ("/effort bogus", "Invalid reasoning effort"),
        ("/sessions", MAIN_CHAT_SESSION_ID),
        ("/search", "Usage: `/search <query>`"),
        ("/search orbital", "orbital launch checklist"),
        ("/memory", "favorite_editor"),
        ("/memory editor", "Neovim"),
        ("/skills", "git-review"),
        ("/mcp", "context7"),
        ("/cron", "Check nightly backups"),
    ]:
        res = try_slash_command(rt, MAIN_CHAT_SESSION_ID, cmd, 1, hub)
        assert res is not None, f"{cmd} was not handled"
        assert expected in res["content"], f"{cmd} output missing {expected!r}: {res['content']!r}"

    # Non-slash and unknown slash paths must fall through (return None) in chat turns.
    assert try_slash_command(rt, MAIN_CHAT_SESSION_ID, "hello world", 1, hub) is None
    assert try_slash_command(rt, MAIN_CHAT_SESSION_ID, "/Users/example/file.py", 1, hub) is None
    assert try_slash_command(rt, MAIN_CHAT_SESSION_ID, "/definitely_unknown_cmd", 1, hub) is None


def test_phone_ws_slash_exec_uses_real_handlers_and_rejects_unknown(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "phone_gateway.sqlite3")
    store.main_chat_session()
    store.append_message(MAIN_CHAT_SESSION_ID, "user", "Deploying rocket telemetry token-42.")
    state = PhoneBridgeState(tmp_path)
    state.update_section("mcp_servers", lambda _s: {"context7": {"name": "context7", "status": "connected"}})

    def _call(cmd: str) -> dict:
        res = dispatch_extended_phone_ws_rpc(
            "slash.exec",
            {"command": cmd},
            store=store,
            authority=None,
            caller=None,
            state=state,
            workspace_root=tmp_path,
            tools_provider=lambda: {"tools": [{"name": "shell"}, {"name": "read_file"}]},
            models_provider=lambda: {"active": "codex:gpt-5.4", "models": [{"id": "codex:gpt-5.4"}]},
        )
        assert res is not None
        return res

    st = _call("/status")
    assert st["ok"] is True and "JaegerAI" in st["output"]

    hp = _call("/help")
    assert hp["ok"] is True and "/effort" in hp["output"] and "/search" in hp["output"]

    md = _call("/model")
    assert md["ok"] is True and "codex:gpt-5.4" in md["output"]

    ef = _call("/effort high")
    assert ef["ok"] is True and "high" in ef["output"]
    ef_read = _call("/effort")
    assert ef_read["ok"] is True and "high" in ef_read["output"]

    se = _call("/search telemetry")
    assert se["ok"] is True and "telemetry" in se["output"]

    mc = _call("/mcp")
    assert mc["ok"] is True and "context7" in mc["output"]

    tl = _call("/tools")
    assert tl["ok"] is True and "shell" in tl["output"]

    # Unknown commands must NEVER return fake "Executed slash command: ..."
    unk = _call("/totally_fake_command")
    assert unk["ok"] is False
    assert "Executed slash command" not in str(unk.get("output") or "")
    assert "Unknown slash command" in str(unk.get("error") or "")
