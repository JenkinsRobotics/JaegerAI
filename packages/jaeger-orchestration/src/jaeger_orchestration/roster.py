"""Chief-of-Staff Specialist Bot Roster (OpenMausBot peer-roster pattern).

Stores named specialist subagents under `<state_dir>/bot_roster.json` so Jaeger (Chief of Staff)
can coordinate focused specialists (`coder`, `ops`, `researcher`, `creator`, plus any custom
specialists added by the owner or Jaeger) with persistent identities and clear routing hints.
"""

from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Mapping

__all__ = ["BotRoster", "SpecialistBot", "DEFAULT_SPECIALISTS"]

_SLUG_RE = re.compile(r"[^a-z0-9_-]+")


@dataclass
class SpecialistBot:
    bot_id: str
    name: str
    specialty: str
    instructions: str
    model_override: str = ""
    enabled: bool = True
    builtin: bool = False
    created_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "SpecialistBot":
        return cls(
            bot_id=str(raw.get("bot_id") or "").strip(),
            name=str(raw.get("name") or "").strip(),
            specialty=str(raw.get("specialty") or "").strip(),
            instructions=str(raw.get("instructions") or "").strip(),
            model_override=str(raw.get("model_override") or "").strip(),
            enabled=bool(raw.get("enabled", True)),
            builtin=bool(raw.get("builtin", False)),
            created_at=float(raw.get("created_at") or 0.0),
        )


DEFAULT_SPECIALISTS: tuple[dict[str, Any], ...] = (
    {
        "bot_id": "coder",
        "name": "Coder",
        "specialty": "Code, scripts, pipelines, debugging & tests",
        "instructions": (
            "You are Jaeger's Engineering & Code specialist. Write clean, tested code, run builds/tests "
            "immediately to verify your changes, and settle every task with exact file paths and test output."
        ),
        "builtin": True,
    },
    {
        "bot_id": "ops",
        "name": "Ops",
        "specialty": "SSH fleet, GPU/ComfyUI jobs, NAS, network & system diagnostics",
        "instructions": (
            "You are Jaeger's Fleet & Systems Ops specialist. Run builds, renders, model downloads, and "
            "diagnostics across authorized SSH hosts cleanly. Never write Windows drive paths locally on macOS; "
            "use remote_exec for Windows hosts. Use task_board_update(move='later', minutes=...) while waiting on long jobs."
        ),
        "builtin": True,
    },
    {
        "bot_id": "researcher",
        "name": "Researcher",
        "specialty": "Deep research, documentation, comparisons & audits",
        "instructions": (
            "You are Jaeger's Research specialist. Gather concrete, cited facts and concise structured findings "
            "without fluff or redundant re-reads."
        ),
        "builtin": True,
    },
    {
        "bot_id": "creator",
        "name": "Creator",
        "specialty": "Video pipelines, prompts, scripts, media & written drafts",
        "instructions": (
            "You are Jaeger's Creative & Media specialist. Draft scripts, storyboards, prompts, and media assets, "
            "staging drafts cleanly for owner review before any external publishing."
        ),
        "builtin": True,
    },
)


def _slugify(raw: str) -> str:
    clean = _SLUG_RE.sub("-", str(raw or "").strip().lower()).strip("-_")
    return clean[:32]


