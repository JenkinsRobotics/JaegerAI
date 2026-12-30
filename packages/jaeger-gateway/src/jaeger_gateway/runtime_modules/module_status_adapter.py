"""Feature-flagged Gateway adapter for evidence-backed module status (jaeger-status).

Gated behind JAEGER_MODULE_STATUS_ENABLED (default OFF). When disabled, no
SQLite ledger is created, no event bus subscriptions are attached, and no
module_status agent tool is registered.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from jaeger_contracts import EventEnvelope

from ..module_manager import is_package_installed

logger = logging.getLogger(__name__)

MODULE_STATUS_FLAG = "JAEGER_MODULE_STATUS_ENABLED"

_TRUTHY_VALUES = frozenset({"1", "true", "yes", "on"})

# Every key here must exist in jaeger_gateway.modules.MODULE_SPECS (D9).
TOGGLE_TO_PACKAGES: dict[str, tuple[str, ...]] = {
    "finance_life": ("jaeger-finance", "jaeger-shopping", "jaeger-travel"),
    "live_vision": ("jaeger-vision",),
    "worldview": ("jaeger-worldview",),
    "people_recognition": ("jaeger-droid",),
    "watch_with_me": ("jaeger-droid",),
    "camera_gimbal": ("jaeger-hardware",),
    "headlights": ("jaeger-hardware",),
    "voice_duplex": ("jaeger-realtime", "jaeger-wake"),
    "youtube_studio": ("jaeger-youtube",),
    "minecraft": ("jaeger-embodiment-minecraft",),
    "browser_devtools": ("jaeger-browser",),
}

_EXPLICIT_TOOL_MODULE_OVERRIDES: dict[str, str] = {
    "browser_gotchas": "jaeger-tools",
    "browser_verify_local": "jaeger-tools",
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


def _normalize_source_to_package(source: str, known_modules: set[str]) -> str:
    raw = str(source or "").strip()
    if not raw:
        return ""
    candidate = raw.replace("_", "-").lower()
    if candidate in known_modules:
        return candidate
    if not candidate.startswith("jaeger-"):
        prefixed = f"jaeger-{candidate}"
        if prefixed in known_modules:
            return prefixed
    return ""


def _collect_path_items(val: Any, out: list[str]) -> None:
    if not isinstance(val, (list, tuple)):
        return
    for item in val:
        if isinstance(item, str) and item.strip():
            out.append(item.strip())
        elif isinstance(item, Mapping):
            p = item.get("path") or item.get("file")
            if isinstance(p, str) and p.strip():
                out.append(p.strip())


def _extract_paths_from_obj(obj: Any) -> list[str]:
    paths: list[str] = []
    if obj is None:
        return paths
    list_keys = ("paths", "touched_files", "changed_files", "files", "artifacts", "deliverables")
    scalar_keys = ("path", "file", "artifact_path", "workspace")
    if isinstance(obj, Mapping):
        for key in list_keys:
            _collect_path_items(obj.get(key), paths)
        for key in scalar_keys:
            val = obj.get(key)
            if isinstance(val, str) and val.strip():
                paths.append(val.strip())
        return paths
    for attr in list_keys:
        _collect_path_items(getattr(obj, attr, None), paths)
    for attr in scalar_keys:
        val = getattr(obj, attr, None)
        if isinstance(val, str) and val.strip():
            paths.append(val.strip())
    return paths



def _nested_attr(obj: Any, name: str) -> Any:
    if obj is None:
        return None
    if isinstance(obj, Mapping):
        return obj.get(name)
    return getattr(obj, name, None)


def _extract_paths_including_completion(obj: Any) -> list[str]:
    """Collect path fields, including nested completion artifacts/deliverables."""
    paths = _extract_paths_from_obj(obj)
    completion = _nested_attr(obj, "completion")
    if completion is not None:
        paths.extend(_extract_paths_from_obj(completion))
    evidence = _nested_attr(obj, "evidence")
    if evidence is not None and evidence is not obj:
        paths.extend(_extract_paths_from_obj(evidence))
        nested = _nested_attr(evidence, "completion")
        if nested is not None:
            paths.extend(_extract_paths_from_obj(nested))
    return paths


class GatewayModuleStatusAdapter:
    """Gateway wiring for ModuleGraph, EvidenceLedger, ModuleStatusService, and StatusEventIngestor."""

    def __init__(
        self,
        rt: Any,
        *,
        repo_root: Path | None = None,
        state_dir: Path | None = None,
        commit_sha: str | None = None,
    ) -> None:
        from jaeger_status import (
            EvidenceLedger,
            ModuleGraph,
            ModuleStatusService,
            StatusEventIngestor,
        )

        self._rt = rt
        resolved_state_dir = (
            Path(state_dir).expanduser()
            if state_dir is not None
            else Path(getattr(rt, "state_dir")).expanduser()
        )
        resolved_state_dir.mkdir(parents=True, exist_ok=True)
        self._state_dir: Path = resolved_state_dir
        self._repo_root = _resolve_repo_root(rt, repo_root)
        resolved_commit = (
            str(commit_sha)
            if commit_sha is not None
            else str(getattr(rt, "_boot_git_commit", "") or "")
        )

        self.db_path: Path = resolved_state_dir / "module_status.sqlite3"
        self.graph: ModuleGraph = ModuleGraph.from_repo(self._repo_root)
        self._known_modules: set[str] = set(self.graph.module_names())
        self.ledger: EvidenceLedger = EvidenceLedger(self.db_path)
        self.service: ModuleStatusService = ModuleStatusService(
            graph=self.graph,
            ledger=self.ledger,
            disabled_modules_provider=self._disabled_modules,
            not_installed_modules_provider=self._not_installed_modules,
            tool_module_map_provider=self._tool_module_map,
        )
        self.ingestor: StatusEventIngestor = StatusEventIngestor(
            graph=self.graph,
            ledger=self.ledger,
            commit_sha=resolved_commit,
            default_producer="jaeger-gateway",
            envelope_translator=self._translate_runtime_envelope,
            verify_receipt_refs=True,
        )
        self._unsubscribers: list[Callable[[], None]] = []

    def _tool_module_map(self) -> dict[str, str]:
        mapping: dict[str, str] = dict(_EXPLICIT_TOOL_MODULE_OVERRIDES)
        tools_reg = getattr(self._rt, "tools", None)
        if tools_reg is None:
            return mapping

        specs = getattr(tools_reg, "_specs", None)
        if isinstance(specs, Mapping):
            for name, spec in specs.items():
                clean = str(name or "").strip().lower()
                if not clean or clean in _EXPLICIT_TOOL_MODULE_OVERRIDES:
                    continue
                pkg = _normalize_source_to_package(
                    str(getattr(spec, "source", "") or ""), self._known_modules
                )
                if pkg:
                    mapping[clean] = pkg
            return mapping

        list_fn = getattr(tools_reg, "list_tools", None)
        if callable(list_fn):
            try:
                for entry in list_fn() or ():
                    if not isinstance(entry, Mapping):
                        continue
                    clean = str(entry.get("name") or "").strip().lower()
                    if not clean or clean in _EXPLICIT_TOOL_MODULE_OVERRIDES:
                        continue
                    pkg = _normalize_source_to_package(
                        str(entry.get("source") or ""), self._known_modules
                    )
                    if pkg:
                        mapping[clean] = pkg
            except Exception:  # noqa: BLE001
                logger.debug("Failed reading tool sources from rt.tools", exc_info=True)
        return mapping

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
                logger.warning("Module toggle %r not registered in MODULE_SPECS; skipping", toggle_id)
                continue
            if not enabled:
                disabled.update(packages)
        return frozenset(disabled)

    def _lookup_assignment(self, *, assignment_id: str = "", agent_id: str = "") -> Any:
        assignments = getattr(self._rt, "assignments", None)
        if assignments is None:
            return None
        if assignment_id:
            for meth_name in ("get", "get_assignment"):
                fn = getattr(assignments, meth_name, None)
                if callable(fn):
                    try:
                        rec = fn(assignment_id)
                        if rec is not None:
                            return rec
                    except Exception:  # noqa: BLE001
                        logger.debug("Assignment lookup by id failed", exc_info=True)
        if agent_id:
            for meth_name in ("get_by_agent_id", "find_by_agent_id"):
                fn = getattr(assignments, meth_name, None)
                if callable(fn):
                    try:
                        rec = fn(agent_id)
                        if rec is not None:
                            return rec
                    except Exception:  # noqa: BLE001
                        logger.debug("Assignment lookup by agent_id failed", exc_info=True)
            for meth_name in ("list_assignments", "list_all", "all"):
                fn = getattr(assignments, meth_name, None)
                if callable(fn):
                    try:
                        for rec in fn() or ():
                            rec_agent = (
                                rec.get("agent_id")
                                if isinstance(rec, Mapping)
                                else getattr(rec, "agent_id", None)
                            )
                            if str(rec_agent or "") == agent_id:
                                return rec
                    except Exception:  # noqa: BLE001
                        logger.debug("Assignment scan by agent_id failed", exc_info=True)
        return None

    def _lookup_board_item(self, item_id: str) -> Any:
        if not item_id:
            return None
        for attr in ("task_board", "board"):
            board = getattr(self._rt, attr, None)
            if board is None:
                continue
            for meth_name in ("get_item", "get"):
                fn = getattr(board, meth_name, None)
                if callable(fn):
                    try:
                        item = fn(item_id)
                        if item is not None:
                            return item
                    except Exception:  # noqa: BLE001
                        logger.debug("Task board lookup failed for %s", item_id, exc_info=True)
        return None

    def _translate_runtime_envelope(self, envelope: EventEnvelope) -> EventEnvelope:
        """Translate real runtime event payloads into the status ingestor contract (D1)."""
        payload = dict(envelope.payload) if isinstance(envelope.payload, Mapping) else {}
        ev_type = envelope.event_type

        if ev_type in ("subagent.completed", "subagent.failed"):
            agent_id = str(payload.get("agent_id") or "").strip()
            assignment_id = str(payload.get("assignment_id") or "").strip()
            rec = self._lookup_assignment(assignment_id=assignment_id, agent_id=agent_id)
            if rec is not None:
                ev_obj = rec.get("evidence") if isinstance(rec, Mapping) else getattr(rec, "evidence", None)
                ver = (
                    ev_obj.get("verification")
                    if isinstance(ev_obj, Mapping)
                    else getattr(ev_obj, "verification", None)
                )
                if isinstance(ver, Mapping) and ver and "verification" not in payload:
                    payload["verification"] = dict(ver)
                paths = _extract_paths_from_obj(rec) + _extract_paths_from_obj(ev_obj)
                if isinstance(ver, Mapping):
                    paths.extend(_extract_paths_from_obj(ver))
                if paths:
                    existing = list(payload.get("paths") or ())
                    payload["paths"] = list(dict.fromkeys([*existing, *paths]))
            if "outcome" not in payload and ev_type == "subagent.failed":
                payload["outcome"] = "fail"
            elif "outcome" not in payload and payload.get("verdict"):
                payload["outcome"] = payload["verdict"]
            return EventEnvelope(
                seq=envelope.seq,
                event_type=ev_type,
                payload=payload,
                session_id=envelope.session_id,
                timestamp=envelope.timestamp,
                trace_id=envelope.trace_id,
                span_id=envelope.span_id,
                durable=envelope.durable,
            )

        if ev_type == "board.settled":
            paths = list(payload.get("paths") or ())
            ver = payload.get("verification")
            if isinstance(ver, Mapping):
                paths.extend(_extract_paths_from_obj(ver))
            item = self._lookup_board_item(str(payload.get("item_id") or "").strip())
            if item is not None:
                paths.extend(_extract_paths_including_completion(item))
            assign = self._lookup_assignment(
                assignment_id=str(payload.get("assignment_id") or "").strip()
            )
            if assign is not None:
                paths.extend(_extract_paths_including_completion(assign))
                ev_obj = _nested_attr(assign, "evidence")
                paths.extend(_extract_paths_including_completion(ev_obj))
            if paths:
                payload["paths"] = list(dict.fromkeys(paths))
            return EventEnvelope(
                seq=envelope.seq,
                event_type=ev_type,
                payload=payload,
                session_id=envelope.session_id,
                timestamp=envelope.timestamp,
                trace_id=envelope.trace_id,
                span_id=envelope.span_id,
                durable=envelope.durable,
            )

        if ev_type in ("self_repair.completed", "self_repair.rolled_back"):
            repair_id = str(payload.get("repair_id") or "").strip()
            paths = list(payload.get("paths") or ())
            if not paths and repair_id:
                candidates = []
                plan_path_raw = payload.get("plan_path")
                if isinstance(plan_path_raw, str) and plan_path_raw.strip():
                    candidates.append(Path(plan_path_raw).expanduser())
                repair_dir = self._state_dir / "self_repair"
                candidates.extend(
                    [
                        repair_dir / f"{repair_id}.plan.json",
                        repair_dir / f"{repair_id}.json",
                    ]
                )
                for cand in candidates:
                    if cand.is_file():
                        try:
                            plan_data = json.loads(cand.read_text(encoding="utf-8"))
                            paths.extend(_extract_paths_from_obj(plan_data))
                        except (OSError, ValueError):
                            logger.debug("Failed reading self-repair plan %s", cand, exc_info=True)
                        break
            if paths:
                payload["paths"] = list(dict.fromkeys(paths))
            if "outcome" not in payload and ev_type == "self_repair.completed":
                status_val = str(payload.get("status") or "").strip().lower()
                if status_val in ("", "applied", "completed", "ok", "pass"):
                    payload["outcome"] = "pass"
            return EventEnvelope(
                seq=envelope.seq,
                event_type=ev_type,
                payload=payload,
                session_id=envelope.session_id,
                timestamp=envelope.timestamp,
                trace_id=envelope.trace_id,
                span_id=envelope.span_id,
                durable=envelope.durable,
            )

        return envelope

    def ingest_on_disk_receipts(self, receipts_dir: Path | None = None) -> int:
        """Ingest on-disk readiness and per-package test receipts at startup (wiring D2 / ci D2)."""
        if receipts_dir is not None:
            candidate_dirs = [Path(receipts_dir)]
        else:
            # Installed wheels do not have a source checkout; use state/override receipts.
            candidate_dirs = (
                [self._repo_root / "docs" / "evidence" / "receipts"]
                if self._repo_root is not None else []
            )
            state_dir = getattr(self._rt, "state_dir", None)
            if state_dir is not None:
                candidate_dirs.append(Path(state_dir) / "evidence" / "receipts")
            env_dir = str(os.environ.get("JAEGER_MODULE_STATUS_RECEIPTS_DIR") or "").strip()
            if env_dir:
                candidate_dirs.append(Path(env_dir).expanduser())

        total = 0
        seen_files: set[Path] = set()
        for target_dir in candidate_dirs:
            if not target_dir.is_dir():
                continue
            for receipt_file in sorted(target_dir.glob("*.json")):
                resolved_file = receipt_file.resolve()
                if resolved_file in seen_files:
                    continue
                seen_files.add(resolved_file)
                try:
                    inserted = self.ingestor.ingest_receipt_file(receipt_file)
                    total += len(inserted)
                except Exception:  # noqa: BLE001
                    logger.debug(
                        "On-disk receipt ingestion skipped for %s",
                        receipt_file,
                        exc_info=True,
                    )
        return total
    def _global_record_to_envelope(self, rec: Any) -> EventEnvelope | None:
        if isinstance(rec, EventEnvelope):
            return rec
        if not isinstance(rec, Mapping):
            return None
        event_type = str(rec.get("event") or rec.get("event_type") or "")
        raw_payload = rec.get("payload")
        payload = dict(raw_payload) if isinstance(raw_payload, Mapping) else {}
        seq_raw = rec.get("seq", rec.get("rev", 0))
        seq = int(seq_raw) if isinstance(seq_raw, (int, float)) else 0
        ts_raw = rec.get("timestamp")
        timestamp = float(ts_raw) if isinstance(ts_raw, (int, float)) else time.time()
        session_id = str(payload.get("session_id") or rec.get("session_id") or "global")
        return EventEnvelope(
            seq=seq,
            event_type=event_type,
            payload=payload,
            session_id=session_id,
            timestamp=timestamp,
        )

    def attach_event_buses(self, rt: Any) -> None:
        """Attach StatusEventIngestor to rt.events and rt.global_bus with replay (D5)."""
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
                envelope = self._global_record_to_envelope(rec)
                if envelope is None:
                    return
                # subagent.completed/failed published on rt.events are mirrored onto
                # rt.global_bus. Ingest those bridged copies only from the loop bus.
                if envelope.event_type in ("subagent.completed", "subagent.failed"):
                    return
                self.ingestor.ingest_envelope(envelope, bus_id="global")
                if envelope.seq > 0:
                    self.ledger.set_cursor("global", "global", envelope.seq)
            except Exception:  # noqa: BLE001
                logger.debug("GlobalEventBus status ingestion failed", exc_info=True)

        recent_fn = getattr(global_bus, "recent", None)
        if callable(recent_fn):
            last_seq = self.ledger.get_cursor("global", "global")
            latest_fn = getattr(global_bus, "latest_seq", None)
            after_seq = last_seq
            if callable(latest_fn) and int(latest_fn()) < last_seq:
                after_seq = 0
            for hist_rec in recent_fn(after_seq=after_seq, limit=200):
                _on_global_event(hist_rec)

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
        from jaeger_cognition import CapabilityGapDetector

        gaps = self.service.learning_gaps()
        proposals = CapabilityGapDetector().detect_from_status_gaps(gaps, now=time.time())
        return [proposal.to_dict() for proposal in proposals]

    def repair_recommendations(self) -> list[dict[str, Any]]:
        """Return advisory-only repair priority recommendations."""
        return [priority.to_dict() for priority in self.service.repair_priorities()]

    def close(self) -> None:
        """Unsubscribe all bus listeners, clear toolset status filter, and close the SQLite ledger."""
        from jaeger_loop.toolsets import get_default_status_filter, set_default_status_filter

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
    """Initialize and attach GatewayModuleStatusAdapter when JAEGER_MODULE_STATUS_ENABLED is ON."""
    if not is_module_status_enabled():
        rt.module_status = None
        toolsets_mod = sys.modules.get("jaeger_loop.toolsets")
        if toolsets_mod is not None and callable(getattr(toolsets_mod, "set_default_status_filter", None)):
            toolsets_mod.set_default_status_filter(None)
        return None
    from jaeger_loop.toolsets import set_default_status_filter

    adapter = GatewayModuleStatusAdapter(rt)
    adapter.ingest_on_disk_receipts()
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
