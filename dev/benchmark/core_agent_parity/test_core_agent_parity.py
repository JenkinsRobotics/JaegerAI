"""Permanent Core Agent Fundamentals & Hermes Parity acceptance suite.

Exercises isolated runtime state (SQLite WAL in tmp_path) with zero live
Gateway mutations and zero unapproved inference charges.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from jaeger_authority import OWNER_MANAGEMENT_TOOL_IDS, canonical_tool_id
from jaeger_gateway.client_controls import requires_owner_context
from jaeger_gateway.runtime_modules.settings_control_service import (
    SettingsHistoryStore,
    apply_settings_change,
    detect_config_conflicts,
    diff_saved_vs_running,
    explain_active_route,
    explain_setting,
    inspect_capabilities,
    inspect_settings,
    rollback_settings,
)
from jaeger_gateway.runtime_modules.turn_context_builder import volatile_turn_tail
from jaeger_loop.toolsets import DomainToolsetRouter


@dataclass
class _RoutingCfg:
    primary: str = "chatgpt:gpt-5.4"
    primary_pinned: bool = True
    reasoning_effort: str = "medium"
    fallback: str = "omlx:qwen3-4b"
    coding_model: str = "chatgpt:gpt-5.4"
    research_model: str = ""
    background: str = "omlx:qwen3-4b"
    vision: str = ""
    routing_mode: str = "hybrid"
    jev_decider_model: str = ""
    jev_local_model: str = "omlx:qwen3-4b"
    jev_cloud_model: str = "chatgpt:gpt-5.4"
    jev_min_confidence: float = 0.7
    jev_sensitive_local_only: bool = True
    daily_cloud_budget_usd: float = 10.0
    autonomous_cloud_budget_usd: float = 2.0
    overnight_local_first: bool = True
    quiet_start_hour: int = 23
    quiet_end_hour: int = 7
    ram_pressure_cloud_threshold_pct: float = 82.0
    provider_error_circuit_threshold: int = 3

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class _RoutingStore:
    def __init__(self) -> None:
        self._cfg = _RoutingCfg()

    def load(self) -> _RoutingCfg:
        return self._cfg

    def update(self, **kwargs: Any) -> _RoutingCfg:
        for k, v in kwargs.items():
            if v is not None and hasattr(self._cfg, k):
                setattr(self._cfg, k, v)
        return self._cfg


class _IsolatedGatewayStore:
    """Real SQLite WAL store backing nexus_preferences, sessions, and messages."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("CREATE TABLE IF NOT EXISTS nexus_preferences (id INTEGER PRIMARY KEY, payload TEXT NOT NULL)")
            conn.execute("CREATE TABLE IF NOT EXISTS sessions (session_id TEXT PRIMARY KEY, metadata_json TEXT NOT NULL)")
            conn.execute(
                "INSERT OR IGNORE INTO sessions(session_id, metadata_json) VALUES (?, ?)",
                ("sess_jaeger_chat", json.dumps({})),
            )
            conn.execute(
                "INSERT OR IGNORE INTO sessions(session_id, metadata_json) VALUES (?, ?)",
                ("sess_other", json.dumps({})),
            )

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(str(self._db_path))

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT metadata_json FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
        if row is None:
            return None
        return {"session_id": session_id, "metadata": json.loads(row[0])}

    def update_session_preferences(self, session_id: str, *, model: str | None, workspace: str | None) -> bool:
        sess = self.get_session(session_id)
        if sess is None:
            return False
        meta = dict(sess["metadata"])
        if model is not None:
            meta["model"] = model
        with self._connect() as conn:
            conn.execute(
                "UPDATE sessions SET metadata_json = ? WHERE session_id = ?",
                (json.dumps(meta), session_id),
            )
        return True

    def list_messages(self, session_id: str, *, latest: bool = True, limit: int = 64) -> list[dict[str, Any]]:
        return [
            {"role": "user", "content": "What model are you using right now?"},
            {"role": "assistant", "content": "Checking live runtime state."},
        ]


class _FakeModel:
    def __init__(self, model_id: str, *, context_window: int = 128000) -> None:
        self.model_id = model_id
        self.name = model_id
        self.context_window = context_window


