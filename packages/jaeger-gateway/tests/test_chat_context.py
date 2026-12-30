from types import SimpleNamespace

from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_loop import AgentLoop
from jaeger_models import OllamaModel, ReplayModel


def test_main_model_history_is_session_scoped_and_paged(tmp_path):
    runtime = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    try:
        session = runtime.store.main_chat_session()["session_id"]
        other = runtime.store.create_session(title="Other")["session_id"]
        runtime.store.append_message(other, "user", "private to other session")
        runtime.store.append_message(session, "user", "first in main")
        for index in range(10):
            runtime.store.append_message(session, "assistant", f"progress {index}")
        runtime.model = ReplayModel([{"content": "ok"}])
        _, future = runtime.coordinator.submit(session, "next task")
        assert future.result(timeout=15)["content"] == "ok"
        contents = [str(row["content"]) for row in runtime.model.calls[0]["messages"]]
        joined_all = "\n".join(contents)
        assert sum(1 for c in contents if "next task" in c) == 1
        assert contents[-1].endswith("next task")
        assert contents.index("first in main") < contents.index("progress 9")
        assert "private to other session" not in joined_all
    finally:
        runtime.close()


def test_history_scales_with_model_window(tmp_path, monkeypatch):
    runtime = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    try:
        model = ReplayModel([])
        rows = [{"role": "assistant", "content": "x" * 1000}] * 400
        def count(window):
            monkeypatch.setattr(model, "profile", lambda _: SimpleNamespace(context_window=window))
            loop = AgentLoop(model=model, tools=runtime.tools)
            return len(loop.select_history("continue", rows))
        assert 0 < count(8192) < count(65536) < len(rows)
    finally:
        runtime.close()


def test_ollama_profile_uses_selected_runner(monkeypatch):
    monkeypatch.setattr("jaeger_models.providers._get_json", lambda *args, **kwargs: {
        "models": [{"name": "other", "context_length": 4096}, {"name": "selected", "context_length": 16384}]
    })
    assert OllamaModel("selected").profile("selected").context_window == 16384


def test_fresh_preserves_task_and_history_without_provider_carryover(tmp_path):
    runtime = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    try:
        store = runtime.store
        sid = store.create_session(title="Keep settings")["session_id"]
        marker = "old-context-72af992"
        store.append_message(sid, "user", marker)
        store.append_message(sid, "assistant", "answer " + marker)
        store.set_active_task(sid, {"task_id": "keep", "domain": "coding_workspace", "workspace": str(tmp_path)})
        store.patch_session_metadata(sid, {
            "preserved_invariants": [marker], "compaction_handoff": marker,
            "rolling_digest": [marker], "selected_model": "keep-model",
        })
        first = store.list_messages(sid, latest=True, limit=50)[0]
        checkpoint = {"message_id": first["id"], "title": marker, "pinned": True}
        store.save_session_checkpoints(sid, checkpoints=[checkpoint], active_project="Keep project")
        task = store.get_active_task(sid)
        runtime.model = ReplayModel([{"content": "ok"}])

        def send(prompt: str) -> str:
            return runtime.coordinator.submit(sid, prompt)[1].result(timeout=15)["content"]

        assert "Fresh session started" in send("/fresh")
        assert not runtime.model.calls
        assert task and store.get_active_task(sid) == task
        assert send("new question") == "ok"
        assert marker not in str(runtime.model.calls[0]["messages"])
        meta = store.get_session(sid)["metadata"]
        saved = store.get_session_checkpoints(sid)
        assert saved["checkpoints"] == [checkpoint]
        assert saved["active_project"] == "Keep project"
        assert meta["selected_model"] == "keep-model"
        assert not meta.get("compaction_handoff") and not meta.get("preserved_invariants")
        assert marker in str(store.list_messages(sid, latest=True, limit=50))
    finally:
        runtime.close()
