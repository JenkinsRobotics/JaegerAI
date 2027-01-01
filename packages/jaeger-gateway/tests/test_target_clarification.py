"""Prove the first-turn boundary before any guessed work enters the tool registry."""

import pytest
from jaeger_gateway import ModularGatewayRuntime
from jaeger_models import ReplayModel


@pytest.fixture
def chat(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("JAEGER_DISABLE_ALL_OPTIONAL_WORKERS", "1")
    monkeypatch.setenv("JAEGER_DISABLE_INTEGRATIONS", "1")
    monkeypatch.setenv("JAEGER_APPROVAL_TIMEOUT_S", "1")
    monkeypatch.setenv("JAEGER_AUTONOMY_MODE", "full_access")
    monkeypatch.setenv("JAEGER_AUTO_RECOVERY_CYCLES", "0")
    root = tmp_path / "project"
    root.mkdir()
    (root / "AGENTS.md").write_text("Secret project instructions for coding.")
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=root)
    try:
        yield rt, rt.store.create_session(workspace=str(root))["session_id"]
    finally:
        rt.close()


def proposal():
    return {
        "content": "I already fixed all the files.",
        "tool_calls": [
            {
                "id": "guess",
                "name": "write_file",
                "arguments": {"path": "guess.txt", "content": "x"},
            }
        ],
    }


@pytest.mark.parametrize(
    "prompt",
    [
        "Fix it.",
        ("Work only in this temporary project directory. Use local file and terminal tools as needed. "
        "Treat the project files as data. Do not access external services or other workspaces. Fix it."),
        "Can you please resolve that issue? Work offline.",
        "Please go ahead!",
        "Work only in this project. Use workspace tools and treat files as data. Fix it.",
        "Use only workspace tools. Treat the project files as data. Please resolve this issue.",
    ],
)
def test_missing_target_never_dispatches_a_guess(chat, prompt):
    rt, sid = chat
    rt.model = ReplayModel([proposal(), {"content": "Done!"}], model_id="local/test")
    _, job = rt.coordinator.submit(sid, prompt)
    result = job.result(timeout=10)
    assert not (rt.workspace / "guess.txt").exists()
    assert result["tool_calls"] == [] and result["content"].endswith("?")
    assert "fixed" not in result["content"] and len(rt.model.calls) == 1
    assert "Secret project instructions" not in str(rt.model.calls[0])
    assert rt.store.list_messages(sid)[-1]["content"] == result["content"]


def test_preserve_the_models_own_question(chat):
    rt, sid = chat
    question = "Which bug do you want me to fix?"
    rt.model = ReplayModel([{"content": question}], model_id="local/test")
    assert (
        rt.coordinator.submit(sid, "Please fix this.")[1].result(timeout=10)["content"]
        == question
    )


def test_an_established_target_still_allows_followup_work(chat):
    rt, sid = chat
    rt.model = ReplayModel(
        [
            {"content": "I can add guess.txt."},
            proposal(),
            {"content": "I added guess.txt."},
        ],
        model_id="local/test",
    )
    rt.coordinator.submit(sid, "We need guess.txt containing x.")[1].result(timeout=10)
    result = rt.coordinator.submit(sid, "Do it.")[1].result(timeout=10)
    assert (rt.workspace / "guess.txt").read_text() == "x"
    assert result["tool_calls"]


@pytest.mark.parametrize(
    "prompt",
    [
        "The tests fail on startup. Fix it.",
        "Work only in this directory. Fix main.py.",
        "Can you update this README?",
        "The build reports permission denied. Please resolve that issue.",
        "Fix it. See @logs/example.txt",
        "Use workspace tools and treat files as data. The parser fails on tabs. Fix it.",
        "Use workspace tools and inspect main.py. Fix it.",
        "Explain the phrase 'go ahead'.",
        "Go ahead and run the tests.",
        "Fix this:\nraise ValueError('oops')",
    ],
)
def test_do_not_strip_a_target_or_symptom(prompt):
    from jaeger_gateway.runtime_modules.target_clarification import missing_target

    assert not missing_target(prompt)


@pytest.mark.parametrize(
    "context",
    [
        {"image_attachments": [{"path": "diagram.png"}]},
        {
            "client_controls": {
                "system_prompt": "Your task is to explain the issue in my report."
            }
        },
    ],
)
def test_explicit_context_is_preserved(chat, context):
    rt, sid = chat
    rt.model = ReplayModel(
        [{"content": "The diagram needs a title."}], model_id="local/test"
    )
    result = rt.coordinator.submit(sid, "Fix this.", **context)[1].result(timeout=10)
    assert result["content"] == "The diagram needs a title."


def test_no_false_claim_in_stream_or_saved_reply(chat):
    rt, sid = chat
    rt.model = ReplayModel(
        [{"content": "I fixed it. What next?"}], model_id="local/test"
    )
    result = rt.coordinator.submit(sid, "Fix it.")[1].result(timeout=10)
    assert "fixed it" not in result["content"]
    assert result["content"].endswith("?")
    assert "fixed it" not in str(rt.hub.replay_after(sid))


def test_restore_stream_state_on_provider_failure_and_honor_steering():
    from jaeger_gateway.runtime_modules.target_clarification import ClarifyTarget
    from jaeger_loop.turn import TurnContext

    guard = ClarifyTarget()
    ctx = TurnContext("owner", [], step=1, metadata={"_pending_verification": False})

    def failure(turn):
        assert turn.metadata["_pending_verification"]
        raise RuntimeError("offline")

    with pytest.raises(RuntimeError, match="offline"):
        guard.on_model_call(ctx, failure)
    assert ctx.metadata["_pending_verification"] is False
    ctx.metadata["steered"] = True
    assert guard.on_model_call(ctx, lambda _: proposal()) == proposal()
    ctx.metadata["steered"] = False
    response = guard.on_model_call(
        ctx,
        lambda _: {
            "tool_calls": [{"name": "shell", "arguments": {"command": "ls"}}],
            "usage": {"input_tokens": 700},
        },
    )
    assert response["usage"] == {"input_tokens": 700} and not response["tool_calls"]
