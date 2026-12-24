"""Hermes phone/desktop WS `prompt.submit` history truncation & generation-less control helpers."""

from __future__ import annotations

import json
import logging
from typing import Any, Mapping

from ...contracts import ContractValidationError

_LOG = logging.getLogger(__name__)

FORBIDDEN_INTERNAL_PROMPT_KEYS = frozenset({
    "hosted_task",
    "_hosted_task",
    "_hosted_terminal_callback",
    "_turn_author",
})

TRUNCATION_TARGET_KEYS = (
    "truncate_before_row_id",
    "truncate_before_message_id",
    "truncate_before_user_ordinal",
)


def _is_truthy(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val != 0
    if isinstance(val, str):
        return val.strip().lower() in ("1", "true", "yes", "on")
    return False


def _coerce_nonneg_int(raw: Any, field_name: str) -> int:
    if isinstance(raw, bool):
        raise ContractValidationError(4004, f"{field_name} must be an integer")
    try:
        val = int(raw)
    except (TypeError, ValueError) as exc:
        raise ContractValidationError(4004, f"{field_name} must be an integer") from exc
    if val < 0:
        raise ContractValidationError(4004, f"{field_name} must be >= 0")
    return val


def extract_phone_truncation(params: Mapping[str, Any]) -> dict[str, Any] | None:
    """Extract Hermes rewind/retry truncation fields when any truncation target is present."""
    if all(params.get(k) is None for k in TRUNCATION_TARGET_KEYS):
        return None
    raw_rebind = params.get("rebind_survivor_row_ids")
    rebind_ids: set[int] | None = None
    if isinstance(raw_rebind, (list, tuple, set)):
        rebind_ids = {
            int(x)
            for x in raw_rebind
            if not isinstance(x, bool) and isinstance(x, (int, str)) and str(x).strip().isdigit()
        }
    return {
        "truncate_before_row_id": params.get("truncate_before_row_id"),
        "truncate_before_message_id": params.get("truncate_before_message_id"),
        "truncate_before_user_ordinal": params.get("truncate_before_user_ordinal"),
        "confirm_truncate": _is_truthy(params.get("confirm_truncate")),
        "confirm_empty_truncate": _is_truthy(params.get("confirm_empty_truncate")),
        "confirm_deep_truncate": _is_truthy(params.get("confirm_deep_truncate")),
        "rebind_survivor_row_ids": rebind_ids,
    }


def _build_survivor_payload(
    survivors: list[dict[str, Any]],
    dropped: list[dict[str, Any]],
    rebind_ids: set[int] | None,
) -> dict[str, Any]:
    if rebind_ids is None:
        return {
            "survivor_user_row_ids": [
                int(m["id"])
                for m in survivors
                if m.get("role") == "user" and isinstance(m.get("id"), int)
            ]
        }
    row_map: dict[str, int | None] = {}
    for m in survivors:
        rid = m.get("id")
        if isinstance(rid, int) and rid in rebind_ids:
            row_map[str(rid)] = rid
    for m in dropped:
        rid = m.get("id")
        if isinstance(rid, int) and rid in rebind_ids:
            row_map.setdefault(str(rid), None)
    return {"survivor_row_id_map": row_map}


def apply_phone_prompt_truncation(
    store: Any,
    coordinator: Any,
    session_id: str,
    spec: Mapping[str, Any],
) -> dict[str, Any]:
    """Atomically truncate session transcript at the requested Hermes retry/edit cut point."""
    if not session_id:
        raise ContractValidationError(4000, "session_id is required", field_path="session_id")

    target_row_id: int | None = None
    if spec.get("truncate_before_row_id") is not None:
        target_row_id = _coerce_nonneg_int(spec["truncate_before_row_id"], "truncate_before_row_id")

    client_ordinal: int | None = None
    if spec.get("truncate_before_user_ordinal") is not None:
        client_ordinal = _coerce_nonneg_int(spec["truncate_before_user_ordinal"], "truncate_before_user_ordinal")

    if not spec.get("confirm_truncate"):
        raise ContractValidationError(
            4029,
            "truncation parameters require confirm_truncate=true",
        )

    if coordinator is not None and hasattr(coordinator, "active_generation"):
        if int(coordinator.active_generation(session_id) or 0) > 0:
            raise ContractValidationError(4009, "session busy")

    if store is None or not hasattr(store, "list_messages"):
        return _build_survivor_payload([], [], spec.get("rebind_survivor_row_ids"))

    messages = list(store.list_messages(session_id, limit=5000) or [])
    rebind_ids: set[int] | None = spec.get("rebind_survivor_row_ids")

    # Optimistic failed bubble retry in an empty session: nothing durable to wipe.
    if not messages and spec.get("confirm_empty_truncate"):
        return _build_survivor_payload([], [], rebind_ids)

    user_indices = [idx for idx, m in enumerate(messages) if m.get("role") == "user"]
    target_msg_id = spec.get("truncate_before_message_id")

    cut_idx: int | None = None
    resolved_user_ord: int | None = None

    if target_row_id is not None:
        for idx, m in enumerate(messages):
            if int(m.get("id") or -1) == target_row_id:
                cut_idx = idx
                break
        if cut_idx is not None:
            resolved_user_ord = sum(1 for ui in user_indices if ui < cut_idx)
    elif target_msg_id is not None:
        msg_str = str(target_msg_id).strip()
        for idx, m in enumerate(messages):
            meta = m.get("metadata") if isinstance(m.get("metadata"), Mapping) else {}
            if str(m.get("id") or "") == msg_str or str(meta.get("request_id") or "") == msg_str:
                cut_idx = idx
                break
        if cut_idx is not None:
            resolved_user_ord = sum(1 for ui in user_indices if ui < cut_idx)
    elif client_ordinal is not None:
        if 0 <= client_ordinal < len(user_indices):
            cut_idx = user_indices[client_ordinal]
            resolved_user_ord = client_ordinal

    if cut_idx is None:
        raise ContractValidationError(4018, "truncation target no longer matches live session history")

    if (
        client_ordinal is not None
        and (target_row_id is not None or target_msg_id is not None)
        and resolved_user_ord is not None
        and client_ordinal != resolved_user_ord
    ):
        raise ContractValidationError(
            4030,
            f"truncate_before_user_ordinal ({client_ordinal}) does not match target turn ({resolved_user_ord})",
        )

    survivors = messages[:cut_idx]
    dropped = messages[cut_idx:]
    if not survivors and messages and not spec.get("confirm_empty_truncate"):
        raise ContractValidationError(
            4028,
            "truncation would erase the entire session transcript; resubmit with confirm_empty_truncate=true",
        )

    if dropped:
        cut_db_id = int(dropped[0]["id"])
        with store._lock, store._connect() as conn:  # noqa: SLF001
            conn.execute(
                "DELETE FROM messages WHERE session_id = ? AND id >= ?",
                (session_id, cut_db_id),
            )
            srow = conn.execute(
                "SELECT metadata_json FROM sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            if srow is not None:
                meta = json.loads(srow["metadata_json"] or "{}")
                active = meta.get("active_task")
                if isinstance(active, dict):
                    orig_mid = int(active.get("originating_message_id") or 0)
                    if orig_mid == 0 or orig_mid >= cut_db_id:
                        meta.pop("active_task", None)
                        meta["active_task_revision"] = int(meta.get("active_task_revision") or 0) + 1
                        conn.execute(
                            "UPDATE sessions SET metadata_json = ? WHERE session_id = ?",
                            (json.dumps(meta), session_id),
                        )

    return _build_survivor_payload(survivors, dropped, rebind_ids)


def dispatch_phone_prompt_control(
    authority: Any,
    caller: Any,
    method: str,
    params: Mapping[str, Any],
    pending: list[tuple[str, int]],
) -> dict[str, Any]:
    """Dispatch `prompt.stop` or `prompt.steer` from phone clients that omit `execution_generation`."""
    sid = str(params.get("session_id") or "").strip()
    if not sid:
        raise ContractValidationError(4000, "session_id is required", field_path="session_id")
    raw_gen = params.get("execution_generation")
    if isinstance(raw_gen, int) and raw_gen >= 1:
        active_gen = raw_gen
    else:
        active_gen = int(authority._coordinator.active_generation(sid) or 0)  # noqa: SLF001
    if active_gen <= 0:
        return {
            "ok": False,
            "stopped": False,
            "session_id": sid,
            "execution_generation": 0,
            "detail": "no_active_run",
        }
    call_params: dict[str, Any] = {"session_id": sid, "execution_generation": active_gen}
    if method == "prompt.steer":
        call_params["text"] = str(params.get("text") if "text" in params else params.get("prompt") or "")
    res = authority.dispatch(method, call_params, lambda s, c: pending.append((s, c)), caller=caller)
    if method == "prompt.stop" and isinstance(res, dict):
        return {**res, "stopped": bool(res.get("ok"))}
    return res
