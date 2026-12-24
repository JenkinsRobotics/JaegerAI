"""End-to-end Core Agent Fundamentals acceptance tests for Phases 1–5."""

from __future__ import annotations

import json
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway.auth import GatewayAuthPolicy
from jaeger_gateway.coordinator import RunCoordinator
from jaeger_gateway.runtime_modules.memory_wiki_service import memory_snapshot_block
from jaeger_gateway.runtime_modules.settings_control_service import (
    SettingsHistoryStore,
    apply_settings_change,
    configurable_settings_schema,
    inspect_settings,
    rollback_settings,
)
from jaeger_gateway.runtime_modules.turn_context_builder import (
    learned_lessons_block,
    live_runtime_truth_block,
)
from jaeger_gateway.runtime_modules.turn_model_router import (
    is_included_subscription_model_id,
    is_metered_api_model_id,
)
from jaeger_gateway.server import create_gateway_app
from jaeger_gateway.store import MAIN_CHAT_SESSION_ID
from jaeger_memory import MemoryTransparencyService, PersistentLearningStore
from jaeger_models import model_capabilities

from .e2e_harness import build_full_isolated_runtime, register_test_tool, run_agent_turn


def test_e2e_phase1_all_12_self_awareness_conversations_via_agent_loop_and_restart_survival(tmp_path: Path) -> None:
    rt, registry = build_full_isolated_runtime(tmp_path)

    scenarios: list[tuple[str, str, Any]] = [
        ("What model are you using?", "summary", lambda p: p["running_now"]["resolved_model"] == "chatgpt:gpt-5.4"),
        ("Who is your provider?", "summary", lambda p: p["running_now"]["active_provider"] == "chatgpt"),
        ("Are you running locally?", "summary", lambda p: p["running_now"]["execution_locality"] == "cloud"),
        ("What reasoning level are you using?", "summary", lambda p: p["running_now"]["reasoning_effort"] == "medium"),
        ("Are you using my subscription or an API?", "summary", lambda p: p["running_now"]["billing_route"] == "included_subscription"),
        ("Did you fall back to another model?", "summary", lambda p: p["running_now"]["previous_turn_fallback_occurred"] is False),
        ("Why did you choose this model?", "explain_route", lambda p: any("pinned" in r.lower() for r in p["reasons"])),
        ("What version of Jaeger are you?", "summary", lambda p: p["running_now"]["version"] == "0.0.9" and p["running_now"]["git_commit"] == "febc30c64abc"),
        ("What tools do you currently have?", "capabilities", lambda p: "jaeger_settings_inspect" in p["tools"]["names"]),
        ("What are you capable of doing?", "capabilities", lambda p: p["memory_systems"]["learning_store"] is True),
        ("What can you not do?", "capabilities", lambda p: any("credentials" in lim.lower() for lim in p["limitations"])),
        ("How much context do you have remaining?", "summary", lambda p: p["running_now"]["context"]["context_window_tokens"] == 128000),
    ]

    for idx, (question, section, predicate) in enumerate(scenarios):
        res, model = run_agent_turn(
            rt,
            registry,
            question,
            steps=[
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": f"call_p1_{idx}",
                            "name": "jaeger_settings_inspect",
                            "arguments": {"section": section},
                        }
                    ],
                },
                {
                    "synthesize": lambda msgs, _tools, pred=predicate, q=question: (
                        (lambda payload: (
                            f"Answered {q}: ok={payload['ok']}"
                            if pred(payload)
                            else (_ for _ in ()).throw(AssertionError(f"Predicate failed for {q}: {payload}"))
                        ))(json.loads(next(m["content"] for m in reversed(msgs) if m.get("role") == "tool")))
                    )
                },
            ],
        )
        assert len(model.calls[0]["tools"]) <= 24
        assert "jaeger_settings_inspect" in model.calls[0]["tools"]
        assert res["served_model"] == "gpt-5.4-2026-12-01"
        assert res["provider_confirmed"] is True
        assert f"Answered {question}: ok=True" in res["content"]

    # Simulate Gateway restart by clearing in-memory _last_turn_execution and verifying SQLite durability!
    rt._last_turn_execution.clear()
    after_restart = inspect_settings(rt, section="summary", session_id=MAIN_CHAT_SESSION_ID)
    assert after_restart["running_now"]["previous_turn_served_model"] == "gpt-5.4-2026-12-01"
    assert after_restart["running_now"]["previous_turn_responder_observed"] is True

    # Prompt-cache invariance: live_runtime_truth_block has zero timestamps or volatile bus counters
    t1 = live_runtime_truth_block(rt, workspace=rt.workspace)
    time.sleep(0.02)
    t2 = live_runtime_truth_block(rt, workspace=rt.workspace)
    assert t1 == t2


