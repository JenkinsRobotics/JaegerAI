"""Modular aiohttp route registrations for system health, modules, resources, E-Stop, monitor, soak, and onboarding."""
from __future__ import annotations
import asyncio
import logging
import os
import time
from typing import Any, Callable, Mapping
from aiohttp import web
from .build_provenance import collect_build_provenance, read_provenance_receipt
from .diagnostics_token import (
    diagnostics_token_path,
    has_diagnostics_read_scope,
    rotate_diagnostics_token,
)
from .machine_identity import _resolve_machine_name
from .module_manager import ModuleManager
from .modules import ModuleToggleRegistry
from .routes_module_status import register_module_status_route
from .routes_perception_controls import capture_enabled
from .runtime_modules.module_status_adapter import is_module_status_enabled

logger = logging.getLogger(__name__)

MODULE_MANAGER_KEY: web.AppKey[ModuleManager] = web.AppKey("module_manager", ModuleManager)

def _register_module_manager_routes(app: web.Application, manager: ModuleManager) -> None:
    app[MODULE_MANAGER_KEY] = manager

    async def get_system_domains(_request: web.Request) -> web.Response:
        return web.json_response(await asyncio.to_thread(manager.domains_snapshot))

    async def get_system_capabilities(_request: web.Request) -> web.Response:
        return web.json_response(await asyncio.to_thread(manager.capabilities.snapshot))

    async def put_system_capability(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Swapping capabilities requires owner access."}, status=403)
        cap = request.match_info["capability"].strip()
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        provider_id = str(body.get("provider_id") or body.get("provider") or "").strip()
        if not provider_id:
            return web.json_response({"ok": False, "error": "provider_id is required."}, status=400)
        try:
            result = await asyncio.to_thread(manager.capabilities.swap, cap, provider_id)
        except KeyError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=404)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=409)
        return web.json_response(result)

    app.router.add_get("/v1/system/domains", get_system_domains)
    app.router.add_get("/v1/system/capabilities", get_system_capabilities)
    app.router.add_put("/v1/system/capabilities/{capability:.+}", put_system_capability)
from .monitoring_insights import build_usage_insights
from .routes_helpers import (
    SCOPES_KEY,
    emit_global,
    governor_estop_active,
    is_owner_actor,
    optional_json_body,
    owner_local_only,
    strict_json_object,
)

