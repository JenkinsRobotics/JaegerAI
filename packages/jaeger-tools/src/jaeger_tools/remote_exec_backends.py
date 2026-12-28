"""RemoteHostConfig, RemoteHostRegistry, LocalSubprocessBackend, and allowlisted SSHBackend."""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import sys
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

try:
    from jaeger_authority import redact_text
except ImportError:  # pragma: no cover - standalone fallback
    def redact_text(text: str) -> str:
        return text

from .remote_exec_tailscale import (
    _ALIAS_RE,
    _HOST_RE,
    _USER_RE,
    _VALID_STRICT_MODES,
    ExecutionBackend,
    RemoteExecError,
)

logger = logging.getLogger(__name__)


_SHELL_CHAIN_METACHARS_RE = re.compile(r"[;|&`\r\n<>]|\$\(|<\(|>\(")


def _check_allowed_prefixes(clean_cmd: str, cfg: "RemoteHostConfig") -> None:
    if not cfg.allowed_prefixes:
        return
    if _SHELL_CHAIN_METACHARS_RE.search(clean_cmd):
        raise RemoteExecError(
            f"Command contains shell chaining or redirection disallowed with allowed_prefixes on host {cfg.alias!r}"
        )
    for prefix in cfg.allowed_prefixes:
        if not prefix or not clean_cmd.startswith(prefix):
            continue
        if prefix[-1].isspace() or len(clean_cmd) == len(prefix) or clean_cmd[len(prefix)].isspace():
            return
    raise RemoteExecError(
        f"Command is not permitted by allowed_prefixes on host {cfg.alias!r}"
    )


@dataclass(frozen=True, slots=True)
class RemoteHostConfig:
    alias: str
    hostname: str
    user: str = ""
    port: int = 22
    identity_file: str = ""
    strict_host_key: str = "accept-new"
    allowed_prefixes: tuple[str, ...] = ()
    enabled: bool = True
    notes: str = ""

    def validated(self) -> RemoteHostConfig:
        if not _ALIAS_RE.match(self.alias):
            raise RemoteExecError(f"Invalid host alias {self.alias!r}")
        if not _HOST_RE.match(self.hostname):
            raise RemoteExecError(f"Invalid hostname {self.hostname!r}")
        if self.user and not _USER_RE.match(self.user):
            raise RemoteExecError(f"Invalid SSH user {self.user!r}")
        if not (1 <= int(self.port) <= 65535):
            raise RemoteExecError(f"Invalid SSH port {self.port!r}")
        if self.strict_host_key not in _VALID_STRICT_MODES:
            raise RemoteExecError(f"strict_host_key must be one of {sorted(_VALID_STRICT_MODES)}")
        if self.identity_file:
            if any(ord(c) < 0x20 or c in ("\x7f",) for c in self.identity_file):
                raise RemoteExecError("identity_file contains control characters")
        return self

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "alias": self.alias,
            "hostname": self.hostname,
            "user": self.user,
            "port": self.port,
            "identity_file": self.identity_file,
            "strict_host_key": self.strict_host_key,
            "allowed_prefixes": list(self.allowed_prefixes),
            "enabled": self.enabled,
            "notes": self.notes,
        }