def test_e2e_phase2_all_12_conversational_settings_30_categories_compare_and_env_provenance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt, registry = build_full_isolated_runtime(tmp_path)

    schema = configurable_settings_schema()
    categories = {spec["category"] for spec in schema.values()}
    expected_30 = {
        "models", "providers", "reasoning", "routing", "fallbacks",
        "agent_behavior", "personalities", "memory", "context_management", "skills",
        "tools", "mcp_servers", "integrations", "automation", "scheduling",
        "notifications", "appearance", "accessibility", "voice", "microphone",
        "audio_output", "camera", "hardware", "privacy", "security",
        "permissions", "remote_access", "resource_limits", "budgets", "developer",
    }
    assert expected_30.issubset(categories), f"Missing categories: {expected_30 - categories}"

    r1, _ = run_agent_turn(
        rt, registry, "Show me your settings and what settings can I change?",
        steps=[{"content": "", "tool_calls": [{"id": "c1", "name": "jaeger_settings_inspect", "arguments": {"section": "all"}}]}],
    )
    assert "Verified from runtime tool output" in r1["content"]

    run_agent_turn(
        rt, registry, "Switch to a different model for this conversation.",
        steps=[{"content": "", "tool_calls": [{"id": "c2", "name": "jaeger_settings_update", "arguments": {"action": "update", "changes": {"session_model": "omlx:qwen3-8b"}, "reason": "local session"}}]}],
    )
    assert rt.routing.load().primary == "chatgpt:gpt-5.4"
    assert inspect_settings(rt, section="summary", session_id=MAIN_CHAT_SESSION_ID)["session_model"] == "omlx:qwen3-8b"
    assert inspect_settings(rt, section="summary", session_id="sess_secondary")["session_model"] is None

    run_agent_turn(
        rt, registry, "Make codex:gpt-6-sol my default model, set your reasoning effort to high, and change your theme to light.",
        steps=[{"content": "", "tool_calls": [{"id": "c3", "name": "jaeger_settings_update", "arguments": {"action": "update", "changes": {"model": "codex:gpt-6-sol", "reasoning_effort": "high", "appearance.theme": "light"}}}]}],
    )
    assert rt.routing.load().primary == "codex:gpt-6-sol"
    assert rt.routing.load().reasoning_effort == "high"
    assert inspect_settings(rt, section="preferences")["saved_preferences"]["appearance"]["theme"] == "light"

    monkeypatch.setenv("JAEGER_CODING_MODEL", "agy-claude:claude-opus-4-6")
    exp = inspect_settings(rt, section="explain_setting", key="coding_model")
    assert exp["source"] == "environment"
    assert exp["source_details"]["env_var"] == "JAEGER_CODING_MODEL"

    diff_res = inspect_settings(rt, section="diff", session_id=MAIN_CHAT_SESSION_ID)
    assert diff_res["in_sync"] is False
    diff_fields = {d["field"] for d in diff_res["differences"]}
    assert {"session_model", "coding_model"}.issubset(diff_fields)
    assert len(diff_res["restart_required_settings"]) >= 1

    hist = inspect_settings(rt, section="history")["history"]
    assert len(hist) >= 2
    rev_newest, rev_older = hist[0]["revision_id"], hist[1]["revision_id"]
    cmp_res = inspect_settings(rt, section="compare", key=f"{rev_older}..{rev_newest}")
    assert cmp_res["ok"] is True
    changed_in_cmp = {c["key"] for c in cmp_res["changes"]}
    assert {"primary", "reasoning_effort", "appearance.theme"}.issubset(changed_in_cmp)

    run_agent_turn(
        rt, registry, "Restore my previous configuration.",
        steps=[{"content": "", "tool_calls": [{"id": "c4", "name": "jaeger_settings_update", "arguments": {"action": "rollback", "revision_id": rev_newest}}]}],
    )
    assert rt.routing.load().primary == "chatgpt:gpt-5.4"
    assert rt.routing.load().reasoning_effort == "medium"
    assert inspect_settings(rt, section="preferences")["saved_preferences"]["appearance"]["theme"] == "dark"


