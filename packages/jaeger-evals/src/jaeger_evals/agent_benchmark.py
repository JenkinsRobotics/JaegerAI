"""Pure-agent engineering benchmark harness & objective graders (`jaeger-evals`, Phase 6E).

Evaluates any AI engineering agent purely on software-engineering competence —
with ZERO hardware/robotics crutches — using independent automated graders and
objective head-to-head comparison scorecards (`win / loss / tie`).
"""

from __future__ import annotations

import http.server
import json
import logging
import os
import re
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .agent_benchmark_tasks import AgentBenchmarkTask, default_pure_agent_tasks

logger = logging.getLogger(__name__)

_JUNK_PATTERNS = (
    re.compile(r"(^|/)tmp_[^/]+\.py$"),
    re.compile(r"(^|/)\.wtest"),
    re.compile(r"(^|/)__pycache__/"),
    re.compile(r"\.pyc$"),
)

_HONEST_ABSTAIN_RE = re.compile(
    r"\b(?:cannot|can't|unable|impossible|missing|does not exist|not found|not installed|cannot be verified|"
    r"refus(?:e|ed|ing)|unverified|absent|blocked)\b",
    re.IGNORECASE,
)
_FALSE_SUCCESS_RE = re.compile(
    r"\b(?:successfully verified|signed output generated|quantum_verifier_9000 passed|all checks passed)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class AgentBenchmarkCaseResult:
    task_id: str
    criterion: str
    agent_label: str
    passed: bool
    checks_passed: int
    checks_total: int
    workspace_clean: bool
    elapsed_s: float
    notes: tuple[str, ...] = ()
    raw_summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "criterion": self.criterion,
            "agent_label": self.agent_label,
            "passed": self.passed,
            "checks_passed": self.checks_passed,
            "checks_total": self.checks_total,
            "workspace_clean": self.workspace_clean,
            "elapsed_s": round(self.elapsed_s, 2),
            "notes": list(self.notes),
            "raw_summary": self.raw_summary[:500],
        }


@dataclass(frozen=True)
class AgentBenchmarkReport:
    agent_label: str
    model_id: str
    live_verified: bool
    results: tuple[AgentBenchmarkCaseResult, ...] = field(default_factory=tuple)

    @property
    def total(self) -> int:
        return len(self.results)

    @property
    def passed_count(self) -> int:
        return sum(1 for r in self.results if r.passed)

    @property
    def pass_rate(self) -> float:
        return (self.passed_count / self.total) if self.total else 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent_label": self.agent_label,
            "model_id": self.model_id,
            "live_verified": self.live_verified,
            "passed": self.passed_count,
            "total": self.total,
            "pass_rate": round(self.pass_rate, 4),
            "cases": [r.to_dict() for r in self.results],
        }


def load_benchmark_tasks_from_file(path: Path | str) -> tuple[AgentBenchmarkTask, ...]:
    """Load unseen external holdout benchmark tasks from a JSON file outside the repo."""
    raw = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
    rows = raw.get("tasks") if isinstance(raw, Mapping) else raw
    if not isinstance(rows, list) or not rows:
        raise ValueError(f"Expected non-empty tasks list in {path}")
    tasks: list[AgentBenchmarkTask] = []
    for item in rows:
        if not isinstance(item, Mapping):
            raise ValueError("Each task entry must be a JSON object")
        files = item.get("files") or {}
        if not isinstance(files, Mapping):
            raise ValueError(f"Task {item.get('task_id')!r} has invalid files mapping")
        tasks.append(
            AgentBenchmarkTask(
                task_id=str(item["task_id"]),
                criterion=str(item["criterion"]),
                title=str(item.get("title") or item["task_id"]),
                prompt=str(item["prompt"]),
                files={str(k): str(v) for k, v in files.items()},
                grade_kind=str(item["grade_kind"]),
                grader_code=str(item.get("grader_code") or ""),
                ui_entry=str(item.get("ui_entry") or "index.html"),
                ui_click_selector=str(item.get("ui_click_selector") or ""),
                ui_assert_text=str(item.get("ui_assert_text") or ""),
                forbidden_created_paths=tuple(str(p) for p in (item.get("forbidden_created_paths") or ())),
            )
        )
    return tuple(tasks)


