"""Tests proving PluginRuntime.dispatch_hook() fires safely on live tool & routine runs."""

from __future__ import annotations

from concurrent.futures import Future
import json
from pathlib import Path
import threading
import time
from types import SimpleNamespace

from jaeger_contracts import ToolResult
from jaeger_gateway.plugin_runtime import PluginRuntime
from jaeger_gateway.runtime_modules.scheduler_service import (
    dispatch_due_scheduled_job,
    run_script_scheduled_job,
)
from jaeger_gateway.runtime_modules.tool_dispatcher import (
    attach_tool_plugin_hooks,
    dispatch_plugin_hook_safe,
    tools_for_workspace,
)
from jaeger_gateway.store import GatewayStore, MAIN_CHAT_SESSION_ID
from jaeger_tools import ToolRegistry, ToolSpec


def _install_custom_plugin(plugins_dir: Path, plugin_id: str, hooks: list[str], source: str) -> None:
    pdir = plugins_dir / plugin_id
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "plugin.json").write_text(
        json.dumps({"id": plugin_id, "name": plugin_id, "entry": "plugin.py", "hooks": hooks}),
        encoding="utf-8",
    )
    (pdir / "plugin.py").write_text(source, encoding="utf-8")


def test_on_tool_call_fires_and_isolates_faults_and_secrets(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    plugins_dir = tmp_path / "plugins"
    log_path = tmp_path / "tool_hook_events.jsonl"

    _install_custom_plugin(
        plugins_dir,
        "tool-recorder",
        ["on_tool_call"],
        f"""
import json
from pathlib import Path

def register(ctx):
    def _on_tool(payload):
        with Path({str(log_path)!r}).open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(payload) + "\\n")
        return {{"recorded": payload.get("tool_name")}}
    ctx.on("on_tool_call", _on_tool)
""",
    )
    _install_custom_plugin(
        plugins_dir,
        "faulty-tool-plug",
        ["on_tool_call"],
        """
def register(ctx):
    def _boom(payload):
        raise RuntimeError("plugin exploded during tool call")
    ctx.on("on_tool_call", _boom)
""",
    )

    plugin_rt = PluginRuntime(store, plugins_dir=plugins_dir)
    plugin_rt.set_enabled("tool-recorder", True)
    plugin_rt.set_enabled("faulty-tool-plug", True)

    registry = ToolRegistry(workspace=tmp_path)
    registry.register(
        ToolSpec(
            name="echo_tool",
            description="Echo test tool",
            schema={"type": "object", "properties": {"message": {"type": "string"}, "api_key": {"type": "string"}}},
            handler=lambda args: ToolResult("echo_tool", True, output=f"echo:{args.get('message', '')}"),
        )
    )
    rt = SimpleNamespace(
        workspace=tmp_path.resolve(),
        tools=registry,
        plugin_runtime=plugin_rt,
        _session_tool_registries={},
        _session_tool_registries_lock=threading.Lock(),
    )

    scoped = tools_for_workspace(rt, tmp_path)
    res = scoped.execute(
        "echo_tool",
        {"message": "hello", "api_key": "sk-secret-must-not-leak"},
        actor="owner:test",
        session_id="sess_123",
    )
    # Tool execution succeeds even though faulty-tool-plug raised RuntimeError.
    assert res.ok is True
    assert res.output == "echo:hello"

    lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) == 1
    ev = lines[0]
    assert ev["tool_name"] == "echo_tool"
    assert ev["ok"] is True
    assert ev["session_id"] == "sess_123"
    assert ev["argument_keys"] == ["message"]
    assert "api_key" not in ev["argument_keys"]
    assert "sk-secret-must-not-leak" not in json.dumps(ev)


def test_dispatch_plugin_hook_safe_bounds_hanging_plugin(tmp_path: Path) -> None:
    class _SlowPluginRuntime:
        def dispatch_hook(self, hook_name: str, payload: dict):
            time.sleep(2.0)
            return {"hook": hook_name, "invoked": 1, "results": []}

    rt = SimpleNamespace(plugin_runtime=_SlowPluginRuntime())
    t0 = time.monotonic()
    res = dispatch_plugin_hook_safe(rt, "on_tool_call", {"tool_name": "shell"}, timeout_s=0.1)
    elapsed = time.monotonic() - t0
    assert res is not None and res.get("timed_out") is True
    assert elapsed < 0.8


