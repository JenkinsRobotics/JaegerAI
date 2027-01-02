"""Stateless provider input must remain distinct from durable evidence."""

from jaeger_loop.loop import AgentLoop
from jaeger_models.router import ReplayModel
from jaeger_tools import ToolRegistry


def test_resume_projects_old_prose_only(tmp_path):
    history = [{"role": "user", "content": "Do not send anything."},
               {"role": "assistant", "content": "old" * 5000},
               {"role": "assistant", "content": "recent" * 600}]
    for route, prompt, shortened in [
        ("agy-gemini:gemini-4-neon", "Resume the work", True),
        ("agy-gemini:gemini-4-neon", "Quote the first reply", False),
        ("codex:gpt-6.3-astra", "Resume the work", False),
    ]:
        model = ReplayModel([{"content": "Ready."}], model_id=route)
        model.model_id = route
        loop = AgentLoop(model=model, workspace=tmp_path, tools=ToolRegistry(workspace=tmp_path))
        result = loop.run_turn(prompt, history=history)
        sent = model.calls[0]["messages"]
        assert ("shortened for resume" in sent[2]["content"]) is shortened
        assert sent[1] == history[0] and sent[3] == history[2]
        assert result["messages"][2]["content"] == "old" * 5000


def test_old_results_retained_but_latest_full_batch_stays_visible(tmp_path):
    from jaeger_loop.loop_helpers import subscription_context
    from jaeger_loop.turn import TurnContext
    from jaeger_memory.store import SqliteStateMemory

    model = ReplayModel([])
    model.model_id = "agy-gemini:gemini-4-neon"
    loop = AgentLoop(model=model, workspace=tmp_path, tools=ToolRegistry(workspace=tmp_path),
                     memory=SqliteStateMemory(tmp_path), session_id="alice")
    records = []
    for batch in range(2):
        records.append({"role": "assistant", "tool_calls": [{"name": "read_file"}]})
        records.extend({"role": "tool", "name": "read_file", "content": str(i) * 6000}
                       for i in range(batch * 2, batch * 2 + 2))
    ctx = TurnContext("alice", records)
    sent = subscription_context(loop, ctx)
    assert sent[3:] == records[3:]
    assert len(sent[1]["content"]) < 1600 and "Full output:" in sent[1]["content"]
    assert len(records[1]["content"]) == 6000
    name = sent[1]["content"].split("Full output: ")[1].split("]")[0]
    assert next(tmp_path.rglob(name)).read_text() == records[1]["content"]


def test_single_large_read_and_cancelled_retry(tmp_path):
    from jaeger_loop.loop_helpers import subscription_context
    from jaeger_loop.turn import TurnContext
    from jaeger_memory.store import SqliteStateMemory

    model = ReplayModel([])
    model.model_id = "agy-gemini:gemini-4-neon"
    loop = AgentLoop(model=model, workspace=tmp_path, tools=ToolRegistry(workspace=tmp_path),
                     memory=SqliteStateMemory(tmp_path), session_id="retry")
    user = {"role": "user", "content": "Fix the fixture"}
    cancelled = {"role": "assistant", "content": "Aborted: Stopped by owner"}
    call = {"role": "assistant", "tool_calls": [{"name": "read_file"}]}
    result = {"role": "tool", "name": "read_file", "content": "source" * 1300}
    records = [user, cancelled, dict(user), call, result, call, {"role": "tool", "content": "ok"}]
    sent = subscription_context(loop, TurnContext("retry", records))
    assert sent[:2] == [user, call] and "Full output:" in sent[2]["content"]
    assert sent[-2:] == records[-2:] and len(records[4]["content"]) == 7800
    for replacement in [dict(cancelled, tool_calls=[{}]), dict(cancelled, content="Edited foo")]:
        history = [user, replacement, user]
        assert subscription_context(loop, TurnContext("retry", history)) == history
