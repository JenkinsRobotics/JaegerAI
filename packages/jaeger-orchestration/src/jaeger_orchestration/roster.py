"""Chief-of-Staff Specialist Bot Roster (OpenMausBot peer-roster pattern).

Stores named specialist subagents under `<state_dir>/bot_roster.json` so Jaeger (Chief of Staff)
can coordinate focused specialists (`coder`, `ops`, `researcher`, `creator`, plus any custom
specialists added by the owner or Jaeger) with persistent identities and clear routing hints.
"""

from __future__ import annotations

import json
import logging

logger = logging.getLogger(__name__)
import re
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

__all__ = [
    "BotRoster",
    "KNOWN_RUNNER_IDS",
    "SpecialistBot",
    "DEFAULT_SPECIALISTS",
    "VALID_APPROVAL_LEVELS",
    "VALID_BOT_BACKENDS",
    "VALID_BOT_KINDS",
    "VALID_SEND_POLICIES",
    "bot_priority_tier",
    "sort_bots_by_priority",
]

_SLUG_RE = re.compile(r"[^a-z0-9_-]+")
KNOWN_RUNNER_IDS = frozenset({"hermes", "antigravity", "codex"})
VALID_APPROVAL_LEVELS = frozenset({"ask_on_write", "auto_accept_edits", "workspace_sandbox", "full_access"})
VALID_SEND_POLICIES = frozenset({"ask", "allow_connected"})
VALID_BOT_BACKENDS = frozenset({"jaeger_loop", "acp"})
VALID_BOT_KINDS = frozenset({"agent", "runner"})


def bot_priority_tier(bot: Any) -> tuple[int, str]:
    """Return ``(priority_tier, tier_label)`` enforcing native built-in agents before runners.

    Tier 1 (``native_agent``): built-in or custom ``jaeger_loop`` agents using Jaeger's configured providers.
    Tier 2 (``overflow_runner``): in-process runner profiles (secondary overflow / explicit use).
    Tier 3 (``external_runner``): external third-party ACP/CLI runners (quota fallback / explicit use).
    """
    if isinstance(bot, Mapping):
        bid = str(bot.get("bot_id") or bot.get("agent_id") or bot.get("id") or "").strip().lower()
        kind = str(bot.get("kind") or "agent").strip().lower()
        backend = str(bot.get("backend") or "jaeger_loop").strip().lower()
    else:
        bid = str(getattr(bot, "bot_id", "") or getattr(bot, "agent_id", "") or "").strip().lower()
        kind = str(getattr(bot, "kind", "agent") or "agent").strip().lower()
        backend = str(getattr(bot, "backend", "jaeger_loop") or "jaeger_loop").strip().lower()
    if backend == "acp":
        return (3, "external_runner")
    if kind == "runner" or bid in KNOWN_RUNNER_IDS:
        return (2, "overflow_runner")
    return (1, "native_agent")


def sort_bots_by_priority(bots: Sequence[Any]) -> list[Any]:
    """Stable-sort workers by delegation priority tier (Tier 1 native agents first)."""
    return sorted(bots, key=lambda b: bot_priority_tier(b)[0])


def _clean_kind(raw: Any, default: str = "agent") -> str:
    val = str(raw or "").strip().lower()
    return val if val in VALID_BOT_KINDS else default


def _clean_aliases(raw: Any) -> tuple[str, ...]:
    if not isinstance(raw, (list, tuple, set, frozenset)):
        return ()
    seen: list[str] = []
    for item in raw:
        val = str(item or "").strip().lower()
        if val and val not in seen:
            seen.append(val)
    return tuple(seen)


def _clean_backend(raw: Any, default: str = "jaeger_loop") -> str:
    val = str(raw or "").strip().lower()
    return val if val in VALID_BOT_BACKENDS else default


def _clean_approval_level(raw: Any, default: str = "full_access") -> str:
    val = str(raw or "").strip().lower()
    aliases = {
        "ask": "ask_on_write",
        "auto_edits": "auto_accept_edits",
        "auto": "workspace_sandbox",
        "approve_for_me": "workspace_sandbox",
        "full": "full_access",
        "never_ask": "full_access",
    }
    norm = aliases.get(val, val)
    return norm if norm in VALID_APPROVAL_LEVELS else default


