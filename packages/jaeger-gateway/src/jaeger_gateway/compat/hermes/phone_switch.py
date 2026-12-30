"""Phone WS ``config.set`` handler for session model and model-settings controls."""
from __future__ import annotations

import logging
import re
from typing import Any, Callable

from jaeger_models import clamp_reasoning_effort, normalize_reasoning_effort

from ...contracts import ContractValidationError
from .phone_catalog import parse_choice

_LOG = logging.getLogger(__name__)
_REASONING_KEYS = frozenset({"reasoning", "reasoning_effort", "thinking"})
_FAST_KEYS = frozenset({"fast", "service_tier"})
_APPROVAL_KEYS = frozenset({"approval", "approval_mode", "approvals.mode", "yolo"})
_DISPLAY_TOGGLES = {"show": "show", "hide": "hide"}
_BOOL_WORDS = {"1": True, "on": True, "true": True, "yes": True, "0": False, "off": False, "false": False, "no": False}
_FAST_WORDS = {
    "fast": "fast",
    "priority": "fast",
    "on": "fast",
    "true": "fast",
    "1": "fast",
    "normal": "normal",
    "off": "normal",
    "false": "normal",
    "0": "normal",
    "auto": "auto",
    "cold": "cold",
    "ultrafast": "ultrafast",
    "ultra": "ultrafast",
}
_APPROVAL_WORDS = {"manual": "manual", "ask": "manual", "smart": "smart", "auto": "smart", "off": "off", "yolo": "off"}
_REASONING_FLAG_RE = re.compile(r"(?:--reasoning(?:=|\s+))([A-Za-z0-9_-]+)")


def _current_effort(routing_provider: Callable[[], dict[str, Any]] | None, state: Any, sid: str = "") -> str:
    if state is not None and sid:
        per_sess = (state.get_section("session_reasoning") or {}).get(sid)
        if isinstance(per_sess, str) and per_sess.strip():
            return normalize_reasoning_effort(per_sess, default="medium") or "medium"
    if callable(routing_provider):
        try:
            snap = routing_provider() or {}
            routing = snap.get("routing") if isinstance(snap.get("routing"), dict) else snap
            if isinstance(routing, dict) and routing.get("reasoning_effort"):
                return normalize_reasoning_effort(routing.get("reasoning_effort"), default="medium") or "medium"
        except Exception:  # noqa: BLE001
            _LOG.debug("Could not read current reasoning_effort from routing_provider", exc_info=True)
    if state is not None:
        saved = (state.get_section("config_overrides") or {}).get("reasoning_effort")
        if isinstance(saved, str) and saved.strip():
            return normalize_reasoning_effort(saved, default="medium") or "medium"
    return "medium"


def _persist_reasoning(
    value: Any,
    *,
    scope: str,
    sid: str,
    state: Any,
    routing_provider: Callable[[], dict[str, Any]] | None,
    routing_updater: Callable[[dict[str, Any]], dict[str, Any]] | None,
) -> tuple[str, dict[str, Any]]:
    raw = str("" if value is None else value).strip().lower()
    if raw in _DISPLAY_TOGGLES:
        if state is not None:
            state.update_section("config_overrides", lambda s: {**s, "show_reasoning": raw == "show"})
        return raw, {"display": raw}

    current = _current_effort(routing_provider, state, sid)
    if raw in ("toggle", ""):
        if current == "none":
            saved_prev = ((state.get_section("config_overrides") or {}).get("last_active_reasoning_effort")
                          if state is not None else None)
            target = normalize_reasoning_effort(saved_prev, default="medium") or "medium"
            if target == "none":
                target = "medium"
        else:
            target = "none"
    elif raw in ("on", "true", "yes", "1", "reset"):
        saved_prev = ((state.get_section("config_overrides") or {}).get("last_active_reasoning_effort")
                      if state is not None else None)
        target = normalize_reasoning_effort(saved_prev, default="medium") or "medium"
        if target == "none" or raw == "reset":
            target = "medium"
    else:
        target = normalize_reasoning_effort(raw, default=None)
        if target is None:
            raise ContractValidationError(4003, f"Unsupported reasoning level: {raw!r}")

    if state is not None:
        def _upd_cfg(sec: dict[str, Any]) -> dict[str, Any]:
            nxt = {**sec, "reasoning": target, "reasoning_effort": target}
            if target != "none":
                nxt["last_active_reasoning_effort"] = target
            elif current != "none":
                nxt["last_active_reasoning_effort"] = current
            return nxt

        state.update_section("config_overrides", _upd_cfg)
        if sid:
            state.update_section("session_reasoning", lambda s: {**s, sid: target})

    if callable(routing_updater):
        try:
            routing_updater({"reasoning_effort": target})
        except Exception as exc:  # noqa: BLE001
            _LOG.warning("[phone-ws] routing_updater failed for reasoning_effort=%r: %s", target, exc, exc_info=True)

    return target, {"reasoning_effort": target, "thinking_enabled": target != "none"}


