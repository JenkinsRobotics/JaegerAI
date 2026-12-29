"""Gated install, update, and remove lifecycle flows for curated Jaeger plugins."""

from __future__ import annotations

import json
import shutil
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from .plugin_catalog import (
    PluginCatalog,
    PluginCatalogError,
    PluginCatalogGate,
    PluginGateDecision,
    validate_plugin_id,
)

_STATE_FILE = ".catalog-state.json"


class PluginAlreadyInstalledError(PluginCatalogError):
    """Raised when attempting to install a plugin that is already installed."""

    code: str = "already_installed"


class PluginNotInstalledError(PluginCatalogError):
    """Raised when attempting to update or remove a plugin that is not installed."""

    code: str = "not_installed"


@dataclass(frozen=True)
class InstalledPluginRecord:
    """Persistent metadata record for an installed, hash-verified plugin."""

    id: str
    version: str
    sha256: str
    license: str
    source: str
    installed_path: str
    installed_at: str
    updated_at: str


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _copy_plugin_tree(src: Path, dst: Path) -> None:
    """Copy a verified plugin bundle without copying symlinks or bytecode."""
    shutil.copytree(
        src,
        dst,
        symlinks=False,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store", ".git"),
    )


class PluginLifecycleManager:
    """Manages install, update, remove, and re-verification against a PluginCatalog."""

    def __init__(self, catalog: PluginCatalog, plugins_dir: Path) -> None:
        self._catalog = catalog
        self._plugins_dir = Path(plugins_dir)
        self._gate = PluginCatalogGate(catalog)

    @property
    def plugins_dir(self) -> Path:
        return self._plugins_dir

    @property
    def gate(self) -> PluginCatalogGate:
        return self._gate

    def _state_path(self) -> Path:
        return self._plugins_dir / _STATE_FILE

    def _load_state(self) -> dict[str, dict[str, str]]:
        path = self._state_path()
        if not path.is_file():
            return {}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise PluginCatalogError(f"Corrupt plugin state file {path}: {exc}") from exc
        return raw if isinstance(raw, dict) else {}

    def _save_state(self, state: dict[str, dict[str, str]]) -> None:
        self._plugins_dir.mkdir(parents=True, exist_ok=True)
        path = self._state_path()
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        tmp.replace(path)

    def _safe_target_dir(self, plugin_id: str) -> Path:
        pid = validate_plugin_id(plugin_id)
        target = (self._plugins_dir / pid).resolve()
        base = self._plugins_dir.resolve()
        if not target.is_relative_to(base) or target == base:
            raise PluginCatalogError(f"Unsafe plugin target path for {pid!r}")
        return target

    def list_installed(self) -> tuple[InstalledPluginRecord, ...]:
        """Return all installed plugin records sorted by ID."""
        state = self._load_state()
        return tuple(
            InstalledPluginRecord(**state[pid])
            for pid in sorted(state)
        )

    def install(self, plugin_id: str, source_dir: Path) -> InstalledPluginRecord:
        """Gate and install a curated plugin into plugins_dir."""
        pid = validate_plugin_id(plugin_id)
        entry = self._gate.authorize_load(pid, Path(source_dir))
        self._plugins_dir.mkdir(parents=True, exist_ok=True)
        target = self._safe_target_dir(pid)
        if target.exists():
            raise PluginAlreadyInstalledError(f"Plugin {pid!r} is already installed at {target}")

        staging = self._plugins_dir / f".stage-install-{pid}"
        if staging.exists():
            shutil.rmtree(staging)
        try:
            _copy_plugin_tree(Path(source_dir), staging)
            self._gate.authorize_load(pid, staging)
            staging.rename(target)
        except (OSError, PluginCatalogError):
            if staging.exists():
                shutil.rmtree(staging)
            raise

        now = _utc_now()
        record = InstalledPluginRecord(
            id=entry.id,
            version=entry.version,
            sha256=entry.sha256,
            license=entry.license,
            source=entry.source,
            installed_path=str(target),
            installed_at=now,
            updated_at=now,
        )
        state = self._load_state()
        state[pid] = asdict(record)
        self._save_state(state)
        return record

    def update(
        self,
        plugin_id: str,
        source_dir: Path,
        *,
        catalog: PluginCatalog | None = None,
    ) -> InstalledPluginRecord:
        """Verify and atomically update an installed plugin to a new catalog pin."""
        pid = validate_plugin_id(plugin_id)
        state = self._load_state()
        target = self._safe_target_dir(pid)
        if pid not in state or not target.is_dir():
            raise PluginNotInstalledError(f"Plugin {pid!r} is not installed")

        active_catalog = catalog if catalog is not None else self._catalog
        gate = PluginCatalogGate(active_catalog)
        entry = gate.authorize_load(pid, Path(source_dir))
        prev = state[pid]
        if prev.get("version") == entry.version and prev.get("sha256") == entry.sha256:
            raise PluginCatalogError(
                f"Plugin {pid!r} is already at pinned version {entry.version} ({entry.sha256[:12]})"
            )

        staging = self._plugins_dir / f".stage-update-{pid}"
        backup = self._plugins_dir / f".backup-update-{pid}"
        for tmp_dir in (staging, backup):
            if tmp_dir.exists():
                shutil.rmtree(tmp_dir)
        try:
            _copy_plugin_tree(Path(source_dir), staging)
            gate.authorize_load(pid, staging)
            target.rename(backup)
            try:
                staging.rename(target)
            except OSError:
                backup.rename(target)
                raise
            shutil.rmtree(backup)
        except (OSError, PluginCatalogError):
            if staging.exists():
                shutil.rmtree(staging)
            raise

        if catalog is not None:
            self._catalog = catalog
            self._gate = gate

        now = _utc_now()
        record = InstalledPluginRecord(
            id=entry.id,
            version=entry.version,
            sha256=entry.sha256,
            license=entry.license,
            source=entry.source,
            installed_path=str(target),
            installed_at=prev.get("installed_at", now),
            updated_at=now,
        )
        state[pid] = asdict(record)
        self._save_state(state)
        return record

    def remove(self, plugin_id: str) -> dict[str, object]:
        """Cleanly remove an installed plugin directory and its state record."""
        pid = validate_plugin_id(plugin_id)
        state = self._load_state()
        target = self._safe_target_dir(pid)
        if pid not in state and not target.exists():
            raise PluginNotInstalledError(f"Plugin {pid!r} is not installed")
        if target.is_symlink():
            raise PluginCatalogError(f"Refusing to remove symlinked plugin directory: {target}")
        if target.exists():
            shutil.rmtree(target)
        state.pop(pid, None)
        self._save_state(state)
        return {"id": pid, "removed": True}

    def verify_installed(self, plugin_id: str) -> PluginGateDecision:
        """Re-verify an installed plugin on disk against the active catalog pin."""
        pid = validate_plugin_id(plugin_id)
        target = self._safe_target_dir(pid)
        if not target.is_dir():
            return PluginGateDecision(False, pid, "not_installed", f"Plugin {pid!r} is not installed")
        return self._gate.verify_directory(pid, target)


__all__ = [
    "InstalledPluginRecord",
    "PluginAlreadyInstalledError",
    "PluginLifecycleManager",
    "PluginNotInstalledError",
]
