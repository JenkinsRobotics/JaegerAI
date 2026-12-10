"""External ACP CLI coding-agent catalog, strict credential allowlisting, and fast capability probes."""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

__all__ = [
    "AcpAgentSpec",
    "BASE_SUBPROCESS_ENV_KEYS",
    "BUILTIN_ACP_AGENTS",
    "PINNED_CODEX_ACP_PACKAGE",
    "build_provider_subprocess_env",
    "discover_acp_agents",
    "hydrate_login_path",
    "probe_acp_flag_support",
]

logger = logging.getLogger(__name__)

# Codex CLI >=0.156 rejects `codex --acp`; use the maintained ACP adapter pinned to a verified release.
PINNED_CODEX_ACP_PACKAGE = "@agentclientprotocol/codex-acp@2.13.0"

# Minimal OS/locale/path keys safe to pass into external ACP child processes.
# Gateway auth tokens, channel bot secrets, SSH/GitHub tokens, and unrelated provider keys are NEVER forwarded.
BASE_SUBPROCESS_ENV_KEYS: tuple[str, ...] = (
    "HOME",
    "USER",
    "LOGNAME",
    "SHELL",
    "TMPDIR",
    "TEMP",
    "TMP",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TERM",
    "NO_COLOR",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
    "XDG_CACHE_HOME",
    "XDG_STATE_HOME",
    "SystemRoot",
    "COMSPEC",
)

_ACP_FLAG_RE = re.compile(r"(?:^|[\s\[])--acp(?:[\s=\],]|$)", re.MULTILINE)
_ACP_PROBE_CACHE: dict[tuple[str, tuple[str, ...]], bool] = {}


@dataclass(frozen=True)
class AcpAgentSpec:
    agent_id: str
    display_name: str
    binary: str
    args: tuple[str, ...] = ("--acp",)
    provider_key: str = ""
    install_hint: str = ""
    env_allowlist: tuple[str, ...] = ()
    pinned_package: str = ""

    def resolved_provider_key(self) -> str:
        return (self.provider_key or f"acp:{self.agent_id}").strip().lower()


