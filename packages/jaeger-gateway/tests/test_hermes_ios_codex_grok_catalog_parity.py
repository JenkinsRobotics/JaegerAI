"""Hermes iOS model.options / models.list parity for GPT Codex and xAI Grok.

Field names follow the installed Hermes reference (read-only):
``hermes_cli/models_catalog_static.py`` provider groups and labels, and
``agent/reasoning_effort.py`` plus ``agent/transports/codex.py`` effort wires.
No live account, network, or secret is consulted.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from jaeger_gateway.compat.hermes.phone_catalog import picker
from jaeger_gateway.compat.hermes.phone_ws_rpc_dispatch import PHONE_MODELS_PROVIDER_KEY
from jaeger_gateway.routes_canonical_ws import CallerContext, _phone_model_options


def _inventory() -> dict:
    return {
        "active": "codex:gpt-6-sol",
        "models": [
            {"id": "codex:gpt-6.3-astra", "provider": "codex", "chat_capable": True, "is_cloud": True, "available": True},
            {"id": "codex:gpt-6.2-sol", "provider": "codex", "chat_capable": True, "is_cloud": True, "available": True},
            {"id": "codex:gpt-6.1-sol", "provider": "codex", "chat_capable": True, "is_cloud": True, "available": True},
            {"id": "codex:gpt-6-astra", "provider": "codex", "chat_capable": True, "is_cloud": True, "available": True},
            {"id": "codex:gpt-6-sol", "provider": "codex", "chat_capable": True, "is_cloud": True, "available": True},
            {"id": "codex:gpt-6-sol-900k", "provider": "codex", "chat_capable": True, "is_cloud": True, "available": True},
            {"id": "codex:gpt-5.6-luna", "provider": "codex", "chat_capable": True, "is_cloud": True, "available": True},
            {"id": "codex:gpt-5.4", "provider": "codex", "chat_capable": True, "is_cloud": True, "available": True},
            {"id": "openai:gpt-5.4-mini", "provider": "openai", "chat_capable": True, "is_cloud": True, "available": True},
            {"id": "xai:grok-4.3", "provider": "xai", "chat_capable": True, "is_cloud": True, "available": True},
            {"id": "xai-oauth:grok-4.7", "provider": "xai-oauth", "chat_capable": True, "is_cloud": True, "available": True},
            {"id": "xai-oauth:grok-4.6", "provider": "xai-oauth", "chat_capable": True, "is_cloud": True, "available": True},
            {"id": "xai-oauth:grok-4.5", "provider": "xai-oauth", "chat_capable": True, "is_cloud": True, "available": True},
            {"id": "grok:grok-4.20-multi-agent", "provider": "grok", "chat_capable": True, "is_cloud": True, "available": True},
        ],
    }


def test_codex_and_grok_rows_carry_hermes_groups_and_labels() -> None:
    pick = picker(_inventory(), "codex:gpt-6-sol")
    by_slug = {row["slug"]: row for row in pick["providers"]}

    codex = by_slug["codex"]
    assert codex["hermes_slug"] == "openai-codex"
    assert codex["label"] == "ChatGPT or Codex Subscription"
    assert codex["group_id"] == "openai"
    assert codex["group_label"] == "OpenAI"
    assert codex["group_description"] == "ChatGPT/Codex subscription or direct OpenAI API"
    assert codex["name"] == "ChatGPT or Codex Subscription"

    api = by_slug["openai"]
    assert api["hermes_slug"] == "openai-api"
    assert api["label"] == "OpenAI API"
    assert api["group_id"] == "openai"

    oauth = by_slug["xai-oauth"]
    assert oauth["hermes_slug"] == "xai-oauth"
    assert oauth["label"] == "xAI Grok OAuth (SuperGrok / Premium+)"
    assert oauth["group_id"] == "xai"
    assert oauth["group_label"] == "xAI Grok"
    assert oauth["group_description"] == "Direct API or SuperGrok / Premium+ OAuth"

    direct = by_slug["xai"]
    assert direct["hermes_slug"] == "xai"
    assert direct["label"] == "xAI"
    assert direct["group_id"] == "xai"

    groups = {row["group_id"]: row for row in pick["groups"]}
    assert groups["openai"]["kind"] == "group"
    assert groups["openai"]["label"] == "OpenAI"
    assert groups["openai"]["members"] == ["codex", "openai"]
    assert groups["xai"]["kind"] == "group"
    assert groups["xai"]["label"] == "xAI Grok"
    assert groups["xai"]["members"] == ["xai", "xai-oauth", "grok"]


def test_codex_and_grok_effort_ladders_match_hermes_wire() -> None:
    caps = picker(_inventory(), "codex:gpt-6-sol")["providers"]
    by_slug = {row["slug"]: row["capabilities"] for row in caps}

    sol = by_slug["codex"]["gpt-6-sol"]
    assert sol["reasoning"] is True
    assert sol["can_disable_reasoning"] is True
    assert sol["reasoning_efforts"] == ["low", "medium", "high", "xhigh", "max"]
    assert "persistent_reasoning" not in sol
    assert by_slug["codex"]["gpt-6-sol-900k"]["reasoning_efforts"] == sol["reasoning_efforts"]
    assert by_slug["codex"]["gpt-5.6-luna"]["reasoning_efforts"] == sol["reasoning_efforts"]

    astra = by_slug["codex"]["gpt-6.3-astra"]
    assert astra["can_disable_reasoning"] is False
    assert astra["persistent_reasoning"] is True
    assert astra["reasoning_efforts"] == ["low", "medium", "high", "xhigh", "max"]
    for bare in ("gpt-6.2-sol", "gpt-6.1-sol", "gpt-6-astra"):
        row = by_slug["codex"][bare]
        assert row["can_disable_reasoning"] is False
        assert row["reasoning_efforts"] == ["low", "medium", "high", "xhigh", "max"]
        assert "persistent_reasoning" not in row

    legacy = by_slug["codex"]["gpt-5.4"]
    assert legacy["can_disable_reasoning"] is True
    assert legacy["reasoning_efforts"] == ["low", "medium", "high", "xhigh"]

    grok = by_slug["xai-oauth"]
    assert "reasoning_efforts" not in grok["grok-4.7"]
    assert grok["grok-4.7"]["reasoning"] is True
    assert grok["grok-4.7"]["can_disable_reasoning"] is False
    assert grok["grok-4.6"]["reasoning_efforts"] == ["low", "medium", "high", "xhigh"]
    assert grok["grok-4.6"]["can_disable_reasoning"] is False
    assert grok["grok-4.5"]["reasoning_efforts"] == ["low", "medium", "high"]
    assert by_slug["xai"]["grok-4.3"]["reasoning_efforts"] == ["low", "medium", "high"]
    assert by_slug["grok"]["grok-4.20-multi-agent"]["reasoning_efforts"] == ["low", "medium", "high"]


@pytest.mark.asyncio
async def test_model_options_and_models_list_share_groups_labels_and_effort() -> None:
    inv = _inventory()
    app = {PHONE_MODELS_PROVIDER_KEY: lambda: inv}
    caller = CallerContext("owner:phone:iphone", frozenset({"chat"}), True, False)

    async def call(method: str) -> dict:
        return await _phone_model_options(
            listener=SimpleNamespace(),
            directory=SimpleNamespace(),
            caller=caller,
            profile="default",
            params={},
            phone_model=lambda: "default",
            method=method,
            app=app,
        )

    options = await call("model.options")
    listed = await call("models.list")
    assert options["groups"] == listed["groups"]
    assert options["providers"] == listed["providers"]
    assert listed["active"] == "codex:gpt-6-sol"

    by_id = {row["id"]: row for row in listed["models"]}
    sol = by_id["codex:gpt-6-sol"]
    assert sol["label"] == "GPT-6-sol"
    assert sol["group_id"] == "openai"
    assert sol["group_label"] == "OpenAI"
    assert sol["hermes_slug"] == "openai-codex"
    assert sol["capabilities"]["reasoning_efforts"] == ["low", "medium", "high", "xhigh", "max"]

    grok = by_id["xai-oauth:grok-4.7"]
    assert grok["label"] == "Grok 4.7"
    assert grok["group_id"] == "xai"
    assert grok["group_label"] == "xAI Grok"
    assert grok["hermes_slug"] == "xai-oauth"
    assert "reasoning_efforts" not in grok["capabilities"]

    legacy = by_id["xai:grok-4.3"]
    assert legacy["label"] == "Grok 4.3"
    assert legacy["capabilities"]["reasoning_efforts"] == ["low", "medium", "high"]
