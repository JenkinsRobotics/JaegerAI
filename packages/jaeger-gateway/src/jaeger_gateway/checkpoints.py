"""Smart dynamic conversation checkpoints for Jaeger Gateway.

Turns a long continuous master chat into high-level Project & Milestone checkpoints
(filtering out short follow-ups, background job spam, and aborted turns) so the
side navigation rail highlights meaningful workstreams and user-pinned checkpoints
rather than every individual message.
"""
from __future__ import annotations

import json
import re
import time
from typing import Any, Sequence
import logging
logger = logging.getLogger(__name__)

_NOISE_USER_RE = re.compile(
    r"^(?:\[SCHEDULED JOB FIRED NOW|yes|yeah|yep|no|nope|ok|okay|sure|continue|go ahead|"
    r"try again|do it|why|how so|hows? it going|status|update|what time is it\??|check the clock|"
    r"[\W_]{1,4})[.!? ]*$",
    re.IGNORECASE,
)

_STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "but", "by", "can", "check", "could",
    "do", "does", "for", "from", "get", "going", "got", "have", "here", "how", "i",
    "if", "im", "in", "into", "is", "it", "its", "just", "know", "let", "like", "make",
    "me", "my", "need", "not", "now", "of", "ok", "okay", "on", "or", "our", "out",
    "please", "right", "see", "should", "so", "some", "still", "sure", "that", "the",
    "their", "them", "then", "there", "these", "they", "thing", "things", "this", "to",
    "up", "us", "use", "want", "was", "we", "what", "when", "where", "which", "who",
    "will", "with", "would", "yeah", "yes", "you", "your",
})

# High-signal project/workstream detectors (ordered specific -> general).
_PROJECT_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Storage & Backups", re.compile(r"\b(?:nas|sha256|manifest|backup|storage|archive|checksum)\b", re.I)),
    ("Mail & Inbox Triage", re.compile(r"\b(?:mail|mailbox|mailboxes|inbox|email|yahoo|gmail|triage)\b", re.I)),
    ("Life OS & Productivity", re.compile(r"\b(?:life\s*os|reminders?|apple\s*notes?|para|maslow|dock|calendar)\b", re.I)),
    ("Creative & Worldbuilding", re.compile(r"\b(?:worldbuilding|lore|world\s*map|storyboard|spatial|channels?)\b", re.I)),
    ("Avatar & Nexus UI", re.compile(r"\b(?:avatar|pill-?bot|visor|blender|vrm|vita|sidebar|spell|composer|webui|nexus|hud|clock)\b", re.I)),
    ("Jaeger Platform", re.compile(r"\b(?:jaeger|gateway|sqlite|commit|release|version|droid|cognition|memory|tool|skill|plugin|homeclaw)\b", re.I)),
)


def _clean_text(raw: str) -> str:
    txt = str(raw or "").strip()
    if txt.startswith("[In character: ") and "]\n\n" in txt:
        txt = txt.split("]\n\n", 1)[1].strip()
    return re.sub(r"\s+", " ", txt)


def _keywords(text: str) -> set[str]:
    words = re.findall(r"[a-zA-Z0-9_-]{3,}", text.lower())
    return {w for w in words if w not in _STOPWORDS}


def detect_project(text: str) -> str:
    for project, pat in _PROJECT_RULES:
        if pat.search(text):
            return project
    return "General"


def _make_title(text: str, project: str) -> str:
    cleaned = re.sub(
        r"^(?:hey\s+jaeger[,! ]*|can you|could you|please|i want (?:you )?to|let'?s|ok(?:ay)?[, ]*|so[, ]*)\s*",
        "",
        text,
        flags=re.I,
    ).strip()
    first_clause = re.split(r"(?:[.!?]\s+|\n)", cleaned)[0].strip()
    words = first_clause.split()
    if len(words) > 7:
        title = " ".join(words[:7]).rstrip(",;:") + "…"
    else:
        title = " ".join(words).rstrip(",;:")
    if not title or len(title) < 4:
        return project if project != "General" else "Conversation milestone"
    return title[0].upper() + title[1:]


def _is_substantive_user_turn(text: str) -> bool:
    if not text or len(text) < 10:
        return False
    if text.startswith("[SCHEDULED JOB FIRED NOW"):
        return False
    if _NOISE_USER_RE.match(text):
        return False
    return len(_keywords(text)) >= 2