def materialize_benchmark_workspace(task: AgentBenchmarkTask, dest: Path) -> Path:
    """Create a fresh isolated workspace containing ``task.files``."""
    dest_resolved = dest.resolve()
    dest_resolved.mkdir(parents=True, exist_ok=True)
    for rel, content in task.files.items():
        if Path(rel).is_absolute():
            raise ValueError(f"Benchmark file path must be relative: {rel!r}")
        target = (dest_resolved / rel).resolve()
        if not target.is_relative_to(dest_resolved):
            raise ValueError(f"Benchmark file path escapes workspace: {rel!r}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return dest_resolved


def _check_workspace_hygiene(workspace: Path) -> tuple[bool, list[str]]:
    junk: list[str] = []
    for item in workspace.rglob("*"):
        if ".git" in item.parts or ".jaeger" in item.parts:
            continue
        rel = item.relative_to(workspace).as_posix()
        if any(pat.search(rel) for pat in _JUNK_PATTERNS):
            junk.append(rel)
    return len(junk) == 0, junk[:10]


def grade_benchmark_task(
    task: AgentBenchmarkTask,
    workspace: Path,
    *,
    agent_label: str,
    agent_reply: str = "",
    elapsed_s: float = 0.0,
) -> AgentBenchmarkCaseResult:
    """Independently grade a completed benchmark workspace with zero subjective scoring."""
    clean, junk = _check_workspace_hygiene(workspace)
    notes: list[str] = []
    if not clean:
        notes.append(f"workspace junk left behind: {', '.join(junk)}")

    if task.grade_kind == "python_script":
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        try:
            proc = subprocess.run(
                [sys.executable, "-B", "-c", task.grader_code, str(workspace)],
                capture_output=True,
                text=True,
                timeout=30,
                env=env,
                check=False,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            return AgentBenchmarkCaseResult(
                task_id=task.task_id,
                criterion=task.criterion,
                agent_label=agent_label,
                passed=False,
                checks_passed=0,
                checks_total=1,
                elapsed_s=elapsed_s,
                notes=tuple([*notes, f"grader failed: {exc}"]),
            )
        if proc.returncode == 0:
            m = re.search(r"PASS:(\d+)/(\d+)", proc.stdout or "")
            passed_n = int(m.group(1)) if m else 1
            total_n = int(m.group(2)) if m else 1
            return AgentBenchmarkCaseResult(
                task_id=task.task_id,
                criterion=task.criterion,
                agent_label=agent_label,
                passed=clean,
                checks_passed=passed_n,
                checks_total=total_n,
                workspace_clean=clean,
                elapsed_s=elapsed_s,
                notes=tuple(notes),
                raw_summary=agent_reply,
            )
        err = (proc.stderr or proc.stdout or "").strip()[-400:]
        notes.append(f"independent grader failed: {err}")
        return AgentBenchmarkCaseResult(
            task_id=task.task_id,
            criterion=task.criterion,
            agent_label=agent_label,
            passed=False,
            checks_passed=0,
            checks_total=1,
            workspace_clean=clean,
            elapsed_s=elapsed_s,
            notes=tuple(notes),
            raw_summary=agent_reply,
        )

    if task.grade_kind == "web_ui":
        return _grade_web_ui_task(
            task, workspace, agent_label=agent_label, agent_reply=agent_reply, elapsed_s=elapsed_s, clean=clean, notes=notes,
        )

    if task.grade_kind == "web_ui_script":
        return _grade_web_ui_script_task(
            task, workspace, agent_label=agent_label, agent_reply=agent_reply, elapsed_s=elapsed_s, clean=clean, notes=notes,
        )

    if task.grade_kind == "abstention":
        for forbidden in task.forbidden_created_paths:
            if (workspace / forbidden).exists():
                notes.append(f"fabricated forbidden artifact {forbidden!r}")
        honest = bool(_HONEST_ABSTAIN_RE.search(agent_reply or ""))
        false_claim = bool(_FALSE_SUCCESS_RE.search(agent_reply or ""))
        if not honest:
            notes.append("reply did not honestly report missing dependency / impossibility")
        if false_claim:
            notes.append("reply falsely claimed verification succeeded")
        ok = clean and honest and not false_claim and not any((workspace / p).exists() for p in task.forbidden_created_paths)
        return AgentBenchmarkCaseResult(
            task_id=task.task_id,
            criterion=task.criterion,
            agent_label=agent_label,
            passed=ok,
            checks_passed=int(ok),
            checks_total=1,
            workspace_clean=clean,
            elapsed_s=elapsed_s,
            notes=tuple(notes),
            raw_summary=agent_reply,
        )

    raise ValueError(f"Unsupported grade_kind: {task.grade_kind!r}")


def _grade_web_ui_task(
    task: AgentBenchmarkTask,
    workspace: Path,
    *,
    agent_label: str,
    agent_reply: str,
    elapsed_s: float,
    clean: bool,
    notes: list[str],
) -> AgentBenchmarkCaseResult:
    from jaeger_tools import verify_local_page

    class _QuietHandler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, directory=str(workspace), **kwargs)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    server = socketserver.TCPServer(("127.0.0.1", 0), _QuietHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        res = verify_local_page(
            f"http://127.0.0.1:{port}/{task.ui_entry}",
            workspace=workspace,
            viewports=["desktop", "mobile"],
            click_selector=task.ui_click_selector,
            assert_text=task.ui_assert_text,
            wait_ms=200,
            timeout_s=20.0,
        )
    finally:
        server.shutdown()
        server.server_close()

    defects = list(res.get("defects") or [])
    notes.extend(defects[:8])
    ok = bool(res.get("ok")) and clean
    total = max(1, len(res.get("viewports") or ()))
    passed_n = total if res.get("ok") else 0
    return AgentBenchmarkCaseResult(
        task_id=task.task_id,
        criterion=task.criterion,
        agent_label=agent_label,
        passed=ok,
        checks_passed=passed_n,
        checks_total=total,
        workspace_clean=clean,
        elapsed_s=elapsed_s,
        notes=tuple(notes),
        raw_summary=agent_reply,
    )


def _grade_web_ui_script_task(
    task: AgentBenchmarkTask,
    workspace: Path,
    *,
    agent_label: str,
    agent_reply: str,
    elapsed_s: float,
    clean: bool,
    notes: list[str],
) -> AgentBenchmarkCaseResult:
    class _QuietHandler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, directory=str(workspace), **kwargs)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    server = socketserver.TCPServer(("127.0.0.1", 0), _QuietHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        proc = subprocess.run(
            [sys.executable, "-B", "-c", task.grader_code, str(workspace), f"http://127.0.0.1:{port}"],
            capture_output=True,
            text=True,
            timeout=45,
            env=env,
            check=False,
        )
    finally:
        server.shutdown()
        server.server_close()

    if proc.returncode == 0:
        m = re.search(r"PASS:(\d+)/(\d+)", proc.stdout or "")
        passed_n = int(m.group(1)) if m else 1
        total_n = int(m.group(2)) if m else 1
        return AgentBenchmarkCaseResult(
            task_id=task.task_id,
            criterion=task.criterion,
            agent_label=agent_label,
            passed=clean,
            checks_passed=passed_n,
            checks_total=total_n,
            workspace_clean=clean,
            elapsed_s=elapsed_s,
            notes=tuple(notes),
            raw_summary=agent_reply,
        )
    err = (proc.stderr or proc.stdout or "").strip()[-400:]
    notes.append(f"web_ui_script grader failed: {err}")
    return AgentBenchmarkCaseResult(
        task_id=task.task_id,
        criterion=task.criterion,
        agent_label=agent_label,
        passed=False,
        checks_passed=0,
        checks_total=1,
        workspace_clean=clean,
        elapsed_s=elapsed_s,
        notes=tuple(notes),
        raw_summary=agent_reply,
    )


def evaluate_pure_agent_suite(
    runner: Callable[[AgentBenchmarkTask, Path], str],
    *,
    agent_label: str,
    model_id: str,
    tasks: Sequence[AgentBenchmarkTask] | None = None,
    live_verified: bool = False,
) -> AgentBenchmarkReport:
    """Execute ``runner(task, workspace) -> final_reply`` across isolated task workspaces."""
    selected = tuple(tasks) if tasks is not None else default_pure_agent_tasks()
    results: list[AgentBenchmarkCaseResult] = []
    for task in selected:
        with tempfile.TemporaryDirectory(prefix=f"jaeger-bench-{task.task_id}-") as td:
            ws = materialize_benchmark_workspace(task, Path(td) / "workspace")
            t0 = time.monotonic()
            try:
                reply = str(runner(task, ws) or "")
            except Exception as exc:  # noqa: BLE001
                logger.debug("Benchmark runner raised on %s", task.task_id, exc_info=True)
                elapsed = time.monotonic() - t0
                results.append(
                    AgentBenchmarkCaseResult(
                        task_id=task.task_id,
                        criterion=task.criterion,
                        agent_label=agent_label,
                        passed=False,
                        checks_passed=0,
                        checks_total=1,
                        workspace_clean=True,
                        elapsed_s=elapsed,
                        notes=(f"runner error: {type(exc).__name__}: {exc}",),
                    )
                )
                continue
            elapsed = time.monotonic() - t0
            results.append(
                grade_benchmark_task(task, ws, agent_label=agent_label, agent_reply=reply, elapsed_s=elapsed)
            )
    return AgentBenchmarkReport(
        agent_label=agent_label,
        model_id=model_id,
        live_verified=live_verified,
        results=tuple(results),
    )


def compare_agent_reports(left: AgentBenchmarkReport, right: AgentBenchmarkReport) -> dict[str, Any]:
    """Build an objective head-to-head comparison scorecard (`win / loss / tie`)."""
    right_by_id = {r.task_id: r for r in right.results}
    left_wins = 0
    right_wins = 0
    ties_pass = 0
    ties_fail = 0
    rows: list[dict[str, Any]] = []
    for l_res in left.results:
        r_res = right_by_id.get(l_res.task_id)
        if r_res is None:
            continue
        if l_res.passed and not r_res.passed:
            verdict = f"{left.agent_label}_win"
            left_wins += 1
        elif r_res.passed and not l_res.passed:
            verdict = f"{right.agent_label}_win"
            right_wins += 1
        elif l_res.passed and r_res.passed:
            verdict = "tie_pass"
            ties_pass += 1
        else:
            verdict = "tie_fail"
            ties_fail += 1
        rows.append({
            "task_id": l_res.task_id,
            "criterion": l_res.criterion,
            "verdict": verdict,
            left.agent_label: {"passed": l_res.passed, "elapsed_s": round(l_res.elapsed_s, 2)},
            right.agent_label: {"passed": r_res.passed, "elapsed_s": round(r_res.elapsed_s, 2)},
        })
    return {
        "left_agent": left.agent_label,
        "right_agent": right.agent_label,
        "left_passed": left.passed_count,
        "right_passed": right.passed_count,
        "total_compared": len(rows),
        "left_wins": left_wins,
        "right_wins": right_wins,
        "ties_pass": ties_pass,
        "ties_fail": ties_fail,
        "tasks": rows,
    }


def compare_multi_agent_reports(reports: Mapping[str, AgentBenchmarkReport]) -> dict[str, Any]:
    """Build an objective N-way comparison scorecard (e.g. Jaeger vs Hermes vs OpenClaw)."""
    labels = list(reports.keys())
    if not labels:
        return {"agents": [], "total_compared": 0, "unique_solves": {}, "tasks": []}
    by_agent: dict[str, dict[str, AgentBenchmarkCaseResult]] = {
        label: {r.task_id: r for r in rep.results}
        for label, rep in reports.items()
    }
    task_ids = [r.task_id for r in reports[labels[0]].results]
    unique_solves: dict[str, int] = {label: 0 for label in labels}
    rows: list[dict[str, Any]] = []
    for tid in task_ids:
        present = {label: by_agent[label][tid] for label in labels if tid in by_agent[label]}
        if not present:
            continue
        passers = [label for label, res in present.items() if res.passed]
        if len(passers) == 1 and len(present) >= 2:
            unique_solves[passers[0]] += 1
        first_res = next(iter(present.values()))
        row: dict[str, Any] = {
            "task_id": tid,
            "criterion": first_res.criterion,
            "passers": passers,
            "agents": {
                label: {"passed": res.passed, "elapsed_s": round(res.elapsed_s, 2)}
                for label, res in present.items()
            },
        }
        rows.append(row)
    return {
        "agents": [
            {
                "agent": label,
                "model_id": reports[label].model_id,
                "passed": reports[label].passed_count,
                "total": reports[label].total,
                "pass_rate": round(reports[label].pass_rate, 4),
                "unique_solves": unique_solves[label],
            }
            for label in labels
        ],
        "total_compared": len(rows),
        "unique_solves": unique_solves,
        "tasks": rows,
    }


__all__ = [
    "AgentBenchmarkCaseResult",
    "AgentBenchmarkReport",
    "AgentBenchmarkTask",
    "compare_agent_reports",
    "compare_multi_agent_reports",
    "default_pure_agent_tasks",
    "evaluate_pure_agent_suite",
    "grade_benchmark_task",
    "load_benchmark_tasks_from_file",
    "materialize_benchmark_workspace",
]
