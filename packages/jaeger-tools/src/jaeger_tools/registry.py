"""ToolRegistry with cached reachability probes, progressive discovery, and Policy/Sandbox gating.

Harvested from:
- hermes-agent (`tools/registry.py`, `tools/tool_search.py`): cached `check_fn`
  availability probes + progressive disclosure for large MCP catalogs.
- MetaGPT (`tool_recommend.py`): token-overlap/BM25-style tool ranking by query.
- openai-codex (`tools/parallel.rs`): explicit `read_only` flag enabling safe
  read/write lock-partitioned parallel tool execution in `jaeger-loop`.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from jaeger_contracts import (
    ActionProposal,
    AutonomyMode,
    DecisionKind,
    PolicyPort,
    PolicyVerdict,
    SandboxPort,
    SandboxProfile,
    ToolResult,
)

from .arg_coercion import coerce_args
from .process_evidence import process_receipt
from .process_feedback import failed_process

import logging
logger = logging.getLogger(__name__)

ToolHandler = Callable[[Mapping[str, Any]], ToolResult]
ApprovalHandler = Callable[[ActionProposal, PolicyVerdict], bool]
_tool_session: ContextVar[str | None] = ContextVar("jaeger_builtin_tool_session", default=None)


@contextmanager
def bind_tool_session(session_id: str):
    token = _tool_session.set(session_id)
    try:
        yield
    finally:
        _tool_session.reset(token)


def current_tool_session() -> str | None:
    return _tool_session.get()


@dataclass
class ToolSpec:
    name: str
    description: str
    schema: Mapping[str, Any]
    handler: ToolHandler
    tier: str = "write_local"
    read_only: bool = False
    source: str = "builtin"
    check_fn: Callable[[], bool] | None = None
    tags: tuple[str, ...] = ()
    _available_cache: bool | None = field(default=None, init=False, repr=False)

    def is_available(self, *, refresh: bool = False) -> bool:
        if self.check_fn is None:
            return True
        if refresh or self._available_cache is None:
            try:
                self._available_cache = bool(self.check_fn())
            except Exception as exc:
                logger.debug("is_available: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                self._available_cache = False
        return self._available_cache


def workspace_shell_env(workspace: Path) -> dict[str, str]:
    """Minimal environment for private project processes. Never copy provider secrets."""
    return {
        "PATH": (
            "/opt/homebrew/bin:/usr/local/bin:/Applications/Xcode.app/Contents/Developer/usr/bin:"
            "/Library/Developer/CommandLineTools/usr/bin:/usr/bin:/bin:/usr/sbin:/sbin"
            if sys.platform == "darwin" else "/usr/local/bin:/usr/bin:/bin"
        ),
        "HOME": str(workspace), "TMPDIR": str(workspace),
        "LANG": "en_US.UTF-8", "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1",
    }


def _command_text(
    process: subprocess.CompletedProcess[bytes], receipt: dict[str, Any] | None,
) -> subprocess.CompletedProcess[str]:
    """Measure successful streams before decoding, filtering, clipping or trimming."""
    if receipt is not None and process.returncode == 0:
        if process.stdout:
            receipt.update(stdout_sha256=hashlib.sha256(process.stdout).hexdigest(), stdout_size=len(process.stdout))
        if process.stderr:
            receipt["stderr_size"] = len(process.stderr)

    def decode(stream: bytes) -> str:
        return stream.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")

    return subprocess.CompletedProcess(process.args, process.returncode, decode(process.stdout), decode(process.stderr))


def run_workspace_command(
    argv: Sequence[str], *, cwd: Path, timeout: float, env: Mapping[str, str],
    receipt: dict[str, Any] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Keep one-shot private commands and their background jobs in a dedicated group."""
    with subprocess.Popen(
        argv, cwd=cwd, env=env, start_new_session=True, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    ) as proc:
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        finally:
            # A redirected background job can still be alive after its parent exits.
            with suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
        return _command_text(subprocess.CompletedProcess(argv, proc.returncode, stdout, stderr), receipt)


def run_tool_command(
    name: str, argv: Sequence[str], *, cwd: Path, timeout: float, env: Mapping[str, str],
    restricted: bool, receipt: dict[str, Any],
) -> subprocess.CompletedProcess[str] | ToolResult:
    """Collect raw stdout evidence before rendering the display text for either process tool."""
    try:
        if restricted:
            return run_workspace_command(argv, cwd=cwd, timeout=timeout, env=env, receipt=receipt)
        process = subprocess.run(
            argv, cwd=str(cwd), capture_output=True, check=False, timeout=timeout, env=env,
        )
        return _command_text(process, receipt)
    except subprocess.TimeoutExpired:
        # TimeoutExpired's message contains the full argv, including code and sandbox paths.
        return ToolResult(name, False, error=f"Process timed out after {timeout:g} seconds.", metadata=receipt)


