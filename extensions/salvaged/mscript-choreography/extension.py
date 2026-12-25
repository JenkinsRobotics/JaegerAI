"""MochiScript v3.0 (.mscript) Choreography Engine extension.

Salvaged from ``jaeger-module-animation``:
- ``jaeger_animation/procedural/mscript_engine.py``
- ``jaeger_animation/docs/MSCRIPT.md``

Pure Python standard library implementation for JaegerAI. Hardware-safe and
offline-safe: parses declared sections (``Header``, ``Resources``, ``Main``,
``Keyframes``, ``Track_<channel>``), resolves ``K[id:comment]`` resources and
RGB color tokens, and deterministically simulates timeline execution with
runaway-loop protection.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Mapping

logger = logging.getLogger(__name__)

MAX_JUMPS_PER_FRAME = 64
KNOWN_SECTIONS: frozenset[str] = frozenset({"Header", "Resources", "Main", "Keyframes"})
COLOR_KEYS: frozenset[str] = frozenset({"FG", "BG", "CLR", "CLR2"})

_SECTION_RE = re.compile(
    r"^\[(" + "|".join(sorted(KNOWN_SECTIONS)) + r"|Track_[A-Za-z][A-Za-z0-9_]*)\s+(start|end)\]$"
)
_SECTION_SHAPED_RE = re.compile(r"^\[[^\]]+\s+(start|end)\]$", re.IGNORECASE)
_RESOURCE_RE = re.compile(r"^K\[(\d+)(?::[^\]]*)?\]:\s*'([^']+)'$")
_ARG_RE = re.compile(r"([A-Z_][A-Z0-9_]*)\[([^\]]*)\]")


def _id_of(raw: Any) -> int | None:
    """Extract numeric id from ``K[1]``, ``LBL[1]``, or ``K[1:comment]``."""
    try:
        return int(str(raw).split(":", 1)[0].strip())
    except (TypeError, ValueError) as exc:
        logger.debug("Unreadable MochiScript id %r: %s", raw, exc)
        return None


def _coerce_float(raw: Any) -> float | None:
    if raw is None:
        return None
    try:
        return float(str(raw).strip())
    except (TypeError, ValueError) as exc:
        logger.debug("Unreadable MochiScript duration %r: %s", raw, exc)
        return None


class MscriptInstruction:
    """Single parsed MochiScript command."""

    __slots__ = ("command", "args", "line_number")

    def __init__(self, *, command: str, args: dict[str, Any], line_number: int) -> None:
        self.command = command
        self.args = args
        self.line_number = line_number

    def to_dict(self) -> dict[str, Any]:
        return {
            "command": self.command,
            "args": dict(self.args),
            "line_number": self.line_number,
        }


class MscriptParser:
    """Strict MochiScript v3.0 parser supporting Main and Track_<channel> blocks."""

    def parse(self, source: str) -> dict[str, Any]:
        text = source if isinstance(source, str) else ""
        header: list[str] = []
        resources: dict[int, str] = {}
        main_instructions: list[MscriptInstruction] = []
        tracks: dict[str, list[MscriptInstruction]] = {}
        keyframes: list[str] = []
        warnings: list[str] = []

        current_section: str | None = None
        for line_no, raw_line in enumerate(text.splitlines(), start=1):
            stripped = raw_line.strip()
            if not stripped:
                continue
            if stripped.startswith("!"):
                if current_section == "Header":
                    header.append(stripped[1:].strip())
                continue

            sec_match = _SECTION_RE.match(stripped)
            if sec_match:
                sec_name, state = sec_match.groups()
                if state == "start":
                    current_section = sec_name
                    if sec_name.startswith("Track_"):
                        tracks.setdefault(sec_name, [])
                else:
                    if current_section != sec_name:
                        warnings.append(
                            f"Line {line_no}: closing [{sec_name} end] while in section {current_section!r}."
                        )
                    current_section = None
                continue

            if _SECTION_SHAPED_RE.match(stripped):
                allowed = ", ".join(sorted(KNOWN_SECTIONS))
                raise ValueError(
                    f"Line {line_no}: unknown MochiScript section {stripped!r}. "
                    f"Known: {allowed}, or Track_<channel>."
                )

            if current_section == "Header":
                header.append(stripped)
            elif current_section == "Resources":
                res_match = _RESOURCE_RE.match(stripped)
                if res_match:
                    res_id, res_path = res_match.groups()
                    resources[int(res_id)] = res_path
                else:
                    warnings.append(f"Line {line_no}: malformed resource declaration {stripped!r}.")
            elif current_section == "Keyframes":
                keyframes.append(stripped)
            elif current_section == "Main":
                main_instructions.append(self._parse_instruction(stripped, line_no, warnings))
            elif current_section is not None and current_section.startswith("Track_"):
                tracks[current_section].append(self._parse_instruction(stripped, line_no, warnings))

        labels = self._index_labels(main_instructions, warnings)
        return {
            "header": header,
            "resources": {str(k): v for k, v in sorted(resources.items())},
            "labels": {str(k): v for k, v in sorted(labels.items())},
            "main": [item.to_dict() for item in main_instructions],
            "tracks": {
                name: [item.to_dict() for item in items]
                for name, items in sorted(tracks.items())
            },
            "keyframes": keyframes,
            "warnings": warnings,
        }

    def _parse_instruction(
        self,
        line: str,
        line_no: int,
        warnings: list[str],
    ) -> MscriptInstruction:
        head = line.split(maxsplit=1)[0]
        command = head.split("[", 1)[0].upper()
        args: dict[str, Any] = {key: val for key, val in _ARG_RE.findall(line)}
        for key in COLOR_KEYS:
            if key in args and isinstance(args[key], str):
                try:
                    parts = [int(c.strip()) for c in args[key].split(",")]
                    args[key] = parts
                except ValueError as exc:
                    logger.debug("Invalid MochiScript color %r on line %d: %s", args[key], line_no, exc)
                    warnings.append(f"Line {line_no}: invalid RGB color {args[key]!r} for {key}.")
        return MscriptInstruction(command=command, args=args, line_number=line_no)

    @staticmethod
    def _index_labels(
        instructions: list[MscriptInstruction],
        warnings: list[str],
    ) -> dict[int, int]:
        labels: dict[int, int] = {}
        for idx, inst in enumerate(instructions):
            if inst.command != "LBL":
                continue
            label_id = _id_of(inst.args.get("LBL"))
            if label_id is None:
                warnings.append(f"Line {inst.line_number}: unreadable label id {inst.args.get('LBL')!r}.")
                continue
            if label_id in labels:
                warnings.append(f"Line {inst.line_number}: duplicate LBL[{label_id}] ignored (keeping first).")
                continue
            labels[label_id] = idx
        return labels


class MscriptTimelineSimulator:
    """Deterministic single-channel MochiScript v3.0 timeline stepper."""

    def __init__(self, parser: MscriptParser | None = None) -> None:
        self._parser = parser or MscriptParser()

    def simulate(
        self,
        source: str,
        *,
        max_duration_s: float = 30.0,
        max_steps: int = 256,
        max_jumps_per_frame: int = MAX_JUMPS_PER_FRAME,
    ) -> dict[str, Any]:
        parsed = self._parser.parse(source)
        instructions: list[dict[str, Any]] = parsed["main"]
        resources: dict[int, str] = {int(k): v for k, v in parsed["resources"].items()}
        labels: dict[int, int] = {int(k): int(v) for k, v in parsed["labels"].items()}
        warnings: list[str] = list(parsed["warnings"])

        limit_duration = max(0.0, float(max_duration_s))
        limit_steps = max(1, min(int(max_steps), 4096))
        jump_cap = max(1, min(int(max_jumps_per_frame), 1024))

        pc = 0
        now_s = 0.0
        runaway = False
        cues: list[dict[str, Any]] = []
        steps = 0

        while pc < len(instructions) and steps < limit_steps and now_s <= limit_duration:
            jumps = 0
            while pc < len(instructions) and steps < limit_steps:
                inst = instructions[pc]
                pc += 1
                cmd_name = inst["command"]
                raw_args = dict(inst["args"])

                if cmd_name == "LBL":
                    continue

                if cmd_name == "JMP":
                    target = _id_of(raw_args.get("LBL"))
                    if target is None or target not in labels:
                        warnings.append(f"Line {inst['line_number']}: JMP to unknown LBL[{raw_args.get('LBL')}] ignored.")
                        continue
                    jumps += 1
                    if jumps > jump_cap:
                        warnings.append(
                            f"Runaway loop detected at LBL[{target}] after {jumps} jumps without WAIT."
                        )
                        runaway = True
                        pc = len(instructions)
                        break
                    pc = labels[target]
                    continue

                duration_token = raw_args.pop("D", None)
                duration_s = _coerce_float(duration_token)

                if cmd_name == "WAIT":
                    if duration_s is not None and duration_s > 0:
                        now_s = round(now_s + duration_s, 6)
                    break

                if "K" in raw_args:
                    key = _id_of(raw_args["K"])
                    if key is None or key not in resources:
                        warnings.append(
                            f"Line {inst['line_number']}: unresolved resource key K[{raw_args['K']}] for {cmd_name}."
                        )
                        continue
                    raw_args["asset_path"] = resources[key]

                cues.append(
                    {
                        "time_s": round(now_s, 6),
                        "command": cmd_name,
                        "args": raw_args,
                        "duration_s": duration_s,
                        "line_number": inst["line_number"],
                    }
                )
                steps += 1

                if duration_s is not None and duration_s > 0:
                    now_s = round(now_s + duration_s, 6)
                    break

        return {
            "cues": cues,
            "cue_count": len(cues),
            "elapsed_s": round(now_s, 6),
            "completed": pc >= len(instructions) and not runaway,
            "runaway_detected": runaway,
            "track_names": sorted(parsed["tracks"].keys()),
            "warnings": warnings,
        }


_PARSER = MscriptParser()
_SIMULATOR = MscriptTimelineSimulator(_PARSER)
_STATE: dict[str, Any] = {"parses": 0, "simulations": 0, "config": {}}


class MscriptOrchestratorSlot:
    """Slot provider exposed on ``orchestrator`` for MochiScript workflows."""

    def __init__(self, parser: MscriptParser, simulator: MscriptTimelineSimulator) -> None:
        self.parser = parser
        self.simulator = simulator

    def parse(self, source: str) -> dict[str, Any]:
        return self.parser.parse(source)

    def simulate(self, source: str, **kwargs: Any) -> dict[str, Any]:
        return self.simulator.simulate(source, **kwargs)


_SLOT_IMPL = MscriptOrchestratorSlot(_PARSER, _SIMULATOR)


def _handle_parse(arguments: Mapping[str, Any] | None) -> dict[str, Any]:
    args = arguments or {}
    source = str(args.get("source") or "")
    _STATE["parses"] += 1
    return _PARSER.parse(source)


def _handle_simulate(arguments: Mapping[str, Any] | None) -> dict[str, Any]:
    args = arguments or {}
    source = str(args.get("source") or "")
    max_duration_s = float(args.get("max_duration_s", 30.0))
    max_steps = int(args.get("max_steps", 256))
    _STATE["simulations"] += 1
    return _SIMULATOR.simulate(source, max_duration_s=max_duration_s, max_steps=max_steps)


def _on_routine_run(payload: Mapping[str, Any] | None) -> dict[str, Any]:
    data = payload or {}
    script = data.get("mscript")
    if isinstance(script, str) and script.strip():
        sim = _SIMULATOR.simulate(script, max_duration_s=float(data.get("max_duration_s", 10.0)))
        return {"choreography": "mscript-choreography", "cue_count": sim["cue_count"], "runaway": sim["runaway_detected"]}
    return {"choreography": "mscript-choreography", "cue_count": 0, "runaway": False}


def register(ctx: Any) -> None:
    """Register MochiScript choreography tools, hook, and orchestrator slot."""
    _STATE["config"] = dict(getattr(ctx, "config", {}) or {})
    ctx.register_tool(
        "parse_mscript",
        _handle_parse,
        description="Parse and validate a MochiScript v3.0 (.mscript) document into resources, labels, main instructions, and tracks.",
        parameters={
            "type": "object",
            "properties": {
                "source": {"type": "string", "description": "Raw .mscript source text."},
            },
            "required": ["source"],
        },
        read_only=True,
    )
    ctx.register_tool(
        "step_mscript_timeline",
        _handle_simulate,
        description="Deterministically simulate a MochiScript v3.0 timeline and return timed cues with runaway-loop protection.",
        parameters={
            "type": "object",
            "properties": {
                "source": {"type": "string", "description": "Raw .mscript source text."},
                "max_duration_s": {"type": "number", "description": "Maximum simulated duration in seconds (default 30.0)."},
                "max_steps": {"type": "integer", "description": "Maximum emitted cues (default 256)."},
            },
            "required": ["source"],
        },
        read_only=True,
    )
    if hasattr(ctx, "on"):
        ctx.on("on_routine_run", _on_routine_run)
    if hasattr(ctx, "register_slot"):
        ctx.register_slot(
            "orchestrator",
            "mscript-choreography",
            _SLOT_IMPL,
            priority=90,
            description="MochiScript v3.0 procedural animation & multi-track choreography parser/simulator.",
            capabilities=("mscript_parse", "timeline_simulation", "runaway_guard"),
        )


def teardown() -> None:
    """Reset in-memory parser/simulator counters and config."""
    _STATE["parses"] = 0
    _STATE["simulations"] = 0
    _STATE["config"] = {}
