"""Persistent Goal Dossiers for multi-session autonomous execution.

Replaces amnesiac 600-character note handoffs with a compact, durable per-goal JSON dossier
under `<state_dir>/goal-state/<safe_id>.json` storing:
- verified_facts: environment / hardware / file facts already confirmed (never waste steps re-checking)
- failed_approaches: approaches that failed with root cause (never repeat Groundhog Day retries)
- next_action: the exact concrete first step to execute on the next autonomous burst
- artifacts: verified file paths, videos, reports, or commits produced so far
"""

from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Mapping

import logging
logger = logging.getLogger(__name__)

__all__ = ["GoalDossier", "GoalDossierStore", "parse_dossier_updates"]

_SAFE_ID_RE = re.compile(r"[^a-zA-Z0-9._-]+")
_MAX_FACTS = 12
_MAX_FAILED = 10
_MAX_ARTIFACTS = 15


_JUNK_ENTRY_RE = re.compile(r"^(?:none|n/a|na|null|nil|nothing|tbd|todo|\*+|_+|-+|`+)$", re.IGNORECASE)


def _clean_dossier_line(raw: Any, *, max_len: int = 260, min_alnum: int = 8) -> str:
    """Strip broken markdown edges and reject truncated/noise dossier fragments."""
    text = " ".join(str(raw or "").split()).strip()
    if not text:
        return ""
    # Strip stray leading/trailing markdown emphasis or unmatched backticks
    text = text.strip("*_` ").strip()
    if not text or _JUNK_ENTRY_RE.fullmatch(text):
        return ""
    alnum_count = sum(1 for ch in text if ch.isalnum())
    if alnum_count < min_alnum:
        return ""
    return text[:max_len]


def _dedupe_capped(items: list[str], new_items: list[str], *, limit: int) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in [*items, *new_items]:
        clean = _clean_dossier_line(raw, max_len=260, min_alnum=8)
        if not clean:
            continue
        key = clean.lower()[:90]
        if key in seen:
            continue
        seen.add(key)
        out.append(clean)
    return out[-limit:]


def parse_dossier_updates(text: str) -> dict[str, Any]:
    """Extract optional structured FACT / FAILED / NEXT / ARTIFACT directives from a worker summary."""
    facts: list[str] = []
    failed: list[str] = []
    artifacts: list[str] = []
    next_action = ""
    for raw_line in str(text or "").splitlines():
        line = raw_line.strip().lstrip("-*• ").strip()
        if not line:
            continue
        m_fact = re.match(r"^(?:\*\*)?FACT(?:\*\*)?\s*:\s*(.+)$", line, re.IGNORECASE)
        if m_fact:
            val = _clean_dossier_line(m_fact.group(1), max_len=260, min_alnum=8)
            if val:
                facts.append(val)
            continue
        m_fail = re.match(r"^(?:\*\*)?FAILED(?:\*\*)?\s*:\s*(.+)$", line, re.IGNORECASE)
        if m_fail:
            val = _clean_dossier_line(m_fail.group(1), max_len=260, min_alnum=8)
            if val:
                failed.append(val)
            continue
        m_art = re.match(r"^(?:\*\*)?ARTIFACT(?:\*\*)?\s*:\s*(.+)$", line, re.IGNORECASE)
        if m_art:
            val = _clean_dossier_line(m_art.group(1), max_len=260, min_alnum=5)
            if val:
                artifacts.append(val)
            continue
        m_next = re.match(r"^(?:\*\*)?(?:NEXT|NEXT_ACTION|Next step)(?:\*\*)?\s*:\s*(.+)$", line, re.IGNORECASE)
        if m_next:
            val = _clean_dossier_line(m_next.group(1), max_len=320, min_alnum=10)
            if val:
                next_action = val
    return {
        "facts": facts,
        "failed": failed,
        "artifacts": artifacts,
        "next_action": next_action,
    }


@dataclass
class GoalDossier:
    goal_id: str
    title: str = ""
    domain: str = "general"
    verified_facts: list[str] = field(default_factory=list)
    failed_approaches: list[str] = field(default_factory=list)
    next_action: str = ""
    artifacts: list[str] = field(default_factory=list)
    runs_count: int = 0
    last_run_at: float = 0.0
    last_summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], *, fallback_id: str = "") -> "GoalDossier":
        return cls(
            goal_id=str(data.get("goal_id") or fallback_id),
            title=str(data.get("title") or ""),
            domain=str(data.get("domain") or "general"),
            verified_facts=_dedupe_capped([], list(data.get("verified_facts") or []), limit=_MAX_FACTS),
            failed_approaches=_dedupe_capped([], list(data.get("failed_approaches") or []), limit=_MAX_FAILED),
            next_action=_clean_dossier_line(data.get("next_action") or "", max_len=320, min_alnum=10),
            artifacts=_dedupe_capped([], list(data.get("artifacts") or []), limit=_MAX_ARTIFACTS),
            runs_count=int(data.get("runs_count") or 0),
            last_run_at=float(data.get("last_run_at") or 0.0),
            last_summary=str(data.get("last_summary") or "")[:600],
        )


