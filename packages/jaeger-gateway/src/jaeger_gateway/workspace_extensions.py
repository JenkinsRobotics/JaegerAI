"""Modular Python workspace extension lifecycle for Jaeger Gateway.

Provides owner-scoped creation, isolated testing, versioned snapshotting,
safe upgrades, instant rollback, and callable tool execution for workspace
extensions stored under ``<state_dir>/plugins/<plugin_id>/``.

All operations stay strictly inside the user's workspace plugins directory
and never modify Jaeger AI core packages.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from aiohttp import web

from .routes_helpers import is_owner_actor, owner_local_only

if TYPE_CHECKING:
    from .plugin_runtime import PluginRuntime

logger = logging.getLogger(__name__)

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_SEMVER_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z._-]{0,31}$")
_TOOL_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
_MAX_SNAPSHOTS_PER_EXTENSION = 10


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _snapshot_stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%S_%fZ")


@dataclass(frozen=True)
class PluginToolEntry:
    """Callable tool registered by a workspace extension."""

    plugin_id: str
    name: str
    handler: Callable[[Mapping[str, Any]], Any]
    description: str = ""
    parameters: dict[str, Any] | None = None
    read_only: bool = False

    def to_metadata(self) -> dict[str, Any]:
        return {
            "plugin_id": self.plugin_id,
            "name": self.name,
            "description": self.description,
            "parameters": dict(self.parameters or {"type": "object", "properties": {}}),
            "read_only": self.read_only,
        }


def _default_extension_source(plugin_id: str, name: str, description: str) -> str:
    tool_slug = re.sub(r"[^a-z0-9]+", "_", plugin_id.lower()).strip("_") or "extension"
    tool_name = f"{tool_slug}_status"
    return (
        f'"""Workspace extension: {name}."""\n\n'
        "_STATE = {\"runs\": 0, \"config\": {}}\n\n\n"
        "def register(ctx):\n"
        "    _STATE[\"config\"] = dict(ctx.config)\n"
        f"    ctx.register_tool(\n"
        f"        {tool_name!r},\n"
        "        _handle_status,\n"
        f"        description={description or f'Return status for {name}'!r},\n"
        "        parameters={\"type\": \"object\", \"properties\": {\"note\": {\"type\": \"string\"}}},\n"
        "        read_only=True,\n"
        "    )\n"
        "    ctx.on(\"on_config_change\", _on_config_change)\n\n\n"
        "def _on_config_change(payload):\n"
        "    if isinstance(payload, dict):\n"
        "        _STATE[\"config\"] = dict(payload)\n"
        "    return {\"updated\": True}\n\n\n"
        "def _handle_status(arguments):\n"
        "    _STATE[\"runs\"] += 1\n"
        "    note = str((arguments or {}).get(\"note\") or \"\").strip()\n"
        f"    return {{\"extension\": {plugin_id!r}, \"runs\": _STATE[\"runs\"], \"note\": note}}\n\n\n"
        "def teardown():\n"
        "    _STATE[\"runs\"] = 0\n"
    )


def _default_test_source(plugin_id: str) -> str:
    return (
        f'"""Isolated smoke test for workspace extension {plugin_id}."""\n\n'
        "import importlib.util\n"
        "from pathlib import Path\n\n\n"
        "class _StubContext:\n"
        "    def __init__(self):\n"
        "        self.config = {}\n"
        "        self.hooks = {}\n"
        "        self.tools = {}\n"
        "        self.slots = []\n\n"
        "    def on(self, hook_name, callback):\n"
        "        self.hooks.setdefault(hook_name, []).append(callback)\n\n"
        "    def register_tool(self, name, handler=None, **_kwargs):\n"
        "        self.tools[name] = handler\n\n"
        "    def register_studio(self, tool, **kwargs):\n"
        "        if tool not in self.tools: raise ValueError('missing studio tool')\n"
        "    def register_slot(self, slot_type, name, impl, **_kwargs):\n"
        "        self.slots.append((slot_type, name, impl))\n\n\n"
        "def test_extension_register_and_teardown():\n"
        "    entry = Path(__file__).parent / \"extension.py\"\n"
        "    spec = importlib.util.spec_from_file_location(\"ext_under_test\", str(entry))\n"
        "    mod = importlib.util.module_from_spec(spec)\n"
        "    spec.loader.exec_module(mod)\n"
        "    ctx = _StubContext()\n"
        "    mod.register(ctx)\n"
        "    assert ctx.tools, \"Extension should register at least one tool\"\n"
        "    for handler in ctx.tools.values():\n"
        "        if callable(handler):\n"
        "            res = handler({})\n"
        "            assert isinstance(res, dict)\n"
        "    if hasattr(mod, \"teardown\"):\n"
        "        mod.teardown()\n"
    )


def _snapshots_root(runtime: PluginRuntime, plugin_id: str) -> Path:
    if not isinstance(plugin_id, str) or not _SLUG_RE.match(plugin_id):
        raise ValueError("Invalid plugin id.")
    root = (runtime.plugins_dir / ".snapshots").resolve()
    target = (root / plugin_id).resolve()
    if target.parent != root:
        raise ValueError("Snapshot path escapes snapshots directory.")
    return target


def _safe_snapshot_dir(runtime: PluginRuntime, plugin_id: str, snapshot_id: str) -> Path:
    if not isinstance(snapshot_id, str) or not re.match(r"^[A-Za-z0-9_.-]{4,80}$", snapshot_id):
        raise ValueError("Invalid snapshot id.")
    root = _snapshots_root(runtime, plugin_id)
    candidate = (root / snapshot_id).resolve()
    if candidate.parent != root:
        raise ValueError("Snapshot path escapes plugin snapshot directory.")
    return candidate


def _write_extension_dir(
    target_dir: Path,
    *,
    manifest_payload: dict[str, Any],
    entry_filename: str,
    entry_source: str,
    test_source: str | None = None,
) -> None:
    target_dir.mkdir(parents=True, exist_ok=True)
    (target_dir / "plugin.json").write_text(
        json.dumps(manifest_payload, indent=2) + "\n",
        encoding="utf-8",
    )
    entry_path = (target_dir / entry_filename).resolve()
    if not entry_path.is_relative_to(target_dir.resolve()):
        raise ValueError("Plugin entry escapes plugin directory.")
    entry_path.parent.mkdir(parents=True, exist_ok=True)
    entry_path.write_text(entry_source, encoding="utf-8")
    if test_source is not None:
        (target_dir / "test_extension.py").write_text(test_source, encoding="utf-8")


def scaffold_extension(
    runtime: PluginRuntime,
    *,
    plugin_id: str,
    name: str,
    description: str = "",
    version: str = "0.1.0",
    author: str = "Workspace",
    category: str = "workspace",
    entry: str = "extension.py",
    entry_source: str | None = None,
    test_source: str | None = None,
    hooks: Sequence[str] = (),
    tools: Sequence[str] = (),
    tags: Sequence[str] = ("workspace",),
    settings_schema: Sequence[dict[str, Any]] = (),
    overwrite: bool = False,
) -> dict[str, Any]:
    """Create a modular Python workspace extension in ``<plugins_dir>/<plugin_id>/``.

    Starts disabled (``enabled = 0``) until tested and explicitly approved by the owner.
    """
    if not isinstance(plugin_id, str) or not _SLUG_RE.match(plugin_id):
        raise ValueError("plugin_id must be a lowercase slug (a-z, 0-9, -, _).")
    if not isinstance(version, str) or not _SEMVER_RE.match(version.strip()):
        raise ValueError("version must be a valid version string (e.g. '0.1.0').")
    plugin_dir = runtime._safe_plugin_dir(plugin_id)
    if plugin_dir.exists() and not overwrite:
        raise FileExistsError(f"Workspace extension {plugin_id!r} already exists.")

    clean_name = str(name or plugin_id).strip() or plugin_id
    clean_desc = str(description or "").strip()
    clean_entry = str(entry or "extension.py").strip()
    src = entry_source if entry_source is not None else _default_extension_source(plugin_id, clean_name, clean_desc)
    tests = test_source if test_source is not None else _default_test_source(plugin_id)

    manifest_payload = {
        "id": plugin_id,
        "name": clean_name,
        "version": version.strip(),
        "description": clean_desc,
        "author": str(author or "Workspace").strip(),
        "category": str(category or "workspace").strip(),
        "entry": clean_entry,
        "hooks": [str(h) for h in hooks],
        "tools": [str(t) for t in tools],
        "tags": [str(t) for t in tags],
        "settings_schema": list(settings_schema),
    }

    with tempfile.TemporaryDirectory(prefix="jaeger_ext_stage_") as tmp:
        stage_dir = Path(tmp) / plugin_id
        _write_extension_dir(
            stage_dir,
            manifest_payload=manifest_payload,
            entry_filename=clean_entry,
            entry_source=src,
            test_source=tests,
        )
        # Validate manifest strictly using PluginRuntime's parser before touching plugins_dir.
        parsed = runtime._parse_manifest_dir(stage_dir)
        if parsed is None:
            raise ValueError("Failed to parse staged plugin.json manifest.")

        runtime.plugins_dir.mkdir(parents=True, exist_ok=True)
        if plugin_dir.exists():
            runtime._unload_plugin(plugin_id)
            shutil.rmtree(plugin_dir)
        shutil.copytree(stage_dir, plugin_dir)

    now = _utc_now()
    with runtime._store._connect() as conn:
        conn.execute(
            """
            INSERT INTO gateway_plugins (id, enabled, config_json, source, installed_at, updated_at)
            VALUES (?, 0, '{}', 'workspace', ?, ?)
            ON CONFLICT(id) DO UPDATE SET enabled = 0, source = 'workspace', updated_at = excluded.updated_at
            """,
            (plugin_id, now, now),
        )
    return runtime.get_plugin(plugin_id)


def _run_isolated_validation(plugin_dir: Path, entry_name: str | None, *, timeout_s: float) -> dict[str, Any]:
    """Validate import/register/teardown and execute any test_*.py files in a subprocess."""
    t0 = time.monotonic()
    probe_script = (
        "import importlib.util, json, pathlib, sys\n"
        "pdir = pathlib.Path(sys.argv[1])\n"
        "entry = sys.argv[2]\n"
        "class _Ctx:\n"
        "    def __init__(self):\n"
        "        self.plugin_id = pdir.name\n"
        "        self.config = {}\n"
        "        self.hooks = {}\n"
        "        self.tools = []\n"
        "        self.slots = []\n"
        "        self.model_slot = None\n"
        "        self.state_dir = pdir.parent.parent\n"
        "    def register_service(self, name, service):\n"
        "        if service is None: raise ValueError('service required')\n"
        "    def on(self, name, cb):\n"
        "        if not callable(cb): raise TypeError('hook not callable')\n"
        "        self.hooks.setdefault(name, []).append(cb)\n"
        "    def register_tool(self, name, handler=None, **_kw):\n"
        "        self.tools.append(str(name))\n"
        "    def register_studio(self, tool, **kwargs):\n"
        "        if tool not in self.tools: raise ValueError('missing studio tool')\n"
        "    def register_slot(self, slot_type, name, impl, **_kw):\n"
        "        if impl is None: raise ValueError('slot impl cannot be None')\n"
        "        self.slots.append({'slot_type': str(slot_type), 'name': str(name)})\n"
        "if entry:\n"
        "    ep = (pdir / entry).resolve()\n"
        "    spec = importlib.util.spec_from_file_location('jaeger_ext_probe', str(ep))\n"
        "    mod = importlib.util.module_from_spec(spec)\n"
        "    spec.loader.exec_module(mod)\n"
        "    ctx = _Ctx()\n"
        "    reg = getattr(mod, 'register', None)\n"
        "    if callable(reg): reg(ctx)\n"
        "    td = getattr(mod, 'teardown', None)\n"
        "    if callable(td): td()\n"
        "    print(json.dumps({'import_ok': True, 'tools': ctx.tools, 'hooks': sorted(ctx.hooks)}))\n"
        "else:\n"
        "    print(json.dumps({'import_ok': True, 'tools': [], 'hooks': []}))\n"
    )
    import_proc = subprocess.run(
        [sys.executable, "-c", probe_script, str(plugin_dir), entry_name or ""],
        capture_output=True,
        text=True,
        timeout=timeout_s,
        check=False,
    )
    if import_proc.returncode != 0:
        return {
            "ok": False,
            "import_ok": False,
            "tests_run": False,
            "exit_code": import_proc.returncode,
            "stdout": import_proc.stdout[-4000:],
            "stderr": import_proc.stderr[-4000:],
            "duration_ms": round((time.monotonic() - t0) * 1000.0, 2),
        }

    test_files = sorted(plugin_dir.glob("test_*.py"))
    if not test_files:
        return {
            "ok": True,
            "import_ok": True,
            "tests_run": False,
            "test_files": [],
            "exit_code": 0,
            "stdout": import_proc.stdout.strip(),
            "stderr": "",
            "duration_ms": round((time.monotonic() - t0) * 1000.0, 2),
        }

    test_proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "--no-header", *(str(f) for f in test_files)],
        cwd=str(plugin_dir),
        capture_output=True,
        text=True,
        timeout=timeout_s,
        check=False,
    )
    return {
        "ok": test_proc.returncode == 0,
        "import_ok": True,
        "tests_run": True,
        "test_files": [f.name for f in test_files],
        "exit_code": test_proc.returncode,
        "stdout": test_proc.stdout[-4000:],
        "stderr": test_proc.stderr[-4000:],
        "duration_ms": round((time.monotonic() - t0) * 1000.0, 2),
    }


def test_extension(
    runtime: PluginRuntime,
    plugin_id: str,
    *,
    timeout_s: float = 30.0,
) -> dict[str, Any]:
    """Validate manifest, isolated import, and test suite for a workspace extension."""
    plugin_dir = runtime._safe_plugin_dir(plugin_id)
    if not plugin_dir.exists():
        raise KeyError(plugin_id)
    try:
        manifest = runtime._parse_manifest_dir(plugin_dir)
    except Exception as exc:  # noqa: BLE001
        logger.debug('Extension manifest parse failed', exc_info=True)
        return {
            "ok": False,
            "plugin_id": plugin_id,
            "manifest_valid": False,
            "error": str(exc),
        }
    if manifest is None:
        return {
            "ok": False,
            "plugin_id": plugin_id,
            "manifest_valid": False,
            "error": "Missing or invalid plugin.json",
        }
    res = _run_isolated_validation(plugin_dir, manifest.entry, timeout_s=timeout_s)
    return {
        **res,
        "plugin_id": plugin_id,
        "version": manifest.version,
        "manifest_valid": True,
    }


def snapshot_extension(
    runtime: PluginRuntime,
    plugin_id: str,
    *,
    reason: str = "manual",
) -> dict[str, Any]:
    """Save a versioned rollback snapshot of an installed workspace extension."""
    plugin_dir = runtime._safe_plugin_dir(plugin_id)
    if not plugin_dir.exists():
        raise KeyError(plugin_id)
    manifest = runtime._parse_manifest_dir(plugin_dir)
    if manifest is None:
        raise ValueError(f"Cannot snapshot {plugin_id!r}: invalid plugin.json.")
    db_row = runtime._db_rows().get(plugin_id) or {}
    snap_id = f"{manifest.version}_{_snapshot_stamp()}"
    snap_root = _snapshots_root(runtime, plugin_id)
    snap_root.mkdir(parents=True, exist_ok=True)
    snap_dir = _safe_snapshot_dir(runtime, plugin_id, snap_id)
    shutil.copytree(plugin_dir, snap_dir / "files")
    meta = {
        "snapshot_id": snap_id,
        "plugin_id": plugin_id,
        "version": manifest.version,
        "reason": str(reason or "manual"),
        "created_at": _utc_now(),
        "enabled": bool(db_row.get("enabled", False)),
        "config": dict(db_row.get("config") or {}),
    }
    (snap_dir / "snapshot_meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")

    # Prune oldest snapshots beyond retention limit.
    existing = sorted(
        (d for d in snap_root.iterdir() if d.is_dir() and not d.is_symlink()),
        key=lambda p: p.name,
        reverse=True,
    )
    for stale in existing[_MAX_SNAPSHOTS_PER_EXTENSION:]:
        shutil.rmtree(stale, ignore_errors=True)
    return meta


def list_snapshots(runtime: PluginRuntime, plugin_id: str) -> list[dict[str, Any]]:
    """Return available rollback snapshots for ``plugin_id``, newest first."""
    snap_root = _snapshots_root(runtime, plugin_id)
    if not snap_root.exists() or not snap_root.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for child in sorted(snap_root.iterdir(), key=lambda p: p.name, reverse=True):
        meta_path = child / "snapshot_meta.json"
        if not child.is_dir() or child.is_symlink() or not meta_path.is_file():
            continue
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if isinstance(meta, dict):
                out.append(meta)
        except ValueError:
            logger.debug('Skipping malformed extension metadata')
            continue
    return out


def upgrade_extension(
    runtime: PluginRuntime,
    plugin_id: str,
    *,
    version: str,
    entry_source: str | None = None,
    test_source: str | None = None,
    manifest_patch: Mapping[str, Any] | None = None,
    require_tests: bool = True,
    timeout_s: float = 30.0,
) -> dict[str, Any]:
    """Snapshot, validate/test, and upgrade a workspace extension with auto-rollback on failure."""
    if not isinstance(version, str) or not _SEMVER_RE.match(version.strip()):
        raise ValueError("version must be a valid version string.")
    plugin_dir = runtime._safe_plugin_dir(plugin_id)
    if not plugin_dir.exists():
        raise KeyError(plugin_id)
    current_manifest_path = plugin_dir / "plugin.json"
    current_raw = json.loads(current_manifest_path.read_text(encoding="utf-8"))
    next_manifest = dict(current_raw)
    if isinstance(manifest_patch, Mapping):
        for k, v in manifest_patch.items():
            if k != "id":
                next_manifest[k] = v
    next_manifest["id"] = plugin_id
    next_manifest["version"] = version.strip()

    entry_name = str(next_manifest.get("entry") or "extension.py").strip()

    with tempfile.TemporaryDirectory(prefix="jaeger_ext_upgrade_") as tmp:
        stage_dir = Path(tmp) / plugin_id
        shutil.copytree(plugin_dir, stage_dir)
        (stage_dir / "plugin.json").write_text(json.dumps(next_manifest, indent=2) + "\n", encoding="utf-8")
        if entry_source is not None:
            ep = (stage_dir / entry_name).resolve()
            if not ep.is_relative_to(stage_dir.resolve()):
                raise ValueError("Plugin entry escapes plugin directory.")
            ep.write_text(entry_source, encoding="utf-8")
        if test_source is not None:
            (stage_dir / "test_extension.py").write_text(test_source, encoding="utf-8")

        parsed = runtime._parse_manifest_dir(stage_dir)
        if parsed is None:
            raise ValueError("Upgraded plugin.json failed validation.")

        test_result: dict[str, Any] | None = None
        if require_tests:
            test_result = _run_isolated_validation(stage_dir, parsed.entry, timeout_s=timeout_s)
            if not test_result.get("ok"):
                return {
                    "ok": False,
                    "plugin_id": plugin_id,
                    "unchanged": True,
                    "error": "Upgrade aborted because extension tests failed.",
                    "test_result": test_result,
                }

        snap = snapshot_extension(runtime, plugin_id, reason=f"pre-upgrade-to-{version.strip()}")
        was_enabled = bool((runtime._db_rows().get(plugin_id) or {}).get("enabled", False))
        runtime._unload_plugin(plugin_id)
        shutil.rmtree(plugin_dir)
        shutil.copytree(stage_dir, plugin_dir)

    now = _utc_now()
    with runtime._store._connect() as conn:
        conn.execute(
            "UPDATE gateway_plugins SET updated_at = ? WHERE id = ?",
            (now, plugin_id),
        )

    if was_enabled:
        reloaded = runtime.reload(plugin_id)
        if reloaded.get("healthy") is False:
            rb = rollback_extension(runtime, plugin_id, snapshot_id=snap["snapshot_id"])
            return {
                "ok": False,
                "plugin_id": plugin_id,
                "auto_rolled_back": True,
                "snapshot_id": snap["snapshot_id"],
                "error": f"Upgrade failed live reload and was rolled back: {reloaded.get('health_detail')}",
                "rollback": rb,
            }

    return {
        "ok": True,
        "plugin_id": plugin_id,
        "version": version.strip(),
        "snapshot_id": snap["snapshot_id"],
        "test_result": test_result,
        "plugin": runtime.get_plugin(plugin_id),
    }


def rollback_extension(
    runtime: PluginRuntime,
    plugin_id: str,
    *,
    snapshot_id: str | None = None,
) -> dict[str, Any]:
    """Restore a workspace extension to a prior known-good snapshot."""
    snapshots = list_snapshots(runtime, plugin_id)
    if not snapshots:
        raise FileNotFoundError(f"No rollback snapshots available for {plugin_id!r}.")
    chosen = None
    if snapshot_id:
        for s in snapshots:
            if s.get("snapshot_id") == snapshot_id:
                chosen = s
                break
        if chosen is None:
            raise KeyError(snapshot_id)
    else:
        chosen = snapshots[0]

    snap_dir = _safe_snapshot_dir(runtime, plugin_id, str(chosen["snapshot_id"]))
    files_dir = snap_dir / "files"
    if not files_dir.is_dir():
        raise FileNotFoundError(f"Snapshot files missing for {chosen['snapshot_id']!r}.")

    plugin_dir = runtime._safe_plugin_dir(plugin_id)
    db_row = runtime._db_rows().get(plugin_id) or {}
    currently_enabled = bool(db_row.get("enabled", False))

    runtime._unload_plugin(plugin_id)
    if plugin_dir.exists():
        shutil.rmtree(plugin_dir)
    shutil.copytree(files_dir, plugin_dir)

    restored_cfg = chosen.get("config") if isinstance(chosen.get("config"), dict) else db_row.get("config", {})
    now = _utc_now()
    with runtime._store._connect() as conn:
        conn.execute(
            """
            INSERT INTO gateway_plugins (id, enabled, config_json, source, installed_at, updated_at)
            VALUES (?, ?, ?, 'workspace', ?, ?)
            ON CONFLICT(id) DO UPDATE SET config_json = excluded.config_json, updated_at = excluded.updated_at
            """,
            (plugin_id, 1 if currently_enabled else 0, json.dumps(restored_cfg), now, now),
        )

    if currently_enabled:
        runtime.reload(plugin_id)

    return {
        "ok": True,
        "plugin_id": plugin_id,
        "restored_snapshot_id": chosen["snapshot_id"],
        "version": chosen.get("version"),
        "plugin": runtime.get_plugin(plugin_id),
    }


def list_extension_tools(
    runtime: PluginRuntime,
    *,
    plugin_id: str | None = None,
) -> list[dict[str, Any]]:
    """List callable tools currently registered by enabled workspace extensions."""
    out: list[dict[str, Any]] = []
    for pid, loaded in sorted(runtime._loaded.items()):
        if plugin_id is not None and pid != plugin_id:
            continue
        entries = getattr(loaded.context, "tool_entries", {})
        for tool_name, entry in sorted(entries.items()):
            out.append(entry.to_metadata())
    return out


def call_extension_tool(
    runtime: PluginRuntime,
    plugin_id: str,
    tool_name: str,
    arguments: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Invoke a callable tool exposed by an enabled workspace extension."""
    loaded = runtime._loaded.get(plugin_id)
    if loaded is None:
        raise RuntimeError(f"Workspace extension {plugin_id!r} is disabled or not loaded.")
    entries = getattr(loaded.context, "tool_entries", {})
    entry = entries.get(tool_name)
    if entry is None:
        raise KeyError(f"Tool {tool_name!r} is not registered by extension {plugin_id!r}.")
    try:
        if tool_name in loaded.context.studios:
            output = runtime.studios.invoke(loaded.context, tool_name, dict(arguments or {}))
        else:
            output = entry.handler(dict(arguments or {}))
    except Exception as exc:
        runtime._health[plugin_id] = (False, str(exc))
        raise RuntimeError(f"Extension tool {plugin_id}.{tool_name} failed: {exc}") from exc
    return {
        "ok": not (isinstance(output, Mapping) and output.get("ok") is False),
        "plugin_id": plugin_id,
        "tool_name": tool_name,
        "output": output,
    }


