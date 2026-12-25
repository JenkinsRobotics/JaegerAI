"""Gateway-owned per-session Worldview domain service with honest command delivery lifecycle."""

from __future__ import annotations

import math
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from .providers import UPSTREAM_ATTRIBUTION, FixtureSeismicProvider, WorldviewDataProvider
from .schema import (
    SUPPORTED_COMMANDS,
    WorldviewCameraRef,
    WorldviewCommandReceipt,
    WorldviewDisabledError,
    WorldviewEvent,
    WorldviewLayer,
    WorldviewNotFoundError,
    WorldviewSafetyBlockedError,
    WorldviewValidationError,
)


@dataclass
class _SessionRecord:
    session_id: str
    selected_event_id: str | None = None
    visible_layers: dict[str, bool] = field(default_factory=dict)
    focus_target_event_id: str | None = None
    camera: WorldviewCameraRef | None = None
    attached_clients: dict[str, float] = field(default_factory=dict)
    commands: dict[str, WorldviewCommandReceipt] = field(default_factory=dict)
    updated_at: float = field(default_factory=time.time)


class WorldviewService:
    """Thread-safe Gateway service owning Worldview events, per-session state, and command receipts."""

    def __init__(
        self,
        *,
        provider: WorldviewDataProvider | None = None,
        enabled: bool = True,
        estop_checker: Callable[[], bool] | None = None,
        client_ttl_s: float = 120.0,
    ) -> None:
        self._provider: WorldviewDataProvider = provider or FixtureSeismicProvider()
        self._enabled = bool(enabled)
        self._estop_checker = estop_checker
        self._client_ttl_s = max(5.0, float(client_ttl_s))
        self._lock = threading.Lock()
        self._layers: dict[str, WorldviewLayer] = {}
        self._events: dict[str, WorldviewEvent] = {}
        self._sessions: dict[str, _SessionRecord] = {}
        self.reload_provider()

    @property
    def enabled(self) -> bool:
        return self._enabled

    def set_enabled(self, enabled: bool) -> bool:
        with self._lock:
            self._enabled = bool(enabled)
            return self._enabled

    def health(self) -> dict[str, Any]:
        with self._lock:
            return {
                "ok": self._enabled,
                "enabled": self._enabled,
                "provider_id": self._provider.provider_id,
                "is_live": self._provider.is_live,
                "is_fixture": not self._provider.is_live,
                "layer_count": len(self._layers),
                "event_count": len(self._events),
                "attribution": UPSTREAM_ATTRIBUTION,
            }

    def reload_provider(self) -> None:
        events = {ev.event_id: ev for ev in self._provider.load_events()}
        layers = {layer.layer_id: layer for layer in self._provider.layers()}
        with self._lock:
            self._layers = layers
            self._events = events

    def _require_enabled(self) -> None:
        if not self._enabled:
            raise WorldviewDisabledError("Worldview extension is currently disabled.")

    def _check_estop(self) -> None:
        if self._estop_checker is not None and bool(self._estop_checker()):
            raise WorldviewSafetyBlockedError("Worldview command blocked while E-Stop is active.")

    def _normalize_session_id(self, session_id: str) -> str:
        sid = str(session_id or "").strip()
        if not sid:
            raise WorldviewValidationError("session_id is required.")
        return sid

    def _session_locked(self, session_id: str) -> _SessionRecord:
        rec = self._sessions.get(session_id)
        if rec is None:
            rec = _SessionRecord(
                session_id=session_id,
                visible_layers={lid: layer.visible_by_default for lid, layer in self._layers.items()},
            )
            self._sessions[session_id] = rec
        else:
            for lid, layer in self._layers.items():
                rec.visible_layers.setdefault(lid, layer.visible_by_default)
        self._prune_stale_clients_locked(rec)
        return rec

    def _prune_stale_clients_locked(self, rec: _SessionRecord) -> None:
        cutoff = time.time() - self._client_ttl_s
        stale = [cid for cid, ts in rec.attached_clients.items() if ts < cutoff]
        for cid in stale:
            del rec.attached_clients[cid]

    def attach_client(self, session_id: str, client_id: str) -> dict[str, Any]:
        self._require_enabled()
        sid = self._normalize_session_id(session_id)
        cid = str(client_id or "").strip()
        if not cid:
            raise WorldviewValidationError("client_id is required.")
        with self._lock:
            rec = self._session_locked(sid)
            rec.attached_clients[cid] = time.time()
            return {"session_id": sid, "client_id": cid, "attached_clients": len(rec.attached_clients), "client_available": True}

    def detach_client(self, session_id: str, client_id: str) -> dict[str, Any]:
        sid = self._normalize_session_id(session_id)
        cid = str(client_id or "").strip()
        with self._lock:
            rec = self._sessions.get(sid)
            if rec is not None:
                rec.attached_clients.pop(cid, None)
                self._prune_stale_clients_locked(rec)
                count = len(rec.attached_clients)
            else:
                count = 0
            return {"session_id": sid, "client_id": cid, "attached_clients": count, "client_available": count > 0}

    def get_event(self, event_id: str) -> WorldviewEvent | None:
        with self._lock:
            return self._events.get(str(event_id or "").strip())

    def list_events(self, session_id: str, *, layer_id: str | None = None, visible_only: bool = False) -> list[dict[str, Any]]:
        self._require_enabled()
        sid = self._normalize_session_id(session_id)
        with self._lock:
            rec = self._session_locked(sid)
            out: list[dict[str, Any]] = []
            for ev in self._events.values():
                if layer_id and ev.layer_id != layer_id:
                    continue
                if visible_only and not rec.visible_layers.get(ev.layer_id, True):
                    continue
                out.append(ev.to_dict())
            return out

    def get_selected_event(self, session_id: str) -> dict[str, Any] | None:
        self._require_enabled()
        sid = self._normalize_session_id(session_id)
        with self._lock:
            rec = self._session_locked(sid)
            if not rec.selected_event_id:
                return None
            ev = self._events.get(rec.selected_event_id)
            return ev.to_dict() if ev is not None else None

    def get_state(self, session_id: str) -> dict[str, Any]:
        self._require_enabled()
        sid = self._normalize_session_id(session_id)
        with self._lock:
            rec = self._session_locked(sid)
            selected_ev = self._events.get(rec.selected_event_id) if rec.selected_event_id else None
            return {
                "enabled": self._enabled,
                "session_id": sid,
                "provider_id": self._provider.provider_id,
                "is_live": self._provider.is_live,
                "is_fixture": not self._provider.is_live,
                "attribution": UPSTREAM_ATTRIBUTION,
                "selected_event_id": rec.selected_event_id,
                "selected_event": selected_ev.to_dict() if selected_ev is not None else None,
                "focus_target_event_id": rec.focus_target_event_id,
                "visible_layers": dict(rec.visible_layers),
                "camera": rec.camera.to_dict() if rec.camera is not None else None,
                "client_available": len(rec.attached_clients) > 0,
                "attached_clients": len(rec.attached_clients),
                "layers": [layer.to_dict() for layer in self._layers.values()],
                "events": [ev.to_dict() for ev in self._events.values()],
                "updated_at": rec.updated_at,
            }

    def select_event(self, session_id: str, event_id: str | None) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        """Persist per-session event selection on the Gateway (rejects unknown event IDs)."""
        self._require_enabled()
        sid = self._normalize_session_id(session_id)
        with self._lock:
            rec = self._session_locked(sid)
            if event_id is None or str(event_id).strip() == "":
                rec.selected_event_id = None
                rec.updated_at = time.time()
                return None, self._state_snapshot_locked(rec)
            eid = str(event_id).strip()
            ev = self._events.get(eid)
            if ev is None:
                raise WorldviewNotFoundError(f"Unknown Worldview event_id: {eid!r}")
            rec.selected_event_id = eid
            rec.focus_target_event_id = eid
            rec.camera = WorldviewCameraRef(latitude=ev.latitude, longitude=ev.longitude)
            rec.updated_at = time.time()
            return ev.to_dict(), self._state_snapshot_locked(rec)

    def _state_snapshot_locked(self, rec: _SessionRecord) -> dict[str, Any]:
        selected_ev = self._events.get(rec.selected_event_id) if rec.selected_event_id else None
        return {
            "enabled": self._enabled,
            "session_id": rec.session_id,
            "provider_id": self._provider.provider_id,
            "is_live": self._provider.is_live,
            "is_fixture": not self._provider.is_live,
            "attribution": UPSTREAM_ATTRIBUTION,
            "selected_event_id": rec.selected_event_id,
            "selected_event": selected_ev.to_dict() if selected_ev is not None else None,
            "focus_target_event_id": rec.focus_target_event_id,
            "visible_layers": dict(rec.visible_layers),
            "camera": rec.camera.to_dict() if rec.camera is not None else None,
            "client_available": len(rec.attached_clients) > 0,
            "attached_clients": len(rec.attached_clients),
            "layers": [layer.to_dict() for layer in self._layers.values()],
            "events": [ev.to_dict() for ev in self._events.values()],
            "updated_at": rec.updated_at,
        }

    def dispatch_command(
        self,
        session_id: str,
        *,
        kind: str,
        payload: Mapping[str, Any],
    ) -> tuple[WorldviewCommandReceipt, dict[str, Any]]:
        """Validate and record a Gateway -> UI Worldview command with honest client-availability state."""
        self._require_enabled()
        self._check_estop()
        sid = self._normalize_session_id(session_id)
        cmd_kind = str(kind or "").strip()
        if cmd_kind not in SUPPORTED_COMMANDS:
            raise WorldviewValidationError(f"Unsupported Worldview command: {cmd_kind!r}")
        if not isinstance(payload, Mapping):
            raise WorldviewValidationError("Command payload must be an object.")

        cmd_id = f"wvcmd_{uuid.uuid4().hex[:12]}"
        with self._lock:
            rec = self._session_locked(sid)
            target_event_id: str | None = None
            layer_id: str | None = None
            visible: bool | None = None
            event_payload: dict[str, Any] = {"command_id": cmd_id, "command": cmd_kind, "session_id": sid}

            if cmd_kind == "worldview.focusEvent":
                eid = str(payload.get("event_id") or "").strip()
                if not eid:
                    raise WorldviewValidationError("worldview.focusEvent requires `event_id`.")
                ev = self._events.get(eid)
                if ev is None:
                    raise WorldviewNotFoundError(f"Unknown Worldview event_id: {eid!r}")
                target_event_id = eid
                rec.focus_target_event_id = eid
                rec.selected_event_id = eid
                rec.visible_layers[ev.layer_id] = True
                rec.camera = WorldviewCameraRef(latitude=ev.latitude, longitude=ev.longitude)
                rec.updated_at = time.time()
                event_payload["event_id"] = eid
                event_payload["event"] = ev.to_dict()
                event_payload["camera"] = rec.camera.to_dict()
            elif cmd_kind == "worldview.setLayerVisibility":
                lid = str(payload.get("layer_id") or "").strip()
                if not lid or lid not in self._layers:
                    raise WorldviewNotFoundError(f"Unknown Worldview layer_id: {lid!r}")
                raw_vis = payload.get("visible")
                if not isinstance(raw_vis, bool):
                    raise WorldviewValidationError("worldview.setLayerVisibility requires boolean `visible`.")
                layer_id = lid
                visible = raw_vis
                rec.visible_layers[lid] = raw_vis
                rec.updated_at = time.time()
                event_payload["layer_id"] = lid
                event_payload["visible"] = raw_vis

            client_available = len(rec.attached_clients) > 0
            receipt = WorldviewCommandReceipt(
                command_id=cmd_id,
                kind=cmd_kind,
                session_id=sid,
                accepted=True,
                delivered=client_available,
                applied=False,
                client_available=client_available,
                state="delivered_pending_ack" if client_available else "accepted_client_unavailable",
                detail=(
                    f"Command delivered to {len(rec.attached_clients)} attached Worldview client(s); awaiting apply ack."
                    if client_available
                    else "Gateway state updated, but no Worldview UI client is currently attached to this session."
                ),
                target_event_id=target_event_id,
                layer_id=layer_id,
                visible=visible,
            )
            rec.commands[cmd_id] = receipt
            if len(rec.commands) > 64:
                oldest_key = next(iter(rec.commands))
                del rec.commands[oldest_key]
            return receipt, event_payload

    def ack_command(
        self,
        session_id: str,
        command_id: str,
        *,
        applied: bool = True,
        camera: Mapping[str, Any] | None = None,
        detail: str = "",
    ) -> WorldviewCommandReceipt:
        """Record client-side confirmation that a delivered command was visibly applied."""
        self._require_enabled()
        sid = self._normalize_session_id(session_id)
        cid = str(command_id or "").strip()
        if not cid:
            raise WorldviewValidationError("command_id is required.")
        with self._lock:
            rec = self._session_locked(sid)
            prev = rec.commands.get(cid)
            if prev is None:
                raise WorldviewNotFoundError(f"Unknown Worldview command_id: {cid!r}")
            if isinstance(camera, Mapping) and "latitude" in camera and "longitude" in camera:
                try:
                    lat = float(camera["latitude"])
                    lon = float(camera["longitude"])
                    alt = float(camera.get("altitude_m", 2_800_000.0))
                    hdg = float(camera.get("heading_deg", 0.0))
                    pitch = float(camera.get("pitch_deg", -45.0))
                except (TypeError, ValueError) as exc:
                    raise WorldviewValidationError(f"Invalid camera coordinate: {exc}") from exc
                if not all(math.isfinite(v) for v in (lat, lon, alt, hdg, pitch)):
                    raise WorldviewValidationError("Camera coordinates must be finite numbers.")
                rec.camera = WorldviewCameraRef(
                    latitude=lat,
                    longitude=lon,
                    altitude_m=alt,
                    heading_deg=hdg,
                    pitch_deg=pitch,
                )
            updated = WorldviewCommandReceipt(
                command_id=prev.command_id,
                kind=prev.kind,
                session_id=prev.session_id,
                accepted=prev.accepted,
                delivered=True,
                applied=bool(applied),
                client_available=len(rec.attached_clients) > 0,
                state="applied" if applied else "rejected",
                detail=detail or ("Client confirmed visual command application." if applied else "Client rejected command."),
                target_event_id=prev.target_event_id,
                layer_id=prev.layer_id,
                visible=prev.visible,
            )
            rec.commands[cid] = updated
            rec.updated_at = time.time()
            return updated

    def get_command_receipt(self, session_id: str, command_id: str) -> WorldviewCommandReceipt | None:
        sid = self._normalize_session_id(session_id)
        with self._lock:
            rec = self._sessions.get(sid)
            return rec.commands.get(command_id) if rec is not None else None

    def format_volatile_selection_note(self, session_id: str) -> str:
        """Compact per-turn volatile tail reference when the session has a selected Worldview event."""
        if not self._enabled:
            return ""
        with self._lock:
            rec = self._sessions.get(session_id)
            if rec is None or not rec.selected_event_id:
                return ""
            ev = self._events.get(rec.selected_event_id)
            if ev is None:
                return ""
            return (
                f"\nActive Worldview selection (session `{session_id}`): "
                f"event_id=`{ev.event_id}` · \"{ev.title}\" · layer=`{ev.layer_id}` · "
                f"coords=({ev.latitude:.2f}, {ev.longitude:.2f}) · precision=`{ev.location_precision}` · "
                f"freshness=`{ev.freshness_status}` · verification=`{ev.verification_status}` · "
                f"fixture={str(ev.is_fixture).lower()}. "
                "Call `worldview_get_selected_event` for complete provenance, timestamps, and limitations."
            )