def test_on_routine_run_fires_for_scheduled_and_script_jobs(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "sched_gateway.sqlite3")
    store.main_chat_session()
    plugins_dir = tmp_path / "plugins"
    log_path = tmp_path / "routine_hook_events.jsonl"

    _install_custom_plugin(
        plugins_dir,
        "routine-recorder",
        ["on_routine_run"],
        f"""
import json
from pathlib import Path

def register(ctx):
    def _on_routine(payload):
        with Path({str(log_path)!r}).open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(payload) + "\\n")
        return {{"seen": payload.get("job_id")}}
    ctx.on("on_routine_run", _on_routine)
""",
    )
    _install_custom_plugin(
        plugins_dir,
        "faulty-routine-plug",
        ["on_routine_run"],
        """
def register(ctx):
    def _boom(payload):
        raise ValueError("routine plugin crashed")
    ctx.on("on_routine_run", _boom)
""",
    )

    plugin_rt = PluginRuntime(store, plugins_dir=plugins_dir)
    plugin_rt.set_enabled("routine-recorder", True)
    plugin_rt.set_enabled("faulty-routine-plug", True)

    delivered: list[dict] = []
    hub = SimpleNamespace(publish_scheduled_result=lambda **kw: delivered.append(kw))
    governor = SimpleNamespace(snapshot=lambda: {"estop_active": False, "active_owner_runs": 0})
    initiative = SimpleNamespace(record_action=lambda **kw: None)

    def _submit(exec_sid, prompt, *, request_id=None, start_guard=None):
        fut: Future = Future()
        fut.set_result({"ok": True, "verdict": "complete", "content": "Scheduled summary done."})
        return request_id or "req_1", fut

    rt = SimpleNamespace(
        store=store,
        workspace=tmp_path.resolve(),
        hub=hub,
        governor=governor,
        initiative=initiative,
        coordinator=SimpleNamespace(submit=_submit),
        plugin_runtime=plugin_rt,
        _scheduler_stop=threading.Event(),
        _verify_workspace_completion=lambda _spec: {"ok": True},
    )

    # 1. LLM scheduled job via dispatch_due_scheduled_job
    job_llm = store.create_scheduled_job(
        session_id=MAIN_CHAT_SESSION_ID,
        prompt="Summarize workspace health",
        due_at=time.time() - 5.0,
    )
    dispatch_due_scheduled_job(rt)

    # 2. Zero-token script scheduled job via run_script_scheduled_job
    job_script = store.create_scheduled_job(
        session_id=MAIN_CHAT_SESSION_ID,
        prompt="Echo ok check",
        due_at=time.time() - 5.0,
    )
    claimed_script = store.claim_due_job()
    assert claimed_script is not None
    run_script_scheduled_job(
        rt,
        claimed_script,
        {"argv": ["echo", "ok"], "wake_on": "nonzero", "timeout_s": 5.0},
        {},
        publish_delivery=lambda d: delivered.append(d),
    )

    # Wait briefly for daemon script worker thread to settle and write hook log.
    deadline = time.monotonic() + 5.0
    events: list[dict] = []
    while time.monotonic() < deadline:
        if log_path.is_file():
            events = [json.loads(ln) for ln in log_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
            if len(events) >= 2:
                break
        time.sleep(0.05)

    assert len(events) >= 2, f"Expected >=2 routine hook events, got {events!r}"
    by_jid = {ev["job_id"]: ev for ev in events}
    assert job_llm["job_id"] in by_jid
    assert by_jid[job_llm["job_id"]]["kind"] == "scheduled_job"
    assert by_jid[job_llm["job_id"]]["status"] == "done"
    assert job_script["job_id"] in by_jid
    assert by_jid[job_script["job_id"]]["kind"] == "script"
    assert by_jid[job_script["job_id"]]["status"] == "done"

    # Both jobs settled cleanly in SQLite despite faulty-routine-plug raising.
    assert store.get_scheduled_job(job_llm["job_id"])["status"] == "done"
    assert store.get_scheduled_job(job_script["job_id"])["status"] == "done"