def test_e2e_phase3_real_skill_discovery_mcp_health_and_unavailable_tool_reasons(tmp_path: Path) -> None:
    rt, registry = build_full_isolated_runtime(tmp_path)

    skill_dir = rt.workspace / ".agents" / "skills" / "telemetry-verifier"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: telemetry-verifier\ndescription: Verify runtime telemetry.\n---\n# Telemetry Verifier\n1. Inspect output.\n",
        encoding="utf-8",
    )

    register_test_tool(
        registry,
        name="serial_servo_bus",
        description="Drive USB serial servo bus",
        handler=lambda _a: "moved",
        read_only=False,
        check_fn=lambda: False,
        source="jaeger-hardware",
    )

    caps: dict[str, Any] = {}

    def _check_caps(msgs: Sequence[Mapping[str, Any]], _tools: list[str]) -> str:
        nonlocal caps
        caps = json.loads(next(m["content"] for m in reversed(msgs) if m.get("role") == "tool"))
        return "Capabilities audited."

    run_agent_turn(
        rt, registry, "What tools, skills, and MCP servers do you currently have?",
        steps=[
            {"content": "", "tool_calls": [{"id": "cap1", "name": "jaeger_settings_inspect", "arguments": {"section": "capabilities"}}]},
            {"synthesize": _check_caps},
        ],
    )
    assert caps["ok"] is True
    assert "telemetry-verifier" in caps["skills"]["names"]
    assert caps["tools"]["unavailable_count"] >= 1
    assert any(u["name"] == "serial_servo_bus" for u in caps["tools"]["unavailable"])
    mcp_by_name = {s["name"]: s for s in caps["mcp_servers"]}
    assert mcp_by_name["context7"]["connected"] is True
    assert mcp_by_name["offline_docs"]["connected"] is False
    assert "connection refused" in mcp_by_name["offline_docs"]["last_error"]
    assert caps["integrations"]["hardware_jp01"]["dry_run"] is True
    assert caps["integrations"]["hardware_jp01"]["hardware_live"] is False


@pytest.mark.asyncio
async def test_e2e_phase4_model_capabilities_billing_guard_and_rest_selection_isolation(tmp_path: Path) -> None:
    rt, _ = build_full_isolated_runtime(tmp_path)

    caps_chat = model_capabilities("codex:gpt-6.3-astra")
    assert caps_chat["vision"] is True and caps_chat["tools"] is True
    assert caps_chat["structured_output"] is True and caps_chat["prompt_caching"] is True

    caps_embed = model_capabilities("openai:text-embedding-3-large")
    assert caps_embed["vision"] is False and caps_embed["tools"] is False

    for sub_id in ("chatgpt:gpt-5.4", "codex:gpt-6-sol", "grok:grok-4.7", "agy-gemini:gemini-2.5-pro", "xai-oauth:grok-4.7"):
        assert is_included_subscription_model_id(sub_id) is True
        assert is_metered_api_model_id(sub_id) is False
    for api_id in ("openai:gpt-4.1", "anthropic:claude-sonnet-4-5", "openrouter:deepseek/deepseek-r1"):
        assert is_metered_api_model_id(api_id) is True
        assert is_included_subscription_model_id(api_id) is False

    coord = RunCoordinator(store=rt.store, hub=rt.hub, executor=lambda *_a, **_kw: {"content": "ok"})
    app = create_gateway_app(
        store=rt.store,
        coordinator=coord,
        hub=rt.hub,
        auth=GatewayAuthPolicy(allow_loopback_unauthenticated=True),
        model_selector=lambda mid: rt.routing.update(primary=mid, primary_pinned=True).to_dict(),
        routing_provider=lambda: {"active": rt.routing.load().primary, "routing": rt.routing.load().to_dict()},
        routing_updater=lambda patch: {"routing": rt.routing.update(**patch).to_dict()},
    )
    async with TestClient(TestServer(app)) as client:
        r = await client.put(
            "/v1/models/selection",
            json={"session_id": "sess_secondary", "provider": "chatgpt", "model": "chatgpt:gpt-6.3-astra"},
        )
        assert r.status == 200
        body = await r.json()
        assert body["session_model"] == "chatgpt:gpt-6.3-astra"
        assert rt.routing.load().primary == "chatgpt:gpt-5.4"

        revs = SettingsHistoryStore(rt.state_dir).list_revisions()
        assert len(revs) == 1
        assert revs[0]["actor"] == "ui_rest"
        assert revs[0]["changed_keys"] == ["session_model"]
        rb = rollback_settings(rt, revision_id=revs[0]["revision_id"], session_id="sess_secondary")
        assert rb["ok"] is True and rb["session_model"] is None


