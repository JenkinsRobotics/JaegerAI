"""Supervised ACP Bridge combining CLI discovery, fail-closed git worktrees, and no-replay failure handling."""

from __future__ import annotations

import logging
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .client import AcpClientError, AcpSession
from .registry import (
    BUILTIN_ACP_AGENTS,
    AcpAgentSpec,
    build_provider_subprocess_env,
    discover_acp_agents,
    hydrate_login_path,
)
from .worktree import AcpWorktreeError, AcpWorktreeManager

__all__ = ["AcpAgentBridge"]

logger = logging.getLogger(__name__)


class AcpAgentBridge:
    """Discovers local ACP coding CLIs and runs supervised turns with fail-closed isolation & retries."""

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
        self._active_sessions: dict[str, AcpSession] = {}

    @property
    def worktrees(self) -> AcpWorktreeManager:
        return self._worktrees

    def discover(
        self,
        force: bool = False,
        *,
        probe_version: bool = False,
        probe_acp: bool = False,
    ) -> list[dict[str, Any]]:
        with self._lock:
            if self._cached_agents is not None and not force and not probe_version and not probe_acp:
                return [dict(a) for a in self._cached_agents]
        discovered = discover_acp_agents(
            specs=tuple(self._specs.values()),
            probe_shell=True,
            probe_version=probe_version,
            probe_acp=probe_acp,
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

    def cancel_thread(self, thread_id: str) -> bool:
        """Send immediate ACP `session/cancel` to any active child session bound to `thread_id`."""
        with self._lock:
            sess = self._active_sessions.get(str(thread_id or ""))
        if sess is None:
            return False
        sess.cancel()
        return True

    def _command_and_spec_for(self, agent_id: str) -> tuple[list[str], str, AcpAgentSpec | None, bool]:
        aid = str(agent_id or "").strip().lower()
        spec = self._specs.get(aid)
        if aid in self._overrides:
            pkey = spec.resolved_provider_key() if spec else f"acp:{aid}"
            return list(self._overrides[aid]), pkey, spec, True
        agents = {a["agent_id"]: a for a in self.discover(force=False)}
        entry = agents.get(aid)
        if not entry or not entry.get("available") or not entry.get("executable"):
            hint = f" Install hint: {spec.install_hint}" if (spec and spec.install_hint) else ""
            raise AcpClientError(
                f"ACP agent '{aid}' is not installed locally.{hint}",
                code="not_starting",
                dispatched=False,
                replay_safe=True,
            )
        return (
            [str(entry["executable"]), *[str(a) for a in entry.get("args", [])]],
            str(entry["provider_key"]),
            spec,
            False,
        )

    def _run_single(
        self,
        agent_id: str,
        prompt: str,
        *,
        cwd: Path,
        thread_id: str = "",
        timeout_s: float = 120.0,
        on_delta: Callable[[str, str], None] | None = None,
        on_tool_update: Callable[[dict[str, Any]], None] | None = None,
        on_permission_request: Callable[..., Any] | None = None,
        cancel_event: threading.Event | None = None,
        model: str | None = None,
        extra_env: Mapping[str, str] | None = None,
        resume_session_id: str = "",
        on_dispatch: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        cmd, _pkey, spec, is_override = self._command_and_spec_for(agent_id)
        allowlist = spec.env_allowlist if spec is not None else ()
        env = build_provider_subprocess_env(
            allowlist,
            search_path=hydrate_login_path(probe_shell=False),
            extra_env=extra_env,
        )
        session = AcpSession(
            cmd,
            cwd=cwd,
            env=env,
            on_permission_request=on_permission_request,
            probe_acp_flag=not is_override,
        )
        active_key = str(thread_id or "")
        if active_key:
            with self._lock:
                self._active_sessions[active_key] = session
        try:
            session.initialize(cancel_event=cancel_event)
            key = f"{agent_id}::{thread_id}" if thread_id else ""
            prior_sid = resume_session_id or (self._thread_sessions.get(key) if key else None)
            if prior_sid:
                try:
                    session.load_session(prior_sid, cwd=cwd, cancel_event=cancel_event)
                except AcpClientError as exc:
                    if exc.code == "cancelled":
                        raise
                    if resume_session_id:
                        raise AcpClientError("Agent could not load the saved ACP session.", code="continuation_unavailable") from exc
                    session.new_session(cwd=cwd, cancel_event=cancel_event)
            else:
                session.new_session(cwd=cwd, cancel_event=cancel_event)
            if key and session.session_id:
                self._thread_sessions[key] = session.session_id
            if model:
                session.select_model(model)
            if on_dispatch is not None:
                on_dispatch(session.session_id)
            res = session.prompt(
                prompt,
                timeout_s=timeout_s,
                on_delta=on_delta,
                on_tool_update=on_tool_update,
                cancel_event=cancel_event,
            )
            res["agent_id"] = agent_id
            return res
        finally:
            if active_key:
                with self._lock:
                    if self._active_sessions.get(active_key) is session:
                        self._active_sessions.pop(active_key, None)
            session.close()

    def _record_rest_and_check_offline(self, provider_key: str, error_text: str) -> tuple[str, bool]:
        """Classify a pre-execution refusal, mark provider resting if shared rests are wired, and check network."""
        reason_val = "provider_error"
        offline = False
        if self._rests is None:
            return reason_val, offline
        try:
            from jaeger_models import FallbackReason, classify_provider_error

            reason = classify_provider_error(error_text)
            reason_val = reason.value
            if reason in (FallbackReason.OVERLOADED, FallbackReason.NOT_STARTING, FallbackReason.SIGNED_OUT):
                if self._network_probe is not None and not self._network_probe():
                    return FallbackReason.OFFLINE.value, True
            self._rests.mark_resting(provider_key, reason, now=time.time())
        except ImportError:
            pass
        return reason_val, offline

    def run_prompt(
        self,
        *,
        prompt: str,
        agent_ids: Sequence[str] | None = None,
        cwd: Path | str | None = None,
        thread_id: str = "",
        use_worktree: bool = False,
        timeout_s: float = 120.0,
        on_delta: Callable[[str, str], None] | None = None,
        on_tool_update: Callable[[dict[str, Any]], None] | None = None,
        on_permission_request: Callable[..., Any] | None = None,
        cancel_event: threading.Event | None = None,
        model: str | None = None,
        extra_env: Mapping[str, str] | None = None,
        continuation: Mapping[str, Any] | None = None,
        on_dispatch: Callable[[str, Path, bool], None] | None = None,
    ) -> dict[str, Any]:
        base_cwd = Path(cwd).expanduser().resolve() if cwd else self._workspace
        run_cwd = base_cwd
        isolated = False
        effective_thread_id = str(thread_id or "").strip()
        saved_session = str(continuation.get("provider_session_id") or "") if continuation is not None else ""
        saved_path = Path(str(continuation.get("path") or "")).resolve() if continuation is not None else None
        if continuation is not None and (
            not saved_session or not continuation.get("path") or saved_path is None or not saved_path.is_dir()
            or str(base_cwd) != continuation.get("workspace") or use_worktree != continuation.get("isolated")
            or tuple(agent_ids or ()) != (continuation.get("agent_id"),)
        ):
            return {"ok": False, "code": "continuation_unavailable", "error": "The saved ACP workspace or agent is unavailable."}

        if use_worktree:
            wt_thread = effective_thread_id or f"acp_{uuid.uuid4().hex[:10]}"
            try:
                if saved_path is not None:
                    run_cwd = self._worktrees.resume(base_cwd, wt_thread, saved_path)
                    isolated = True
                else:
                    run_cwd, isolated = self._worktrees.acquire(base_cwd, wt_thread, require_isolation=True)
            except AcpWorktreeError as exc:
                # Fail closed: NEVER silently run an isolated coding turn in the original checkout.
                return {
                    "ok": False,
                    "code": exc.code,
                    "error": str(exc),
                    "cwd": str(base_cwd),
                    "worktree_isolated": False,
                    "worktree": {"isolated": False, "preserved": False, "error": str(exc)},
                }

        if saved_path is not None and run_cwd.resolve() != saved_path:
            return {"ok": False, "code": "continuation_unavailable", "error": "The ACP working directory changed."}

        targets = [str(a).strip().lower() for a in (agent_ids or ()) if str(a).strip()]
        if not targets:
            targets = [a["agent_id"] for a in self.discover(force=False) if a.get("available")]
        if not targets:
            return {
                "ok": False,
                "code": "no_agents_available",
                "error": "No installed ACP agents available.",
                "cwd": str(run_cwd),
                "worktree_isolated": isolated,
            }

        def _worktree_snapshot() -> dict[str, Any]:
            if not isolated:
                return {"isolated": False, "preserved": False, "path": str(run_cwd)}
            info = self._worktrees.inspect(run_cwd)
            return {**info, "isolated": True, "preserved": True}

        attempts: list[dict[str, Any]] = []
        first_aid = targets[0]
        last_err = ""

        for idx, aid in enumerate(targets):
            spec = self._specs.get(aid)
            pkey = spec.resolved_provider_key() if spec else f"acp:{aid}"
            if self._rests is not None:
                resting = self._rests.is_resting(pkey, now=time.time())
                if resting is not None:
                    attempts.append({"agent_id": aid, "provider_key": pkey, "skipped": True, "reason": resting["reason"]})
                    continue

            try:
                res = self._run_single(
                    aid,
                    prompt,
                    cwd=run_cwd,
                    thread_id=effective_thread_id,
                    timeout_s=timeout_s,
                    on_delta=on_delta,
                    on_tool_update=on_tool_update,
                    on_permission_request=on_permission_request,
                    cancel_event=cancel_event,
                    model=model,
                    extra_env=extra_env,
                    resume_session_id=saved_session,
                    on_dispatch=(lambda sid: on_dispatch(sid, run_cwd, isolated)) if on_dispatch is not None else None,
                )
            except AcpClientError as exc:
                last_err = str(exc)
                if exc.code == "cancelled":
                    return {
                        "ok": False,
                        "verdict": "cancelled",
                        "code": "cancelled",
                        "error": last_err,
                        "agent_id": aid,
                        "cwd": str(run_cwd),
                        "worktree_isolated": isolated,
                        "worktree": _worktree_snapshot(),
                        "result": {"ok": False, "verdict": "cancelled", "stop_reason": "cancelled", "content": ""},
                        "attempts": attempts,
                    }
                # FAIL CLOSED: never replay a dispatched coding turn whose outcome is unknown or may have side effects!
                if not exc.replay_safe:
                    attempts.append(
                        {
                            "agent_id": aid,
                            "provider_key": pkey,
                            "error": last_err,
                            "code": exc.code,
                            "replay_blocked": True,
                        }
                    )
                    return {
                        "ok": False,
                        "code": exc.code,
                        "reason": "unknown_outcome_no_replay",
                        "replay_blocked": True,
                        "error": last_err,
                        "agent_id": aid,
                        "cwd": str(run_cwd),
                        "worktree_isolated": isolated,
                        "worktree": _worktree_snapshot(),
                        "attempts": attempts,
                    }

                reason_val, offline = self._record_rest_and_check_offline(pkey, last_err)
                attempts.append({"agent_id": aid, "provider_key": pkey, "error": last_err, "reason": reason_val})
                if offline:
                    return {
                        "ok": False,
                        "offline": True,
                        "reason": reason_val,
                        "error": last_err,
                        "agent_id": aid,
                        "cwd": str(run_cwd),
                        "worktree_isolated": isolated,
                        "worktree": _worktree_snapshot(),
                        "attempts": attempts,
                    }
                continue

            wt_info = _worktree_snapshot()
            if res.get("verdict") == "cancelled":
                return {
                    "ok": False,
                    "verdict": "cancelled",
                    "agent_id": aid,
                    "cwd": str(run_cwd),
                    "worktree_isolated": isolated,
                    "worktree": wt_info,
                    "result": res,
                    "attempts": attempts,
                }

            if self._rests is not None:
                self._rests.clear_rest(pkey)
            switched = idx > 0
            return {
                "ok": True,
                "agent_id": aid,
                "step": {"provider_key": pkey, "model_id": aid, "label": aid},
                "switched": switched,
                "notice": f"Switched from {first_aid} to {aid} for this turn." if switched else "",
                "cwd": str(run_cwd),
                "worktree_isolated": isolated,
                "worktree": wt_info,
                "result": res,
                "attempts": attempts,
            }

        return {
            "ok": False,
            "reason": "all_fallbacks_exhausted",
            "error": last_err or "ACP run failed",
            "cwd": str(run_cwd),
            "worktree_isolated": isolated,
            "worktree": _worktree_snapshot(),
            "attempts": attempts,
        }
