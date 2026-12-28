"""In-process orchestrator for Jaeger's isolated, verified, rollback-safe self-repair pipeline."""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Mapping, Sequence

from jaeger_orchestration.self_improvement_pipeline import (
    PROTECTED_BRANCHES,
    validate_patch_safety,
)
from jaeger_tools.dirty_overlap import dirty_overlap_error

from ..coordinator import ACTIVE_RUN_CONTEXT
from ..store import MAIN_CHAT_SESSION_ID
from .self_repair_peer import peer_verification_error, record_peer_verification
from .self_repair_verify_extra import run_extra_checks

logger = logging.getLogger(__name__)

_EXTRA_FORBIDDEN_REPAIR_TOKENS: tuple[str, ...] = (
    "self_repair_watchdog.py",
    "self_repair_service.py",
    "routes_self_repair.py",
)


def _repair_dir(rt: Any) -> Path:
    d = Path(rt.state_dir) / "self_repair"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".tmp.{os.getpid()}")
    tmp.write_text(json.dumps(dict(payload), indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def _git(repo: Path, *args: str, timeout: float = 30.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", *args],
        cwd=str(repo),
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "GIT_TERMINAL_PROMPT": "0"},
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _resolve_repo_root(rt: Any, explicit_repo: str | Path | None = None) -> Path | None:
    if explicit_repo:
        cand = Path(explicit_repo).expanduser().resolve()
        return cand if (cand / ".git").exists() else None
    src_root = getattr(rt, "_runtime_source_root", None)
    if isinstance(src_root, Path) and (src_root / ".git").exists():
        return src_root.resolve()
    ws = getattr(rt, "workspace", None)
    if isinstance(ws, Path) and (ws / ".git").exists():
        return ws.resolve()
    return None


def _is_editable_checkout(repo_root: Path) -> bool:
    import jaeger_gateway

    try:
        return Path(jaeger_gateway.__file__).resolve().is_relative_to(repo_root.resolve())
    except (OSError, ValueError):
        logger.debug("Editable checkout check failed for %s", repo_root, exc_info=True)
        return False


def _validate_repair_files(changed_files: Sequence[str], *, branch_name: str) -> tuple[bool, str]:
    ok, reason = validate_patch_safety(list(changed_files), branch_name=branch_name)
    if not ok:
        return False, reason
    for rel in changed_files:
        norm = str(rel).replace("\\", "/").lower()
        for tok in _EXTRA_FORBIDDEN_REPAIR_TOKENS:
            if tok in norm:
                return False, f"Self-repair cannot modify its own watchdog/safety gate ({rel})."
    return True, "ok"


def _changed_files_in_worktree(wt_path: Path, base_sha: str) -> list[str]:
    files: set[str] = set()
    for cmd in (
        ("diff", "--name-only", "--no-renames", f"{base_sha}..HEAD"),
        ("diff", "--name-only", "--no-renames"),
        ("diff", "--name-only", "--no-renames", "--cached"),
        ("ls-files", "--others", "--exclude-standard"),
    ):
        proc = _git(wt_path, *cmd)
        if proc.returncode == 0:
            for ln in proc.stdout.splitlines():
                clean = ln.strip()
                if clean:
                    files.add(clean)
    return sorted(files)


def _worktree_fingerprint(wt_path: Path) -> str:
    head = _git(wt_path, "rev-parse", "HEAD").stdout.strip()
    stat = _git(wt_path, "status", "--porcelain").stdout
    diff = _git(wt_path, "diff", "HEAD").stdout
    import hashlib

    # git diff HEAD omits untracked files and status only lists their names, so hash
    # the content of every untracked file too (BUG-119 integrity).
    untracked = _git(wt_path, "ls-files", "--others", "--exclude-standard", "-z")
    parts = [hashlib.sha256(f"{head}\0{stat}\0{diff}".encode("utf-8")).hexdigest()]
    for rel in sorted(p for p in untracked.stdout.split("\0") if p):
        parts.append(rel)
        parts.append(_untracked_entry_digest(wt_path / rel))
    return hashlib.sha256("\0".join(parts).encode("utf-8", "surrogateescape")).hexdigest()[:24]


def _untracked_entry_digest(path: Path) -> str:
    import hashlib

    try:
        if path.is_symlink():
            return "link:" + hashlib.sha256(os.readlink(path).encode("utf-8", "surrogateescape")).hexdigest()
        if path.is_file():
            digest = hashlib.sha256()
            with path.open("rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    digest.update(chunk)
            return "file:" + digest.hexdigest()
        if path.is_dir():
            return "dir"
    except OSError:
        return "unreadable"
    return "missing"


def self_repair_prepare(
    rt: Any,
    *,
    slug: str = "self-repair",
    repo_root: str | Path | None = None,
    skip_editable_check: bool = False,
) -> dict[str, Any]:
    """Acquire an isolated WorktreePool checkout for Jaeger self-repair."""
    if getattr(rt, "portable_core", False):
        return {"ok": False, "error": "self_repair is disabled in portable core mode."}
    if rt.governor.snapshot().get("estop_active"):
        return {"ok": False, "error": "Emergency Stop is active; self_repair is blocked."}
    repo = _resolve_repo_root(rt, repo_root)
    if repo is None:
        return {"ok": False, "error": "JaegerAI git source repository not found."}
    if not skip_editable_check and not _is_editable_checkout(repo):
        return {
            "ok": False,
            "error": "Live Gateway is running from non-editable wheels, not the source checkout; rebuild wheels instead.",
        }
    repair_id = f"sr_{uuid.uuid4().hex[:10]}"
    lease = rt.worktree_pool.acquire(repo, owner_run=repair_id, name=slug or "self-repair")
    meta = {
        "repair_id": repair_id,
        "lease_id": lease.lease_id,
        "repo_root": str(repo),
        "worktree_path": str(lease.path),
        "worktree_branch": lease.branch,
        "base_sha": lease.base_sha,
        "created_at": time.time(),
        "verified": False,
        "verified_fingerprint": "",
        "verification": {},
    }
    _atomic_write_json(_repair_dir(rt) / f"{repair_id}.meta.json", meta)
    return {
        "ok": True,
        "repair_id": repair_id,
        "lease_id": lease.lease_id,
        "worktree_path": str(lease.path),
        "worktree_branch": lease.branch,
        "base_sha": lease.base_sha,
        "next_step": "Make targeted edits inside worktree_path, then call self_repair(action='verify', repair_id=...).",
    }


def _build_worktree_pythonpath(wt_path: Path) -> str:
    parts = [str(wt_path)]
    pkgs = wt_path / "packages"
    if pkgs.is_dir():
        for src in sorted(pkgs.glob("jaeger-*/src")):
            if src.is_dir():
                parts.append(str(src))
    existing = os.environ.get("PYTHONPATH") or ""
    if existing:
        parts.append(existing)
    return os.pathsep.join(parts)


def self_repair_verify(
    rt: Any,
    *,
    repair_id: str,
    test_paths: Sequence[str] | None = None,
    verify_level: str = "stage0",
    full_ci: bool = False,
) -> dict[str, Any]:
    """Run fail-closed safety, import, Stage-0, and targeted pytest checks inside the repair worktree.

    Also runs the frontend/nexus typecheck and tests when frontend/nexus files changed,
    and the full ./jaeger verify ci gate when full_ci=True.
    """
    meta_path = _repair_dir(rt) / f"{repair_id}.meta.json"
    if not meta_path.is_file():
        return {"ok": False, "error": f"Unknown repair_id: {repair_id}"}
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    wt_path = Path(meta["worktree_path"])
    if not wt_path.is_dir():
        return {"ok": False, "error": f"Worktree directory missing: {wt_path}"}

    changed = _changed_files_in_worktree(wt_path, str(meta["base_sha"]))
    if not changed:
        return {"ok": False, "error": "No changes found in repair worktree."}
    safe_ok, safe_reason = _validate_repair_files(changed, branch_name=str(meta["worktree_branch"]))
    if not safe_ok:
        return {"ok": False, "error": safe_reason, "changed_files": changed}

    checks: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="jaeger-self-repair-verify-") as tmpdir:
        tmp_root = Path(tmpdir)
        env = {
            **os.environ,
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONPATH": _build_worktree_pythonpath(wt_path),
            "HOME": str(tmp_root / "home"),
            "JAEGER_STATE_DIR": str(tmp_root / "state"),
        }
        (tmp_root / "home").mkdir(parents=True, exist_ok=True)
        (tmp_root / "state").mkdir(parents=True, exist_ok=True)

        def _run_check(
            name: str,
            cmd: list[str],
            timeout_s: float = 120.0,
            cwd: Path | None = None,
        ) -> bool:
            proc = subprocess.run(
                cmd,
                cwd=str(cwd or wt_path),
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout_s,
                check=False,
            )
            checks.append({
                "name": name,
                "ok": proc.returncode == 0,
                "returncode": proc.returncode,
                "output_tail": ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()[-1000:],
            })
            return proc.returncode == 0

        if not _run_check(
            "import_preflight",
            [sys.executable, "-B", "-c", "import jaeger_gateway, jaeger_tools, jaeger_loop, jaeger_authority, jaeger_orchestration"],
            timeout_s=30.0,
        ):
            return {"ok": False, "repair_id": repair_id, "changed_files": changed, "checks": checks}

        py_changed = [f for f in changed if f.endswith(".py") and (wt_path / f).is_file()]
        if py_changed:
            ruff_bin = Path(sys.executable).parent / "ruff"
            if ruff_bin.is_file():
                if not _run_check(
                    "ruff_syntax",
                    [str(ruff_bin), "check", "--no-cache", "--select", "E9,F63,F7,F82", *py_changed],
                    timeout_s=45.0,
                ):
                    return {"ok": False, "repair_id": repair_id, "changed_files": changed, "checks": checks}

        if verify_level in ("stage0", "ci"):
            health_script = wt_path / "scripts" / "check_health.py"
            if health_script.is_file():
                if not _run_check("check_health", [sys.executable, "-B", str(health_script)], timeout_s=60.0):
                    return {"ok": False, "repair_id": repair_id, "changed_files": changed, "checks": checks}
            layer_test = wt_path / "dev" / "tests" / "test_package_layering.py"
            if layer_test.is_file():
                if not _run_check(
                    "package_layering",
                    [sys.executable, "-B", "-m", "pytest", "-q", "-o", f"cache_dir={tmp_root / 'pytest'}", str(layer_test)],
                    timeout_s=60.0,
                ):
                    return {"ok": False, "repair_id": repair_id, "changed_files": changed, "checks": checks}

        if test_paths:
            clean_tests = [str(p).strip() for p in test_paths if str(p).strip()]
            if clean_tests:
                if not _run_check(
                    "targeted_pytest",
                    [sys.executable, "-B", "-m", "pytest", "-q", "-o", f"cache_dir={tmp_root / 'pytest'}", *clean_tests],
                    timeout_s=180.0,
                ):
                    return {"ok": False, "repair_id": repair_id, "changed_files": changed, "checks": checks}

        if not run_extra_checks(wt_path, changed, checks, _run_check, full_ci=bool(full_ci)):
            meta["verified"] = False
            meta["verified_fingerprint"] = ""
            _atomic_write_json(meta_path, meta)
            return {"ok": False, "repair_id": repair_id, "changed_files": changed, "checks": checks}

    fp = _worktree_fingerprint(wt_path)
    meta["verified"] = True
    meta["verified_fingerprint"] = fp
    meta["verification"] = {
        "verified_at": time.time(),
        "verify_level": verify_level,
        "full_ci": bool(full_ci),
        "changed_files": changed,
        "checks": checks,
    }
    _atomic_write_json(meta_path, meta)
    return {
        "ok": True,
        "repair_id": repair_id,
        "verified": True,
        "changed_files": changed,
        "checks": checks,
    }


def _checkpoint_runtime_dbs(rt: Any) -> None:
    for attr in ("store", "memory", "task_board", "learning"):
        obj = getattr(rt, attr, None)
        conn_fn = getattr(obj, "_connect", None)
        if callable(conn_fn):
            try:
                with conn_fn() as conn:
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except Exception:
                logger.debug("WAL checkpoint skipped for %s", attr, exc_info=True)


def self_repair_apply(
    rt: Any,
    *,
    repair_id: str,
    reason: str = "self_repair",
    session_id: str = "",
    allow_protected_branch: bool = False,
    apply_in_place: bool = False,
    dry_run: bool = False,
    start_command: list[str] | None = None,
    port: int | None = None,
    boot_timeout_s: float = 30.0,
    stability_soak_s: float = 2.0,
    spawn_watchdog: bool = True,
    require_peer_verification: bool = True,
) -> dict[str, Any]:
    """Commit verified worktree edits, checkpoint WAL, and arm the detached rollback-safe watchdog."""
    if getattr(rt, "portable_core", False):
        return {"ok": False, "error": "self_repair is disabled in portable core mode."}
    if rt.governor.snapshot().get("estop_active"):
        return {"ok": False, "error": "Emergency Stop is active; self_repair apply is blocked."}

    meta_path = _repair_dir(rt) / f"{repair_id}.meta.json"
    if not meta_path.is_file():
        return {"ok": False, "error": f"Unknown repair_id: {repair_id}"}
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    wt_path = Path(meta["worktree_path"])
    repo = Path(meta["repo_root"])
    if not meta.get("verified"):
        return {"ok": False, "error": "Worktree has not passed self_repair(action='verify') yet."}
    if _worktree_fingerprint(wt_path) != str(meta.get("verified_fingerprint") or ""):
        return {"ok": False, "error": "Worktree changed after verification; re-run self_repair(action='verify')."}

    changed = _changed_files_in_worktree(wt_path, str(meta["base_sha"]))
    safe_ok, safe_reason = _validate_repair_files(changed, branch_name=str(meta["worktree_branch"]))
    if not safe_ok:
        return {"ok": False, "error": safe_reason}

    prev_branch = _git(repo, "symbolic-ref", "--short", "HEAD").stdout.strip() or "HEAD"
    if apply_in_place and prev_branch in PROTECTED_BRANCHES and not allow_protected_branch:
        return {
            "ok": False,
            "error": f"Refusing to apply directly onto protected branch '{prev_branch}' without explicit allow_protected_branch=True.",
        }
    if require_peer_verification:
        peer_error = peer_verification_error(rt, repair_id, meta)
        if peer_error:
            return {"ok": False, "error": peer_error, "peer_verification_required": True}

    # Unrelated uncommitted owner edits in the live checkout are preserved; only overlap blocks.
    overlap_error = dirty_overlap_error(repo, changed)
    if overlap_error:
        return {"ok": False, "error": overlap_error.replace("merge-back", "self_repair apply")}

    # Commit uncommitted worktree changes onto the isolated worktree branch so cherry-pick is atomic.
    wt_dirty = _git(wt_path, "status", "--porcelain")
    if wt_dirty.stdout.strip():
        _git(wt_path, "add", "-A")
        commit_msg = f"fix(self-repair): {reason[:120] or repair_id}"
        cm = _git(wt_path, "commit", "-m", commit_msg)
        if cm.returncode != 0:
            return {"ok": False, "error": f"Failed to commit worktree changes: {cm.stderr.strip()[:300]}"}

    wt_head = _git(wt_path, "rev-parse", "HEAD").stdout.strip()
    base_sha = str(meta["base_sha"])
    if wt_head == base_sha:
        return {"ok": False, "error": "No commits ahead of base_sha to apply."}

    prev_head = _git(repo, "rev-parse", "HEAD").stdout.strip()
    if hasattr(rt, "worktree_pool"):
        try:
            rt.worktree_pool.snapshot(str(meta["lease_id"]))
        except Exception:
            logger.debug("Optional worktree snapshot skipped", exc_info=True)

    active_ctx = ACTIVE_RUN_CONTEXT.get() or {}
    target_session = str(session_id or active_ctx.get("session_id") or getattr(rt.store, "dispatch_id", MAIN_CHAT_SESSION_ID))
    resolved_port = int(port or os.environ.get("JAEGER_GATEWAY_PORT") or 33418)
    plist_cand = Path.home() / "Library" / "LaunchAgents" / "com.jaeger.gateway.plist"
    plan = {
        "repair_id": repair_id,
        "repo_root": str(repo),
        "worktree_path": str(wt_path),
        "lease_id": str(meta["lease_id"]),
        "worktree_branch": str(meta["worktree_branch"]),
        "prev_head": prev_head,
        "prev_branch": prev_branch,
        "rollback_ref": f"refs/jaeger/self-repair-rollback/{repair_id}",
        "target_branch": prev_branch if apply_in_place else f"jaeger/repair/{repair_id}",
        "apply_in_place": bool(apply_in_place),
        "commit_range": f"{base_sha}..{wt_head}",
        "old_pid": os.getpid(),
        "host": "127.0.0.1",
        "port": resolved_port,
        "state_dir": str(rt.state_dir),
        "session_id": target_session,
        "reason": reason,
        "plist_path": str(plist_cand) if plist_cand.is_file() else "",
        "start_command": start_command,
        "boot_timeout_s": float(boot_timeout_s),
        "stability_soak_s": float(stability_soak_s),
        "verification": meta.get("verification") or {},
        "created_at": time.time(),
    }
    plan_path = _repair_dir(rt) / f"{repair_id}.plan.json"
    _atomic_write_json(plan_path, plan)
    if dry_run:
        return {"ok": True, "repair_id": repair_id, "status": "dry_run_ready", "plan_path": str(plan_path), "plan": plan}

    _checkpoint_runtime_dbs(rt)
    if spawn_watchdog:
        wd_log = Path(rt.state_dir) / "logs" / f"self-repair-{repair_id}.log"
        wd_log.parent.mkdir(parents=True, exist_ok=True)
        with wd_log.open("ab") as log_fh:
            subprocess.Popen(
                [sys.executable, "-B", "-m", "jaeger_gateway.self_repair_watchdog", "--plan", str(plan_path)],
                cwd=str(repo),
                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
                stdin=subprocess.DEVNULL,
                stdout=log_fh,
                stderr=log_fh,
                start_new_session=True,
                close_fds=True,
            )
    return {
        "ok": True,
        "repair_id": repair_id,
        "status": "armed",
        "deferred_until_turn_complete": True,
        "target_branch": plan["target_branch"],
        "plan_path": str(plan_path),
        "message": (
            f"Self-repair {repair_id} armed on branch `{plan['target_branch']}`. "
            "The detached watchdog will drain active runs, apply the verified patch, restart the Gateway, "
            "verify /health + /v1/health, and auto-rollback if boot fails."
        ),
    }


def _format_receipt_markdown(receipt: Mapping[str, Any]) -> str:
    status = str(receipt.get("status") or "unknown")
    rid = str(receipt.get("repair_id") or "")
    if status == "applied":
        return (
            f"**Self-repair `{rid}` succeeded.**\n"
            f"- Branch: `{receipt.get('active_branch')}` (`{str(receipt.get('prev_head') or '')[:9]}` → `{str(receipt.get('active_head') or '')[:9]}`)\n"
            f"- Live Gateway PID: `{receipt.get('new_pid')}` (verified `/health` + `/v1/health` + stability soak in {receipt.get('elapsed_s')}s)."
        )
    if status == "rolled_back":
        return (
            f"**Self-repair `{rid}` failed post-boot health check and was automatically rolled back.**\n"
            f"- Restored HEAD: `{str(receipt.get('active_head') or '')[:9]}` (live PID `{receipt.get('new_pid')}` healthy).\n"
            f"- Failure log tail:\n```\n{str(receipt.get('log_tail') or '')[-1200:]}\n```"
        )
    return f"**Self-repair `{rid}` ended with status `{status}`.** {receipt.get('detail') or ''}".strip()


def record_repair_receipt(rt: Any, receipt: Mapping[str, Any]) -> dict[str, Any]:
    """Persist a watchdog receipt into the target session and broadcast it on live buses."""
    data = dict(receipt)
    rid = str(data.get("repair_id") or "")
    sid = str(data.get("session_id") or getattr(rt.store, "dispatch_id", MAIN_CHAT_SESSION_ID))
    summary = _format_receipt_markdown(data)
    if rt.store.get_session(sid) is None:
        sid = getattr(rt.store, "dispatch_id", MAIN_CHAT_SESSION_ID)
    rt.store.append_message(
        sid,
        "assistant",
        summary,
        metadata={"source": "self_repair_receipt", "repair_id": rid, "receipt": data},
    )
    event_name = "self_repair.completed" if data.get("status") == "applied" else "self_repair.rolled_back"
    if getattr(rt, "global_bus", None) is not None:
        rt.global_bus.publish(event_name, data)
    if getattr(rt, "hub", None) is not None:
        rt.hub.publish(sid, event_name, data)
    if rid:
        rp = _repair_dir(rt) / f"{rid}.receipt.json"
        data["delivered"] = True
        _atomic_write_json(rp, data)
    return {"ok": True, "repair_id": rid, "session_id": sid}


def deliver_pending_repair_receipts(rt: Any) -> int:
    """Startup sweep delivering any watchdog receipts written before the new Gateway accepted HTTP."""
    delivered = 0
    rdir = _repair_dir(rt)
    for rp in sorted(rdir.glob("*.receipt.json")):
        try:
            data = json.loads(rp.read_text(encoding="utf-8"))
            if isinstance(data, dict) and not data.get("delivered"):
                record_repair_receipt(rt, data)
                delivered += 1
        except (OSError, ValueError):
            logger.debug("Skipping unreadable self-repair receipt %s", rp, exc_info=True)
    return delivered


def self_repair_status(rt: Any, *, repair_id: str | None = None) -> dict[str, Any]:
    rdir = _repair_dir(rt)
    if repair_id:
        meta_p = rdir / f"{repair_id}.meta.json"
        rec_p = rdir / f"{repair_id}.receipt.json"
        return {
            "ok": meta_p.is_file() or rec_p.is_file(),
            "repair_id": repair_id,
            "meta": json.loads(meta_p.read_text(encoding="utf-8")) if meta_p.is_file() else None,
            "receipt": json.loads(rec_p.read_text(encoding="utf-8")) if rec_p.is_file() else None,
        }
    items: list[dict[str, Any]] = []
    for p in sorted(rdir.glob("*.receipt.json"), reverse=True)[:10]:
        try:
            items.append(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            logger.debug("Skipping unreadable receipt %s", p, exc_info=True)
    return {"ok": True, "recent_receipts": items}


def self_repair_tool(rt: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    action = str(args.get("action") or "status").strip().lower()
    if action == "prepare":
        return self_repair_prepare(rt, slug=str(args.get("slug") or "self-repair"))
    if action == "verify":
        return self_repair_verify(
            rt,
            repair_id=str(args.get("repair_id") or "").strip(),
            test_paths=args.get("test_paths") if isinstance(args.get("test_paths"), list) else None,
            verify_level=str(args.get("verify_level") or "stage0").strip().lower(),
            full_ci=bool(args.get("full_ci", False)),
        )
    if action == "peer_verify":
        return record_peer_verification(
            rt,
            repair_id=str(args.get("repair_id") or "").strip(),
            verifier=str(args.get("verifier") or "").strip(),
            verdict=str(args.get("verdict") or "approved").strip().lower(),
            notes=str(args.get("notes") or ""),
            fingerprint_fn=_worktree_fingerprint,
        )
    if action == "apply":
        return self_repair_apply(
            rt,
            repair_id=str(args.get("repair_id") or "").strip(),
            reason=str(args.get("reason") or "self_repair").strip(),
            allow_protected_branch=bool(args.get("allow_protected_branch", False)),
            apply_in_place=bool(args.get("apply_in_place", False)),
            dry_run=bool(args.get("dry_run", False)),
            require_peer_verification=bool(args.get("require_peer_verification", True)),
        )
    if action == "status":
        rid = str(args.get("repair_id") or "").strip() or None
        return self_repair_status(rt, repair_id=rid)
    return {"ok": False, "error": f"Unsupported self_repair action: {action!r}. Use prepare, verify, peer_verify, apply, or status."}