def _persist_fast(value: Any, *, sid: str, state: Any) -> tuple[str, dict[str, Any]]:
    raw = str("" if value is None else value).strip().lower()
    prev = ((state.get_section("config_overrides") or {}).get("service_tier") if state is not None else None) or "normal"
    if raw == "status":
        return str(prev), {"service_tier": str(prev), "fast": str(prev) in ("fast", "priority", "ultrafast")}
    if raw in ("", "toggle"):
        chosen = "normal" if str(prev) in ("fast", "priority", "ultrafast") else "fast"
    else:
        chosen = _FAST_WORDS.get(raw)
        if chosen is None:
            raise ContractValidationError(4003, f"Unsupported fast/service_tier value: {raw!r}")
    if state is not None:
        state.update_section("config_overrides", lambda s: {**s, "fast": chosen, "service_tier": chosen})
        if sid:
            state.update_section("session_service_tier", lambda s: {**s, sid: chosen})
    return chosen, {"service_tier": chosen, "fast": chosen in ("fast", "priority", "ultrafast")}


def _persist_approval(
    key: str,
    value: Any,
    *,
    sid: str,
    state: Any,
    execution_mode_getter: Callable[[], Any] | None,
    execution_mode_setter: Callable[..., Any] | None,
) -> tuple[str, dict[str, Any]]:
    raw = str("" if value is None else value).strip().lower()
    if key == "yolo":
        cur_yolo = False
        if callable(execution_mode_getter):
            try:
                raw_exec = execution_mode_getter()
                em = str(raw_exec.get("autonomy_mode") if isinstance(raw_exec, dict) else raw_exec or "").strip().lower()
                cur_yolo = em == "full_access"
            except Exception:  # noqa: BLE001
                _LOG.debug("Could not read current yolo state from execution_mode_getter", exc_info=True)
                cur_yolo = bool((state.get_section("config_overrides") or {}).get("yolo", False)) if state is not None else False
        elif state is not None:
            cur_yolo = bool((state.get_section("config_overrides") or {}).get("yolo", False))
        if raw in ("", "toggle"):
            enabled = not cur_yolo
        elif raw in _BOOL_WORDS:
            enabled = _BOOL_WORDS[raw]
        else:
            raise ContractValidationError(4003, f"Unsupported yolo value: {raw!r}")
        mode = "off" if enabled else "manual"
        reported = "1" if enabled else "0"
    else:
        mode = _APPROVAL_WORDS.get(raw)
        if mode is None:
            raise ContractValidationError(4003, f"Unsupported approval mode: {raw!r}")
        enabled = mode == "off"
        reported = mode

    exec_mode = "full_access" if mode == "off" else ("ask_on_write" if mode == "manual" else "workspace_sandbox")
    enforced_autonomy = exec_mode
    if callable(execution_mode_setter):
        try:
            res = execution_mode_setter(mode=exec_mode)
        except Exception as exc:  # noqa: BLE001
            _LOG.warning("execution_mode_setter failed for approval mode %s: %s", mode, exc, exc_info=True)
            raise ContractValidationError(4003, f"Could not apply approval mode: {exc}") from exc
        if isinstance(res, dict):
            if res.get("ok") is False:
                raise ContractValidationError(4003, str(res.get("error") or "Approval mode rejected by gateway."))
            if res.get("autonomy_mode"):
                enforced_autonomy = str(res["autonomy_mode"]).strip().lower()
                mode = "off" if enforced_autonomy == "full_access" else ("manual" if enforced_autonomy in ("ask_on_write", "supervised") else "smart")
                enabled = mode == "off"
                reported = ("1" if enabled else "0") if key == "yolo" else mode

    if state is not None:
        state.update_section(
            "config_overrides",
            lambda s: {**s, "approval_mode": mode, "approvals.mode": mode, "yolo": enabled},
        )
        # Keep session overrides consistent with the live enforced profile mode.
        state.set_section("session_approval_mode", {sid: mode} if sid else {})
        state_path = getattr(state, "_path", None)
        if state_path is not None:
            try:
                from pathlib import Path
                from ...routes_nexus_v1 import _save_approval_mode, autonomy_to_approval_mode

                _save_approval_mode(Path(state_path).parent, autonomy_to_approval_mode(enforced_autonomy))
            except Exception:  # noqa: BLE001
                _LOG.debug("Could not sync approval_mode.json from phone_switch", exc_info=True)
    return reported, {"approval_mode": mode, "yolo": enabled, "autonomy_mode": enforced_autonomy}


