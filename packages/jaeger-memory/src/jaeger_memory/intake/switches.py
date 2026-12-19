"""Per-source on/off switches for knowledge intake — every source starts OFF.

Intake reads the owner's mail, messages, calendar, notes, files and AI chat histories, so
the switch is the safety boundary: a source is only read after an explicit owner action
on this install. :class:`IntakeStore` registers one disabled row per known source kind
(``<kind>:all``) when it is created; later slices add ``<kind>:<account>`` rows on top of
those without widening any switch implicitly. Unknown ids are always reported as OFF.
"""

from __future__ import annotations

from typing import Any, Iterable

from .store import SOURCE_KINDS, IntakeStore, UnknownSource

#: Switches default OFF; nothing in this module can turn a source on implicitly.
DEFAULT_ENABLED = False


def default_enabled(kind: str) -> bool:
    """Switch state for a kind that has no explicit owner decision yet: always OFF."""
    return DEFAULT_ENABLED


class SourceSwitches:
    """Read/flip per-source switches on top of :class:`IntakeStore` (owner action only)."""

    def __init__(self, store: IntakeStore) -> None:
        self._store = store

    @property
    def store(self) -> IntakeStore:
        return self._store

    def is_enabled(self, source_id: str) -> bool:
        """Fail-closed: unknown source ids are disabled, never silently created."""
        return self._store.is_enabled(source_id)

    def enable(self, source_id: str) -> dict[str, Any]:
        return self._store.set_enabled(source_id, True)

    def disable(self, source_id: str) -> dict[str, Any]:
        return self._store.set_enabled(source_id, False)

    def set_enabled(self, source_id: str, enabled: bool) -> dict[str, Any]:
        return self._store.set_enabled(source_id, bool(enabled))

    def enable_many(self, source_ids: Iterable[str]) -> list[dict[str, Any]]:
        return [self.enable(sid) for sid in source_ids]

    def disable_all(self) -> list[dict[str, Any]]:
        """Owner panic switch: turn every registered source off, return the new state."""
        return [self._store.set_enabled(s["source_id"], False) for s in self._store.list_sources()]

    def snapshot(self) -> list[dict[str, Any]]:
        """Every known source, its switch and its last reader state.

        Kinds without a row (possible only if a store was opened with
        ``register_catalog=False``) are still listed as unregistered and OFF, so the
        Gateway can answer "is anything reading my mail?" without a reader configured.
        """
        rows = self._store.list_sources()
        present = {row["kind"] for row in rows}
        out: list[dict[str, Any]] = [_entry(row, registered=True) for row in rows]
        for kind in SOURCE_KINDS:
            if kind not in present:
                out.append(
                    {
                        "source_id": f"{kind}:all",
                        "kind": kind,
                        "label": kind,
                        "enabled": default_enabled(kind),
                        "status": "idle",
                        "permission_state": "unknown",
                        "registered": False,
                    }
                )
        return out

    def enabled_count(self) -> int:
        return sum(1 for entry in self.snapshot() if entry["enabled"])


def _entry(row: dict[str, Any], *, registered: bool) -> dict[str, Any]:
    return {
        "source_id": row["source_id"],
        "kind": row["kind"],
        "label": row.get("label") or row["source_id"],
        "enabled": bool(row.get("enabled")),
        "status": row.get("status") or "idle",
        "permission_state": row.get("permission_state") or "unknown",
        "registered": registered,
    }


def assert_known_source(store: IntakeStore, source_id: str) -> None:
    """Raise for unknown ids so callers cannot silently target a mistyped source."""
    if store.get_source(source_id) is None:
        raise UnknownSource(f"source not registered: {source_id!r}")


__all__ = [
    "DEFAULT_ENABLED",
    "SOURCE_KINDS",
    "SourceSwitches",
    "assert_known_source",
    "default_enabled",
]