def test_e2e_phase5_memory_dedup_project_scope_provenance_explain_and_cascading_forget(tmp_path: Path) -> None:
    rt, registry = build_full_isolated_runtime(tmp_path)

    e1 = rt.learning.add(scope="learned_knowledge", subject="owner", content="Always run pytest -B with PYTHONDONTWRITECODE=1", generalized=True)
    e2 = rt.learning.add(scope="learned_knowledge", subject="owner", content="  always run pytest -B   with PYTHONDONTWRITECODE=1 ", importance=0.95, tags=("testing",))
    assert e1.entry_id == e2.entry_id
    assert e2.importance == 0.95
    assert rt.learning.entry_count() == 1

    child = rt.learning.add(
        scope="decision_log",
        subject="owner",
        content="CI gate enforces PYTHONDONTWRITECODE=1",
        parent_ids=(e1.entry_id,),
        generalized=True,
    )
    assert rt.learning.entry_count() == 2

    with rt.memory._connect() as conn:  # noqa: SLF001
        conn.execute(
            "INSERT OR REPLACE INTO facts(subject, key, value, category, updated_at) VALUES (?, ?, ?, ?, ?)",
            ("user", "preferred_editor", "Zed", "user_profile", time.time()),
        )
        conn.execute(
            "INSERT OR REPLACE INTO facts(subject, key, value, category, updated_at) VALUES (?, ?, ?, ?, ?)",
            ("project", "db_engine", "SQLite WAL", "architecture", time.time()),
        )
    tx = MemoryTransparencyService(memory_store=rt.memory, learning_store=rt.learning, state_dir=rt.state_dir)
    tx.record_provenance(
        "fact:project:db_engine",
        scope="project",
        project_id=str(rt.workspace),
        source_session_id=MAIN_CHAT_SESSION_ID,
        reason="Owner architecture rule",
    )

    assert "preferred_editor: Zed" in memory_snapshot_block(rt)
    assert "db_engine: SQLite WAL" in memory_snapshot_block(rt)
    assert "PYTHONDONTWRITECODE" in learned_lessons_block(rt, "run pytest tests")

    apply_settings_change(rt, {"memory.project_scope": "project_only"})
    snap_proj = memory_snapshot_block(rt)
    assert "db_engine: SQLite WAL" in snap_proj
    assert "preferred_editor: Zed" not in snap_proj

    apply_settings_change(rt, {"memory.project_scope": "off"})
    assert memory_snapshot_block(rt) == ""
    assert learned_lessons_block(rt, "run pytest tests") == ""
    apply_settings_change(rt, {"memory.project_scope": "default"})

    explained: dict[str, Any] = {}

    def _capture_explain(msgs: Sequence[Mapping[str, Any]], _tools: list[str]) -> str:
        nonlocal explained
        explained = json.loads(next(m["content"] for m in reversed(msgs) if m.get("role") == "tool"))
        return "Explained memory."

    run_agent_turn(
        rt, registry, "Why did you remember db_engine?",
        steps=[
            {"content": "", "tool_calls": [{"id": "m1", "name": "memory_list", "arguments": {"explain_id": "fact:project:db_engine"}}]},
            {"synthesize": _capture_explain},
        ],
    )
    assert explained["ok"] is True
    assert explained["explanation"]["reason"] == "Owner architecture rule"
    assert explained["explanation"]["source_session_id"] == MAIN_CHAT_SESSION_ID

    run_agent_turn(
        rt, registry, "Forget that pytest learning entry.",
        steps=[
            {"content": "", "tool_calls": [{"id": "m2", "name": "memory_forget", "arguments": {"key": f"learning:{e1.entry_id}"}}]},
        ],
    )
    reopened_learning = PersistentLearningStore(rt.state_dir)
    assert reopened_learning.entry_count() == 0
    assert all(r.entry_id not in {e1.entry_id, child.entry_id} for r in reopened_learning.list_entries())