class BotRoster:
    """File-backed roster of named specialist subagents under `<state_dir>/bot_roster.json`."""

    def __init__(self, state_dir: Path | str) -> None:
        self._dir = Path(state_dir).expanduser().resolve()
        self._dir.mkdir(parents=True, exist_ok=True)
        self._path = self._dir / "bot_roster.json"
        self._lock = threading.RLock()
        self._ensure_seeded()

    def _ensure_seeded(self) -> None:
        with self._lock:
            if self._path.is_file():
                return
            now = time.time()
            bots = [
                SpecialistBot(
                    bot_id=d["bot_id"],
                    name=d["name"],
                    specialty=d["specialty"],
                    instructions=d["instructions"],
                    builtin=bool(d.get("builtin", True)),
                    created_at=now,
                )
                for d in DEFAULT_SPECIALISTS
            ]
            self._save_unlocked(bots)

    def _load_unlocked(self) -> list[SpecialistBot]:
        if not self._path.is_file():
            self._ensure_seeded()
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            raw_list = data.get("bots") if isinstance(data, Mapping) else data
            if isinstance(raw_list, list):
                out = [SpecialistBot.from_dict(x) for x in raw_list if isinstance(x, Mapping) and x.get("bot_id")]
                if out:
                    return out
        except (OSError, json.JSONDecodeError):
            pass
        return [SpecialistBot.from_dict(d) for d in DEFAULT_SPECIALISTS]

    def _save_unlocked(self, bots: list[SpecialistBot]) -> None:
        tmp = self._path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps({"version": 1, "bots": [b.to_dict() for b in bots]}, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        tmp.replace(self._path)

    def list_bots(self, *, enabled_only: bool = False) -> list[SpecialistBot]:
        with self._lock:
            bots = self._load_unlocked()
        return [b for b in bots if (b.enabled or not enabled_only)]

    def get(self, bot_id_or_name: str) -> SpecialistBot | None:
        needle = str(bot_id_or_name or "").strip().lower()
        if not needle:
            return None
        for b in self.list_bots():
            if b.bot_id.lower() == needle or b.name.lower() == needle:
                return b
        return None

    def upsert(
        self,
        *,
        bot_id: str = "",
        name: str,
        specialty: str,
        instructions: str = "",
        model_override: str = "",
        enabled: bool = True,
    ) -> SpecialistBot:
        clean_name = " ".join(str(name or "").split()).strip()[:60]
        if not clean_name:
            raise ValueError("Specialist name is required.")
        slug = _slugify(bot_id or clean_name)
        if not slug:
            raise ValueError("Invalid specialist bot_id.")
        clean_spec = " ".join(str(specialty or "").split()).strip()[:200]
        if not clean_spec:
            raise ValueError("Specialty description is required.")
        clean_instr = str(instructions or "").strip()[:1500] or f"You are Jaeger's {clean_name} specialist ({clean_spec}). Execute assigned tasks cleanly and report verified results."
        with self._lock:
            bots = self._load_unlocked()
            now = time.time()
            for idx, existing in enumerate(bots):
                if existing.bot_id == slug:
                    updated = SpecialistBot(
                        bot_id=slug,
                        name=clean_name,
                        specialty=clean_spec,
                        instructions=clean_instr,
                        model_override=str(model_override or "").strip()[:120],
                        enabled=bool(enabled),
                        builtin=existing.builtin,
                        created_at=existing.created_at or now,
                    )
                    bots[idx] = updated
                    self._save_unlocked(bots)
                    return updated
            created = SpecialistBot(
                bot_id=slug,
                name=clean_name,
                specialty=clean_spec,
                instructions=clean_instr,
                model_override=str(model_override or "").strip()[:120],
                enabled=bool(enabled),
                builtin=False,
                created_at=now,
            )
            bots.append(created)
            self._save_unlocked(bots)
            return created

    def pick_best_bot(self, text: str) -> SpecialistBot:
        """Simple deterministic router picking the best enabled specialist for a task description."""
        low = str(text or "").lower()
        bots = self.list_bots(enabled_only=True)
        by_id = {b.bot_id: b for b in bots}
        if any(k in low for k in ("ssh", "rackpc", "comfyui", "gpu", "render", "unas", "unifi", "nas", "docker", "server", "network", "vram", "tailscale", "download", "model")):
            if "ops" in by_id:
                return by_id["ops"]
        if any(k in low for k in ("code", "bug", "test", "pytest", "script", "refactor", "build", "python", "typescript", "api", "backend", "frontend", "pipeline", "fix")):
            if "coder" in by_id:
                return by_id["coder"]
        if any(k in low for k in ("storyboard", "video", "youtube", "script", "draft", "blog", "post", "creative", "avatar", "voice", "media")):
            if "creator" in by_id:
                return by_id["creator"]
        if any(k in low for k in ("research", "compare", "audit", "analyze", "investigate", "docs", "survey")):
            if "researcher" in by_id:
                return by_id["researcher"]
        return bots[0] if bots else SpecialistBot.from_dict(DEFAULT_SPECIALISTS[0])

    def render_prompt_roster(self) -> str:
        bots = self.list_bots(enabled_only=True)
        lines = [f"- `{b.bot_id}` ({b.name}): {b.specialty}" for b in bots]
        return "\n".join(lines)