def register_system_admin_routes(
    app: web.Application,
    *,
    store: Any,
    started_at: float,
    runtime_info: Callable[[], dict[str, Any]] | None = None,
    mode_getter: Callable[[], dict[str, Any]] | None = None,
    mode_setter: Callable[[str], dict[str, Any]] | None = None,
    modules_registry: ModuleToggleRegistry | None = None,
    governor: Any = None,
    global_bus: Any = None,
    droid_embodiment: Any = None,
    droid_os: Mapping[str, Any] | None = None,
    minecraft_embodiment: Any = None,
    jp01_embodiment: Any = None,
    live_vision_controller: Mapping[str, Callable[..., Any]] | None = None,
    watch_along_controller: Mapping[str, Callable[..., Any]] | None = None,
    people_controller: Mapping[str, Callable[..., Any]] | None = None,
    system_monitor_getter: Callable[[], dict[str, Any]] | None = None,
    system_pressure_reliever: Callable[[], dict[str, Any]] | None = None,
    model_warmer: Callable[..., dict[str, Any]] | None = None,
    health_auditor: Callable[[], dict[str, Any]] | None = None,
    self_healer: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    gateway_restarter: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    soak_reporter: Callable[[], dict[str, Any]] | None = None,
    soak_resetter: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    efficiency_getter: Callable[[], dict[str, Any]] | None = None,
    onboarding_provider: Callable[[], dict[str, Any]] | None = None,
    onboarding_completer: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    subsystem_supervisor: Any = None,
    model_ledger: Any = None,
    models_provider: Callable[[], dict[str, Any]] | None = None,
    status_port: Any = None,
) -> ModuleToggleRegistry:
    """Register `/health`, `/v1/system/*`, `/v1/diagnostics`, and `/v1/onboarding*` routes."""
    modules = modules_registry if modules_registry is not None else ModuleToggleRegistry(store.db_path.parent)

    async def health(request: web.Request) -> web.Response:
        from .web_login import WEB_LOGIN
        login = request.app.get(WEB_LOGIN)
        username = login.for_health(request) if login else ""
        if (
            login
            and login.serves_ui
            and not username
            and not login.is_machine(request)
            and not login.is_diagnostics_reader(request)
        ):
            return web.json_response({"ok": True, "service": "jaeger-gateway", "pid": os.getpid(),
                                      "sign_in_required": True}, headers={"Cache-Control": "no-store"})
        extra: dict[str, Any] = {}
        if runtime_info is not None:
            try:
                extra = await asyncio.wait_for(asyncio.to_thread(runtime_info), timeout=3.0)
            except asyncio.TimeoutError:
                extra = {"degraded_probe": True}
        subsystems_info = (
            subsystem_supervisor.snapshot()
            if subsystem_supervisor is not None and hasattr(subsystem_supervisor, "snapshot")
            else []
        )
        from .hermes_adapter import HERMES_ADAPTER_KEY
        from .routes_nexus_v1 import (
            APPROVAL_MODE_KEY,
            approval_mode_matches_autonomy,
            autonomy_to_approval_mode,
        )
        approval_mode_state = request.app.get(APPROVAL_MODE_KEY)
        approval_mode = (
            str(approval_mode_state.get("mode") or "ask")
            if isinstance(approval_mode_state, dict)
            else str(extra.get("approval_mode") or "ask")
        )
        live_autonomy = str(extra.get("autonomy_mode") or "").strip()
        if live_autonomy and not approval_mode_matches_autonomy(approval_mode, live_autonomy):
            approval_mode = autonomy_to_approval_mode(live_autonomy)
            if isinstance(approval_mode_state, dict):
                approval_mode_state["mode"] = approval_mode
        hermes_adapter = request.app.get(HERMES_ADAPTER_KEY)
        hermes_adapter_info = (
            hermes_adapter.to_dict()
            if hermes_adapter is not None and hasattr(hermes_adapter, "to_dict")
            else {"adapter": "hermes_compat", "enabled": False, "mounted": False}
        )
        enabled_subsystems = [
            s for s in subsystems_info if isinstance(s, dict) and s.get("enabled", True)
        ]
        all_green = (
            not bool(extra.get("degraded_probe"))
            and all(bool(s.get("healthy", True)) for s in enabled_subsystems)
        )
        return web.json_response({
            "ok": True,
            "status": "ok" if all_green else "degraded",
            "service": "jaeger-gateway",
            "studio_contract": 1,
            "architecture": "modular-standalone",
            "all_green": all_green,
            "uptime_s": round(time.time() - started_at, 1),
            "pid": os.getpid(),
            "machine_name": _resolve_machine_name(),
            "approval_mode": approval_mode,
            "hermes_adapter": hermes_adapter_info,
            "subsystems": subsystems_info,
            **extra,
            **({"account_name": username} if username else {}),
        }, headers={"Cache-Control": "no-store"})

    async def get_system_subsystems(_request: web.Request) -> web.Response:
        if subsystem_supervisor is None:
            return web.json_response({"ok": True, "subsystems": {}})
        return web.json_response({"ok": True, "subsystems": subsystem_supervisor.detailed_status()})

    async def diagnostics(_request: web.Request) -> web.Response:
        extra = runtime_info() if runtime_info is not None else {}
        return web.json_response({
            "ok": True,
            "pid": os.getpid(),
            "uptime_s": round(time.time() - started_at, 1),
            "sessions_count": len(store.list_sessions(limit=500)),
            "pending_approvals": len(store.list_pending_approvals()),
            **extra,
        })

    async def tool_usage(request: web.Request) -> web.Response:
        if not owner_local_only(request) or request.headers.get("Sec-Fetch-Site") != "same-origin":
            return web.json_response({"error": "Local owner access required."}, status=403)
        profile = request.query.get("profile", "default").strip()
        try:
            days = int(request.query.get("days", "30"))
        except ValueError:
            days = 0
        if not profile or len(profile) > 128 or not 1 <= days <= 365:
            return web.json_response({"error": "Choose a profile and a period of 1–365 days."}, status=400)
        tools = await asyncio.to_thread(store.tool_usage, profile=profile, since=time.time() - days * 86400)
        return web.json_response(
            {"profile": profile, "days": days, "tools": tools}, headers={"Cache-Control": "no-store"},
        )

    async def monitoring_insights(request: web.Request) -> web.Response:
        if not is_owner_actor(request) or "*" not in request.get(SCOPES_KEY, ()):
            return web.json_response({"ok": False, "error": "Owner access required."}, status=403)
        agent_id = (request.query.get("agent_id") or "all").strip()
        try:
            days = int(request.query.get("days", "30"))
        except ValueError:
            days = 0
        if not agent_id or len(agent_id) > 128 or not (1 <= days <= 365):
            return web.json_response(
                {"ok": False, "error": "Choose an agent_id (<=128 chars) and days between 1 and 365."},
                status=400,
            )
        report = await asyncio.to_thread(
            build_usage_insights,
            store,
            model_ledger=model_ledger,
            period_days=days,
            agent_id=agent_id,
        )
        return web.json_response({"ok": True, **report}, headers={"Cache-Control": "no-store"})

    async def get_system_mode(_request: web.Request) -> web.Response:
        if mode_getter is None:
            return web.json_response({"ok": True, "mode": "agent"})
        return web.json_response(mode_getter())

    async def set_system_mode(request: web.Request) -> web.Response:
        if mode_setter is None:
            return web.json_response({"ok": False, "error": "execution mode unavailable"}, status=501)
        body = await request.json()
        try:
            return web.json_response(mode_setter(str(body.get("mode") or "").strip()))
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    def _module_runtime_overlay() -> dict[str, dict[str, Any]]:
        overlay: dict[str, dict[str, Any]] = {}
        estop_active = governor_estop_active(governor)
        if droid_embodiment is not None:
            try:
                st = droid_embodiment.observe() if hasattr(droid_embodiment, "observe") else droid_embodiment.status()
                overlay["camera_gimbal"] = {
                    "available": True,
                    "running": bool(st.get("awake")),
                    "reason": "estop_active" if estop_active else ("parked" if st.get("sleeping") else ""),
                }
            except Exception:  # noqa: BLE001
                logger.debug("Handled exception", exc_info=True)
                overlay["camera_gimbal"] = {"available": False, "running": False, "reason": "probe_error"}
        else:
            overlay["camera_gimbal"] = {"available": False, "running": False, "reason": "not_attached"}

        if live_vision_controller is not None and callable(live_vision_controller.get("status")):
            try:
                lv = live_vision_controller["status"]()
                lv_st = lv.get("status") if isinstance(lv, dict) and isinstance(lv.get("status"), dict) else (lv if isinstance(lv, dict) else {})
                overlay["live_vision"] = {"available": True, "running": bool(lv_st.get("running"))}
            except Exception:  # noqa: BLE001
                logger.debug("Handled exception", exc_info=True)
                overlay["live_vision"] = {"available": False, "running": False}
        else:
            overlay["live_vision"] = {"available": False, "running": False, "reason": "not_attached"}

        overlay["people_recognition"] = {
            "available": people_controller is not None,
            "running": bool(people_controller is not None and modules.is_enabled("people_recognition")),
        }
        overlay["watch_with_me"] = {"available": watch_along_controller is not None}
        overlay["minecraft"] = {
            "available": minecraft_embodiment is not None,
            "running": bool(minecraft_embodiment is not None and not getattr(minecraft_embodiment, "paused", True)),
        }
        return overlay

    async def _apply_module_side_effects(changed: dict[str, bool], request: web.Request | None = None) -> dict[str, Any]:
        effects: dict[str, Any] = {}
        estop_active = governor_estop_active(governor)
        cam_ok = capture_enabled(request, "camera") if request is not None else True
        if "live_vision" in changed and live_vision_controller is not None:
            if not changed["live_vision"] and callable(live_vision_controller.get("stop")):
                try:
                    effects["live_vision"] = await asyncio.to_thread(live_vision_controller["stop"])
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Handled exception", exc_info=True)
                    effects["live_vision"] = {"ok": False, "error": str(exc)}
            elif changed["live_vision"] and callable(live_vision_controller.get("start")):
                if estop_active:
                    effects["live_vision"] = {"ok": False, "error": "estop_active"}
                elif not cam_ok:
                    effects["live_vision"] = {"ok": False, "error": "camera_disabled"}
                else:
                    try:
                        effects["live_vision"] = await asyncio.to_thread(live_vision_controller["start"])
                    except Exception as exc:  # noqa: BLE001
                        logger.debug("Handled exception", exc_info=True)
                        effects["live_vision"] = {"ok": False, "error": str(exc)}
        if "camera_gimbal" in changed and droid_embodiment is not None:
            if not changed["camera_gimbal"]:
                try:
                    effects["camera_gimbal"] = await asyncio.to_thread(droid_embodiment.sleep, reason="module_disabled")
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Handled exception", exc_info=True)
                    effects["camera_gimbal"] = {"ok": False, "error": str(exc)}
            elif estop_active:
                effects["camera_gimbal"] = {"ok": False, "error": "estop_active"}
            else:
                try:
                    effects["camera_gimbal"] = await asyncio.to_thread(droid_embodiment.wake, reason="module_enabled")
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Handled exception", exc_info=True)
                    effects["camera_gimbal"] = {"ok": False, "error": str(exc)}
        return effects

    async def get_system_modules(_request: web.Request) -> web.Response:
        return web.json_response(modules.snapshot(_module_runtime_overlay()))

    async def post_system_modules(request: web.Request) -> web.Response:
        body = await request.json() if request.can_read_body else {}
        if not isinstance(body, dict):
            return web.json_response({"ok": False, "error": "JSON object required"}, status=400)
        try:
            if body.get("cycle_preset"):
                snap, changed = modules.cycle_preset()
            elif body.get("preset"):
                snap, changed = modules.apply_preset(str(body["preset"]))
            elif body.get("module"):
                en = body.get("enabled")
                snap, changed = modules.set_module(str(body["module"]), None if en is None else bool(en))
            elif isinstance(body.get("modules"), dict):
                snap, changed = modules.update_many(body["modules"])
            else:
                return web.json_response({"ok": False, "error": "Provide 'preset', 'cycle_preset', 'module', or 'modules'"}, status=400)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        side_effects = await _apply_module_side_effects(changed, request)
        snap = modules.snapshot(_module_runtime_overlay())
        emit_global(global_bus, "module.state_changed", {"preset": snap["preset"], "changed": changed, "modules": snap["modules"]})
        return web.json_response({**snap, "changed": changed, "side_effects": side_effects})

    async def post_system_module_one(request: web.Request) -> web.Response:
        module_id = request.match_info["module_id"]
        body = await request.json() if request.can_read_body else {}
        enabled = body.get("enabled") if isinstance(body, dict) and "enabled" in body else None
        try:
            _, changed = modules.set_module(module_id, None if enabled is None else bool(enabled))
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        side_effects = await _apply_module_side_effects(changed, request)
        snap = modules.snapshot(_module_runtime_overlay())
        emit_global(global_bus, "module.state_changed", {"preset": snap["preset"], "changed": changed, "modules": snap["modules"]})
        return web.json_response({**snap, "changed": changed, "side_effects": side_effects})

    async def get_system_monitor(_request: web.Request) -> web.Response:
        if system_monitor_getter is None:
            return web.json_response({"ok": False, "error": "system monitor unavailable"}, status=501)
        return web.json_response(await asyncio.to_thread(system_monitor_getter))

    async def post_system_monitor_relieve(_request: web.Request) -> web.Response:
        if system_pressure_reliever is None:
            return web.json_response({"ok": False, "error": "pressure relief unavailable"}, status=501)
        return web.json_response(await asyncio.to_thread(system_pressure_reliever))

    async def post_system_warm(request: web.Request) -> web.Response:
        if model_warmer is None:
            return web.json_response({"ok": False, "warmed": False, "reason": "warmer_unavailable"}, status=501)
        body = await optional_json_body(request)
        keep_alive = str(body.get("keep_alive") or "15m")
        if body.get("wait"):
            return web.json_response(await asyncio.to_thread(model_warmer, keep_alive=keep_alive))
        asyncio.get_running_loop().run_in_executor(None, lambda: model_warmer(keep_alive=keep_alive))
        return web.json_response({"ok": True, "warming": True, "keep_alive": keep_alive}, status=202)

    async def system_resources(_request: web.Request) -> web.Response:
        if governor is None:
            return web.json_response({"ok": True, "resources": {}})
        return web.json_response({"ok": True, "resources": governor.snapshot()})

    async def set_idle_life(request: web.Request) -> web.Response:
        if governor is None:
            return web.json_response({"ok": False, "error": "governor unavailable"}, status=501)
        body = await request.json()
        governor.set_idle_life_enabled(bool(body.get("enabled", True)))
        return web.json_response({"ok": True, "resources": governor.snapshot()})

    estop_meta: dict[str, str] = {"reason": ""}

    def _estop_payload() -> dict[str, Any]:
        snap = governor.snapshot() if governor is not None else {}
        active = governor_estop_active(governor)
        ctx = dict(droid_os or {})
        safety_sup = ctx.get("safety_supervisor")
        reason = estop_meta["reason"] if active else ""
        safety_status: dict[str, Any] | None = None
        if safety_sup is not None:
            safety_status = safety_sup.status()
            if active and not reason:
                reason = str(safety_status.get("estop_reason") or safety_status.get("reason") or "")
        payload: dict[str, Any] = {
            "ok": True,
            "active": active,
            "dispatch_paused": active,
            "reason": reason,
            "resources": snap,
        }
        if safety_status is not None:
            payload["safety"] = safety_status
        return payload

    async def get_estop(_request: web.Request) -> web.Response:
        return web.json_response(_estop_payload())

    async def set_estop(request: web.Request) -> web.Response:
        if governor is None:
            return web.json_response({"ok": False, "error": "governor unavailable"}, status=501)
        body = await request.json()
        reason = str(body.get("reason") or "operator_api")
        ctx = dict(droid_os or {})
        safety_sup = ctx.get("safety_supervisor")
        headless_voice = ctx.get("headless_voice")
        expr_sync = ctx.get("expression_sync")
        if bool(body.get("active", True)):
            governor.trigger_estop(reason)
            estop_meta["reason"] = reason
            if safety_sup is not None:
                safety_sup.engage_estop(reason, source="operator")
            if minecraft_embodiment is not None:
                minecraft_embodiment.estop(reason)
            if jp01_embodiment is not None:
                jp01_embodiment.estop(reason)
            if droid_embodiment is not None:
                droid_embodiment.estop(reason)
            if live_vision_controller is not None and callable(live_vision_controller.get("stop")):
                try:
                    live_vision_controller["stop"](reason=f"estop:{reason}")
                except Exception:  # noqa: BLE001
                    logger.debug("Suppressed exception", exc_info=True)
            if headless_voice is not None:
                try:
                    headless_voice.stop(reason=f"estop:{reason}")
                except Exception:  # noqa: BLE001
                    logger.debug("Suppressed exception", exc_info=True)
            if expr_sync is not None:
                try:
                    expr_sync.on_estop(reason=reason)
                except Exception:  # noqa: BLE001
                    logger.debug("Suppressed exception", exc_info=True)
        else:
            scopes = request.get(SCOPES_KEY, frozenset())
            if not is_owner_actor(request) or ("*" not in scopes and "estop:release" not in scopes):
                return web.json_response(
                    {"ok": False, "error": "E-Stop release requires authenticated owner privileges."}, status=403,
                )
            governor.release_estop()
            estop_meta["reason"] = ""
            if safety_sup is not None:
                safety_sup.release_estop(source="operator")
            if minecraft_embodiment is not None:
                minecraft_embodiment.release_estop()
            if jp01_embodiment is not None and getattr(jp01_embodiment.latch, "engaged", False):
                jp01_embodiment.latch.release(source="operator")
            if droid_embodiment is not None:
                droid_embodiment.release_estop()
        payload = _estop_payload()
        emit_global(
            global_bus,
            "system.estop_changed",
            {
                "active": payload["active"],
                "dispatch_paused": payload["dispatch_paused"],
                "reason": payload["reason"],
            },
        )
        return web.json_response(payload)

    async def system_health_audit(request: web.Request) -> web.Response:
        if not (is_owner_actor(request) or has_diagnostics_read_scope(request)):
            return web.json_response({"ok": False, "error": "Health audit requires owner access."}, status=403)
        if health_auditor is None:
            return web.json_response({"ok": True, "healthy": True, "storage": {"gateway_db": store.health_check()}, "issues": []})
        return web.json_response(await asyncio.to_thread(health_auditor))

    async def system_self_heal(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Self-heal requires owner access."}, status=403)
        if self_healer is None:
            return web.json_response({"ok": False, "error": "self-heal unavailable"}, status=501)
        body = await optional_json_body(request)
        try:
            return web.json_response(await asyncio.to_thread(self_healer, body))
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            return web.json_response({"ok": False, "error": str(exc)}, status=409)

    async def system_restart(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Gateway restart requires owner access."}, status=403)
        if gateway_restarter is None:
            return web.json_response({"ok": False, "error": "gateway restart unavailable"}, status=501)
        body = await optional_json_body(request)
        try:
            res = await asyncio.to_thread(gateway_restarter, body)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            return web.json_response({"ok": False, "error": str(exc)}, status=409)
        return web.json_response(res, status=200 if res.get("ok") else 400)

    async def system_soak(_request: web.Request) -> web.Response:
        if soak_reporter is None:
            return web.json_response({"ok": False, "error": "soak monitor unavailable"}, status=501)
        return web.json_response(await asyncio.to_thread(soak_reporter))

    async def system_soak_reset(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Soak window reset requires owner access."}, status=403)
        if soak_resetter is None:
            return web.json_response({"ok": False, "error": "soak monitor unavailable"}, status=501)
        return web.json_response(await asyncio.to_thread(soak_resetter, await optional_json_body(request)))

    async def system_efficiency(_request: web.Request) -> web.Response:
        if efficiency_getter is None:
            return web.json_response({"ok": False, "error": "efficiency report unavailable"}, status=501)
        return web.json_response(await asyncio.to_thread(efficiency_getter))

    async def get_onboarding_status(_request: web.Request) -> web.Response:
        if onboarding_provider is None:
            return web.json_response({"ok": True, "completed": False, "plan_verified": False})
        return web.json_response({"ok": True, **(await asyncio.to_thread(onboarding_provider))})

    async def post_onboarding_complete(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Onboarding requires owner access."}, status=403)
        if onboarding_completer is None:
            return web.json_response({"ok": False, "error": "onboarding unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        return web.json_response({"ok": True, **(await asyncio.to_thread(onboarding_completer, body))})

    app.router.add_get("/health", health)
    app.router.add_get("/v1/health", health)
    app.router.add_get("/v1/diagnostics", diagnostics)
    app.router.add_get("/v1/tools/usage", tool_usage)
    app.router.add_get("/v1/monitoring/insights", monitoring_insights)
    app.router.add_get("/v1/system/subsystems", get_system_subsystems)
    app.router.add_get("/v1/system/mode", get_system_mode)
    app.router.add_post("/v1/system/mode", set_system_mode)
    app.router.add_post("/v1/system/warm", post_system_warm)
    app.router.add_get("/v1/system/modules", get_system_modules)
    app.router.add_post("/v1/system/modules", post_system_modules)
    app.router.add_post("/v1/system/modules/{module_id}", post_system_module_one)
    app.router.add_get("/v1/system/monitor", get_system_monitor)
    app.router.add_post("/v1/system/monitor/relieve", post_system_monitor_relieve)
    app.router.add_get("/v1/system/resources", system_resources)
    app.router.add_post("/v1/system/idle-life", set_idle_life)
    app.router.add_get("/v1/system/estop", get_estop)
    app.router.add_post("/v1/system/estop", set_estop)
    app.router.add_get("/v1/system/health-audit", system_health_audit)
    app.router.add_post("/v1/system/self-heal", system_self_heal)
    app.router.add_post("/v1/system/restart", system_restart)
    app.router.add_get("/v1/system/soak", system_soak)
    app.router.add_post("/v1/system/soak/reset", system_soak_reset)
    app.router.add_get("/v1/system/efficiency", system_efficiency)
    app.router.add_get("/v1/onboarding/status", get_onboarding_status)
    app.router.add_post("/v1/onboarding/complete", post_onboarding_complete)
    def _build_diagnostics_summary(approval_mode: str) -> dict[str, Any]:
        extra: dict[str, Any] = {}
        if runtime_info is not None:
            try:
                extra = runtime_info()
            except (OSError, RuntimeError, ValueError, TypeError):
                extra = {"degraded_probe": True}

        subsystems_info = (
            subsystem_supervisor.snapshot()
            if subsystem_supervisor is not None and hasattr(subsystem_supervisor, "snapshot")
            else []
        )
        enabled_subsystems = [
            s for s in subsystems_info if isinstance(s, dict) and s.get("enabled", True)
        ]
        unhealthy_subsystems = [
            str(s.get("name") or "unknown")
            for s in enabled_subsystems
            if not bool(s.get("healthy", True))
        ]
        all_green = not bool(extra.get("degraded_probe")) and not unhealthy_subsystems

        state_root = store.db_path.parent
        live_prov = collect_build_provenance(state_dir=state_root)
        saved_receipt = read_provenance_receipt(state_root)
        receipt_matches = bool(
            saved_receipt
            and saved_receipt.get("receipt_sha256") == live_prov.get("receipt_sha256")
            and saved_receipt.get("git_commit") == live_prov.get("git_commit")
        )

        # Sanitized provider summary: counts + live quota % only (never keys, tokens, or emails).
        provider_summary: list[dict[str, Any]] = []
        if models_provider is not None:
            try:
                cat = models_provider() or {}
                grouped: dict[str, dict[str, Any]] = {}
                for row in list(cat.get("models") or ()):
                    if not isinstance(row, dict):
                        continue
                    pkey = str(row.get("provider") or "unknown")
                    bucket = grouped.setdefault(
                        pkey,
                        {
                            "provider": pkey,
                            "label": str(row.get("provider_label") or pkey),
                            "model_count": 0,
                            "available_count": 0,
                            "remaining_percent": None,
                            "resets_at": None,
                        },
                    )
                    bucket["model_count"] += 1
                    if row.get("available", True) is True:
                        bucket["available_count"] += 1
                    usage = row.get("provider_usage")
                    if isinstance(usage, Mapping) and bucket["remaining_percent"] is None:
                        rem = usage.get("remaining_percent")
                        if isinstance(rem, (int, float)):
                            bucket["remaining_percent"] = round(float(rem), 1)
                        if usage.get("resets_at"):
                            bucket["resets_at"] = str(usage["resets_at"])
                provider_summary = list(grouped.values())
            except (OSError, RuntimeError, ValueError, TypeError):
                provider_summary = []

        # Sanitized job & storage counters (counts & byte sizes only — zero prompts or transcripts).
        jobs_summary: dict[str, int] = {
            "pending": 0,
            "running": 0,
            "failed_24h": 0,
            "done_24h": 0,
            "cancelled": 0,
        }
        try:
            cutoff = time.time() - 86400.0
            with store._connect() as con:
                for status_val, cnt in con.execute(
                    "SELECT status, COUNT(*) FROM scheduled_jobs GROUP BY status"
                ).fetchall():
                    st = str(status_val or "").lower()
                    if st in ("pending", "queued", "scheduled"):
                        jobs_summary["pending"] += int(cnt)
                    elif st == "running":
                        jobs_summary["running"] += int(cnt)
                    elif st == "cancelled":
                        jobs_summary["cancelled"] += int(cnt)
                row_24h = con.execute(
                    "SELECT "
                    "SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END), "
                    "SUM(CASE WHEN status='done' THEN 1 ELSE 0 END) "
                    "FROM scheduled_jobs WHERE completed_at >= ?",
                    (cutoff,),
                ).fetchone()
                if row_24h:
                    jobs_summary["failed_24h"] = int(row_24h[0] or 0)
                    jobs_summary["done_24h"] = int(row_24h[1] or 0)
        except Exception:  # noqa: BLE001
            logger.debug("Could not summarize scheduled_jobs for diagnostics summary", exc_info=True)

        db_health = store.health_check() if hasattr(store, "health_check") else {"ok": True}
        db_bytes = store.db_path.stat().st_size if store.db_path.is_file() else 0
        wal_path = store.db_path.with_name(store.db_path.name + "-wal")
        wal_bytes = wal_path.stat().st_size if wal_path.is_file() else 0

        gov_snap = governor.snapshot() if governor is not None and hasattr(governor, "snapshot") else {}
        lease = gov_snap.get("active_lease") if isinstance(gov_snap.get("active_lease"), dict) else None
        resources_summary = {
            "estop_active": governor_estop_active(governor),
            "active_owner_runs": int(gov_snap.get("active_owner_runs") or 0),
            "idle_life_enabled": bool(gov_snap.get("idle_life_enabled", False)),
            "heavy_model_busy": lease is not None,
            "heavy_model_id": str(lease.get("model_id") or "") if lease else "",
        }
        if system_monitor_getter is not None:
            try:
                mon = system_monitor_getter() or {}
                mem = mon.get("memory") if isinstance(mon.get("memory"), Mapping) else {}
                if mem:
                    resources_summary["memory_free_gb"] = mem.get("free_gb")
                    resources_summary["memory_total_gb"] = mem.get("total_gb")
                    resources_summary["memory_pressure"] = mem.get("pressure")
            except Exception:  # noqa: BLE001
                logger.debug("Could not read system monitor memory for diagnostics summary", exc_info=True)

        return {
            "ok": True,
            "scope": "diagnostics:read",
            "service": "jaeger-gateway",
            "status": "ok" if all_green else "degraded",
            "all_green": all_green,
            "pid": os.getpid(),
            "uptime_s": round(time.time() - started_at, 1),
            "version": str(extra.get("version") or ""),
            "git_commit": str(extra.get("git_commit") or live_prov.get("git_commit") or ""),
            "receipt_matches_live": receipt_matches,
            "deployed_receipt_sha256": str((saved_receipt or {}).get("receipt_sha256") or ""),
            "active_model": str(extra.get("model") or ""),
            "approval_mode": approval_mode,
            "sandbox": str(extra.get("sandbox") or ""),
            "estop_active": governor_estop_active(governor),
            "estop_reason": estop_meta["reason"] if governor_estop_active(governor) else "",
            "providers": provider_summary,
            "jobs": jobs_summary,
            "storage": {
                "gateway_db_ok": bool(db_health.get("ok", True)) if isinstance(db_health, Mapping) else True,
                "db_bytes": int(db_bytes),
                "wal_bytes": int(wal_bytes),
            },
            "tools": {
                "total": int(extra.get("tools_count") or 0),
                "visible": int(extra.get("tools_visible_count") or 0),
            },
            "subsystems": {
                "total": len(enabled_subsystems),
                "healthy": len(enabled_subsystems) - len(unhealthy_subsystems),
                "unhealthy": unhealthy_subsystems,
            },
            "resources": resources_summary,
        }

    async def diagnostics_summary(request: web.Request) -> web.Response:
        from .routes_nexus_v1 import (
            APPROVAL_MODE_KEY,
            approval_mode_matches_autonomy,
            autonomy_to_approval_mode,
        )

        approval_mode_state = request.app.get(APPROVAL_MODE_KEY)
        approval_mode = (
            str(approval_mode_state.get("mode") or "ask")
            if isinstance(approval_mode_state, dict)
            else "ask"
        )
        if runtime_info is not None:
            try:
                info = await asyncio.to_thread(runtime_info)
                live_autonomy = str(info.get("autonomy_mode") or "").strip() if isinstance(info, Mapping) else ""
                if live_autonomy and not approval_mode_matches_autonomy(approval_mode, live_autonomy):
                    approval_mode = autonomy_to_approval_mode(live_autonomy)
                    if isinstance(approval_mode_state, dict):
                        approval_mode_state["mode"] = approval_mode
            except Exception:  # noqa: BLE001
                logger.debug("Could not inspect live autonomy mode for diagnostics summary", exc_info=True)
        payload = await asyncio.to_thread(_build_diagnostics_summary, approval_mode)
        return web.json_response(payload, headers={"Cache-Control": "no-store"})
    async def rotate_diag_token(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Rotating diagnostics token requires owner access."}, status=403)
        state_root = store.db_path.parent
        token = await asyncio.to_thread(rotate_diagnostics_token, state_root)
        return web.json_response(
            {
                "ok": True,
                "rotated": True,
                "scope": "diagnostics:read",
                "token_path": str(diagnostics_token_path(state_root)),
                "token": token,
            },
            headers={"Cache-Control": "no-store"},
        )
    async def get_system_provenance(request: web.Request) -> web.Response:
        if not (is_owner_actor(request) or has_diagnostics_read_scope(request)):
            return web.json_response({"ok": False, "error": "Build provenance requires owner access."}, status=403)
        state_root = store.db_path.parent
        live_prov = await asyncio.to_thread(collect_build_provenance, state_dir=state_root)
        saved_receipt = await asyncio.to_thread(read_provenance_receipt, state_root)
        matches = bool(
            saved_receipt
            and saved_receipt.get("receipt_sha256") == live_prov.get("receipt_sha256")
            and saved_receipt.get("git_commit") == live_prov.get("git_commit")
        )
        return web.json_response(
            {
                "ok": True,
                "live_provenance": live_prov,
                "deployed_receipt": saved_receipt,
                "receipt_matches_live": matches,
            },
            headers={"Cache-Control": "no-store"},
        )
    app.router.add_get("/v1/diagnostics/summary", diagnostics_summary)
    app.router.add_post("/v1/system/diagnostics-token/rotate", rotate_diag_token)
    app.router.add_get("/v1/system/provenance", get_system_provenance)
    register_module_status_route(app, status_port=status_port)
    _register_module_manager_routes(app, ModuleManager(store.db_path.parent, toggles=modules, status_port=status_port if is_module_status_enabled() else None))
    return modules

__all__ = ["MODULE_MANAGER_KEY", "register_system_admin_routes"]
