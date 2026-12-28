"""Feature-flagged Gateway adapter for evidence-backed module status (`jaeger-status`).

Gated behind ``JAEGER_MODULE_STATUS_ENABLED`` (default OFF). When disabled, no
SQLite ledger is created, no event bus subscriptions are attached, and no
``module_status`` agent tool is registered.
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from jaeger_cognition import CapabilityGapDetector
from jaeger_contracts import EventEnvelope
from jaeger_loop.toolsets import get_default_status_filter, set_default_status_filter
from jaeger_status import (
    EvidenceLedger,
    ModuleGraph,
    ModuleStatusService,
    StatusEventIngestor,
)

from ..module_manager import is_package_installed

logger = logging.getLogger(__name__)

MODULE_STATUS_FLAG = "JAEGER_MODULE_STATUS_ENABLED"

_TRUTHY_VALUES = frozenset({"1", "true", "yes", "on"})

TOGGLE_TO_PACKAGES: dict[str, tuple[str, ...]] = {
    "finance_life": ("jaeger-finance", "jaeger-shopping", "jaeger-travel"),
    "live_vision": ("jaeger-vision",),
    "worldview": ("jaeger-worldview",),
    "avatar": ("jaeger-avatar",),
    "droid": ("jaeger-droid", "jaeger-hardware"),
    "wake_word": ("jaeger-wake",),
    "realtime_voice": ("jaeger-realtime",),
    "youtube": ("jaeger-youtube",),
    "youtube_studio": ("jaeger-youtube",),
    "minecraft": ("jaeger-embodiment-minecraft",),
}


def is_module_status_enabled() -> bool:
    """Return True only when JAEGER_MODULE_STATUS_ENABLED is explicitly truthy."""
    raw = os.environ.get(MODULE_STATUS_FLAG, "").strip().lower()
    return raw in _TRUTHY_VALUES


def _resolve_repo_root(rt: Any, explicit: Path | None = None) -> Path | None:
    if explicit is not None:
        return Path(explicit).expanduser().resolve()
    candidate = getattr(rt, "_runtime_source_root", None)
    if isinstance(candidate, (str, Path)):
        resolved = Path(candidate).expanduser().resolve()
        if (resolved / "packages").is_dir():
            return resolved
    return None


class GatewayModuleStatusAdapter:
    """Gateway wiring for ``ModuleGraph``, ``EvidenceLedger``, ``ModuleStatusService``, and ``StatusEventIngestor``."""

    def __init__(
        self,
        rt: Any,
        *,
        repo_root: Path | None = None,
        state_dir: Path | None = None,
        commit_sha: str | None = None,
    ) -> None:
        self._rt = rt
        resolved_state_dir = (
            Path(state_dir).expanduser()
            if state_dir is not None
            else Path(getattr(rt, "state_dir")).expanduser()
        )
        resolved_state_dir.mkdir(parents=True, exist_ok=True)
        self._repo_root = _resolve_repo_root(rt, repo_root)
        resolved_commit = (
            str(commit_sha)
            if commit_sha is not None
            else str(getattr(rt, "_boot_git_commit", "") or "")
        )

        self.db_path: Path = resolved_state_dir / "module_status.sqlite3"
        self.graph: ModuleGraph = ModuleGraph.from_repo(self._repo_root)
        self.ledger: EvidenceLedger = EvidenceLedger(self.db_path)
        self.service: ModuleStatusService = ModuleStatusService(
            graph=self.graph,
            ledger=self.ledger,
            disabled_modules_provider=self._disabled_modules,
            not_installed_modules_provider=self._not_installed_modules,
        )
        self.ingestor: StatusEventIngestor = StatusEventIngestor(
            graph=self.graph,
            ledger=self.ledger,
            commit_sha=resolved_commit,
            default_producer="jaeger-gateway",
        )
        self._unsubscribers: list[Callable[[], None]] = []

    def _not_installed_modules(self) -> frozenset[str]:
        missing: list[str] = []
        for node in self.graph.list_nodes():
            try:
                installed = is_package_installed(node.name, repo_root=self._repo_root)
            except OSError:
                installed = bool(
                    self._repo_root is not None and (self._repo_root / node.folder).is_dir()
                )
            if not installed:
                missing.append(node.name)
        return frozenset(missing)

    def _disabled_modules(self) -> frozenset[str]:
        modules_reg = getattr(self._rt, "modules", None)
        if modules_reg is None:
            return frozenset()
        is_enabled_fn = getattr(modules_reg, "is_enabled", None)
        if not callable(is_enabled_fn):
            return frozenset()
        disabled: set[str] = set()
        for toggle_id, packages in TOGGLE_TO_PACKAGES.items():
            try:
                enabled = bool(is_enabled_fn(toggle_id))
            except KeyError:
                logger.debug("Module toggle %r not registered; skipping", toggle_id, exc_info=True)
                continue
            if not enabled:
                disabled.update(packages)
        return frozenset(disabled)

    def attach_event_buses(self, rt: Any) -> None:
        """Attach ``StatusEventIngestor`` to ``rt.events`` and ``rt.global_bus`` without background threads."""
        events = getattr(rt, "events", None)
        if events is not None and callable(getattr(events, "subscribe", None)):
            unsub = self.ingestor.attach(events, bus_id="loop")
            if callable(unsub):
                self._unsubscribers.append(unsub)

        global_bus = getattr(rt, "global_bus", None)
        if global_bus is None:
            return

        def _on_global_event(rec: Any) -> None:
            try:
                if isinstance(rec, EventEnvelope):
                    envelope = rec
                elif isinstance(rec, Mapping):
                    event_type = str(rec.get("event") or rec.get("event_type") or "")
                    raw_payload = rec.get("payload")
                    payload = dict(raw_payload) if isinstance(raw_payload, Mapping) else {}
                    seq_raw = rec.get("seq", rec.get("rev", 0))
                    seq = int(seq_raw) if isinstance(seq_raw, (int, float)) else 0
                    ts_raw = rec.get("timestamp")
                    timestamp = float(ts_raw) if isinstance(ts_raw, (int, float)) else time.time()
                    session_id = str(payload.get("session_id") or rec.get("session_id") or "global")
                    envelope = EventEnvelope(
                        seq=seq,
                        event_type=event_type,
                        payload=payload,
                        session_id=session_id,
                        timestamp=timestamp,
                    )
                else:
                    return
                self.ingestor.ingest_envelope(envelope, bus_id="global")
            except Exception:  # noqa: BLE001
                logger.debug("GlobalEventBus status ingestion failed", exc_info=True)

        on_event_fn = getattr(global_bus, "on_event", None)
        if callable(on_event_fn):
            unsub = on_event_fn("*", _on_global_event)
            if callable(unsub):
                self._unsubscribers.append(unsub)
            return

        subscribe_fn = getattr(global_bus, "subscribe", None)
        if callable(subscribe_fn):
            try:
                unsub = subscribe_fn("*", _on_global_event)
            except TypeError:
                unsub = None
            if callable(unsub):
                self._unsubscribers.append(unsub)

    def learning_gap_proposals(self) -> list[dict[str, Any]]:
        """Return proposal-only capability gap suggestions derived from module status gaps."""
        gaps = self.service.learning_gaps()
        proposals = CapabilityGapDetector().detect_from_status_gaps(gaps)
        return [proposal.to_dict() for proposal in proposals]

    def repair_recommendations(self) -> list[dict[str, Any]]:
        """Return advisory-only repair priority recommendations."""
        return [priority.to_dict() for priority in self.service.repair_priorities()]

    def close(self) -> None:
        """Unsubscribe all bus listeners, clear toolset status filter, and close the SQLite evidence ledger."""
        if get_default_status_filter() is self.service:
            set_default_status_filter(None)
        unsubs = list(self._unsubscribers)
        self._unsubscribers.clear()
        for unsub in unsubs:
            try:
                unsub()
            except Exception:  # noqa: BLE001
                logger.debug("Module status unsubscribe failed", exc_info=True)
        self.ledger.close()


def init_module_status_adapter(rt: Any) -> GatewayModuleStatusAdapter | None:
    """Initialize and attach ``GatewayModuleStatusAdapter`` when ``JAEGER_MODULE_STATUS_ENABLED`` is ON."""
    if not is_module_status_enabled():
        rt.module_status = None
        return None
    adapter = GatewayModuleStatusAdapter(rt)
    adapter.attach_event_buses(rt)
    set_default_status_filter(adapter.service)
    rt.module_status = adapter
    return adapter


__all__ = [
    "GatewayModuleStatusAdapter",
    "MODULE_STATUS_FLAG",
    "TOGGLE_TO_PACKAGES",
    "init_module_status_adapter",
    "is_module_status_enabled",
]
