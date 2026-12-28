"""End-to-end tests for Jaeger phone/Hermes model selector ordering, labels, and thinking controls."""
from __future__ import annotations

from pathlib import Path

from jaeger_gateway.routes_canonical_ws import CallerContext
from jaeger_gateway.phone_api_state import PhoneBridgeState
from jaeger_gateway.phone_catalog import parse_choice, picker
from jaeger_gateway.phone_directory import PhoneDirectory
from jaeger_gateway.phone_protocol import chat_read, phone_result, post_rpc_push_event
from jaeger_gateway.phone_switch import switch_local
from jaeger_gateway.store import GatewayStore


def _sample_inventory() -> dict:
    return {
        "active": "codex:gpt-6.3-astra",
        "models": [
            {
                "id": "codex:gpt-6.3-astra",
                "provider": "codex",
                "provider_label": "OpenAI (ChatGPT OAuth)",
                "label": "GPT-6.3 Astra",
                "chat_capable": True,
                "is_cloud": True,
                "capabilities": {"fast": False, "reasoning": True, "can_disable_reasoning": True},
            },
            {
                "id": "codex:gpt-6.1-terra",
                "provider": "codex",
                "provider_label": "OpenAI (ChatGPT OAuth)",
                "label": "GPT-6.1 Terra",
                "chat_capable": True,
                "is_cloud": True,
                "capabilities": {"fast": False, "reasoning": True, "can_disable_reasoning": True},
            },
            {
                "id": "codex:gpt-5.6-luna",
                "provider": "codex",
                "provider_label": "OpenAI (ChatGPT OAuth)",
                "label": "GPT-5.6 Luna",
                "chat_capable": True,
                "is_cloud": True,
            },
            {
                "id": "xai-oauth:grok-4.7",
                "provider": "xai-oauth",
                "provider_label": "xAI Grok OAuth (SuperGrok / Premium+)",
                "label": "Grok 4.7",
                "chat_capable": True,
                "is_cloud": True,
            },
            {
                "id": "xai-oauth:grok-4.6",
                "provider": "xai-oauth",
                "provider_label": "xAI Grok OAuth (SuperGrok / Premium+)",
                "label": "Grok 4.6",
                "chat_capable": True,
                "is_cloud": True,
            },
            {
                "id": "agy-gemini:gemini-4-neon-xhigh",
                "provider": "agy-gemini",
                "provider_label": "Google Gemini (Antigravity)",
                "label": "Gemini Neon (XHigh)",
                "chat_capable": True,
                "is_cloud": True,
            },
            {
                "id": "agy-gemini:gemini-4-carbon-low",
                "provider": "agy-gemini",
                "provider_label": "Google Gemini (Antigravity)",
                "label": "Gemini Carbon (Low)",
                "chat_capable": True,
                "is_cloud": True,
            },
            {
                "id": "omlx:Qwen3-4B-Instruct-2507-4bit",
                "provider": "omlx_local",
                "provider_label": "oMLX (Local)",
                "label": "Qwen3-4B-Instruct-2507-4bit",
                "chat_capable": True,
                "is_cloud": False,
            },
        ],
    }


def test_picker_preserves_provider_priority_newest_first_and_reasoning_caps() -> None:
    inv = _sample_inventory()
    pick = picker(inv, "codex:gpt-6.3-astra")
    slugs = [p["slug"] for p in pick["providers"]]
    assert slugs == ["codex", "xai-oauth", "agy-gemini", "omlx"]

    codex_row = pick["providers"][0]
    assert codex_row["name"] == "OpenAI (ChatGPT OAuth)"
    assert codex_row["models"] == ["gpt-6.3-astra", "gpt-6.1-terra", "gpt-5.6-luna"]
    assert codex_row["capabilities"]["gpt-6.3-astra"]["reasoning"] is True
    assert codex_row["capabilities"]["gpt-6.3-astra"]["can_disable_reasoning"] is False
    assert codex_row["capabilities"]["gpt-6.3-astra"]["persistent_reasoning"] is True
    assert codex_row["capabilities"]["gpt-6.3-astra"]["reasoning_efforts"] == ["low", "medium", "high", "xhigh", "max"]

    # Slashes in provider display names are preserved cleanly (`SuperGrok / Premium+`).
    xai_row = pick["providers"][1]
    assert xai_row["name"] == "xAI Grok OAuth (SuperGrok / Premium+)"
    assert xai_row["models"] == ["grok-4.7", "grok-4.6"]
    assert xai_row["capabilities"]["grok-4.7"]["reasoning"] is True

    # Antigravity Gemini collapses effort suffixes to clean base names & advertises reasoning_efforts.
    gem_row = pick["providers"][2]
    assert gem_row["name"] == "Google Gemini (Antigravity)"
    assert gem_row["models"] == ["gemini-4-neon", "gemini-4-carbon"]
    assert gem_row["capabilities"]["gemini-4-neon"]["reasoning"] is True
    assert gem_row["capabilities"]["gemini-4-neon"]["reasoning_efforts"] == ["low", "medium", "high", "xhigh"]
    assert gem_row["capabilities"]["gemini-4-carbon"]["reasoning_efforts"] == ["low", "medium", "high"]