BUILTIN_ACP_AGENTS: tuple[AcpAgentSpec, ...] = (
    AcpAgentSpec(
        agent_id="gemini",
        display_name="Gemini CLI",
        binary="gemini",
        args=("--acp",),
        provider_key="google",
        install_hint="npm i -g @google/gemini-cli",
        env_allowlist=(
            "GEMINI_API_KEY",
            "GOOGLE_API_KEY",
            "GOOGLE_CLOUD_PROJECT",
            "GOOGLE_CLOUD_LOCATION",
            "GOOGLE_APPLICATION_CREDENTIALS",
            "GEMINI_MODEL",
        ),
    ),
    AcpAgentSpec(
        agent_id="codex",
        display_name="OpenAI Codex (ACP Adapter)",
        binary="codex-acp",
        args=(),
        provider_key="openai",
        install_hint=f"npm i -g {PINNED_CODEX_ACP_PACKAGE}",
        env_allowlist=(
            "OPENAI_API_KEY",
            "OPENAI_BASE_URL",
            "OPENAI_ORG_ID",
            "CODEX_HOME",
        ),
        pinned_package=PINNED_CODEX_ACP_PACKAGE,
    ),
    AcpAgentSpec(
        agent_id="claude",
        display_name="Claude Code",
        binary="claude",
        args=("--acp",),
        provider_key="anthropic",
        install_hint="npm i -g @anthropic-ai/claude-code",
        env_allowlist=(
            "ANTHROPIC_API_KEY",
            "ANTHROPIC_BASE_URL",
            "CLAUDE_CODE_USE_BEDROCK",
            "CLAUDE_CODE_USE_VERTEX",
        ),
    ),
    AcpAgentSpec(
        agent_id="opencode",
        display_name="OpenCode",
        binary="opencode",
        args=("acp",),
        provider_key="opencode",
        install_hint="brew install opencode",
        env_allowlist=(
            "OPENCODE_API_KEY",
            "OPENAI_API_KEY",
            "ANTHROPIC_API_KEY",
        ),
    ),
    AcpAgentSpec(
        agent_id="cursor",
        display_name="Cursor Agent",
        binary="cursor-agent",
        args=("--acp",),
        provider_key="cursor",
        install_hint="Install Cursor CLI from cursor.com",
        env_allowlist=("CURSOR_API_KEY",),
    ),
    AcpAgentSpec(
        agent_id="hermes",
        display_name="Hermes Agent",
        binary="hermes",
        args=("acp",),
        provider_key="hermes",
        install_hint="pip install hermes-agent",
        env_allowlist=("HERMES_HOME",),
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
                    lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
                    if lines:
                        shell_path = lines[-1]
            except (OSError, subprocess.SubprocessError) as exc:
                logger.debug("Login PATH probe failed: %s", exc)
    extra = os.pathsep.join(_COMMON_BIN_DIRS)
    return _merge_paths(base, shell_path, extra)


def _resolve_safe_home(source: Mapping[str, str]) -> str:
    home = str(source.get("HOME") or "").strip()
    if home:
        return home
    expanded = os.path.expanduser("~")
    if expanded and expanded != "~":
        return expanded
    return tempfile.gettempdir()


def build_provider_subprocess_env(
    allowlist: Sequence[str] = (),
    *,
    search_path: str | None = None,
    source_env: Mapping[str, str] | None = None,
    extra_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Build a strictly allowlisted subprocess environment containing ONLY OS basics + provider credentials."""
    src = source_env if source_env is not None else os.environ
    env: dict[str, str] = {}
    for key in BASE_SUBPROCESS_ENV_KEYS:
        val = src.get(key)
        if val is not None:
            env[key] = str(val)
    for key in allowlist:
        k = str(key or "").strip()
        if not k:
            continue
        val = src.get(k)
        if val is not None and str(val).strip():
            env[k] = str(val)
    env["HOME"] = _resolve_safe_home(src)
    env["PATH"] = search_path if search_path is not None else hydrate_login_path(probe_shell=False)
    env.setdefault("NO_COLOR", "1")
    if extra_env:
        for k, v in extra_env.items():
            env[str(k)] = str(v)
    return env


def probe_acp_flag_support(
    executable: str,
    args: Sequence[str],
    *,
    env: Mapping[str, str] | None = None,
    timeout_s: float = 5.0,
) -> bool | None:
    """Fast tri-state `--acp` probe via `--help` so unsupported CLIs fail immediately instead of hanging.

    Returns True if `--acp` is not requested or is advertised in `--help`; False if `--help` succeeded
    without advertising `--acp`; None if the probe was inconclusive (binary missing or `--help` failed).
    """
    arg_tuple = tuple(str(a) for a in args)
    if "--acp" not in arg_tuple:
        return True
    cache_key = (str(executable), arg_tuple)
    cached = _ACP_PROBE_CACHE.get(cache_key)
    if cached is not None:
        return cached
    probe_env = dict(env) if env is not None else build_provider_subprocess_env(())
    try:
        proc = subprocess.run(
            [str(executable), "--help"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=max(0.5, float(timeout_s)),
            env=probe_env,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return None
    if proc.returncode != 0:
        return None
    combined = f"{proc.stdout or ''}\n{proc.stderr or ''}"
    verdict = bool(_ACP_FLAG_RE.search(combined))
    _ACP_PROBE_CACHE[cache_key] = verdict
    return verdict


def discover_acp_agents(
    *,
    specs: Sequence[AcpAgentSpec] = BUILTIN_ACP_AGENTS,
    path_override: str | None = None,
    probe_shell: bool = True,
    probe_version: bool = False,
    probe_acp: bool = False,
) -> list[dict[str, Any]]:
    """Probe locally installed ACP CLI coding agents without spawning long-lived processes."""
    search_path = path_override if path_override is not None else hydrate_login_path(probe_shell=probe_shell)
    out: list[dict[str, Any]] = []
    for spec in specs:
        exe = shutil.which(spec.binary, path=search_path)
        version = ""
        acp_supported: bool | None = None
        probe_env = build_provider_subprocess_env(spec.env_allowlist, search_path=search_path) if exe else None
        if exe and probe_version:
            try:
                proc = subprocess.run(
                    [exe, "--version"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    stdin=subprocess.DEVNULL,
                    timeout=2.0,
                    check=False,
                    env=probe_env,
                )
                first = (proc.stdout or proc.stderr or "").strip().splitlines()
                if first:
                    version = first[0][:80]
            except (OSError, subprocess.SubprocessError) as exc:
                logger.debug("ACP version probe failed for %s: %s", spec.agent_id, exc)
        if exe and probe_acp:
            acp_supported = probe_acp_flag_support(exe, spec.args, env=probe_env)
        row = asdict(spec)
        row["args"] = list(spec.args)
        row["env_allowlist"] = list(spec.env_allowlist)
        row["provider_key"] = spec.resolved_provider_key()
        row["available"] = bool(exe) and (acp_supported is not False)
        row["executable"] = exe or ""
        row["version"] = version
        if probe_acp:
            row["acp_supported"] = acp_supported
        out.append(row)
    return out
