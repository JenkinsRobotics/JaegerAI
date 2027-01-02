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
import time
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from copy import deepcopy
import inspect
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
from .worktree import WorktreeManager

import logging
logger = logging.getLogger(__name__)
_owner_approved_call: ContextVar[bool] = ContextVar("jaeger_owner_approved_call", default=False)
_direct_owner_order: ContextVar[bool] = ContextVar("jaeger_direct_owner_order", default=False)


def is_owner_approved_call() -> bool:
    return bool(_owner_approved_call.get())


def is_direct_owner_order() -> bool:
    return bool(_direct_owner_order.get())


@contextmanager
def bind_direct_owner_order(enabled: bool = True):
    token = _direct_owner_order.set(bool(enabled))
    try:
        yield
    finally:
        _direct_owner_order.reset(token)

ToolHandler = Callable[[Mapping[str, Any]], ToolResult]
ApprovalHandler = Callable[[ActionProposal, PolicyVerdict], bool]
_tool_session: ContextVar[str | None] = ContextVar("jaeger_builtin_tool_session", default=None)
_tool_cancel_event: ContextVar[Any] = ContextVar("jaeger_builtin_tool_cancel_event", default=None)
_tool_heartbeat_cb: ContextVar[Callable[[str], None] | None] = ContextVar("jaeger_builtin_tool_heartbeat", default=None)


@contextmanager
def bind_tool_execution_controls(
    *,
    cancel_event: Any = None,
    heartbeat: Callable[[str], None] | None = None,
):
    """Bind cooperative cancellation and liveness heartbeat callbacks for long-running tools."""
    c_tok = _tool_cancel_event.set(cancel_event)
    h_tok = _tool_heartbeat_cb.set(heartbeat)
    try:
        yield
    finally:
        _tool_cancel_event.reset(c_tok)
        _tool_heartbeat_cb.reset(h_tok)


@contextmanager
def bind_tool_session(session_id: str):
    token = _tool_session.set(session_id)
    try:
        yield
    finally:
        _tool_session.reset(token)


def tool_checkpoint(message: str = "") -> None:
    """Allow long local workflows to stop cooperatively and report liveness."""
    if _is_cancel_requested(_tool_cancel_event.get()):
        raise InterruptedError("Tool execution cancelled.")
    callback = _tool_heartbeat_cb.get()
    if message and callback:
        callback(message)


def current_tool_session() -> str | None:
    return _tool_session.get()


def _handler_accepts_cancel_event(handler: Any) -> bool:
    try:
        params = inspect.signature(handler).parameters
    except (TypeError, ValueError):
        logger.debug("Signature inspection unavailable for %r", handler, exc_info=True)
        return False
    return "cancel_event" in params or any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
    )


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
    # Unlike a cached dependency probe, plugin state may change mid-session.
    enabled_when: Callable[[], bool] | None = None
    _available_cache: bool | None = field(default=None, init=False, repr=False)

    def is_available(self, *, refresh: bool = False) -> bool:
        if self.enabled_when is not None:
            try:
                if not self.enabled_when():
                    return False
            except Exception:
                logger.debug("Tool availability check failed for %s", self.name, exc_info=True)
                return False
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


def workspace_command(cmd: str, path: str) -> str:
    """Resolve a bare leading interpreter once using only the restricted process PATH."""
    if re.match(r"^python(?:[ \t]|$)", cmd) and not shutil.which("python", path=path):
        if shutil.which("python3", path=path):
            return "python3" + cmd[6:]
    return cmd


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


def _is_cancel_requested(cancel_event: Any) -> bool:
    if cancel_event is None:
        return False
    is_set = getattr(cancel_event, "is_set", None)
    if callable(is_set):
        return bool(is_set())
    return bool(getattr(cancel_event, "is_cancelled", False))


