"""Google Antigravity CLI (`agy`) discovery, live quota parsing, and JSON output adapter.

Uses the documented official `agy` CLI (`agy models`, `agy usage`,
`agy -p ... --output-format json --disable-slash-commands`) so JaegerAI can use
the user's existing Antigravity subscription buckets (Gemini 4 Neon / Carbon /
Hydrogen / Helium / Orchestrator and Claude Opus / Sonnet 5.5) with zero API keys
and live quota telemetry.

Layering invariant: lives in `jaeger-models` and imports only stdlib.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

__all__ = [
    "AGY_PREFIXES",
    "collapse_agy_model_families",
    "discover_agy_subscription_models",
    "find_agy_binary",
    "parse_agy_json_output",
    "parse_agy_models_output",
    "parse_agy_stream_line",
    "parse_agy_usage_output",
    "resolve_agy_effort_slug",
    "strip_agy_effort_suffix",
]

AGY_PREFIXES: tuple[str, ...] = ("agy:", "agy-gemini:", "agy-claude:", "agy-acp:")

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_SPINNER_PREFIX_RE = re.compile(r"^[⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏]\s*Fetching[^\n.]*\.{3}\s*")
_MODEL_LINE_RE = re.compile(r"^([a-z0-9][a-z0-9._-]{2,62})(?:\t+|\s{2,})(.+?)\s*$")
_USAGE_LINE_RE = re.compile(
    r"^(?P<pool>.+?)(?:\t+|\s{2,})(?P<window>(?:Weekly|Five Hour) Limit Remaining)(?:\t+|\s+)(?P<pct>\d{1,3})%(?:(?:\t+|\s+)(?P<reset>.+?))?\s*$"
)

# Common North American & UTC abbreviations emitted by `agy usage`.
_TZ_MAP: dict[str, str] = {
    "PST": "America/Los_Angeles",
    "PDT": "America/Los_Angeles",
    "MST": "America/Denver",
    "MDT": "America/Denver",
    "CST": "America/Chicago",
    "CDT": "America/Chicago",
    "EST": "America/New_York",
    "EDT": "America/New_York",
    "UTC": "UTC",
    "GMT": "UTC",
}

_CACHE_LOCK = threading.Lock()
_CACHE_TS: float = 0.0
_CACHE_ENTRIES: list[dict[str, Any]] = []


def find_agy_binary() -> str | None:
    found = shutil.which("agy")
    if found:
        return found
    for raw_dir in ("~/.local/bin", "/opt/homebrew/bin", "/usr/local/bin"):
        candidate = Path(raw_dir).expanduser() / "agy"
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def _strip_ansi(text: str) -> str:
    cleaned = _ANSI_RE.sub("", text or "")
    lines: list[str] = []
    for raw in cleaned.splitlines():
        # Terminal spinners overwrite the same line via carriage return (`\r`).
        s = raw.rsplit("\r", 1)[-1].strip()
        s = _SPINNER_PREFIX_RE.sub("", s).strip()
        if s and not s.startswith(("Fetching ", "Quota:")):
            lines.append(s)
    return "\n".join(lines)


def _parse_reset_timestamp(raw: str) -> tuple[str, float | None]:
    text = (raw or "").strip()
    if not text:
        return "", None
    # Non-TTY `agy usage` emits native ISO-8601 timestamps like `2026-12-23T17:05:30Z`.
    if "T" in text:
        try:
            iso_candidate = text[:-1] + "+00:00" if text.endswith("Z") else text
            dt = datetime.fromisoformat(iso_candidate)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.isoformat(), dt.timestamp()
        except ValueError:
            logger.debug("Could not parse ISO Antigravity reset time %r", text, exc_info=True)
    parts = text.split()
    tz_info: Any = timezone.utc
    dt_str = text
    if len(parts) == 3 and parts[2].upper() in _TZ_MAP:
        dt_str = f"{parts[0]} {parts[1]}"
        try:
            tz_info = ZoneInfo(_TZ_MAP[parts[2].upper()])
        except Exception:
            logger.debug("Falling back to local timezone for %s", parts[2], exc_info=True)
            tz_info = datetime.now().astimezone().tzinfo
    elif len(parts) == 2:
        tz_info = datetime.now().astimezone().tzinfo
    try:
        dt = datetime.strptime(dt_str, "%Y-%m-%d %H:%M").replace(tzinfo=tz_info)
        return dt.isoformat(), dt.timestamp()
    except ValueError:
        logger.debug("Could not parse Antigravity reset time %r", text, exc_info=True)
        return "", None


def parse_agy_models_output(stdout: str) -> list[tuple[str, str]]:
    """Parse `agy models` output into `(slug, label)` pairs."""
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for line in _strip_ansi(stdout).splitlines():
        m = _MODEL_LINE_RE.match(line.strip())
        if not m:
            continue
        slug, label = m.group(1).strip(), m.group(2).strip()
        if slug not in seen:
            seen.add(slug)
            out.append((slug, label))
    return out


def parse_agy_usage_output(stdout: str) -> dict[str, dict[str, Any]]:
    """Parse `agy usage` into normalized `provider_usage` dicts keyed by `gemini` / `claude`."""
    pools: dict[str, dict[str, Any]] = {}
    for line in _strip_ansi(stdout).splitlines():
        m = _USAGE_LINE_RE.match(line.strip())
        if not m:
            continue
        pool_raw = m.group("pool").strip().lower()
        key = "claude" if "claude" in pool_raw else ("gemini" if "gemini" in pool_raw else pool_raw)
        pct = max(0, min(100, int(m.group("pct"))))
        iso, epoch = _parse_reset_timestamp(m.group("reset") or "")
        bucket = pools.setdefault(key, {})
        if "five hour" in m.group("window").lower():
            bucket["five_hour_remaining_percent"] = pct
            if iso:
                bucket["five_hour_resets_at"] = iso
                bucket["five_hour_resets_at_epoch"] = epoch
        else:
            bucket["weekly_remaining_percent"] = pct
            if iso:
                bucket["weekly_resets_at"] = iso
                bucket["weekly_resets_at_epoch"] = epoch

    normalized: dict[str, dict[str, Any]] = {}
    for key, info in pools.items():
        fh = info.get("five_hour_remaining_percent")
        wk = info.get("weekly_remaining_percent")
        if fh is None and wk is None:
            continue
        # Surface the binding (tightest) remaining window so quota strips stay honest.
        if fh == 0:
            rem, iso, ep = 0, info.get("five_hour_resets_at", ""), info.get("five_hour_resets_at_epoch")
        elif wk == 0:
            rem, iso, ep = 0, info.get("weekly_resets_at", ""), info.get("weekly_resets_at_epoch")
        elif fh is not None and wk is not None:
            if wk <= fh:
                rem, iso, ep = wk, info.get("weekly_resets_at", ""), info.get("weekly_resets_at_epoch")
            else:
                rem, iso, ep = fh, info.get("five_hour_resets_at", ""), info.get("five_hour_resets_at_epoch")
        elif fh is not None:
            rem, iso, ep = fh, info.get("five_hour_resets_at", ""), info.get("five_hour_resets_at_epoch")
        else:
            rem, iso, ep = wk, info.get("weekly_resets_at", ""), info.get("weekly_resets_at_epoch")
        entry: dict[str, Any] = {
            "remaining_percent": float(rem),
            "source": "agy_usage_live",
        }
        if iso:
            entry["resets_at"] = iso
        if ep is not None:
            entry["resets_at_epoch"] = ep
        for extra in (
            "five_hour_remaining_percent",
            "five_hour_resets_at",
            "weekly_remaining_percent",
            "weekly_resets_at",
        ):
            if extra in info:
                entry[extra] = info[extra]
        normalized[key] = entry
    return normalized


def _run_agy_subcommand(binary: str, subcommand: str, timeout_s: float = 12.0) -> str:
    from .cli_subscription_binary import scrub_subscription_cli_env

    env = scrub_subscription_cli_env()
    try:
        proc = subprocess.run(
            [binary, subcommand],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            env=env,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        logger.debug("`agy %s` timed out or failed to execute", subcommand, exc_info=True)
        return ""
    if proc.returncode != 0:
        logger.debug("`agy %s` exited with code %s", subcommand, proc.returncode)
        return ""
    return (proc.stdout or "") + "\n" + (proc.stderr or "")


def _agy_model_sort_key(item: tuple[str, str]) -> tuple[int, int, int, str]:
    """Order Antigravity models newest/highest-tier first (`Neon -> Carbon -> Hydrogen -> Helium`, `Opus -> Sonnet`)."""
    slug = str(item[0] or "").strip().lower()
    if slug.startswith("claude-"):
        family_rank = 0 if "opus" in slug else (1 if "sonnet" in slug else (2 if "haiku" in slug else 3))
    else:
        family_rank = (
            0 if "neon" in slug else
            1 if "carbon" in slug else
            2 if "hydrogen" in slug else
            3 if "helium" in slug else
            4 if "orchestrator" in slug else 5
        )
    tier_rank = (
        0 if slug.endswith("-xhigh") else
        1 if slug.endswith("-high") else
        2 if slug.endswith("-medium") else
        3 if slug.endswith("-low") else 4
    )
    # Extract version major/minor inverted so newer versions sort first.
    m = re.search(r"(\d+)[.-](\d+)", slug)
    if m:
        ver_rank = -(int(m.group(1)) * 100 + int(m.group(2)))
    else:
        m1 = re.search(r"-(\d+)-", slug)
        ver_rank = -(int(m1.group(1)) * 100) if m1 else 0
    return (family_rank, ver_rank, tier_rank, slug)


_AGY_EFFORT_ORDER: tuple[str, ...] = ("low", "medium", "high", "xhigh")
_AGY_EFFORT_SUFFIX_RE = re.compile(r"^(?P<base>.+)-(?P<effort>xhigh|high|medium|low)$", re.IGNORECASE)
_AGY_LABEL_EFFORT_RE = re.compile(r"\s*\((?:xhigh|high|medium|low)\)\s*$", re.IGNORECASE)
_AGY_EFFORT_FAMILY_BASE_RE = re.compile(
    r"^(?:gemini-(?:\d+-)?(?:neon|carbon|hydrogen|helium)|claude-(?:opus|sonnet|haiku)-[0-9.-]+)$",
    re.IGNORECASE,
)


def strip_agy_effort_suffix(slug: str) -> tuple[str, str | None]:
    """Return ``(base_family_slug, effort_or_None)`` for an Antigravity model slug."""
    clean = str(slug or "").strip()
    if not clean:
        return "", None
    m = _AGY_EFFORT_SUFFIX_RE.match(clean)
    if m:
        return m.group("base"), m.group("effort").lower()
    return clean, None


def resolve_agy_effort_slug(slug: str, effort: str | None) -> str:
    """Resolve a clean or effort-suffixed Antigravity slug to the wire slug `agy` CLI expects."""
    clean_slug = str(slug or "").strip()
    if not clean_slug:
        return clean_slug
    base, existing_effort = strip_agy_effort_suffix(clean_slug)
    is_known_family = existing_effort is not None or bool(_AGY_EFFORT_FAMILY_BASE_RE.match(base))
    if not is_known_family or "orchestrator" in base.lower():
        return clean_slug

    raw_effort = str(effort or "").strip().lower()
    if not raw_effort:
        mapped = existing_effort or "high"
    elif raw_effort in ("none", "off", "disable", "disabled", "false", "0"):
        # Antigravity CLI requires a tier suffix on effort families; fall back to lowest tier.
        mapped = existing_effort or "low"
    else:
        mapped = {
            "minimal": "low",
            "min": "low",
            "low": "low",
            "med": "medium",
            "medium": "medium",
            "default": "medium",
            "high": "high",
            "xhigh": "xhigh",
            "max": "xhigh",
            "ultra": "xhigh",
        }.get(raw_effort, existing_effort or "high")

    low_base = base.lower()
    # Claude and Gemini Carbon Antigravity models expose low/medium/high (no xhigh suffix).
    if mapped == "xhigh" and (low_base.startswith("claude-") or "carbon" in low_base):
        mapped = "high"
    return f"{base}-{mapped}"


def collapse_agy_model_families(parsed_models: list[tuple[str, str]]) -> list[dict[str, Any]]:
    """Collapse `-low/-medium/-high/-xhigh` Antigravity rows into one clean base model with `supported_efforts`."""
    grouped: dict[str, list[tuple[str, str, str | None]]] = {}
    order: list[str] = []
    for slug, label in parsed_models:
        base, effort = strip_agy_effort_suffix(slug)
        if base not in grouped:
            grouped[base] = []
            order.append(base)
        grouped[base].append((slug, label, effort))

    families: list[dict[str, Any]] = []
    for base in order:
        variants = grouped[base]
        effort_map = {eff: s for s, _lbl, eff in variants if eff is not None}
        if effort_map:
            preferred = next((e for e in ("high", "medium", "xhigh", "low") if e in effort_map), next(iter(effort_map)))
            canonical_slug = effort_map[preferred]
            raw_label = next((lbl for s, lbl, _ in variants if s == canonical_slug), variants[0][1])
            clean_label = _AGY_LABEL_EFFORT_RE.sub("", raw_label).strip() or raw_label
            efforts = [e for e in _AGY_EFFORT_ORDER if e in effort_map]
            families.append(
                {
                    "slug": base,
                    "default_slug": canonical_slug,
                    "family": base,
                    "label": clean_label,
                    "supported_efforts": efforts,
                    "effort_slugs": {e: effort_map[e] for e in efforts},
                }
            )
        else:
            slug, label, _ = variants[0]
            families.append({"slug": slug, "family": base, "label": label})
    return families


def discover_agy_subscription_models(*, cache_ttl_s: float = 60.0, force_refresh: bool = False) -> list[dict[str, Any]]:
    """Discover live Antigravity CLI models and quota buckets with a 60s cache."""
    global _CACHE_TS, _CACHE_ENTRIES
    binary = find_agy_binary()
    if not binary:
        return []
    now = time.monotonic()
    with _CACHE_LOCK:
        if not force_refresh and _CACHE_ENTRIES and (now - _CACHE_TS) < cache_ttl_s:
            return [dict(item) for item in _CACHE_ENTRIES]

    models_out = _run_agy_subcommand(binary, "models")
    parsed_models = parse_agy_models_output(models_out)
    if not parsed_models:
        with _CACHE_LOCK:
            return [dict(item) for item in _CACHE_ENTRIES]

    usage_out = _run_agy_subcommand(binary, "usage")
    usage_by_pool = parse_agy_usage_output(usage_out)

    gemini_models = sorted([(s, lbl) for s, lbl in parsed_models if not s.startswith("claude-")], key=_agy_model_sort_key)
    claude_models = sorted([(s, lbl) for s, lbl in parsed_models if s.startswith("claude-")], key=_agy_model_sort_key)

    entries: list[dict[str, Any]] = []
    for fam in [*collapse_agy_model_families(gemini_models), *collapse_agy_model_families(claude_models)]:
        slug = str(fam["slug"])
        is_claude = slug.startswith("claude-")
        provider = "agy-claude" if is_claude else "agy-gemini"
        pool_usage = usage_by_pool.get("claude" if is_claude else "gemini")
        row: dict[str, Any] = {
            "id": f"{provider}:{slug}",
            "provider": provider,
            "label": str(fam["label"]),
            "available": True,
            "billing_mode": "included",
            "auth_method": "subscription_cli",
        }
        if fam.get("supported_efforts"):
            row["supported_efforts"] = list(fam["supported_efforts"])
        if fam.get("effort_slugs"):
            row["effort_slugs"] = dict(fam["effort_slugs"])
        if pool_usage:
            row["provider_usage"] = dict(pool_usage)
        entries.append(row)

    with _CACHE_LOCK:
        _CACHE_TS = time.monotonic()
        _CACHE_ENTRIES = [dict(item) for item in entries]
    return entries


def parse_agy_stream_line(raw_line: str) -> dict[str, Any] | None:
    """Parse one NDJSON event emitted by `agy -p ... --output-format stream-json`."""
    line = (raw_line or "").strip()
    if not line.startswith("{"):
        return None
    try:
        ev = json.loads(line)
    except ValueError:
        logger.debug("Skipping non-JSON Antigravity stream line", exc_info=True)
        return None
    if not isinstance(ev, dict):
        return None
    kind = str(ev.get("event") or "")
    if kind == "step_update":
        upd = ev.get("step_update")
        if not isinstance(upd, dict):
            return None
        stype = str(upd.get("step_type") or "")
        text_delta = str(upd.get("text_delta") or "")
        thought_delta = str(upd.get("thinking_delta") or upd.get("thought_delta") or "")
        if stype == "agent_response" and text_delta:
            return {"kind": "text", "text": text_delta}
        if thought_delta:
            return {"kind": "thinking", "text": thought_delta}
        return None
    if kind == "result":
        res = ev.get("result")
        if not isinstance(res, dict):
            return None
        status = str(res.get("status") or "").upper()
        if status and status not in ("SUCCESS", "OK"):
            err = res.get("error") or res.get("message") or res.get("response") or status
            raise RuntimeError(f"Antigravity subscription error: {err}")
        raw_usage = res.get("usage") if isinstance(res.get("usage"), dict) else {}
        return {
            "kind": "result",
            "text": str(res.get("response") or res.get("result") or "").strip(),
            "usage": {
                "prompt_tokens": int(raw_usage.get("input_tokens") or 0),
                "completion_tokens": int(raw_usage.get("output_tokens") or 0),
                "cached_tokens": int(raw_usage.get("cache_read_tokens") or 0),
            },
        }
    return None


def parse_agy_json_output(stdout: str) -> tuple[str, dict[str, int]]:
    """Parse JSON returned by `agy -p ... --output-format json`."""
    text = (stdout or "").strip()
    if not text:
        return "", {}
    for candidate in reversed(text.splitlines()):
        line = candidate.strip()
        if not line.startswith("{"):
            continue
        try:
            data = json.loads(line)
        except ValueError:
            logger.debug("Skipping non-JSON Antigravity stdout line", exc_info=True)
            continue
        if not isinstance(data, dict):
            continue
        status = str(data.get("status") or "").upper()
        if status and status not in ("SUCCESS", "OK"):
            err = data.get("error") or data.get("message") or data.get("response") or status
            raise RuntimeError(f"Antigravity subscription error: {err}")
        resp = str(data.get("response") or data.get("result") or "").strip()
        raw_usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        usage = {
            "prompt_tokens": int(raw_usage.get("input_tokens") or 0),
            "completion_tokens": int(raw_usage.get("output_tokens") or 0),
            "cached_tokens": int(raw_usage.get("cache_read_tokens") or 0),
        }
        return resp, usage
    return text, {}