class RemoteHostRegistry:
    """Owner-managed JSON allowlist of authorized remote hosts (`<state_dir>/remote_hosts.json`)."""

    def __init__(self, config_path: Path) -> None:
        self._path = Path(config_path).expanduser().resolve()

    @property
    def path(self) -> Path:
        return self._path

    def load(self) -> dict[str, RemoteHostConfig]:
        if not self._path.is_file():
            return {}
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            logger.debug("Handled exception in remote_exec_backends", exc_info=True)
            return {}
        hosts_raw = raw.get("hosts") if isinstance(raw, Mapping) else None
        if not isinstance(hosts_raw, Mapping):
            return {}
        out: dict[str, RemoteHostConfig] = {}
        for alias, entry in hosts_raw.items():
            if not isinstance(entry, Mapping):
                continue
            try:
                cfg = RemoteHostConfig(
                    alias=str(alias),
                    hostname=str(entry.get("hostname") or "").strip(),
                    user=str(entry.get("user") or "").strip(),
                    port=int(entry.get("port") or 22),
                    identity_file=str(entry.get("identity_file") or "").strip(),
                    strict_host_key=str(entry.get("strict_host_key") or "accept-new").strip(),
                    allowed_prefixes=tuple(str(p).strip() for p in (entry.get("allowed_prefixes") or ()) if str(p).strip()),
                    enabled=bool(entry.get("enabled", True)),
                    notes=str(entry.get("notes") or "")[:240],
                ).validated()
                out[cfg.alias] = cfg
            except (RemoteExecError, ValueError, TypeError):
                logger.debug("Handled exception in remote_exec_backends", exc_info=True)
                continue
        return out

    def save(self, hosts: Mapping[str, RemoteHostConfig]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "hosts": {
                alias: {k: v for k, v in asdict(cfg.validated()).items() if k != "alias"}
                for alias, cfg in sorted(hosts.items())
            }
        }
        tmp = self._path.with_name(f".{self._path.name}.tmp.{os.getpid()}")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, self._path)

    def upsert(self, cfg: RemoteHostConfig) -> RemoteHostConfig:
        validated = cfg.validated()
        hosts = self.load()
        hosts[validated.alias] = validated
        self.save(hosts)
        return validated

    def remove(self, alias: str) -> bool:
        hosts = self.load()
        if alias not in hosts:
            return False
        del hosts[alias]
        self.save(hosts)
        return True

    def list_public(self) -> list[dict[str, Any]]:
        return [cfg.to_public_dict() for cfg in self.load().values()]


class LocalSubprocessBackend:
    """Default local execution backend."""

    def __init__(self, workspace: Path) -> None:
        self._workspace = Path(workspace).expanduser().resolve()

    def run(self, command: str, *, timeout_s: float = 30.0) -> dict[str, Any]:
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("PYTHONHOME", "__PYVENV_LAUNCHER__")
        }
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        if sys.platform == "win32":
            ps = shutil.which("pwsh") or shutil.which("powershell")
            local_argv = [ps, "-NoProfile", "-Command", command] if ps else ["cmd", "/c", command]
        else:
            local_argv = ["/bin/sh", "-c", command]
        proc = subprocess.run(
            local_argv,
            cwd=str(self._workspace),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(1.0, min(float(timeout_s), 120.0)),
            env=env,
        )
        return {
            "ok": proc.returncode == 0,
            "host": "local",
            "returncode": proc.returncode,
            "stdout": redact_text(proc.stdout or "")[:16_000],
            "stderr": redact_text(proc.stderr or "")[:8_000],
        }