class _Bus:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def publish(self, name: str, payload: dict[str, Any]) -> None:
        self.events.append((name, payload))


def _build_runtime(tmp_path: Path, *, estop: bool = False) -> SimpleNamespace:
    routing = _RoutingStore()
    store = _IsolatedGatewayStore(tmp_path / "gateway.sqlite3")
    bus = _Bus()
    tools = SimpleNamespace(
        list_tools=lambda limit=100: [
            {"name": "jaeger_settings_inspect", "read_only": True, "source": "jaeger-gateway"},
            {"name": "jaeger_settings_update", "read_only": False, "source": "jaeger-gateway"},
            {"name": "self_health", "read_only": False, "source": "jaeger-gateway"},
            {"name": "read_file", "read_only": True, "source": "jaeger-tools"},
        ]
    )
    rt = SimpleNamespace(
        state_dir=tmp_path,
        portable_core=False,
        routing=routing,
        store=store,
        global_bus=bus,
        tools=tools,
        memory=object(),
        learning=object(),
        world=object(),
        autodream=object(),
        avatar_link=object(),
        avatar_performer=object(),
        youtube=object(),
        browser_manager=object(),
        channels=object(),
        jp01=object(),
        governor=SimpleNamespace(snapshot=lambda: {"estop_active": estop}),
        skills=SimpleNamespace(list_skills=lambda: [{"name": "ux-audit"}, {"name": "jaeger-design-gate"}]),
        mcp=SimpleNamespace(list_servers=lambda: [{"name": "context7", "connected": True, "enabled": True}]),
        model=_FakeModel("chatgpt:gpt-5.4"),
        _autonomy_mode=SimpleNamespace(value="balanced"),
        _elevated_mode=False,
        sandbox=SimpleNamespace(name="workspace_write"),
        _boot_app_version="0.0.9",
        _boot_git_commit="e848ec996",
        nudges=SimpleNamespace(consume_hint=lambda _sid: ""),
        subagents=SimpleNamespace(list_agents=lambda **_kw: [{"agent_id": "sub_1", "status": "running", "title": "Nightly audit"}]),
        task_board=SimpleNamespace(list_items=lambda **_kw: []),
        check_backs=SimpleNamespace(list_items=lambda **_kw: []),
        mailbox=SimpleNamespace(drain=lambda _sid: []),
        _last_turn_execution={
            "sess_jaeger_chat": {
                "session_id": "sess_jaeger_chat",
                "requested_model": "chatgpt:gpt-5.4",
                "resolved_model": "chatgpt:gpt-5.4",
                "actual_model": "omlx:qwen3-4b",
                "provider_confirmed": True,
                "fallback_occurred": True,
                "task_route": "default",
            }
        },
    )
    rt._build_active_model = lambda explicit_model_id=None, **_kw: _FakeModel(
        explicit_model_id or routing.load().primary
    )
    return rt


@pytest.mark.parametrize(
    "prompt",
    [
        "What model are you using?",
        "Who is your provider?",
        "Are you running locally?",
        "What reasoning level are you using?",
        "Are you using my subscription or an API?",
        "Did you fall back to another model?",
        "Why did you choose this model?",
        "What version of Jaeger are you?",
        "What tools do you currently have?",
        "What can you do?",
        "What can you not do?",
        "How much context do you have remaining?",
        "Show me your settings.",
        "What settings can I change?",
        "Switch to a different model for this conversation.",
        "Set your reasoning effort to high.",
        "Show me your fallback configuration.",
        "Restore my previous configuration.",
        "Explain this setting before changing it.",
        "Change your theme.",
        "Show me the difference between saved and running settings.",
    ],
)
def test_phase1_and_phase2_required_prompts_route_to_settings_runtime_tools(prompt: str) -> None:
    router = DomainToolsetRouter()
    plan = router.select(
        prompt,
        available_tools=("jaeger_settings_inspect", "jaeger_settings_update", "self_health", "shell"),
    )
    assert "settings_runtime" in plan.domains, f"Prompt missed settings_runtime toolset: {prompt!r}"
    assert "jaeger_settings_inspect" in plan.active_tools
    assert "jaeger_settings_update" in plan.active_tools