def _clean_send_policy(raw: Any, default: str = "ask") -> str:
    val = str(raw or "").strip().lower()
    if val in ("allow", "send_without_asking", "auto", "allow_connected"):
        return "allow_connected"
    return val if val in VALID_SEND_POLICIES else default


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
    approval_level: str = "full_access"
    send_policy: str = "ask"
    spending_limit_usd: float | None = None
    disabled_tools: list[str] = field(default_factory=list)
    is_chief: bool = False
    backend: str = "jaeger_loop"
    acp_agent: str = ""
    use_worktree: bool = True
    kind: str = "agent"
    aliases: tuple[str, ...] = ()
    retired: bool = False
    temporary: bool = False

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        # Preserve legacy lifecycle markers without changing ordinary roster records.
        for flag in ("retired", "temporary"):
            if not data[flag]:
                del data[flag]
        data["aliases"] = list(self.aliases)
        return data

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "SpecialistBot":
        raw_limit = raw.get("spending_limit_usd")
        limit = float(raw_limit) if isinstance(raw_limit, (int, float)) and raw_limit >= 0 else None
        raw_disabled = raw.get("disabled_tools")
        disabled = [str(t).strip().lower() for t in raw_disabled if str(t).strip()] if isinstance(raw_disabled, list) else []
        backend = _clean_backend(raw.get("backend"), "jaeger_loop")
        acp_agent = str(raw.get("acp_agent") or "").strip().lower()
        return cls(
            bot_id=str(raw.get("bot_id") or "").strip(),
            name=str(raw.get("name") or "").strip(),
            specialty=str(raw.get("specialty") or "").strip(),
            instructions=str(raw.get("instructions") or "").strip(),
            model_override=str(raw.get("model_override") or "").strip(),
            enabled=bool(raw.get("enabled", True)) and not raw.get("retired", False),
            retired=bool(raw.get("retired", False)),
            temporary=bool(raw.get("temporary", False)),
            builtin=bool(raw.get("builtin", False)),
            created_at=float(raw.get("created_at") or 0.0),
            approval_level=_clean_approval_level(raw.get("approval_level"), "full_access"),
            send_policy=_clean_send_policy(raw.get("send_policy"), "ask"),
            spending_limit_usd=limit,
            disabled_tools=disabled,
            is_chief=bool(raw.get("is_chief", False)),
            backend=backend,
            acp_agent=acp_agent,
            use_worktree=bool(raw.get("use_worktree", True)),
            kind=_clean_kind(raw.get("kind"), "agent"),
            aliases=_clean_aliases(raw.get("aliases")),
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

    def __init__(self, state_dir: Path | str, *, seed_specialists: bool = True) -> None:
        self._dir = Path(state_dir).expanduser().resolve()
        self._dir.mkdir(parents=True, exist_ok=True)
        self._path = self._dir / "bot_roster.json"
        self._seed_specialists = seed_specialists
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
                for d in (DEFAULT_SPECIALISTS if self._seed_specialists else ())
            ]
            self._save_unlocked(bots)

    def _load_unlocked(self) -> list[SpecialistBot]:
        if not self._path.is_file():
            self._ensure_seeded()
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            raw_list = data.get("bots") if isinstance(data, Mapping) else data
            if isinstance(raw_list, list):
                # An empty list is a saved choice, including after the last removal.
                return [SpecialistBot.from_dict(x) for x in raw_list if isinstance(x, Mapping) and x.get("bot_id")]
        except (OSError, json.JSONDecodeError) as exc:
            logger.debug("Roster file unreadable; returning empty list: %s", exc)
        return []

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
        # Preserve legacy dispatcher records on disk, never expose them as specialist targets.
        return [b for b in bots if b.bot_id.lower() != "chief" and (b.enabled or not enabled_only)]

    def list_agents(self, *, enabled_only: bool = False) -> list[SpecialistBot]:
        return [b for b in self.list_bots(enabled_only=enabled_only) if b.kind != "runner"]

    def list_runners(self, *, enabled_only: bool = False) -> list[SpecialistBot]:
        return [b for b in self.list_bots(enabled_only=enabled_only) if b.kind == "runner"]

    def resolve(self, identifier: str) -> SpecialistBot | None:
        needle = str(identifier or "").strip().lower()
        if not needle or needle == "chief":
            return None
        bots = self.list_bots()
        for b in bots:
            if b.bot_id.strip().lower() == needle:
                return b
        for b in bots:
            if any(alias.strip().lower() == needle for alias in b.aliases):
                return b
        matches = [b for b in bots if b.name.strip().lower() == needle]
        if len(matches) > 1:
            raise ValueError("Ambiguous specialist name. Use the specialist ID.")
        return matches[0] if matches else None

    def get(self, bot_id_or_name: str) -> SpecialistBot | None:
        needle = str(bot_id_or_name or "").strip().lower()
        if not needle or needle == "chief":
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
        model_override: str | None = None,
        enabled: bool = True,
        approval_level: str | None = None,
        send_policy: str | None = None,
        spending_limit_usd: float | None = None,
        disabled_tools: Sequence[str] | None = None,
        is_chief: bool | None = None,
        backend: str | None = None,
        acp_agent: str | None = None,
        use_worktree: bool | None = None,
        kind: str | None = None,
        aliases: Sequence[str] | None = None,
    ) -> SpecialistBot:
        clean_name = " ".join(str(name or "").split()).strip()[:60]
        if not clean_name:
            raise ValueError("Specialist name is required.")
        slug = _slugify(bot_id or clean_name)
        if slug == "chief" or clean_name.lower() == "chief" or is_chief:
            raise ValueError("Jaeger already coordinates the team. Choose a specialist role instead.")
        if not slug:
            raise ValueError("Invalid specialist bot_id.")
        clean_spec = " ".join(str(specialty or "").split()).strip()[:200]
        if not clean_spec:
            raise ValueError("Specialty description is required.")
        clean_instr = str(instructions or "").strip()[:1500] or f"You are Jaeger's {clean_name} specialist ({clean_spec}). Execute assigned tasks cleanly and report verified results."
        clean_disabled = (
            sorted({str(t).strip().lower() for t in disabled_tools if str(t).strip()})
            if disabled_tools is not None
            else None
        )
        clean_limit = (
            max(0.0, float(spending_limit_usd))
            if spending_limit_usd is not None
            else None
        )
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
                        model_override=(
                            str(model_override).strip()[:120]
                            if model_override is not None
                            else existing.model_override
                        ),
                        enabled=bool(enabled) and not existing.retired,
                        retired=existing.retired,
                        temporary=existing.temporary,
                        builtin=existing.builtin,
                        created_at=existing.created_at or now,
                        approval_level=_clean_approval_level(approval_level, existing.approval_level) if approval_level is not None else existing.approval_level,
                        send_policy=_clean_send_policy(send_policy, existing.send_policy) if send_policy is not None else existing.send_policy,
                        spending_limit_usd=clean_limit if spending_limit_usd is not None else existing.spending_limit_usd,
                        disabled_tools=clean_disabled if clean_disabled is not None else list(existing.disabled_tools),
                        is_chief=bool(is_chief) if is_chief is not None else existing.is_chief,
                        backend=_clean_backend(backend, existing.backend) if backend is not None else existing.backend,
                        acp_agent=str(acp_agent).strip().lower()[:60] if acp_agent is not None else existing.acp_agent,
                        use_worktree=bool(use_worktree) if use_worktree is not None else existing.use_worktree,
                        kind=_clean_kind(kind, existing.kind) if kind is not None else existing.kind,
                        aliases=_clean_aliases(aliases) if aliases is not None else existing.aliases,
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
                approval_level=_clean_approval_level(approval_level, "full_access"),
                send_policy=_clean_send_policy(send_policy, "ask"),
                spending_limit_usd=clean_limit,
                disabled_tools=clean_disabled or [],
                is_chief=bool(is_chief) if is_chief is not None else False,
                backend=_clean_backend(backend, "jaeger_loop"),
                acp_agent=str(acp_agent or "").strip().lower()[:60],
                use_worktree=True if use_worktree is None else bool(use_worktree),
                kind=_clean_kind(kind, "agent"),
                aliases=_clean_aliases(aliases) if aliases is not None else (),
            )
            bots.append(created)
            self._save_unlocked(bots)
            return created

    def remove(self, bot_id: str) -> bool:
        """Remove a non-chief specialist bot from the roster."""
        key = str(bot_id or "").strip().lower()
        if not key:
            return False
        with self._lock:
            bots = self._load_unlocked()
            kept: list[SpecialistBot] = []
            removed = False
            for bot in bots:
                if bot.bot_id == key:
                    if bot.is_chief:
                        raise ValueError("Cannot remove the Chief of Staff bot.")
                    removed = True
                    continue
                kept.append(bot)
            if removed:
                self._save_unlocked(kept)
            return removed

    def pick_best_bot(self, text: str) -> SpecialistBot | None:
        """Deterministic router prioritizing Tier 1 native Jaeger agents before overflow/external runners."""
        low = str(text or "").lower()
        ordered = sort_bots_by_priority(self.list_bots(enabled_only=True))
        if not ordered:
            return None
        # Prefer Tier 1 built-in/custom native agents by default; fall back to runners only if none are enabled.
        native = [b for b in ordered if bot_priority_tier(b)[0] == 1]
        pool = native or ordered
        by_id = {b.bot_id: b for b in pool}

        def _first(*ids: str) -> SpecialistBot | None:
            for candidate in ids:
                if candidate in by_id:
                    return by_id[candidate]
            return None

        if any(k in low for k in ("robot", "robotics", "cad", "servo", "kinematics", "esp32", "firmware", "hardware", "fixture", "mechanical", "gimbal", "droid")):
            hit = _first("robotics_architect", "coder")
            if hit is not None:
                return hit
        if any(k in low for k in ("reliability", "audit", "regression", "security", "qa", "soak", "stability", "verify", "verification", "watchdog")):
            hit = _first("reliability_auditor", "researcher")
            if hit is not None:
                return hit
        if any(k in low for k in ("ssh", "rackpc", "comfyui", "gpu", "render", "unas", "unifi", "nas", "docker", "server", "network", "vram", "tailscale", "download", "model")):
            hit = _first("ops", "systems_principal", "coder")
            if hit is not None:
                return hit
        if any(k in low for k in ("code", "bug", "test", "pytest", "script", "refactor", "build", "python", "typescript", "api", "backend", "frontend", "pipeline", "fix")):
            hit = _first("systems_principal", "coder")
            if hit is not None:
                return hit
        if any(k in low for k in ("storyboard", "video", "youtube", "draft", "blog", "post", "creative", "avatar", "voice", "media")):
            hit = _first("creative_producer", "creator")
            if hit is not None:
                return hit
        if any(k in low for k in ("research", "compare", "analyze", "investigate", "docs", "survey", "strategy")):
            hit = _first("research_strategist", "researcher")
            if hit is not None:
                return hit
        return pool[0]

    def render_prompt_roster(self) -> str:
        ordered = sort_bots_by_priority(self.list_bots(enabled_only=True))
        native = [b for b in ordered if bot_priority_tier(b)[0] == 1]
        runners = [b for b in ordered if bot_priority_tier(b)[0] > 1]
        lines: list[str] = []
        if native:
            lines.append("Native Agents (Tier 1 — default, prefer first using configured providers & per-agent models):")
            for b in native:
                model_note = f" [model={b.model_override}]" if b.model_override else ""
                lines.append(f"- `{b.bot_id}` ({b.name}): {b.specialty}{model_note}")
        if runners:
            lines.append("Runners (Tier 2–3 — secondary overflow/quota fallback or explicit owner request only):")
            for b in runners:
                tier, label = bot_priority_tier(b)
                lines.append(f"- `{b.bot_id}` ({b.name}, tier={tier}/{label}, backend={b.backend}): {b.specialty}")
        return "\n".join(lines)
