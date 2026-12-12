import threading
import time

from jaeger_gateway import ModularGatewayRuntime
from jaeger_models import CallableModel, ReplayModel


def test_dispatcher_assignment_is_visible_in_specialist_chat(tmp_path):
    (tmp_path / "workspace").mkdir()
    runtime = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path / "workspace")
    started = threading.Event()
    finish = threading.Event()

    def respond(_messages, _options):
        started.set()
        assert finish.wait(10), "worker never received permission to finish"
        return {"content": "Review complete."}

    worker = CallableModel("local/dispatcher-test", respond)
    runtime._background_model = lambda **_: worker
    runtime.model = ReplayModel([
        {"content": "", "tool_calls": [{
            "id": "dispatch-coder", "name": "coordinate_bots", "arguments": {
                "bot_ids": ["coder"], "message": "Review the release checklist", "consult": True,
            },
        }]},
        {"content": "I asked Coder to review it."},
    ])
    try:
        session = runtime.store.main_chat_session()["session_id"]
        generation = runtime.hub.open_generation(session, request_id="main-chat-dispatch")
        result = runtime._execute_turn(session, "Ask Coder to review the release checklist", generation, runtime.hub)
        assert started.wait(10), result
        coder = next(bot for bot in runtime.list_bots_status()["bots"] if bot["bot_id"] == "coder")
        assert coder["presence"] == "working"
        messages = runtime.get_bot_messages("coder")["messages"]
        assert [item["content"] for item in messages] == [
            "Dispatcher: Review the release checklist",
        ]
        bot_events = runtime.hub._stream.read_since("sess_bot_coder", after_seq=0)  # noqa: SLF001
        assert any(
            e.event_type == "bot.dm" and e.payload.get("status") == "running"
            for e in bot_events
        )
        finish.set()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            messages = runtime.get_bot_messages("coder")["messages"]
            coder = next(bot for bot in runtime.list_bots_status()["bots"] if bot["bot_id"] == "coder")
            if coder["presence"] == "idle" and messages[-1]["content"] == "Review complete.":
                break
            time.sleep(0.02)
        assert coder["presence"] == "idle"
        assert messages[-1]["content"] == "Review complete."
    finally:
        finish.set()
        runtime.close()