def switch_local(
    directory,
    caller,
    profile,
    params,
    data,
    *,
    state: Any = None,
    routing_provider: Callable[[], dict[str, Any]] | None = None,
    routing_updater: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    model_selector: Callable[[str], Any] | None = None,
    execution_mode_getter: Callable[[], Any] | None = None,
    execution_mode_setter: Callable[..., Any] | None = None,
):
    if not caller.is_owner or "phone:specialist" not in caller.scopes:
        raise ContractValidationError(4003, "owner with phone:specialist required")
    key = str(params.get("key") or "").strip()
    scope = str(params.get("scope") or "session").strip() or "session"
    sid = str(params.get("session_id") or "").strip()

    if key in _REASONING_KEYS:
        reported, extra = _persist_reasoning(
            params.get("value"),
            scope=scope,
            sid=sid,
            state=state,
            routing_provider=routing_provider,
            routing_updater=routing_updater,
        )
        return dict(key=key, value=reported, scope=scope, warning="", confirm_required=False, confirm_message="", **extra)

    if key in _FAST_KEYS:
        reported, extra = _persist_fast(params.get("value"), sid=sid, state=state)
        return dict(key=key, value=reported, scope=scope, warning="", confirm_required=False, confirm_message="", **extra)

    if key in _APPROVAL_KEYS:
        reported, extra = _persist_approval(
            key,
            params.get("value"),
            sid=sid,
            state=state,
            execution_mode_getter=execution_mode_getter,
            execution_mode_setter=execution_mode_setter,
        )
        return dict(key=key, value=reported, scope=scope, warning="", confirm_required=False, confirm_message="", **extra)

    if key == "show_reasoning":
        raw = str(params.get("value") if params.get("value") is not None else "").strip().lower()
        shown = _BOOL_WORDS.get(raw, raw == "show")
        if state is not None:
            state.update_section("config_overrides", lambda s: {**s, "show_reasoning": shown})
        return dict(key=key, value="1" if shown else "0", scope=scope, warning="", confirm_required=False, confirm_message="")

    if key != "model":
        raise ContractValidationError(4003, "key must be model")
    if scope not in ("session", "global", "profile"):
        raise ContractValidationError(4003, "session scope required")
    raw = params.get("value")
    if not isinstance(raw, str):
        raise ContractValidationError(4003, "value required")
    raw_stripped = raw.strip()
    if any(c in raw_stripped for c in ";|&`$()<>\n\r\\"):
        raise ContractValidationError(4003, "invalid value")

    wants_global = scope in ("global", "profile") or "--global" in raw_stripped.split()
    if not sid and not wants_global:
        raise ContractValidationError(4003, "session_id required")

    if raw_stripped.lower() in ("", "default", "reset", "server_default"):
        default_route = str(
            (data or {}).get("active")
            or (data or {}).get("selected")
            or (data or {}).get("active_model")
            or ""
        )
        if not default_route:
            models = (data or {}).get("models") or []
            first = next((m for m in models if isinstance(m, dict) and m.get("chat_capable") is True), None)
            default_route = str((first or {}).get("id") or "")
        route = default_route
    else:
        try:
            route = parse_choice(data, params)
        except ValueError as e:
            _LOG.warning(
                "[phone-ws] config.set model parse_choice failed value=%r provider=%r err=%s",
                raw_stripped,
                params.get("provider"),
                e,
            )
            raise ContractValidationError(4003, "Choose an available model and provider.") from e
    if not route:
        raise ContractValidationError(4003, "unknown model")

    # Apply any inline `--reasoning <level>` riding on the model pick.
    m_effort = _REASONING_FLAG_RE.search(raw_stripped)
    if m_effort:
        norm_inline = normalize_reasoning_effort(m_effort.group(1), default=None)
        if norm_inline is not None:
            _persist_reasoning(
                norm_inline,
                scope="global" if wants_global else scope,
                sid=sid,
                state=state,
                routing_provider=routing_provider,
                routing_updater=routing_updater,
            )

    if sid:
        row = directory.require_session(caller, sid, profile)
        handle = directory.authority._session_handle(row, caller=caller)
        updated = directory.authority.dispatch(
            "session.mutate",
            dict(
                session_id=sid,
                model=route,
                expected_revision=handle["revision"],
                expected_generation=handle["execution_generation"],
            ),
            lambda *a: None,
            caller=caller,
        )
        if updated.get("model") != route:
            raise ContractValidationError(4003, "persisted model mismatch")

    if wants_global and callable(model_selector):
        try:
            model_selector(route)
        except Exception as exc:  # noqa: BLE001
            _LOG.warning("[phone-ws] global model_selector failed for %r: %s", route, exc)
            if not sid:
                raise ContractValidationError(4003, f"Could not select global model: {exc}") from exc

    prov_slug, _, bare_model = route.partition(":")
    if not bare_model:
        prov_slug, bare_model = "", route
    eff = _current_effort(routing_provider, state, sid)
    wire_eff = clamp_reasoning_effort(eff, provider=prov_slug, model=bare_model) or ""
    return dict(
        key="model",
        value=route,
        model=bare_model,
        provider=prov_slug,
        reasoning_effort=eff,
        reasoning_effort_wire=wire_eff,
        scope="global" if wants_global else scope,
        warning="",
        confirm_required=False,
        confirm_message="",
    )
