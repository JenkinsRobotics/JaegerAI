"""External ACP CLI coding-agent catalog & safe login-shell PATH hydration (PATH only, zero secret capture)."""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Sequence

__all__ = ["AcpAgentSpec", "BUILTIN_ACP_AGENTS", "discover_acp_agents", "hydrate_login_path"]


@dataclass(frozen=True)
class AcpAgentSpec:
    agent_id: str
    display_name: str
    binary: str
    args: tuple[str, ...] = ("--acp",)
    provider_key: str = ""
    install_hint: str = ""

    def resolved_provider_key(self) -> str:
        return (self.provider_key or f"acp:{self.agent_id}").strip().lower()


BUILTIN_ACP_AGENTS: tuple[AcpAgentSpec, ...] = (
    AcpAgentSpec(
        agent_id="claude",
        display_name="Claude Code",
        binary="claude",
        args=("--acp",),
        provider_key="anthropic",
        install_hint="npm i -g @anthropic-ai/claude-code",
    ),
    AcpAgentSpec(
        agent_id="codex",
        display_name="OpenAI Codex CLI",
        binary="codex",
        args=("--acp",),
        provider_key="openai",
        install_hint="npm i -g @openai/codex",
    ),
    AcpAgentSpec(
        agent_id="gemini",
        display_name="Gemini CLI",
        binary="gemini",
        args=("--experimental-acp",),
        provider_key="google",
        install_hint="npm i -g @google/gemini-cli",
    ),
    AcpAgentSpec(
        agent_id="opencode",
        display_name="OpenCode",
        binary="opencode",
        args=("acp",),
        provider_key="opencode",
        install_hint="brew install opencode",
    ),
    AcpAgentSpec(
        agent_id="cursor",
        display_name="Cursor Agent",
        binary="cursor-agent",
        args=("--acp",),
        provider_key="cursor",
        install_hint="Install Cursor CLI from cursor.com",
    ),
    AcpAgentSpec(
        agent_id="hermes",
        display_name="Hermes Agent",
        binary="hermes",
        args=("acp",),
        provider_key="hermes",
        install_hint="pip install hermes-agent",
    ),
)

_COMMON_BIN_DIRS = (
    "/opt/homebrew/bin",
    "/usr/local/bin",
    "~/.local/bin",
    "~/.npm-global/bin",
    "~/.cargo/bin",
    "~/.bun/bin",
)


def _merge_paths(*segments: str) -> str:
    seen: set[str] = set()
    ordered: list[str] = []
    for seg in segments:
        for part in str(seg or "").split(os.pathsep):
            clean = part.strip()
            if not clean:
                continue
            expanded = str(Path(clean).expanduser())
            if expanded not in seen:
                seen.add(expanded)
                ordered.append(expanded)
    return os.pathsep.join(ordered)


def hydrate_login_path(*, shell: str | None = None, timeout_s: float = 2.0, probe_shell: bool = True) -> str:
    """Resolve user's login-shell PATH ONLY (never captures env secrets or arbitrary variables)."""
    base = os.environ.get("PATH", "")
    shell_path = ""
    if probe_shell:
        sh = str(shell or os.environ.get("SHELL") or "/bin/zsh").strip()
        if sh and Path(sh).is_file():
            try:
                proc = subprocess.run(
                    [sh, "-lc", 'printf "%s" "$PATH"'],
                    capture_output=True,
                    text=True,
                    timeout=max(0.5, min(float(timeout_s), 5.0)),
                    check=False,
                )
                if proc.returncode == 0 and proc.stdout.strip():
                    # Take last non-empty line in case shell rc printed banners
                    lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
                    if lines:
                        shell_path = lines[-1]
            except Exception:  # noqa: BLE001
                pass
    extra = os.pathsep.join(_COMMON_BIN_DIRS)
    return _merge_paths(base, shell_path, extra)


def discover_acp_agents(
    *,
    specs: Sequence[AcpAgentSpec] = BUILTIN_ACP_AGENTS,
    path_override: str | None = None,
    probe_shell: bool = True,
    probe_version: bool = False,
) -> list[dict[str, Any]]:
    """Probe locally installed ACP CLI coding agents without spawning long-lived processes."""
    search_path = path_override if path_override is not None else hydrate_login_path(probe_shell=probe_shell)
    out: list[dict[str, Any]] = []
    for spec in specs:
        exe = shutil.which(spec.binary, path=search_path)
        version = ""
        if exe and probe_version:
            try:
                proc = subprocess.run(
                    [exe, "--version"],
                    capture_output=True,
                    text=True,
                    timeout=2.0,
                    check=False,
                    env={**os.environ, "PATH": search_path},
                )
                first = (proc.stdout or proc.stderr or "").strip().splitlines()
                if first:
                    version = first[0][:80]
            except Exception:  # noqa: BLE001
                pass
        row = asdict(spec)
        row["args"] = list(spec.args)
        row["provider_key"] = spec.resolved_provider_key()
        row["available"] = bool(exe)
        row["executable"] = exe or ""
        row["version"] = version
        out.append(row)
    return out
