"""Regression tests for BUG-116..BUG-119 in the self-repair loop (real git repos in temp dirs)."""
from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

from jaeger_gateway.runtime_modules import self_repair_service as srs
from jaeger_gateway.runtime_modules.self_repair_peer import record_peer_verification
from jaeger_gateway.runtime_modules.self_repair_service import (
    self_repair_apply,
    self_repair_prepare,
    self_repair_tool,
    self_repair_verify,
)
from jaeger_gateway.self_repair_watchdog import execute_repair_plan


def _load_sibling(name: str) -> ModuleType:
    """Load a sibling test module by path so collection works under --import-mode=importlib."""
    spec = importlib.util.spec_from_file_location(f"_sibling_{name}", Path(__file__).with_name(f"{name}.py"))
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_pipeline = _load_sibling("test_self_repair_pipeline")
_free_port = _pipeline._free_port
_git = _pipeline._git
_kill_pid = _pipeline._kill_pid
_make_runtime = _pipeline._make_runtime
_make_stub_repo = _pipeline._make_stub_repo
_start_stub = _pipeline._start_stub


def _prepared_verified(rt: Any, slug: str, content: str, rel: str = "app_mod.py") -> dict[str, Any]:
    prep = self_repair_prepare(rt, slug=slug, skip_editable_check=True)
    assert prep["ok"] is True
    target = Path(prep["worktree_path"]) / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    ver = self_repair_verify(rt, repair_id=prep["repair_id"], verify_level="minimal")
    assert ver["ok"] is True, ver
    return prep


def _peer_ok(rt: Any, repair_id: str) -> None:
    res = record_peer_verification(rt, repair_id=repair_id, verifier="reliability_auditor")
    assert res["ok"] is True, res


# ---------------------------------------------------------------- BUG-119


def test_apply_blocked_without_peer_verification(tmp_path: Path) -> None:
    repo, state_dir = _make_stub_repo(tmp_path)
    rt = _make_runtime(repo, state_dir)
    prep = _prepared_verified(rt, "nopeer", "VALUE = 'v2'\nCRASH_ON_BOOT = False\n")
    head = _git(repo, "rev-parse", "HEAD")
    res = self_repair_apply(rt, repair_id=prep["repair_id"], spawn_watchdog=False)
    assert res["ok"] is False
    assert res.get("peer_verification_required") is True
    assert "peer" in res["error"].lower()
    assert _git(repo, "rev-parse", "HEAD") == head
    assert not (state_dir / "self_repair" / f"{prep['repair_id']}.plan.json").exists()


def test_apply_allowed_with_peer_receipt_via_tool(tmp_path: Path) -> None:
    repo, state_dir = _make_stub_repo(tmp_path)
    rt = _make_runtime(repo, state_dir)
    prep = _prepared_verified(rt, "peer", "VALUE = 'v2'\nCRASH_ON_BOOT = False\n")
    peer = self_repair_tool(
        rt, {"action": "peer_verify", "repair_id": prep["repair_id"], "verifier": "reliability_auditor"}
    )
    assert peer["ok"] is True
    res = self_repair_tool(rt, {"action": "apply", "repair_id": prep["repair_id"], "dry_run": True})
    assert res["ok"] is True and res["status"] == "dry_run_ready"


def test_apply_override_flag_and_rejected_or_stale_receipts(tmp_path: Path) -> None:
    repo, state_dir = _make_stub_repo(tmp_path)
    rt = _make_runtime(repo, state_dir)
    prep = _prepared_verified(rt, "override", "VALUE = 'v2'\nCRASH_ON_BOOT = False\n")
    rid = prep["repair_id"]

    # A rejecting peer blocks apply.
    assert record_peer_verification(rt, repair_id=rid, verifier="reliability_auditor", verdict="rejected")["ok"]
    res = self_repair_apply(rt, repair_id=rid, dry_run=True)
    assert res["ok"] is False and "did not approve" in res["error"]

    # Self-named reviewer is refused.
    assert record_peer_verification(rt, repair_id=rid, verifier="self")["ok"] is False

    # Approval, then a worktree edit + re-verify invalidates the old receipt.
    _peer_ok(rt, rid)
    assert self_repair_apply(rt, repair_id=rid, dry_run=True)["ok"] is True
    wt = Path(prep["worktree_path"])
    (wt / "app_mod.py").write_text("VALUE = 'v3'\nCRASH_ON_BOOT = False\n", encoding="utf-8")
    assert self_repair_verify(rt, repair_id=rid, verify_level="minimal")["ok"] is True
    res = self_repair_apply(rt, repair_id=rid, dry_run=True)
    assert res["ok"] is False and "peer" in res["error"].lower()

    # Explicit override lets apply proceed without a (fresh) peer receipt.
    res = self_repair_apply(rt, repair_id=rid, dry_run=True, require_peer_verification=False)
    assert res["ok"] is True


