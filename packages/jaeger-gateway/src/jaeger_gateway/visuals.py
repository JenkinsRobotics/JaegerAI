"""Structured inline visual extraction & prompt guidance for Jaeger Gateway replies.

Keeps visual metadata (Mermaid diagrams, authorized local Library/media artifacts,
and measured comparison tables/charts) attached to persisted assistant messages so
visuals survive reload across Main Chat, Dispatch, and voice sessions.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
import re
from typing import Any

AUTHORIZED_MEDIA_PREFIXES = (
    "/v1/library/",
    "/workspace-api/v1/library/",
    "/agent/media/",
    "/agent/upload/",
)

_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})\s*([^`]*)$")
_CLOSE = re.compile(r"^ {0,3}(`{3,}|~{3,})\s*$")


def _mermaid_sources(text: str):
    """Mirror Nexus fence boundaries. Ignore examples nested in code and incomplete replies."""
    lines = text.replace("\r\n", "\n").split("\n")
    marker = ""
    start = 0
    mermaid = False
    for index, line in enumerate(lines):
        if not marker:
            match = _FENCE.match(line)
            if match:
                marker, lang = match.groups()
                start = index + 1
                mermaid = lang.strip().lower() == "mermaid"
            continue
        close = _CLOSE.match(line)
        if close and close[1].startswith(marker):
            if mermaid:
                yield "\n".join(lines[start:index]).strip()
            marker = ""


_MARKDOWN_IMAGE_RE = re.compile(
    r"!\[([^\]]*)\]\(([^)\s]+)\)",
)

INLINE_VISUALS_PROMPT_GUIDE = (
    "\nInline visuals (diagrams, tables, charts, artifacts): Only include a visual when it earns its space and makes "
    "the answer clearer than plain prose; keep simple answers plain text. "
    "When answering 'how does this work?', 'where does it break?', or tracing a multi-path flow (such as voice, routing, "
    "or pipeline paths), include a compact fenced ```mermaid flowchart (`flowchart LR` or `flowchart TD`) with the key "
    "branches or failure point clearly labeled; quote node labels containing parentheses or brackets (`A[\"Step (detail)\"]`), "
    "and explicitly label what you verified in code vs anything proposed. "
    "When comparing options ('which option should I pick?'), use a compact Markdown table covering only the differences "
    "that drive the decision. "
    "When showing performance or benchmarks ('did it get faster?'), cite only real measured numbers with explicit units "
    "and test conditions—never invent measurements. "
    "When referencing saved screenshots, renders, or Library artifacts, use authorized local paths (`/v1/library/...` or "
    "`/agent/media/...`) or `send_chat_media`; never embed external tracking image URLs. "
    "When your reply includes a diagram or table, open with a brief 1–2 sentence plain-language takeaway before the visual "
    "so spoken voice playback sounds crisp while the visual renders inline."
)


def is_authorized_artifact_url(raw: str) -> bool:
    s = str(raw or "").strip()
    if not s or ".." in s or "\n" in s or "\r" in s:
        return False
    return any(s.startswith(prefix) for prefix in AUTHORIZED_MEDIA_PREFIXES)


def infer_mermaid_title(source: str) -> str:
    first = ""
    for line in source.splitlines():
        s = line.strip()
        if not s or s.startswith("%%"):
            continue
        first = s.lower()
        break
    if first.startswith("sequencediagram"):
        return "Sequence diagram"
    if first.startswith("statediagram"):
        return "State diagram"
    if first.startswith(("flowchart", "graph")):
        return "Flow diagram"
    return "Diagram"


def _mermaid_fallback_text(source: str, max_chars: int = 280) -> str:
    compact = re.sub(r"\s+", " ", source).strip()
    return compact[:max_chars] + ("…" if len(compact) > max_chars else "")


def merge_reply_media(published: Any, returned: Any) -> list[dict[str, Any]]:
    """Keep one attachment per URL, preferring the first published by a tool."""
    output: list[dict[str, Any]] = []
    seen: set[str] = set()
    for group in (published, returned):
        if not isinstance(group, (list, tuple)):
            continue
        for candidate in group:
            if not isinstance(candidate, Mapping):
                continue
            url = str(candidate.get("url") or "").strip()
            if url and url not in seen:
                seen.add(url)
                output.append(dict(candidate))
    return output


def extract_reply_visuals(
    content: str,
    media: Sequence[Mapping[str, Any]] | None = None,
    existing: Sequence[Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Extract structured, reload-safe visual metadata from an assistant reply."""
    visuals: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    def _add(item: dict[str, Any]) -> None:
        kind = str(item.get("kind") or "").strip()
        if not kind:
            return
        key = f"{kind}|{str(item.get('url') or '').strip()}|{str(item.get('source') or '').strip()}|{str(item.get('title') or '').strip()}"
        if key in seen_keys:
            return
        seen_keys.add(key)
        visuals.append(item)

    for raw in existing or ():
        if isinstance(raw, Mapping) and raw.get("kind"):
            _add(dict(raw))

    text = str(content or "")
    for idx, source in enumerate(_mermaid_sources(text), start=1):
        if not source:
            continue
        title = infer_mermaid_title(source)
        if idx > 1:
            title = f"{title} {idx}"
        _add({
            "kind": "mermaid",
            "title": title,
            "source": source,
            "fallback_text": _mermaid_fallback_text(source),
        })

    for match in _MARKDOWN_IMAGE_RE.finditer(text):
        alt = match.group(1).strip()
        url = match.group(2).strip()
        if not is_authorized_artifact_url(url):
            continue
        _add({
            "kind": "artifact",
            "title": alt or "Artifact",
            "caption": alt,
            "url": url,
            "fallback_text": alt or url,
        })

    for raw_media in media or ():
        if not isinstance(raw_media, Mapping):
            continue
        url = str(raw_media.get("url") or "").strip()
        if not url and raw_media.get("session_id") and raw_media.get("name"):
            url = f"/agent/media/{raw_media['session_id']}/{raw_media['name']}"
        if not is_authorized_artifact_url(url):
            continue
        title = str(raw_media.get("title") or raw_media.get("name") or "Artifact").strip()
        caption = str(raw_media.get("caption") or "").strip()
        _add({
            "kind": "artifact",
            "title": title,
            "caption": caption or title,
            "url": url,
            "fallback_text": caption or title or url,
        })

    return visuals
