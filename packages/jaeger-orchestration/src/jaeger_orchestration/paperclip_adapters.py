"""Paperclip-inspired framework-agnostic 3rd-party agent adapter layer for Jaeger.

Mirrors Paperclip's Bring-Your-Own-Agent contract (`packages/adapter-utils/src/types.ts`):
- Local execution-workspace `cwd` is the single persistence boundary across runs.
- Every 3rd-party agent (Hermes, Antigravity `agy`, Codex, HTTP webhooks, or any CLI)
  implements the same `probe()` + `execute()` + `describe()` interface.
- Per-agent budget caps enforce a hard stop before execution when exhausted.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable

AdapterBillingType = Literal[
    "api",
    "subscription",
    "metered_api",
    "subscription_included",
    "credits",
    "fixed",
    "unknown",
]

AdapterErrorFamily = Literal[
    "configuration",
    "transient_upstream",
    "provider_quota",
    "budget_exceeded",
    "timeout",
    "execution_failed",
]


@dataclass(frozen=True)
class AdapterProbeResult:
    adapter_type: str
    available: bool
    binary_or_url: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AdapterExecutionContext:
    run_id: str
    prompt: str
    cwd: str
    task_id: str = ""
    session_id: str | None = None
    timeout_s: float = 120.0
    env: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class AdapterExecutionResult:
    ok: bool
    adapter_type: str
    run_id: str
    exit_code: int | None
    timed_out: bool = False
    output: str = ""
    stderr: str = ""
    error_message: str | None = None
    error_family: AdapterErrorFamily | None = None
    cost_usd: float = 0.0
    billing_type: AdapterBillingType = "unknown"
    session_id: str | None = None
    duration_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@runtime_checkable
class AgentAdapter(Protocol):
    adapter_type: str
    label: str
    billing_type: AdapterBillingType

    def describe(self) -> dict[str, Any]: ...
    def probe(self, config: dict[str, Any] | None = None) -> AdapterProbeResult: ...
    def execute(
        self, ctx: AdapterExecutionContext, config: dict[str, Any] | None = None
    ) -> AdapterExecutionResult: ...


def _resolve_binary(candidates: list[str]) -> str:
    for cand in candidates:
        expanded = os.path.expanduser(cand)
        if os.path.isabs(expanded) and os.access(expanded, os.X_OK):
            return expanded
        found = shutil.which(expanded)
        if found:
            return found
    return ""


def _classify_error(stderr: str, exit_code: int | None, timed_out: bool) -> AdapterErrorFamily | None:
    if timed_out:
        return "timeout"
    if exit_code == 0:
        return None
    low = (stderr or "").lower()
    if any(k in low for k in ("quota", "rate limit", "429", "insufficient_quota")):
        return "provider_quota"
    if any(k in low for k in ("not found", "no such file", "unauthorized", "401", "invalid_grant")):
        return "configuration"
    return "execution_failed"


class CliAgentAdapter:
    """Framework-agnostic subprocess adapter for any local CLI agent."""

    def __init__(
        self,
        *,
        adapter_type: str,
        label: str,
        binary_candidates: list[str],
        default_args: list[str] | None = None,
        prompt_flag: str | None = None,
        billing_type: AdapterBillingType = "subscription",
        description: str = "",
    ) -> None:
        self.adapter_type = adapter_type
        self.label = label
        self.binary_candidates = list(binary_candidates)
        self.default_args = list(default_args or [])
        self.prompt_flag = prompt_flag
        self.billing_type: AdapterBillingType = billing_type
        self.description = description

    def describe(self) -> dict[str, Any]:
        return {
            "adapter_type": self.adapter_type,
            "label": self.label,
            "billing_type": self.billing_type,
            "description": self.description,
            "candidates": self.binary_candidates,
        }

    def probe(self, config: dict[str, Any] | None = None) -> AdapterProbeResult:
        cfg = config or {}
        override = str(cfg.get("command") or "").strip()
        cands = [override] + self.binary_candidates if override else self.binary_candidates
        resolved = _resolve_binary(cands)
        if not resolved:
            return AdapterProbeResult(
                adapter_type=self.adapter_type,
                available=False,
                detail=f"Binary not found in candidates: {cands}",
            )
        return AdapterProbeResult(
            adapter_type=self.adapter_type,
            available=True,
            binary_or_url=resolved,
            detail="Executable ready",
        )

    def execute(
        self, ctx: AdapterExecutionContext, config: dict[str, Any] | None = None
    ) -> AdapterExecutionResult:
        started = time.monotonic()
        probe = self.probe(config)
        if not probe.available:
            return AdapterExecutionResult(
                ok=False,
                adapter_type=self.adapter_type,
                run_id=ctx.run_id,
                exit_code=None,
                error_message=probe.detail,
                error_family="configuration",
                billing_type=self.billing_type,
            )

        cfg = config or {}
        extra_args = [str(a) for a in (cfg.get("args") or self.default_args)]
        argv = [probe.binary_or_url, *extra_args]
        if self.prompt_flag is not None:
            argv.extend([self.prompt_flag, ctx.prompt])
        elif ctx.prompt:
            argv.append(ctx.prompt)

        cwd = Path(ctx.cwd).expanduser()
        if not cwd.is_dir():
            return AdapterExecutionResult(
                ok=False,
                adapter_type=self.adapter_type,
                run_id=ctx.run_id,
                exit_code=None,
                error_message=f"Execution workspace does not exist: {cwd}",
                error_family="configuration",
                billing_type=self.billing_type,
            )

        env = os.environ.copy()
        env.update({str(k): str(v) for k, v in ctx.env.items()})
        env["JAEGER_RUN_ID"] = ctx.run_id
        if ctx.task_id:
            env["JAEGER_TASK_ID"] = ctx.task_id

        try:
            proc = subprocess.run(
                argv,
                cwd=str(cwd),
                env=env,
                capture_output=True,
                text=True,
                timeout=max(1.0, float(ctx.timeout_s)),
            )
            dur = int((time.monotonic() - started) * 1000)
            fam = _classify_error(proc.stderr, proc.returncode, False)
            return AdapterExecutionResult(
                ok=proc.returncode == 0,
                adapter_type=self.adapter_type,
                run_id=ctx.run_id,
                exit_code=proc.returncode,
                output=proc.stdout.strip(),
                stderr=proc.stderr.strip(),
                error_message=proc.stderr.strip() if proc.returncode != 0 else None,
                error_family=fam,
                billing_type=self.billing_type,
                session_id=ctx.session_id,
                duration_ms=dur,
            )
        except subprocess.TimeoutExpired as exc:
            dur = int((time.monotonic() - started) * 1000)
            return AdapterExecutionResult(
                ok=False,
                adapter_type=self.adapter_type,
                run_id=ctx.run_id,
                exit_code=None,
                timed_out=True,
                output=(exc.stdout or "").decode("utf-8", errors="ignore") if isinstance(exc.stdout, bytes) else str(exc.stdout or ""),
                stderr=(exc.stderr or "").decode("utf-8", errors="ignore") if isinstance(exc.stderr, bytes) else str(exc.stderr or ""),
                error_message=f"Adapter timed out after {ctx.timeout_s}s",
                error_family="timeout",
                billing_type=self.billing_type,
                session_id=ctx.session_id,
                duration_ms=dur,
            )


class HttpAgentAdapter:
    """Framework-agnostic HTTP adapter for OpenAI-compatible or webhook agents."""

    adapter_type = "http_agent"
    label = "HTTP / OpenAI-Compatible Agent"
    billing_type: AdapterBillingType = "api"

    def describe(self) -> dict[str, Any]:
        return {
            "adapter_type": self.adapter_type,
            "label": self.label,
            "billing_type": self.billing_type,
            "description": "Calls any HTTP OpenAI-compatible chat endpoint or agent webhook.",
            "config_fields": ["url", "model", "api_key_env"],
        }

    def probe(self, config: dict[str, Any] | None = None) -> AdapterProbeResult:
        url = str((config or {}).get("url") or "http://127.0.0.1:8000/v1/models").strip()
        return AdapterProbeResult(
            adapter_type=self.adapter_type,
            available=url.startswith(("http://", "https://")),
            binary_or_url=url,
            detail="Configured HTTP target" if url.startswith(("http://", "https://")) else "Invalid URL",
        )

    def execute(
        self, ctx: AdapterExecutionContext, config: dict[str, Any] | None = None
    ) -> AdapterExecutionResult:
        started = time.monotonic()
        cfg = config or {}
        url = str(cfg.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            return AdapterExecutionResult(
                ok=False,
                adapter_type=self.adapter_type,
                run_id=ctx.run_id,
                exit_code=None,
                error_message="Missing or invalid 'url' in http_agent config.",
                error_family="configuration",
                billing_type=self.billing_type,
            )
        headers = {"Content-Type": "application/json"}
        api_key_env = str(cfg.get("api_key_env") or "").strip()
        if api_key_env and os.environ.get(api_key_env):
            headers["Authorization"] = f"Bearer {os.environ[api_key_env]}"
        payload: dict[str, Any] = {
            "model": str(cfg.get("model") or "default"),
            "messages": [{"role": "user", "content": ctx.prompt}],
        }
        req = urllib.request.Request(
            url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST"
        )
        try:
            with urllib.request.urlopen(req, timeout=max(1.0, float(ctx.timeout_s))) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                dur = int((time.monotonic() - started) * 1000)
                text_out = raw
                try:
                    parsed = json.loads(raw)
                    choices = parsed.get("choices")
                    if isinstance(choices, list) and choices:
                        msg = choices[0].get("message") or {}
                        text_out = str(msg.get("content") or raw)
                except ValueError:
                    text_out = raw
                return AdapterExecutionResult(
                    ok=True,
                    adapter_type=self.adapter_type,
                    run_id=ctx.run_id,
                    exit_code=0,
                    output=text_out.strip(),
                    billing_type=self.billing_type,
                    session_id=ctx.session_id,
                    duration_ms=dur,
                )
        except urllib.error.HTTPError as exc:
            dur = int((time.monotonic() - started) * 1000)
            body = exc.read().decode("utf-8", errors="replace")[:400]
            fam: AdapterErrorFamily = "provider_quota" if exc.code == 429 else "transient_upstream"
            return AdapterExecutionResult(
                ok=False,
                adapter_type=self.adapter_type,
                run_id=ctx.run_id,
                exit_code=exc.code,
                error_message=f"HTTP {exc.code}: {body}",
                error_family=fam,
                billing_type=self.billing_type,
                duration_ms=dur,
            )
        except (OSError, urllib.error.URLError, TimeoutError, ValueError) as exc:
            dur = int((time.monotonic() - started) * 1000)
            return AdapterExecutionResult(
                ok=False,
                adapter_type=self.adapter_type,
                run_id=ctx.run_id,
                exit_code=None,
                error_message=str(exc),
                error_family="transient_upstream",
                billing_type=self.billing_type,
                duration_ms=dur,
            )


class AdapterRegistry:
    """Central Paperclip-style registry for managing heterogeneous 3rd-party agents."""

    def __init__(self) -> None:
        self._adapters: dict[str, AgentAdapter] = {}
        self._budgets_usd: dict[str, float] = {}
        self._spent_usd: dict[str, float] = {}

    def register(self, adapter: AgentAdapter) -> None:
        self._adapters[adapter.adapter_type] = adapter

    def get(self, adapter_type: str) -> AgentAdapter | None:
        return self._adapters.get(adapter_type)

    def set_budget(self, agent_id: str, budget_usd: float) -> None:
        self._budgets_usd[agent_id] = max(0.0, float(budget_usd))

    def record_spend(self, agent_id: str, cost_usd: float) -> float:
        self._spent_usd[agent_id] = self._spent_usd.get(agent_id, 0.0) + max(0.0, float(cost_usd))
        return self._spent_usd[agent_id]

    def budget_exhausted(self, agent_id: str) -> bool:
        cap = self._budgets_usd.get(agent_id)
        return cap is not None and self._spent_usd.get(agent_id, 0.0) >= cap

    def list_adapters(self, *, probe: bool = True) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for key in sorted(self._adapters):
            ad = self._adapters[key]
            row = ad.describe()
            if probe:
                row["probe"] = ad.probe().to_dict()
            rows.append(row)
        return rows

    def execute(
        self,
        adapter_type: str,
        ctx: AdapterExecutionContext,
        *,
        config: dict[str, Any] | None = None,
        agent_id: str | None = None,
    ) -> AdapterExecutionResult:
        aid = agent_id or adapter_type
        if self.budget_exhausted(aid):
            return AdapterExecutionResult(
                ok=False,
                adapter_type=adapter_type,
                run_id=ctx.run_id,
                exit_code=None,
                error_message=f"Budget cap exhausted for agent '{aid}' (${self._spent_usd.get(aid, 0.0):.2f} / ${self._budgets_usd[aid]:.2f}).",
                error_family="budget_exceeded",
            )
        ad = self._adapters.get(adapter_type)
        if ad is None:
            return AdapterExecutionResult(
                ok=False,
                adapter_type=adapter_type,
                run_id=ctx.run_id,
                exit_code=None,
                error_message=f"Unknown adapter type: '{adapter_type}'",
                error_family="configuration",
            )
        res = ad.execute(ctx, config=config)
        if res.cost_usd > 0:
            self.record_spend(aid, res.cost_usd)
        return res


def build_default_adapter_registry() -> AdapterRegistry:
    """Create the default Jaeger framework-agnostic 3rd-party agent registry."""
    reg = AdapterRegistry()
    reg.register(
        CliAgentAdapter(
            adapter_type="hermes_cli",
            label="Hermes Agent CLI",
            binary_candidates=[
                "~/.local/bin/hermes",
                "/Applications/Hermes Agent.app/Contents/Resources/agent-payload/bin/hermes",
                "hermes",
            ],
            default_args=["chat", "-q"],
            billing_type="subscription",
            description="Delegates bounded tasks to Hermes Agent in the local execution workspace.",
        )
    )
    reg.register(
        CliAgentAdapter(
            adapter_type="antigravity_cli",
            label="Google Antigravity CLI (agy)",
            binary_candidates=[
                "~/.gemini/bin/agy",
                "/opt/homebrew/bin/agy",
                "agy",
            ],
            default_args=["-p"],
            billing_type="subscription",
            description="Delegates bounded tasks to Google Antigravity (`agy`) using its own plan/quota.",
        )
    )
    reg.register(
        CliAgentAdapter(
            adapter_type="codex_local",
            label="OpenAI Codex CLI",
            binary_candidates=[
                "codex",
                "/opt/homebrew/bin/codex",
                "~/.antigravity-ide/extensions/openai.chatgpt-26.1215.22330-darwin-arm64/bin/macos-aarch64/codex",
            ],
            default_args=["exec"],
            billing_type="subscription",
            description="Delegates bounded coding heartbeats to OpenAI Codex CLI.",
        )
    )
    reg.register(
        CliAgentAdapter(
            adapter_type="process_cli",
            label="Generic CLI Agent (BYOA)",
            binary_candidates=["/bin/sh"],
            default_args=["-c"],
            billing_type="unknown",
            description="Framework-agnostic adapter for any local CLI agent (Claude Code, Gemini CLI, custom scripts).",
        )
    )
    reg.register(HttpAgentAdapter())
    return reg
