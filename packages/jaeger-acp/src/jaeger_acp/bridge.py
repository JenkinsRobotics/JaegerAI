"""High-level ACP Bridge combining CLI discovery, per-thread git worktrees & shared-rest fallback chains."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .client import AcpClientError, AcpSession
from .registry import BUILTIN_ACP_AGENTS, AcpAgentSpec, discover_acp_agents, hydrate_login_path
from .worktree import AcpWorktreeManager

__all__ = ["AcpAgentBridge"]


class AcpAgentBridge:
    """Discovers local ACP coding CLIs and runs prompts with worktree isolation & cross-agent fallback."""

    def __init__(
        self,
        *,
        workspace: Path | str,
        rests: Any = None,
        specs: Sequence[AcpAgentSpec] = BUILTIN_ACP_AGENTS,
        worktree_dir: Path | str | None = None,
        command_overrides: Mapping[str, Sequence[str]] | None = None,
        network_probe: Callable[[], bool] | None = None,
    ) -> None:
        self._workspace = Path(workspace).expanduser().resolve()
        self._rests = rests
        self._specs = {s.agent_id: s for s in specs}
        self._worktrees = AcpWorktreeManager(worktree_dir)
        self._overrides = {str(k): [str(x) for x in v] for k, v in (command_overrides or {}).items()}
        self._network_probe = network_probe
        self._lock = threading.RLock()
        self._cached_agents: list[dict[str, Any]] | None = None
        self._thread_sessions: dict[str, str] = {}

    @property
    def worktrees(self) -> AcpWorktreeManager:
        return self._worktrees

    def discover(self, force: bool = False, *, probe_version: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            if self._cached_agents is not None and not force:
                return [dict(a) for a in self._cached_agents]
        discovered = discover_acp_agents(
            specs=tuple(self._specs.values()),
            probe_shell=True,
            probe_version=probe_version,
        )
        for row in discovered:
            if row["agent_id"] in self._overrides:
                row["available"] = True
                row["executable"] = self._overrides[row["agent_id"]][0]
        with self._lock:
            self._cached_agents = discovered
            return [dict(a) for a in discovered]

    def list_agents(self) -> list[dict[str, Any]]:
        return self.discover(force=False)

    def _command_for(self, agent_id: str) -> tuple[list[str], str]:
        aid = str(agent_id or "").strip().lower()
        if aid in self._overrides:
            spec = self._specs.get(aid)
            pkey = spec.resolved_provider_key() if spec else f"acp:{aid}"
            return list(self._overrides[aid]), pkey
        agents = {a["agent_id"]: a for a in self.discover(force=False)}
        entry = agents.get(aid)
        if not entry or not entry.get("available") or not entry.get("executable"):
            raise AcpClientError(f"ACP agent '{aid}' is not installed locally.", code="not_starting")
        return [str(entry["executable"]), *[str(a) for a in entry.get("args", [])]], str(entry["provider_key"])

    def _run_single(
        self,
        agent_id: str,
        prompt: str,
        *,
        cwd: Path,
        thread_id: str = "",
        timeout_s: float = 120.0,
    ) -> dict[str, Any]:
        cmd, _pkey = self._command_for(agent_id)
        env = {"PATH": hydrate_login_path(probe_shell=False)}
        session = AcpSession(cmd, cwd=cwd, env=env)
        try:
            session.initialize()
            key = f"{agent_id}::{thread_id}" if thread_id else ""
            prior_sid = self._thread_sessions.get(key) if key else None
            if prior_sid:
                try:
                    session.load_session(prior_sid, cwd=cwd)
                except AcpClientError:
                    session.new_session(cwd=cwd)
            else:
                session.new_session(cwd=cwd)
            if key and session.session_id:
                self._thread_sessions[key] = session.session_id
            res = session.prompt(prompt, timeout_s=timeout_s)
            res["agent_id"] = agent_id
            return res
        finally:
            session.close()

    def run_prompt(
        self,
        *,
        prompt: str,
        agent_ids: Sequence[str] | None = None,
        cwd: Path | str | None = None,
        thread_id: str = "",
        use_worktree: bool = False,
        timeout_s: float = 120.0,
    ) -> dict[str, Any]:
        base_cwd = Path(cwd).expanduser().resolve() if cwd else self._workspace
        run_cwd = base_cwd
        isolated = False
        if use_worktree and thread_id:
            run_cwd, isolated = self._worktrees.acquire(base_cwd, thread_id)

        targets = [str(a).strip().lower() for a in (agent_ids or ()) if str(a).strip()]
        if not targets:
            targets = [a["agent_id"] for a in self.discover(force=False) if a.get("available")]
        if not targets:
            return {"ok": False, "error": "No installed ACP agents available.", "worktree_isolated": isolated}

        if self._rests is not None:
            try:
                from jaeger_models import FallbackChainExecutor, FallbackStep

                steps: list[FallbackStep] = []
                for aid in targets:
                    spec = self._specs.get(aid)
                    pkey = spec.resolved_provider_key() if spec else f"acp:{aid}"
                    steps.append(FallbackStep(provider_key=pkey, model_id=aid, label=aid))
                executor = FallbackChainExecutor(self._rests, network_probe=self._network_probe)
                chain_res = executor.run(
                    steps=steps,
                    prompt=prompt,
                    invoke=lambda st, pr: self._run_single(
                        st.model_id, pr, cwd=run_cwd, thread_id=thread_id, timeout_s=timeout_s
                    ),
                )
                chain_res["cwd"] = str(run_cwd)
                chain_res["worktree_isolated"] = isolated
                return chain_res
            except ImportError:
                pass

        last_err = ""
        for aid in targets:
            try:
                res = self._run_single(aid, prompt, cwd=run_cwd, thread_id=thread_id, timeout_s=timeout_s)
                return {"ok": True, "agent_id": aid, "cwd": str(run_cwd), "worktree_isolated": isolated, "result": res}
            except Exception as exc:  # noqa: BLE001
                last_err = str(exc)
        return {"ok": False, "error": last_err or "ACP run failed", "cwd": str(run_cwd), "worktree_isolated": isolated}
