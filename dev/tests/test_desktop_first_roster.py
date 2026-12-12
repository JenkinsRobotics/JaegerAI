"""The workbench owns one lead profile. Its persistent roster contains only specialists."""

import json

import pytest
from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_gateway.runtime_modules.assignment_coordinator import (
    check_back_and_assignments_tick,
    coordinate_bots,
)
from jaeger_orchestration import BotRoster


def desktop(tmp_path, monkeypatch):
    monkeypatch.setenv("JAEGER_DISABLE_ALL_OPTIONAL_WORKERS", "1")
    monkeypatch.setenv("JAEGER_DISABLE_EMBODIMENT", "1")
    ui = tmp_path / "ui"
    ui.mkdir(exist_ok=True)
    return ModularGatewayRuntime(
        workspace=tmp_path / "project",
        state_dir=tmp_path / "state",
        static_ui_dir=ui,
    )


def test_fresh_desktop_starts_solo_and_remembers_chosen_specialists(
    tmp_path, monkeypatch
):
    rt = desktop(tmp_path, monkeypatch)
    try:
        assert rt.bot_roster.list_bots() == []
        assert rt.bot_roster.render_prompt_roster() == ""
        rt.bot_roster.upsert(name="Editor", specialty="Copy editing")
    finally:
        rt.close()
    rt = desktop(tmp_path, monkeypatch)
    try:
        assert [bot.name for bot in rt.bot_roster.list_bots()] == ["Editor"]
        assert rt.bot_roster.remove("editor")
    finally:
        rt.close()
    assert BotRoster(tmp_path / "state").list_bots() == []


@pytest.mark.parametrize("legacy", [True, False])
def test_empty_saved_roster_is_intentional_even_after_restart(tmp_path, legacy):
    path = tmp_path / "bot_roster.json"
    path.write_text(json.dumps([] if legacy else {"version": 1, "bots": []}))
    assert BotRoster(tmp_path).list_bots() == []
    assert BotRoster(tmp_path).pick_best_bot("Fix a bug") is None


def test_desktop_keeps_an_existing_team_unchanged(tmp_path, monkeypatch):
    state = tmp_path / "state"
    team = BotRoster(state)
    team.upsert(bot_id="coder", name="My engineer", specialty="Local", enabled=False)
    team.upsert(name="Editor", specialty="Copy editing")
    path = state / "bot_roster.json"
    original = path.read_bytes()
    rt = desktop(tmp_path, monkeypatch)
    try:
        assert rt.bot_roster.list_bots() == team.list_bots()
        assert not rt.bot_roster.get("coder").enabled
        assert rt.bot_roster.get("editor").name == "Editor"
    finally:
        rt.close()
    assert original == path.read_bytes()


@pytest.mark.parametrize("task", ["Fix the tests", "Research a topic", "Write a story"])
def test_no_phantom_specialist_or_lost_check_back(tmp_path, monkeypatch, task):
    rt = desktop(tmp_path, monkeypatch)
    try:
        assert rt.bot_roster.pick_best_bot(task) is None
        result = coordinate_bots(rt, bot_ids=[], message=task)
        assert not result["ok"] and "specialist" in result["error"].lower()
        recorded = rt.check_backs.schedule(
            when="in 2 minutes", note=task, now=1_700_000_000
        )
        check_back_and_assignments_tick(rt, {})
        assert [
            item.check_id for item in rt.check_backs.list_items(status="pending")
        ] == [recorded.check_id]
        assert not rt.assignments.list_assignments()
    finally:
        rt.close()


@pytest.mark.parametrize(
    ("hint", "choice"),
    [
        ("omlx:Qwen4-35B-A3B-oQ3e-mtp", "omlx:Qwen4-35B-A3B-oQ3e-mtp"),
        ("qwen3.5:9b", "qwen3.5:9b"),
        ("missing", ""),
        ("", ""),
        ("cloud-test:cloud", ""),
        ("omlx:embedding-test", ""),
    ],
)
def test_setup_recommendation_is_discovered_local_chat_only(
    tmp_path, monkeypatch, hint, choice
):
    from types import SimpleNamespace

    from jaeger_gateway.runtime_modules import model_catalog_service as catalog

    monkeypatch.setenv("JAEGER_SETUP_PREFERRED_MODEL", hint)
    monkeypatch.setenv("HOME", str(tmp_path))
    for key in (
        "JAEGER_MODEL", "JAEGER_GATEWAY_OLLAMA_MODEL", "JAEGER_ROUTING_MODE",
        "OLLAMA_HOST", "OMLX_BASE_URL", "OMLX_HOST",
    ):
        monkeypatch.delenv(key, raising=False)
    ollama = SimpleNamespace(
        list_models=lambda: [{"id": "qwen3.5:9b"}, {"id": "cloud-test:cloud"}],
        list_running=list,
    )
    monkeypatch.setattr(catalog, "ollama_client", lambda _: ollama)
    monkeypatch.setattr(catalog, "list_resident_omlx_models", list)
    monkeypatch.setattr(
        catalog,
        "list_omlx_models",
        lambda: [
            {"id": "omlx:Qwen4-35B-A3B-oQ3e-mtp", "provider": "omlx_local"},
            {"id": "omlx:embedding-test", "provider": "omlx_local"},
        ],
    )
    rt = desktop(tmp_path, monkeypatch)
    try:
        before = rt.routing.load()
        data = catalog.models_info(rt)
        assert not data["default_configured"]
        assert rt.routing.load() == before
        picks = [m["id"] for m in data["models"] if m.get("recommended")]
        assert picks == ([choice] if choice else [])
    finally:
        rt.close()


def test_setup_allows_a_cold_omlx_load_without_changing_remote_deadlines(
    tmp_path, monkeypatch
):
    from types import SimpleNamespace

    from jaeger_gateway.runtime_modules import model_catalog_service as catalog
    from jaeger_models import HybridRoutingStore, providers

    calls = []

    def respond(url, payload, *, headers, timeout_s, cancel_event=None):
        assert cancel_event is None
        calls.append((url, timeout_s))
        return {"model": payload["model"], "choices": [{"message": {"content": "OK"}}]}

    monkeypatch.setenv("OMLX_BASE_URL", "http://127.0.0.1:8880")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://127.0.0.1:8881/v1")
    monkeypatch.setattr(providers, "_post_json", respond)
    runtime = SimpleNamespace(
        routing=HybridRoutingStore(tmp_path),
        governor=None,
        model=SimpleNamespace(name="missing", model_id="missing"),
    )
    for model in ("omlx:local", "openai:external"):
        result = catalog.check_routing(runtime, candidate=model, live=True)
        assert result["reply"] == "OK" and not runtime.routing.load().primary
    assert 30 <= calls[0][1] < 60
    assert calls[1][1] == 10
