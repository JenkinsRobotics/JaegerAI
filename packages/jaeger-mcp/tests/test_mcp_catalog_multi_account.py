"""Tests for G8: MCP catalog search, per-connector instructions, and multi-account support."""

from __future__ import annotations

from pathlib import Path

from jaeger_mcp import (
    LiveMCPManager,
    MCPServerConfig,
    account_server_name,
    build_preset_config,
    load_mcp_server_configs,
    save_mcp_server_config,
    search_mcp_presets,
)


def test_account_server_name_slugifies_labels():
    assert account_server_name("aether_studio", "") == "aether_studio"
    assert account_server_name("aether_studio", "Work") == "aether_studio__work"
    assert account_server_name("homeclaw", "Main House / Lab") == "homeclaw__main_house_lab"
    assert account_server_name("homeclaw", "   ") == "homeclaw"


def test_search_mcp_presets_by_query_tags_and_category():
    all_presets = search_mcp_presets()
    assert len(all_presets) >= 7

    browser = search_mcp_presets(category="qa_browser")
    assert {p["preset_id"] for p in browser} == {"chrome_devtools", "playwright"}

    cad = search_mcp_presets("parametric viewport")
    assert [p["preset_id"] for p in cad] == ["aether_studio"]
    assert cad[0]["supports_multi_account"] is True
    assert "viewport" in cad[0]["tags"]

    none = search_mcp_presets("nonexistent-connector-xyz")
    assert none == []


def test_multi_account_preset_configs_and_persistence(tmp_path: Path):
    cfg_path = tmp_path / "mcp_servers.json"
    work = build_preset_config(
        "aether_studio",
        account_label="Work",
        instructions="Always export STEP and PNG views for review.",
        url="http://127.0.0.1:8780/mcp",
    )
    personal = build_preset_config(
        "aether_studio",
        account_label="Personal",
        instructions="Use personal scratch assemblies only.",
        url="http://127.0.0.1:8781/mcp",
    )
    assert work.name == "aether_studio__work"
    assert personal.name == "aether_studio__personal"
    assert work.preset_id == "aether_studio"
    assert work.account_label == "Work"
    assert work.instructions == "Always export STEP and PNG views for review."

    save_mcp_server_config(cfg_path, work)
    save_mcp_server_config(cfg_path, personal)

    loaded = {c.name: c for c in load_mcp_server_configs(cfg_path)}
    assert set(loaded) == {"aether_studio__work", "aether_studio__personal"}
    assert loaded["aether_studio__work"].account_label == "Work"
    assert loaded["aether_studio__work"].instructions == "Always export STEP and PNG views for review."
    assert loaded["aether_studio__work"].preset_id == "aether_studio"
    assert loaded["aether_studio__personal"].account_label == "Personal"

    # Disabled server is omitted by default and returned with include_disabled=True
    disabled = MCPServerConfig(
        name="aether_studio__personal",
        transport=personal.transport,
        url=personal.url,
        enabled=False,
        account_label=personal.account_label,
        instructions=personal.instructions,
        preset_id=personal.preset_id,
    )
    save_mcp_server_config(cfg_path, disabled)
    assert [c.name for c in load_mcp_server_configs(cfg_path)] == ["aether_studio__work"]
    all_loaded = {c.name: c for c in load_mcp_server_configs(cfg_path, include_disabled=True)}
    assert all_loaded["aether_studio__personal"].enabled is False
    assert all_loaded["aether_studio__personal"].instructions == "Use personal scratch assemblies only."


def test_live_manager_surfaces_account_label_and_connector_instructions():
    mgr = LiveMCPManager()
    work = build_preset_config(
        "aether_studio",
        account_label="Work",
        instructions="Prefer millimeter units.",
    )
    plain = build_preset_config("playwright")
    health = mgr.configure([work, plain])
    by_name = {h["name"]: h for h in health}
    assert by_name["aether_studio__work"]["account_label"] == "Work"
    assert by_name["aether_studio__work"]["instructions"] == "Prefer millimeter units."
    assert by_name["aether_studio__work"]["preset_id"] == "aether_studio"
    assert "instructions" not in by_name["playwright"]

    instructions = mgr.connector_instructions()
    assert instructions == [
        {
            "name": "aether_studio__work",
            "account_label": "Work",
            "preset_id": "aether_studio",
            "instructions": "Prefer millimeter units.",
        }
    ]
