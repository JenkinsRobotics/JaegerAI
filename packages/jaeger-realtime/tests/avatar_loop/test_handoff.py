"""Acceptance tests for Avatar Home task handoff while speaking and work.* state mapping."""

from __future__ import annotations

import json

from jaeger_realtime.avatar_loop import (
    AvatarHandoffTracker,
    AvatarLoopRuntime,
    AvatarTtsVisemeSynthesizer,
    AvatarTurnModel,
)


def test_avatar_handoff_submits_task_keeps_speaking_and_tracks_work_events() -> None:
    submitted: list[tuple[str, str, dict]] = []
    emitted: list[tuple[str, dict]] = []

    def fake_submit(session_id: str, prompt: str, metadata: dict) -> dict:
        submitted.append((session_id, prompt, metadata))
        return {"run_id": "run-42", "assignment_id": "asgn-7", "status": "started"}

    def fake_discover() -> tuple[list[str], str]:
        return ["Qwen3-4B-Instruct-2507-4bit"], "ok"

    def fake_complete(_mid: str, _msgs: list[dict[str, str]], _max_tokens: int) -> str:
        return json.dumps({
            "reply": "On it! I'll run the test suite while we keep chatting.",
            "emotion": "focused",
            "gaze": "working_down",
            "handoff": True,
            "handoff_task": "Run the test suite and report any failures",
        })

    def fake_tts(_text: str, _voice: str):
        yield {"pcm16": b"\x10\x00" * 480, "sample_rate": 24000, "phonemes": "ma", "pred_dur": [3, 1, 2, 1]}

    handoff = AvatarHandoffTracker(
        submit_run_fn=fake_submit,
        on_event=lambda t, p: emitted.append((t, p)),
    )
    runtime = AvatarLoopRuntime(
        loop_id="avloop-test",
        session_id="sess-lead-1",
        turn_model=AvatarTurnModel(discover_fn=fake_discover, completion_fn=fake_complete),
        tts=AvatarTtsVisemeSynthesizer(synthesize_fn=fake_tts),
        handoff=handoff,
        on_event=lambda t, p: emitted.append((t, p)),
    )

    audio_chunks = []
    decision = runtime.run_text_turn("Please run the test suite", on_audio_chunk=audio_chunks.append)
    assert decision.should_handoff is True
    assert len(submitted) == 1
    assert submitted[0][0] == "sess-lead-1"
    assert len(audio_chunks) == 1
    # After finishing speech with active handed-off run, avatar transitions to working.
    assert runtime.state == "working"

    # Dispatcher work.* events drive state and avatar.handoff events.
    assert runtime.handle_work_event("work.run.updated", {"run_id": "run-42", "status": "waiting_approval"}) == "working"
    assert runtime.handle_work_event("work.tool.started", {"run_id": "run-42", "tool": "pytest"}) == "working"
    assert runtime.handle_work_event("work.step.changed", {"run_id": "run-42", "step": "verify"}) == "working"
    assert runtime.handle_work_event("work.receipt.recorded", {"run_id": "run-42", "receipt_id": "rcpt-1"}) == "working"
    assert runtime.handoff.last_receipt == {"run_id": "run-42", "receipt_id": "rcpt-1"}

    # Finishing the run leaves working -> listening.
    assert runtime.handle_work_event("work.run.finished", {"run_id": "run-42", "status": "completed"}) == "listening"
    assert runtime.handoff.has_active_work is False

    handoff_events = [p for t, p in emitted if t == "avatar.handoff"]
    assert any(e["status"] == "waiting_approval" for e in handoff_events)
    assert any(e["status"] == "progress" for e in handoff_events)
    assert any(e["status"] == "evidence" for e in handoff_events)
    assert any(e["status"] == "completed" for e in handoff_events)
