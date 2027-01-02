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
