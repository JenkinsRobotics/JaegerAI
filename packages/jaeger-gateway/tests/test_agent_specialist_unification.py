"""Tests for Agent & Specialist Registry Unification."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from jaeger_gateway import native_identity
from jaeger_gateway.agent_registry import (
    CANONICAL_CALLSIGN_ALIASES,
    get_canonical_agent,
    list_canonical_agents,
    resolve_agent_id,
)
from jaeger_gateway.compat.hermes.phone_directory import PhoneDirectory
from jaeger_gateway.compat.hermes.phone_profiles import session_profile
from jaeger_gateway.runtime_modules.character_catalog_service import list_specialist_agents
from jaeger_gateway.runtime_modules.subagent_delegator import worker_specialist
from jaeger_gateway.store import GatewayStore
from jaeger_orchestration.roster import BotRoster, SpecialistBot


def test_resolve_agent_id_maps_all_callsign_aliases_and_passes_through():
    expected = {
        "rivet": "systems_principal",
        "vale": "reliability_auditor",
        "folio": "research_strategist",
        "caliper": "robotics_architect",
        "lumen": "creative_producer",
    }
    assert CANONICAL_CALLSIGN_ALIASES == expected
    for alias, canonical in expected.items():
        assert resolve_agent_id(alias) == canonical
        assert resolve_agent_id(alias.upper()) == canonical
        assert resolve_agent_id(f"  {alias.title()}  ") == canonical
        assert resolve_agent_id(canonical) == canonical

    assert resolve_agent_id("codex") == "codex"
    assert resolve_agent_id("custom_specialist") == "custom_specialist"
    assert resolve_agent_id("  ") == ""


def test_bot_roster_kind_aliases_resolve_and_partitioning(tmp_path: Path):
    # Simulate an older bot_roster.json without kind or aliases fields.
    legacy_path = tmp_path / "bot_roster.json"
    legacy_path.write_text(
        json.dumps(
            {
                "version": 1,
                "bots": [
                    {
                        "bot_id": "systems_principal",
                        "name": "Systems Principal",
                        "specialty": "Architecture & implementation",
                        "instructions": "Keep diffs small and verified.",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    roster = BotRoster(tmp_path, seed_specialists=False)
    loaded = roster.resolve("systems_principal")
    assert loaded is not None
    assert loaded.kind == "agent"
    assert loaded.aliases == ()

    # Upsert aliases and a runner entry.
    updated = roster.upsert(
        bot_id="systems_principal",
        name="Systems Principal",
        specialty="Architecture & implementation",
        instructions="Keep diffs small and verified.",
        aliases=["Rivet", "sys_principal"],
    )
    assert updated.aliases == ("rivet", "sys_principal")
    serialized = updated.to_dict()
    assert serialized["kind"] == "agent"
    assert serialized["aliases"] == ["rivet", "sys_principal"]

    runner = roster.upsert(
        bot_id="codex",
        name="Codex",
        specialty="CLI coding runner",
        kind="runner",
        aliases=["codex-cli"],
    )
    assert runner.kind == "runner"

    # list_agents / list_runners / list_bots
    assert [b.bot_id for b in roster.list_agents()] == ["systems_principal"]
    assert [b.bot_id for b in roster.list_runners()] == ["codex"]
    assert {b.bot_id for b in roster.list_bots()} == {"systems_principal", "codex"}

    # resolve() precedence: exact bot_id -> alias -> unique name
    assert roster.resolve("SYSTEMS_PRINCIPAL") == updated
    assert roster.resolve("rivet") == updated
    assert roster.resolve("codex-cli") == runner
    assert roster.resolve("Systems Principal") == updated

    # Ambiguous display name raises ValueError
    roster.upsert(bot_id="alpha", name="SharedName", specialty="One")
    roster.upsert(bot_id="beta", name="SharedName", specialty="Two")
    with pytest.raises(ValueError, match="Ambiguous specialist name"):
        roster.resolve("sharedname")


def test_list_canonical_agents_deduplicates_legacy_roster_and_excludes_runners(tmp_path: Path):
    roster = BotRoster(tmp_path, seed_specialists=False)
    roster.upsert(
        bot_id="rivet",
        name="Rivet",
        specialty="Legacy systems bot",
        instructions="Always verify package boundaries and redact sk-1234567890abcdef.",
        model_override="anthropic:claude-opus",
    )
    roster.upsert(
        bot_id="systems_principal",
        name="Systems Principal",
        specialty="Implementation & Architecture",
        instructions="",  # auto-generates generic template; rivet's custom instructions should win
    )
    roster.upsert(
        bot_id="codex",
        name="Codex",
        specialty="External coding runner",
        kind="runner",
    )

    store = GatewayStore(tmp_path / "gateway.db")
    with store._connect() as db:
        native_identity.save(db, "reliability_auditor", {"callsign": "Sentinel"})
        db.execute(
            "CREATE TABLE IF NOT EXISTS nexus_agent_profiles "
            "(agent_id TEXT PRIMARY KEY, name TEXT NOT NULL, name_key TEXT NOT NULL UNIQUE)"
        )
        db.execute(
            "INSERT INTO nexus_agent_profiles(agent_id, name, name_key) VALUES (?, ?, ?)",
            ("profile-custom1", "Atlas", "atlas"),
        )

    agents = list_canonical_agents(store=store, roster=roster)
    agent_ids = [a["agent_id"] for a in agents]
    assert agent_ids.count("systems_principal") == 1
    assert "rivet" not in agent_ids
    assert "codex" not in agent_ids
    assert "profile-custom1" in agent_ids

    sp = next(a for a in agents if a["agent_id"] == "systems_principal")
    assert sp["id"] == "systems_principal"
    assert sp["callsign"] == "Rivet"
    assert sp["name"] == "Rivet"
    assert sp["role"] == "Systems Principal"
    assert sp["kind"] == "agent"
    assert sp["builtin"] is True
    assert "rivet" in sp["aliases"]
    assert "Always verify package boundaries" in sp["instructions"]
    assert "sk-1234567890abcdef" not in sp["instructions"]
    assert "[REDACTED]" in sp["instructions"]
    assert sp["model_override"] == "anthropic:claude-opus"

    auditor = next(a for a in agents if a["agent_id"] == "reliability_auditor")
    assert auditor["callsign"] == "Sentinel"
    assert auditor["name"] == "Sentinel"

    with_runners = list_canonical_agents(store=store, roster=roster, include_runners=True)
    codex = next((a for a in with_runners if a["agent_id"] == "codex"), None)
    assert codex is not None
    assert codex["kind"] == "runner"

    assert get_canonical_agent("rivet", store=store, roster=roster)["agent_id"] == "systems_principal"


def test_retired_canonical_agent_cannot_be_revived_by_enabled_legacy_alias(tmp_path: Path):
    roster = BotRoster(tmp_path, seed_specialists=False)
    roster.upsert(bot_id="systems_principal", name="Systems Principal", specialty="Systems", enabled=False)
    roster.upsert(bot_id="rivet", name="Rivet", specialty="Legacy", enabled=True)
    roster.upsert(bot_id="vale", name="Vale", specialty="Reliability", enabled=True)

    agents = list_canonical_agents(roster=roster)
    assert "systems_principal" not in {agent["agent_id"] for agent in agents}
    assert "reliability_auditor" in {agent["agent_id"] for agent in agents}
    assert get_canonical_agent("rivet", roster=roster) is None
    assert get_canonical_agent("systems_principal", roster=roster) is None
    assert roster.get("rivet") is not None  # No deletion of owner configuration.


def test_worker_specialist_resolves_aliases_and_runners(tmp_path: Path):
    roster = BotRoster(tmp_path, seed_specialists=False)
    roster.upsert(
        bot_id="systems_principal",
        name="Systems Principal",
        specialty="Code & architecture",
        aliases=["rivet"],
    )
    roster.upsert(
        bot_id="codex",
        name="Codex",
        specialty="CLI runner",
        kind="runner",
    )
    rt = SimpleNamespace(bot_roster=roster)

    by_alias = worker_specialist(rt, "rivet")
    by_canonical = worker_specialist(rt, "systems_principal")
    assert by_alias is not None
    assert by_alias == by_canonical
    assert by_alias.bot_id == "systems_principal"

    runner = worker_specialist(rt, "codex")
    assert runner is not None
    assert runner.bot_id == "codex"

    # Legacy-only roster (only "rivet" saved, no "systems_principal")
    legacy_dir = tmp_path / "legacy"
    legacy_roster = BotRoster(legacy_dir, seed_specialists=False)
    legacy_roster.upsert(bot_id="rivet", name="Rivet", specialty="Legacy systems bot")
    legacy_rt = SimpleNamespace(bot_roster=legacy_roster)
    assert worker_specialist(legacy_rt, "rivet") == worker_specialist(legacy_rt, "systems_principal")


def test_session_profile_normalizes_legacy_callsign_bot_id():
    row = {
        "session_id": "sess_legacy_rivet",
        "kind": "agent_chat",
        "metadata": {"bot_id": "rivet", "source": "mobile"},
    }
    assert session_profile(row) == "systems_principal"

    row_upper = {
        "session_id": "sess_legacy_vale",
        "kind": "agent_chat",
        "metadata": {"bot_id": "Vale", "source": "mobile"},
    }
    assert session_profile(row_upper) == "reliability_auditor"


def test_phone_directory_and_catalog_enrichment(tmp_path: Path):
    store = GatewayStore(tmp_path / "gateway.db")
    directory = PhoneDirectory(store, None, None)
    rows = directory.rows()
    assert len(rows) == 5
    sp_row = rows["systems_principal"]
    assert sp_row["name"] == "systems_principal"
    assert sp_row["display_name"] == "Systems Principal"
    assert sp_row["description"] == "Systems Principal"

    rt = SimpleNamespace(store=store, bot_roster=None, business=None)
    catalog = list_specialist_agents(rt)
    assert catalog["ok"] is True
    sp_entry = next(a for a in catalog["agents"] if a["agent_id"] == "systems_principal")
    assert sp_entry["callsign"] == "Systems Principal"
    assert sp_entry["role"] == "Systems Principal"
    assert sp_entry["name"] == "Systems Principal"
    assert sp_entry["discipline"]
    assert sp_entry["tool_scope"]


def test_sidebar_empty_roster_does_not_restore_specialists(tmp_path: Path):
    rt = SimpleNamespace(store=GatewayStore(tmp_path / "sidebar.db"), business=None,
                         bot_roster=SimpleNamespace(list_bots=lambda: []))
    assert list_specialist_agents(rt)["agents"] == []
    rt.bot_roster.list_bots = lambda: [SimpleNamespace(bot_id="rivet", enabled=True)]
    assert [a["agent_id"] for a in list_specialist_agents(rt)["agents"]] == ["systems_principal"]
