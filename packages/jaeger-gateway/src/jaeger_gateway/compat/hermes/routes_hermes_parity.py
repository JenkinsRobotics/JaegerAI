"""Hermes-parity API domains for Jaeger Gateway:
- /v1/git/*          (repo status, branches, worktrees, diffs, log, stage, commit, switch)
- /v1/local-models/* (oMLX-only live residency, hardware RAM info, catalog, safe eject)
- /v1/providers/*    (unified cloud + oMLX provider status & budget)
- /v1/profiles/*     (agent profile CRUD + import/export backed by bot_roster.json)
- /v1/webhooks/*     (persistent SQLite inbound webhook triggers)
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import platform
import secrets
import shutil
import sqlite3
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from aiohttp import web

from ...routes_helpers import has_owner_access
from ...settings_providers import get_disconnected_providers, list_provider_endpoints

logger = logging.getLogger(__name__)
PROVIDERS_INFO_GETTER_KEY: web.AppKey[Any] = web.AppKey("hermes_parity_providers_getter", object)
STABILITY_RUNTIME_KEY: web.AppKey[Any] = web.AppKey("hermes_parity_stability_runtime", object)


def _safe_repo_dir(raw: str | None, default_repo: Path) -> Path:
    if not raw or not raw.strip():
        return default_repo
    cand = Path(raw.strip()).expanduser().resolve()
    if not (cand / ".git").exists():
        raise ValueError(f"Not a git repository: {cand}")
    return cand


def _run_git(repo: Path, args: list[str], timeout_s: float = 15.0) -> tuple[int, str, str]:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        timeout=timeout_s,
    )
    return proc.returncode, proc.stdout, proc.stderr


class WebhookStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS webhooks (
                    webhook_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    target_bot TEXT NOT NULL DEFAULT '',
                    secret TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    trigger_count INTEGER NOT NULL DEFAULT 0,
                    last_triggered_at REAL,
                    created_at REAL NOT NULL
                )
                """
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def list_all(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT webhook_id, name, target_bot, enabled, trigger_count, last_triggered_at, created_at FROM webhooks ORDER BY created_at DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def create(self, name: str, target_bot: str = "") -> dict[str, Any]:
        wid = f"wh_{uuid.uuid4().hex[:12]}"
        sec = secrets.token_hex(20)
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO webhooks (webhook_id, name, target_bot, secret, enabled, created_at) VALUES (?, ?, ?, ?, 1, ?)",
                (wid, name, target_bot, sec, now),
            )
        return {"webhook_id": wid, "name": name, "target_bot": target_bot, "secret": sec, "enabled": True, "created_at": now}

    def delete(self, webhook_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM webhooks WHERE webhook_id = ?", (webhook_id,))
            return cur.rowcount > 0

    def verify_and_bump(self, webhook_id: str, provided_secret: str) -> dict[str, Any] | None:
        now = time.time()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT webhook_id, name, target_bot, secret, enabled, trigger_count FROM webhooks WHERE webhook_id = ?",
                (webhook_id,),
            ).fetchone()
            if row is None or not row["enabled"]:
                return None
            if not secrets.compare_digest(str(row["secret"]), provided_secret):
                raise PermissionError("Invalid webhook secret")
            conn.execute(
                "UPDATE webhooks SET trigger_count = trigger_count + 1, last_triggered_at = ? WHERE webhook_id = ?",
                (now, webhook_id),
            )
            return {
                "webhook_id": row["webhook_id"],
                "name": row["name"],
                "target_bot": row["target_bot"],
                "trigger_count": int(row["trigger_count"]) + 1,
                "triggered_at": now,
            }


def _load_roster(roster_path: Path) -> dict[str, Any]:
    if roster_path.is_file():
        try:
            data = json.loads(roster_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("bots"), list):
                return data
        except (OSError, json.JSONDecodeError):
            return {"version": 1, "bots": []}
    return {"version": 1, "bots": []}


