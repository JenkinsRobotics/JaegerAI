"""Text about an interactive reply does not send it to a process."""
import json

import pytest
from jaeger_contracts import ToolResult
from jaeger_loop.task_evidence import TaskEvidence

REQUEST = "Run the form interactively and answer 'blue' when asked. Report the final output."


def observe(proof, name, pid="pty_01", *, running=True, ok=True, code=0):
    row = {"pty_id": pid, "running": running, "exit_code": None if running else code, "output": "private data"}
    proof.on_tool_call(None, name, {"pty_id": pid}, lambda *_: ToolResult(name, ok, output=json.dumps(row)))


def test_interaction_needs_delivery_and_completion_on_same_process(tmp_path):
    proof = TaskEvidence(REQUEST, tmp_path)
    observe(proof, "pty_start")
    assert proof.assessment()["verdict"] == "incomplete"
    assert "pty_send" in proof.repair_hint(tmp_path, True, True)
    observe(proof, "pty_send", pid="pty_02", running=False)
    assert proof.assessment()["verdict"] == "incomplete"
    observe(proof, "pty_send")
    assert proof.assessment()["verdict"] == "incomplete"
    observe(proof, "pty_read", running=False)
    assert not proof.assessment().get("error")
    assert "private data" not in str(proof.assessment())


@pytest.mark.parametrize("name,ok,code", [
    ("pty_send", False, 0), ("pty_send", True, 1), ("pty_read", True, 0), ("pty_stop", True, 0),
])
def test_unconfirmed_interaction_never_retries_failed_or_stopped_process(tmp_path, name, ok, code):
    proof = TaskEvidence(REQUEST, tmp_path)
    observe(proof, "pty_start")
    observe(proof, name, running=False, ok=ok, code=code)
    assert proof.assessment()["verdict"] == "incomplete"
    assert not proof.repair_hint(tmp_path, True, True)


@pytest.mark.parametrize("prompt", [
    "Run a local background server and leave it running.",
    "Run the program interactively and wait for me to answer. Report the output.",
    "Explain how to run it interactively and answer the prompts. Report the output.",
    "Run interactively but do not answer the prompts. Report the output.",
])
def test_does_not_turn_observation_or_background_tasks_into_input(tmp_path, prompt):
    proof = TaskEvidence(prompt, tmp_path)
    observe(proof, "pty_start")
    assert not proof.assessment().get("error")
    assert not proof.repair_hint(tmp_path, True, True)


def test_prompt_guidance_once_per_new_exchange_not_every_read(tmp_path):
    proof = TaskEvidence(REQUEST, tmp_path)
    observe(proof, "pty_start")
    assert "pty_send" in proof.interaction.next_hint()
    assert not proof.interaction.next_hint()
    observe(proof, "pty_read")
    assert not proof.interaction.next_hint()
    observe(proof, "pty_send")
    assert "pty_send" in proof.interaction.next_hint()
    observe(proof, "pty_send", running=False)
    assert not proof.interaction.next_hint()
