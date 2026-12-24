"""Tests for conversational self-awareness, settings discovery, updates, rollback & UI sync."""

from __future__ import annotations

import sqlite3
from dataclasses import asdict, dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from jaeger_gateway.runtime_modules.settings_control_service import (
    apply_settings_change,
    explain_active_route,
    inspect_settings,
    rollback_settings,
)
from jaeger_gateway.runtime_modules.turn_context_builder import volatile_turn_tail
from jaeger_loop.toolsets import DomainToolsetRouter


@dataclass
class _FakeRoutingConfig:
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


class _FakeRoutingStore:
    def __init__(self) -> None:
        self._cfg = _FakeRoutingConfig()

    def load(self) -> _FakeRoutingConfig:
        return self._cfg

    def update(self, **kwargs: Any) -> _FakeRoutingConfig:
        for k, v in kwargs.items():
            if v is not None and hasattr(self._cfg, k):
                setattr(self._cfg, k, v)
        return self._cfg


class _FakeGatewayStore:
    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        with self._connect() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS nexus_preferences (id INTEGER PRIMARY KEY, payload TEXT NOT NULL)")

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(str(self._db_path))


class _FakeModel:
    def __init__(self, model_id: str) -> None:
        self.model_id = model_id
        self.name = model_id


class _FakeGlobalBus:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def publish(self, name: str, payload: dict[str, Any]) -> None:
        self.events.append((name, payload))


def _make_runtime(tmp_path: Path) -> SimpleNamespace:
    routing = _FakeRoutingStore()
    bus = _FakeGlobalBus()
    store = _FakeGatewayStore(tmp_path / "gateway.sqlite3")
    rt = SimpleNamespace(
        state_dir=tmp_path,
        routing=routing,
        store=store,
        global_bus=bus,
        model=_FakeModel("chatgpt:gpt-5.4"),
        _autonomy_mode=SimpleNamespace(value="balanced"),
        _elevated_mode=False,
        sandbox=SimpleNamespace(name="workspace_write"),
        _boot_app_version="0.0.9",
        _boot_git_commit="e848ec996",
        nudges=SimpleNamespace(consume_hint=lambda _sid: ""),
        subagents=SimpleNamespace(list_agents=lambda **_kw: []),
        task_board=SimpleNamespace(list_items=lambda **_kw: []),
        check_backs=SimpleNamespace(list_items=lambda **_kw: []),
        mailbox=SimpleNamespace(drain=lambda _sid: []),
    )
    rt._build_active_model = lambda explicit_model_id=None, **_kw: _FakeModel(
        explicit_model_id or routing.load().primary
    )
    return rt


def test_volatile_turn_tail_injects_live_model_and_flags_override_difference(tmp_path: Path) -> None:
    rt = _make_runtime(tmp_path)
    tail = volatile_turn_tail(
        rt,
        "sess_jaeger_chat",
        "What model are you using?",
        active_model_info={
            "model_id": "omlx:qwen3-4b",
            "provider": "omlx",
            "route": "client",
            "saved_primary": "chatgpt:gpt-5.4",
            "reasoning_effort": "high",
        },
    )
    assert "Active turn model: omlx:qwen3-4b" in tail
    assert "provider=omlx" in tail
    assert "route=client" in tail
    assert "reasoning_effort=high" in tail
    assert "saved_primary=chatgpt:gpt-5.4 (differs from active turn model)" in tail


