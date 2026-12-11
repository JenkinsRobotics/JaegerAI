"""Pure composable AgentLoop implementing ExecutionLoopPort.

Replaces the 2,943-LOC monolithic `jaeger_agent.py` with a clean ~200-LOC loop
combining the strongest donor patterns:
- ag2 (`agent.py`, `middleware/base.py`): onion Middleware wrapping model/tool calls
- hermes-agent (`conversation_loop.py`, `turn_*.py`): explicit TurnVerdict phases
- openai-codex (`tools/parallel.rs`): RW-lock-partitioned parallel tool execution
  (consecutive read-only tool calls execute concurrently; mutating calls serialize)
- Integrated with `ModelPort`, `ToolPort`, `StateMemoryPort`, `ReliabilityPort`,
  and `EventBusPort` (zero coupling to `jaeger_ai`).
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Protocol, Sequence

from jaeger_contracts import (
    EventBusPort,
    ModelPort,
    ReliabilityPort,
    StateMemoryPort,
    ToolPort,
    ToolResult,
)
from jaeger_memory.compactor import (
    compact_messages,
    estimate_compactor_tokens,
    should_compact,
)
from jaeger_memory.context_guard import ContextBudget, ContextGuard, ContextOverflow
from jaeger_models.providers import invoke_model_attempt
from jaeger_tools.builtins import bind_tool_session

from .auto_recovery import (
    RecoveryInterruptedError,
    invoke_with_auto_recovery,
    resolve_auto_recovery_cycles,
)
from .backstop import MAX_TOOL_CALLS
from .liveness import TurnLivenessWatchdog, resolve_turn_liveness_settings
from .tool_calls import normalize_tool_calls

logger = logging.getLogger(__name__)
DEFAULT_COMPACTION_SUMMARY_TIMEOUT_S = 25.0


class TurnVerdict(str, Enum):
    COMPLETE = "complete"
    LOOP_HALTED = "loop_halted"
    BUDGET_EXHAUSTED = "budget_exhausted"
    ERROR = "error"


@dataclass
class TurnContext:
    session_id: str
    messages: list[dict[str, Any]]
    step: int = 0
    tool_history: list[dict[str, Any]] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


class LoopMiddleware(Protocol):
    """Onion middleware hook around model calls and tool executions (ag2 pattern)."""

    def on_model_call(
        self,
        ctx: TurnContext,
        call_next: Callable[[TurnContext], Mapping[str, Any]],
    ) -> Mapping[str, Any]: ...

    def on_tool_call(
        self,
        ctx: TurnContext,
        tool_name: str,
        arguments: Mapping[str, Any],
        call_next: Callable[[str, Mapping[str, Any]], ToolResult],
    ) -> ToolResult: ...


def partition_read_write_batches(
    items: Sequence[Any],
    is_read_only: Callable[[Any], bool],
) -> list[tuple[bool, list[Any]]]:
    """RW-lock batch partitioner (openai-codex parallel.rs pattern).

    Groups consecutive read-only items into parallel batches ``(True, [...])``
    while keeping each mutating item as a single serial batch ``(False, [item])``.
    """
    batches: list[tuple[bool, list[Any]]] = []
    i = 0
    n = len(items)
    while i < n:
        if is_read_only(items[i]):
            run: list[Any] = []
            while i < n and is_read_only(items[i]):
                run.append(items[i])
                i += 1
            batches.append((True, run))
        else:
            batches.append((False, [items[i]]))
            i += 1
    return batches


_CODE_EDIT_TOOLS = frozenset({
    "write_file", "patch", "edit_file", "apply_patch", "notebook_edit", "append_file",
})
_VERIFY_TOOLS = frozenset({
    "terminal", "execute_code", "run_shell", "run_python", "bash", "shell", "exec_command",
})
_TARGETED_TEST_RE = re.compile(
    r"(?:python(?:3)?\s+-m\s+(?:pytest|unittest)|(?:^|\s)pytest(?:\s|$)|"
    r"npm\s+(?:run\s+)?test|pnpm\s+(?:run\s+)?test|yarn\s+test|"
    r"node\s+(?:--test|[^\n;&|]*\btest[^\n;&|]*)|cargo\s+test|go\s+test|"
    r"dotnet\s+test|mvn\s+test|gradle[^\n;&|]*\btest|sh\s+test[_./-])",
    re.IGNORECASE,
)
_SHELL_POLL_CMD_RE = re.compile(
    r"^\s*(?:(?:ls|ps|pgrep|pidof|cat|tail|head|stat|test|sleep|df|du|uptime|wc|grep|rg|find)\b|"
    r"ssh\s+\S+\s+['\"]?\s*(?:ls|ps|pgrep|pidof|cat|tail|head|stat|test|sleep|df|du|uptime|wc|grep)\b)",
    re.IGNORECASE,
)
_CODE_EXTENSIONS = frozenset({
    ".py", ".ts", ".tsx", ".js", ".jsx", ".rs", ".go", ".c", ".cpp", ".h", ".hpp", ".java", ".swift", ".rb",
})


def _has_git_repo(workspace: Path | None) -> bool:
    if workspace is None:
        return True  # preserve legacy default when workspace is unspecified
    try:
        cur = workspace.expanduser().resolve()
    except Exception:  # noqa: BLE001
        return False
    for parent in (cur, *cur.parents):
        if (parent / ".git").exists():
            return True
    return False


class PostEditVerificationGuard:
    """Single-shot verification guard ensuring code edits are tested before concluding.

    Tracks code-file mutations across a turn and clears the dirty flag whenever
    a verification/shell tool runs. If the model attempts to finish with
    unverified code edits (and a verification tool is available), returns a
    one-shot verification nudge asking for targeted edge-case tests (and
    `git diff` only when inside a git repository).
    """

    def __init__(self, *, max_nudges: int = 1, workspace: Path | None = None) -> None:
        self._max_nudges = max(0, int(max_nudges))
        self._workspace = workspace
        self.reset()

    def reset(self) -> None:
        self.mutated_files: list[str] = []
        self.needs_verification: bool = False
        self.nudges_used: int = 0

    def record_tool_result(
        self,
        tool_name: str,
        arguments: Mapping[str, Any] | None = None,
        *,
        ok: bool = True,
    ) -> None:
        name = (tool_name or "").strip().lower()
        if name in _VERIFY_TOOLS:
            self.needs_verification = False
            return
        if not ok or name not in _CODE_EDIT_TOOLS:
            return
        args = dict(arguments or {})
        raw_path = str(args.get("path") or args.get("file_path") or args.get("target") or "").strip()
        if name == "apply_patch" and not raw_path:
            # Multi-file patch always qualifies as a code edit
            self.needs_verification = True
            if "<patch>" not in self.mutated_files:
                self.mutated_files.append("<patch>")
            return
        lower = raw_path.lower()
        if any(lower.endswith(ext) for ext in _CODE_EXTENSIONS):
            self.needs_verification = True
            if raw_path not in self.mutated_files:
                self.mutated_files.append(raw_path)

    def maybe_nudge(self, *, has_verify_tool: bool = True) -> str | None:
        if not has_verify_tool or not self.needs_verification or self.nudges_used >= self._max_nudges:
            return None
        self.nudges_used += 1
        files = ", ".join(self.mutated_files[-5:]) or "code files"
        if _has_git_repo(self._workspace):
            return (
                f"You modified code ({files}) since your last test/command run. "
                "Before giving your final answer, inspect `git diff` and run targeted tests "
                "(including edge cases and the real input types/shapes used by its caller) to verify your change "
                "works with zero regressions."
            )
        return (
            f"You modified code ({files}) since your last test/command run. "
            "Before giving your final answer, run targeted tests "
            "(including edge cases and the real input types/shapes used by its caller) to verify your change "
            "works with zero regressions."
        )


_READ_TOOLS = frozenset({
    "read_file", "read_many_files", "search_files", "list_skill_dir", "glob", "repo_map",
    "search_offloaded_output", "list_tools", "describe_tool", "tool_search", "web_fetch",
})
_ARTIFACT_RE = re.compile(
    r"(?:write|create|save|output|produce|generate|implement|update|into|as|to)\s+"
    r"(?:a\s+|the\s+|file\s+|module\s+|script\s+)*"
    r"[`'\"]?([A-Za-z0-9_./-]+\.(?:py|json|txt|md|csv|yaml|yml|toml|sh|ts|tsx|js|jsx))[`'\"]?",
    re.IGNORECASE,
)


def extract_requested_artifacts(prompt: str) -> tuple[str, ...]:
    """Deterministically extract workspace output filenames explicitly requested in a prompt."""
    found: list[str] = []
    for m in _ARTIFACT_RE.finditer(prompt or ""):
        cand = m.group(1).strip().lstrip("./")
        if not cand or ".." in cand or cand.startswith("/") or cand.startswith("http"):
            continue
        if cand not in found:
            found.append(cand)
    return tuple(found[:8])


class TaskConvergenceController:
    """Stage-aware behavioral budget & artifact convergence guard (localize -> edit -> verify -> report).

    Composes ``PostEditVerificationGuard`` with behavioral stall alarms:
      1. Read/search stall without any workspace edit or hypothesis test.
      2. Repeated edits (>=3) without running a targeted verification command.
      3. Consecutive shell/test failures (>=3) requiring strategy shift.
      4. Missing explicitly requested workspace output artifacts on candidate finish.
    """

    def __init__(
        self,
        prompt: str = "",
        *,
        max_read_stall: int = 8,
        max_untested_edits: int = 3,
        max_shell_failures: int = 3,
        max_finish_nudges: int = 2,
    ) -> None:
        self._max_read_stall = max(3, int(max_read_stall))
        self._max_untested_edits = max(2, int(max_untested_edits))
        self._max_shell_failures = max(2, int(max_shell_failures))
        self._max_finish_nudges = max(0, int(max_finish_nudges))
        self._verify_guard = PostEditVerificationGuard(max_nudges=1)
        self.reset(prompt)

    def reset(self, prompt: str = "") -> None:
        self._verify_guard.reset()
        self.expected_artifacts: tuple[str, ...] = extract_requested_artifacts(prompt)
        self.stage: str = "localize"
        self.read_calls_since_edit: int = 0
        self.edits_since_verify: int = 0
        self.shell_failures_in_row: int = 0
        self.finish_nudges_used: int = 0
        self._artifact_nudge_used: bool = False
        self._read_alarm_fired: bool = False
        self._edit_alarm_fired: bool = False
        self._shell_alarm_fired: bool = False
        self._verified_after_edit: bool = False
        self.poll_calls_in_row: int = 0
        self._poll_alarm_fired: bool = False
        self.check_back_scheduled: bool = False
        self.calls_after_check_back: int = 0
        self.duplicate_check_back: bool = False

    @property
    def mutated_files(self) -> list[str]:
        return self._verify_guard.mutated_files

    @property
    def needs_verification(self) -> bool:
        return self._verify_guard.needs_verification

    @property
    def must_verify_now(self) -> bool:
        """Whether repeated untested edits require a verification-only next step."""
        return self._edit_alarm_fired and self.edits_since_verify >= self._max_untested_edits

    def record_tool_result(
        self,
        tool_name: str,
        arguments: Mapping[str, Any] | None = None,
        *,
        ok: bool = True,
        read_only: bool | None = None,
        has_edit_tool: bool = True,
        has_verify_tool: bool = True,
    ) -> str | None:
        """Record one tool execution and return a strategy-shift hint if a stall alarm trips."""
        self._verify_guard.record_tool_result(tool_name, arguments, ok=ok)
        name = (tool_name or "").strip().lower()

        if self.check_back_scheduled:
            self.calls_after_check_back += 1
            if name == "check_back":
                self.duplicate_check_back = True
                return (
                    "DUPLICATE CHECK-BACK: A check-back is already scheduled for this turn. "
                    "Stop calling tools and answer the user now."
                )

        if name == "check_back" and ok:
            self.check_back_scheduled = True
            self.poll_calls_in_row = 0
            return (
                "CHECK-BACK SCHEDULED: Stop polling and do NOT call check_back again in this turn. "
                "Summarize what is running and when you will check back, then reply to the user now."
            )

        if name in _CODE_EDIT_TOOLS and ok:
            self.stage = "edit"
            self._verified_after_edit = False
            self.read_calls_since_edit = 0
            self.poll_calls_in_row = 0
            self._poll_alarm_fired = False
            self.edits_since_verify += 1
            self.shell_failures_in_row = 0
            self._shell_alarm_fired = False
            if (
                has_verify_tool
                and not self._edit_alarm_fired
                and self.edits_since_verify >= self._max_untested_edits
            ):
                self._edit_alarm_fired = True
                return (
                    f"STRATEGY SHIFT (edit -> verify): You made {self.edits_since_verify} code edits "
                    "without running a test/verification check. Pause editing, inspect `git diff`, "
                    "and run the narrowest targeted test now."
                )
            return None

        if name in _VERIFY_TOOLS or name == "remote_exec":
            self.stage = "verify"
            self.edits_since_verify = 0
            self._edit_alarm_fired = False
            if ok:
                args = dict(arguments or {})
                command = str(args.get("command") or args.get("code") or args.get("script") or "")
                is_poll_cmd = not self.mutated_files and bool(_SHELL_POLL_CMD_RE.search(command))
                if self.mutated_files and _TARGETED_TEST_RE.search(command):
                    self._verified_after_edit = True
                self.shell_failures_in_row = 0
                self._shell_alarm_fired = False
                if is_poll_cmd:
                    self.poll_calls_in_row += 1
                    self.read_calls_since_edit += 1
                    if not self._poll_alarm_fired and self.poll_calls_in_row >= 3:
                        self._poll_alarm_fired = True
                        return (
                            f"STRATEGY SHIFT (polling loop): You ran {self.poll_calls_in_row} consecutive "
                            "read/poll shell commands without taking action or answering. Stop polling — "
                            "if a long job is running, call `check_back` once and answer the user now."
                        )
                else:
                    self.poll_calls_in_row = 0
                    self._poll_alarm_fired = False
                    self.read_calls_since_edit = 0
                    self._read_alarm_fired = False
            else:
                self.shell_failures_in_row += 1
                if not self._shell_alarm_fired and self.shell_failures_in_row >= self._max_shell_failures:
                    self._shell_alarm_fired = True
                    return (
                        f"STRATEGY SHIFT (repeated failures): {self.shell_failures_in_row} consecutive "
                        "command failures. Re-read the exact traceback/error and inspect the failing "
                        "file directly instead of retrying similar commands."
                    )
            return None

        if read_only is True or (read_only is None and name in _READ_TOOLS):
            self.read_calls_since_edit += 1
            if (
                not self._read_alarm_fired
                and not self.mutated_files
                and self.read_calls_since_edit >= self._max_read_stall
            ):
                self._read_alarm_fired = True
                if has_edit_tool:
                    return (
                        f"STRATEGY SHIFT: You have made {self.read_calls_since_edit} read/search/fetch calls "
                        "without acting or answering. Either apply your targeted edit now or synthesize "
                        "what you already verified and answer the user directly."
                    )
                return (
                    f"STRATEGY SHIFT: You have made {self.read_calls_since_edit} read/search/fetch calls "
                    "in this turn. Stop exploring and synthesize a direct answer from the evidence already gathered."
                )
        elif ok:
            # A successful action is progress even when it is not a source-code edit.
            # Reset the exploration streak for personal-assistant and device tools.
            self.read_calls_since_edit = 0
            self._read_alarm_fired = False
        return None

    def force_synthesis_reason(self, workspace: Path | str | None = None) -> str | None:
        """Stop after verified completion, scheduled check-back yield, or polling/exploration stall."""
        if self.duplicate_check_back or (self.check_back_scheduled and self.calls_after_check_back >= 2):
            return "a check_back is already scheduled for this turn; stop foreground polling and hand control back to the user"
        if self.poll_calls_in_row >= 5:
            return f"made {self.poll_calls_in_row} consecutive shell/remote polling calls without advancing or answering"
        if self._verified_after_edit and not self.missing_artifacts(workspace):
            return "the requested code edit has a successful targeted test; further tool calls would be over-verification"
        hard_read_limit = self._max_read_stall * 2
        if self._read_alarm_fired and self.read_calls_since_edit >= hard_read_limit:
            return (
                f"made {self.read_calls_since_edit} consecutive read-only calls without taking an action "
                "or answering after the convergence warning"
            )
        return None

    def missing_artifacts(self, workspace: Path | str | None) -> list[str]:
        if not workspace or not self.expected_artifacts:
            return []
        ws = Path(workspace)
        if not ws.is_dir():
            return []
        missing: list[str] = []
        for rel in self.expected_artifacts:
            cand = ws / rel
            if not cand.exists():
                # Also tolerate top-level basename match when prompt omitted subdir
                if "/" not in rel and any(ws.glob(f"*/{rel}")):
                    continue
                missing.append(rel)
        return missing

    def maybe_finish_nudge(
        self,
        *,
        workspace: Path | str | None = None,
        has_verify_tool: bool = True,
        has_edit_tool: bool = True,
    ) -> str | None:
        """Check missing requested artifacts and unverified code edits before concluding."""
        if self.finish_nudges_used >= self._max_finish_nudges:
            return None
        if has_edit_tool and not self._artifact_nudge_used:
            missing = self.missing_artifacts(workspace)
            if missing:
                self._artifact_nudge_used = True
                self.finish_nudges_used += 1
                return (
                    f"MISSING ARTIFACT: The request asked to produce {', '.join(missing)}, "
                    "which does not exist in the workspace yet. Create and verify it before concluding."
                )
        verify_nudge = self._verify_guard.maybe_nudge(has_verify_tool=has_verify_tool)
        if verify_nudge:
            self.finish_nudges_used += 1
            return verify_nudge
        self.stage = "report"
        return None


_CORE_DIRECT_TOOLS = frozenset({
    "ask_user",
    "shell",
    "read_file",
    "write_file",
    "edit_file",
    "apply_patch",
    "search_files",
    "glob",
    "execute_code",
    "memory_remember",
    "memory_recall",
    "memory_list",
    "memory_forget",
    "session_search",
    "session_list",
    "session_delete",
    "propose_work_plan",
    "propose_scheduled_job",
    "list_scheduled_jobs",
    "manage_scheduled_job",
    "delegate_task",
    "web_search",
    "web_fetch",
    "self_health",
    "avatar_perform",
    "switch_character",
    "droid_look",
    "droid_act",
    "desk_light",
    "audio_output",
    "identify_room_people",
    "remember_person",
    "save_operator_calibration",
    "watch_along_recall",
    "open_in_browser",
    "tool_search",
    "tool_describe",
    "tool_call",
})

_PROGRESSIVE_THRESHOLD = 24


def _format_deferred_catalog(deferred_tools: Sequence[Mapping[str, Any]]) -> str:
    """Compact deterministic summary of deferred tool categories (< 450 chars, preserves KV cache)."""
    if not deferred_tools:
        return ""
    counts: dict[str, int] = {}
    total = 0
    for td in deferred_tools:
        name = str(td.get("name") or "").strip()
        if not name:
            continue
        total += 1
        prefix = name.split("_", 1)[0] if "_" in name else "other"
        counts[prefix] = counts.get(prefix, 0) + 1
    if not total:
        return ""
    top_groups = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:14]
    summary = ", ".join(f"{grp}({cnt})" for grp, cnt in top_groups)
    extra = len(counts) - len(top_groups)
    if extra > 0:
        summary += f", +{extra} more groups"
    return (
        f"\nDeferred tools ({total} not loaded to save context: {summary}): "
        "call `tool_search(query=...)` if you need a tool outside your active schemas."
    )


class AgentLoop:
    """Clean, standalone, middleware-composable ExecutionLoopPort."""

    def __init__(
        self,
        *,
        model: ModelPort,
        tools: ToolPort,
        memory: StateMemoryPort | None = None,
        reliability: ReliabilityPort | None = None,
        events: EventBusPort | None = None,
        middlewares: Sequence[LoopMiddleware] = (),
        system_prompt: str = "You are Jaeger, an autonomous engineering agent.",
        max_context_tokens: int | None = None,
        compact_threshold: float | None = None,
        session_id: str = "default",
        name: str = "jaeger_loop",
        verify_after_edit: bool = False,
        progressive_tools: bool = False,
        core_tools: Sequence[str] | None = None,
        toolset_router: Any = None,
        max_active_tools: int = 24,
        workspace: Path | None = None,
        volatile_system_suffix: str = "",
        liveness_timeout_s: float | None = None,
        liveness_poll_s: float | None = None,
        auto_recovery_cycles: int | None = None,
        auto_recovery_schedule: tuple[float, ...] | None = None,
        compaction_summary_timeout_s: float | None = None,
    ) -> None:
        self._name = name
        self._model = model
        self._tools = tools
        self._memory = memory
        self._reliability = reliability
        self._events = events
        self._middlewares = list(middlewares)
        self._system_prompt = system_prompt
        self._volatile_system_suffix = volatile_system_suffix or ""
        self._max_context_tokens = max_context_tokens
        self._compact_threshold = compact_threshold
        self._liveness_timeout_s, self._liveness_poll_s = resolve_turn_liveness_settings(
            timeout_s=liveness_timeout_s,
            poll_s=liveness_poll_s,
        )
        self._auto_recovery_cycles = resolve_auto_recovery_cycles(auto_recovery_cycles)
        self._auto_recovery_schedule = auto_recovery_schedule
        self._compaction_summary_timeout_s = max(
            0.05,
            float(
                compaction_summary_timeout_s
                if compaction_summary_timeout_s is not None
                else os.environ.get("JAEGER_COMPACTION_SUMMARY_TIMEOUT_S", str(DEFAULT_COMPACTION_SUMMARY_TIMEOUT_S))
            ),
        )
        self._window = self._resolve_window()
        self._session_id = session_id
        self._verify_after_edit = bool(verify_after_edit)
        self._progressive_tools = bool(progressive_tools)
        self._core_tools = frozenset(core_tools) if core_tools is not None else _CORE_DIRECT_TOOLS
        self._toolset_router = toolset_router
        self._max_active_tools = max(8, min(int(max_active_tools), 32))
        self._workspace = workspace
        self._active_tool_order: list[str] = []
        self._active_tool_set: set[str] = set()
        self._deferred_catalog_block: str = ""
        self._context_guard = ContextGuard(
            ContextBudget(ctx_window=self._window),
            summarizer=self._summarize_for_compaction,
            offloader=self._session_offloader(memory, session_id),
        )
        self._init_progressive_tools()

    @staticmethod
    def _session_offloader(memory: Any, session_id: str) -> Any:
        offloader = getattr(memory, "offloader", None)
        return offloader.for_session(session_id) if hasattr(offloader, "for_session") else None

    def _summarize_for_compaction(self, snippet_text: str) -> str:
        """Bounded LLM-backed compaction summary with deterministic fallback on stall/error."""
        prompt = (
            "Summarize this earlier conversation excerpt concisely for seamless continuation. "
            "Preserve exact file paths, decisions made, tool outcomes, errors, and open next steps "
            "in under 220 words:\n\n"
            + snippet_text[:6000]
        )
        done = threading.Event()
        box: dict[str, Any] = {}

        def _run() -> None:
            try:
                resp = self._model.complete(
                    [{"role": "user", "content": prompt}],
                    tools=[],
                    temperature=0.1,
                    max_tokens=450,
                )
                box["text"] = str(resp.get("content") or "").strip()
            except Exception as exc:
                logger.warning("Compaction summary LLM failed; falling back to deterministic digest", exc_info=exc)
                box["text"] = ""
            finally:
                done.set()

        worker = threading.Thread(target=_run, name="jaeger-compact-summary", daemon=True)
        worker.start()
        if not done.wait(self._compaction_summary_timeout_s):
            logger.warning(
                "Compaction summary LLM timed out after %.1fs; falling back to deterministic digest",
                self._compaction_summary_timeout_s,
            )
            self._emit("context.compaction_summary_timeout", {"timeout_s": self._compaction_summary_timeout_s})
            return ""
        return str(box.get("text") or "")

    def _init_progressive_tools(self) -> None:
        """Partition large tool catalogs into a cache-stable core prefix + append-only tail."""
        self._active_tool_order = []
        self._active_tool_set = set()
        self._deferred_catalog_block = ""
        if not self._progressive_tools:
            return
        all_tools = [t for t in (self._tools.list_tools() or ()) if isinstance(t, Mapping) and t.get("name")]
        if len(all_tools) <= _PROGRESSIVE_THRESHOLD:
            return
        # Ensure bridge tools exist before deferring; if absent, keep all tools direct.
        all_names = {str(t["name"]) for t in all_tools}
        if not ({"tool_search", "tool_call"} <= all_names):
            return
        core = [t for t in all_tools if str(t["name"]) in self._core_tools]
        deferred = [t for t in all_tools if str(t["name"]) not in self._core_tools]
        if not core or not deferred:
            return
        for td in sorted(core, key=lambda x: str(x["name"])):
            nm = str(td["name"])
            self._active_tool_order.append(nm)
            self._active_tool_set.add(nm)
        self._deferred_catalog_block = _format_deferred_catalog(deferred)

    def _model_tool_schemas(self) -> list[Mapping[str, Any]]:
        """Return model-visible tool schemas (append-only prefix order when progressive is active)."""
        all_tools = [t for t in (self._tools.list_tools() or ()) if isinstance(t, Mapping) and t.get("name")]
        if not self._active_tool_order:
            return all_tools
        by_name = {str(t["name"]): t for t in all_tools}
        return [by_name[nm] for nm in self._active_tool_order if nm in by_name]

    def _promote_tools(self, names: Sequence[str], *, max_total: int = 64) -> list[str]:
        """Append-only promote deferred tools to the tail (preserves LLM prompt KV-cache prefix)."""
        if not self._active_tool_order:
            return []
        added: list[str] = []
        for nm in names:
            if len(self._active_tool_order) >= max_total:
                break
            clean = str(nm or "").strip()
            if clean and clean not in self._active_tool_set:
                self._active_tool_order.append(clean)
                self._active_tool_set.add(clean)
                added.append(clean)
        return added

    def _effective_system_prompt(self) -> str:
        # Strictly preserve KV-prefix cache: cache-stable base + static deferred catalog only.
        # Volatile per-turn context (self._volatile_system_suffix) is injected AFTER history in run_turn().
        return self._system_prompt + (self._deferred_catalog_block or "")

    @property
    def name(self) -> str:
        return self._name

    def _resolve_window(self) -> int:
        """Real model context window: ModelPort.profile -> JAEGER_CTX_WINDOW -> 24k fallback."""
        try:
            profile = self._model.profile(getattr(self._model, "model_id", self._model.name))
            window = int(getattr(profile, "context_window", 0) or 0)
            if window > 0:
                return window
        except Exception:  # noqa: BLE001 - profile lookup must never break the loop
            pass
        env_window = os.environ.get("JAEGER_CTX_WINDOW", "").strip()
        if env_window:
            try:
                window = int(env_window)
                if window > 0:
                    return window
            except ValueError:
                pass
        return 24_000

    def select_history(self, prompt: str, newest_first: Iterable[dict[str, str]]) -> list[dict[str, str]]:
        """Keep the newest complete session messages that fit before the current turn."""
        llm_tools = [
            {
                "name": t.get("name", ""),
                "description": t.get("description", ""),
                "schema": t.get("schema", {}),
            }
            for t in self._model_tool_schemas()
        ]
        schemas = json.dumps(llm_tools, ensure_ascii=False, separators=(",", ":"), default=str)
        used = estimate_compactor_tokens([{"content": prompt}, {"content": schemas}],
                                         system_prompt=self._effective_system_prompt())
        min_history_floor = min(int(self._window * 0.20), 2048)
        remaining = max(int(self._window * 0.75) - used, min_history_floor)
        history = []
        for message in newest_first:
            cost = 4 + estimate_compactor_tokens([message])
            if cost > remaining:
                break
            history.append(message)
            remaining -= cost
        return history[::-1]

    @staticmethod
    def _prune_stale_tool_outputs(
        messages: list[dict[str, Any]],
        *,
        keep_recent: int = 4,
        max_old_chars: int = 1600,
        offloader: Any = None,
    ) -> list[dict[str, Any]]:
        """Compact verbose outputs from earlier tool iterations while keeping recent results verbatim.

        Prevents 15-25 step tool runs from re-sending hundreds of KB of stale logs on every step.
        """
        tool_indices = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
        if len(tool_indices) <= keep_recent:
            return messages
        stale_indices = set(tool_indices[:-keep_recent])
        out: list[dict[str, Any]] | None = None
        for idx in stale_indices:
            msg = messages[idx]
            content = msg.get("content")
            if not isinstance(content, str) or len(content) <= max_old_chars:
                continue
            if "[earlier tool output compacted:" in content:
                continue
            head = content[:900]
            tail = content[-500:]
            omitted = len(content) - len(head) - len(tail)
            if omitted <= 100:
                continue
            if out is None:
                out = list(messages)
            reference = f" [Full output: {offloader.retain(str(msg.get('name') or 'tool'), content).name}]" if offloader else ""
            out[idx] = {
                **msg,
                "content": f"{head}\n... [earlier tool output compacted: {omitted} chars omitted] ...{reference}\n{tail}",
            }
        return out if out is not None else messages

    def _compact(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Preserve prompt/KV cache prefix while under budget; only prune/compact near threshold.

        NEVER mutates historical tool results in-place while comfortably under the
        context window — doing so busts Anthropic/OpenAI/Ollama KV prefix caches every step.
        """
        window = self._window
        used = estimate_compactor_tokens(messages)
        # Only prune stale tool outputs when genuinely approaching context pressure (>=65% of window)
        if used >= int(window * 0.65):
            messages = self._prune_stale_tool_outputs(messages, offloader=self._context_guard.offloader)
            used = estimate_compactor_tokens(messages)
        if should_compact(
            messages,
            ctx_window=window,
            used_tokens=used,
            threshold=self._compact_threshold,
            system_prompt=self._system_prompt,
        ):
            before = len(messages)
            try:
                # Prefer ContextGuard with calibrated token budget + LLM summarizer
                sys_msgs = [m for m in messages if m.get("role") == "system"]
                non_sys = [m for m in messages if m.get("role") != "system"]
                trim = self._context_guard.trim_to_fit(
                    non_sys,
                    system_prompt="\n\n".join(str(m.get("content") or "") for m in sys_msgs),
                    tools=self._model_tool_schemas(),
                )
                messages = [*sys_msgs, *[dict(m) for m in trim.messages]]
            except ContextOverflow:
                reference = self._context_guard.archive_history(non_sys)
                messages = compact_messages(
                    messages,
                    ctx_window=window,
                    used_tokens=used,
                    threshold=self._compact_threshold,
                    system_prompt=self._system_prompt,
                )
                if reference:
                    messages = [{"role": "system", "content": f"Earlier conversation: {reference} (search_offloaded_output)."}, *messages]
            self._emit("context.compacted", {
                "used_tokens": used,
                "ctx_window": window,
                "messages_before": before,
                "messages_after": len(messages),
            })
            return messages
        if self._max_context_tokens is not None:
            return self._memory.compact(messages, max_tokens=self._max_context_tokens) if self._memory is not None else messages
        return messages

    def _emit(self, event_type: str, payload: Mapping[str, Any]) -> None:
        if self._events is not None:
            self._events.publish(event_type, payload, session_id=self._session_id)

    def _invoke_model(
        self,
        ctx: TurnContext,
        *,
        allow_tools: bool = True,
        allowed_tool_names: frozenset[str] | None = None,
        cancel_event: Any = None,
        mailbox: Any = None,
        cancel_scope: Any = None,
    ) -> Mapping[str, Any]:
        def _single_provider_call(c: TurnContext) -> Mapping[str, Any]:
            tool_schemas = self._model_tool_schemas() if allow_tools else []
            if allowed_tool_names is not None:
                tool_schemas = [
                    schema for schema in tool_schemas
                    if str(schema.get("name") or "").strip().lower() in allowed_tool_names
                ]
            if cancel_event is not None:
                try:
                    return self._model.complete(c.messages, tools=tool_schemas, cancel_event=cancel_event)
                except TypeError as exc:
                    logger.debug("Model.complete does not accept cancel_event: %s", exc)
            return self._model.complete(c.messages, tools=tool_schemas)

        def base(c: TurnContext) -> Mapping[str, Any]:
            def _should_interrupt() -> bool:
                if cancel_scope is not None and getattr(cancel_scope, "is_cancelled", False):
                    return True
                if mailbox is not None and (mailbox.has_abort() or len(mailbox) > 0):
                    return True
                return False

            def _on_wait(info: dict[str, Any]) -> None:
                self._emit("turn.recovery_wait", {"step": c.step, **info})
                wait_cb = c.metadata.get("_on_recovery_wait")
                if callable(wait_cb):
                    wait_cb(info)

            def _on_tick() -> None:
                touch_cb = c.metadata.get("_liveness_touch")
                if callable(touch_cb):
                    touch_cb("recovery_wait")

            kwargs: dict[str, Any] = {
                "max_cycles": self._auto_recovery_cycles,
                "has_streamed_output": lambda: bool(c.metadata.get("_streamed_answer_on_call")),
                "reset_stream_flag": lambda: c.metadata.__setitem__("_streamed_answer_on_call", False),
                "cancel_event": cancel_event,
                "should_interrupt": _should_interrupt,
                "on_wait": _on_wait,
                "on_tick": _on_tick,
            }
            if self._auto_recovery_schedule is not None:
                kwargs["schedule"] = self._auto_recovery_schedule
                kwargs["jitter_ratio"] = 0.0
            def attempt() -> Mapping[str, Any]:
                return invoke_model_attempt(
                    lambda: _single_provider_call(c),
                    on_answer_published=lambda: c.metadata.__setitem__("_streamed_answer_on_call", True),
                )

            return invoke_with_auto_recovery(attempt, **kwargs)

        chain = base
        for mw in reversed(self._middlewares):
            prev = chain
            chain = lambda c, m=mw, nxt=prev: m.on_model_call(c, nxt)
        return chain(ctx)

    def _resolve_tool_name(self, tool_name: str) -> str:
        if self._reliability is not None and hasattr(self._reliability, "resolve_tool_alias"):
            try:
                return str(self._reliability.resolve_tool_alias(tool_name))
            except Exception:  # noqa: BLE001
                return tool_name
        return tool_name

    def _invoke_tool(self, ctx: TurnContext, tool_name: str, raw_args: Any) -> ToolResult:
        tool_name = self._resolve_tool_name(tool_name)
        args: Mapping[str, Any]
        if self._reliability is not None:
            spec = getattr(self._tools, "get_spec", lambda _n: None)(tool_name)
            schema = spec.schema if spec is not None else {}
            try:
                args = self._reliability.repair_arguments(tool_name, raw_args, schema)
            except Exception as exc:
                return ToolResult(tool_name=tool_name, ok=False, error=f"Argument repair failed: {exc}")
        elif isinstance(raw_args, Mapping):
            args = dict(raw_args)
        else:
            return ToolResult(tool_name=tool_name, ok=False, error="Malformed non-dict tool arguments.")

        def base(name: str, a: Mapping[str, Any]) -> ToolResult:
            return self._tools.execute(name, a)

        chain = base
        for mw in reversed(self._middlewares):
            prev = chain
            chain = lambda n, a, m=mw, nxt=prev: m.on_tool_call(ctx, n, a, nxt)
        with bind_tool_session(ctx.session_id):
            return chain(tool_name, args)

    def _is_read_only(self, tool_name: str) -> bool:
        resolved = self._resolve_tool_name(tool_name)
        if resolved == "ask_user":
            return False  # Keep the active turn context and wait before dispatching sibling tools.
        spec = getattr(self._tools, "get_spec", lambda _n: None)(resolved)
        return bool(spec and getattr(spec, "read_only", False))

    def _execute_tool_batch(
        self,
        ctx: TurnContext,
        tool_calls: Sequence[Mapping[str, Any]],
        *,
        cancel_scope: Any = None,
        call_errors: Mapping[str, str] | None = None,
    ) -> list[tuple[Mapping[str, Any], ToolResult]]:
        """RW-lock-partitioned execution with cooperative CancelScope checks between tools."""
        def _is_cancelled() -> bool:
            if cancel_scope is None:
                return False
            checker = getattr(cancel_scope, "cancelled", None)
            if callable(checker):
                return bool(checker())
            return bool(getattr(cancel_scope, "is_cancelled", False))

        results: list[tuple[Mapping[str, Any], ToolResult]] = []
        errors = call_errors or {}
        i = 0
        n = len(tool_calls)
        while i < n:
            error = errors.get(str(tool_calls[i].get("id") or ""))
            if error:
                tc = tool_calls[i]
                results.append((tc, ToolResult(tool_name=str(tc.get("name") or ""), ok=False, error=error)))
                i += 1
                continue
            if _is_cancelled():
                tc = tool_calls[i]
                results.append((
                    tc,
                    ToolResult(
                        tool_name=str(tc.get("name") or ""),
                        ok=False,
                        error="Cancelled by CancelScope/barge-in before execution.",
                    ),
                ))
                i += 1
                continue
            if self._is_read_only(str(tool_calls[i].get("name") or "")):
                batch: list[Mapping[str, Any]] = []
                while (
                    i < n
                    and str(tool_calls[i].get("id") or "") not in errors
                    and self._is_read_only(str(tool_calls[i].get("name") or ""))
                ):
                    batch.append(tool_calls[i])
                    i += 1
                if len(batch) > 1:
                    with ThreadPoolExecutor(max_workers=min(8, len(batch))) as pool:
                        futs = [
                            (tc, pool.submit(self._invoke_tool, ctx, str(tc.get("name") or ""), tc.get("arguments", {})))
                            for tc in batch
                        ]
                        for tc, fut in futs:
                            if _is_cancelled() and fut.cancel():
                                results.append((
                                    tc,
                                    ToolResult(
                                        tool_name=str(tc.get("name") or ""),
                                        ok=False,
                                        error="Cancelled by CancelScope/barge-in.",
                                    ),
                                ))
                            else:
                                results.append((tc, fut.result()))
                else:
                    tc = batch[0]
                    results.append((tc, self._invoke_tool(ctx, str(tc.get("name") or ""), tc.get("arguments", {}))))
            else:
                tc = tool_calls[i]
                results.append((tc, self._invoke_tool(ctx, str(tc.get("name") or ""), tc.get("arguments", {}))))
                i += 1
        return results

    def _apply_turn_toolset_routing(self, prompt: str) -> None:
        """Deterministically pre-promote the matching Domain Toolset(s) before Step 1 (<= 24 schemas)."""
        if not self._progressive_tools or self._toolset_router is None:
            return
        all_tools = [t for t in (self._tools.list_tools() or ()) if isinstance(t, Mapping) and t.get("name")]
        if len(all_tools) <= _PROGRESSIVE_THRESHOLD:
            return
        all_names = [str(t["name"]) for t in all_tools]
        if not ({"tool_search", "tool_call"} <= set(all_names)):
            return
        plan = self._toolset_router.select(
            prompt,
            available_tools=all_names,
            max_active=self._max_active_tools,
        )
        if not plan.active_tools:
            return
        self._active_tool_order = list(plan.active_tools)
        self._active_tool_set = set(plan.active_tools)
        deferred_set = set(plan.deferred_tools)
        deferred = [t for t in all_tools if str(t["name"]) in deferred_set]
        self._deferred_catalog_block = _format_deferred_catalog(deferred)

    def run_turn(
        self,
        prompt: str,
        *,
        max_steps: int = 20,
        extra_slices: int = 0,
        max_tool_calls: int = MAX_TOOL_CALLS,
        max_read_stall: int = 8,
        max_mutating_calls_per_step: int = 4,
        pre_slice_guard: Any = None,
        history: Sequence[Mapping[str, Any]] = (),
        mailbox: Any = None,
        cancel_scope: Any = None,
    ) -> Mapping[str, Any]:
        from .primitives import MailPriority, instantiate_middlewares_for_run

        def _start_liveness_watchdog(
            ctx: TurnContext, *, mailbox: Any, cancel_scope: Any
        ) -> TurnLivenessWatchdog | None:
            if self._liveness_timeout_s is None:
                return None

            def _on_liveness_timeout(snap: Any, reason: str) -> None:
                self._emit(
                    "turn.liveness_timeout",
                    {
                        "generation": snap.generation,
                        "awake_idle_s": round(snap.awake_idle_s, 2),
                        "reason": reason,
                    },
                )
                if mailbox is not None and hasattr(mailbox, "abort"):
                    mailbox.abort(reason)
                if cancel_scope is not None and hasattr(cancel_scope, "cancel"):
                    try:
                        cancel_scope.cancel(reason)
                    except TypeError:
                        cancel_scope.cancel()

            watchdog = TurnLivenessWatchdog(
                session_id=self._session_id,
                timeout_s=self._liveness_timeout_s,
                poll_s=self._liveness_poll_s,
                on_timeout=_on_liveness_timeout,
            ).start()
            ctx.metadata["_liveness_touch"] = lambda label="": watchdog.touch(label=label)
            return watchdog

        saved_middlewares = self._middlewares
        self._middlewares = instantiate_middlewares_for_run(saved_middlewares, self._session_id)
        self._apply_turn_toolset_routing(prompt)
        liveness_wd: TurnLivenessWatchdog | None = None
        try:
            volatile_tail = self._volatile_system_suffix.strip()
            user_content = (
                f"<system-reminder>\n{volatile_tail}\n</system-reminder>\n\n{prompt}"
                if volatile_tail
                else prompt
            )
            messages: list[dict[str, Any]] = [
                {"role": "system", "content": self._effective_system_prompt()},
                *(dict(message) for message in history),
                {"role": "user", "content": user_content},
            ]
            ctx = TurnContext(session_id=self._session_id, messages=messages)
            used_call_ids = {str(row["tool_call_id"]) for row in messages if row.get("tool_call_id")}
            for row in messages:
                used_call_ids.update(
                    str(call["id"]) for call in row.get("tool_calls") or ()
                    if isinstance(call, Mapping) and call.get("id")
                )
            issued_call_ids: set[str] = set()
            liveness_wd = _start_liveness_watchdog(ctx, mailbox=mailbox, cancel_scope=cancel_scope)
            verify_guard = (
                PostEditVerificationGuard(max_nudges=1, workspace=self._workspace)
                if self._verify_after_edit
                else None
            )
            convergence = TaskConvergenceController(prompt, max_read_stall=max_read_stall)
            tool_call_limit = max(4, min(int(max_tool_calls), 64))
            tool_warning_at = max(1, int(tool_call_limit * 0.85))
            available_tool_names = {
                str(t.get("name") or "").strip().lower()
                for t in (self._tools.list_tools() or ())
                if isinstance(t, Mapping)
            }
            has_edit_tool = bool(available_tool_names & _CODE_EDIT_TOOLS)
            has_verify_tool = bool(available_tool_names & _VERIFY_TOOLS)
            empty_recovery_used = False
            tool_calls_made = 0
            tool_budget_warned = False
            usage_totals: dict[str, int] = {
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "cache_read_tokens": 0,
                "model_calls": 0,
            }

            def _record_usage(resp_obj: Any) -> None:
                if not isinstance(resp_obj, Mapping):
                    return
                usage_totals["model_calls"] += 1
                u = resp_obj.get("usage")
                if not isinstance(u, Mapping):
                    return
                try:
                    pt = max(0, int(u.get("prompt_tokens") or u.get("input_tokens") or 0))
                    usage_totals["prompt_tokens"] += pt
                    usage_totals["completion_tokens"] += max(0, int(u.get("completion_tokens") or u.get("output_tokens") or 0))
                    usage_totals["cache_read_tokens"] += max(
                        0, int(u.get("cache_read_tokens") or u.get("cached_tokens") or u.get("cache_read_input_tokens") or 0)
                    )
                    cc = max(0, int(u.get("cache_creation_tokens") or u.get("cache_creation_input_tokens") or 0))
                    if cc > 0:
                        usage_totals["cache_creation_tokens"] = usage_totals.get("cache_creation_tokens", 0) + cc
                    if pt > 0:
                        self._context_guard.observed_call(
                            pt,
                            ctx.messages,
                            system_prompt=self._effective_system_prompt(),
                            tools=self._model_tool_schemas(),
                        )
                except (TypeError, ValueError):
                    pass

            self._emit("turn.start", {
                "prompt": prompt,
                "max_steps": max_steps,
                "max_tool_calls": tool_call_limit,
                "max_read_stall": max_read_stall,
            })

            slice_steps = max(1, max_steps)
            total_steps = slice_steps * (1 + min(2, max(0, extra_slices)))
            for step in range(1, total_steps + 1):
                if cancel_scope is not None and getattr(cancel_scope, "is_cancelled", False):
                    self._emit("turn.cancelled", {"step": step})
                    return {
                        "verdict": TurnVerdict.LOOP_HALTED.value,
                        "content": "Cancelled by CancelScope.",
                        "steps": step - 1,
                        "messages": ctx.messages,
                        "usage": dict(usage_totals),
                    }
                if mailbox is not None:
                    incoming = mailbox.drain()
                    for m in incoming:
                        if m.priority == MailPriority.ABORT:
                            self._emit("turn.aborted", {"step": step, "reason": m.content})
                            return {
                                "verdict": TurnVerdict.LOOP_HALTED.value,
                                "content": f"Aborted: {m.content}",
                                "steps": step - 1,
                                "messages": ctx.messages,
                                "usage": dict(usage_totals),
                            }
                        ctx.messages.append({"role": "user", "content": f"[STEER] {m.content}"})
                        m.acknowledge()

                ctx.step = step
                ctx.messages = self._compact(ctx.messages)

                if step > slice_steps and (step - 1) % slice_steps == 0:
                    if pre_slice_guard is not None and pre_slice_guard():
                        self._emit("turn.estop_halted", {"step": step})
                        return {
                            "verdict": TurnVerdict.LOOP_HALTED.value,
                            "content": "Halted by E-Stop before continuation slice.",
                            "steps": step - 1,
                            "messages": ctx.messages,
                            "usage": dict(usage_totals),
                        }
                    self._emit("turn.continued", {"step": step, "slice_steps": slice_steps})
                self._emit("step.model_start", {"step": step})
                if liveness_wd is not None:
                    liveness_wd.touch(label=f"step_{step}_model")
                try:
                    resp = self._invoke_model(
                        ctx,
                        allowed_tool_names=_VERIFY_TOOLS if convergence.must_verify_now else None,
                        cancel_event=getattr(mailbox, "abort_event", None),
                        mailbox=mailbox,
                        cancel_scope=cancel_scope,
                    )
                except RecoveryInterruptedError:
                    resp = {}
                if liveness_wd is not None:
                    liveness_wd.touch(label=f"step_{step}_model_done")
                _record_usage(resp)
                # A stop or steer can arrive while the provider is producing this reply.
                # Check before accepting its final answer or dispatching its proposed tools.
                if mailbox is not None:
                    incoming = mailbox.drain()
                    for message in incoming:
                        if message.priority == MailPriority.ABORT:
                            self._emit("turn.aborted", {"step": step, "reason": message.content})
                            return {"verdict": TurnVerdict.LOOP_HALTED.value, "content": f"Aborted: {message.content}",
                                    "steps": step, "messages": ctx.messages, "usage": dict(usage_totals)}
                        ctx.messages.append({"role": "user", "content": f"[STEER] {message.content}"})
                        if step < total_steps:
                            message.acknowledge()
                    if incoming and step < total_steps:
                        continue
                content = str(resp.get("content") or "")
                tool_calls, call_errors = normalize_tool_calls(
                    resp.get("tool_calls"), step=step, used_ids=used_call_ids, issued_ids=issued_call_ids,
                    allow_repair=self._reliability is not None,
                )
                remaining_tool_calls = max(0, tool_call_limit - tool_calls_made)
                tool_calls_truncated = len(tool_calls) > remaining_tool_calls
                if tool_calls_truncated:
                    tool_calls = tool_calls[:remaining_tool_calls]
                mutation_limit = max(1, min(int(max_mutating_calls_per_step), 16))
                mutation_count = 0
                bounded_tool_calls = []
                mutation_batch_truncated = False
                for tool_call in tool_calls:
                    resolved_name = self._resolve_tool_name(str(tool_call.get("name") or "")).strip().lower()
                    if resolved_name in _CODE_EDIT_TOOLS:
                        mutation_count += 1
                        if mutation_count > mutation_limit:
                            mutation_batch_truncated = True
                            continue
                    bounded_tool_calls.append(tool_call)
                tool_calls = bounded_tool_calls

                assistant_msg: dict[str, Any] = {"role": "assistant", "content": content}
                if tool_calls:
                    assistant_msg["tool_calls"] = tool_calls
                ctx.messages.append(assistant_msg)

                if not tool_calls:
                    if not content.strip() and not empty_recovery_used:
                        empty_recovery_used = True
                        self._emit("turn.empty_recovery", {"step": step})
                        ctx.messages.pop()
                        ctx.messages.append({
                            "role": "user",
                            "content": (
                                f"Your previous response had no text. Answer the user's request directly and concisely "
                                f"using the information already gathered above. Do not call tools.\n"
                                f"User request: {prompt[:300]}"
                            ),
                        })
                        try:
                            recovered = self._invoke_model(ctx, allow_tools=False)
                            _record_usage(recovered)
                            recovered_text = str(recovered.get("content") or "").strip()
                        except Exception:  # noqa: BLE001
                            recovered_text = ""
                        ctx.messages.pop()
                        if recovered_text:
                            content = recovered_text
                        elif ctx.tool_history:
                            tools_used = ", ".join(dict.fromkeys(str(h.get("tool") or "tool") for h in ctx.tool_history[-6:]))
                            content = (
                                f"I completed {len(ctx.tool_history)} tool call(s) ({tools_used}) "
                                "but the model returned an empty final message. Ask me to summarize or continue if needed."
                            )
                        else:
                            content = "The model returned an empty response. Please retry or rephrase."
                        ctx.messages.append({"role": "assistant", "content": content})
                    if verify_guard is not None and step < total_steps:
                        nudge = verify_guard.maybe_nudge(has_verify_tool=True)
                        if nudge:
                            ctx.messages.append({"role": "user", "content": nudge})
                            self._emit("turn.verify_nudge", {"step": step, "files": list(verify_guard.mutated_files)})
                            continue
                    cp_id = (
                        self._memory.save_checkpoint(self._session_id, {"messages": ctx.messages, "step": step})
                        if self._memory is not None
                        else None
                    )
                    self._emit("turn.complete", {"step": step, "verdict": TurnVerdict.COMPLETE.value})
                    return {
                        "verdict": TurnVerdict.COMPLETE.value,
                        "content": content,
                        "steps": step,
                        "checkpoint_id": cp_id,
                        "messages": ctx.messages,
                        "tool_calls": list(ctx.tool_history),
                        "usage": dict(usage_totals),
                    }

                batch_results = self._execute_tool_batch(ctx, tool_calls, cancel_scope=cancel_scope, call_errors=call_errors)
                tool_calls_made += len(batch_results)
                strategy_hint: str | None = None
                for tc, res in batch_results:
                    tc_id = str(tc.get("id") or f"call_{step}")
                    t_name = self._resolve_tool_name(str(tc.get("name") or ""))
                    t_args = tc.get("arguments", {})
                    if verify_guard is not None:
                        verify_guard.record_tool_result(
                            t_name,
                            t_args if isinstance(t_args, Mapping) else None,
                            ok=res.ok,
                        )
                    hint = convergence.record_tool_result(
                        t_name,
                        t_args if isinstance(t_args, Mapping) else None,
                        ok=res.ok,
                        read_only=self._is_read_only(t_name),
                        has_edit_tool=has_edit_tool,
                        has_verify_tool=has_verify_tool,
                    )
                    if hint:
                        strategy_hint = hint
                    if res.ok and t_name in ("tool_search", "tool_describe"):
                        matched = (res.metadata or {}).get("matched_tools") if isinstance(res.metadata, Mapping) else None
                        if isinstance(matched, Sequence) and not isinstance(matched, (str, bytes)):
                            promoted = self._promote_tools(matched)
                            if promoted:
                                self._emit("tools.promoted", {"step": step, "tools": promoted})
                    ctx.tool_history.append({"tool": t_name, "arguments": t_args, "ok": res.ok})
                    self._emit("tool.result", {"step": step, "tool": t_name, "ok": res.ok})
                    raw_tool_text = res.output if res.ok else f"ERROR: {res.error}"
                    if len(raw_tool_text) > 12_000:
                        offloader = self._context_guard.offloader
                        if offloader is not None and hasattr(offloader, "maybe_offload"):
                            try:
                                raw_tool_text, _ = offloader.maybe_offload(t_name, raw_tool_text)
                            except Exception:  # noqa: BLE001
                                raw_tool_text = (
                                    raw_tool_text[:6000]
                                    + f"\n... [truncated {len(raw_tool_text) - 9000} chars] ...\n"
                                    + raw_tool_text[-3000:]
                                )
                        else:
                            raw_tool_text = (
                                raw_tool_text[:6000]
                                + f"\n... [truncated {len(raw_tool_text) - 9000} chars] ...\n"
                                + raw_tool_text[-3000:]
                            )
                    ctx.messages.append({
                        "role": "tool",
                        "name": t_name,
                        "tool_call_id": tc_id,
                        "content": raw_tool_text,
                    })

                if mutation_batch_truncated:
                    self._emit("turn.mutation_batch_limited", {"step": step, "limit": mutation_limit})
                    strategy_hint = (
                        f"PER-STEP WRITE LIMIT: executed {mutation_limit} file mutations and deferred the rest. "
                        "Inspect those results; run the narrowest targeted verification before making more edits."
                    )

                force_reason = (
                    convergence.force_synthesis_reason(self._workspace)
                    if tool_calls_made < tool_call_limit and not tool_calls_truncated
                    else None
                )
                if force_reason:
                    self._emit("turn.convergence_forced", {"step": step, "reason": force_reason})
                    ctx.messages.append({
                        "role": "user",
                        "content": (
                            f"Convergence guard: {force_reason}. Stop using tools and answer the current request now "
                            "from the evidence already gathered. If a requested side effect was not completed, say so "
                            "plainly; do not claim success."
                        ),
                    })
                    try:
                        final = self._invoke_model(ctx, allow_tools=False)
                        _record_usage(final)
                        final_content = str(final.get("content") or "").strip()
                    except Exception as exc:  # noqa: BLE001
                        self._emit("turn.summary_failed", {"error_type": type(exc).__name__})
                        final_content = ""
                    ctx.messages.pop()
                    content = final_content or (
                        "I stopped after repeated read-only searches without progress. "
                        "The requested action may be incomplete."
                    )
                    ctx.messages.append({"role": "assistant", "content": content})
                    self._emit("turn.complete", {"step": step, "verdict": TurnVerdict.COMPLETE.value})
                    return {
                        "verdict": TurnVerdict.COMPLETE.value,
                        "content": content,
                        "steps": step,
                        "messages": ctx.messages,
                        "tool_calls": list(ctx.tool_history),
                        "usage": dict(usage_totals),
                    }

                if not tool_budget_warned and tool_calls_made >= tool_warning_at:
                    tool_budget_warned = True
                    strategy_hint = (
                        f"TOOL BUDGET: {tool_call_limit - tool_calls_made} calls remain this turn. "
                        "Use the results already gathered and finish now unless one essential action remains."
                    )

                if tool_calls_made >= tool_call_limit or tool_calls_truncated:
                    self._emit("turn.budget_exhausted", {"steps": step, "tool_calls": tool_calls_made})
                    ctx.messages.append({
                        "role": "user",
                        "content": (
                            f"The {tool_call_limit}-call turn budget is exhausted. Give a concise progress report for "
                            f"the current request ({prompt[:300]}) using existing results only. State what was verified "
                            "and anything incomplete; do not call tools or claim an unverified success."
                        ),
                    })
                    try:
                        final = self._invoke_model(ctx, allow_tools=False)
                        _record_usage(final)
                        final_content = str(final.get("content") or "").strip()
                    except Exception as exc:  # noqa: BLE001
                        self._emit("turn.summary_failed", {"error_type": type(exc).__name__})
                        final_content = ""
                    ctx.messages.pop()
                    content = final_content or f"Stopped after the {tool_call_limit}-call turn budget was exhausted."
                    ctx.messages.append({"role": "assistant", "content": content})
                    return {
                        "verdict": TurnVerdict.BUDGET_EXHAUSTED.value,
                        "content": content,
                        "steps": step,
                        "messages": ctx.messages,
                        "tool_calls": list(ctx.tool_history),
                        "usage": dict(usage_totals),
                    }

                if self._reliability is not None and self._reliability.check_loop(ctx.tool_history):
                    self._emit("turn.loop_halted", {"step": step})
                    last_err = next(
                        (
                            f"{m.get('name')}: {str(m.get('content') or '').splitlines()[0][:180]}"
                            for m in reversed(ctx.messages)
                            if m.get("role") == "tool" and str(m.get("content") or "").startswith("ERROR:")
                        ),
                        "",
                    )
                    halt_msg = (
                        f"Halted: repeated tool-call loop detected. Last error — {last_err}"
                        if last_err
                        else "Halted: repeated tool-call loop detected."
                    )
                    return {
                        "verdict": TurnVerdict.LOOP_HALTED.value,
                        "content": halt_msg,
                        "steps": step,
                        "messages": ctx.messages,
                        "tool_calls": list(ctx.tool_history),
                        "usage": dict(usage_totals),
                    }

                # Pre-halt loop breaker: if the last 2 consecutive calls were identical failures,
                # inject an explicit recovery hint before the next identical retry triggers loop_halted.
                if len(ctx.tool_history) >= 2 and not strategy_hint:
                    h1, h2 = ctx.tool_history[-2], ctx.tool_history[-1]
                    if (
                        not h1.get("ok")
                        and not h2.get("ok")
                        and h1.get("tool") == h2.get("tool")
                        and json.dumps(h1.get("arguments", {}), sort_keys=True, default=str)
                        == json.dumps(h2.get("arguments", {}), sort_keys=True, default=str)
                    ):
                        strategy_hint = (
                            f"LOOP WARNING: Your last 2 identical calls to `{h2.get('tool')}` both failed. "
                            "Do NOT repeat the exact same call again or this turn will halt. "
                            "Read the error message carefully, fix the argument shape/names (or call `tool_describe`), "
                            "or change your approach."
                        )

                if strategy_hint and step < total_steps:
                    self._emit("turn.strategy_shift", {"step": step, "hint": strategy_hint})
                    ctx.messages.append({"role": "user", "content": strategy_hint})

            self._emit("turn.budget_exhausted", {"steps": total_steps})
            content = f"Reached the {total_steps}-step tool limit. The tool results above show what ran."
            if cancel_scope is None or not getattr(cancel_scope, "is_cancelled", False):
                ctx.messages.append({
                    "role": "user",
                    "content": (
                        f"The tool-step limit for this turn has been reached. Give a concise answer or progress update "
                        f"specifically for the current user request ({prompt[:300]}) using the tool results already available. "
                        "State what was verified, anything incomplete or blocked, and the next step. Do not ask for or call tools."
                    ),
                })
                ctx.step = total_steps + 1
                try:
                    summary = self._invoke_model(ctx, allow_tools=False)
                    _record_usage(summary)
                    report = str(summary.get("content") or "").strip()
                    if report and not summary.get("tool_calls"):
                        content = report
                except Exception as exc:
                    self._emit("turn.summary_failed", {"error_type": type(exc).__name__})
                ctx.messages.pop()
            ctx.messages.append({"role": "assistant", "content": content})
            return {
                "verdict": TurnVerdict.BUDGET_EXHAUSTED.value,
                "content": content,
                "steps": total_steps,
                "messages": ctx.messages,
                "tool_calls": list(ctx.tool_history),
                "usage": dict(usage_totals),
            }
        finally:
            if liveness_wd is not None:
                liveness_wd.stop()
            self._middlewares = saved_middlewares