def register_workspace_extension_routes(app: web.Application, runtime: PluginRuntime) -> None:
    """Mount workspace extension lifecycle HTTP endpoints onto the Gateway app."""

    async def create_extension_route(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Creating extensions requires local owner access."}, status=403)
        if request.content_type != "application/json":
            return web.json_response({"ok": False, "error": "Expected an application/json body."}, status=415)
        try:
            body = await request.json()
        except ValueError:
            return web.json_response({"ok": False, "error": "Invalid JSON body."}, status=400)
        if not isinstance(body, dict):
            return web.json_response({"ok": False, "error": "Body must be a JSON object."}, status=400)
        try:
            plugin = await asyncio.to_thread(
                scaffold_extension,
                runtime,
                plugin_id=str(body.get("plugin_id") or ""),
                name=str(body.get("name") or ""),
                description=str(body.get("description") or ""),
                version=str(body.get("version") or "0.1.0"),
                entry=str(body.get("entry") or "extension.py"),
                entry_source=body.get("entry_source"),
                test_source=body.get("test_source"),
                hooks=body.get("hooks") or (),
                tools=body.get("tools") or (),
                tags=body.get("tags") or ("workspace",),
                settings_schema=body.get("settings_schema") or (),
                overwrite=bool(body.get("overwrite", False)),
            )
        except FileExistsError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=409)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, "plugin": plugin}, status=201)

    async def test_extension_route(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Testing extensions requires local owner access."}, status=403)
        plugin_id = request.match_info["plugin_id"]
        try:
            result = await asyncio.to_thread(test_extension, runtime, plugin_id)
        except KeyError:
            return web.json_response({"ok": False, "error": "Plugin not installed."}, status=404)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response(result, status=200 if result.get("ok") else 422)

    async def upgrade_extension_route(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Upgrading extensions requires local owner access."}, status=403)
        if request.content_type != "application/json":
            return web.json_response({"ok": False, "error": "Expected an application/json body."}, status=415)
        try:
            body = await request.json()
        except ValueError:
            return web.json_response({"ok": False, "error": "Invalid JSON body."}, status=400)
        if not isinstance(body, dict) or not isinstance(body.get("version"), str):
            return web.json_response({"ok": False, "error": "version is required."}, status=400)
        plugin_id = request.match_info["plugin_id"]
        try:
            result = await asyncio.to_thread(
                upgrade_extension,
                runtime,
                plugin_id,
                version=body["version"],
                entry_source=body.get("entry_source"),
                test_source=body.get("test_source"),
                manifest_patch=body.get("manifest_patch"),
                require_tests=bool(body.get("require_tests", True)),
            )
        except KeyError:
            return web.json_response({"ok": False, "error": "Plugin not installed."}, status=404)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response(result, status=200 if result.get("ok") else 422)

    async def rollback_extension_route(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Rolling back extensions requires local owner access."}, status=403)
        snapshot_id = None
        if request.content_type == "application/json":
            try:
                body = await request.json()
                if isinstance(body, dict) and body.get("snapshot_id"):
                    snapshot_id = str(body["snapshot_id"])
            except ValueError:
                return web.json_response({"ok": False, "error": "Invalid JSON body."}, status=400)
        plugin_id = request.match_info["plugin_id"]
        try:
            result = await asyncio.to_thread(rollback_extension, runtime, plugin_id, snapshot_id=snapshot_id)
        except FileNotFoundError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=404)
        except KeyError:
            return web.json_response({"ok": False, "error": "Snapshot not found."}, status=404)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response(result)

    async def snapshots_route(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Listing snapshots requires owner access."}, status=403)
        plugin_id = request.match_info["plugin_id"]
        try:
            snaps = await asyncio.to_thread(list_snapshots, runtime, plugin_id)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, "plugin_id": plugin_id, "snapshots": snaps})

    async def list_tools_route(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Listing extension tools requires owner access."}, status=403)
        pid = request.query.get("plugin_id")
        tools = await asyncio.to_thread(list_extension_tools, runtime, plugin_id=pid)
        return web.json_response({"ok": True, "tools": tools})

    async def call_tool_route(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Calling extension tools requires local owner access."}, status=403)
        if request.content_type != "application/json":
            return web.json_response({"ok": False, "error": "Expected an application/json body."}, status=415)
        try:
            body = await request.json()
        except ValueError:
            return web.json_response({"ok": False, "error": "Invalid JSON body."}, status=400)
        arguments = body.get("arguments", {}) if isinstance(body, dict) else {}
        if not isinstance(arguments, dict):
            return web.json_response({"ok": False, "error": "arguments must be a JSON object."}, status=400)
        plugin_id = request.match_info["plugin_id"]
        tool_name = request.match_info["tool_name"]
        try:
            res = await asyncio.to_thread(call_extension_tool, runtime, plugin_id, tool_name, arguments)
        except KeyError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=404)
        except RuntimeError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=409)
        return web.json_response(res)

    app.router.add_post("/v1/plugins/create", create_extension_route)
    app.router.add_get("/v1/plugins/tools", list_tools_route)
    app.router.add_post("/v1/plugins/{plugin_id}/test", test_extension_route)
    app.router.add_post("/v1/plugins/{plugin_id}/upgrade", upgrade_extension_route)
    app.router.add_post("/v1/plugins/{plugin_id}/rollback", rollback_extension_route)
    app.router.add_get("/v1/plugins/{plugin_id}/snapshots", snapshots_route)
    app.router.add_post("/v1/plugins/{plugin_id}/tools/{tool_name}", call_tool_route)