def test_parse_choice_supports_provider_aliases_and_smart_dashes() -> None:
    inv = _sample_inventory()
    assert parse_choice(inv, {"value": "gpt-6.1-terra --provider openai-codex"}) == "codex:gpt-6.1-terra"
    assert parse_choice(inv, {"value": "gpt-6.3-astra -p openai"}) == "codex:gpt-6.3-astra"
    assert parse_choice(inv, {"value": "grok-4.7 —provider xai"}) == "xai-oauth:grok-4.7"
    assert parse_choice(inv, {"value": "Qwen3-4B-Instruct-2507-4bit --provider omlx_local"}) == "omlx:Qwen3-4B-Instruct-2507-4bit"


def test_switch_local_wires_thinking_slider_toggle_approval_and_model(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gw.db")
    s1 = store.create_session(title="Main Chat")
    inv = _sample_inventory()
    state = PhoneBridgeState(tmp_path / "phone_state.json")

    routing_state = {"reasoning_effort": "medium"}
    selected_global: list[str] = []
    exec_modes: list[str] = []

    class _AuthStub:
        def _check_session_visible(self, _caller, _sid):
            return True

        def _session_handle(self, row, caller=None):
            return {
                "session_id": row["session_id"],
                "execution_state": "idle",
                "revision": 1,
                "execution_generation": 0,
                "model": row.get("metadata", {}).get("model") or "codex:gpt-6.3-astra",
            }

        def dispatch(self, method, params, _sub, caller=None):
            assert method == "session.mutate"
            store.update_session_preferences(params["session_id"], workspace=None, model=params["model"])
            return {"session_id": params["session_id"], "model": params["model"]}

    directory = PhoneDirectory(store, _AuthStub(), lambda: {"model": "gpt-6.3-astra", "provider": "codex"})
    caller = CallerContext("owner:phone:ios", frozenset({"chat", "phone:approve", "phone:specialist"}), True, False)

    def _get_routing():
        return {"routing": dict(routing_state)}

    def _upd_routing(patch):
        routing_state.update(patch)
        return {"routing": dict(routing_state)}

    # 1. Slide THINKING to XHigh -> persists to routing & state, readable via config.get
    r_xhigh = switch_local(
        directory, caller, "default",
        {"key": "reasoning", "session_id": s1["session_id"], "value": "xhigh"},
        inv, state=state, routing_provider=_get_routing, routing_updater=_upd_routing,
    )
    assert r_xhigh["value"] == "xhigh"
    assert r_xhigh["thinking_enabled"] is True
    assert routing_state["reasoning_effort"] == "xhigh"
    assert chat_read("config.get", {"key": "reasoning", "session_id": s1["session_id"]}, "codex:gpt-6.3-astra", state=state, routing_provider=_get_routing) == {
        "value": "xhigh",
        "display": "show",
    }

    # 2. Tap Thinking -> Off (none) -> then toggle back On restores XHigh!
    r_off = switch_local(
        directory, caller, "default",
        {"key": "reasoning", "session_id": s1["session_id"], "value": "off"},
        inv, state=state, routing_provider=_get_routing, routing_updater=_upd_routing,
    )
    assert r_off["value"] == "none"
    assert r_off["thinking_enabled"] is False
    assert routing_state["reasoning_effort"] == "none"

    r_on = switch_local(
        directory, caller, "default",
        {"key": "reasoning", "session_id": s1["session_id"], "value": "on"},
        inv, state=state, routing_provider=_get_routing, routing_updater=_upd_routing,
    )
    assert r_on["value"] == "xhigh"
    assert routing_state["reasoning_effort"] == "xhigh"

    # 3. Approval mode toggle persists and notifies execution_mode_setter
    r_app = switch_local(
        directory, caller, "default",
        {"key": "approvals.mode", "session_id": s1["session_id"], "value": "smart"},
        inv, state=state, execution_mode_setter=lambda mode: exec_modes.append(mode),
    )
    assert r_app["value"] == "smart"
    assert exec_modes == ["workspace_sandbox"]
    assert chat_read("config.get", {"key": "approvals.mode", "session_id": s1["session_id"]}, "codex:gpt-6.3-astra", state=state) == {"value": "smart"}

    # 4. Global model switch without session_id works and updates model_selector
    r_global = switch_local(
        directory, caller, "default",
        {"key": "model", "scope": "global", "value": "grok-4.7 --provider xai-oauth --reasoning max"},
        inv, state=state, routing_provider=_get_routing, routing_updater=_upd_routing,
        model_selector=lambda mid: selected_global.append(mid),
    )
    assert r_global["value"] == "xai-oauth:grok-4.7"
    assert selected_global == ["xai-oauth:grok-4.7"]
    assert routing_state["reasoning_effort"] == "max"

    # 5. Reset resolves data["active"] (live Gateway key) cleanly
    r_reset = switch_local(
        directory, caller, "default",
        {"key": "model", "session_id": s1["session_id"], "value": "reset"},
        inv, state=state, routing_provider=_get_routing,
    )
    assert r_reset["value"] == "codex:gpt-6.3-astra"
    ev = post_rpc_push_event("config.set", r_reset, {"key": "model", "session_id": s1["session_id"]})
    assert ev is not None and ev[0] == "session.info"
    assert ev[1]["model"] == "gpt-6.3-astra"

    # 6. session.resume info carries live effort_info for iOS Model Settings sheet
    snap = phone_result(
        "session.resume",
        {
            "handle": {
                "session_id": s1["session_id"],
                "title": "Main Chat",
                "execution_state": "idle",
                "model": "codex:gpt-6.3-astra",
            },
            "messages": [],
        },
        model="codex:gpt-6.3-astra",
        hermes_wire=True,
        effort_info={"reasoning_effort": "max", "reasoning_effort_wire": "max", "fast": False, "approval_mode": "smart", "yolo": False},
    )
    assert snap["info"]["reasoning_effort"] == "max"
    assert snap["info"]["approval_mode"] == "smart"


def test_phone_approval_mode_prefers_live_execution_mode_and_surfaces_rejection(tmp_path: Path) -> None:
    import pytest
    from jaeger_gateway.contracts import ContractValidationError

    store = GatewayStore(tmp_path / "gw.db")
    s1 = store.create_session(title="Approvals Chat")
    inv = _sample_inventory()
    state = PhoneBridgeState(tmp_path / "phone_state.json")
    # Seed stale state claiming yolo=True while live gateway is actually workspace_sandbox!
    state.set_section("config_overrides", {"approval_mode": "off", "approvals.mode": "off", "yolo": True})

    live = {"autonomy_mode": "workspace_sandbox"}

    def _get_exec():
        return dict(live)

    def _set_exec(mode: str | None = None, **_kw):
        if mode == "full_access":
            live["autonomy_mode"] = "full_access"
            return {"ok": True, "autonomy_mode": "full_access"}
        if mode == "ask_on_write":
            live["autonomy_mode"] = "ask_on_write"
            return {"ok": True, "autonomy_mode": "ask_on_write"}
        live["autonomy_mode"] = "workspace_sandbox"
        return {"ok": True, "autonomy_mode": "workspace_sandbox"}

    # Live execution_mode_getter MUST beat stale phone_bridge_state.json!
    assert chat_read(
        "config.get", {"key": "approvals.mode", "session_id": s1["session_id"]}, "codex:gpt-6.3-astra",
        state=state, execution_mode_getter=_get_exec,
    ) == {"value": "smart"}
    assert chat_read(
        "config.get", {"key": "yolo", "session_id": s1["session_id"]}, "codex:gpt-6.3-astra",
        state=state, execution_mode_getter=_get_exec,
    ) == {"value": "0"}

    class _AuthStub:
        def _check_session_visible(self, _caller, _sid):
            return True

    directory = PhoneDirectory(store, _AuthStub(), lambda: {"model": "gpt-6.3-astra", "provider": "codex"})
    caller = CallerContext("owner:phone:ios", frozenset({"chat", "phone:approve", "phone:specialist"}), True, False)

    # Toggling yolo reads live state (False) -> enables full_access!
    res_on = switch_local(
        directory, caller, "default",
        {"key": "yolo", "session_id": s1["session_id"], "value": "toggle"},
        inv, state=state, execution_mode_getter=_get_exec, execution_mode_setter=_set_exec,
    )
    assert res_on["value"] == "1" and res_on["yolo"] is True and live["autonomy_mode"] == "full_access"

    # Rejection from execution_mode_setter MUST raise ContractValidationError instead of silently lying!
    with pytest.raises(ContractValidationError):
        switch_local(
            directory, caller, "default",
            {"key": "approvals.mode", "session_id": s1["session_id"], "value": "off"},
            inv, state=state, execution_mode_getter=_get_exec,
            execution_mode_setter=lambda **_kw: {"ok": False, "error": "Denied in Core profile"},
        )
