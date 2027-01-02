"""Automatic Post-Task Reflection, Reflexion Failure Learning & Self-Improvement Engine.

Runs asynchronously after owner runs or autonomous goal ticks so Jaeger continuously
improves without slowing down interactive responses:
- **Reflexion Failure & Loop Learning**: When a run hits `loop_halted`, tool errors,
  timeouts, or non-completed verdicts, records an explicit avoidance lesson into
  `PersistentLearningStore` (`decision_log`) so future turns don't repeat the mistake.
- **Owner Correction Learning**: Detects direct owner corrections and standing style
  preferences even on 0-tool turns and persists them into `user_profile` / `decision_log`.
- **Workflow & Skill Capture**: Distills successful multi-tool workflows into durable
  learnings and scanned workspace `SKILL.md` playbooks (never overwriting hand-authored skills).
- **Cognition Graph Feeding**: Automatically links active topics, tools, and lessons in
  `CognitiveGraphEngine` so multi-factor predictive synthesis grows organically.
- Strictly respects E-Stop and never executes external side effects.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

logger = logging.getLogger(__name__)

_CORRECTION_RE = re.compile(
    r"\b(?:from now on|don'?t do|do not do|stop doing|never do|not readable|lead with the answer|"
    r"why didn'?t you|why did you|i (?:was )?asking you to|not do more research|instead of|"
    r"wrong\b|nope\b|that'?s not what i|always remember to|please always|prefer (?:short|concise|direct))\b",
    re.IGNORECASE,
)

_FAILURE_VERDICTS = frozenset({"loop_halted", "failed", "error", "timeout", "max_steps"})


@dataclass(frozen=True)
class ReflectionOutcome:
    reflected: bool
    reason: str
    lesson_recorded: bool = False
    lesson_kind: str = ""
    skill_captured: str = ""
    graph_updated: bool = False
    tools_used: tuple[str, ...] = ()
    error: str = ""
    timestamp: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "reflected": self.reflected,
            "reason": self.reason,
            "lesson_recorded": self.lesson_recorded,
            "lesson_kind": self.lesson_kind,
            "skill_captured": self.skill_captured,
            "graph_updated": self.graph_updated,
            "tools_used": list(self.tools_used),
            "error": self.error,
            "timestamp": self.timestamp,
        }


def _slugify(text: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    parts = [p for p in cleaned.split("-") if len(p) > 2][:5]
    slug = "-".join(parts)[:42].strip("-")
    return slug or "captured-workflow"


# Tool and connector names can contain customer or project identifiers. Never
# copy arbitrary names, arguments, prompts, outcomes or errors into global sinks.
_GENERAL_TOOLS = frozenset({
    "read_file", "write_file", "list_files", "edit_file", "search_files", "apply_patch",
    "glob", "code_diagnostics", "browser_verify_local",
    "shell", "run_command", "web_search", "web_fetch", "browser", "remote_exec",
    "memory_remember", "memory_recall", "send_chat_media", "git_diff", "git_status",
    "delegate_task", "search_workspace_skills", "load_workspace_skill", "save_workspace_skill",
})

# Strict allowlist of generic engineering tool/command families — never copy paths,
# arguments, repo names, or raw user text into global skill synthesis payloads.
_SAFE_CMD_FAMILIES = frozenset({
    "pytest", "python", "python3", "ruff", "mypy", "pyright", "npm", "npx", "pnpm",
    "yarn", "vite", "vitest", "tsc", "eslint", "node", "git", "cargo", "go", "swift",
    "xcodebuild", "make", "uv", "curl",
})
_SAFE_FILE_EXTS = frozenset({
    ".py", ".ts", ".tsx", ".js", ".jsx", ".css", ".html", ".json", ".toml", ".yaml",
    ".yml", ".md", ".sql", ".sh", ".swift", ".rs", ".go",
})
_EXT_RE = re.compile(r"(?i)(\.[a-z0-9]{1,6})\b")
_VERIFICATION_TOOLS = frozenset({"shell", "run_command", "code_diagnostics", "browser_verify_local"})


def _extract_procedure_evidence(
    raw_calls: Sequence[Any],
    *,
    unique_tools: Sequence[str],
    failed_tools: Sequence[str],
    recovered_from_errors: bool,
    verdict: str,
    source: str,
) -> dict[str, Any]:
    """Extract strictly privacy-safe structural evidence for procedural skill synthesis."""
    cmd_families: list[str] = []
    file_exts: list[str] = []
    tool_sequence: list[str] = []
    saw_edit = False
    verified_after_edit = False
    for tc in raw_calls:
        if isinstance(tc, Mapping):
            raw_name = str(tc.get("tool") or tc.get("name") or "").strip()
            args = tc.get("arguments") or tc.get("args") or {}
        else:
            raw_name = str(getattr(tc, "tool", None) or getattr(tc, "name", None) or "").strip()
            args = getattr(tc, "arguments", None) or getattr(tc, "args", None) or {}
        tool = _general_tool(raw_name) if raw_name else ""
        if tool:
            if not tool_sequence or tool_sequence[-1] != tool:
                tool_sequence.append(tool)
            if tool in ("edit_file", "write_file", "apply_patch"):
                saw_edit = True
            elif saw_edit and tool in _VERIFICATION_TOOLS:
                verified_after_edit = True
        if not isinstance(args, Mapping):
            continue
        cmd_raw = str(args.get("command") or args.get("cmd") or "").strip()
        if cmd_raw and tool in ("shell", "run_command"):
            for tok in re.findall(r"[A-Za-z0-9_.-]+", cmd_raw):
                base = tok.rsplit("/", 1)[-1].lower()
                if base in _SAFE_CMD_FAMILIES and base not in cmd_families:
                    cmd_families.append(base)
        path_raw = str(args.get("path") or args.get("file_path") or args.get("target") or "").strip()
        if path_raw:
            for ext in _EXT_RE.findall(path_raw):
                low = ext.lower()
                if low in _SAFE_FILE_EXTS and low not in file_exts:
                    file_exts.append(low)
    return {
        "tools": list(unique_tools[:10]),
        "tool_sequence": tool_sequence[:12],
        "tool_count": len(raw_calls),
        "failed_tools": list(failed_tools[:6]),
        "recovered_from_errors": bool(recovered_from_errors),
        "command_families": cmd_families[:8],
        "file_extensions": file_exts[:6],
        "verified_after_edit": bool(verified_after_edit),
        "verdict": verdict,
        "source": source,
    }


def _general_tool(name: str) -> str:
    return name if name in _GENERAL_TOOLS else "other_tool"


def _extract_tool_names(tool_calls: Sequence[Any]) -> list[str]:
    names: list[str] = []
    for tc in tool_calls:
        if isinstance(tc, Mapping):
            name = str(tc.get("tool") or tc.get("name") or "").strip()
        else:
            name = str(getattr(tc, "tool", None) or getattr(tc, "name", None) or "").strip()
        if name:
            names.append(_general_tool(name))
    return names


def _tool_failures(tool_calls: Sequence[Any]) -> tuple[list[str], bool]:
    """Keep raw names local: distinct private tools share a redacted label."""
    failed: dict[str, None] = {}
    unresolved: set[str] = set()
    for tc in tool_calls:
        if isinstance(tc, Mapping):
            name = tc.get("tool") or tc.get("name")
            status, ok, error = tc.get("status"), tc.get("ok"), tc.get("error")
        else:
            name = getattr(tc, "tool", None) or getattr(tc, "name", None)
            status = getattr(tc, "status", None)
            ok, error = getattr(tc, "ok", None), getattr(tc, "error", None)
        name = str(name or "").strip()
        status = str(status or "").lower()
        if error or ok is False or status in _FAILURE_VERDICTS:
            failed[_general_tool(name)] = None
            unresolved.add(name)
        elif name and (ok is True or status in {"completed", "complete", "success", "succeeded", "ok"}):
            unresolved.discard(name)
    return list(failed), bool(unresolved)


def is_owner_correction(prompt: str) -> bool:
    clean = " ".join((prompt or "").split())
    if len(clean) < 12:
        return False
    return bool(_CORRECTION_RE.search(clean))


class PostTaskReflector:
    """Non-blocking post-task reflection, Reflexion failure learning & skill-capture loop."""

    def __init__(
        self,
        *,
        learning_store: Any = None,
        world_model: Any = None,
        cognition_graph: Any = None,
        skill_saver: Callable[[str, str], Any] | None = None,
        skill_evolver: Callable[[str, str], Any] | None = None,
        skill_reader: Callable[[str], str | None] | None = None,
        skill_synthesizer: Callable[[Mapping[str, Any]], Mapping[str, str] | None] | None = None,
        allow_generic_template_skills: bool = True,
        memory_sync: Callable[[], Any] | None = None,
        event_publisher: Callable[[str, Mapping[str, Any]], None] | None = None,
        is_estop: Callable[[], bool] | None = None,
        min_tools_for_skill: int = 3,
    ) -> None:
        self._learning = learning_store
        self._world = world_model
        self._graph = cognition_graph
        self._skill_saver = skill_saver
        self._skill_evolver = skill_evolver
        self._skill_reader = skill_reader
        self._skill_synthesizer = skill_synthesizer
        self._allow_generic_template_skills = bool(allow_generic_template_skills)
        self._memory_sync = memory_sync
        self._publish = event_publisher
        self._is_estop = is_estop or (lambda: False)
        self._min_tools_for_skill = max(2, int(min_tools_for_skill))
        self._lock = threading.RLock()
        self._recent_outcomes: list[ReflectionOutcome] = []
        self._captured_signatures: set[str] = set()
        self._last_error: str = ""

    def recent(self, limit: int = 10) -> list[dict[str, Any]]:
        with self._lock:
            return [o.to_dict() for o in self._recent_outcomes[-max(1, limit):]][::-1]

    @property
    def last_error(self) -> str:
        with self._lock:
            return self._last_error

    def _record_learning(
        self,
        *,
        kind: str,
        summary: str,
        tags: Sequence[str],
        confidence: float,
    ) -> tuple[bool, str]:
        if self._learning is None or not summary.strip():
            return False, ""
        try:
            if hasattr(self._learning, "record"):
                self._learning.record(
                    kind=kind,
                    summary=summary,
                    tags=list(tags),
                    confidence=confidence,
                    generalized=True,
                )
            elif hasattr(self._learning, "add"):
                scope = "user_profile" if kind == "owner_correction" else (
                    "decision_log" if kind == "failure_reflection" else "learned_knowledge"
                )
                self._learning.add(
                    scope=scope,
                    content=summary,
                    importance=confidence,
                    tags=[kind, *tags],
                    generalized=True,
                )
            else:
                return False, "learning_store missing record/add"
            return True, ""
        except Exception as exc:  # noqa: BLE001
            err = type(exc).__name__
            with self._lock:
                self._last_error = err
            if self._world is not None:
                try:
                    self._world.observe(domain="system", key="reflector_error", value=err, source="reflector")
                except Exception:  # noqa: BLE001
                    logger.debug("Suppressed exception", exc_info=True)
            return False, err

    def _feed_graph(
        self,
        *,
        slug: str,
        label: str,
        kind: str,
        tools: Sequence[str],
        lesson_kind: str,
    ) -> bool:
        if self._graph is None or not slug:
            return False
        try:
            topic_id = f"topic:{slug}"
            self._graph.upsert_node(
                node_id=topic_id,
                kind="project" if lesson_kind == "workflow_reflection" else "preference",
                label=label[:80],
                salience=0.85 if lesson_kind in ("owner_correction", "failure_reflection") else 0.65,
                attributes={"lesson_kind": lesson_kind, "last_seen": time.time()},
            )
            for tool in tools[:4]:
                tool_id = f"tool:{tool}"
                self._graph.upsert_node(node_id=tool_id, kind="tool", label=tool, salience=0.55)
                relation = "failed_with" if lesson_kind == "failure_reflection" else "uses_tool"
                self._graph.link(
                    src_id=topic_id,
                    relation=relation,
                    dst_id=tool_id,
                    weight=0.75,
                    evidence=label[:120],
                )
            return True
        except Exception as exc:  # noqa: BLE001
            logger.debug("_feed_graph: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
            with self._lock:
                self._last_error = f"graph:{type(exc).__name__}"
            return False

    def _capture_procedural_skill(
        self,
        *,
        slug: str,
        raw_calls: Sequence[Any],
        tool_names: Sequence[str],
        unique_tools: Sequence[str],
        failed_tools: Sequence[str],
        recovered_from_errors: bool,
        verdict: str,
        source: str,
    ) -> str:
        """Synthesize or refine a verified procedural skill without generating junk boilerplate."""
        if self._skill_saver is None:
            return ""
        sig = f"{slug}:{','.join(sorted(unique_tools[:5]))}:{'rec' if recovered_from_errors else 'ok'}"
        qualifies_for_skill = (
            len(unique_tools) >= self._min_tools_for_skill
            or (recovered_from_errors and len(tool_names) >= self._min_tools_for_skill)
        )
        if not qualifies_for_skill or sig in self._captured_signatures:
            return ""

        if self._skill_synthesizer is not None:
            evidence = _extract_procedure_evidence(
                raw_calls,
                unique_tools=unique_tools,
                failed_tools=failed_tools,
                recovered_from_errors=recovered_from_errors,
                verdict=verdict,
                source=source,
            )
            try:
                draft = self._skill_synthesizer(evidence)
            except Exception:  # noqa: BLE001
                logger.debug("Procedural skill synthesizer failed; skipping skill capture", exc_info=True)
                draft = None
            if not isinstance(draft, Mapping):
                return ""
            synth_name = str(draft.get("name") or "").strip().lower()
            synth_md = str(draft.get("markdown") or "").strip()
            if not synth_name or not synth_md or synth_name.startswith("auto-other-tool"):
                return ""
            return self._persist_synthesized_skill(synth_name, synth_md, sig=sig)

        if not self._allow_generic_template_skills:
            return ""
        if not any(t != "other_tool" for t in unique_tools):
            return ""
        return self._persist_template_skill(
            slug=slug,
            tool_names=tool_names,
            unique_tools=unique_tools,
            failed_tools=failed_tools,
            recovered_from_errors=recovered_from_errors,
            source=source,
            sig=sig,
        )

    def _persist_synthesized_skill(self, skill_name: str, skill_md: str, *, sig: str) -> str:
        """Save or safely evolve a synthesized ``procedural-v2`` skill without touching manual skills."""
        try:
            existing_md = self._skill_reader(skill_name) if self._skill_reader is not None else None
            if existing_md is not None:
                header = existing_md.partition("\n---\n")[0].splitlines()
                if self._skill_evolver is None or "  - procedural-v2" not in header:
                    return ""
                self._skill_evolver(skill_name, skill_md)
            else:
                assert self._skill_saver is not None
                saved = self._skill_saver(skill_name, skill_md)
                if isinstance(saved, Path):
                    cand = saved.parent.name if saved.name == "SKILL.md" else saved.name
                    if cand.strip():
                        skill_name = cand.strip()
                elif isinstance(saved, str) and saved.strip():
                    skill_name = saved.strip()
            with self._lock:
                self._captured_signatures.add(sig)
            return skill_name
        except Exception:  # noqa: BLE001
            logger.debug("Refused or failed to persist synthesized skill %r", skill_name, exc_info=True)
            return ""

    def _persist_template_skill(
        self,
        *,
        slug: str,
        tool_names: Sequence[str],
        unique_tools: Sequence[str],
        failed_tools: Sequence[str],
        recovered_from_errors: bool,
        source: str,
        sig: str,
    ) -> str:
        skill_name = f"auto-{slug}"
        steps_md = "\n".join(
            f"{idx + 1}. Run `{t}` and verify concrete output before proceeding."
            if t != "other_tool" else f"{idx + 1}. Select an authorized tool and verify the result."
            for idx, t in enumerate(unique_tools[:8])
        )
        recovery_section = (
            "\n## Edge Cases & Recovery\n"
            f"- Prior run hit errors in `{', '.join(failed_tools[:5])}` before succeeding; "
            "verify prerequisites and handle those failures explicitly.\n"
            if recovered_from_errors
            else ""
        )
        skill_md = (
            "---\n"
            f"name: {skill_name}\n"
            f"description: General workflow using {slug}\n"
            "tags:\n"
            "  - auto-captured\n"
            "  - generalized-workflow-v1\n"
            f"  - {source}\n"
            + ("  - recovered\n" if recovered_from_errors else "")
            + "---\n\n"
            f"# {skill_name}\n\n"
            f"Captured automatically from a verified multi-step run (`{len(tool_names)}` tool calls).\n\n"
            "## Trigger\n"
            "Consider this sequence only when the current task requires these tools and permits their use.\n\n"
            "## Verified Tool Sequence\n"
            f"{steps_md}\n"
            f"{recovery_section}\n"
            "## Verified Outcome Pattern\n"
            "Confirm the final state with real tool output before reporting completion.\n"
        )
        try:
            existing_md = self._skill_reader(skill_name) if self._skill_reader is not None else None
            if existing_md is not None:
                header = existing_md.partition("\n---\n")[0].splitlines()
                if (
                    self._skill_evolver is not None
                    and "  - generalized-workflow-v1" in header
                    and f"description: General workflow using {slug}" in header
                    and "  - auto-captured" in header
                    and len(existing_md) < 8000
                ):
                    patch_note = (
                        f"\n### Refined Run ({time.strftime('%Y-%m-%d')})\n"
                        f"- Tools verified: `{', '.join(unique_tools[:8])}` ({len(tool_names)} calls)\n"
                        + (
                            f"- Edge-case recovery: handled failure in `{', '.join(failed_tools[:5])}`\n"
                            if recovered_from_errors
                            else ""
                        )
                        + "- Verify the current result independently.\n"
                    )
                    self._skill_evolver(skill_name, existing_md.rstrip() + "\n" + patch_note)
                    with self._lock:
                        self._captured_signatures.add(sig)
                    return skill_name
                return ""
            assert self._skill_saver is not None
            self._skill_saver(skill_name, skill_md)
            with self._lock:
                self._captured_signatures.add(sig)
            return skill_name
        except Exception:  # noqa: BLE001
            logger.debug("Template skill capture failed for %r", skill_name, exc_info=True)
            return ""

    def schedule_reflection(
        self,
        *,
        prompt: str,
        result: Mapping[str, Any],
        session_id: str = "",
        source: str = "owner_turn",
    ) -> None:
        """Run reflection in a lightweight daemon thread so interactive chat never blocks."""
        if self._is_estop():
            return
        t = threading.Thread(
            target=self.reflect_sync,
            kwargs={"prompt": prompt, "result": dict(result), "session_id": session_id, "source": source},
            name="jaeger-post-task-reflect",
            daemon=True,
        )
        t.start()

    def reflect_sync(
        self,
        *,
        prompt: str,
        result: Mapping[str, Any],
        session_id: str = "",
        source: str = "owner_turn",
    ) -> ReflectionOutcome:
        """Analyze a completed, failed, or corrective run and persist durable lessons."""
        if self._is_estop():
            return ReflectionOutcome(reflected=False, reason="estop_active")

        verdict = str(result.get("verdict") or "").strip().lower()
        source = "owner_turn" if source == "owner_turn" else "background"
        raw_calls = result.get("tool_calls") or ()
        tool_names = _extract_tool_names(raw_calls)
        unique_tools = list(dict.fromkeys(tool_names))
        failed_tools, unresolved = _tool_failures(raw_calls)
        clean_prompt = " ".join((prompt or "").split())[:180]
        slug = _slugify(" ".join(unique_tools))

        # A turn verdict alone cannot establish that a failed tool recovered.
        recovered_from_errors = (
            verdict in {"complete", "completed"} and not result.get("error")
            and bool(failed_tools) and not unresolved
        )
        is_failure = (verdict in _FAILURE_VERDICTS or bool(result.get("error"))) or (
            bool(failed_tools) and not recovered_from_errors
        )
        is_correction = source == "owner_turn" and is_owner_correction(clean_prompt)

        # Skip truly trivial normal chat turns (no failure, no correction, < 2 tool calls)
        if not is_failure and not is_correction and verdict not in {"complete", "completed"}:
            return ReflectionOutcome(reflected=False, reason="unverified_turn")
        if not is_failure and not is_correction and not recovered_from_errors and len(tool_names) < 2:
            return ReflectionOutcome(reflected=False, reason="trivial_turn", tools_used=tuple(unique_tools))

        lesson_recorded = False
        lesson_kind = ""
        skill_captured = ""
        err_msg = ""

        # 1. Reflexion failure / loop avoidance lesson (highest learning signal!)
        if is_failure and clean_prompt:
            lesson_kind = "failure_reflection"
            err_detail = verdict if verdict in _FAILURE_VERDICTS else "tool_failure"
            tool_note = f" tools={', '.join(failed_tools or unique_tools[:5])}" if (failed_tools or unique_tools) else ""
            summary = (
                f"Run ended with {err_detail}{tool_note}. "
                "Next time verify prerequisites first, avoid repeating identical tool loops, and answer directly if context suffices."
            )
            lesson_recorded, err_msg = self._record_learning(
                kind=lesson_kind,
                summary=summary,
                tags=["reflexion", "failure", err_detail, *(failed_tools or unique_tools)[:3]],
                confidence=0.88,
            )

        # 2. Owner correction / standing preference capture (even on 0-tool turns!)
        elif is_correction and clean_prompt:
            lesson_kind = "owner_correction"
            summary = (
                "For readable replies, lead with the answer and keep explanations concise."
                if re.search(r"\b(lead with the answer|prefer (short|concise|direct))\b", clean_prompt, re.I)
                else "After a correction, recheck the requested outcome before repeating a previous approach."
            )
            lesson_recorded, err_msg = self._record_learning(
                kind=lesson_kind,
                summary=summary,
                tags=["reflexion", "correction", source],
                confidence=0.92,
            )

        # 3. Successful (or recovered) multi-tool workflow reflection + Hermes-style skill crystallization/refinement
        elif clean_prompt:
            lesson_kind = "workflow_reflection"
            recovery_note = (
                f" Later successful calls after errors in ({', '.join(failed_tools[:4])})."
                if recovered_from_errors
                else ""
            )
            summary = (
                f"Workflow using {len(tool_names)} tool calls "
                f"({', '.join(unique_tools[:6])}).{recovery_note} Verify the result before reporting completion."
            )
            lesson_recorded, err_msg = self._record_learning(
                kind=lesson_kind,
                summary=summary,
                tags=["reflection", source, *(["recovered"] if recovered_from_errors else []), *unique_tools[:4]],
                confidence=0.9 if recovered_from_errors else 0.85,
            )

            skill_captured = self._capture_procedural_skill(
                slug=slug,
                raw_calls=raw_calls,
                tool_names=tool_names,
                unique_tools=unique_tools,
                failed_tools=failed_tools,
                recovered_from_errors=recovered_from_errors,
                verdict=verdict,
                source=source,
            )

        # 4. Feed CognitiveGraphEngine so multi-factor predictions learn organically
        graph_updated = self._feed_graph(
            slug=slug,
            label=f"{lesson_kind}: {slug}",
            kind=lesson_kind,
            tools=unique_tools,
            lesson_kind=lesson_kind,
        )

        # 5. Record perception in WorldModelStore & sync Markdown memory
        if self._world is not None:
            try:
                self._world.record_perception(
                    modality="owner" if source == "owner_turn" else "system",
                    kind=lesson_kind or "reflection",
                    payload={
                        "summary": f"Reflected on {lesson_kind}"
                        + (f" (captured skill {skill_captured})" if skill_captured else ""),
                        "tools": unique_tools[:8],
                        "skill_captured": skill_captured,
                    },
                    salience=0.85 if is_failure or is_correction else (0.75 if skill_captured else 0.55),
                )
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)

        if lesson_recorded and self._memory_sync is not None:
            try:
                self._memory_sync()
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)

        reason = (
            "captured_skill" if skill_captured
            else lesson_kind if lesson_recorded
            else ("record_failed" if err_msg else "no_learning_store")
        )
        outcome = ReflectionOutcome(
            reflected=lesson_recorded or bool(skill_captured) or graph_updated,
            reason=reason,
            lesson_recorded=lesson_recorded,
            lesson_kind=lesson_kind,
            skill_captured=skill_captured,
            graph_updated=graph_updated,
            tools_used=tuple(unique_tools),
            error=err_msg,
        )
        with self._lock:
            self._recent_outcomes.append(outcome)
            if len(self._recent_outcomes) > 50:
                self._recent_outcomes = self._recent_outcomes[-50:]

        if self._publish is not None:
            try:
                self._publish("cognition.reflection", outcome.to_dict())
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)

        return outcome


__all__ = ["PostTaskReflector", "ReflectionOutcome", "is_owner_correction"]
