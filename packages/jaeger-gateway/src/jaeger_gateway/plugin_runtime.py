"""Gateway-owned plugin runtime, local manifest loader, and curated plugin catalog (H53)."""

from __future__ import annotations

from contextlib import contextmanager
import importlib.util
import threading
import json
import logging
from pathlib import Path
import shutil
import sys
from typing import TYPE_CHECKING, Any

from jaeger_skills import (
    PluginCatalog,
    PluginCatalogError,
    PluginCatalogGate,
    PluginLifecycleManager,
    check_plugin_license,
    load_plugin_catalog,
)

from .extension_slots import ExtensionSlotRegistry
from .workflow_catalog import WORKFLOWS


from .plugin_runtime_catalog import (
    ALLOWED_SETTING_TYPES,
    BUILTIN_CATALOG,
    CatalogPlugin,
    PluginContext,
    PluginManifest,
    SENSITIVE_KEY_RE,
    SLUG_RE,
    SUPPORTED_HOOKS,
    _CATALOG_BY_ID,
    _LoadedPlugin,
    _SUPPORTED_HOOK_SET,
    _utc_now,
    _validate_setting_schema,
    _validate_setting_value,
)
from .routes_plugins import register_plugin_routes

if TYPE_CHECKING:
    from .store import GatewayStore

logger = logging.getLogger(__name__)


def check_plugin_allowed(
    plugin_id: str,
    plugin_dir: Path,
    *,
    gate: PluginCatalogGate | None = None,
    manifest_license: str = "",
    enforce_catalog: bool = False,
) -> tuple[bool, str]:
    """Enforce curated catalog pin/hash/SPDX license policy before plugin load."""
    if gate is not None:
        active_gate = gate
    else:
        try:
            active_gate = PluginCatalogGate(load_plugin_catalog())
        except PluginCatalogError:
            logger.debug("Bundled plugin catalog directory unavailable; using empty catalog", exc_info=True)
            active_gate = PluginCatalogGate(PluginCatalog(entries=()))
    in_catalog = active_gate.catalog.get(plugin_id) is not None
    removed_fn = getattr(active_gate.catalog, 'removed_entry', None)
    in_removed = (removed_fn(plugin_id) is not None) if callable(removed_fn) else False
    if in_catalog or in_removed or enforce_catalog:
        try:
            active_gate.authorize_load(plugin_id, plugin_dir)
            return True, ""
        except PluginCatalogError as exc:
            return False, f"Catalog gate blocked load ({exc.code}): {exc}"
    if manifest_license.strip():
        lic = check_plugin_license(manifest_license)
        if not lic.allowed:
            return False, f"SPDX license gate blocked load ({manifest_license}): {lic.reason}"
    return True, ""


def _serialized(method):
    """Serialize mutations across HTTP workers, including tool attachment and revocation."""
    from functools import wraps

    @wraps(method)
    def invoke(self, *args, **kwargs):
        with self._lifecycle_lock:
            return method(self, *args, **kwargs)
    return invoke


