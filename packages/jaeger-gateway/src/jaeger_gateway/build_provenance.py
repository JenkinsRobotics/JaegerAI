"""Build-provenance receipt generation and verification for JaegerAI deployments.

Records exact source revision, working-tree cleanliness/diff hash, served frontend
artifact hash, dependency lockfile hashes, Gateway build identity, native macOS app
version/binary hash, benchmark revision, and verification timestamp so every test
or deployment can be certified against the exact running composition.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import logging
import os
import plistlib
import subprocess
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .runtime_modules.runtime_config_helpers import runtime_source_root

logger = logging.getLogger(__name__)

PROVENANCE_FILENAME = "build-provenance.json"
PROVENANCE_SCHEMA_VERSION = "1.0"
DEFAULT_BASELINE_NAME = "JaegerAI 0.0.9 — Engineering Qualification Baseline"


def _sha256_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    h = hashlib.sha256()
    try:
        with path.open("rb") as fp:
            for chunk in iter(lambda: fp.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        logger.debug("Could not hash %s", path, exc_info=True)
        return None


def _sha256_tree(root: Path) -> str | None:
    if not root.is_dir():
        return None
    h = hashlib.sha256()
    count = 0
    for item in sorted(root.rglob("*")):
        if not item.is_file():
            continue
        rel = item.relative_to(root).as_posix()
        digest = _sha256_file(item)
        if digest is None:
            continue
        h.update(f"{rel}:{digest}\n".encode("utf-8"))
        count += 1
    return h.hexdigest() if count else None


def _git_output(repo_root: Path, *args: str) -> str:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), *args],
            capture_output=True,
            text=True,
            timeout=10.0,
            check=False,
        )
        return proc.stdout if proc.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        logger.debug("git %s failed in %s", " ".join(args), repo_root, exc_info=True)
        return ""


def _resolve_webui_info(webui_cache: Path | None = None) -> dict[str, Any]:
    override = os.environ.get("JAEGER_UI_DIST", "").strip()
    if override:
        dist_dir = Path(override).expanduser().resolve()
        return {
            "frontend_artifact_id": dist_dir.parent.name if dist_dir.name == "dist" else dist_dir.name,
            "frontend_dist_path": str(dist_dir),
            "frontend_index_sha256": _sha256_file(dist_dir / "index.html"),
            "frontend_bundle_sha256": _sha256_tree(dist_dir),
        }
    cache_dir = webui_cache or Path(os.environ.get("JAEGER_UI_CACHE") or (Path.home() / ".cache" / "jaeger" / "web")).expanduser()
    pointer = cache_dir / "current"
    if not pointer.is_file():
        return {
            "frontend_artifact_id": None,
            "frontend_dist_path": None,
            "frontend_index_sha256": None,
            "frontend_bundle_sha256": None,
        }
    try:
        gen = pointer.read_text(encoding="utf-8").strip()
    except OSError:
        logger.debug("Could not read WebUI pointer %s", pointer, exc_info=True)
        return {
            "frontend_artifact_id": None,
            "frontend_dist_path": None,
            "frontend_index_sha256": None,
            "frontend_bundle_sha256": None,
        }
    dist_dir = (cache_dir / gen / "dist").resolve()
    return {
        "frontend_artifact_id": gen or None,
        "frontend_dist_path": str(dist_dir) if dist_dir.is_dir() else None,
        "frontend_index_sha256": _sha256_file(dist_dir / "index.html"),
        "frontend_bundle_sha256": _sha256_tree(dist_dir),
    }


def _resolve_macos_app_info(app_path: Path | None = None) -> dict[str, Any]:
    target = app_path or (Path.home() / "Applications" / "JaegerAI.app")
    plist_path = target / "Contents" / "Info.plist"
    binary_path = target / "Contents" / "MacOS" / "JaegerAI"
    version: str | None = None
    gateway_url: str | None = None
    if plist_path.is_file():
        try:
            plist = plistlib.loads(plist_path.read_bytes())
            version = str(plist.get("CFBundleShortVersionString") or plist.get("CFBundleVersion") or "") or None
            gateway_url = str(plist.get("JaegerGatewayURL") or "") or None
        except (OSError, ValueError, plistlib.InvalidFileException):
            logger.debug("Could not parse macOS app Info.plist at %s", plist_path, exc_info=True)
    return {
        "macos_app_path": str(target) if target.is_dir() else None,
        "macos_app_version": version,
        "macos_app_gateway_url": gateway_url,
        "macos_app_sha256": _sha256_file(binary_path),
    }


def _resolve_lockfile_hashes(repo_root: Path | None) -> dict[str, str | None]:
    if repo_root is None:
        return {"nexus_package_lock_sha256": None, "python_verify_reqs_sha256": None, "combined_sha256": None}
    nexus_lock = _sha256_file(repo_root / "frontend" / "nexus" / "package-lock.json")
    py_reqs = _sha256_file(repo_root / "dev" / "requirements-verify.txt")
    combined = hashlib.sha256(f"nexus:{nexus_lock or ''}\npy:{py_reqs or ''}".encode("utf-8")).hexdigest()
    return {
        "nexus_package_lock_sha256": nexus_lock,
        "python_verify_reqs_sha256": py_reqs,
        "combined_sha256": combined,
    }


def collect_build_provenance(
    *,
    state_dir: Path | None = None,
    repo_root: Path | None = None,
    webui_cache: Path | None = None,
    macos_app_path: Path | None = None,
    benchmark_revision: str | None = None,
    baseline_name: str = DEFAULT_BASELINE_NAME,
) -> dict[str, Any]:
    """Build a deterministic provenance receipt for the current checkout and installed artifacts."""
    root = Path(repo_root).resolve() if repo_root is not None else runtime_source_root()
    git_commit = ""
    git_branch = ""
    dirty_entries: list[str] = []
    diff_sha: str | None = None

    if root is not None and (root / ".git").exists():
        git_commit = _git_output(root, "rev-parse", "HEAD").strip()
        git_branch = _git_output(root, "rev-parse", "--abbrev-ref", "HEAD").strip()
        raw_status = _git_output(root, "status", "--porcelain")
        dirty_entries = [line.strip() for line in raw_status.splitlines() if line.strip()]
        if dirty_entries:
            diff_text = _git_output(root, "diff", "HEAD") + "\n" + "\n".join(dirty_entries)
            diff_sha = hashlib.sha256(diff_text.encode("utf-8")).hexdigest()

    clean = bool(git_commit) and len(dirty_entries) == 0
    short_sha = git_commit[:9] if git_commit else "unknown"
    build_suffix = "clean" if clean else f"dirty-{diff_sha[:8]}" if diff_sha else "unknown"
    webui = _resolve_webui_info(webui_cache)
    mac_app = _resolve_macos_app_info(macos_app_path)
    locks = _resolve_lockfile_hashes(root)

    body: dict[str, Any] = {
        "schema_version": PROVENANCE_SCHEMA_VERSION,
        "baseline_name": baseline_name,
        "git_commit": git_commit or None,
        "git_commit_short": short_sha,
        "git_branch": git_branch or None,
        "working_tree_clean": clean,
        "working_tree_dirty_count": len(dirty_entries),
        "working_tree_entries": dirty_entries[:50],
        "working_tree_diff_sha256": diff_sha,
        "gateway_build_id": f"jaeger-gateway:{short_sha}:{build_suffix}",
        "gateway_pid": os.getpid(),
        "state_dir": str(Path(state_dir).resolve()) if state_dir is not None else None,
        "lockfile_sha256": locks["combined_sha256"],
        "lockfiles": locks,
        **webui,
        **mac_app,
        "benchmark_revision": benchmark_revision or None,
        "verified_at_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
    }
    digest_basis = {k: v for k, v in body.items() if k not in {"verified_at_utc", "gateway_pid"}}
    body["receipt_sha256"] = hashlib.sha256(
        json.dumps(digest_basis, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return body


def write_provenance_receipt(state_dir: Path, receipt: Mapping[str, Any]) -> Path:
    """Atomically persist `<state_dir>/build-provenance.json`."""
    target = Path(state_dir) / PROVENANCE_FILENAME
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False, mode="w", encoding="utf-8") as fp:
        json.dump(dict(receipt), fp, indent=2)
        fp.write("\n")
        tmp = fp.name
    os.replace(tmp, target)
    return target


def read_provenance_receipt(state_dir: Path) -> dict[str, Any] | None:
    """Read `<state_dir>/build-provenance.json`, returning None if absent or malformed."""
    target = Path(state_dir) / PROVENANCE_FILENAME
    if not target.is_file():
        return None
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        return dict(raw) if isinstance(raw, Mapping) else None
    except (OSError, ValueError):
        logger.debug("Could not read provenance receipt at %s", target, exc_info=True)
        return None


def verify_provenance_receipt(
    receipt: Mapping[str, Any],
    *,
    expected_commit: str | None = None,
    require_clean: bool = True,
    webui_cache: Path | None = None,
    macos_app_path: Path | None = None,
) -> dict[str, Any]:
    """Independently verify a recorded receipt against expected commit and on-disk artifacts."""
    mismatches: list[str] = []
    commit = str(receipt.get("git_commit") or "")
    if expected_commit and commit != expected_commit:
        mismatches.append(f"git_commit mismatch: receipt={commit!r} expected={expected_commit!r}")
    if require_clean and not bool(receipt.get("working_tree_clean")):
        mismatches.append(f"working tree is dirty ({receipt.get('working_tree_dirty_count')} entries)")

    live_web = _resolve_webui_info(webui_cache)
    if receipt.get("frontend_index_sha256") and live_web.get("frontend_index_sha256") != receipt.get("frontend_index_sha256"):
        mismatches.append("frontend_index_sha256 does not match installed WebUI cache")
    if receipt.get("frontend_artifact_id") and live_web.get("frontend_artifact_id") != receipt.get("frontend_artifact_id"):
        mismatches.append("frontend_artifact_id does not match ~/.cache/jaeger/web/current")

    if receipt.get("macos_app_sha256"):
        live_mac = _resolve_macos_app_info(macos_app_path)
        if live_mac.get("macos_app_sha256") != receipt.get("macos_app_sha256"):
            mismatches.append("macos_app_sha256 does not match installed JaegerAI.app binary")

    return {"ok": len(mismatches) == 0, "mismatches": mismatches, "git_commit": commit}


__all__ = [
    "DEFAULT_BASELINE_NAME",
    "PROVENANCE_FILENAME",
    "PROVENANCE_SCHEMA_VERSION",
    "collect_build_provenance",
    "read_provenance_receipt",
    "verify_provenance_receipt",
    "write_provenance_receipt",
]