class ToolRegistry:
    """Composable ToolPort implementation with progressive search and authority gating."""

    def __init__(
        self,
        *,
        workspace: Path,
        policy: PolicyPort | None = None,
        sandbox: SandboxPort | None = None,
        autonomy_mode: AutonomyMode = AutonomyMode.WORKSPACE_SANDBOX,
        approval_handler: ApprovalHandler | None = None,
        proposal_context: Mapping[str, Any] | None = None,
        name: str = "jaeger_tools",
        allowed_tools: frozenset[str] | None = None,
        extra_writable_roots: Sequence[Path] = (),
    ) -> None:
        self._name = name
        self._allowed_tools = allowed_tools
        self._workspace = workspace.expanduser().resolve()
        self._extra_writable_roots: tuple[Path, ...] = tuple(
            dict.fromkeys(Path(p).expanduser().resolve() for p in extra_writable_roots)
        )
        self._policy = policy
        self._sandbox = sandbox
        self._autonomy_mode = autonomy_mode
        self._approval_handler = approval_handler
        self._proposal_context = dict(proposal_context or {})
        self._tools: dict[str, ToolSpec] = {}
        self._catalog_lock = threading.Lock()
        self._caller: ContextVar[tuple[str, str] | None] = ContextVar("registry_caller", default=None)

    def set_approval_handler(self, handler: ApprovalHandler | None) -> None:
        """Install an interactive blocking approval handler (hermes-agent approval_gateway_wait pattern)."""
        self._approval_handler = handler

    @property
    def name(self) -> str:
        return self._name

    def register(self, spec: ToolSpec) -> None:
        if self._allowed_tools is None or spec.name in self._allowed_tools:
            # A live catalog refresh can race with session creation and discovery.
            with self._catalog_lock:
                self._tools = {**self._tools, spec.name: spec}

    def unregister(self, spec: ToolSpec) -> bool:
        """Withdraw this registration without deleting a replacement of the same name."""
        with self._catalog_lock:
            if self._tools.get(spec.name) is not spec:
                return False
            remaining = self._tools.copy()
            del remaining[spec.name]
            self._tools = remaining
            return True

    def get_spec(self, tool_name: str) -> ToolSpec | None:
        return self._tools.get(tool_name)

    def is_read_only(self, tool_name: str) -> bool:
        spec = self._tools.get(tool_name)
        return bool(spec.read_only) if spec is not None else False

    def list_tools(self, *, query: str | None = None, limit: int | None = None) -> Sequence[Mapping[str, Any]]:
        available = [t for t in self._tools.values() if t.is_available()]
        if query:
            q_tokens = set(re.findall(r"[a-z0-9_]+", query.lower()))

            def _score(t: ToolSpec) -> int:
                hay = f"{t.name} {t.description} {' '.join(t.tags)}".lower()
                return sum(2 if tok in t.name.lower() else 1 for tok in q_tokens if tok in hay)

            scored = [(s, t) for t in available if (s := _score(t)) > 0]
            scored.sort(key=lambda pair: (-pair[0], pair[1].name))
            cap = 20 if limit is None else max(0, int(limit))
            available = [t for _, t in scored[:cap]]
        elif limit is not None:
            available = available[: max(0, int(limit))]

        return [
            {
                "name": t.name,
                "description": t.description,
                "schema": dict(t.schema),
                "tier": t.tier,
                "read_only": t.read_only,
                "source": t.source,
            }
            for t in available
        ]

    def execute(
        self,
        tool_name: str,
        arguments: Mapping[str, Any],
        *,
        actor: str = "owner:local",
        session_id: str = "default",
    ) -> ToolResult:
        spec = self._tools.get(tool_name)
        if spec is None or not spec.is_available():
            return ToolResult(tool_name=tool_name, ok=False, error=f"Unknown or unavailable tool: {tool_name!r}")

        # A caller may still hold nested lists while an owner reviews this proposal.
        args = coerce_args(deepcopy(dict(arguments)), dict(spec.schema) if isinstance(spec.schema, Mapping) else None)
        if spec.name == "load_workspace_skill" and not str(args.get("name") or "").strip():
            for alias in ("skill", "skill_name", "id", "slug", "target"):
                val = args.get(alias)
                if isinstance(val, str) and val.strip():
                    args["name"] = val.strip()
                    break
        schema = spec.schema if isinstance(spec.schema, Mapping) else {}
        required_keys = schema.get("required") if isinstance(schema.get("required"), Sequence) and not isinstance(schema.get("required"), (str, bytes)) else ()
        if required_keys and spec.name != "tool_call":
            missing = [
                str(req)
                for req in required_keys
                if req not in args or args[req] is None
                or (spec.name == "load_workspace_skill" and req == "name" and isinstance(args[req], str) and not args[req].strip())
            ]
            if missing:
                props = schema.get("properties") if isinstance(schema.get("properties"), Mapping) else {}
                accepted = ", ".join(sorted(str(k) for k in props.keys()))
                hint = f" Accepted properties: {accepted}." if accepted else ""
                if spec.name == "load_workspace_skill":
                    hint += ' Example: {"name": "<skill-name>"} (or call search_workspace_skills first to list names).'
                return ToolResult(
                    tool_name=tool_name,
                    ok=False,
                    error=f"Missing required argument(s) for {spec.name}: {', '.join(missing)}.{hint}",
                )
        wants_unsandboxed = spec.name == "shell" and bool(args.get("unsandboxed"))
        effective_sandboxed = self._sandbox is not None and not wants_unsandboxed
        if wants_unsandboxed and getattr(self._sandbox, "workspace_only", False):
            return ToolResult(tool_name, False, error="Offline shell requires the workspace sandbox.")
        if wants_unsandboxed and self._policy is None and self._autonomy_mode != AutonomyMode.FULL_ACCESS:
            return ToolResult(
                tool_name=tool_name,
                ok=False,
                error="[denied] Unsandboxed shell execution requires policy approval or full_access mode.",
                metadata={"decision": "deny"},
            )
        if self._policy is not None:
            effective_session = session_id if session_id != "default" else (current_tool_session() or session_id)
            proposal = ActionProposal(
                tool_name=spec.name,
                arguments=args,
                workspace=self._workspace,
                actor=actor,
                session_id=effective_session,
                tier=spec.tier,
                autonomy_mode=self._autonomy_mode,
                tool_source=spec.source,
                sandboxed=effective_sandboxed,
                context=dict(self._proposal_context),
            )
            verdict = self._policy.evaluate(proposal)
            if verdict.decision == DecisionKind.REQUIRE_APPROVAL and self._approval_handler is not None:
                approved = False
                try:
                    approved = bool(self._approval_handler(proposal, verdict))
                except Exception as exc:
                    logger.debug("execute: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                    return ToolResult(
                        tool_name=tool_name,
                        ok=False,
                        error=f"[require_approval] Approval wait failed: {exc}",
                        metadata={"decision": verdict.decision.value, "policy_name": verdict.policy_name},
                    )
                if not approved:
                    return ToolResult(
                        tool_name=tool_name,
                        ok=False,
                        error=f"[denied] Owner denied or timed out approval for {tool_name}: {verdict.reason}",
                        metadata={"decision": "deny", "policy_name": verdict.policy_name},
                    )
            elif not verdict.is_authorized:
                return ToolResult(
                    tool_name=tool_name,
                    ok=False,
                    error=f"[{verdict.decision.value}] {verdict.reason}",
                    metadata={"decision": verdict.decision.value, "policy_name": verdict.policy_name},
                )
            if verdict.decision == DecisionKind.MODIFY and verdict.authorized_arguments is not None:
                args = dict(verdict.authorized_arguments)

        effective_sess = session_id if session_id != "default" else (current_tool_session() or session_id)
        token = self._caller.set((actor, effective_sess))
        sess_token = _tool_session.set(effective_sess) if effective_sess and effective_sess != "default" else None
        try:
            return spec.handler(args)
        except Exception as exc:
            logger.debug("execute: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
            return ToolResult(tool_name=tool_name, ok=False, error=f"{type(exc).__name__}: {exc}")
        finally:
            if sess_token is not None:
                _tool_session.reset(sess_token)
            self._caller.reset(token)

    def execute_nested(self, name: str, arguments: Mapping[str, Any]) -> ToolResult:
        """Dispatch deferred tools with the originating caller's authority and session grants."""
        caller = self._caller.get()
        if caller is None:
            return ToolResult(name, False, error="Nested tool requires an active registry caller.")
        actor, session_id = caller
        return self.execute(name, arguments, actor=actor, session_id=session_id)

    def register_shell_tool(self, *, allow_network: bool = False, timeout_s: float = 30.0) -> None:
        """Register a Policy+Sandbox-gated shell tool."""
        def _run_shell(args: Mapping[str, Any]) -> ToolResult:
            cmd = str(args.get("command") or args.get("cmd") or "")
            raw_cwd = args.get("cwd")
            unsandboxed = bool(args.get("unsandboxed"))
            restricted = getattr(self._sandbox, "workspace_only", False)
            if restricted and unsandboxed:
                return ToolResult("shell", False, error="Offline shell requires the workspace sandbox.")
            run_cwd = self._workspace
            if raw_cwd is not None and raw_cwd != "":
                # A fallback or whitespace normalization can send a write to a different checkout.
                if not isinstance(raw_cwd, str):
                    return ToolResult("shell", False, error="Working directory must be a path. Command did not run.")
                if raw_cwd != raw_cwd.strip():
                    return ToolResult("shell", False, error="Working directory contains leading or trailing whitespace. Command did not run.")
                try:
                    cand = (self._workspace / Path(raw_cwd).expanduser()).resolve()
                except (OSError, RuntimeError, ValueError):
                    return ToolResult("shell", False, error="Cannot resolve the working directory. Command did not run.")
                allow_outside = not restricted and (self._autonomy_mode == AutonomyMode.FULL_ACCESS or unsandboxed)
                in_extra = (not restricted) and any(
                    cand == root or cand.is_relative_to(root) for root in self._extra_writable_roots
                )
                if not allow_outside and not in_extra and not cand.is_relative_to(self._workspace):
                    return ToolResult("shell", False, error="Working directory is outside the workspace. Command did not run.")
                if not cand.is_dir():
                    return ToolResult("shell", False, error="Working directory is missing or inaccessible. Command did not run.")
                run_cwd = cand
            if sys.platform == "win32":
                ps = shutil.which("pwsh") or shutil.which("powershell")
                argv: list[str] = [ps, "-NoProfile", "-Command", cmd] if ps else ["cmd", "/c", cmd]
            else:
                argv = ["/bin/sh", "-c", cmd]
            original = tuple(argv)
            backend = ""
            if self._sandbox is not None and not unsandboxed:
                extra_roots = () if restricted else self._extra_writable_roots
                profile = SandboxProfile(
                    workspace=self._workspace if restricted else run_cwd,
                    writable_roots=extra_roots,
                    allow_network=allow_network,
                )
                spec = self._sandbox.prepare(argv, profile)
                argv = list(spec.argv)
                backend = getattr(spec, "backend", "")
            # Strip inherited PYTHONHOME / __PYVENV_LAUNCHER__ (e.g. from macOS .app launcher)
            # so `python3` commands inside shell never crash on a mismatched Python runtime.
            env = {
                k: v
                for k, v in os.environ.items()
                if k not in ("PYTHONHOME", "__PYVENV_LAUNCHER__")
            }
            if restricted:
                env = workspace_shell_env(self._workspace)
            elif self._sandbox is not None and not unsandboxed:
                env["TMPDIR"] = str(self._extra_writable_roots[0] if self._extra_writable_roots else Path("/tmp"))
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            raw_timeout = args.get("timeout_s")
            effective_timeout = timeout_s
            if raw_timeout is not None:
                try:
                    effective_timeout = max(1.0, min(float(raw_timeout), 600.0))
                except (TypeError, ValueError):
                    effective_timeout = timeout_s
            receipt = process_receipt(original, argv, run_cwd, env, backend)
            proc = run_tool_command(
                "shell", argv, cwd=run_cwd, timeout=effective_timeout, env=env, restricted=restricted, receipt=receipt,
            )
            if isinstance(proc, ToolResult):
                return proc
            if proc.returncode:
                failure = failed_process(
                    "shell", proc.returncode, proc.stdout or "", proc.stderr or "", unsandboxed=unsandboxed,
                )
                return replace(failure, metadata={**failure.metadata, **receipt})
            out = (proc.stdout or "") + (("\n" + proc.stderr) if proc.stderr else "")
            return ToolResult(
                tool_name="shell",
                ok=True,
                output=out.strip(),
                metadata={"returncode": proc.returncode, "unsandboxed": unsandboxed, **receipt},
            )

        self.register(ToolSpec(
            name="shell",
            description=(
                "Execute a shell command (sandboxed inside workspace by default; full host access in full_access mode). "
                "Set `unsandboxed: true` with a short `reason` ONLY when a command genuinely needs host network, GUI apps, "
                "brew/git push, or host paths outside workspace — triggers a 1-click owner approval card in sandboxed modes."
            ),
            schema={
                "type": "object",
                "properties": {
                    "command": {"type": "string"},
                    "cwd": {"type": "string"},
                    "timeout_s": {"type": "number", "description": "Optional command timeout in seconds (1-600, default 30). Request up to 600 for long verification runs such as ./jaeger verify ci."},
                    "unsandboxed": {"type": "boolean"},
                    "reason": {"type": "string"},
                },
                "required": ["command"],
            },
            handler=_run_shell,
            tier="write_local",
            read_only=False,
            tags=("bash", "terminal", "exec", "pytest", "git"),
        ))
