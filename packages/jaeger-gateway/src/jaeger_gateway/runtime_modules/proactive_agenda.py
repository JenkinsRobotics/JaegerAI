"""Live proactive agenda execution for HEARTBEAT.md checks and high-confidence predictions."""

from __future__ import annotations

import hashlib
import logging
import re
import time
from typing import Any, Mapping

from jaeger_cognition import parse_heartbeat_agenda
from jaeger_contracts import SandboxProfile

from ..store import AGENT_SESSION_ID
from .bot_dm_service import post_proactive_chat_briefing
from .turn_model_router import record_turn_telemetry
from .worker_lifecycle import spawn_worker

logger = logging.getLogger(__name__)

_EVERY_RE = re.compile(r"^every:(\d+)([mh])$", re.IGNORECASE)
_MAINT_DUPLICATE_RE = re.compile(
    r"\bkeep\s+memory\s+consolidated\b|\bcognition\s+graph\s+synced\b",
    re.IGNORECASE,
)


def cadence_interval_s(cadence: str) -> float:
    """Convert a HEARTBEAT.md cadence tag (`hourly`, `daily`, `weekly`, `every:30m`) to seconds."""
    norm = str(cadence or "hourly").strip().lower().lstrip("@")
    if norm == "hourly":
        return 3600.0
    if norm == "daily":
        return 86400.0
    if norm == "weekly":
        return 604800.0
    m = _EVERY_RE.match(norm)
    if m:
        qty = max(1, int(m.group(1)))
        unit = m.group(2).lower()
        return max(300.0, float(qty * (3600 if unit == "h" else 60)))
    return 3600.0


def _load_agenda_runs(rt: Any) -> dict[str, float]:
    try:
        raw = rt.world.get("cognition", "agenda_runs")
        if isinstance(raw, Mapping):
            return {str(k): float(v) for k, v in raw.items() if isinstance(v, (int, float))}
    except Exception:
        logger.debug("Suppressed exception", exc_info=True)
    return {}


def _save_agenda_run(rt: Any, key: str, ts: float) -> None:
    runs = _load_agenda_runs(rt)
    runs[key] = ts
    # Bound persisted map to the 100 most recent agenda keys.
    if len(runs) > 100:
        keep = sorted(runs.items(), key=lambda kv: kv[1], reverse=True)[:100]
        runs = dict(keep)
    try:
        rt.world.observe(domain="cognition", key="agenda_runs", value=runs, source="proactive_agenda")
    except Exception:
        logger.debug("Suppressed exception", exc_info=True)


def _pick_due_agenda_item(rt: Any, now_ts: float) -> dict[str, Any] | None:
    runs = _load_agenda_runs(rt)
    hb_path = getattr(rt.autodream, "_heartbeat_path", None) or (rt.state_dir / "HEARTBEAT.md")
    for item in parse_heartbeat_agenda(hb_path):
        if item.get("done"):
            continue
        text = str(item.get("text") or "").strip()
        if not text or _MAINT_DUPLICATE_RE.search(text):
            continue
        cadence = str(item.get("cadence") or "hourly")
        key = "hb:" + hashlib.sha1(f"{item.get('section', '')}|{text}".encode("utf-8")).hexdigest()[:12]
        last_at = runs.get(key, 0.0)
        if (now_ts - last_at) >= cadence_interval_s(cadence):
            return {
                "kind": "heartbeat",
                "key": key,
                "title": text[:120],
                "cadence": cadence,
                "section": str(item.get("section") or "Standing Checks"),
                "brief": (
                    f"Standing HEARTBEAT.md check (@{cadence}, section: {item.get('section', 'General')}):\n"
                    f"{text}\n\n"
                    "Execute this check now using your tools. Report verified findings concisely, "
                    "stage reversible follow-ups or Task Board items if warranted, and keep external "
                    "sends, public posts, spending, and destructive deletes approval-gated."
                ),
            }

    # Secondary source: high-confidence active predictions from CognitionGraph.
    try:
        preds = rt.cognition_graph.list_predictions(status="active", limit=5) if hasattr(rt.cognition_graph, "list_predictions") else []
    except Exception:
        logger.debug("Handled exception", exc_info=True)
        preds = []
    for pred in preds:
        conf = float(pred.get("confidence") or 0.0)
        if conf < 0.80:
            continue
        title = str(pred.get("title") or "").strip()
        rec = str(pred.get("recommendation") or "").strip()
        if not title:
            continue
        dedupe = str(pred.get("dedupe_key") or pred.get("thought_id") or title[:40])
        key = "pred:" + hashlib.sha1(dedupe.encode("utf-8")).hexdigest()[:12]
        if (now_ts - runs.get(key, 0.0)) >= 3600.0:
            return {
                "kind": "prediction",
                "key": key,
                "title": title[:120],
                "cadence": "hourly",
                "section": "Predictive Synthesis",
                "brief": (
                    f"High-confidence proactive prediction ({round(conf * 100)}% confidence):\n"
                    f"Signal: {title}\n"
                    f"Recommended action: {rec or 'Inspect and resolve or summarize.'}\n\n"
                    "Inspect the live state using your tools, take safe reversible local action "
                    "(or acknowledge/summarize), and report concise verified results."
                ),
            }
    return None