def _save_roster(roster_path: Path, data: dict[str, Any]) -> None:
    roster_path.parent.mkdir(parents=True, exist_ok=True)
    roster_path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _read_json_file(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def _register_git_parity_routes(app: web.Application, repo_default: Path) -> None:
    async def git_status_get(request: web.Request) -> web.Response:
        raw_repo = request.query.get("repo")
        try:
            repo = _safe_repo_dir(raw_repo, repo_default)
        except ValueError as exc:
            if "not a git repository" in str(exc).lower():
                return web.json_response({"ok": True, "is_git_repo": False, "repo": str(raw_repo or repo_default), "branch": "", "dirty_count": 0, "files": []})
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        rc, out, err = await asyncio.to_thread(_run_git, repo, ["status", "--porcelain=v1", "-b"])
        if rc != 0:
            if "not a git repository" in err.lower():
                return web.json_response({"ok": True, "is_git_repo": False, "repo": str(repo), "branch": "", "dirty_count": 0, "files": []})
            return web.json_response({"ok": False, "error": err.strip()}, status=400)
        lines = out.splitlines()
        branch = lines[0][3:].strip() if lines and lines[0].startswith("## ") else ""
        files = [{"status": l[:2].strip(), "path": l[3:].strip()} for l in lines[1:] if len(l) >= 4]
        return web.json_response({"ok": True, "repo": str(repo), "branch": branch, "dirty_count": len(files), "files": files})

    async def git_branches_get(request: web.Request) -> web.Response:
        raw_repo = request.query.get("repo")
        try:
            repo = _safe_repo_dir(raw_repo, repo_default)
        except ValueError as exc:
            if "not a git repository" in str(exc).lower():
                return web.json_response({"ok": True, "is_git_repo": False, "repo": str(raw_repo or repo_default), "branches": []})
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        rc, out, err = await asyncio.to_thread(
            _run_git, repo, ["branch", "--format=%(HEAD)|%(refname:short)|%(objectname:short)|%(subject)"]
        )
        if rc != 0:
            if "not a git repository" in err.lower():
                return web.json_response({"ok": True, "is_git_repo": False, "repo": str(repo), "branches": []})
            return web.json_response({"ok": False, "error": err.strip()}, status=400)
        branches = []
        for line in out.splitlines():
            parts = line.split("|", 3)
            if len(parts) == 4:
                branches.append({"current": parts[0].strip() == "*", "name": parts[1], "sha": parts[2], "subject": parts[3]})
        return web.json_response({"ok": True, "repo": str(repo), "branches": branches})

    async def git_worktrees_get(request: web.Request) -> web.Response:
        raw_repo = request.query.get("repo")
        try:
            repo = _safe_repo_dir(raw_repo, repo_default)
        except ValueError as exc:
            if "not a git repository" in str(exc).lower():
                return web.json_response({"ok": True, "is_git_repo": False, "repo": str(raw_repo or repo_default), "worktrees": []})
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        rc, out, err = await asyncio.to_thread(_run_git, repo, ["worktree", "list", "--porcelain"])
        if rc != 0:
            return web.json_response({"ok": False, "error": err.strip()}, status=400)
        wts: list[dict[str, str]] = []
        cur: dict[str, str] = {}
        for line in out.splitlines():
            if not line.strip():
                if cur:
                    wts.append(cur)
                    cur = {}
            elif " " in line:
                k, v = line.split(" ", 1)
                cur[k] = v
        if cur:
            wts.append(cur)
        return web.json_response({"ok": True, "repo": str(repo), "worktrees": wts})

    async def git_diff_get(request: web.Request) -> web.Response:
        try:
            repo = _safe_repo_dir(request.query.get("repo"), repo_default)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        args = ["diff"]
        if request.query.get("staged", "").lower() in ("1", "true", "yes"):
            args.append("--cached")
        file_path = request.query.get("path", "").strip()
        if file_path:
            args.extend(["--", file_path])
        rc, out, err = await asyncio.to_thread(_run_git, repo, args)
        if rc != 0:
            return web.json_response({"ok": False, "error": err.strip()}, status=400)
        return web.json_response({"ok": True, "repo": str(repo), "diff": out[:200_000]})

    async def git_log_get(request: web.Request) -> web.Response:
        try:
            repo = _safe_repo_dir(request.query.get("repo"), repo_default)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        limit = max(1, min(int(request.query.get("limit", "20")), 100))
        rc, out, err = await asyncio.to_thread(_run_git, repo, ["log", f"-n{limit}", "--format=%H|%h|%an|%ai|%s"])
        if rc != 0:
            return web.json_response({"ok": False, "error": err.strip()}, status=400)
        commits = []
        for line in out.splitlines():
            parts = line.split("|", 4)
            if len(parts) == 5:
                commits.append({"sha": parts[0], "short": parts[1], "author": parts[2], "date": parts[3], "subject": parts[4]})
        return web.json_response({"ok": True, "repo": str(repo), "commits": commits})

    async def git_gh_auth_get(request: web.Request) -> web.Response:
        gh_bin = shutil.which("gh") or ""
        if not gh_bin:
            return web.json_response({"ok": True, "installed": False, "authenticated": False, "detail": "gh CLI not installed"})
        proc = await asyncio.to_thread(subprocess.run, [gh_bin, "auth", "status"], capture_output=True, text=True, timeout=8.0)
        return web.json_response({
            "ok": True,
            "installed": True,
            "authenticated": proc.returncode == 0,
            "detail": (proc.stdout + "\n" + proc.stderr).strip()[:1000],
        })

    async def git_stage_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required."}, status=403)
        body = await request.json()
        repo = _safe_repo_dir(body.get("repo"), repo_default)
        paths = [str(p) for p in (body.get("paths") or []) if str(p).strip()]
        if not paths:
            return web.json_response({"ok": False, "error": "'paths' required"}, status=400)
        rc, _, err = await asyncio.to_thread(_run_git, repo, ["add", "--", *paths])
        return web.json_response({"ok": rc == 0, "error": err.strip() if rc != 0 else ""}, status=200 if rc == 0 else 400)

    async def git_unstage_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required."}, status=403)
        body = await request.json()
        repo = _safe_repo_dir(body.get("repo"), repo_default)
        paths = [str(p) for p in (body.get("paths") or []) if str(p).strip()]
        if not paths:
            return web.json_response({"ok": False, "error": "'paths' required"}, status=400)
        rc, _, err = await asyncio.to_thread(_run_git, repo, ["reset", "HEAD", "--", *paths])
        return web.json_response({"ok": rc == 0, "error": err.strip() if rc != 0 else ""}, status=200 if rc == 0 else 400)

    async def git_commit_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required."}, status=403)
        body = await request.json()
        repo = _safe_repo_dir(body.get("repo"), repo_default)
        msg = str(body.get("message") or "").strip()
        if not msg:
            return web.json_response({"ok": False, "error": "'message' required"}, status=400)
        rc, out, err = await asyncio.to_thread(_run_git, repo, ["commit", "-m", msg])
        return web.json_response({"ok": rc == 0, "output": out.strip(), "error": err.strip() if rc != 0 else ""}, status=200 if rc == 0 else 400)

    async def git_branch_switch_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required."}, status=403)
        body = await request.json()
        repo = _safe_repo_dir(body.get("repo"), repo_default)
        branch = str(body.get("branch") or "").strip()
        if not branch:
            return web.json_response({"ok": False, "error": "'branch' required"}, status=400)
        rc, out, err = await asyncio.to_thread(_run_git, repo, ["checkout", branch])
        return web.json_response({"ok": rc == 0, "branch": branch, "output": out.strip(), "error": err.strip() if rc != 0 else ""}, status=200 if rc == 0 else 400)

    app.router.add_get("/v1/git/status", git_status_get)
    app.router.add_get("/v1/git/branches", git_branches_get)
    app.router.add_get("/v1/git/worktrees", git_worktrees_get)
    app.router.add_get("/v1/git/diff", git_diff_get)
    app.router.add_get("/v1/git/log", git_log_get)
    app.router.add_get("/v1/git/gh-auth", git_gh_auth_get)
    app.router.add_post("/v1/git/stage", git_stage_post)
    app.router.add_post("/v1/git/unstage", git_unstage_post)
    app.router.add_post("/v1/git/commit", git_commit_post)
    app.router.add_post("/v1/git/branch/switch", git_branch_switch_post)


def _register_local_and_provider_parity_routes(
    app: web.Application,
    state_dir: Path,
    *,
    model_providers_getter: Callable[[], dict[str, Any]] | None = None,
) -> None:
    async def local_models_status_get(request: web.Request) -> web.Response:
        api_key = os.environ.get("OMLX_API_KEY")
        base_url = os.environ.get("OMLX_BASE_URL") or "http://127.0.0.1:8000"
        resident: list[dict[str, Any]] = []
        omlx_ok = False
        err_msg = ""
        try:
            from jaeger_models.omlx import list_resident_omlx_models
            resident = await asyncio.to_thread(list_resident_omlx_models, base_url=base_url, api_key=api_key)
            omlx_ok = True
        except (OSError, RuntimeError, ValueError, ImportError) as exc:
            err_msg = str(exc)
        return web.json_response({
            "ok": True,
            "engine": "omlx",
            "base_url": base_url,
            "running": omlx_ok,
            "resident_models": resident,
            "error": err_msg,
        })

    async def local_models_hardware_get(request: web.Request) -> web.Response:
        total_bytes = 0
        try:
            total_bytes = int(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES"))
        except (AttributeError, OSError, ValueError):
            total_bytes = 0
        mem_gb = round(total_bytes / (1024 ** 3), 1) if total_bytes else None
        omlx_cfg = await asyncio.to_thread(_read_json_file, Path.home() / ".omlx" / "model_settings.json", {})
        installed = list((omlx_cfg.get("models") or {}).keys()) if isinstance(omlx_cfg, dict) and isinstance(omlx_cfg.get("models"), dict) else []
        recommended = installed[:3] if installed else (
            ["LFM3-Omni-2B-MLX-4bit", "Qwen4-35B-A3B-oQ3e-mtp"] if (mem_gb or 0) >= 32 else ["LFM3-Omni-2B-MLX-4bit"]
        )
        return web.json_response({
            "ok": True,
            "platform": platform.platform(),
            "machine": platform.machine(),
            "cpu_count": os.cpu_count() or 1,
            "memory_gb": mem_gb,
            "recommended_engine": "omlx",
            "recommended_models": recommended,
            "max_heavy_resident": 1,
        })

    async def local_models_catalog_get(request: web.Request) -> web.Response:
        settings_path = Path.home() / ".omlx" / "model_settings.json"
        raw = await asyncio.to_thread(_read_json_file, settings_path, {})
        models: list[dict[str, Any]] = []
        m_dict = raw.get("models") if isinstance(raw, dict) else {}
        if isinstance(m_dict, dict):
            for mid, cfg in m_dict.items():
                if isinstance(cfg, dict):
                    models.append({
                        "id": mid,
                        "pinned": bool(cfg.get("pinned")),
                        "idle_timeout": cfg.get("idle_timeout"),
                    })
        return web.json_response({"ok": True, "engine": "omlx", "models": models})

    async def local_models_eject_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required."}, status=403)
        body = await request.json() if request.can_read_body else {}
        model_id = str(body.get("model_id") or "").strip() if isinstance(body, dict) else ""
        if not model_id:
            return web.json_response({"ok": False, "error": "'model_id' required"}, status=400)
        api_key = os.environ.get("OMLX_API_KEY")
        base_url = os.environ.get("OMLX_BASE_URL") or "http://127.0.0.1:8000"
        try:
            from jaeger_models.omlx import unload_omlx_model
            await asyncio.to_thread(unload_omlx_model, model_id, base_url=base_url, api_key=api_key)
            return web.json_response({"ok": True, "ejected": model_id})
        except (OSError, RuntimeError, ValueError, ImportError) as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    def _fallback_providers_from_state(routing: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        store = None
        db_path = next(
            (p for p in (state_dir / "modular_gateway.sqlite3", state_dir / "gateway.db", state_dir / "gateway.sqlite3") if p.is_file()),
            None,
        )
        if db_path is not None:
            try:
                from ...store import GatewayStore

                store = GatewayStore(db_path)
            except Exception:  # noqa: BLE001
                logger.debug("Could not open GatewayStore for providers status fallback", exc_info=True)
        disconnected_ids = get_disconnected_providers(store)
        endpoints = list_provider_endpoints(store)
        providers: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        try:
            from jaeger_models.provider_config import ProviderConfigStore

            raw_list = ProviderConfigStore(state_dir).list_providers(probe_ollama=False)
            for item in raw_list:
                entry = dict(item)
                pid = str(entry.get("id") or "").strip()
                if pid:
                    seen_ids.add(pid)
                is_disc = bool(
                    pid
                    and (
                        pid in disconnected_ids
                        or (pid == "omlx" and "omlx_local" in disconnected_ids)
                        or (pid == "omlx_local" and "omlx" in disconnected_ids)
                    )
                )
                if is_disc:
                    entry["connected"] = False
                    entry["available"] = False
                    entry["disconnected"] = True
                else:
                    entry.setdefault("available", bool(entry.get("connected", False)))
                    entry["disconnected"] = False
                providers.append(entry)
        except Exception:  # noqa: BLE001
            logger.debug("ProviderConfigStore fallback unavailable in /v1/providers/status", exc_info=True)
        if not providers:
            omlx_disc = "omlx" in disconnected_ids or "omlx_local" in disconnected_ids
            providers.append({
                "id": "omlx",
                "label": "oMLX (Local)",
                "configured": True,
                "connected": not omlx_disc,
                "available": not omlx_disc,
                "disconnected": omlx_disc,
                "base_url": os.environ.get("OMLX_BASE_URL") or "http://127.0.0.1:8000",
                "primary": routing.get("primary") if isinstance(routing, dict) else None,
            })
            seen_ids.add("omlx")
            cloud = _read_json_file(state_dir / "cloud_models.json", [])
            by_prov: dict[str, int] = {}
            for m in cloud if isinstance(cloud, list) else []:
                if isinstance(m, dict) and m.get("provider"):
                    by_prov[str(m["provider"])] = by_prov.get(str(m["provider"]), 0) + 1
            for pid, cnt in sorted(by_prov.items()):
                is_disc = pid in disconnected_ids
                providers.append({
                    "id": pid,
                    "label": pid.title(),
                    "configured": True,
                    "connected": not is_disc,
                    "available": not is_disc,
                    "disconnected": is_disc,
                    "models_count": cnt,
                })
                seen_ids.add(pid)
        for ep in endpoints:
            eid = str(ep.get("id") or "").strip()
            if not eid or eid in seen_ids:
                continue
            seen_ids.add(eid)
            enabled = bool(ep.get("enabled", True))
            is_disc = eid in disconnected_ids
            connected = enabled and not is_disc
            providers.append({
                "id": eid,
                "name": str(ep.get("name") or eid),
                "label": str(ep.get("name") or eid),
                "provider": str(ep.get("provider") or "openai_compatible"),
                "kind": "custom_endpoint",
                "custom_endpoint": True,
                "configured": True,
                "connected": connected,
                "available": connected,
                "disconnected": is_disc,
                "enabled": enabled,
                "base_url": str(ep.get("base_url") or ""),
            })
        return providers, endpoints

    async def providers_status_get(request: web.Request) -> web.Response:
        routing = await asyncio.to_thread(_read_json_file, state_dir / "model_routing.json", {})
        getter = model_providers_getter or request.app.get(PROVIDERS_INFO_GETTER_KEY)
        providers: list[dict[str, Any]] = []
        endpoints: list[dict[str, Any]] = []
        if callable(getter):
            try:
                info = await asyncio.to_thread(getter)
                if isinstance(info, dict):
                    providers = list(info.get("providers") or [])
                    endpoints = list(info.get("endpoints") or [])
            except Exception:  # noqa: BLE001
                logger.debug("model_providers_getter failed in /v1/providers/status", exc_info=True)
        if not providers:
            providers, endpoints = await asyncio.to_thread(_fallback_providers_from_state, routing)
        auth_health: dict[str, Any] = {}
        try:
            from jaeger_models.oauth_health import check_provider_auth_health
            auth_health = await asyncio.to_thread(check_provider_auth_health, state_dir, check_gh=True)
        except (OSError, RuntimeError, ValueError, ImportError) as exc:
            auth_health = {"ok": False, "error": str(exc)}
        return web.json_response({
            "ok": True,
            "providers": providers,
            "endpoints": endpoints,
            "auth_health": auth_health,
            "daily_cloud_budget_usd": routing.get("daily_cloud_budget_usd") if isinstance(routing, dict) else None,
            "autonomous_cloud_budget_usd": routing.get("autonomous_cloud_budget_usd") if isinstance(routing, dict) else None,
        })

    async def system_stability_get(request: web.Request) -> web.Response:
        from jaeger_gateway.runtime_modules.config_hot_reload import ConfigHotReloader
        from jaeger_gateway.runtime_modules.process_watchdog import StartupWatchdog
        from jaeger_models.oauth_health import check_provider_auth_health
        from jaeger_reliability.storage_guard import check_disk_space

        disk = await asyncio.to_thread(check_disk_space, state_dir, min_free_gb=10.0)
        auth = await asyncio.to_thread(check_provider_auth_health, state_dir, check_gh=True)
        rt = request.app.get(STABILITY_RUNTIME_KEY)
        reloader = getattr(rt, "config_reloader", None) or ConfigHotReloader(state_dir=state_dir)
        wd = getattr(rt, "process_watchdog", None)
        if wd is None:
            wd = StartupWatchdog(state_dir=state_dir)
            wd.mark_ready()
        breaker = getattr(rt, "delivery_circuit_breaker", None)
        return web.json_response({
            "ok": disk.ok and auth.get("ok", True),
            "disk": disk.to_dict(),
            "auth_health": auth,
            "config_watcher": reloader.snapshot(),
            "watchdog": wd.snapshot(),
            "delivery_circuit_breaker": breaker.snapshot() if breaker is not None else None,
        })

    app.router.add_get("/v1/local-models/status", local_models_status_get)
    app.router.add_get("/v1/local-models/hardware", local_models_hardware_get)
    app.router.add_get("/v1/local-models/catalog", local_models_catalog_get)
    app.router.add_post("/v1/local-models/eject", local_models_eject_post)
    app.router.add_get("/v1/providers/status", providers_status_get)
    app.router.add_get("/v1/system/stability", system_stability_get)


def _register_profile_and_webhook_parity_routes(
    app: web.Application,
    *,
    roster_path: Path,
    webhooks: WebhookStore,
    autonomy_subagents_handler: Callable[[str, dict[str, Any]], dict[str, Any]] | None,
) -> None:
    async def profiles_list_get(request: web.Request) -> web.Response:
        data = await asyncio.to_thread(_load_roster, roster_path)
        return web.json_response({"ok": True, "profiles": data.get("bots", [])})

    async def profiles_create_or_import_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required."}, status=403)
        body = await request.json()
        if not isinstance(body, dict):
            return web.json_response({"ok": False, "error": "JSON object required"}, status=400)
        profile = body.get("profile") if isinstance(body.get("profile"), dict) else body
        name = str(profile.get("name") or "").strip()
        bid = str(profile.get("bot_id") or name.lower().replace(" ", "-")).strip()
        if not bid or not name:
            return web.json_response({"ok": False, "error": "'name' is required"}, status=400)
        data = await asyncio.to_thread(_load_roster, roster_path)
        bots = [b for b in data.get("bots", []) if b.get("bot_id") != bid]
        entry = {
            "bot_id": bid,
            "name": name,
            "specialty": str(profile.get("specialty") or ""),
            "instructions": str(profile.get("instructions") or ""),
            "model_override": str(profile.get("model_override") or ""),
            "enabled": bool(profile.get("enabled", True)),
            "builtin": False,
            "created_at": time.time(),
            "approval_level": str(profile.get("approval_level") or "workspace_sandbox"),
            "send_policy": str(profile.get("send_policy") or "ask"),
            "backend": str(profile.get("backend") or "paperclip_adapter"),
            "adapter_type": str(profile.get("adapter_type") or "process_cli"),
            "use_worktree": bool(profile.get("use_worktree", True)),
        }
        bots.append(entry)
        data["bots"] = bots
        await asyncio.to_thread(_save_roster, roster_path, data)
        return web.json_response({"ok": True, "profile": entry})

    async def profile_export_get(request: web.Request) -> web.Response:
        bid = request.match_info["profile_id"]
        data = await asyncio.to_thread(_load_roster, roster_path)
        match = next((b for b in data.get("bots", []) if b.get("bot_id") == bid), None)
        if match is None:
            return web.json_response({"ok": False, "error": "Profile not found"}, status=404)
        return web.json_response({"ok": True, "format": "jaeger-agent-profile/v1", "profile": match})

    async def profile_delete(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required."}, status=403)
        bid = request.match_info["profile_id"]
        data = await asyncio.to_thread(_load_roster, roster_path)
        before = len(data.get("bots", []))
        data["bots"] = [b for b in data.get("bots", []) if b.get("bot_id") != bid]
        if len(data["bots"]) == before:
            return web.json_response({"ok": False, "error": "Profile not found"}, status=404)
        await asyncio.to_thread(_save_roster, roster_path, data)
        return web.json_response({"ok": True, "deleted": bid})

    async def webhooks_list_get(request: web.Request) -> web.Response:
        rows = await asyncio.to_thread(webhooks.list_all)
        return web.json_response({"ok": True, "webhooks": rows})

    async def webhooks_create_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required."}, status=403)
        body = await request.json()
        name = str(body.get("name") or "").strip() if isinstance(body, dict) else ""
        if not name:
            return web.json_response({"ok": False, "error": "'name' is required"}, status=400)
        target_bot = str(body.get("target_bot") or "").strip() if isinstance(body, dict) else ""
        rec = await asyncio.to_thread(webhooks.create, name, target_bot)
        return web.json_response({"ok": True, "webhook": rec})

    async def webhooks_delete(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required."}, status=403)
        wid = request.match_info["webhook_id"]
        deleted = await asyncio.to_thread(webhooks.delete, wid)
        if not deleted:
            return web.json_response({"ok": False, "error": "Webhook not found"}, status=404)
        return web.json_response({"ok": True, "webhook_id": wid})

    async def webhooks_trigger_post(request: web.Request) -> web.Response:
        wid = request.match_info["webhook_id"]
        provided = request.headers.get("X-Jaeger-Webhook-Secret", "").strip()
        try:
            hit = await asyncio.to_thread(webhooks.verify_and_bump, wid, provided)
        except PermissionError:
            return web.json_response({"ok": False, "error": "Invalid webhook secret"}, status=403)
        if hit is None:
            return web.json_response({"ok": False, "error": "Webhook not found or disabled"}, status=404)
        body: dict[str, Any] = {}
        try:
            raw_body = await request.json() if request.can_read_body else {}
            if isinstance(raw_body, dict):
                body = raw_body
        except ValueError:
            body = {}
        task_item = None
        if autonomy_subagents_handler is not None and body.get("title"):
            task_item = await asyncio.to_thread(
                autonomy_subagents_handler,
                "board_create",
                {
                    "title": str(body["title"])[:160],
                    "brief": str(body.get("brief") or f"Triggered by webhook {hit['name']}")[:2000],
                    "for_bot": hit["target_bot"],
                },
            )
        return web.json_response({"ok": True, "trigger": hit, "board_result": task_item})

    app.router.add_get("/v1/profiles", profiles_list_get)
    app.router.add_post("/v1/profiles", profiles_create_or_import_post)
    app.router.add_post("/v1/profiles/import", profiles_create_or_import_post)
    app.router.add_get("/v1/profiles/{profile_id}/export", profile_export_get)
    app.router.add_delete("/v1/profiles/{profile_id}", profile_delete)
    app.router.add_get("/v1/webhooks", webhooks_list_get)
    app.router.add_post("/v1/webhooks", webhooks_create_post)
    app.router.add_delete("/v1/webhooks/{webhook_id}", webhooks_delete)
    app.router.add_post("/v1/webhooks/{webhook_id}/trigger", webhooks_trigger_post)


def register_hermes_parity_routes(
    app: web.Application,
    *,
    state_dir: Path,
    default_repo: Path | None = None,
    autonomy_subagents_handler: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    model_providers_getter: Callable[[], dict[str, Any]] | None = None,
) -> None:
    repo_default = (default_repo or (Path.home() / "GitHub" / "JaegerAI")).expanduser()
    if model_providers_getter is not None:
        app[PROVIDERS_INFO_GETTER_KEY] = model_providers_getter
    _register_git_parity_routes(app, repo_default)
    _register_local_and_provider_parity_routes(
        app,
        state_dir,
        model_providers_getter=model_providers_getter,
    )
    _register_profile_and_webhook_parity_routes(
        app,
        roster_path=state_dir / "bot_roster.json",
        webhooks=WebhookStore(state_dir / "webhooks.sqlite3"),
        autonomy_subagents_handler=autonomy_subagents_handler,
    )
