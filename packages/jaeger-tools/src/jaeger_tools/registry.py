"""ToolRegistry with cached reachability probes, progressive discovery, and Policy/Sandbox gating.

Harvested from:
- hermes-agent (`tools/registry.py`, `tools/tool_search.py`): cached `check_fn`
  availability probes + progressive disclosure for large MCP catalogs.
- MetaGPT (`tool_recommend.py`): token-overlap/BM25-style tool ranking by query.
- openai-codex (`tools/parallel.rs`): explicit `read_only` flag enabling safe
  read/write lock-partitioned parallel tool execution in `jaeger-loop`.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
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

ToolHandler = Callable[[Mapping[str, Any]], ToolResult]
ApprovalHandler = Callable[[ActionProposal, PolicyVerdict], bool]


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
            except Exception:
                self._available_cache = False
        return self._available_cache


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
        name: str = "jaeger_tools",
    ) -> None:
        self._name = name
        self._workspace = workspace.expanduser().resolve()
        self._policy = policy
        self._sandbox = sandbox
        self._autonomy_mode = autonomy_mode
        self._approval_handler = approval_handler
        self._tools: dict[str, ToolSpec] = {}

    def set_approval_handler(self, handler: ApprovalHandler | None) -> None:
        """Install an interactive blocking approval handler (hermes-agent approval_gateway_wait pattern)."""
        self._approval_handler = handler

    @property
    def name(self) -> str:
        return self._name

    def register(self, spec: ToolSpec) -> None:
        self._tools[spec.name] = spec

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

        args = coerce_args(dict(arguments), dict(spec.schema) if isinstance(spec.schema, Mapping) else None)
        schema = spec.schema if isinstance(spec.schema, Mapping) else {}
        required_keys = schema.get("required") if isinstance(schema.get("required"), Sequence) and not isinstance(schema.get("required"), (str, bytes)) else ()
        if required_keys and spec.name != "tool_call":
            missing = [
                str(req)
                for req in required_keys
                if req not in args or args[req] is None
            ]
            if missing:
                props = schema.get("properties") if isinstance(schema.get("properties"), Mapping) else {}
                accepted = ", ".join(sorted(str(k) for k in props.keys()))
                hint = f" Accepted properties: {accepted}." if accepted else ""
                return ToolResult(
                    tool_name=tool_name,
                    ok=False,
                    error=f"Missing required argument(s) for {spec.name}: {', '.join(missing)}.{hint}",
                )
        wants_unsandboxed = spec.name == "shell" and bool(args.get("unsandboxed"))
        effective_sandboxed = self._sandbox is not None and not wants_unsandboxed
        if wants_unsandboxed and self._policy is None and self._autonomy_mode != AutonomyMode.FULL_ACCESS:
            return ToolResult(
                tool_name=tool_name,
                ok=False,
                error="[denied] Unsandboxed shell execution requires policy approval or full_access mode.",
                metadata={"decision": "deny"},
            )
        if self._policy is not None:
            proposal = ActionProposal(
                tool_name=spec.name,
                arguments=args,
                workspace=self._workspace,
                actor=actor,
                session_id=session_id,
                tier=spec.tier,
                autonomy_mode=self._autonomy_mode,
                tool_source=spec.source,
                sandboxed=effective_sandboxed,
            )
            verdict = self._policy.evaluate(proposal)
            if verdict.decision == DecisionKind.REQUIRE_APPROVAL and self._approval_handler is not None:
                approved = False
                try:
                    approved = bool(self._approval_handler(proposal, verdict))
                except Exception as exc:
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

        try:
            return spec.handler(args)
        except Exception as exc:
            return ToolResult(tool_name=tool_name, ok=False, error=f"{type(exc).__name__}: {exc}")

    def register_shell_tool(self, *, allow_network: bool = False, timeout_s: float = 30.0) -> None:
        """Register a Policy+Sandbox-gated shell tool."""
        def _run_shell(args: Mapping[str, Any]) -> ToolResult:
            cmd = str(args.get("command") or args.get("cmd") or "")
            raw_cwd = str(args.get("cwd") or "").strip()
            unsandboxed = bool(args.get("unsandboxed"))
            run_cwd = self._workspace
            if raw_cwd:
                cand = Path(raw_cwd).expanduser()
                cand = cand.resolve() if cand.is_absolute() else (self._workspace / cand).resolve()
                if cand.is_dir() and (
                    self._autonomy_mode == AutonomyMode.FULL_ACCESS
                    or unsandboxed
                    or cand == self._workspace
                    or self._workspace in cand.parents
                ):
                    run_cwd = cand
            if sys.platform == "win32":
                ps = shutil.which("pwsh") or shutil.which("powershell")
                argv: list[str] = [ps, "-NoProfile", "-Command", cmd] if ps else ["cmd", "/c", cmd]
            else:
                argv = ["/bin/sh", "-c", cmd]
            if self._sandbox is not None and not unsandboxed:
                profile = SandboxProfile(workspace=run_cwd, allow_network=allow_network)
                spec = self._sandbox.prepare(argv, profile)
                argv = list(spec.argv)
            # Strip inherited PYTHONHOME / __PYVENV_LAUNCHER__ (e.g. from macOS .app launcher)
            # so `python3` commands inside shell never crash on a mismatched Python runtime.
            env = {
                k: v
                for k, v in os.environ.items()
                if k not in ("PYTHONHOME", "__PYVENV_LAUNCHER__")
            }
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            raw_timeout = args.get("timeout_s")
            effective_timeout = timeout_s
            if raw_timeout is not None:
                try:
                    effective_timeout = max(1.0, min(float(raw_timeout), 300.0))
                except (TypeError, ValueError):
                    effective_timeout = timeout_s
            proc = subprocess.run(
                argv,
                cwd=str(run_cwd),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=effective_timeout,
                env=env,
            )
            out = (proc.stdout or "") + (("\n" + proc.stderr) if proc.stderr else "")
            return ToolResult(
                tool_name="shell",
                ok=proc.returncode == 0,
                output=out.strip(),
                error=None if proc.returncode == 0 else f"exit code {proc.returncode}",
                metadata={"returncode": proc.returncode, "unsandboxed": unsandboxed},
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
                    "timeout_s": {"type": "number", "description": "Optional command timeout in seconds (1-300, default 30)"},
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
