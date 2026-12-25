"""Shared stdlib base for Jenkins Robotics Marketplace repo adapters.

Provides deterministic local repository discovery (via ``JAEGER_REPOS_ROOT`` or
``~/GitHub``), bounded git/build-marker probing, read-only install planning,
and strictly fail-closed owner-approved installation dispatch.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
import logging
import os
from pathlib import Path
import subprocess
from typing import Any

logger = logging.getLogger(__name__)

_PROJECT_MARKERS: tuple[str, ...] = (
    "pyproject.toml",
    "setup.py",
    "package.json",
    "Cargo.toml",
    "platformio.ini",
    "CMakeLists.txt",
    "Makefile",
    "Dockerfile",
    "library.properties",
    "index.html",
    "README.md",
    "firmware",
    "scripts",
    "src",
    "apps",
    "packages",
)

SUPPORTED_ACTIONS: tuple[str, ...] = (
    "status",
    "probe",
    "list_capabilities",
    "plan_install",
    "install",
)


@dataclass(frozen=True)
class RepoSpec:
    """Declarative metadata for a sibling Jenkins Robotics repository."""

    name: str
    suite: str
    description: str
    remote_url: str
    capabilities: tuple[str, ...]
    entrypoint_hints: tuple[str, ...] = ()
    default_subdir: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "suite": self.suite,
            "description": self.description,
            "remote_url": self.remote_url,
            "capabilities": list(self.capabilities),
            "entrypoint_hints": list(self.entrypoint_hints),
            "default_subdir": self.default_subdir,
        }


def resolve_repos_root(explicit_root: Path | str | None = None) -> Path:
    """Resolve the local sibling repositories root directory."""
    if explicit_root is not None and str(explicit_root).strip():
        return Path(explicit_root).expanduser()
    env_root = os.environ.get("JAEGER_REPOS_ROOT", "").strip()
    if env_root:
        return Path(env_root).expanduser()
    return Path.home() / "GitHub"


def _run_git(repo_dir: Path, args: Sequence[str], *, timeout: float) -> tuple[int, str, str]:
    """Run a bounded read-only git command against ``repo_dir``."""
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_dir), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        logger.debug("git %s failed in %s: %s", args, repo_dir, exc, exc_info=True)
        return -1, "", str(exc)


def _detect_markers(repo_dir: Path) -> list[str]:
    """Detect build, runtime, and firmware markers present in ``repo_dir``."""
    found = [marker for marker in _PROJECT_MARKERS if (repo_dir / marker).exists()]
    try:
        if any(repo_dir.glob("*.ino")):
            found.append("*.ino")
    except OSError as exc:
        logger.debug("glob(*.ino) failed in %s: %s", repo_dir, exc, exc_info=True)
    return found


def _default_clone_runner(cmd: Sequence[str], *, timeout: float = 60.0) -> dict[str, Any]:
    """Bounded default subprocess runner for owner-approved git clone."""
    try:
        proc = subprocess.run(list(cmd), capture_output=True, text=True, timeout=timeout, check=False)
        return {"returncode": proc.returncode, "stdout": proc.stdout.strip(), "stderr": proc.stderr.strip()}
    except (OSError, subprocess.SubprocessError) as exc:
        logger.debug("clone runner failed for %s: %s", cmd, exc, exc_info=True)
        return {"returncode": -1, "stdout": "", "stderr": str(exc)}


class RepoAdapterBase:
    """Suite-scoped repository adapter implementing the Jaeger connector slot."""

    def __init__(
        self,
        suite: str,
        specs: Sequence[RepoSpec],
        *,
        repos_root: Path | str | None = None,
        runner: Callable[..., Any] | None = None,
        git_timeout: float = 3.0,
    ) -> None:
        self.suite = suite
        self._specs: dict[str, RepoSpec] = {spec.name: spec for spec in specs}
        self._ordered_names: tuple[str, ...] = tuple(spec.name for spec in specs)
        self._explicit_repos_root = repos_root
        self._runner = runner
        self._git_timeout = float(git_timeout)

    @property
    def specs(self) -> tuple[RepoSpec, ...]:
        return tuple(self._specs[name] for name in self._ordered_names)

    def get_repos_root(self) -> Path:
        return resolve_repos_root(self._explicit_repos_root)

    def all_capabilities(self) -> tuple[str, ...]:
        seen: list[str] = []
        for spec in self.specs:
            for cap in spec.capabilities:
                if cap not in seen:
                    seen.append(cap)
        return tuple(seen)

    def get_spec(self, name: str) -> RepoSpec:
        clean = str(name or "").strip()
        if clean not in self._specs:
            available = ", ".join(self._ordered_names)
            raise KeyError(f"Unknown repo {clean!r} in suite {self.suite!r}. Available: {available}")
        return self._specs[clean]

    def repo_path(self, name: str) -> Path:
        spec = self.get_spec(name)
        root = self.get_repos_root()
        return (root / spec.default_subdir / spec.name) if spec.default_subdir else (root / spec.name)

    def list_specs(self) -> list[dict[str, Any]]:
        return [spec.to_dict() for spec in self.specs]

    def _probe_git(self, repo_dir: Path) -> dict[str, Any] | None:
        if not (repo_dir / ".git").exists():
            return None
        rc_b, branch, _ = _run_git(repo_dir, ("rev-parse", "--abbrev-ref", "HEAD"), timeout=self._git_timeout)
        rc_s, short_sha, _ = _run_git(repo_dir, ("rev-parse", "--short", "HEAD"), timeout=self._git_timeout)
        rc_st, porcelain, _ = _run_git(repo_dir, ("status", "--porcelain"), timeout=self._git_timeout)
        rc_r, remote_url, _ = _run_git(repo_dir, ("remote", "get-url", "origin"), timeout=self._git_timeout)
        return {
            "is_git_repo": True,
            "branch": branch if rc_b == 0 else "",
            "commit": short_sha if rc_s == 0 else "",
            "dirty": bool(porcelain) if rc_st == 0 else False,
            "remote_url": remote_url if rc_r == 0 else "",
        }

    def probe(self, name: str) -> dict[str, Any]:
        """Inspect a single repo's local install state, git metadata, and markers."""
        spec = self.get_spec(name)
        path = self.repo_path(spec.name)
        installed = path.is_dir()
        return {
            "name": spec.name,
            "suite": spec.suite,
            "description": spec.description,
            "status": "installed" if installed else "missing",
            "installed": installed,
            "healthy": installed,
            "path": str(path),
            "remote_url": spec.remote_url,
            "git": self._probe_git(path) if installed else None,
            "markers": _detect_markers(path) if installed else [],
            "entrypoints": [h for h in spec.entrypoint_hints if (path / h).exists()] if installed else [],
            "capabilities": list(spec.capabilities),
        }

    def probe_all(self) -> dict[str, Any]:
        """Probe every repository in this suite and summarize install coverage."""
        repos = [self.probe(name) for name in self._ordered_names]
        installed_count = sum(1 for item in repos if item["installed"])
        return {
            "suite": self.suite,
            "repos_root": str(self.get_repos_root()),
            "total": len(repos),
            "installed_count": installed_count,
            "missing_count": len(repos) - installed_count,
            "repos": repos,
        }

    def plan_install(self, name: str) -> dict[str, Any]:
        """Return a deterministic read-only dry-run clone plan without mutating disk."""
        spec = self.get_spec(name)
        target_dir = self.repo_path(spec.name)
        clone_cmd = ["git", "clone", spec.remote_url, str(target_dir)] if spec.remote_url else []
        plan: dict[str, Any] = {
            "repo": spec.name,
            "suite": spec.suite,
            "remote_url": spec.remote_url,
            "target_dir": str(target_dir),
            "clone_cmd": clone_cmd,
            "already_installed": target_dir.is_dir(),
            "requires_owner_approval": True,
            "dry_run": True,
        }
        if not spec.remote_url:
            plan["note"] = "No remote_url configured; initialize or link this local repository manually."
        return plan

    def install_repo(
        self,
        name: str,
        *,
        owner_approved: bool = False,
        dry_run: bool = True,
        runner: Callable[..., Any] | None = None,
    ) -> dict[str, Any]:
        """Fail-closed repository clone requiring explicit owner approval and dry_run=False."""
        plan = self.plan_install(name)
        if not owner_approved:
            return {
                **plan,
                "ok": False,
                "executed": False,
                "requires_owner_approval": True,
                "error": "Fail-closed: explicit owner_approved=True is required to clone a repository.",
            }
        if dry_run:
            return {
                **plan,
                "ok": True,
                "executed": False,
                "dry_run": True,
                "requires_owner_approval": True,
                "message": "Dry-run plan generated; pass owner_approved=True and dry_run=False to execute.",
            }
        if plan["already_installed"]:
            return {**plan, "ok": True, "executed": False, "dry_run": False, "message": "Repository is already installed locally."}
        if not plan["clone_cmd"]:
            return {**plan, "ok": False, "executed": False, "dry_run": False, "error": "No remote_url configured for this repository."}

        effective_runner = runner or self._runner or _default_clone_runner
        raw = effective_runner(plan["clone_cmd"])
        if isinstance(raw, Mapping):
            rc, stdout, stderr = int(raw.get("returncode", 0)), str(raw.get("stdout", "")), str(raw.get("stderr", ""))
        else:
            rc = int(getattr(raw, "returncode", 0))
            stdout, stderr = str(getattr(raw, "stdout", "")), str(getattr(raw, "stderr", ""))
        return {**plan, "ok": rc == 0, "executed": True, "dry_run": False, "returncode": rc, "stdout": stdout, "stderr": stderr}

    def dispatch_action(
        self,
        repo: str,
        action: str,
        payload: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Typed connector slot dispatcher for status, probe, capabilities, and install."""
        clean_action = str(action or "").strip().lower()
        clean_repo = str(repo or "").strip()
        data = dict(payload) if isinstance(payload, Mapping) else {}

        if clean_action in ("status", "probe"):
            return self.probe_all() if clean_repo in ("", "*", "all") else self.probe(clean_repo)

        if clean_action == "list_capabilities":
            if clean_repo in ("", "*", "all"):
                return {
                    "suite": self.suite,
                    "capabilities": list(self.all_capabilities()),
                    "repos": {spec.name: list(spec.capabilities) for spec in self.specs},
                }
            spec = self.get_spec(clean_repo)
            return {"suite": self.suite, "repo": spec.name, "capabilities": list(spec.capabilities)}

        if clean_action == "plan_install":
            return self.plan_install(clean_repo)

        if clean_action == "install":
            return self.install_repo(
                clean_repo,
                owner_approved=bool(data.get("owner_approved", False)),
                dry_run=bool(data.get("dry_run", True)),
            )

        return {"ok": False, "suite": self.suite, "error": f"Unsupported action {action!r}.", "supported_actions": list(SUPPORTED_ACTIONS)}


__all__ = ["RepoAdapterBase", "RepoSpec", "SUPPORTED_ACTIONS", "resolve_repos_root"]
