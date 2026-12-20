"""Usage monitoring & insights aggregation (Hermes parity §12.5).

Aggregates local GatewayStore session/request/tool/skill activity and optional
ModelUsageLedger token/cost/latency/error telemetry into a single read-only
report consumed by:
- POST /v1/settings/read ({"tab": "usage"})
- POST /v1/settings/action ({"tab": "usage", "action": "analytics", "input": ...})
- GET /v1/monitoring/insights
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import datetime as _dt
import json
import sqlite3
import time
from collections import Counter
from typing import Any, Mapping

from .store import GatewayStore

_SKILL_TOOL_NAMES = frozenset({"skill", "load_skill", "use_skill", "run_skill", "invoke_skill"})


def _safe_int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    try:
        iv = int(value)
        return iv if iv >= 0 else default
    except (TypeError, ValueError):
        return default


def _safe_float(value: Any, default: float = 0.0) -> float:
    if isinstance(value, bool):
        return default
    try:
        fv = float(value)
        return fv if fv >= 0.0 else default
    except (TypeError, ValueError):
        return default


def _utc_day(ts: float) -> str:
    return _dt.datetime.fromtimestamp(ts, tz=_dt.timezone.utc).strftime("%Y-%m-%d")


def _parse_json(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not raw or not isinstance(raw, str):
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except (ValueError, TypeError):
        logger.debug("handled exception in monitoring_insights", exc_info=True)
        return {}


def _session_agent_id(meta: Mapping[str, Any]) -> str:
    for key in ("bot_id", "agent_id"):
        val = meta.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return "default"


def _extract_skill_names(result: Mapping[str, Any], tool_calls: list[Any]) -> list[str]:
    names: list[str] = []
    for key in ("skills_used", "skills"):
        raw = result.get(key)
        if isinstance(raw, list):
            for item in raw:
                if isinstance(item, str) and item.strip():
                    names.append(item.strip())
                elif isinstance(item, Mapping):
                    n = item.get("skill") or item.get("name")
                    if isinstance(n, str) and n.strip():
                        names.append(n.strip())
    for call in tool_calls:
        if not isinstance(call, Mapping):
            continue
        skill_field = call.get("skill")
        if isinstance(skill_field, str) and skill_field.strip():
            names.append(skill_field.strip())
            continue
        tool_name = str(call.get("tool") or "").strip().lower()
        if tool_name in _SKILL_TOOL_NAMES:
            args = call.get("args") if isinstance(call.get("args"), Mapping) else call.get("arguments")
            if isinstance(args, Mapping):
                n = args.get("skill") or args.get("name")
                if isinstance(n, str) and n.strip():
                    names.append(n.strip())
    return names


def _query_model_ledger(model_ledger: Any, *, cutoff: float) -> dict[str, Any] | None:
    """Read token/cost/latency/error aggregates from ModelUsageLedger if available."""
    if model_ledger is None or not hasattr(model_ledger, "_connect"):
        return None
    try:
        with model_ledger._connect() as conn:  # noqa: SLF001
            rows = conn.execute(
                """
                SELECT model_id, provider, prompt_tokens, cached_tokens, completion_tokens,
                       reasoning_tokens, latency_ms, estimated_cost_usd, http_status,
                       rate_limited, created_at
                FROM model_usage_events
                WHERE created_at >= ?
                ORDER BY created_at ASC
                """,
                (cutoff,),
            ).fetchall()
    except (sqlite3.Error, AttributeError, OSError):
        logger.debug("handled exception in monitoring_insights", exc_info=True)
        return None
    if not rows:
        return None

    daily_map: dict[str, dict[str, Any]] = {}
    model_map: dict[tuple[str, str], dict[str, Any]] = {}
    total_input = 0
    total_output = 0
    total_cached = 0
    total_cost = 0.0
    error_count = 0
    rate_limited_count = 0
    latency_sum = 0
    latency_n = 0

    for row in rows:
        model_id = str(row["model_id"] or "unknown").strip() or "unknown"
        provider = str(row["provider"] or "unknown").strip() or "unknown"
        inp = _safe_int(row["prompt_tokens"])
        cached = _safe_int(row["cached_tokens"])
        out = _safe_int(row["completion_tokens"]) + _safe_int(row["reasoning_tokens"])
        lat = _safe_int(row["latency_ms"])
        cost = _safe_float(row["estimated_cost_usd"])
        http_status = _safe_int(row["http_status"], 200)
        is_err = 1 if http_status >= 400 else 0
        is_rl = 1 if _safe_int(row["rate_limited"]) else 0
        day = _utc_day(float(row["created_at"] or cutoff))

        total_input += inp
        total_output += out
        total_cached += cached
        total_cost += cost
        error_count += is_err
        rate_limited_count += is_rl
        if lat > 0:
            latency_sum += lat
            latency_n += 1

        d = daily_map.get(day)
        if d is None:
            d = {"day": day, "input_tokens": 0, "output_tokens": 0, "api_calls": 0, "estimated_cost_usd": 0.0}
            daily_map[day] = d
        d["input_tokens"] += inp
        d["output_tokens"] += out
        d["api_calls"] += 1
        d["estimated_cost_usd"] = round(d["estimated_cost_usd"] + cost, 6)

        mkey = (model_id, provider)
        m = model_map.get(mkey)
        if m is None:
            m = {
                "model": model_id,
                "provider": provider,
                "input_tokens": 0,
                "output_tokens": 0,
                "api_calls": 0,
                "estimated_cost_usd": 0.0,
                "error_count": 0,
                "_lat_sum": 0,
                "_lat_n": 0,
            }
            model_map[mkey] = m
        m["input_tokens"] += inp
        m["output_tokens"] += out
        m["api_calls"] += 1
        m["estimated_cost_usd"] = round(m["estimated_cost_usd"] + cost, 6)
        m["error_count"] += is_err
        if lat > 0:
            m["_lat_sum"] += lat
            m["_lat_n"] += 1

    by_model = []
    for m in model_map.values():
        lat_n = m.pop("_lat_n")
        lat_sum = m.pop("_lat_sum")
        m["avg_latency_ms"] = int(round(lat_sum / lat_n)) if lat_n else 0
        by_model.append(m)
    by_model.sort(key=lambda item: (item["input_tokens"] + item["output_tokens"], item["api_calls"]), reverse=True)

    daily = sorted(daily_map.values(), key=lambda item: item["day"])
    return {
        "total_api_calls": len(rows),
        "total_input": total_input,
        "total_output": total_output,
        "total_cached": total_cached,
        "estimated_cost_usd": round(total_cost, 6),
        "error_count": error_count,
        "rate_limited_count": rate_limited_count,
        "avg_latency_ms": int(round(latency_sum / latency_n)) if latency_n else 0,
        "daily": daily,
        "by_model": by_model,
    }


def build_usage_insights(
    store: GatewayStore,
    *,
    model_ledger: Any = None,
    period_days: int = 30,
    agent_id: str = "all",
    now: float | None = None,
) -> dict[str, Any]:
    """Compute a read-only usage & monitoring insights report over period_days."""
    if type(period_days) is not int or not (1 <= period_days <= 365):
        raise ValueError("period_days must be an integer between 1 and 365")
    norm_agent = (agent_id or "all").strip()
    if not norm_agent or len(norm_agent) > 128:
        raise ValueError("agent_id must be a non-empty string up to 128 characters")

    ts_now = time.time() if now is None else float(now)
    cutoff = ts_now - period_days * 86400.0

    session_ids: set[str] = set()
    tool_counts: Counter[str] = Counter()
    skill_counts: Counter[str] = Counter()
    req_daily: dict[str, dict[str, Any]] = {}
    req_models: dict[tuple[str, str], dict[str, Any]] = {}
    req_calls = 0
    req_input = 0
    req_output = 0
    req_cached = 0
    req_cost = 0.0
    req_errors = 0
    req_lat_sum = 0
    req_lat_n = 0

    # Separate WAL reader connection; never hold the writer lock during aggregation.
    with store._connect() as conn:  # noqa: SLF001
        sess_rows = conn.execute(
            """
            SELECT session_id, metadata_json, updated_at
            FROM sessions
            WHERE updated_at >= ?
              AND coalesce(json_extract(metadata_json, '$.restricted'), 0) = 0
            """,
            (cutoff,),
        ).fetchall()
        for srow in sess_rows:
            smeta = _parse_json(srow["metadata_json"])
            sagent = _session_agent_id(smeta)
            if norm_agent == "all" or sagent == norm_agent:
                session_ids.add(str(srow["session_id"]))

        req_rows = conn.execute(
            """
            SELECT r.session_id, r.status, r.result_json, r.updated_at, s.metadata_json
            FROM requests r
            JOIN sessions s ON s.session_id = r.session_id
            WHERE r.updated_at >= ?
              AND r.status IN ('completed', 'failed')
              AND coalesce(json_extract(s.metadata_json, '$.restricted'), 0) = 0
            ORDER BY r.updated_at ASC
            """,
            (cutoff,),
        ).fetchall()

    for rrow in req_rows:
        smeta = _parse_json(rrow["metadata_json"])
        result = _parse_json(rrow["result_json"])
        r_agent = str(result.get("agent_id") or "").strip() or _session_agent_id(smeta)
        if norm_agent != "all" and r_agent != norm_agent:
            continue

        session_ids.add(str(rrow["session_id"]))
        req_calls += 1
        is_err = 1 if str(rrow["status"] or "") == "failed" else 0
        req_errors += is_err

        tool_calls = result.get("tool_calls") if isinstance(result.get("tool_calls"), list) else []
        for call in tool_calls:
            if isinstance(call, Mapping):
                tname = str(call.get("tool") or "").strip()
                if tname:
                    tool_counts[tname] += 1
        for sname in _extract_skill_names(result, tool_calls):
            skill_counts[sname] += 1

        usage = result.get("usage") if isinstance(result.get("usage"), Mapping) else {}
        inp = _safe_int(usage.get("prompt_tokens") if "prompt_tokens" in usage else usage.get("input_tokens"))
        out = _safe_int(usage.get("completion_tokens") if "completion_tokens" in usage else usage.get("output_tokens"))
        cached = _safe_int(usage.get("cached_tokens") if "cached_tokens" in usage else usage.get("cache_read_tokens"))
        cost = _safe_float(usage.get("estimated_cost_usd", result.get("estimated_cost_usd")))
        lat = _safe_int(usage.get("latency_ms", result.get("latency_ms")))
        req_input += inp
        req_output += out
        req_cached += cached
        req_cost += cost
        if lat > 0:
            req_lat_sum += lat
            req_lat_n += 1

        day = _utc_day(float(rrow["updated_at"] or cutoff))
        d = req_daily.get(day)
        if d is None:
            d = {"day": day, "input_tokens": 0, "output_tokens": 0, "api_calls": 0, "estimated_cost_usd": 0.0}
            req_daily[day] = d
        d["input_tokens"] += inp
        d["output_tokens"] += out
        d["api_calls"] += 1
        d["estimated_cost_usd"] = round(d["estimated_cost_usd"] + cost, 6)

        model_id = str(result.get("model_id") or result.get("model") or "").strip()
        if model_id:
            provider = str(result.get("provider") or "unknown").strip() or "unknown"
            mkey = (model_id, provider)
            m = req_models.get(mkey)
            if m is None:
                m = {
                    "model": model_id,
                    "provider": provider,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "api_calls": 0,
                    "estimated_cost_usd": 0.0,
                    "error_count": 0,
                    "_lat_sum": 0,
                    "_lat_n": 0,
                }
                req_models[mkey] = m
            m["input_tokens"] += inp
            m["output_tokens"] += out
            m["api_calls"] += 1
            m["estimated_cost_usd"] = round(m["estimated_cost_usd"] + cost, 6)
            m["error_count"] += is_err
            if lat > 0:
                m["_lat_sum"] += lat
                m["_lat_n"] += 1

    ledger_data = _query_model_ledger(model_ledger, cutoff=cutoff) if norm_agent == "all" else None
    if ledger_data is not None:
        total_api_calls = ledger_data["total_api_calls"]
        total_input = ledger_data["total_input"]
        total_output = ledger_data["total_output"]
        total_cached = ledger_data["total_cached"]
        estimated_cost_usd = ledger_data["estimated_cost_usd"]
        error_count = ledger_data["error_count"]
        rate_limited_count = ledger_data["rate_limited_count"]
        avg_latency_ms = ledger_data["avg_latency_ms"]
        daily = ledger_data["daily"]
        by_model = ledger_data["by_model"]
    else:
        total_api_calls = req_calls
        total_input = req_input
        total_output = req_output
        total_cached = req_cached
        estimated_cost_usd = round(req_cost, 6)
        error_count = req_errors
        rate_limited_count = 0
        avg_latency_ms = int(round(req_lat_sum / req_lat_n)) if req_lat_n else 0
        daily = sorted(req_daily.values(), key=lambda item: item["day"])
        by_model = []
        for m in req_models.values():
            lat_n = m.pop("_lat_n")
            lat_sum = m.pop("_lat_sum")
            m["avg_latency_ms"] = int(round(lat_sum / lat_n)) if lat_n else 0
            by_model.append(m)
        by_model.sort(key=lambda item: (item["input_tokens"] + item["output_tokens"], item["api_calls"]), reverse=True)

    top_skills = [{"skill": name, "total_count": cnt} for name, cnt in skill_counts.most_common(12)]
    top_tools = [{"tool": name, "total_count": cnt} for name, cnt in tool_counts.most_common(12)]

    peak_day: str | None = None
    peak_tokens = 0
    for d in daily:
        dtok = d["input_tokens"] + d["output_tokens"]
        if dtok > peak_tokens or (peak_day is None and d["api_calls"] > 0):
            peak_day = d["day"]
            peak_tokens = dtok

    total_sessions = len(session_ids)
    activity = {
        "active_days": len(daily),
        "sessions_per_day": round(total_sessions / period_days, 2),
        "peak_day": peak_day,
        "peak_tokens": peak_tokens,
        "top_model": by_model[0]["model"] if by_model else None,
        "top_tool": top_tools[0]["tool"] if top_tools else None,
    }

    return {
        "available": True,
        "period_days": period_days,
        "agent_id": norm_agent,
        "totals": {
            "total_sessions": total_sessions,
            "total_api_calls": total_api_calls,
            "total_input": total_input,
            "total_output": total_output,
            "total_cached": total_cached,
            "total_tokens": total_input + total_output,
            "estimated_cost_usd": estimated_cost_usd,
            "error_count": error_count,
            "rate_limited_count": rate_limited_count,
            "avg_latency_ms": avg_latency_ms,
        },
        "daily": daily,
        "by_model": by_model,
        "skills": {"top_skills": top_skills},
        "tools": {"top_tools": top_tools},
        "activity": activity,
    }