def test_phase1_self_awareness_distinguishes_all_model_and_runtime_dimensions(tmp_path: Path) -> None:
    rt = _build_runtime(tmp_path)
    snap = inspect_settings(rt, section="all", session_id="sess_jaeger_chat")
    rn = snap["running_now"]

    assert rn["application_name"] == "Jaeger AI"
    assert rn["active_agent_identity"] == "jaeger"
    assert rn["version"] == "0.0.9"
    assert rn["configured_default_model"] == "chatgpt:gpt-5.4"
    assert rn["resolved_model"] == "chatgpt:gpt-5.4"
    # Current turn has not completed yet, so actual_execution_model is None (not conflated with previous turn!)
    assert rn["actual_execution_model"] is None
    assert rn["execution_model_confirmed"] is False
    assert rn["previous_turn_model"] == "omlx:qwen3-4b"
    assert rn["previous_turn_responder_observed"] is True
    assert rn["previous_turn_fallback_occurred"] is True
    assert rn["execution_locality"] == "cloud"
    assert rn["auth_method"] == "oauth_subscription"
    assert rn["billing_route"] == "included_subscription"
    assert rn["context"]["context_window_tokens"] == 128000
    assert rn["context"]["estimated_remaining_tokens"] > 0
    assert len(rn["running_background_tasks"]) == 1

    # Volatile turn tail remains compact and truthful
    tail = volatile_turn_tail(
        rt,
        "sess_jaeger_chat",
        "What model are you using?",
        active_model_info={
            "model_id": "chatgpt:gpt-5.4",
            "provider": "chatgpt",
            "route": "default",
            "saved_primary": "chatgpt:gpt-5.4",
            "reasoning_effort": "medium",
        },
    )
    assert "Active turn model: chatgpt:gpt-5.4" in tail


def test_phase2_session_override_isolation_diff_explain_conflicts_and_restart_persistence(tmp_path: Path) -> None:
    rt = _build_runtime(tmp_path)

    # Explain a setting before changing it
    exp = explain_setting(rt, "reasoning_effort")
    assert exp["ok"] is True
    assert exp["saved_value"] == "medium"
    assert "high" in exp["schema"]["allowed_values"]
    assert exp["schema"]["restart_required"] is False

    # Switch model ONLY for sess_jaeger_chat; global default & sess_other must stay unchanged
    res = apply_settings_change(
        rt,
        {"session_model": "omlx:qwen3-4b"},
        session_id="sess_jaeger_chat",
        reason="local model for this conversation",
    )
    assert res["ok"] is True
    assert res["verified"] is True
    assert res["session_model"] == "omlx:qwen3-4b"
    assert rt.routing.load().primary == "chatgpt:gpt-5.4"
    assert inspect_settings(rt, section="summary", session_id="sess_other")["session_model"] is None

    # Diff saved vs running detects session override
    diff = diff_saved_vs_running(rt, session_id="sess_jaeger_chat")
    assert diff["in_sync"] is False
    assert any(d["field"] == "session_model" for d in diff["differences"])

    # Conflict detection catches primary == fallback and autonomous > daily budget
    rt.routing.update(fallback="chatgpt:gpt-5.4", autonomous_cloud_budget_usd=25.0)
    conflicts = detect_config_conflicts(rt)
    conflict_keys = {c["keys"] for c in conflicts}
    assert "primary,fallback" in conflict_keys
    assert "autonomous_cloud_budget_usd,daily_cloud_budget_usd" in conflict_keys

    # Restart persistence: reopen SettingsHistoryStore from disk and rollback cleanly
    reopened_history = SettingsHistoryStore(tmp_path)
    revs = reopened_history.list_revisions(limit=5)
    assert len(revs) == 1
    rb = rollback_settings(rt, revision_id=revs[0]["revision_id"], session_id="sess_jaeger_chat")
    assert rb["ok"] is True
    assert rb["verified"] is True
    assert rb["session_model"] is None