def autonomous_agenda_step(rt: Any, _payload: dict[str, Any]) -> dict[str, Any]:
    """Execute one due HEARTBEAT.md standing check or high-confidence prediction non-blocking."""
    if rt.governor.snapshot().get("estop_active"):
        return {"acted": False, "reason": "estop"}
    init_cfg = rt.initiative.get_config()
    auto_mode = str(init_cfg.get("auto_goal_mode") or "proactive").strip().lower()
    if auto_mode not in ("proactive", "balanced"):
        return {"acted": False, "reason": "mode_disabled"}

    running_agents = [
        a for a in rt.subagents.list_agents(include_completed=False, limit=24)
        if a.get("status") == "running"
    ]
    running_auto = [a for a in running_agents if a.get("is_autonomous")]
    if len(running_auto) >= 2:
        return {"acted": False, "reason": "workers_busy"}

    now_ts = time.time()
    item = _pick_due_agenda_item(rt, now_ts)
    if item is None:
        return {"acted": False}

    owner_autonomy = rt.authorized_grants.get_settings().owner_autonomy
    allow_writes = owner_autonomy and auto_mode in ("proactive", "balanced")
    child_profile = SandboxProfile(
        workspace=rt.workspace,
        allow_network=allow_writes,
        read_only_default=not allow_writes,
    )
    _save_agenda_run(rt, item["key"], now_ts)
    t0 = time.monotonic()

    def _on_complete(result: Mapping[str, Any]) -> None:
        try:
            res = dict(result or {})
            elapsed_ms = int((time.monotonic() - t0) * 1000)
            aid = str(res.get("agent_id") or "")
            bg_model_id = (rt._subagent_meta.get(aid) or {}).get("model_id", "proactive_agenda")
            record_turn_telemetry(
                rt,
                reason="proactive", automatic=True,
                model_id=str(bg_model_id),
                prompt=item["brief"][:400],
                result=res,
                elapsed_ms=elapsed_ms,
            )
            content = str(res.get("content") or "").strip()
            if content:
                post_proactive_chat_briefing(
                    rt,
                    f"Proactive {item['kind']} · {item['title'][:64]}",
                    content[:1400],
                    urgent=False,
                )
        except Exception:
            logger.debug("Suppressed exception", exc_info=True)

    def register_worker(agent_id: str) -> None:
        rt._subagent_meta[agent_id] = {
            "agent_id": agent_id,
            "role": "proactive_agenda",
            "goal_id": item["key"],
            "read_only": not allow_writes,
            "task": f"[{item['kind']}] {item['title'][:160]}",
            "started_at": now_ts,
        }

    agent_id = spawn_worker(rt,
        item["brief"],
        role="proactive_agenda",
        parent_profile=child_profile,
        requested_profile=child_profile,
        depth=1,
        parent_id=AGENT_SESSION_ID,
        max_steps=24 if allow_writes else 10,
        goal_id=item["key"],
        title=item["title"],
        is_autonomous=True,
        on_start=register_worker,
        on_complete=_on_complete,
    )
    return {
        "acted": True,
        "spawned": True,
        "agent_id": agent_id,
        "reason": f"{item['kind']}:{item['title'][:70]}",
        "summary": f"Dispatched proactive {item['kind']}: {item['title'][:110]}",
        "item_key": item["key"],
    }