# ---------------------------------------------------------------- BUG-116


def _arm(rt: Any, rid: str, port: int, repo: Path, receipts: Path, **kw: Any) -> Path:
    arm = self_repair_apply(
        rt,
        repair_id=rid,
        port=port,
        start_command=["/usr/bin/env", "python3", "-B", str(repo / "stub_server.py"), str(port), str(receipts)],
        boot_timeout_s=kw.pop("boot_timeout_s", 8.0),
        stability_soak_s=0.3,
        spawn_watchdog=False,
        **kw,
    )
    assert arm["ok"] is True, arm
    return Path(arm["plan_path"])


def test_apply_and_watchdog_allow_disjoint_dirty_live_files(tmp_path: Path) -> None:
    import sys

    repo, state_dir = _make_stub_repo(tmp_path)
    rt = _make_runtime(repo, state_dir)
    (repo / "protected_wip.py").write_text("OWNER = 'committed'\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "wip base")
    prep = _prepared_verified(rt, "disjoint", "VALUE = 'v2'\nCRASH_ON_BOOT = False\n")
    _peer_ok(rt, prep["repair_id"])
    (repo / "protected_wip.py").write_text("OWNER = 'uncommitted edit'\n", encoding="utf-8")
    (repo / "owner_notes").mkdir()
    (repo / "owner_notes" / "n.txt").write_text("untracked owner note\n", encoding="utf-8")

    port = _free_port()
    receipts = tmp_path / "receipts.jsonl"
    proc = _start_stub(repo, port, receipts)
    live = proc.pid
    try:
        plan_path = _arm(rt, prep["repair_id"], port, repo, receipts)
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        plan["old_pid"] = live
        plan["start_command"] = [sys.executable, "-B", str(repo / "stub_server.py"), str(port), str(receipts)]
        plan_path.write_text(json.dumps(plan), encoding="utf-8")
        receipt = execute_repair_plan(plan_path)
        live = int(receipt.get("new_pid") or 0)
        assert receipt["status"] == "applied", receipt
        assert "VALUE = 'v2'" in (repo / "app_mod.py").read_text(encoding="utf-8")
        assert (repo / "protected_wip.py").read_text(encoding="utf-8") == "OWNER = 'uncommitted edit'\n"
        assert (repo / "owner_notes" / "n.txt").read_text(encoding="utf-8") == "untracked owner note\n"
        status = _git(repo, "status", "--porcelain")
        assert "protected_wip.py" in status and "owner_notes/" in status
    finally:
        _kill_pid(proc.pid)
        _kill_pid(live)


def test_apply_aborts_when_dirty_live_file_overlaps_patch(tmp_path: Path) -> None:
    repo, state_dir = _make_stub_repo(tmp_path)
    rt = _make_runtime(repo, state_dir)
    prep = _prepared_verified(rt, "overlap", "VALUE = 'v2'\nCRASH_ON_BOOT = False\n")
    _peer_ok(rt, prep["repair_id"])
    (repo / "app_mod.py").write_text("VALUE = 'owner wip'\nCRASH_ON_BOOT = False\n", encoding="utf-8")
    head = _git(repo, "rev-parse", "HEAD")
    res = self_repair_apply(rt, repair_id=prep["repair_id"], spawn_watchdog=False)
    assert res["ok"] is False
    assert "overlap" in res["error"] and "app_mod.py" in res["error"]
    assert (repo / "app_mod.py").read_text(encoding="utf-8") == "VALUE = 'owner wip'\nCRASH_ON_BOOT = False\n"
    assert _git(repo, "rev-parse", "HEAD") == head


def test_watchdog_rollback_restores_disjoint_dirty_files(tmp_path: Path) -> None:
    import sys

    repo, state_dir = _make_stub_repo(tmp_path)
    rt = _make_runtime(repo, state_dir)
    (repo / "protected_wip.py").write_text("OWNER = 'committed'\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "wip base")
    prep = _prepared_verified(rt, "rb", "VALUE = 'broken'\nCRASH_ON_BOOT = True\n")
    _peer_ok(rt, prep["repair_id"])
    (repo / "protected_wip.py").write_text("OWNER = 'uncommitted edit'\n", encoding="utf-8")
    port = _free_port()
    receipts = tmp_path / "receipts.jsonl"
    proc = _start_stub(repo, port, receipts)
    live = proc.pid
    try:
        plan_path = _arm(rt, prep["repair_id"], port, repo, receipts, boot_timeout_s=3.0)
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        plan["old_pid"] = live
        plan["start_command"] = [sys.executable, "-B", str(repo / "stub_server.py"), str(port), str(receipts)]
        plan_path.write_text(json.dumps(plan), encoding="utf-8")
        receipt = execute_repair_plan(plan_path)
        live = int(receipt.get("new_pid") or 0)
        assert receipt["status"] == "rolled_back", receipt
        assert (repo / "protected_wip.py").read_text(encoding="utf-8") == "OWNER = 'uncommitted edit'\n"
        assert "VALUE = 'v1'" in (repo / "app_mod.py").read_text(encoding="utf-8")
    finally:
        _kill_pid(proc.pid)
        _kill_pid(live)


def test_watchdog_aborts_on_overlap_dirty_without_touching_it(tmp_path: Path) -> None:
    repo, state_dir = _make_stub_repo(tmp_path)
    rt = _make_runtime(repo, state_dir)
    prep = _prepared_verified(rt, "wdoverlap", "VALUE = 'v2'\nCRASH_ON_BOOT = False\n")
    _peer_ok(rt, prep["repair_id"])
    plan_path = _arm(rt, prep["repair_id"], _free_port(), repo, tmp_path / "r.jsonl")
    # Owner edits the patched file after apply armed the plan.
    (repo / "app_mod.py").write_text("VALUE = 'late owner edit'\nCRASH_ON_BOOT = False\n", encoding="utf-8")
    head = _git(repo, "rev-parse", "HEAD")
    receipt = execute_repair_plan(plan_path)
    assert receipt["status"] == "aborted_dirty_repo"
    assert "app_mod.py" in receipt["detail"]
    assert (repo / "app_mod.py").read_text(encoding="utf-8") == "VALUE = 'late owner edit'\nCRASH_ON_BOOT = False\n"
    assert _git(repo, "rev-parse", "HEAD") == head


# ---------------------------------------------------------------- BUG-117


def _record_commands(monkeypatch: Any, fail: set[str] | None = None) -> list[tuple[str, list[str], float, str]]:
    calls: list[tuple[str, list[str], float, str]] = []
    real_run = subprocess.run

    def fake_run(cmd: Any, *a: Any, **kw: Any) -> Any:
        argv = [str(c) for c in cmd] if isinstance(cmd, (list, tuple)) else [str(cmd)]
        joined = " ".join(argv)
        label = ""
        if argv[:1] and Path(argv[0]).name == "npx" and "tsc" in argv:
            label = "nexus_tsc"
        elif argv[:2] and Path(argv[0]).name == "npm" and "test" in argv[1:]:
            label = "nexus_test"
        elif argv and argv[0].endswith("/jaeger") and argv[1:] == ["verify", "ci"]:
            label = "full_ci"
        if label:
            calls.append((label, argv, float(kw.get("timeout") or 0), str(kw.get("cwd"))))
            rc = 1 if fail and label in fail else 0
            return subprocess.CompletedProcess(argv, rc, stdout=f"{label} {joined}", stderr="")
        return real_run(cmd, *a, **kw)

    monkeypatch.setattr(srs.subprocess, "run", fake_run)
    return calls


def _nexus_fixture(prep: dict[str, Any]) -> None:
    wt = Path(prep["worktree_path"])
    (wt / "frontend" / "nexus" / "src").mkdir(parents=True)
    (wt / "frontend" / "nexus" / "package.json").write_text('{"name": "nexus"}\n', encoding="utf-8")
    tsc = wt / "frontend" / "nexus" / "node_modules" / ".bin" / "tsc"
    tsc.parent.mkdir(parents=True)
    tsc.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    (wt / "frontend" / "nexus" / "src" / "App.tsx").write_text("export const x = 1;\n", encoding="utf-8")


def test_verify_runs_nexus_checks_when_frontend_nexus_touched(tmp_path: Path, monkeypatch: Any) -> None:
    repo, state_dir = _make_stub_repo(tmp_path)
    rt = _make_runtime(repo, state_dir)
    prep = self_repair_prepare(rt, slug="nexus", skip_editable_check=True)
    _nexus_fixture(prep)
    calls = _record_commands(monkeypatch)
    ver = self_repair_verify(rt, repair_id=prep["repair_id"], verify_level="minimal")
    assert ver["ok"] is True, ver
    labels = [c[0] for c in calls]
    assert labels == ["nexus_tsc", "nexus_test"]
    assert calls[0][1][1:] == ["--no-install", "tsc", "--noEmit"]
    assert all(c[2] > 0 for c in calls)
    assert all(c[3].endswith("frontend/nexus") for c in calls)
    assert [c["name"] for c in ver["checks"]][-2:] == ["nexus_tsc", "nexus_test"]


def test_verify_fails_closed_when_nexus_test_fails(tmp_path: Path, monkeypatch: Any) -> None:
    repo, state_dir = _make_stub_repo(tmp_path)
    rt = _make_runtime(repo, state_dir)
    prep = self_repair_prepare(rt, slug="nexusfail", skip_editable_check=True)
    _nexus_fixture(prep)
    _record_commands(monkeypatch, fail={"nexus_test"})
    ver = self_repair_verify(rt, repair_id=prep["repair_id"], verify_level="minimal")
    assert ver["ok"] is False
    assert ver["checks"][-1]["name"] == "nexus_test" and ver["checks"][-1]["ok"] is False


def test_verify_skips_nexus_checks_for_backend_only_changes(tmp_path: Path, monkeypatch: Any) -> None:
    repo, state_dir = _make_stub_repo(tmp_path)
    rt = _make_runtime(repo, state_dir)
    prep = self_repair_prepare(rt, slug="backend", skip_editable_check=True)
    (Path(prep["worktree_path"]) / "app_mod.py").write_text("VALUE = 'v2'\nCRASH_ON_BOOT = False\n", encoding="utf-8")
    calls = _record_commands(monkeypatch)
    ver = self_repair_verify(rt, repair_id=prep["repair_id"], verify_level="minimal")
    assert ver["ok"] is True
    assert calls == []


def test_verify_full_ci_runs_jaeger_verify_ci(tmp_path: Path, monkeypatch: Any) -> None:
    repo, state_dir = _make_stub_repo(tmp_path)
    rt = _make_runtime(repo, state_dir)
    prep = self_repair_prepare(rt, slug="fullci", skip_editable_check=True)
    wt = Path(prep["worktree_path"])
    (wt / "app_mod.py").write_text("VALUE = 'v2'\nCRASH_ON_BOOT = False\n", encoding="utf-8")
    (wt / "jaeger").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    calls = _record_commands(monkeypatch)
    ver = self_repair_tool(rt, {"action": "verify", "repair_id": prep["repair_id"], "verify_level": "minimal", "full_ci": True})
    assert ver["ok"] is True, ver
    assert [c[0] for c in calls] == ["full_ci"]
    assert calls[0][2] >= 600
    meta = json.loads((state_dir / "self_repair" / f"{prep['repair_id']}.meta.json").read_text(encoding="utf-8"))
    assert meta["verification"]["full_ci"] is True

    calls.clear()
    _record_commands(monkeypatch, fail={"full_ci"})
    ver = self_repair_verify(rt, repair_id=prep["repair_id"], verify_level="minimal", full_ci=True)
    assert ver["ok"] is False


def test_tool_apply_override_flag(tmp_path: Path) -> None:
    repo, state_dir = _make_stub_repo(tmp_path)
    rt = _make_runtime(repo, state_dir)
    prep = _prepared_verified(rt, "tooloverride", "VALUE = 'v2'\nCRASH_ON_BOOT = False\n")
    rid = prep["repair_id"]
    assert self_repair_tool(rt, {"action": "apply", "repair_id": rid, "dry_run": True})["ok"] is False
    res = self_repair_tool(
        rt, {"action": "apply", "repair_id": rid, "dry_run": True, "require_peer_verification": False}
    )
    assert res["ok"] is True



# ---------------------------------------------------------------- D2: tool schema


def test_self_repair_tool_schema_exposes_peer_verify_and_new_args() -> None:
    from jaeger_gateway.tools.tools_core_chat import register_core_chat_tools

    specs: dict[str, dict[str, Any]] = {}

    def reg(name: str, description: str, schema: dict[str, Any], handler: Any, **kw: Any) -> None:
        specs[name] = schema

    register_core_chat_tools(SimpleNamespace(portable_core=False), reg)
    schema = specs["self_repair"]
    props = schema["properties"]
    assert props["action"]["enum"] == ["prepare", "verify", "peer_verify", "apply", "status"]
    for key in ("verifier", "notes"):
        assert props[key]["type"] == "string"
    assert props["verdict"]["enum"] == ["approved", "rejected"]
    assert props["require_peer_verification"]["type"] == "boolean"
    assert props["require_peer_verification"]["default"] is True
    assert props["full_ci"]["type"] == "boolean"
    assert props["full_ci"]["default"] is False


# ---------------------------------------------------------------- D3: untracked content in fingerprint


def test_editing_existing_untracked_file_invalidates_verification_and_peer_receipt(tmp_path: Path) -> None:
    from jaeger_gateway.runtime_modules.self_repair_service import _worktree_fingerprint

    repo, state_dir = _make_stub_repo(tmp_path)
    rt = _make_runtime(repo, state_dir)
    prep = self_repair_prepare(rt, slug="untracked", skip_editable_check=True)
    wt = Path(prep["worktree_path"])
    (wt / "new_helper.py").write_text("VALUE = 1\n", encoding="utf-8")
    rid = prep["repair_id"]
    assert self_repair_verify(rt, repair_id=rid, verify_level="minimal")["ok"] is True
    _peer_ok(rt, rid)
    before = _worktree_fingerprint(wt)

    # Tamper with the contents of the already-untracked file (status still shows '?? new_helper.py').
    (wt / "new_helper.py").write_text("VALUE = 2  # tampered\n", encoding="utf-8")
    assert "?? new_helper.py" in _git(wt, "status", "--porcelain")
    assert _worktree_fingerprint(wt) != before

    res = self_repair_apply(rt, repair_id=rid, dry_run=True, spawn_watchdog=False)
    assert res["ok"] is False
    assert "changed after verification" in res["error"]
    assert "VALUE = 2" in (wt / "new_helper.py").read_text(encoding="utf-8")


def test_peer_verify_refuses_after_untracked_tamper(tmp_path: Path) -> None:
    repo, state_dir = _make_stub_repo(tmp_path)
    rt = _make_runtime(repo, state_dir)
    prep = self_repair_prepare(rt, slug="untracked2", skip_editable_check=True)
    wt = Path(prep["worktree_path"])
    (wt / "notes_new.txt").write_text("one\n", encoding="utf-8")
    rid = prep["repair_id"]
    assert self_repair_verify(rt, repair_id=rid, verify_level="minimal")["ok"] is True
    (wt / "notes_new.txt").write_text("two\n", encoding="utf-8")
    res = record_peer_verification(
        rt, repair_id=rid, verifier="reliability_auditor", fingerprint_fn=srs._worktree_fingerprint
    )
    assert res["ok"] is False


# ---------------------------------------------------------------- D4: staged-only changes


def test_staged_only_nexus_change_is_detected_and_verified(tmp_path: Path, monkeypatch: Any) -> None:
    repo, state_dir = _make_stub_repo(tmp_path)
    rt = _make_runtime(repo, state_dir)
    prep = self_repair_prepare(rt, slug="staged", skip_editable_check=True)
    _nexus_fixture(prep)
    wt = Path(prep["worktree_path"])
    _git(wt, "add", "frontend/nexus")
    assert _git(wt, "status", "--porcelain").startswith("A ")
    changed = srs._changed_files_in_worktree(wt, prep["base_sha"])
    assert "frontend/nexus/src/App.tsx" in changed
    calls = _record_commands(monkeypatch)
    ver = self_repair_verify(rt, repair_id=prep["repair_id"], verify_level="minimal")
    assert ver["ok"] is True, ver
    assert [c[0] for c in calls] == ["nexus_tsc", "nexus_test"]


def test_staged_only_worktree_change_triggers_live_overlap_check(tmp_path: Path) -> None:
    repo, state_dir = _make_stub_repo(tmp_path)
    rt = _make_runtime(repo, state_dir)
    prep = self_repair_prepare(rt, slug="stagedoverlap", skip_editable_check=True)
    wt = Path(prep["worktree_path"])
    (wt / "app_mod.py").write_text("VALUE = 'v2'\nCRASH_ON_BOOT = False\n", encoding="utf-8")
    _git(wt, "add", "app_mod.py")
    rid = prep["repair_id"]
    assert self_repair_verify(rt, repair_id=rid, verify_level="minimal")["ok"] is True
    _peer_ok(rt, rid)
    (repo / "app_mod.py").write_text("VALUE = 'owner wip'\nCRASH_ON_BOOT = False\n", encoding="utf-8")
    res = self_repair_apply(rt, repair_id=rid, dry_run=True, spawn_watchdog=False)
    assert res["ok"] is False
    assert "overlap" in res["error"] and "app_mod.py" in res["error"]
    assert (repo / "app_mod.py").read_text(encoding="utf-8") == "VALUE = 'owner wip'\nCRASH_ON_BOOT = False\n"