class SSHBackend:
    """Allowlist-gated non-interactive SSH execution backend (BatchMode=yes)."""

    def __init__(
        self,
        registry: RemoteHostRegistry,
        *,
        ssh_bin: str = "ssh",
        runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    ) -> None:
        self._registry = registry
        self._ssh_bin = ssh_bin
        self._runner = runner

    @staticmethod
    def _is_windows_target(cfg: RemoteHostConfig, command: str, log_file: str = "", shell: str = "auto") -> bool:
        mode = (shell or "auto").strip().lower()
        if mode in ("windows", "powershell", "pwsh", "cmd"):
            return True
        if mode in ("posix", "sh", "bash", "zsh", "linux", "macos"):
            return False
        notes_low = (cfg.notes or "").lower()
        if any(tok in notes_low for tok in ("windows", "os=win", "win32", "win64")):
            return True
        cmd_low = (command or "").lower()
        if any(tok in cmd_low for tok in ("powershell", "pwsh", "cmd.exe", "start-process", "get-process")):
            return True
        if re.search(r"(?:^|[\s\"'])[a-zA-Z]:\\", command or ""):
            return True
        if re.search(r"^[a-zA-Z]:\\|^%TEMP%", (log_file or "").strip(), re.IGNORECASE):
            return True
        return False

    @staticmethod
    def _sanitize_log_file(log_file: str) -> str:
        clean = (log_file or "").strip()
        if not clean:
            return ""
        if len(clean) > 260 or any(ord(c) < 0x20 or c in ("\x7f", "'", '"', "`", ";", "|", "&", "$", "<", ">") for c in clean):
            raise RemoteExecError("log_file contains unsupported characters or exceeds 260 chars")
        return clean

    @staticmethod
    def _is_powershell_command(command: str, shell: str = "auto") -> bool:
        mode = (shell or "auto").strip().lower()
        if mode in ("powershell", "pwsh"):
            return True
        if mode in ("cmd", "bat", "batch"):
            return False
        # Windows PowerShell 5.1 does not support `&&` / `||`; prefer cmd.exe `.bat`
        # whenever command chaining or standard CLI tools are used unless PS syntax is explicit.
        if "&&" in (command or "") or "||" in (command or ""):
            return False
        if re.search(
            r"\b(?:Get|Set|Invoke|Start|Stop|Test|New|Remove|Select|Where|ForEach|Write|Out)-[A-Za-z]+\b|\$env:",
            command or "",
            re.IGNORECASE,
        ):
            return True
        return False

    @classmethod
    def build_background_command(
        cls,
        host: RemoteHostConfig,
        command: str,
        *,
        log_file: str = "",
        shell: str = "auto",
    ) -> tuple[str, str, str]:
        """Wrap ``command`` for detached execution on POSIX or Windows without blocking SSH.

        Prefix allowlists are validated against the *original* command before wrapping.
        On Windows, defaults to a `.bat` + `cmd.exe` launcher (so `&&`, `||`, `cd /d`,
        `pip`, `git`, and merged stdout+stderr logs work cleanly even on PowerShell 5.1),
        switching to `.ps1` when PowerShell cmdlets or ``shell='powershell'`` are used.
        Returns ``(wrapped_command, resolved_log_file, target_os)``.
        """
        cfg = host.validated()
        if not cfg.enabled:
            raise RemoteExecError(f"Remote host {cfg.alias!r} is disabled")
        clean_cmd = (command or "").strip()
        if not clean_cmd or len(clean_cmd) > 8000:
            raise RemoteExecError("command must be 1-8000 characters")
        _check_allowed_prefixes(clean_cmd, cfg)
        clean_log = cls._sanitize_log_file(log_file)
        job_id = uuid.uuid4().hex[:10]
        if cls._is_windows_target(cfg, clean_cmd, clean_log, shell=shell):
            log_expr = (
                f"'{clean_log}'"
                if clean_log
                else f"(Join-Path $env:TEMP 'jaeger_bg_{job_id}.log')"
            )
            use_ps = cls._is_powershell_command(clean_cmd, shell=shell)
            if use_ps:
                cmd_b64 = base64.b64encode(clean_cmd.encode("utf-8")).decode("ascii")
                ps_script = (
                    "$ErrorActionPreference='Stop';"
                    f"$log={log_expr};"
                    "$runner=$log+'.ps1';"
                    "$launch=$log+'.launch.bat';"
                    f"[System.IO.File]::WriteAllText($runner,[System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('{cmd_b64}')),[System.Text.UTF8Encoding]::new($false));"
                    "$lbody=\"@echo off`r`npowershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File `\"$runner`\" > `\"$log`\" 2>&1`r`necho JAEGER_BG_EXIT=%ERRORLEVEL% >> `\"$log`\"`r`n\";"
                    "[System.IO.File]::WriteAllText($launch,$lbody,[System.Text.UTF8Encoding]::new($false));"
                    "$cmdLine='cmd.exe /c \"'+$launch+'\"';"
                    "$r=Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{CommandLine=$cmdLine} -ErrorAction SilentlyContinue;"
                    "if($r -and $r.ReturnValue -eq 0 -and $r.ProcessId){"
                    "Write-Output ('JAEGER_BG_PID='+$r.ProcessId);Write-Output 'JAEGER_BG_DETACH=wmi'"
                    "}else{"
                    "$p=Start-Process -FilePath 'cmd.exe' -ArgumentList ('/c \"'+$launch+'\"') -WindowStyle Hidden -PassThru;"
                    "Write-Output ('JAEGER_BG_PID='+$p.Id);Write-Output 'JAEGER_BG_DETACH=start_process'"
                    "};"
                    "Write-Output ('JAEGER_BG_LOG='+$log);"
                    "Write-Output 'JAEGER_BG_RUNNER=powershell'"
                )
            else:
                bat_body = f"@echo off\r\n{clean_cmd}\r\n"
                bat_b64 = base64.b64encode(bat_body.encode("utf-8")).decode("ascii")
                ps_script = (
                    "$ErrorActionPreference='Stop';"
                    f"$log={log_expr};"
                    "$runner=$log+'.bat';"
                    "$launch=$log+'.launch.bat';"
                    f"[System.IO.File]::WriteAllText($runner,[System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('{bat_b64}')),[System.Text.UTF8Encoding]::new($false));"
                    "$lbody=\"@echo off`r`ncall `\"$runner`\" > `\"$log`\" 2>&1`r`necho JAEGER_BG_EXIT=%ERRORLEVEL% >> `\"$log`\"`r`n\";"
                    "[System.IO.File]::WriteAllText($launch,$lbody,[System.Text.UTF8Encoding]::new($false));"
                    "$cmdLine='cmd.exe /c \"'+$launch+'\"';"
                    "$r=Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{CommandLine=$cmdLine} -ErrorAction SilentlyContinue;"
                    "if($r -and $r.ReturnValue -eq 0 -and $r.ProcessId){"
                    "Write-Output ('JAEGER_BG_PID='+$r.ProcessId);Write-Output 'JAEGER_BG_DETACH=wmi'"
                    "}else{"
                    "$p=Start-Process -FilePath 'cmd.exe' -ArgumentList ('/c \"'+$launch+'\"') -WindowStyle Hidden -PassThru;"
                    "Write-Output ('JAEGER_BG_PID='+$p.Id);Write-Output 'JAEGER_BG_DETACH=start_process'"
                    "};"
                    "Write-Output ('JAEGER_BG_LOG='+$log);"
                    "Write-Output 'JAEGER_BG_RUNNER=cmd'"
                )
            encoded = base64.b64encode(ps_script.encode("utf-16le")).decode("ascii")
            wrapped = f"powershell -NoProfile -NonInteractive -EncodedCommand {encoded}"
            return wrapped, (clean_log or f"%TEMP%\\jaeger_bg_{job_id}.log"), "windows"
        resolved_log = clean_log or f"/tmp/jaeger_bg_{job_id}.log"
        wrapped = (
            f"nohup /bin/sh -c {shlex.quote(clean_cmd + '; rc=$?; echo JAEGER_BG_EXIT=$rc')} "
            f"> {shlex.quote(resolved_log)} 2>&1 < /dev/null & "
            f"pid=$!; echo \"JAEGER_BG_PID=$pid\"; echo \"JAEGER_BG_LOG={resolved_log}\""
        )
        return wrapped, resolved_log, "posix"

    def build_argv(self, host: RemoteHostConfig, command: str, *, _skip_prefix_check: bool = False) -> list[str]:
        cfg = host.validated()
        if not cfg.enabled:
            raise RemoteExecError(f"Remote host {cfg.alias!r} is disabled")
        clean_cmd = (command or "").strip()
        max_len = 16_000 if _skip_prefix_check else 8000
        if not clean_cmd or len(clean_cmd) > max_len:
            raise RemoteExecError(f"command must be 1-{max_len} characters")
        if not _skip_prefix_check:
            _check_allowed_prefixes(clean_cmd, cfg)
        argv = [
            self._ssh_bin,
            "-n",
            "-T",
            "-a",
            "-x",
            "-o", "ClearAllForwardings=yes",
            "-o", "BatchMode=yes",
            "-o", "ConnectTimeout=10",
            "-o", f"StrictHostKeyChecking={cfg.strict_host_key}",
            "-p", str(cfg.port),
        ]
        if cfg.identity_file:
            key_path = str(Path(cfg.identity_file).expanduser())
            argv.extend(["-i", key_path])
        target = f"{cfg.user}@{cfg.hostname}" if cfg.user else cfg.hostname
        argv.extend(["--", target, clean_cmd])
        return argv

    def _resolve_host(self, hosts: Mapping[str, RemoteHostConfig], host_alias: str) -> RemoteHostConfig | None:
        raw = (host_alias or "").strip()
        if not raw:
            return None
        if raw in hosts:
            return hosts[raw]
        low = raw.lower()
        # Fail-closed resolution strictly across owner-allowlisted hosts:
        # match case-insensitive alias, hostname, or recorded remote=<hostname> note.
        matches: list[RemoteHostConfig] = []
        for cfg in hosts.values():
            if not cfg.enabled:
                continue
            remote_tag = ""
            m = re.search(r"\bremote=([A-Za-z0-9._-]+)", cfg.notes or "", re.IGNORECASE)
            if m:
                remote_tag = m.group(1).lower()
            if low in {cfg.alias.lower(), cfg.hostname.lower(), remote_tag} - {""}:
                matches.append(cfg)
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            # Prefer explicit LAN alias when multiple entries refer to the same remote machine.
            lan = [c for c in matches if "lan" in c.alias.lower()]
            if len(lan) == 1:
                return lan[0]
        return None

    @staticmethod
    def _coerce_output(raw: str | bytes | None) -> str:
        if raw is None:
            return ""
        if isinstance(raw, bytes):
            return raw.decode("utf-8", errors="replace")
        return str(raw)

    def run(
        self,
        command: str,
        *,
        host_alias: str,
        timeout_s: float = 30.0,
        background: bool = False,
        log_file: str = "",
        shell: str = "auto",
    ) -> dict[str, Any]:
        hosts = self._registry.load()
        cfg = self._resolve_host(hosts, host_alias)
        if cfg is None:
            avail = sorted(k for k, v in hosts.items() if v.enabled)
            hint = f" Available aliases: {', '.join(avail)}." if avail else ""
            raise RemoteExecError(
                f"Remote host {host_alias!r} is not in owner allowlist ({self._registry.path}).{hint}"
            )
        target_os = ""
        resolved_log = ""
        if background:
            wrapped, resolved_log, target_os = self.build_background_command(
                cfg, command, log_file=log_file, shell=shell
            )
            argv = self.build_argv(cfg, wrapped, _skip_prefix_check=True)
            effective_timeout = max(5.0, min(float(timeout_s), 30.0))
        else:
            argv = self.build_argv(cfg, command)
            effective_timeout = max(1.0, min(float(timeout_s), 120.0))

        exec_fn = self._runner or subprocess.run
        extra_kw: dict[str, Any] = {"encoding": "utf-8", "errors": "replace"} if self._runner is None else {}
        try:
            proc = exec_fn(
                argv,
                capture_output=True,
                text=True,
                timeout=effective_timeout,
                **extra_kw,
            )
        except subprocess.TimeoutExpired as exc:
            partial_out = redact_text(self._coerce_output(exc.stdout))[:16_000]
            partial_err = redact_text(self._coerce_output(exc.stderr))[:8_000]
            return {
                "ok": False,
                "timed_out": True,
                "host": cfg.alias,
                "hostname": cfg.hostname,
                "returncode": -1,
                "timeout_s": effective_timeout,
                "stdout": partial_out,
                "stderr": partial_err,
                "error": (
                    f"Remote command on {cfg.alias!r} timed out after {effective_timeout:.1f}s. "
                    "Do NOT retry the same blocking command in a loop. For installs, git clones, "
                    "downloads, or builds, re-run with background=true and poll its log_file / pid "
                    "with short status checks."
                ),
            }

        stdout = redact_text(proc.stdout or "")[:16_000]
        stderr = redact_text(proc.stderr or "")[:8_000]
        res: dict[str, Any] = {
            "ok": proc.returncode == 0,
            "host": cfg.alias,
            "hostname": cfg.hostname,
            "returncode": proc.returncode,
            "stdout": stdout,
            "stderr": stderr,
        }
        if background:
            pid_match = re.search(r"JAEGER_BG_PID=(\d+)", stdout)
            log_match = re.search(r"JAEGER_BG_LOG=([^\r\n]+)", stdout)
            err_match = re.search(r"JAEGER_BG_ERR=([^\r\n]+)", stdout)
            final_log = log_match.group(1).strip() if log_match else resolved_log
            res["background"] = True
            res["target_os"] = target_os
            res["pid"] = int(pid_match.group(1)) if pid_match else None
            res["log_file"] = final_log
            if err_match:
                res["stderr_log_file"] = err_match.group(1).strip()
            if target_os == "windows":
                res["poll_hint"] = (
                    f"Poll progress with short remote_exec calls: "
                    f"Get-Content '{final_log}' -Tail 40 (and check Get-Process -Id {res['pid']} -ErrorAction SilentlyContinue)."
                )
            else:
                res["poll_hint"] = (
                    f"Poll progress with short remote_exec calls: "
                    f"tail -n 40 {shlex.quote(final_log)} (and check ps -p {res['pid'] or 0})."
                )
        return res
