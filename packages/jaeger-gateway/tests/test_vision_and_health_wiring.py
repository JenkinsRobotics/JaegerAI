"""Regression tests for vision fallback, Seatbelt subagent scratch roots, subsystem health, and archived session search."""

from __future__ import annotations

import base64
import os
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

import pytest

from jaeger_contracts import SandboxProfile
from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_gateway.runtime_modules.subsystem_supervisor import SubsystemSpec, SubsystemSupervisor
from jaeger_gateway.runtime_modules.vision_inference_service import (
    inspect_saved_image,
    vision_model_candidates,
)
from jaeger_models.router import ReplayModel


def test_subsystem_supervisor_reports_running_healthy_and_disabled_or_crashed_unhealthy() -> None:
    sup = SubsystemSupervisor()
    sup.register(SubsystemSpec(name="embodiment", enabled=False, start_fn=lambda: None))
    sup.register(SubsystemSpec(name="autonomy", enabled=True, start_fn=lambda: None))
    sup.register(SubsystemSpec(name="broken", enabled=True, start_fn=lambda: (_ for _ in ()).throw(RuntimeError("boom"))))
    sup.start_all_nonblocking()
    sup.wait_settled(timeout_s=2.0)
    try:
        snap = sup.detailed_status()
        assert snap["embodiment"]["state"] == "disabled"
        assert snap["embodiment"]["healthy"] is False
        assert snap["autonomy"]["state"] == "running"
        assert snap["autonomy"]["healthy"] is True
        assert snap["broken"]["state"] == "crashed"
        assert snap["broken"]["healthy"] is False
    finally:
        sup.stop_all()


def test_vision_skips_text_only_omlx_and_falls_back_to_cloud_primary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    img = ws / "sample.png"
    # Minimal valid 1x1 PNG
    img.write_bytes(
        base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
        )
    )
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=ws, portable_core=True)
    try:
        rt.routing.update(
            primary="codex:gpt-6.3-astra",
            vision="omlx:Qwen3-4B-Instruct-2507-4bit",
        )
        cands = vision_model_candidates(rt)
        assert "omlx:Qwen3-4B-Instruct-2507-4bit" not in cands
        assert cands[-1] == "codex:gpt-6.3-astra"

        # Simulate Ollama unreachable on 127.0.0.1:11434 and verify cloud fallback answers
        import jaeger_gateway.runtime_modules.vision_inference_service as vis_mod

        def _fail_urlopen(*_a: Any, **_kw: Any) -> Any:
            raise OSError("Connection refused")

        seen_calls: list[dict[str, Any]] = []

        class _CloudVisionStub:
            model_id = "codex:gpt-6.3-astra"
            name = "codex:gpt-6.3-astra"

            def complete(self, messages: Sequence[Mapping[str, Any]], **kwargs: Any) -> Mapping[str, Any]:
                seen_calls.append({"messages": list(messages), "kwargs": dict(kwargs)})
                return {"content": "Verified 1x1 test PNG via cloud multimodal fallback."}

        monkeypatch.setattr(vis_mod, "urlopen", _fail_urlopen)
        monkeypatch.setattr(
            "jaeger_gateway.runtime_modules.turn_model_router.build_runtime_model",
            lambda _rt, model="": _CloudVisionStub(),
        )
        res = inspect_saved_image(rt, path=str(img), prompt="Describe this PNG.")
        assert res["ok"] is True
        assert res["model"] == "codex:gpt-6.3-astra"
        assert "cloud multimodal fallback" in res["observation"]
        assert seen_calls and isinstance(seen_calls[0]["messages"][0]["content"], list)

        # Verify Codex Responses API payload builder translates OpenAI multimodal content to input_text + input_image
        from jaeger_models.codex_oauth import build_codex_responses_body

        payload = build_codex_responses_body("gpt-6.3-astra", seen_calls[0]["messages"])
        user_content = payload["input"][0]["content"]
        assert isinstance(user_content, list)
        assert user_content[0]["type"] == "input_text"
        assert user_content[1]["type"] == "input_image"
        assert user_content[1]["image_url"].startswith("data:image/png;base64,")
    finally:
        rt.close()


def test_session_search_includes_archived_conversations_with_status(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=ws, portable_core=True)
    try:
        sess = rt.store.create_session(title="Old Hardware Talk")
        sid = sess["session_id"]
        rt.store.append_message(sid, "user", "Let us mount the K2SO gimbal on the Mac Studio pedestal.")
        rt.store.set_session_status(sid, "archived")

        with_arch = rt.store.search_messages("pedestal", include_archived=True)
        assert any(r["session_id"] == sid and r["session_status"] == "archived" for r in with_arch)

        without_arch = rt.store.search_messages("pedestal", include_archived=False)
        assert not any(r["session_id"] == sid for r in without_arch)
    finally:
        rt.close()


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS Seatbelt test")
def test_subagent_seatbelt_allows_own_scratch_and_worktree_writes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    cache_dir = tmp_path / "cache"
    extra_wt = tmp_path / "wt"
    extra_wt.mkdir()
    monkeypatch.setenv("JAEGER_CACHE_DIR", str(cache_dir))

    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=ws, portable_core=False)
    try:
        scratch_dir = (cache_dir / "agent-workspaces" / "reliability_auditor").resolve()
        replay = ReplayModel([{"content": "ok", "tool_calls": []}])
        rt._background_model = lambda *, is_autonomous=False, routing_snapshot=None: replay  # type: ignore[method-assign]
        profile = SandboxProfile(workspace=ws, writable_roots=(extra_wt,), read_only_default=False)
        loop = rt._build_subagent_loop("sub_auditor_1", "reliability_auditor", profile, is_autonomous=True)
        child_tools = loop._tools

        # 1. Subagent shell can mktemp and write into its own scratch_dir
        res_scratch = child_tools.execute(
            "shell",
            {"command": f"f=$(mktemp) && echo scratch_ok > \"$f\" && echo direct_ok > {scratch_dir}/probe.txt && cat {scratch_dir}/probe.txt"},
        )
        assert res_scratch.ok, f"Expected scratch write to succeed under Seatbelt: {res_scratch.error}"
        assert "direct_ok" in (res_scratch.output or "")

        # 2. Subagent shell can run with cwd inside granted worktree root
        res_wt = child_tools.execute(
            "shell",
            {"cwd": str(extra_wt), "command": "echo wt_ok > wt_probe.txt && cat wt_probe.txt"},
        )
        assert res_wt.ok, f"Expected worktree write to succeed under Seatbelt: {res_wt.error}"
        assert "wt_ok" in (res_wt.output or "")

        # 3. Subagent write_file can write into scratch_dir too
        res_wf = child_tools.execute(
            "write_file",
            {"path": str(scratch_dir / "note.md"), "content": "verified\n"},
        )
        assert res_wf.ok, f"write_file to scratch_dir failed: {res_wf.error}"
        assert (scratch_dir / "note.md").read_text(encoding="utf-8") == "verified\n"
    finally:
        rt.close()