def _communicate_with_liveness(
    proc: subprocess.Popen[bytes],
    *,
    name: str,
    timeout: float,
    cancel_event: Any = None,
    heartbeat: Callable[[str], None] | None = None,
    heartbeat_interval_s: float = 5.0,
) -> tuple[bytes, bytes, bool]:
    """Drain stdout/stderr while honoring cancellation and emitting periodic liveness heartbeats."""
    out_chunks: list[bytes] = []
    err_chunks: list[bytes] = []

    def _drain(stream: Any, bucket: list[bytes]) -> None:
        if stream is None:
            return
        try:
            while True:
                chunk = stream.read(65536)
                if not chunk:
                    break
                bucket.append(chunk)
        except OSError:
            logger.debug("Subprocess output pipe closed while draining %s", name)

    t_out = threading.Thread(target=_drain, args=(proc.stdout, out_chunks), daemon=True)
    t_err = threading.Thread(target=_drain, args=(proc.stderr, err_chunks), daemon=True)
    t_out.start()
    t_err.start()
    deadline = time.monotonic() + max(0.05, float(timeout))
    last_hb = time.monotonic()
    cancelled = False
    timed_out = False
    try:
        while proc.poll() is None:
            if _is_cancel_requested(cancel_event):
                cancelled = True
                break
            now = time.monotonic()
            if now >= deadline:
                timed_out = True
                break
            if heartbeat is not None and (now - last_hb) >= heartbeat_interval_s:
                last_hb = now
                try:
                    heartbeat(f"tool_running:{name}")
                except Exception:
                    logger.debug("Tool liveness heartbeat callback failed", exc_info=True)
            rem = deadline - now
            with suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=min(0.2, max(0.01, rem)))
    finally:
        if cancelled or timed_out or proc.poll() is None:
            if hasattr(os, "killpg"):
                with suppress(OSError):
                    os.killpg(proc.pid, signal.SIGKILL)
            with suppress(OSError):
                proc.kill()
            with suppress(subprocess.TimeoutExpired, OSError):
                proc.wait(timeout=2.0)
        t_out.join(timeout=2.0)
        t_err.join(timeout=2.0)
    if timed_out:
        raise subprocess.TimeoutExpired(proc.args, timeout)
    return b"".join(out_chunks), b"".join(err_chunks), cancelled


def run_workspace_command(
    argv: Sequence[str], *, cwd: Path, timeout: float, env: Mapping[str, str],
    receipt: dict[str, Any] | None = None,
    cancel_event: Any = None,
    heartbeat: Callable[[str], None] | None = None,
    name: str = "shell",
) -> subprocess.CompletedProcess[str]:
    """Keep one-shot commands and their background jobs in a dedicated group with liveness & cancel."""
    eff_cancel = cancel_event if cancel_event is not None else _tool_cancel_event.get()
    eff_hb = heartbeat if heartbeat is not None else _tool_heartbeat_cb.get()
    with subprocess.Popen(
        argv, cwd=cwd, env=env, start_new_session=True, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    ) as proc:
        try:
            stdout, stderr, cancelled = _communicate_with_liveness(
                proc, name=name, timeout=timeout, cancel_event=eff_cancel, heartbeat=eff_hb,
            )
        finally:
            # A redirected background job can still be alive after its parent exits.
            if hasattr(os, "killpg"):
                with suppress(OSError):
                    os.killpg(proc.pid, signal.SIGKILL)
        if cancelled:
            raise InterruptedError("Process cancelled before completion.")
        return _command_text(subprocess.CompletedProcess(argv, proc.returncode or 0, stdout, stderr), receipt)


def run_tool_command(
    name: str, argv: Sequence[str], *, cwd: Path, timeout: float, env: Mapping[str, str],
    restricted: bool, receipt: dict[str, Any],
) -> subprocess.CompletedProcess[str] | ToolResult:
    """Collect raw stdout evidence while keeping process groups cancellable and liveness-tracked."""
    eff_cancel = _tool_cancel_event.get()
    eff_hb = _tool_heartbeat_cb.get()
    if _is_cancel_requested(eff_cancel):
        return ToolResult(name, False, error="Cancelled before starting subprocess.", metadata={**receipt, "cancelled": True})
    try:
        return run_workspace_command(
            argv, cwd=cwd, timeout=timeout, env=env, receipt=receipt,
            cancel_event=eff_cancel, heartbeat=eff_hb, name=name,
        )
    except InterruptedError:
        return ToolResult(name, False, error="Cancelled while running subprocess.", metadata={**receipt, "cancelled": True})
    except subprocess.TimeoutExpired:
        # TimeoutExpired's message contains the full argv, including code and sandbox paths.
        return ToolResult(name, False, error=f"Process timed out after {timeout:g} seconds.", metadata={**receipt, "timed_out": True})