class GoalDossierStore:
    """Atomic, file-backed per-goal persistent dossier store (zero external daemons)."""

    def __init__(self, state_dir: Path | str) -> None:
        self._dir = Path(state_dir).expanduser().resolve() / "goal-state"
        self._dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    def _path(self, goal_id: str) -> Path:
        safe = _SAFE_ID_RE.sub("_", str(goal_id or "default").strip())[:80] or "default"
        return self._dir / f"{safe}.json"

    def load(self, goal_id: str, *, title: str = "", domain: str = "general") -> GoalDossier:
        with self._lock:
            p = self._path(goal_id)
            if p.is_file():
                try:
                    raw = json.loads(p.read_text(encoding="utf-8"))
                    if isinstance(raw, Mapping):
                        d = GoalDossier.from_dict(raw, fallback_id=goal_id)
                        if title and not d.title:
                            d.title = title
                        if domain and d.domain == "general":
                            d.domain = domain
                        return d
                except (OSError, json.JSONDecodeError) as exc:
                    logger.debug("load: suppressed %s: %s", type(exc).__name__, exc)
            return GoalDossier(goal_id=str(goal_id), title=title, domain=domain)

    def save(self, dossier: GoalDossier) -> GoalDossier:
        with self._lock:
            p = self._path(dossier.goal_id)
            tmp = p.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(dossier.to_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            tmp.replace(p)
            return dossier

    def record_run(
        self,
        goal_id: str,
        *,
        title: str = "",
        domain: str = "general",
        summary: str = "",
        extra_facts: list[str] | None = None,
        extra_failed: list[str] | None = None,
        extra_artifacts: list[str] | None = None,
        next_action: str | None = None,
    ) -> GoalDossier:
        with self._lock:
            d = self.load(goal_id, title=title, domain=domain)
            parsed = parse_dossier_updates(summary)
            d.title = title or d.title
            d.domain = domain or d.domain
            d.verified_facts = _dedupe_capped(d.verified_facts, [*(extra_facts or []), *parsed["facts"]], limit=_MAX_FACTS)
            d.failed_approaches = _dedupe_capped(d.failed_approaches, [*(extra_failed or []), *parsed["failed"]], limit=_MAX_FAILED)
            d.artifacts = _dedupe_capped(d.artifacts, [*(extra_artifacts or []), *parsed["artifacts"]], limit=_MAX_ARTIFACTS)
            if next_action is not None and next_action.strip():
                cleaned_next = _clean_dossier_line(next_action, max_len=320, min_alnum=10)
                if cleaned_next:
                    d.next_action = cleaned_next
            elif parsed["next_action"]:
                d.next_action = parsed["next_action"]
            d.runs_count += 1
            d.last_run_at = time.time()
            if summary.strip():
                d.last_summary = summary.strip()[:600]
            return self.save(d)

    def sanitize_all(self) -> int:
        """Reload and re-save every persisted dossier so legacy truncated/noise entries are cleaned."""
        cleaned = 0
        with self._lock:
            for path in sorted(self._dir.glob("*.json")):
                try:
                    raw = json.loads(path.read_text(encoding="utf-8"))
                    if not isinstance(raw, Mapping):
                        continue
                    d = GoalDossier.from_dict(raw, fallback_id=path.stem)
                    self.save(d)
                    cleaned += 1
                except (OSError, json.JSONDecodeError) as exc:
                    logger.debug("sanitize_all: suppressed %s: %s", type(exc).__name__, exc)
                    continue
        return cleaned

    def render_prompt_block(self, goal_id: str, *, title: str = "", domain: str = "general") -> str:
        d = self.load(goal_id, title=title, domain=domain)
        if d.runs_count == 0 and not (d.verified_facts or d.failed_approaches or d.next_action or d.artifacts):
            return ""
        lines = [f"PERSISTENT PROJECT DOSSIER (completed bursts={d.runs_count} — DO NOT re-check Verified Facts unless a command fails):"]
        if d.verified_facts:
            lines.append("Verified Facts:")
            lines.extend(f"  - {f}" for f in d.verified_facts[-8:])
        if d.failed_approaches:
            lines.append("Failed Approaches (DO NOT retry these):")
            lines.extend(f"  - {f}" for f in d.failed_approaches[-6:])
        if d.artifacts:
            lines.append("Existing Artifacts:")
            lines.extend(f"  - {a}" for a in d.artifacts[-8:])
        if d.next_action:
            lines.append(f"EXACT NEXT ACTION TO START IMMEDIATELY: {d.next_action}")
        return "\n".join(lines)