class PluginRuntime:
    """Discover, install, persist, load, configure, and dispatch Gateway plugins."""

    def __init__(
        self,
        store: GatewayStore,
        *,
        plugins_dir: Path | None = None,
        slot_registry: ExtensionSlotRegistry | None = None,
        catalog_dir: Path | None = None,
        enforce_catalog_gate: bool = False,
        governor: Any = None,
    ) -> None:
        self._store = store
        self._tool_host = None
        self.stop_avatar = None
        self._lifecycle_lock = threading.RLock()
        self._governor = governor
        self._model_lock = threading.Lock()
        self._plugins_dir = Path(plugins_dir) if plugins_dir is not None else Path(store.db_path).parent / "plugins"
        self._slot_registry = (
            slot_registry
            if slot_registry is not None
            else ExtensionSlotRegistry(state_dir=Path(store.db_path).parent)
        )
        try:
            self._catalog = load_plugin_catalog(catalog_dir)
        except PluginCatalogError:
            if catalog_dir is not None:
                raise
            logger.warning("Bundled plugin catalog directory unavailable; using empty catalog", exc_info=True)
            self._catalog = PluginCatalog(entries=())
        self._catalog_gate = PluginCatalogGate(self._catalog)
        self._lifecycle = PluginLifecycleManager(self._catalog, self._plugins_dir)
        self._enforce_catalog_gate = bool(enforce_catalog_gate)
        self._loaded: dict[str, _LoadedPlugin] = {}
        self._health: dict[str, tuple[bool | None, str]] = {}
        with store._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS gateway_plugins (
                    id TEXT PRIMARY KEY,
                    enabled INTEGER NOT NULL DEFAULT 0,
                    config_json TEXT NOT NULL DEFAULT '{}',
                    source TEXT NOT NULL DEFAULT 'local',
                    installed_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
        from .studio_jobs import StudioJobs

        self.studios = StudioJobs(self)
        self._autoload_enabled()

    @property
    def plugins_dir(self) -> Path:
        return self._plugins_dir

    @property
    def slot_registry(self) -> ExtensionSlotRegistry:
        return self._slot_registry

    @property
    def catalog_gate(self) -> PluginCatalogGate:
        return self._catalog_gate

    @property
    def lifecycle(self) -> PluginLifecycleManager:
        return self._lifecycle

    def _safe_plugin_dir(self, plugin_id: str) -> Path:
        if not isinstance(plugin_id, str) or not SLUG_RE.match(plugin_id):
            raise ValueError("Invalid plugin id.")
        root = self._plugins_dir.resolve()
        candidate = (root / plugin_id).resolve()
        if candidate.parent != root:
            raise ValueError("Plugin path escapes plugins directory.")
        return candidate

    def _parse_manifest_dir(self, plugin_dir: Path) -> PluginManifest | None:
        if plugin_dir.is_symlink() or not plugin_dir.is_dir():
            return None
        manifest_path = plugin_dir / "plugin.json"
        if manifest_path.is_symlink() or not manifest_path.is_file():
            return None
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("plugin.json must contain a JSON object")
        pid = str(raw.get("id") or plugin_dir.name).strip()
        if not SLUG_RE.match(pid) or pid != plugin_dir.name:
            raise ValueError(f"Manifest id {pid!r} must match directory name {plugin_dir.name!r}")
        entry = raw.get("entry")
        if entry is not None:
            if not isinstance(entry, str) or not entry.strip():
                raise ValueError("entry must be a non-empty relative path")
            entry = entry.strip()
            entry_path = (plugin_dir / entry).resolve()
            if not entry_path.is_relative_to(plugin_dir.resolve()) or entry_path.is_symlink():
                raise ValueError("Plugin entry escapes plugin directory")
        hooks_raw = raw.get("hooks") or []
        if not isinstance(hooks_raw, list) or not all(isinstance(h, str) for h in hooks_raw):
            raise ValueError("hooks must be a list of strings")
        hooks = tuple(h for h in hooks_raw if h in _SUPPORTED_HOOK_SET)
        tools_raw = raw.get("tools") or []
        if not isinstance(tools_raw, list) or not all(isinstance(t, str) for t in tools_raw):
            raise ValueError("tools must be a list of strings")
        tags_raw = raw.get("tags") or []
        if not isinstance(tags_raw, list) or not all(isinstance(t, str) for t in tags_raw):
            raise ValueError("tags must be a list of strings")
        schema = _validate_setting_schema(raw.get("settings_schema"))
        return PluginManifest(
            id=pid,
            name=str(raw.get("name") or pid).strip(),
            version=str(raw.get("version") or "0.1.0").strip(),
            description=str(raw.get("description") or "").strip(),
            author=str(raw.get("author") or "Local").strip(),
            category=str(raw.get("category") or "general").strip(),
            entry=entry,
            hooks=hooks,
            tools=tuple(tools_raw),
            tags=tuple(tags_raw),
            settings_schema=schema,
        )

    def _discover_manifests(self) -> tuple[dict[str, PluginManifest], dict[str, str]]:
        manifests: dict[str, PluginManifest] = {}
        errors: dict[str, str] = {}
        if not self._plugins_dir.exists() or self._plugins_dir.is_symlink() or not self._plugins_dir.is_dir():
            return manifests, errors
        for child in sorted(self._plugins_dir.iterdir(), key=lambda p: p.name):
            if child.name.startswith(".") or child.is_symlink() or not child.is_dir():
                continue
            if not SLUG_RE.match(child.name):
                continue
            try:
                manifest = self._parse_manifest_dir(child)
                if manifest is not None:
                    manifests[manifest.id] = manifest
            except Exception as exc:
                logger.debug("handled exception in plugin_runtime", exc_info=True)
                errors[child.name] = str(exc)
        return manifests, errors

    def _db_rows(self) -> dict[str, dict[str, Any]]:
        with self._store._connect() as conn:
            rows = conn.execute(
                "SELECT id, enabled, config_json, source, installed_at, updated_at FROM gateway_plugins"
            ).fetchall()
        result: dict[str, dict[str, Any]] = {}
        for row in rows:
            try:
                cfg = json.loads(row[2]) if row[2] else {}
                if not isinstance(cfg, dict):
                    cfg = {}
            except ValueError:
                cfg = {}
            result[row[0]] = {
                "enabled": bool(row[1]),
                "config": cfg,
                "source": row[3] or "local",
                "installed_at": row[4] or "",
                "updated_at": row[5] or "",
            }
        return result

    def _effective_config(self, manifest: PluginManifest, stored: dict[str, Any]) -> dict[str, Any]:
        cfg: dict[str, Any] = {}
        for field in manifest.settings_schema:
            key = field["key"]
            if key in stored:
                cfg[key] = stored[key]
            elif field.get("default") is not None:
                cfg[key] = field["default"]
        return cfg

    def _schema_with_values(self, manifest: PluginManifest, config: dict[str, Any]) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for field in manifest.settings_schema:
            entry = dict(field)
            entry["value"] = config.get(field["key"], field.get("default"))
            items.append(entry)
        return items

    @contextmanager
    def _model_slot(self, model: str, estimated_gb: float):
        """Serialize plugin inference against the instance's existing model lease."""
        from jaeger_orchestration import PriorityTier

        if self._governor is None:
            raise RuntimeError("No Gateway resource governor attached.")
        if not self._model_lock.acquire(blocking=False):
            raise RuntimeError("Another extension is running local inference.")
        try:
            status = self._governor.snapshot()
            if status["active_heavy_model"] or status["estop_active"]:
                raise RuntimeError("Local inference is busy or stopped.")
            acquired, reason = self._governor.acquire_heavy_model(
                model, estimated_gb=estimated_gb, tier=PriorityTier.OWNER_WORK, owner_tag="market-plugin"
            )
            if not acquired:
                raise RuntimeError(f"Local inference unavailable: {reason}")
            try:
                yield
            finally:
                self._governor.release_heavy_model(model)
        finally:
            self._model_lock.release()

    def _context(self, plugin_id: str, config: dict[str, Any]) -> PluginContext:
        return PluginContext(
            plugin_id, config, slot_registry=self._slot_registry,
            state_dir=Path(self._store.db_path).parent.resolve(), model_slot=self._model_slot,
        )

    def _autoload_enabled(self) -> None:
        manifests, _ = self._discover_manifests()
        db_rows = self._db_rows()
        for pid, row in db_rows.items():
            if row["enabled"] and pid in manifests:
                self._load_plugin(manifests[pid], self._effective_config(manifests[pid], row["config"]))

    def _unload_plugin(self, plugin_id: str) -> None:
        self.studios.revoke(plugin_id)
        loaded = self._loaded.pop(plugin_id, None)
        if loaded is not None:
            teardown = getattr(loaded.module, "teardown", None)
            if callable(teardown):
                try:
                    teardown()
                except Exception:
                    logger.debug("Plugin teardown error for %s", plugin_id, exc_info=True)
            for service in loaded.context.services.values():
                close = getattr(service, "close", None)
                if callable(close):
                    try:
                        close()
                    except Exception:
                        logger.warning("Plugin service close failed for %s", plugin_id, exc_info=True)
            sys.modules.pop(loaded.module_name, None)
        self._slot_registry.unregister_plugin(plugin_id)

    def _load_plugin(self, manifest: PluginManifest, config: dict[str, Any]) -> bool:
        self._unload_plugin(manifest.id)
        if not manifest.entry:
            ctx = self._context(manifest.id, config)
            self._loaded[manifest.id] = _LoadedPlugin(manifest.id, "", None, ctx)
            self._health[manifest.id] = (True, "")
            return True
        plugin_dir = self._safe_plugin_dir(manifest.id)
        entry_path = (plugin_dir / manifest.entry).resolve()
        if not entry_path.is_relative_to(plugin_dir) or entry_path.is_symlink() or not entry_path.is_file():
            self._health[manifest.id] = (False, f"Entry file not found: {manifest.entry}")
            return False
        manifest_license = ""
        manifest_file = plugin_dir / "plugin.json"
        if manifest_file.is_file():
            try:
                raw_m = json.loads(manifest_file.read_text(encoding="utf-8"))
                if isinstance(raw_m, dict):
                    manifest_license = str(raw_m.get("license") or "")
            except (OSError, ValueError):
                logger.debug("Could not read license field from %s", manifest_file, exc_info=True)
        allowed, reason = check_plugin_allowed(
            manifest.id,
            plugin_dir,
            gate=self._catalog_gate,
            manifest_license=manifest_license,
            enforce_catalog=self._enforce_catalog_gate,
        )
        if not allowed:
            self._health[manifest.id] = (False, reason)
            return False
        mod_name = f"jaeger_loaded_plugin_{manifest.id.replace('-', '_')}"
        try:
            spec = importlib.util.spec_from_file_location(mod_name, str(entry_path))
            if spec is None or spec.loader is None:
                raise RuntimeError("Unable to create module spec for plugin entry")
            module = importlib.util.module_from_spec(spec)
            sys.modules[mod_name] = module
            spec.loader.exec_module(module)
            ctx = self._context(manifest.id, config)
            register = getattr(module, "register", None)
            if callable(register):
                register(ctx)
            if manifest.id in _CATALOG_BY_ID:
                from .market_plugins.studios import register as register_studios

                register_studios(ctx)
            pack = ctx.services.get("workflow")
            if pack is not None and self._tool_host is not None:
                try:
                    pack.attach(self._tool_host)
                except Exception:
                    pack.close()
                    raise
            self._loaded[manifest.id] = _LoadedPlugin(manifest.id, mod_name, module, ctx)
            if ctx.studios:
                self.studios.changed()
            self._health[manifest.id] = (True, "")
            return True
        except Exception as exc:
            logger.debug("handled exception in plugin_runtime", exc_info=True)
            self._slot_registry.unregister_plugin(manifest.id)
            sys.modules.pop(mod_name, None)
            self._health[manifest.id] = (False, str(exc))
            logger.warning("Failed to load plugin %s: %s", manifest.id, exc)
            return False

    def _describe_installed(
        self,
        manifest: PluginManifest,
        db_row: dict[str, Any] | None,
    ) -> dict[str, Any]:
        enabled = bool(db_row["enabled"]) if db_row else False
        stored_cfg = db_row["config"] if db_row else {}
        config = self._effective_config(manifest, stored_cfg)
        loaded = self._loaded.get(manifest.id)
        healthy, error = self._health.get(manifest.id, (None, "")) if enabled else (None, "")
        active_hooks = sorted(loaded.context.hooks.keys()) if loaded else list(manifest.hooks)
        active_tools = sorted(set(manifest.tools) | set(loaded.context.tools if loaded else ()))
        return {
            "id": manifest.id,
            "key": manifest.id,
            "name": manifest.name,
            "title": manifest.name,
            "version": manifest.version,
            "description": manifest.description,
            "author": manifest.author,
            "category": manifest.category,
            "tags": list(manifest.tags),
            "entry": manifest.entry,
            "source": (db_row or {}).get("source", "catalog" if manifest.id in _CATALOG_BY_ID else "local"),
            "installed": True,
            "enabled": enabled,
            "loaded": loaded is not None,
            "owner_page": WORKFLOWS[manifest.id].owner_page if loaded and manifest.id in WORKFLOWS else "",
            "healthy": healthy,
            "error": error,
            "hooks": active_hooks,
            "tools": active_tools,
            "slots": list(loaded.context.slots) if loaded else [],
            "config": config,
            "settings_schema": self._schema_with_values(manifest, config),
            "installed_at": (db_row or {}).get("installed_at", ""),
            "updated_at": (db_row or {}).get("updated_at", ""),
        }

    def list_installed(self) -> list[dict[str, Any]]:
        manifests, manifest_errors = self._discover_manifests()
        db_rows = self._db_rows()
        items = [self._describe_installed(m, db_rows.get(pid)) for pid, m in sorted(manifests.items())]
        for pid, err in sorted(manifest_errors.items()):
            items.append(
                {
                    "id": pid,
                    "key": pid,
                    "name": pid,
                    "title": pid,
                    "version": "unknown",
                    "description": "Invalid plugin manifest.",
                    "author": "Local",
                    "category": "general",
                    "tags": [],
                    "entry": None,
                    "source": "local",
                    "installed": True,
                    "enabled": False,
                    "loaded": False,
                    "healthy": False,
                    "error": err,
                    "hooks": [],
                    "tools": [],
                    "config": {},
                    "settings_schema": [],
                    "installed_at": "",
                    "updated_at": "",
                }
            )
        return items

    @_serialized
    def close_workflows(self) -> None:
        """Revoke runtime capabilities while preserving the owner's installation and settings."""
        for pid in WORKFLOWS:
            if pid in self._loaded:
                self._unload_plugin(pid)
        self.stop_avatar = None
        self._tool_host = None

    @_serialized
    def attach_tools(self, host: Any) -> None:
        """Attach only active packs after Gateway registries and policy are ready."""
        self._tool_host = host
        for key, plugin in list(self._loaded.items()):
            pack = plugin.context.services.get("workflow")
            if pack is not None:
                try:
                    pack.attach(host)
                except Exception as exc:
                    logger.debug("Workflow tool attachment failed for %s", key, exc_info=True)
                    self._unload_plugin(key)
                    self._health[key] = (False, str(exc))

    def service(self, plugin_id: str, name: str) -> Any | None:
        loaded = self._loaded.get(plugin_id)
        return loaded.context.services.get(name) if loaded else None

    def get_plugin(self, plugin_id: str) -> dict[str, Any]:
        manifests, _ = self._discover_manifests()
        if plugin_id not in manifests:
            raise KeyError(plugin_id)
        db_rows = self._db_rows()
        return self._describe_installed(manifests[plugin_id], db_rows.get(plugin_id))

    def list_catalog(self, *, query: str | None = None, category: str | None = None) -> list[dict[str, Any]]:
        manifests, _ = self._discover_manifests()
        db_rows = self._db_rows()
        q = (query or "").strip().lower()
        cat = (category or "").strip().lower()
        entries: list[dict[str, Any]] = []
        for item in BUILTIN_CATALOG:
            m = item.manifest
            if cat and m.category.lower() != cat:
                continue
            if q:
                haystack = " ".join([m.id, m.name, m.description, m.category, *m.tags]).lower()
                if q not in haystack:
                    continue
            installed = m.id in manifests
            db_row = db_rows.get(m.id)
            enabled = bool(db_row["enabled"]) if (installed and db_row) else False
            loaded = m.id in self._loaded
            healthy, error = self._health.get(m.id, (None, "")) if enabled else (None, "")
            entries.append(
                {
                    "id": m.id,
                    "name": m.name,
                    "label": m.name,
                    "version": m.version,
                    "description": m.description,
                    "author": m.author,
                    "category": m.category,
                    "tags": list(m.tags),
                    "hooks": list(m.hooks),
                    "tools": list(m.tools),
                    "installed": installed,
                    "installable": not installed,
                    "enabled": enabled,
                    "loaded": loaded,
                    "healthy": healthy,
                    "error": error,
                    "source": "catalog",
                }
            )
        return entries

    @_serialized
    def install(self, plugin_id: str) -> dict[str, Any]:
        if plugin_id not in _CATALOG_BY_ID:
            raise KeyError(plugin_id)
        plugin_dir = self._safe_plugin_dir(plugin_id)
        if plugin_dir.exists():
            raise FileExistsError(f"Plugin {plugin_id!r} is already installed.")
        catalog_item = _CATALOG_BY_ID[plugin_id]
        m = catalog_item.manifest
        source = catalog_item.entry_source
        if catalog_item.bundled_module:
            module_path = Path(__file__).parent / "market_plugins" / f"{catalog_item.bundled_module}.py"
            source = module_path.read_text(encoding="utf-8")
        self._plugins_dir.mkdir(parents=True, exist_ok=True)
        plugin_dir.mkdir(parents=False, exist_ok=False)
        manifest_payload = {
            "id": m.id,
            "name": m.name,
            "version": m.version,
            "description": m.description,
            "author": m.author,
            "category": m.category,
            "entry": m.entry,
            "hooks": list(m.hooks),
            "tools": list(m.tools),
            "tags": list(m.tags),
            "settings_schema": list(m.settings_schema),
        }
        (plugin_dir / "plugin.json").write_text(json.dumps(manifest_payload, indent=2) + "\n", encoding="utf-8")
        if m.entry:
            (plugin_dir / m.entry).write_text(source, encoding="utf-8")
        now = _utc_now()
        with self._store._connect() as conn:
            conn.execute(
                """
                INSERT INTO gateway_plugins (id, enabled, config_json, source, installed_at, updated_at)
                VALUES (?, 0, '{}', 'catalog', ?, ?)
                ON CONFLICT(id) DO UPDATE SET enabled = 0, source = 'catalog', updated_at = excluded.updated_at
                """,
                (m.id, now, now),
            )
        return self.get_plugin(m.id)

    @_serialized
    def uninstall(self, plugin_id: str) -> dict[str, Any]:
        plugin_dir = self._safe_plugin_dir(plugin_id)
        manifests, _ = self._discover_manifests()
        if plugin_id not in manifests and not plugin_dir.exists():
            raise KeyError(plugin_id)
        self._unload_plugin(plugin_id)
        self._health.pop(plugin_id, None)
        with self._store._connect() as conn:
            conn.execute("DELETE FROM gateway_plugins WHERE id = ?", (plugin_id,))
        if plugin_dir.exists() and not plugin_dir.is_symlink():
            shutil.rmtree(plugin_dir)
        return {"id": plugin_id, "uninstalled": True}

    @_serialized
    def set_enabled(self, plugin_id: str, enabled: bool) -> dict[str, Any]:
        manifests, _ = self._discover_manifests()
        if plugin_id not in manifests:
            raise KeyError(plugin_id)
        manifest = manifests[plugin_id]
        db_rows = self._db_rows()
        existing = db_rows.get(plugin_id)
        stored_cfg = existing["config"] if existing else {}
        source = existing["source"] if existing else ("catalog" if plugin_id in _CATALOG_BY_ID else "local")
        now = _utc_now()
        with self._store._connect() as conn:
            conn.execute(
                """
                INSERT INTO gateway_plugins (id, enabled, config_json, source, installed_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET enabled = excluded.enabled, updated_at = excluded.updated_at
                """,
                (plugin_id, 1 if enabled else 0, json.dumps(stored_cfg), source, now, now),
            )
        if enabled:
            loaded = self._load_plugin(manifest, self._effective_config(manifest, stored_cfg))
            catalog_entry = _CATALOG_BY_ID.get(plugin_id)
            if not loaded and catalog_entry and catalog_entry.bundled_module:
                # The Settings button must not report a broken bundled add-on as enabled.
                with self._store._connect() as conn:
                    conn.execute("UPDATE gateway_plugins SET enabled = 0 WHERE id = ?", (plugin_id,))
                raise ValueError(self._health[plugin_id][1] or "Plugin failed to load.")
        else:
            self._unload_plugin(plugin_id)
            self._health.pop(plugin_id, None)
        return self.get_plugin(plugin_id)

    @_serialized
    def reload(self, plugin_id: str) -> dict[str, Any]:
        manifests, _ = self._discover_manifests()
        if plugin_id not in manifests:
            raise KeyError(plugin_id)
        db_row = self._db_rows().get(plugin_id)
        if not db_row or not db_row["enabled"]:
            raise ValueError("Plugin must be enabled before reloading.")
        self._load_plugin(manifests[plugin_id], self._effective_config(manifests[plugin_id], db_row["config"]))
        return self.get_plugin(plugin_id)

    @_serialized
    def update_settings(self, plugin_id: str, values: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(values, dict) or not values:
            raise ValueError("values must be a non-empty object")
        manifests, _ = self._discover_manifests()
        if plugin_id not in manifests:
            raise KeyError(plugin_id)
        manifest = manifests[plugin_id]
        schema_by_key = {f["key"]: f for f in manifest.settings_schema}
        validated: dict[str, Any] = {}
        for k, v in values.items():
            if not isinstance(k, str) or SENSITIVE_KEY_RE.search(k):
                raise ValueError(f"Setting key not allowed: {k!r}")
            if k not in schema_by_key:
                raise ValueError(f"Unknown setting key: {k!r}")
            validated[k] = _validate_setting_value(schema_by_key[k], v)
        db_rows = self._db_rows()
        existing = db_rows.get(plugin_id)
        merged = dict(existing["config"]) if existing else {}
        merged.update(validated)
        enabled = existing["enabled"] if existing else False
        source = existing["source"] if existing else ("catalog" if plugin_id in _CATALOG_BY_ID else "local")
        now = _utc_now()
        with self._store._connect() as conn:
            conn.execute(
                """
                INSERT INTO gateway_plugins (id, enabled, config_json, source, installed_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET config_json = excluded.config_json, updated_at = excluded.updated_at
                """,
                (plugin_id, 1 if enabled else 0, json.dumps(merged), source, now, now),
            )
        effective = self._effective_config(manifest, merged)
        loaded = self._loaded.get(plugin_id)
        if loaded is not None:
            loaded.context.config = dict(effective)
            for cb in loaded.context.hooks.get("on_config_change", ()):
                try:
                    cb(dict(effective))
                except Exception as exc:
                    logger.debug("handled exception in plugin_runtime", exc_info=True)
                    self._health[plugin_id] = (False, str(exc))
                    logger.warning("Plugin %s on_config_change failed: %s", plugin_id, exc)
        return self.get_plugin(plugin_id)

    def dispatch_hook(self, hook_name: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        if hook_name not in _SUPPORTED_HOOK_SET:
            raise ValueError(f"Unsupported hook: {hook_name!r}")
        body = dict(payload) if isinstance(payload, dict) else {}
        results: list[dict[str, Any]] = []
        for pid, loaded in sorted(self._loaded.items()):
            callbacks = loaded.context.hooks.get(hook_name)
            if not callbacks:
                continue
            for cb in callbacks:
                try:
                    output = cb(dict(body))
                    results.append({"plugin_id": pid, "ok": True, "output": output})
                except Exception as exc:
                    logger.debug("handled exception in plugin_runtime", exc_info=True)
                    self._health[pid] = (False, str(exc))
                    results.append({"plugin_id": pid, "ok": False, "error": str(exc)})
        return {"hook": hook_name, "invoked": len(results), "results": results}

    def settings_snapshot(self, *, profile: str = "default") -> dict[str, Any]:
        if profile != "default":
            raise ValueError("Unsupported plugin profile.")
        return {
            "plugins": self.list_installed(),
            "profile": "default",
            "profiles": ["default"],
        }



__all__ = [
"ALLOWED_SETTING_TYPES", "BUILTIN_CATALOG", "CatalogPlugin", "PluginContext", "PluginManifest", "PluginRuntime", "check_plugin_allowed", "SENSITIVE_KEY_RE", "SLUG_RE", "SUPPORTED_HOOKS", "register_plugin_routes"]
