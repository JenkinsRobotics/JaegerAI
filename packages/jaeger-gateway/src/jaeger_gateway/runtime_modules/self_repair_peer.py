"""Peer cross-verification receipts for self-repair apply (BUG-119)."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any
from collections.abc import Mapping

_SELF_VERIFIERS = frozenset({"", "self", "self_repair", "self-repair", "jaeger_self_repair"})


def _repair_dir(rt: Any) -> Path:
    d = Path(rt.state_dir) / "self_repair"
    d.mkdir(parents=True, exist_ok=True)
    return d


def peer_receipt_path(rt: Any, repair_id: str) -> Path:
    return _repair_dir(rt) / f"{repair_id}.peer.json"


def _write_json(path: Path, payload: Mapping[str, Any]) -> None:
    tmp = path.with_suffix(path.suffix + f".tmp.{os.getpid()}")
    tmp.write_text(json.dumps(dict(payload), indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def record_peer_verification(
    rt: Any,
    *,
    repair_id: str,
    verifier: str,
    verdict: str = "approved",
    notes: str = "",
    fingerprint_fn: Any = None,
) -> dict[str, Any]:
    """Record a peer reviewer's verdict, bound to the verified worktree fingerprint."""
    meta_path = _repair_dir(rt) / f"{repair_id}.meta.json"
    if not repair_id or not meta_path.is_file():
        return {"ok": False, "error": f"Unknown repair_id: {repair_id}"}
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    if not meta.get("verified"):
        return {"ok": False, "error": "Run self_repair(action='verify') before recording peer verification."}
    who = str(verifier or "").strip()
    if who.casefold() in _SELF_VERIFIERS:
        return {"ok": False, "error": "Peer verification requires a named reviewer other than the repair itself."}
    verdict_norm = str(verdict or "").strip().lower()
    if verdict_norm not in ("approved", "rejected"):
        return {"ok": False, "error": "verdict must be 'approved' or 'rejected'."}
    fingerprint = str(meta.get("verified_fingerprint") or "")
    if callable(fingerprint_fn):
        current = str(fingerprint_fn(Path(meta["worktree_path"])))
        if current != fingerprint:
            return {"ok": False, "error": "Worktree changed after verification; re-run self_repair(action='verify')."}
    receipt = {
        "repair_id": repair_id,
        "verifier": who,
        "verdict": verdict_norm,
        "fingerprint": fingerprint,
        "notes": str(notes or "")[:2000],
        "recorded_at": time.time(),
    }
    _write_json(peer_receipt_path(rt, repair_id), receipt)
    return {"ok": True, "repair_id": repair_id, "peer_verification": receipt}


def peer_verification_error(rt: Any, repair_id: str, meta: Mapping[str, Any]) -> str | None:
    """None when an approved peer receipt matches the verified worktree fingerprint."""
    path = peer_receipt_path(rt, repair_id)
    if not path.is_file():
        return (
            "Self-repair apply requires peer cross-verification. Have a peer reviewer record "
            "self_repair(action='peer_verify', repair_id=..., verifier=...), or pass "
            "require_peer_verification=False to override explicitly."
        )
    try:
        receipt = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "Peer verification receipt is unreadable; record peer verification again."
    if not isinstance(receipt, dict):
        return "Peer verification receipt is malformed; record peer verification again."
    if str(receipt.get("verdict") or "") != "approved":
        return f"Peer reviewer {receipt.get('verifier')!r} did not approve this repair."
    if str(receipt.get("verifier") or "").strip().casefold() in _SELF_VERIFIERS:
        return "Peer verification receipt has no independent reviewer."
    if str(receipt.get("fingerprint") or "") != str(meta.get("verified_fingerprint") or ""):
        return "Peer verification receipt is for a different worktree state; re-verify and re-review."
    return None


__all__ = ["peer_receipt_path", "peer_verification_error", "record_peer_verification"]
