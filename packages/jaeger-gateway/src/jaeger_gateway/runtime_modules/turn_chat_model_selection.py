"""Chat turn model selection: exact saved model ids versus adaptive capability tiers."""

from __future__ import annotations

from typing import Any

from jaeger_models import is_capability_tier


def selection_is_exact(model_id: str | None, *, capability_tier: str = "") -> bool:
    """A saved model id is exact. Capability tiers stay adaptive."""
    if str(capability_tier or "").strip():
        return False
    raw = str(model_id or "").strip()
    return bool(raw) and not is_capability_tier(raw)


def resolve_chat_turn_model(
    rt: Any,
    prompt: str,
    *,
    client_controls: Any,
    session_model_override: str,
    bot_override: str,
    direct_bot: Any,
    sensitive_local_required: bool,
    routing_cfg: Any,
    session_effort: str = "",
) -> tuple[Any, str, bool]:
    """Pick the turn model. Exact Codex/Grok selections do not silently change provider."""
    from . import turn_runner as _turn_runner

    tier = str(getattr(client_controls, "capability_tier", "") or "")
    exact = False
    if sensitive_local_required:
        turn_model, task_route = _turn_runner.resolve_turn_model(
            rt, prompt, sensitive=True, allow_fallback=False,
        )
        task_route = "privacy_local_only"
    elif tier:
        turn_model, task_route = _turn_runner.resolve_turn_model(
            rt, prompt, capability_tier=tier,
        )
    elif client_controls.model:
        if selection_is_exact(client_controls.model):
            exact = True
            turn_model = rt._build_active_model(explicit_model_id=client_controls.model, allow_fallback=False)
            task_route = "client"
        else:
            turn_model, task_route = _turn_runner.resolve_turn_model(
                rt, prompt, capability_tier=client_controls.model,
            )
    elif session_model_override:
        exact = selection_is_exact(session_model_override, capability_tier=tier)
        turn_model, _sess_route = _turn_runner.resolve_model_or_tier(
            rt, session_model_override, allow_fallback=not exact,
        )
        task_route = "session_override"
    elif bot_override:
        exact = selection_is_exact(bot_override)
        turn_model, _bot_route = _turn_runner.resolve_model_or_tier(rt, bot_override, allow_fallback=not exact)
        task_route = f"bot:{direct_bot.bot_id}" if _bot_route == "override" else f"bot:{direct_bot.bot_id}:{_bot_route}"
    else:
        pinned_primary = (
            str(getattr(routing_cfg, "primary", "") or "")
            if bool(getattr(routing_cfg, "primary_pinned", False))
            else ""
        )
        exact = selection_is_exact(pinned_primary, capability_tier=tier)
        turn_model, task_route = _turn_runner.resolve_turn_model(rt, prompt)
    # WebSocket admission also passes the saved chat model as a client control.
    # Only apply the effort to that exact, freshly constructed adapter.
    if (
        exact and session_effort and session_model_override
        and (task_route == "session_override" or (task_route == "client" and client_controls.model == session_model_override))
        and hasattr(turn_model, "reasoning_effort")
    ):
        turn_model.reasoning_effort = session_effort
    return turn_model, task_route, exact
