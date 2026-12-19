"""Drive a reader over the intake store batch by batch.

The runner is the only place that combines a reader with the store: it commits a
batch and its cursor atomically, keeps the watermark untouched when a source is
unavailable, and never raises on a missing share or drive. It performs no
network access, no model call and no send path.

A completed pass also closes the keep-and-mark-missing policy
(:meth:`IntakeStore.commit_batch` with ``finish_pass``): only a pass that ran to
the end of an available source may mark rows missing, so an unmounted share or
an interrupted walk never does.
"""

from __future__ import annotations

from typing import Any

from .readers.base import ScanResult, SourceUnavailable
from .store import IntakeStore


def scan_source(
    reader: Any,
    store: IntakeStore,
    *,
    batch_limit: int = 100,
    max_batches: int = 1,
) -> dict[str, Any]:
    """Scan up to ``max_batches`` batches of one source into the store.

    Returns a status dict: ``status`` is ``ok``, ``unavailable`` or
    ``disabled``. A disabled source is never read (owner opt-in per source).
    """
    source = reader.source
    if not store.is_enabled(source):
        return {"source": source, "status": "disabled", "items": 0, "complete": False}
    scanned = 0
    complete = False
    for _ in range(max(1, int(max_batches))):
        cursor = store.get_cursor(source)
        try:
            result: ScanResult = reader.scan(cursor, limit=batch_limit)
        except SourceUnavailable as exc:
            store.set_status(source, "unavailable", error=str(exc))
            return {
                "source": source,
                "status": "unavailable",
                "items": scanned,
                "complete": False,
                "error": str(exc),
            }
        except OSError as exc:
            # An I/O failure on a share must not crash the Gateway either: mark
            # the source unavailable, keep the watermark, retry on the next poll.
            store.set_status(source, "unavailable", error=str(exc))
            return {
                "source": source,
                "status": "unavailable",
                "items": scanned,
                "complete": False,
                "error": str(exc),
            }
        store.commit_batch(source, result.items, result.cursor, finish_pass=result.complete)
        scanned += len(result.items)
        complete = result.complete
        if complete:
            break
    return {
        "source": source,
        "status": "ok",
        "items": scanned,
        "complete": complete,
        "pass": store.pass_count(source),
    }