def build_heuristic_checkpoints(
    messages: Sequence[dict[str, Any]],
    *,
    existing: Sequence[dict[str, Any]] = (),
    max_auto: int = 12,
) -> dict[str, Any]:
    """Group a session's messages into high-level project/milestone checkpoints.

    Preserves all user-pinned checkpoints (`pinned=True`) and clusters remaining
    substantive turns by project shift, topic divergence, or time gap (>35 min).
    """
    pinned_by_mid: dict[int, dict[str, Any]] = {}
    for cp in existing:
        if not isinstance(cp, dict) or not cp.get("pinned"):
            continue
        try:
            mid = int(cp.get("message_id") or 0)
        except (TypeError, ValueError):
            logger.debug("Suppressed exception", exc_info=True)
            continue
        if mid > 0:
            pinned_by_mid[mid] = {
                "id": str(cp.get("id") or f"cp_{mid}"),
                "message_id": mid,
                "title": str(cp.get("title") or "Pinned checkpoint")[:80],
                "project": str(cp.get("project") or "Pinned")[:40],
                "summary": str(cp.get("summary") or "")[:160],
                "turns": max(1, int(cp.get("turns") or 1)),
                "pinned": True,
                "auto": False,
                "created_at": float(cp.get("created_at") or time.time()),
            }

    clusters: list[dict[str, Any]] = []
    last_ts: float = 0.0
    last_keys: set[str] = set()

    for row in messages:
        if row.get("role") != "user":
            continue
        mid = int(row.get("id") or 0)
        if mid <= 0:
            continue
        text = _clean_text(str(row.get("content") or row.get("text") or ""))
        if not text or text.startswith("[SCHEDULED JOB FIRED NOW"):
            continue
        ts = float(row.get("created_at") or 0.0)
        substantive = _is_substantive_user_turn(text)
        keys = _keywords(text)
        proj = detect_project(text)

        if not clusters:
            if not substantive:
                continue
            clusters.append({
                "id": f"cp_{mid}",
                "message_id": mid,
                "title": _make_title(text, proj),
                "project": proj,
                "summary": text[:140] + ("…" if len(text) > 140 else ""),
                "turns": 1,
                "pinned": mid in pinned_by_mid,
                "auto": True,
                "created_at": ts or time.time(),
                "_keys": set(keys),
            })
            last_ts = ts
            last_keys = keys
            continue

        cur = clusters[-1]
        if not substantive:
            cur["turns"] += 1
            if ts:
                last_ts = ts
            continue

        time_gap = (ts - last_ts) if (ts and last_ts) else 0.0
        overlap = len(keys & (cur["_keys"] | last_keys))
        denom = max(1, min(len(keys), len(cur["_keys"]) or 1))
        sim = overlap / denom

        same_project = (proj != "General" and proj == cur["project"])
        project_shift = (proj != "General" and cur["project"] != "General" and proj != cur["project"])

        # Start a new checkpoint only on a clear project shift, long time gap (>35m), or low similarity after >=2 turns.
        should_split = (
            project_shift
            or time_gap >= 2100.0
            or (not same_project and sim < 0.16 and cur["turns"] >= 2)
        )
        if should_split:
            clusters.append({
                "id": f"cp_{mid}",
                "message_id": mid,
                "title": _make_title(text, proj),
                "project": proj,
                "summary": text[:140] + ("…" if len(text) > 140 else ""),
                "turns": 1,
                "pinned": mid in pinned_by_mid,
                "auto": True,
                "created_at": ts or time.time(),
                "_keys": set(keys),
            })
        else:
            cur["turns"] += 1
            if proj != "General" and cur["project"] == "General":
                cur["project"] = proj
            cur["_keys"] = (cur["_keys"] | keys) if len(cur["_keys"]) < 40 else cur["_keys"]

        if ts:
            last_ts = ts
        if keys:
            last_keys = keys

    # Keep at most `max_auto` auto checkpoints (always keeping the first milestone + most recent ones).
    cleaned_auto: list[dict[str, Any]] = []
    for c in clusters:
        c.pop("_keys", None)
        if c["message_id"] not in pinned_by_mid:
            cleaned_auto.append(c)

    if len(cleaned_auto) > max_auto:
        cleaned_auto = [cleaned_auto[0], *cleaned_auto[-(max_auto - 1):]]

    merged_map: dict[int, dict[str, Any]] = {c["message_id"]: c for c in cleaned_auto}
    merged_map.update(pinned_by_mid)
    final_list = [merged_map[k] for k in sorted(merged_map.keys())]

    active_project = "General"
    for cp in reversed(final_list):
        if cp.get("project") and cp["project"] != "General":
            active_project = cp["project"]
            break
    if active_project == "General" and final_list:
        active_project = final_list[-1]["title"]

    return {
        "active_project": active_project,
        "checkpoints": final_list,
    }


def merge_ai_checkpoints(
    raw_json: str,
    *,
    valid_message_ids: set[int],
    fallback: dict[str, Any],
    existing_pinned: Sequence[dict[str, Any]] = (),
) -> dict[str, Any]:
    """Parse LLM-generated checkpoint JSON safely and merge with pinned checkpoints."""
    text = str(raw_json or "").strip()
    m = re.search(r"\{[\s\S]*\}", text)
    if not m:
        return fallback
    try:
        parsed = json.loads(m.group(0))
    except ValueError:
        return fallback
    if not isinstance(parsed, dict):
        return fallback
    raw_items = parsed.get("checkpoints")
    if not isinstance(raw_items, list) or not raw_items:
        return fallback

    pinned_map = {
        int(cp["message_id"]): dict(cp)
        for cp in existing_pinned
        if isinstance(cp, dict) and cp.get("pinned") and int(cp.get("message_id") or 0) > 0
    }
    out_map: dict[int, dict[str, Any]] = {}
    for item in raw_items[:14]:
        if not isinstance(item, dict):
            continue
        try:
            mid = int(item.get("message_id") or 0)
        except (TypeError, ValueError):
            logger.debug("Suppressed exception", exc_info=True)
            continue
        if mid <= 0 or (valid_message_ids and mid not in valid_message_ids):
            continue
        title = str(item.get("title") or "").strip()[:80]
        if not title:
            continue
        project = str(item.get("project") or "General").strip()[:40] or "General"
        summary = str(item.get("summary") or "").strip()[:160]
        out_map[mid] = {
            "id": f"cp_{mid}",
            "message_id": mid,
            "title": title,
            "project": project,
            "summary": summary,
            "turns": max(1, int(item.get("turns") or 1)),
            "pinned": False,
            "auto": True,
            "created_at": time.time(),
        }

    if not out_map:
        return fallback
    out_map.update(pinned_map)
    final_list = [out_map[k] for k in sorted(out_map.keys())]
    active_project = str(parsed.get("active_project") or "").strip()[:48]
    if not active_project:
        active_project = fallback.get("active_project") or (final_list[-1]["project"] if final_list else "General")
    return {
        "active_project": active_project,
        "checkpoints": final_list,
    }