def test_conversational_settings_inspect_update_verify_sync_and_rollback(tmp_path: Path) -> None:
    rt = _make_runtime(tmp_path)

    # 1. Inspect running vs saved + schema
    snap = inspect_settings(rt, section="all")
    assert snap["ok"] is True
    assert snap["running_now"]["active_model_id"] == "chatgpt:gpt-5.4"
    assert snap["saved_routing"]["reasoning_effort"] == "medium"
    assert "reasoning_effort" in snap["configurable_schema"]
    assert "appearance.theme" in snap["configurable_schema"]

    # 2. Switch model, set reasoning_effort=high, and update UI theme in one call
    upd = apply_settings_change(
        rt,
        {
            "model": "chatgpt:gpt-6.3-astra",
            "reasoning_effort": "high",
            "appearance.theme": "light",
        },
        reason="owner requested model switch and high reasoning",
    )
    assert upd["ok"] is True
    assert upd["verified"] is True
    assert upd["mismatches"] == []
    assert upd["running_now"]["active_model_id"] == "chatgpt:gpt-6.3-astra"
    assert upd["saved_routing"]["reasoning_effort"] == "high"
    assert upd["saved_preferences"]["appearance"]["theme"] == "light"
    # UI synchronization events published
    event_names = [e[0] for e in rt.global_bus.events]
    assert "settings.updated" in event_names
    assert "models.updated" in event_names

    # 3. Rollback restores exact previous model, reasoning effort, and theme
    rb = rollback_settings(rt, revision_id=upd["revision_id"])
    assert rb["ok"] is True
    assert rb["verified"] is True
    assert rb["running_now"]["active_model_id"] == "chatgpt:gpt-5.4"
    assert rb["saved_routing"]["reasoning_effort"] == "medium"
    assert rb["saved_preferences"]["appearance"]["theme"] == "dark"


def test_security_blocks_secrets_and_gates_sensitive_changes(tmp_path: Path) -> None:
    rt = _make_runtime(tmp_path)

    # Secrets strictly rejected
    sec = apply_settings_change(rt, {"openai_api_key": "sk-test"})
    assert sec["ok"] is False
    assert sec["status_code"] == 403

    # Sensitive change (raising cloud budget or disabling local-only privacy) requires explicit confirmation
    gated = apply_settings_change(
        rt,
        {"daily_cloud_budget_usd": 50.0, "jev_sensitive_local_only": False},
    )
    assert gated["ok"] is False
    assert gated["requires_approval"] is True
    assert rt.routing.load().daily_cloud_budget_usd == 10.0
    assert rt.routing.load().jev_sensitive_local_only is True

    # With explicit confirmation, change succeeds and verifies
    approved = apply_settings_change(
        rt,
        {"daily_cloud_budget_usd": 50.0, "jev_sensitive_local_only": False},
        confirmed_sensitive=True,
    )
    assert approved["ok"] is True
    assert approved["verified"] is True
    assert rt.routing.load().daily_cloud_budget_usd == 50.0
    assert rt.routing.load().jev_sensitive_local_only is False


def test_explain_route_and_toolset_routing(tmp_path: Path) -> None:
    rt = _make_runtime(tmp_path)
    exp = explain_active_route(rt)
    assert exp["ok"] is True
    assert any("pinned" in r.lower() for r in exp["reasons"])

    router = DomainToolsetRouter()
    plan = router.select(
        "What LLM model are you using right now? Set your reasoning effort to high.",
        available_tools=("jaeger_settings_inspect", "jaeger_settings_update", "self_health", "shell"),
    )
    assert "settings_runtime" in plan.domains
    assert "jaeger_settings_inspect" in plan.active_tools
    assert "jaeger_settings_update" in plan.active_tools


def test_settings_inspect_allows_authenticated_phone_owner_and_blocks_non_owner(tmp_path: Path) -> None:
    from jaeger_gateway.coordinator import ACTIVE_RUN_CONTEXT

    rt = _make_runtime(tmp_path)
    # Authenticated Hermes iOS owner (owner_local=False, owner_authenticated=True) can inspect settings.
    tok_phone = ACTIVE_RUN_CONTEXT.set({"session_id": "sess_jaeger_chat", "owner_local": False, "owner_authenticated": True})
    try:
        res_ok = inspect_settings(rt, section="summary")
        assert res_ok["ok"] is True
    finally:
        ACTIVE_RUN_CONTEXT.reset(tok_phone)

    # Non-owner / unauthenticated external turn stays blocked with 403.
    tok_ext = ACTIVE_RUN_CONTEXT.set({"session_id": "sess_jaeger_chat", "owner_local": False, "owner_authenticated": False})
    try:
        res_denied = inspect_settings(rt, section="summary")
        assert res_denied["ok"] is False and res_denied["status_code"] == 403
    finally:
        ACTIVE_RUN_CONTEXT.reset(tok_ext)
