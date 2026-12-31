"""Configurable Group Chat policies, presets, and conversational directive parsing.

Implements the canonical Group Settings contract for JaegerAI's Universal Group-Chat
Engine (`ConversationManager`), independent of `compat/hermes`:
- 10 interchangeable conversation modes (`natural` default)
- Participation switches, conversation limits, memory boundaries, and per-agent controls
- Reusable presets & global defaults persisted cleanly in `<state_dir>/group_presets.json`
- Natural conversational directive parsing (mode switches, leader assignment, mute/pause/stop)
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

CONVERSATION_MODES: tuple[str, ...] = (
    "natural",
    "casual",
    "round_robin",
    "independent",
    "debate",
    "consensus",
    "collaboration",
    "lead_reviewer",
    "mention_only",
    "custom",
)

SPEAKER_SELECTIONS: tuple[str, ...] = (
    "intelligent",
    "round_robin",
    "weighted_random",
    "leader_first",
    "mention_only",
)

RESPONSE_DELAYS: tuple[str, ...] = ("adaptive", "instant", "paced")
PARTICIPATION_BALANCES: tuple[str, ...] = ("balanced", "expertise_first", "free")
CROSS_ROOM_MEMORIES: tuple[str, ...] = ("off", "opt_in", "on")
AGENT_PERSONALITIES: tuple[str, ...] = ("balanced", "talkative", "reserved", "analytical", "inquisitive")
AGENT_TOOL_PERMISSIONS: tuple[str, ...] = ("default", "read_only", "disabled", "full")


@dataclass(frozen=True)
class AgentRoomConfig:
    muted: bool = False
    model: str = ""
    personality: str = "balanced"
    speaking_weight: float = 1.0
    tool_permission: str = "default"
    max_tokens: int = 0

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any] | None) -> AgentRoomConfig:
        if not isinstance(raw, Mapping):
            return cls()
        perm = str(raw.get("tool_permission") or "default").strip().lower()
        if perm not in AGENT_TOOL_PERMISSIONS:
            perm = "default"
        pers = str(raw.get("personality") or "balanced").strip()[:120] or "balanced"
        try:
            weight = max(0.1, min(3.0, float(raw.get("speaking_weight", 1.0))))
        except (TypeError, ValueError):
            weight = 1.0
        try:
            max_tok = max(0, min(32_768, int(raw.get("max_tokens", 0) or 0)))
        except (TypeError, ValueError):
            max_tok = 0
        return cls(
            muted=bool(raw.get("muted", False)),
            model=str(raw.get("model") or "").strip()[:160],
            personality=pers,
            speaking_weight=weight,
            tool_permission=perm,
            max_tokens=max_tok,
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class GroupRoomSettings:
    conversation_mode: str = "natural"
    speaker_selection: str = "intelligent"
    default_leader: str = ""
    room_paused: bool = False
    # Participation
    auto_participation: bool = True
    agent_discussion: bool = True
    independent_thinking: bool = True
    suppress_repetitive: bool = True
    allow_disagreements: bool = True
    allow_silence: bool = True
    owner_interruption: bool = True
    # Conversation limits
    auto_followups: int = 3
    max_rounds: int = 5
    response_delay: str = "adaptive"
    participation_balance: str = "balanced"
    # Memory
    shared_room_history: bool = True
    individual_agent_memory: bool = True
    shared_project_knowledge: bool = True
    cross_room_memory: str = "opt_in"
    # Advanced
    agent_configs: dict[str, AgentRoomConfig] = field(default_factory=dict)
    token_budget: int = 0
    cost_budget_usd: float = 0.0
    custom_rules: str = ""
    routing_diagnostics: bool = False
    round_robin_cursor: int = 0

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any] | None) -> GroupRoomSettings:
        if not isinstance(raw, Mapping):
            return cls()
        mode = _normalize_mode(str(raw.get("conversation_mode") or raw.get("mode") or "natural"))
        sel = str(raw.get("speaker_selection") or "intelligent").strip().lower()
        if sel not in SPEAKER_SELECTIONS:
            sel = "intelligent"
        delay = str(raw.get("response_delay") or "adaptive").strip().lower()
        if delay not in RESPONSE_DELAYS:
            delay = "adaptive"
        bal = str(raw.get("participation_balance") or "balanced").strip().lower()
        if bal not in PARTICIPATION_BALANCES:
            bal = "balanced"
        cross = str(raw.get("cross_room_memory") or "opt_in").strip().lower()
        if cross not in CROSS_ROOM_MEMORIES:
            cross = "opt_in"

        raw_cfgs = raw.get("agent_configs")
        cfgs: dict[str, AgentRoomConfig] = {}
        if isinstance(raw_cfgs, Mapping):
            for k, v in raw_cfgs.items():
                aid = str(k or "").strip().lower()
                if aid and isinstance(v, Mapping):
                    cfgs[aid] = AgentRoomConfig.from_mapping(v)

        return cls(
            conversation_mode=mode,
            speaker_selection=sel,
            default_leader=str(raw.get("default_leader") or "").strip(),
            room_paused=bool(raw.get("room_paused", False)),
            auto_participation=bool(raw.get("auto_participation", True)),
            agent_discussion=bool(raw.get("agent_discussion", True)),
            independent_thinking=bool(raw.get("independent_thinking", True)),
            suppress_repetitive=bool(raw.get("suppress_repetitive", True)),
            allow_disagreements=bool(raw.get("allow_disagreements", True)),
            allow_silence=bool(raw.get("allow_silence", True)),
            owner_interruption=bool(raw.get("owner_interruption", True)),
            auto_followups=_clamp_int(raw.get("auto_followups", 3), 0, 8, default=3),
            max_rounds=_clamp_int(raw.get("max_rounds", 5), 1, 10, default=5),
            response_delay=delay,
            participation_balance=bal,
            shared_room_history=bool(raw.get("shared_room_history", True)),
            individual_agent_memory=bool(raw.get("individual_agent_memory", True)),
            shared_project_knowledge=bool(raw.get("shared_project_knowledge", True)),
            cross_room_memory=cross,
            agent_configs=cfgs,
            token_budget=_clamp_int(raw.get("token_budget", 0), 0, 1_000_000, default=0),
            cost_budget_usd=_clamp_float(raw.get("cost_budget_usd", 0.0), 0.0, 1000.0, default=0.0),
            custom_rules=str(raw.get("custom_rules") or "").strip()[:4_000],
            routing_diagnostics=bool(raw.get("routing_diagnostics", False)),
            round_robin_cursor=_clamp_int(raw.get("round_robin_cursor", 0), 0, 1_000_000, default=0),
        )

    def merged(self, patch: Mapping[str, Any] | None) -> GroupRoomSettings:
        if not isinstance(patch, Mapping) or not patch:
            return self
        base = self.to_dict()
        for key, val in patch.items():
            if key == "agent_configs" and isinstance(val, Mapping):
                existing_cfgs = dict(base.get("agent_configs") or {})
                for aid, cfg_patch in val.items():
                    clean_aid = str(aid or "").strip().lower()
                    if not clean_aid:
                        continue
                    if cfg_patch is None:
                        existing_cfgs.pop(clean_aid, None)
                    elif isinstance(cfg_patch, Mapping):
                        prev = existing_cfgs.get(clean_aid) if isinstance(existing_cfgs.get(clean_aid), Mapping) else {}
                        existing_cfgs[clean_aid] = {**prev, **dict(cfg_patch)}
                base["agent_configs"] = existing_cfgs
            elif key == "mode" and "conversation_mode" not in patch:
                base["conversation_mode"] = val
            else:
                base[key] = val
        return GroupRoomSettings.from_mapping(base)

    def agent_config(self, member_id: str) -> AgentRoomConfig:
        return self.agent_configs.get(str(member_id or "").strip().lower(), AgentRoomConfig())

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["agent_configs"] = {k: v.to_dict() for k, v in self.agent_configs.items()}
        return out


def _clamp_int(raw: Any, lo: int, hi: int, *, default: int) -> int:
    try:
        if isinstance(raw, bool):
            return default
        return max(lo, min(hi, int(raw)))
    except (TypeError, ValueError):
        return default


def _clamp_float(raw: Any, lo: float, hi: float, *, default: float) -> float:
    try:
        if isinstance(raw, bool):
            return default
        return max(lo, min(hi, float(raw)))
    except (TypeError, ValueError):
        return default


_MODE_ALIASES: dict[str, str] = {
    "natural": "natural",
    "casual": "casual",
    "round_robin": "round_robin",
    "round-robin": "round_robin",
    "roundrobin": "round_robin",
    "independent": "independent",
    "blind": "independent",
    "debate": "debate",
    "consensus": "consensus",
    "collaboration": "collaboration",
    "collab": "collaboration",
    "lead_reviewer": "lead_reviewer",
    "lead-reviewer": "lead_reviewer",
    "lead_and_reviewer": "lead_reviewer",
    "review": "lead_reviewer",
    "mention_only": "mention_only",
    "mention-only": "mention_only",
    "mentions": "mention_only",
    "custom": "custom",
}


def _normalize_mode(raw: str) -> str:
    clean = re.sub(r"[\s&/]+", "_", str(raw or "").strip().lower()).strip("_")
    return _MODE_ALIASES.get(clean, "natural" if clean not in CONVERSATION_MODES else clean)


BUILTIN_GROUP_PRESETS: dict[str, dict[str, Any]] = {
    "natural_team": {
        "id": "natural_team",
        "name": "Natural Team (Default)",
        "description": "Organic conversation with selective participation, balanced turns, and natural silence.",
        "settings": GroupRoomSettings().to_dict(),
    },
    "casual_hangout": {
        "id": "casual_hangout",
        "name": "Casual Hangout",
        "description": "Relaxed banter, strong agent personalities, and quick reactions.",
        "settings": GroupRoomSettings(conversation_mode="casual", auto_followups=3).to_dict(),
    },
    "consensus_council": {
        "id": "consensus_council",
        "name": "Consensus Council",
        "description": "Agents deliberate independently and deliver one consolidated recommendation.",
        "settings": GroupRoomSettings(conversation_mode="consensus", independent_thinking=True, max_rounds=3).to_dict(),
    },
    "engineering_review": {
        "id": "engineering_review",
        "name": "Lead & Independent Reviewer",
        "description": "Lead executes or proposes; Reviewer independently audits and verifies.",
        "settings": GroupRoomSettings(conversation_mode="lead_reviewer", allow_disagreements=True).to_dict(),
    },
    "debate_arena": {
        "id": "debate_arena",
        "name": "Structured Debate",
        "description": "Agents defend and challenge distinct positions across bounded rounds.",
        "settings": GroupRoomSettings(conversation_mode="debate", allow_disagreements=True, max_rounds=4).to_dict(),
    },
    "blind_opinions": {
        "id": "blind_opinions",
        "name": "Independent Blind Poll",
        "description": "Every agent thinks and answers independently before seeing peers' drafts.",
        "settings": GroupRoomSettings(conversation_mode="independent", auto_followups=0).to_dict(),
    },
}


class GroupPresetsStore:
    """File-backed store for global default Group Settings and owner-saved reusable presets."""

    def __init__(self, state_dir: Path | None) -> None:
        self._path = (Path(state_dir) / "group_presets.json") if state_dir is not None else None

    def load_all(self) -> dict[str, Any]:
        default_settings = GroupRoomSettings().to_dict()
        custom_presets: dict[str, dict[str, Any]] = {}
        if self._path is not None and self._path.is_file():
            try:
                raw = json.loads(self._path.read_text(encoding="utf-8"))
                if isinstance(raw, Mapping):
                    if isinstance(raw.get("global_defaults"), Mapping):
                        default_settings = GroupRoomSettings.from_mapping(raw["global_defaults"]).to_dict()
                    if isinstance(raw.get("presets"), Mapping):
                        for pid, item in raw["presets"].items():
                            if isinstance(item, Mapping):
                                custom_presets[str(pid)] = {
                                    "id": str(pid),
                                    "name": str(item.get("name") or pid)[:120],
                                    "description": str(item.get("description") or "")[:400],
                                    "settings": GroupRoomSettings.from_mapping(
                                        item.get("settings") if isinstance(item.get("settings"), Mapping) else {}
                                    ).to_dict(),
                                    "custom": True,
                                }
            except (OSError, ValueError):
                logger.debug("Could not read group_presets.json; using defaults", exc_info=True)
        merged_presets = [
            *({**v, "custom": False} for v in BUILTIN_GROUP_PRESETS.values()),
            *custom_presets.values(),
        ]
        return {"global_defaults": default_settings, "presets": merged_presets}

    def global_defaults(self) -> GroupRoomSettings:
        return GroupRoomSettings.from_mapping(self.load_all().get("global_defaults"))

    def save_global_defaults(self, settings: Mapping[str, Any]) -> GroupRoomSettings:
        validated = GroupRoomSettings.from_mapping(settings)
        data = self._read_raw()
        data["global_defaults"] = validated.to_dict()
        self._write_raw(data)
        return validated

    def upsert_preset(self, *, preset_id: str, name: str, description: str, settings: Mapping[str, Any]) -> dict[str, Any]:
        slug = re.sub(r"[^a-z0-9_-]+", "_", str(preset_id or name or "preset").strip().lower()).strip("_") or "custom_preset"
        validated = GroupRoomSettings.from_mapping(settings)
        entry = {
            "id": slug,
            "name": str(name or slug).strip()[:120],
            "description": str(description or "").strip()[:400],
            "settings": validated.to_dict(),
            "custom": True,
        }
        data = self._read_raw()
        presets = dict(data.get("presets") or {})
        presets[slug] = entry
        data["presets"] = presets
        self._write_raw(data)
        return entry

    def _read_raw(self) -> dict[str, Any]:
        if self._path is not None and self._path.is_file():
            try:
                loaded = json.loads(self._path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    return loaded
            except (OSError, ValueError):
                logger.debug("Resetting unreadable group_presets.json", exc_info=True)
        return {}

    def _write_raw(self, payload: Mapping[str, Any]) -> None:
        if self._path is None:
            return
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(json.dumps(dict(payload), indent=2, sort_keys=True) + "\n", encoding="utf-8")
            tmp.replace(self._path)
        except OSError:
            logger.debug("Could not persist group_presets.json", exc_info=True)


def load_group_room_settings(
    core_store: Any,
    session_store: Any,
    *,
    group_id: str = "",
    session_id: str = "",
    fallback_metadata: Mapping[str, Any] | None = None,
    state_dir: Path | None = None,
) -> GroupRoomSettings:
    """Resolve GroupRoomSettings from CoreGroupStore -> GatewayStore session -> global defaults."""
    base = GroupPresetsStore(state_dir).global_defaults()
    raw_meta: dict[str, Any] = {}
    if isinstance(fallback_metadata, Mapping) and isinstance(fallback_metadata.get("group_settings"), Mapping):
        raw_meta.update(dict(fallback_metadata["group_settings"]))
    if session_id and session_store is not None and callable(getattr(session_store, "get_session", None)):
        try:
            sess = session_store.get_session(session_id)
            smeta = sess.get("metadata") if isinstance(sess, Mapping) else None
            if isinstance(smeta, Mapping) and isinstance(smeta.get("group_settings"), Mapping):
                raw_meta.update(dict(smeta["group_settings"]))
        except Exception:  # noqa: BLE001
            logger.debug("Could not read session group_settings for %s", session_id, exc_info=True)
    if group_id and core_store is not None and callable(getattr(core_store, "get_group", None)):
        try:
            grp = core_store.get_group(group_id)
            if isinstance(grp, Mapping):
                gmeta = grp.get("metadata") if isinstance(grp.get("metadata"), Mapping) else {}
                if isinstance(gmeta.get("settings"), Mapping):
                    raw_meta.update(dict(gmeta["settings"]))
        except Exception:  # noqa: BLE001
            logger.debug("Could not read CoreGroupStore settings for %s", group_id, exc_info=True)
    return base.merged(raw_meta) if raw_meta else base


def save_group_room_settings(
    core_store: Any,
    session_store: Any,
    *,
    group_id: str = "",
    session_id: str = "",
    patch: Mapping[str, Any],
    state_dir: Path | None = None,
) -> GroupRoomSettings:
    """Atomically merge and persist GroupRoomSettings into CoreGroupStore and GatewayStore."""
    current = load_group_room_settings(
        core_store, session_store, group_id=group_id, session_id=session_id, state_dir=state_dir,
    )
    updated = current.merged(patch)
    resolved_sid = session_id

    if group_id and core_store is not None and callable(getattr(core_store, "get_group", None)):
        try:
            grp = core_store.get_group(group_id)
            if isinstance(grp, Mapping):
                gmeta = dict(grp.get("metadata") or {}) if isinstance(grp.get("metadata"), Mapping) else {}
                gmeta["settings"] = updated.to_dict()
                if not resolved_sid and gmeta.get("session_id"):
                    resolved_sid = str(gmeta["session_id"]).strip()
                hops = max(1, min(8, max(updated.auto_followups + 1, updated.max_rounds)))
                update_payload: dict[str, Any] = {"metadata": gmeta, "max_hops": hops}
                if "group_name" in patch and str(patch["group_name"] or "").strip():
                    update_payload["name"] = str(patch["group_name"]).strip()[:160]
                core_store.update_group(group_id, update_payload)
        except Exception:  # noqa: BLE001
            logger.debug("Could not persist CoreGroupStore settings for %s", group_id, exc_info=True)

    if resolved_sid and session_store is not None:
        try:
            if callable(getattr(session_store, "patch_session_metadata", None)):
                session_store.patch_session_metadata(resolved_sid, {"group_settings": updated.to_dict()})
            if "group_name" in patch and str(patch["group_name"] or "").strip() and callable(getattr(session_store, "rename_session", None)):
                session_store.rename_session(resolved_sid, str(patch["group_name"]).strip()[:160])
        except Exception:  # noqa: BLE001
            logger.debug("Could not mirror group_settings onto session %s", resolved_sid, exc_info=True)

    return updated


@dataclass(frozen=True)
class ConversationalDirective:
    action: str = ""  # stop | pause | resume | mute | unmute | switch_mode | turn_override
    settings_patch: dict[str, Any] = field(default_factory=dict)
    turn_mode_override: str = ""
    turn_leader_override: str = ""
    target_member_id: str = ""
    remaining_prompt: str = ""
    notice: str = ""


_STOP_EXACT_RE = re.compile(
    r"^\s*(?:/stop|stop|halt|cancel|everyone\s+stop|all\s+stop|stop\s+talking|stop\s+everything|quiet\s+everyone)[.!]?\s*$",
    re.IGNORECASE,
)
_PAUSE_EXACT_RE = re.compile(r"^\s*(?:/pause|pause\s+(?:the\s+)?(?:room|chat|group)|hold\s+on\s+everyone)[.!]?\s*$", re.IGNORECASE)
_RESUME_EXACT_RE = re.compile(r"^\s*(?:/resume|resume\s+(?:the\s+)?(?:room|chat|group)|unpause(?:\s+room)?)[.!]?\s*$", re.IGNORECASE)
_SLASH_MODE_RE = re.compile(r"^\s*/mode\s+([a-zA-Z0-9_&-]+)(?:\s+(.*))?$", re.IGNORECASE | re.DOTALL)
_SWITCH_MODE_RE = re.compile(
    r"(?:let'?s\s+|please\s+)?(?:switch|change|set)(?:\s+(?:the\s+)?(?:room|group|chat|conversation))?\s+to\s+"
    r"(natural|casual|round[\s-]?robin|independent|debate|consensus|collaboration|lead\s*(?:&|and)\s*reviewer|mention[\s-]?only)"
    r"(?:\s+mode)?[.!]?",
    re.IGNORECASE,
)
_JUST_NATURAL_RE = re.compile(r"^\s*(?:just\s+)?chat\s+naturally[.!]?\s*$", re.IGNORECASE)
_ONE_CONSENSUS_RE = re.compile(
    r"\b(?:give\s+me\s+one\s+(?:consolidated\s+)?(?:answer|recommendation|consensus)|"
    r"figure\s+this\s+out\s+(?:together\s+)?and\s+give\s+me\s+one\s+answer|"
    r"reach\s+a\s+consensus|one\s+consensus\s+answer|consolidate\s+your\s+answers)\b",
    re.IGNORECASE,
)
_INDEPENDENT_ASK_RE = re.compile(
    r"\b(?:give\s+me\s+(?:your\s+)?independent\s+opinions?|answer\s+independently|"
    r"think\s+independently(?:\s+before\s+seeing)?|without\s+seeing\s+(?:each\s+other'?s|others'?)\s+(?:answers?|drafts?))\b",
    re.IGNORECASE,
)
_COLLABORATE_ASK_RE = re.compile(
    r"\b(?:work\s+together\s+on\s+this|collaborate\s+(?:on\s+this|together)|coordinate\s+with\s+each\s+other)\b",
    re.IGNORECASE,
)


def _match_member_in_text(fragment: str, members: Sequence[Any]) -> Any | None:
    clean = re.sub(r"[^a-z0-9_-]+", "", str(fragment or "").strip().lower())
    if not clean:
        return None
    for m in members:
        aliases = {str(getattr(m, "member_id", "")).lower(), str(getattr(m, "display_name", "")).lower()}
        aliases.update(str(a).lower() for a in (getattr(m, "aliases", ()) or ()))
        if clean in {re.sub(r"[^a-z0-9_-]+", "", a) for a in aliases if a}:
            return m
    return None


def parse_conversational_directive(prompt: str, members: Sequence[Any]) -> ConversationalDirective:
    """Detect owner stop/pause/mute/mode/leader directives from natural chat or slash commands."""
    raw = str(prompt or "").strip()
    if not raw:
        return ConversationalDirective()
    if _STOP_EXACT_RE.match(raw):
        return ConversationalDirective(action="stop", notice="Stopped all active and queued group work.")
    if _PAUSE_EXACT_RE.match(raw):
        return ConversationalDirective(
            action="pause", settings_patch={"room_paused": True}, notice="Group automatic participation paused.",
        )
    if _RESUME_EXACT_RE.match(raw):
        return ConversationalDirective(
            action="resume", settings_patch={"room_paused": False}, notice="Group conversation resumed.",
        )

    mute_m = re.match(r"^\s*/?(mute|unmute)\s+@?([A-Za-z0-9_-]+)[.!]?\s*$", raw, re.IGNORECASE)
    if mute_m:
        verb = mute_m.group(1).lower()
        target = _match_member_in_text(mute_m.group(2), members)
        if target is not None:
            muted_val = verb == "mute"
            return ConversationalDirective(
                action=verb,
                target_member_id=target.member_id,
                settings_patch={"agent_configs": {target.member_id: {"muted": muted_val}}},
                notice=f"{target.display_name} is now {'muted' if muted_val else 'unmuted'} in this room.",
            )

    slash_m = _SLASH_MODE_RE.match(raw)
    if slash_m:
        mode = _normalize_mode(slash_m.group(1))
        rem = str(slash_m.group(2) or "").strip()
        return ConversationalDirective(
            action="switch_mode",
            settings_patch={"conversation_mode": mode},
            remaining_prompt=rem,
            notice=f"Switched group conversation mode to **{mode.replace('_', ' ').title()}**.",
        )

    if _JUST_NATURAL_RE.match(raw):
        return ConversationalDirective(
            action="switch_mode",
            settings_patch={"conversation_mode": "natural"},
            notice="Switched group conversation mode to **Natural**.",
        )

    sw_m = _SWITCH_MODE_RE.search(raw)
    if sw_m:
        mode = _normalize_mode(sw_m.group(1))
        rem = (raw[:sw_m.start()] + " " + raw[sw_m.end():]).strip(" ,.-—\n\t")
        return ConversationalDirective(
            action="switch_mode",
            settings_patch={"conversation_mode": mode},
            remaining_prompt=rem,
            notice=f"Switched group conversation mode to **{mode.replace('_', ' ').title()}**.",
        )

    lead_m = re.search(
        r"(?:^|\b)@?([A-Za-z0-9_-]+)\s*,?\s+(?:take\s+the\s+lead(?:\s+on\s+this(?:\s+one)?)?|lead\s+this(?:\s+one)?)\b",
        raw,
        re.IGNORECASE,
    ) or re.search(r"\bmake\s+@?([A-Za-z0-9_-]+)\s+(?:the\s+)?(?:default\s+)?lead(?:er)?\b", raw, re.IGNORECASE)
    leader_id = ""
    leader_patch: dict[str, Any] = {}
    notice = ""
    if lead_m:
        target = _match_member_in_text(lead_m.group(1), members)
        if target is not None:
            leader_id = target.member_id
            if "default" in raw.lower() or "make " in raw.lower():
                leader_patch["default_leader"] = leader_id
            notice = f"{target.display_name} is leading this discussion."
            stripped = (raw[:lead_m.start()] + " " + raw[lead_m.end():]).strip(" ,.!?\n\t")
            if not stripped:
                return ConversationalDirective(
                    action="switch_mode",
                    settings_patch={"default_leader": leader_id},
                    notice=f"Set **{target.display_name}** as room lead.",
                )

    turn_mode = ""
    if _ONE_CONSENSUS_RE.search(raw):
        turn_mode = "consensus"
    elif _INDEPENDENT_ASK_RE.search(raw):
        turn_mode = "independent"
    elif _COLLABORATE_ASK_RE.search(raw):
        turn_mode = "collaboration"

    if turn_mode or leader_id:
        return ConversationalDirective(
            action="turn_override",
            settings_patch=leader_patch,
            turn_mode_override=turn_mode,
            turn_leader_override=leader_id,
            remaining_prompt=raw,
            notice=notice,
        )
    return ConversationalDirective()


__all__ = [
    "AGENT_PERSONALITIES",
    "AGENT_TOOL_PERMISSIONS",
    "BUILTIN_GROUP_PRESETS",
    "CONVERSATION_MODES",
    "AgentRoomConfig",
    "ConversationalDirective",
    "GroupPresetsStore",
    "GroupRoomSettings",
    "SPEAKER_SELECTIONS",
    "load_group_room_settings",
    "parse_conversational_directive",
    "save_group_room_settings",
]