_ALLOW_BLANK_STRING_REQUIRED = frozenset({"replacement", "new_string", "new_text", "content", "text", "body"})


def _check_arg_type(key: str, val: Any, expected: Any) -> str | None:
    if expected == "object" and not isinstance(val, Mapping):
        return f"{key} must be an object"
    if expected == "array" and not isinstance(val, (list, tuple)):
        return f"{key} must be an array"
    if expected == "boolean" and not isinstance(val, bool):
        return f"{key} must be a boolean"
    if expected == "integer" and (isinstance(val, bool) or not isinstance(val, int)):
        return f"{key} must be an integer"
    if expected == "number" and (isinstance(val, bool) or not isinstance(val, (int, float))):
        return f"{key} must be a number"
    return None


def _validate_tool_arguments(spec: ToolSpec, tool_name: str, args: Mapping[str, Any]) -> ToolResult | None:
    if spec.name == "tool_call":
        return None
    schema = spec.schema if isinstance(spec.schema, Mapping) else {}
    props = schema.get("properties") if isinstance(schema.get("properties"), Mapping) else {}
    raw_req = schema.get("required")
    required_keys = raw_req if isinstance(raw_req, Sequence) and not isinstance(raw_req, (str, bytes)) else ()
    missing = [
        str(req)
        for req in required_keys
        if req not in args
        or args[req] is None
        or (isinstance(args[req], str) and not args[req].strip() and str(req) not in _ALLOW_BLANK_STRING_REQUIRED)
    ]
    type_errors: list[str] = []
    for key, val in args.items():
        prop_schema = props.get(key)
        if not isinstance(prop_schema, Mapping) or val is None:
            continue
        err = _check_arg_type(key, val, prop_schema.get("type"))
        if err:
            type_errors.append(err)
    if not missing and not type_errors:
        return None
    accepted = ", ".join(sorted(str(k) for k in props.keys()))
    hint = f" Accepted properties: {accepted}." if accepted else ""
    if spec.name == "load_workspace_skill":
        hint += ' Example: {"name": "<skill-name>"} (or call search_workspace_skills first to list names).'
    parts: list[str] = []
    if missing:
        parts.append(f"Missing required argument(s) for {spec.name}: {', '.join(missing)}.")
    if type_errors:
        parts.append(f"Invalid argument type(s) for {spec.name}: {'; '.join(type_errors)}.")
    return ToolResult(
        tool_name=tool_name,
        ok=False,
        error=" ".join(parts) + hint,
        metadata={
            "error_code": "invalid_arguments",
            "target_tool": spec.name,
            "missing_required": missing,
            "type_errors": type_errors,
            "accepted_properties": sorted(str(k) for k in props.keys()),
        },
    )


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
        spec = self._tools.get(tool_name)
        if spec is not None and spec.enabled_when is not None and not spec.is_available():
            return None
        return spec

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
        # Normalize Grok's plural spelling before validation and permission review.
        if spec.name == "write_file" and "content" not in args and isinstance(args.get("contents"), str):
            args["content"] = args.pop("contents")
        if spec.name == "load_workspace_skill" and not str(args.get("name") or "").strip():
            for alias in ("skill", "skill_name", "skill_id", "id", "slug", "target", "title", "query", "path"):
                val = args.get(alias)
                if isinstance(val, str) and val.strip():
                    args["name"] = val.strip()
                    break
        validation_err = _validate_tool_arguments(spec, tool_name, args)
        if validation_err is not None:
            return validation_err
        wants_unsandboxed = spec.name == "shell" and bool(args.get("unsandboxed"))
        effective_sandboxed = self._sandbox is not None and not wants_unsandboxed
        if wants_unsandboxed and self._proposal_context.get("workspace_only"):
            return ToolResult(tool_name, False, error="This task requires the workspace sandbox.")
        if wants_unsandboxed and getattr(self._sandbox, "workspace_only", False):
            return ToolResult(tool_name, False, error="Offline shell requires the workspace sandbox.")
        if wants_unsandboxed and self._policy is None and self._autonomy_mode != AutonomyMode.FULL_ACCESS:
            return ToolResult(
                tool_name=tool_name,
                ok=False,
                error="[denied] Unsandboxed shell execution requires policy approval or full_access mode.",
                metadata={"decision": "deny"},
            )
        owner_approved = False
        restricted_ws = bool(
            getattr(self._sandbox, "workspace_only", False)
            or self._proposal_context.get("workspace_only")
        )
        direct_owner_turn = (
            is_direct_owner_order()
            and not self._proposal_context.get("bot_id")
            and not restricted_ws
            and self._autonomy_mode != AutonomyMode.ASK_ON_WRITE
        )
        if self._policy is not None:
            effective_session = session_id if session_id != "default" else (current_tool_session() or session_id)
            prop_ctx = dict(self._proposal_context)
            if direct_owner_turn:
                prop_ctx["direct_owner_order"] = True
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
                context=prop_ctx,
            )
            verdict = self._policy.evaluate(proposal)
            if verdict.decision == DecisionKind.ALLOW and verdict.granted_by == "smart_approver" and not restricted_ws:
                owner_approved = True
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
                owner_approved = True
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
        approved_token = _owner_approved_call.set(True) if owner_approved else None
        cancel_ev = _tool_cancel_event.get()
        try:
            if cancel_ev is not None and _handler_accepts_cancel_event(spec.handler):
                return spec.handler(args, cancel_event=cancel_ev)
            return spec.handler(args)
        except Exception as exc:
            logger.debug("execute: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
            return ToolResult(tool_name=tool_name, ok=False, error=f"{type(exc).__name__}: {exc}")
        finally:
            if approved_token is not None:
                _owner_approved_call.reset(approved_token)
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
            worker = bool(self._proposal_context.get("temporary_worker"))
            restricted = worker or getattr(self._sandbox, "workspace_only", False)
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
                direct_allowed = (
                    is_direct_owner_order()
                    and not self._proposal_context.get("bot_id")
                    and self._autonomy_mode != AutonomyMode.ASK_ON_WRITE
                )
                allow_outside = not restricted and (
                    self._autonomy_mode == AutonomyMode.FULL_ACCESS
                    or unsandboxed
                    or is_owner_approved_call()
                    or direct_allowed
                )
                in_extra = (worker or not restricted) and any(
                    cand == root or cand.is_relative_to(root) for root in self._extra_writable_roots
                )
                if not allow_outside and not in_extra and not cand.is_relative_to(self._workspace):
                    return ToolResult("shell", False, error="Working directory is outside the workspace. Command did not run.")
                if not cand.is_dir():
                    return ToolResult("shell", False, error="Working directory is missing or inaccessible. Command did not run.")
                run_cwd = cand
            if worker and run_cwd == self._workspace and cmd.startswith("git diff"):
                try:
                    diff = WorktreeManager().worker_diff(run_cwd, cmd)
                except (OSError, ValueError, RuntimeError):
                    return ToolResult("shell", False, error="Cannot verify the managed checkout for diff review.")
                if diff is not None:
                    return ToolResult("shell", True, output=diff.strip(),
                                      metadata={"returncode": 0, "backend": "managed_worktree_diff"})
            if sys.platform == "win32":
                ps = shutil.which("pwsh") or shutil.which("powershell")
                argv: list[str] = [ps, "-NoProfile", "-Command", cmd] if ps else ["cmd", "/c", cmd]
            else:
                if restricted:
                    cmd = workspace_command(cmd, workspace_shell_env(self._workspace)["PATH"])
                argv = ["/bin/sh", "-c", cmd]
            original = tuple(argv)
            backend = ""
            if self._sandbox is not None and not unsandboxed:
                extra_roots = self._extra_writable_roots if worker or not restricted else ()
                if not restricted and run_cwd != self._workspace and self._workspace not in extra_roots:
                    extra_roots = (*extra_roots, self._workspace)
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
                if worker and self._extra_writable_roots:
                    env["TMPDIR"] = str(self._extra_writable_roots[0])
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
                if restricted and "No module named pytest" in (proc.stderr or ""):
                    failure = replace(failure, error=f"{failure.error}. pytest unavailable offline. "
                                      "For unittest projects use python3 -m unittest discover. Do not install packages.")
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