def test_phase3_capabilities_and_phase11_security_authority(tmp_path: Path) -> None:
    rt = _build_runtime(tmp_path, estop=True)
    caps = inspect_capabilities(rt)
    assert caps["ok"] is True
    assert caps["tools"]["registered_count"] == 4
    assert caps["tools"]["read_only_count"] == 2
    assert caps["tools"]["mutating_count"] == 2
    assert "ux-audit" in caps["skills"]["names"]
    assert caps["mcp_servers"][0]["connected"] is True
    assert any("E-Stop" in lim for lim in caps["limitations"])

    # Authority classification & owner-context isolation enforce owner-only boundary on BOTH settings tools
    assert canonical_tool_id("jaeger_settings_update") in OWNER_MANAGEMENT_TOOL_IDS
    assert canonical_tool_id("jaeger_settings_inspect") in OWNER_MANAGEMENT_TOOL_IDS
    assert requires_owner_context("jaeger_settings_update") is True
    assert requires_owner_context("jaeger_settings_inspect") is True

    # Route explanation works cleanly
    route_exp = explain_active_route(rt, session_id="sess_jaeger_chat")
    assert route_exp["ok"] is True
    assert any("fallback occurred" in r.lower() for r in route_exp["reasons"])

    # Secret keys rejected with 403 and never recorded in history
    bad = apply_settings_change(rt, {"anthropic_api_key": "sk-ant-secret"})
    assert bad["ok"] is False
    assert bad["status_code"] == 403
    assert SettingsHistoryStore(tmp_path).list_revisions() == []


def test_qa_regressions_falsy_bypass_rollback_gate_malformed_types_and_missing_session(tmp_path: Path) -> None:
    rt = _build_runtime(tmp_path)

    # 1. Non-boolean falsy value (0 / "") MUST NOT bypass jev_sensitive_local_only approval gate
    falsy_int = apply_settings_change(rt, {"jev_sensitive_local_only": 0})
    assert falsy_int["ok"] is False
    assert rt.routing.load().jev_sensitive_local_only is True

    falsy_str = apply_settings_change(rt, {"jev_sensitive_local_only": ""})
    assert falsy_str["ok"] is False
    assert rt.routing.load().jev_sensitive_local_only is True

    # 2. Malformed numeric/None budget & threshold inputs return clean errors instead of crashing
    bad_budget = apply_settings_change(rt, {"daily_cloud_budget_usd": "not-a-number"})
    assert bad_budget["ok"] is False
    bad_ram = apply_settings_change(rt, {"ram_pressure_cloud_threshold_pct": 20.0})
    assert bad_ram["ok"] is False

    # 3. Nonexistent session_id fails cleanly BEFORE mutating global model or writing history
    missing_sess = apply_settings_change(
        rt,
        {"model": "omlx:qwen3-4b", "session_model": "omlx:qwen3-4b"},
        session_id="sess_does_not_exist",
    )
    assert missing_sess["ok"] is False
    assert rt.routing.load().primary == "chatgpt:gpt-5.4"
    assert SettingsHistoryStore(tmp_path).list_revisions() == []

    # 4. Rollback that would increase budget (reversing a tightening) MUST require confirmed_sensitive=True
    tighten = apply_settings_change(rt, {"daily_cloud_budget_usd": 5.0})
    assert tighten["ok"] is True
    assert rt.routing.load().daily_cloud_budget_usd == 5.0

    blocked_rb = rollback_settings(rt, revision_id=tighten["revision_id"])
    assert blocked_rb["ok"] is False
    assert blocked_rb["requires_approval"] is True
    assert rt.routing.load().daily_cloud_budget_usd == 5.0

    approved_rb = rollback_settings(rt, revision_id=tighten["revision_id"], confirmed_sensitive=True)
    assert approved_rb["ok"] is True
    assert rt.routing.load().daily_cloud_budget_usd == 10.0


def test_preflight_guarded_model_exposes_last_responder() -> None:
    from jaeger_models.preflight import PreflightGate, PreflightGuardedModel

    inner = SimpleNamespace(name="inner", model_id="chatgpt:gpt-5.4", last_responder=SimpleNamespace(model_id="omlx:qwen3-4b"))
    guarded = PreflightGuardedModel(inner, gate=PreflightGate())
    assert guarded.last_responder is inner.last_responder
    assert guarded.last_responder.model_id == "omlx:qwen3-4b"
