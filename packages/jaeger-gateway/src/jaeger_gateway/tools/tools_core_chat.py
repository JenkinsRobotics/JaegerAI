"""Core Chat, Health, MCP, Models, Research, Bus, Business & Minecraft domain tool pack."""

from __future__ import annotations

import logging
from typing import Any

from jaeger_authority import evaluate_cloud_egress

from ..runtime_modules.business_support import business_available
from . import ToolRegFn

logger = logging.getLogger(__name__)


def register_core_chat_tools(runtime: Any, reg: ToolRegFn) -> None:
    reg(
        "mcp_manage",
        "Inspect, register, update, reload, remove, OAuth 2.1-authenticate, or query MCP Resources/Prompts safely through the Gateway's managed MCP store "
        "(never edit ~/.jaeger/mcp_servers.json directly, never hand-roll /tmp OAuth scripts, and never store OAuth tokens in memory_remember). "
        "Use action='oauth_start' to initiate native browser PKCE OAuth (discovers .well-known metadata, registers client, opens browser, captures loopback callback, saves token securely, and hot-reloads MCP), "
        "action='oauth_status' to check pending flow or token expiry, action='oauth_refresh' to renew an expired token, "
        "action='list_resources'/'read_resource' to inspect MCP resources, and action='list_prompts'/'get_prompt' to resolve MCP prompts.",
        {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "status", "presets", "upsert", "reload", "delete",
                        "oauth_start", "oauth_status", "oauth_refresh",
                        "list_resources", "read_resource", "list_prompts", "get_prompt",
                    ],
                    "default": "status",
                },
                "name": {"type": "string", "description": "Server name (required for upsert/delete/oauth_start/oauth_refresh/resources/prompts unless preset is set)"},
                "preset": {"type": "string", "description": "Optional built-in preset id"},
                "transport": {"type": "string", "enum": ["stdio", "streamable_http", "sse"]},
                "url": {"type": "string", "description": "Remote MCP server URL (e.g. https://api.monarch.com/mcp)"},
                "uri": {"type": "string", "description": "MCP resource URI for action='read_resource'"},
                "prompt_name": {"type": "string", "description": "MCP prompt name for action='get_prompt'"},
                "arguments": {"type": "object", "description": "Optional arguments for action='get_prompt'"},
                "scope": {"type": "string", "description": "Optional OAuth scope string for oauth_start (e.g. 'mcp:read mcp:write')"},
                "flow_id": {"type": "string", "description": "Optional flow_id returned by oauth_start for oauth_status"},
                "open_browser": {"type": "boolean", "default": True, "description": "Open system browser automatically on oauth_start"},
                "command": {"type": "string"},
                "args": {"type": "array", "items": {"type": "string"}},
                "headers": {"type": "object"},
                "bearer_token": {"type": "string"},
                "connect": {"type": "boolean", "default": True},
            },
        },
        lambda args: runtime._mcp_manage_tool(args),
        read_only=False,
        source="jaeger-mcp",
    )
    reg(
        "privacy_classify",
        "Deterministically classify content sensitivity (public/personal/private/sensitive/secret) and whether cloud egress is allowed.",
        {
            "type": "object",
            "properties": {
                "content": {"type": "string"},
                "local_only_mode": {"type": "boolean", "default": False},
            },
            "required": ["content"],
        },
        lambda args: evaluate_cloud_egress(
            str(args["content"]),
            local_only_mode=bool(args.get("local_only_mode", False)),
        ).to_dict(),
        read_only=True,
        source="jaeger-authority",
    )
    if business_available(runtime):
        reg(
            "business_team",
            "Inspect the 8-role autonomous business team roster, daily spend budget, and active projects.",
            {"type": "object", "properties": {}},
            lambda _args: {
                "team": runtime.business.list_team(),
                "budgets": runtime.business.budget_summary(),
                "projects": [p.to_dict() for p in runtime.business.list_projects()],
            },
            read_only=True,
            source="jaeger-business",
        )
    reg(
        "decision_digest",
        "Return the batched 60-second Owner Decision Digest: autonomous work completed in the last 24h, pending approvals, Work Board cards needing an owner decision, AutoDream skill proposals, Trust Ladder standing-grant suggestions, active Standing Grants, and live Cloud Budget / RAM / JEV Time-Efficiency metrics.",
        {"type": "object", "properties": {}},
        lambda _args: runtime.build_decision_digest(),
        read_only=True,
        source="jaeger-gateway",
    )
    if not runtime.portable_core:
        reg(
            "gateway_restart",
            "Safely restart the live JaegerAI Gateway to load updated code or restore launchd management. Runs a Python import pre-flight check and flushes SQLite WAL first so broken code cannot brick the server; blocked while E-Stop is active.",
            {
                "type": "object",
                "properties": {
                    "reason": {"type": "string", "description": "Short reason for restarting"},
                    "dry_run": {"type": "boolean", "default": False, "description": "If true, run pre-flight check without restarting"},
                    "delay_s": {"type": "number", "default": 1.2, "description": "Seconds to wait before reloading so the reply finishes cleanly"},
                },
            },
            lambda args: runtime._gateway_restart(
                reason=str(args.get("reason") or "owner_requested"),
                dry_run=bool(args.get("dry_run", False)),
                delay_s=float(args.get("delay_s") or 1.2),
            ),
            read_only=False,
            source="jaeger-gateway",
        )
        from ..runtime_modules.self_repair_service import self_repair_tool

        reg(
            "self_repair",
            "Rollback-safe self-repair pipeline for JaegerAI source code: `prepare` acquires an isolated git worktree, `verify` runs fail-closed safety + Stage-0 + targeted pytest inside the worktree, `apply` arms a detached watchdog that drains active turns, cherry-picks onto a repair branch, restarts the Gateway, verifies /health + /v1/health + stability soak, and auto-rolls back git HEAD on boot failure, and `status` inspects receipts.",
            {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["prepare", "verify", "peer_verify", "apply", "status"],
                        "description": "Self-repair lifecycle step",
                    },
                    "repair_id": {"type": "string", "description": "Repair ID returned by prepare"},
                    "slug": {"type": "string", "description": "Short worktree branch slug for prepare"},
                    "test_paths": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Targeted pytest paths to verify inside the isolated worktree",
                    },
                    "verify_level": {
                        "type": "string",
                        "enum": ["minimal", "stage0", "ci"],
                        "default": "stage0",
                    },
                    "reason": {"type": "string", "description": "Commit/reload summary for apply"},
                    "allow_protected_branch": {"type": "boolean", "default": False},
                    "apply_in_place": {"type": "boolean", "default": False},
                    "dry_run": {"type": "boolean", "default": False},
                    "full_ci": {
                        "type": "boolean",
                        "default": False,
                        "description": "For verify: also run the full ./jaeger verify ci gate",
                    },
                    "verifier": {
                        "type": "string",
                        "description": "For peer_verify: name of the independent peer reviewer (e.g. reliability_auditor)",
                    },
                    "verdict": {
                        "type": "string",
                        "enum": ["approved", "rejected"],
                        "default": "approved",
                        "description": "For peer_verify: the peer reviewer's verdict",
                    },
                    "notes": {"type": "string", "description": "For peer_verify: optional review notes"},
                    "require_peer_verification": {
                        "type": "boolean",
                        "default": True,
                        "description": "For apply: require an approved peer_verify receipt (default true)",
                    },
                },
                "required": ["action"],
            },
            lambda args: self_repair_tool(runtime, args),
            read_only=False,
            source="jaeger-gateway",
        )
    from ..runtime_modules.settings_control_service import (
        apply_settings_change,
        inspect_settings,
        rollback_settings,
    )

    reg(
        "jaeger_settings_inspect",
        "Inspect Jaeger's live running configuration vs saved settings, list all configurable settings & allowed values, inspect capabilities/tools/skills/MCP/integrations, list available models, inspect config change history, diff saved vs running state, explain a specific setting, or explain why the current model/provider was chosen. Read-only; never exposes secrets or credentials.",
        {
            "type": "object",
            "properties": {
                "section": {
                    "type": "string",
                    "enum": [
                        "summary",
                        "all",
                        "routing",
                        "preferences",
                        "models",
                        "schema",
                        "capabilities",
                        "diff",
                        "explain_route",
                        "explain_setting",
                        "compare",
                        "history",
                    ],
                    "default": "all",
                    "description": "Which settings/introspection view to return. Use 'explain_route' for 'why this model/provider?', 'capabilities' for tools/skills/MCP/limitations, 'diff' for saved vs running differences, 'compare' with key='revA..revB' (or single rev_id), or 'explain_setting' with key='<name>'.",
                },
                "key": {
                    "type": "string",
                    "description": "Setting key when section='explain_setting', or revision ID / 'revA..revB' range when section='compare'.",
                },
                "session_id": {
                    "type": "string",
                    "description": "Optional session ID for session-scoped overrides and context usage (defaults to active session).",
                },
                "history_limit": {
                    "type": "integer",
                    "default": 10,
                    "description": "Maximum number of recent config revisions to return when inspecting history.",
                },
            },
        },
        lambda args: inspect_settings(
            runtime,
            section=str(args.get("section") or "all"),
            key=str(args.get("key") or "") or None,
            session_id=str(args.get("session_id") or "") or None,
            history_limit=(
                int(args["history_limit"])
                if isinstance(args.get("history_limit"), int) and not isinstance(args.get("history_limit"), bool)
                else 10
            ),
        ),
        read_only=True,
        source="jaeger-gateway",
    )
    reg(
        "jaeger_settings_update",
        "Modify authorized Jaeger settings conversationally (switch global default 'model' or per-conversation 'session_model', reasoning_effort, routing_mode, jev_sensitive_local_only, fallback, budgets, appearance.theme, etc.) OR restore a previous configuration with action='rollback'. Applies through the same underlying stores as the UI, verifies the change took effect, records revision history, and synchronizes the UI. Sensitive changes require explicit owner confirmation (confirmed_sensitive=true).",
        {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["update", "rollback"],
                    "default": "update",
                    "description": "Use 'update' to apply changes, or 'rollback' to restore a previous configuration revision.",
                },
                "changes": {
                    "type": "object",
                    "description": "Map of setting keys to new values (e.g. {'session_model': 'omlx:qwen3-4b'} for this conversation only, or {'model': 'chatgpt:gpt-5.4', 'reasoning_effort': 'high', 'jev_sensitive_local_only': true, 'appearance.theme': 'dark'}).",
                },
                "session_id": {
                    "type": "string",
                    "description": "Optional session ID when updating 'session_model' (defaults to active session).",
                },
                "revision_id": {
                    "type": "string",
                    "description": "Optional specific revision_id for action='rollback' (defaults to latest revision).",
                },
                "reason": {
                    "type": "string",
                    "description": "Short human-readable reason for the configuration change.",
                },
                "confirmed_sensitive": {
                    "type": "boolean",
                    "default": False,
                    "description": "Set true ONLY after explicit owner confirmation for sensitive changes (budget increase or disabling local-only privacy).",
                },
            },
        },
        lambda args: (
            rollback_settings(
                runtime,
                revision_id=str(args.get("revision_id") or "") or None,
                session_id=str(args.get("session_id") or "") or None,
                reason=str(args.get("reason") or "owner_rollback"),
                confirmed_sensitive=bool(args.get("confirmed_sensitive", False)),
            )
            if str(args.get("action") or "update").strip().lower() == "rollback"
            else apply_settings_change(
                runtime,
                args.get("changes") if isinstance(args.get("changes"), dict) else {},
                session_id=str(args.get("session_id") or "") or None,
                reason=str(args.get("reason") or ""),
                confirmed_sensitive=bool(args.get("confirmed_sensitive", False)),
            )
        ),
        read_only=False,
        source="jaeger-gateway",
    )
    reg(
        "self_health",
        "Inspect and maintain JaegerAI's own live health: checks git commit staleness, launchd management, tool visibility parity, SQLite integrity/WAL, stuck jobs, oMLX/MLX local model connectivity, and chat context size. Use action='diagnose' to inspect, action='repair' to checkpoint DBs/reconcile stuck jobs/refresh tools (and optionally restart_if_stale=true or reset_chat=true), or action='restart' to safely reload Gateway.",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["diagnose", "repair", "maintain", "restart"], "default": "diagnose"},
                "restart_if_stale": {"type": "boolean", "default": False, "description": "During repair, restart Gateway if code is stale or unmanaged"},
                "reset_chat": {"type": "boolean", "default": False, "description": "During repair, non-destructively reset active chat context (memory preserved)"},
                "session_id": {"type": "string", "description": "Optional session ID for context reset (defaults to main chat)"},
            },
        },
        lambda args: runtime._self_health(
            action=str(args.get("action") or "diagnose"),
            restart_if_stale=bool(args.get("restart_if_stale", False)),
            reset_chat=bool(args.get("reset_chat", False)),
            session_id=str(args.get("session_id") or "") or None,
        ),
        read_only=False,
        source="jaeger-gateway",
    )
    reg(
        "self_health_diagnose",
        "Strictly read-only JaegerAI live health snapshot (git commit freshness, launchd status, tool parity, SQLite integrity/WAL, stuck jobs, oMLX/MLX local model connectivity, and RAM/governor state). Safe for read-only routines and reviewers.",
        {"type": "object", "properties": {}},
        lambda _args: runtime._self_health(
            action="diagnose",
            restart_if_stale=False,
            reset_chat=False,
            session_id=None,
        ),
        read_only=True,
        source="jaeger-gateway",
    )
    reg(
        "agent_bus",
        (
            "Direct agent-to-agent messaging & graceful restart coordination bus (separate from the owner's main chat). "
            "Read messages from peer coding/subagents (e.g. antigravity, codex, claude-code), reply or hand off tasks, "
            "and signal `ready_for_restart` when a peer requests a graceful Gateway restart."
        ),
        {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["status", "inbox", "send", "ack", "ready_for_restart"],
                },
                "to_agent": {
                    "type": "string",
                    "description": "Recipient agent ID when action='send' (e.g. 'antigravity', 'codex', 'all').",
                },
                "kind": {
                    "type": "string",
                    "enum": ["notice", "handoff", "question", "ack", "status", "restart_request"],
                    "default": "notice",
                },
                "subject": {"type": "string"},
                "body": {"type": "string", "description": "Message text, reply note, or restart handoff summary."},
                "message_id": {"type": "string", "description": "Message ID to acknowledge when action='ack'."},
                "limit": {"type": "integer", "default": 20},
            },
            "required": ["action"],
        },
        lambda args: runtime._agent_bus_tool(args),
        read_only=False,
        source="jaeger-gateway",
    )
    reg(
        "model_cookbook",
        "Hardware-fit local model Cookbook across LLMs, Vision, Image Gen, STT, TTS, and Embeddings (with optional what-if RAM simulation).",
        {
            "type": "object",
            "properties": {
                "modality": {
                    "type": "string",
                    "enum": ["all", "llm", "vision", "image_gen", "stt", "tts", "embedding"],
                    "default": "all",
                },
                "what_if_ram_gb": {"type": "number"},
                "include_unfit": {"type": "boolean", "default": True},
            },
        },
        lambda args: runtime._cookbook_info(
            modality=str(args.get("modality") or "all"),
            host_ram_gb=float(args["what_if_ram_gb"]) if args.get("what_if_ram_gb") is not None else None,
            include_unfit=bool(args.get("include_unfit", True)),
        ),
        read_only=True,
        source="jaeger-models",
    )
    reg(
        "model_roundtable",
        "Compare multiple models side-by-side (optional blind A/B mode, peer critique, and unified consensus synthesis).",
        {
            "type": "object",
            "properties": {
                "prompt": {"type": "string"},
                "models": {"type": "array", "items": {"type": "string"}},
                "blind": {"type": "boolean", "default": False},
                "critique_round": {"type": "boolean", "default": False},
                "consensus": {"type": "boolean", "default": True},
            },
            "required": ["prompt"],
        },
        lambda args: runtime._run_roundtable(
            prompt=str(args["prompt"]),
            models=list(args.get("models") or ()),
            blind=bool(args.get("blind", False)),
            critique_round=bool(args.get("critique_round", False)),
            consensus=bool(args.get("consensus", True)),
        ),
        read_only=True,
        source="jaeger-models",
    )
    reg(
        "model_telemetry",
        "Inspect live provider balances (Ollama Cloud / OpenRouter), per-model pricing per MTok, 7-day SQLite usage/cost burn ledger, and rate-limit headroom. Read-only.",
        {
            "type": "object",
            "properties": {
                "window_days": {"type": "number", "default": 7.0},
                "include_live_providers": {"type": "boolean", "default": True},
                "include_openrouter_catalog": {"type": "boolean", "default": False},
            },
        },
        lambda args: runtime._model_telemetry_info(
            window_days=float(args.get("window_days") or 7.0),
            include_live_providers=bool(args.get("include_live_providers", True)),
            include_openrouter_catalog=bool(args.get("include_openrouter_catalog", False)),
        ),
        read_only=True,
        source="jaeger-models",
    )
    reg(
        "model_risk_cards",
        "Inspect industry-standard OWASP LLM Top 10, refusal-calibration, cost, data-residency, and trust-zone risk flags detected for all installed cloud & local models (or a specific model). Read-only.",
        {
            "type": "object",
            "properties": {
                "model_id": {"type": "string", "description": "Optional specific model ID to inspect"},
            },
        },
        lambda args: runtime._model_risk_cards(
            model_id=str(args.get("model_id") or "").strip() or None,
        ),
        read_only=True,
        source="jaeger-models",
    )
    reg(
        "model_eval_compare",
        "Run defensive Cloud vs. Local evaluation suite (OWASP IPI/secret/agency probes, BFCL JSON accuracy, XSTest/OR-Bench false-refusal & tone calibration, sycophancy, latency & cost) and persist updated risk cards.",
        {
            "type": "object",
            "properties": {
                "models": {"type": "array", "items": {"type": "string"}},
            },
        },
        lambda args: runtime._run_model_eval(
            models=list(args.get("models") or ()),
        ),
        read_only=True,
        source="jaeger-models",
    )
    reg(
        "deep_research",
        "Run autonomous multi-step web research (sub-queries, safe page reading, cited Markdown + Visual HTML report saved to ~/.jaeger/reports/).",
        {
            "type": "object",
            "properties": {
                "topic": {"type": "string"},
                "max_queries": {"type": "integer", "default": 3, "minimum": 1, "maximum": 5},
                "max_sources": {"type": "integer", "default": 6, "minimum": 1, "maximum": 12},
                "fetch_pages": {"type": "boolean", "default": True},
            },
            "required": ["topic"],
        },
        lambda args: runtime._run_deep_research(
            topic=str(args["topic"]),
            max_queries=int(args.get("max_queries") or 3),
            max_sources=int(args.get("max_sources") or 6),
            fetch_pages=bool(args.get("fetch_pages", True)),
        ),
        read_only=False,
        source="jaeger-orchestration",
    )
    reg(
        "get_current_time",
        "Return the exact current local date, time, day of week, and timezone on this Mac, and optionally flash a glowing LED clock overlay on your avatar's body for a few seconds.",
        {
            "type": "object",
            "properties": {
                "show_on_avatar": {
                    "type": "boolean",
                    "description": "When true (default), briefly fade in the live digital clock on the avatar's LED surface.",
                },
                "duration_ms": {
                    "type": "integer",
                    "description": "How long to display the LED clock overlay in milliseconds (default 5200).",
                },
            },
        },
        lambda args: runtime._get_current_time_tool(args),
        read_only=True,
        source="jaeger-cognition",
    )
    from ..coordinator import ACTIVE_RUN_CONTEXT
    from ..store import resolve_dispatch_session_id

    def _update_steps_tool(args: dict[str, Any]) -> dict[str, Any]:
        raw_steps = args.get("steps")
        if not isinstance(raw_steps, list) or not raw_steps:
            raise ValueError("steps must be a non-empty list of {title, status} items (at most 12)")
        normalized: list[dict[str, str]] = []
        valid_statuses = {"pending", "in_progress", "done", "skipped", "failed"}
        for idx, item in enumerate(raw_steps[:12]):
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            status = str(item.get("status") or "pending").strip().lower()
            if status not in valid_statuses:
                status = "pending"
            normalized.append({
                "id": str(item.get("id") or f"step_{idx + 1}"),
                "title": title[:200],
                "status": status,
            })
        if not normalized:
            raise ValueError("steps must contain at least one item with a non-empty title")
        ctx = ACTIVE_RUN_CONTEXT.get() or {}
        sid = str(ctx.get("session_id") or "") or resolve_dispatch_session_id(runtime)
        req_id = str(ctx.get("request_id") or "")
        gen = int(ctx.get("generation") or 0)
        from ..runtime_modules.shared_objectives import register as register_objective
        shared = register_objective(runtime, ctx, args.get("public_objective"), normalized)
        payload = {"session_id": sid, "request_id": req_id, "steps": normalized}
        try:
            runtime.hub.publish(sid, "todo.updated", payload, generation=gen if gen > 0 else None)
        except Exception:  # noqa: BLE001
            logger.debug("Could not publish todo.updated to SessionEventHub for %s", sid, exc_info=True)
        runtime.global_bus.publish("todo.updated", payload)
        completed = sum(1 for s in normalized if s["status"] in ("done", "skipped"))
        return {
            "ok": True,
            "session_id": sid,
            "completed": completed,
            "total": len(normalized),
            **({"objective_shared": shared} if "public_objective" in args else {}),
            "steps": normalized,
        }

    reg(
        "update_steps",
        "Publish a live ordered step checklist (3 to 12 short imperative steps) to the UI while executing a multi-step task, plan, or `/goal`. "
        "Always send the full list; mark the active step 'in_progress' and finished steps 'done' (or 'skipped'/'failed').",
        {
            "type": "object",
            "properties": {
                "public_objective": {"type": "string", "description": "Optional public task title for Ares and Alpha, 4-90 characters. No private data."},
                "steps": {
                    "type": "array",
                    "description": "Full ordered list of steps (at most 12). Replaces any previous list.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string", "description": "Short imperative step title (2-8 words)."},
                            "status": {
                                "type": "string",
                                "enum": ["pending", "in_progress", "done", "skipped", "failed"],
                            },
                        },
                        "required": ["title", "status"],
                    },
                },
            },
            "required": ["steps"],
        },
        _update_steps_tool,
        read_only=True,
        source="jaeger-gateway",
    )
    reg(
        "minecraft_status",
        "Observe Jaeger's headless Mineflayer Minecraft body state, coordinates, active goal, and learned Voyager skills.",
        {"type": "object", "properties": {}},
        lambda _args: {
            "embodiment": runtime.minecraft.observe(),
            "learned_skills": [s.to_dict() for s in runtime.minecraft_skills.list_skills()[:10]],
        },
        read_only=True,
        source="jaeger-embodiment-minecraft",
    )
    reg(
        "minecraft_act",
        "Control Jaeger's headless Minecraft embodiment including Mindcraft & ARES co-op actions "
        "(connect, disconnect, set_goal, move_to, gather, chat, read_chat, nearby_players, "
        "follow_player, go_to_player, give_to_player, eat, go_to_bed, guard_area, build_blueprint, "
        "save_location, list_locations, goto_location, join_guide, lan_broadcast, set_mode, stop_actions, step, checkpoint, pause).",
        {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "connect", "disconnect", "set_goal", "move_to", "gather", "chat",
                        "read_chat", "nearby_players", "follow_player", "go_to_player",
                        "give_to_player", "eat", "go_to_bed", "guard_area", "build_blueprint",
                        "save_location", "list_locations", "goto_location", "join_guide",
                        "lan_broadcast", "set_mode", "stop_actions", "step", "checkpoint", "pause",
                    ],
                },
                "goal": {"type": "string"},
                "host": {"type": "string"},
                "port": {"type": "integer"},
                "bedrock_port": {"type": "integer"},
                "username": {"type": "string"},
                "player": {"type": "string"},
                "name": {"type": "string"},
                "notes": {"type": "string"},
                "blueprint": {"type": "string", "enum": ["shelter", "monument", "farm", "town_hall"]},
                "radius": {"type": "integer"},
                "distance": {"type": "integer"},
                "mode": {"type": "string", "enum": ["self_preservation", "auto_eat", "self_defense", "unstuck", "follow_player", "guard_area"]},
                "enabled": {"type": "boolean"},
                "message": {"type": "string"},
                "code": {"type": "string"},
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "z": {"type": "integer"},
                "item": {"type": "string"},
                "count": {"type": "integer"},
                "since_id": {"type": "integer"},
                "reason": {"type": "string"},
            },
            "required": ["action"],
        },
        lambda args: (
            runtime.minecraft.checkpoint(reason=str(args.get("reason") or "agent"))
            if args["action"] == "checkpoint"
            else (
                runtime.minecraft.pause(reason=str(args.get("reason") or "agent"))
                if args["action"] == "pause"
                else runtime.minecraft.act(str(args["action"]), args)
            )
        ),
        read_only=False,
        source="jaeger-embodiment-minecraft",
    )
