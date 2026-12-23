"""Integration tests for VirtualPerformer & SafeAvatarGate wired into jaeger-gateway."""

from __future__ import annotations

from types import SimpleNamespace

from jaeger_avatar import SafeAvatarGate, VirtualPerformer
from jaeger_gateway.runtime_modules.avatar_expression_bridge import (
    avatar_perform_tool,
    mirror_living_avatar,
)


class _StubHub:
    def __init__(self) -> None:
        self.events: list[tuple[str, str, dict]] = []

    def publish(self, sid: str, name: str, payload: dict, **_kwargs: object) -> None:
        self.events.append((sid, name, payload))


class _StubLink:
    def __init__(self) -> None:
        self.token = "tok-local"
        self.calls: list[tuple[str, object]] = []

    def feel(self, emotion: str) -> dict[str, object]:
        self.calls.append(("feel", emotion))
        return {"ok": True}

    def stop(self) -> dict[str, object]:
        self.calls.append(("stop", None))
        return {"ok": True}

    def command(self, op: str, value: object = None, ttl_ms: int = 5000) -> dict[str, object]:
        self.calls.append((op, value))
        return {"ok": True}


def _make_runtime() -> SimpleNamespace:
    hub = _StubHub()
    link = _StubLink()
    performer = VirtualPerformer(mode="co_pilot")
    gate = SafeAvatarGate(link, performer)
    store = SimpleNamespace(main_chat_session=lambda: {"session_id": "main"})
    return SimpleNamespace(
        hub=hub,
        store=store,
        avatar_link=link,
        avatar_performer=performer,
        avatar_gate=gate,
    )


def test_gateway_avatar_performer_override_blocks_stale_proposal_and_living_mirror() -> None:
    rt = _make_runtime()

    # Normal emotion works before override
    res = avatar_perform_tool(rt, {"emotion": "joy"})
    assert res["ok"] is True
    mirror_living_avatar(rt, "joy")
    assert ("feel", "joy") in rt.avatar_link.calls

    # Propose speech at gen 0, then human triggers override
    prop = avatar_perform_tool(rt, {"op": "propose", "text": "Hello stream!", "generation": 0})
    assert prop["ok"] is True
    assert prop["requires_approval"] is True

    ov = avatar_perform_tool(rt, {"op": "override", "reason": "escape_key"})
    assert ov["ok"] is True
    assert ov["generation"] == 1
    assert ("stop", None) in rt.avatar_link.calls
    assert any(name == "avatar.override" for _, name, _ in rt.hub.events)

    # Living mirror & direct avatar_perform are blocked while muted
    before_calls = len(rt.avatar_link.calls)
    mirror_living_avatar(rt, "excited")
    assert len(rt.avatar_link.calls) == before_calls

    blocked = avatar_perform_tool(rt, {"emotion": "joy"})
    assert blocked["ok"] is False
    assert blocked["status_code"] == 409

    # Stale proposal from gen 0 returns HTTP 409
    stale = avatar_perform_tool(rt, {"op": "propose", "text": "Stale reply", "generation": 0})
    assert stale["ok"] is False
    assert stale["status_code"] == 409

    # Unconfirmed resume returns HTTP 403
    denied = avatar_perform_tool(rt, {"op": "resume", "human_confirmed": False})
    assert denied["ok"] is False
    assert denied["status_code"] == 403

    # Confirmed resume unlocks fresh cues and Rhubarb coarticulated tracks
    rearmed = avatar_perform_tool(rt, {"op": "resume", "human_confirmed": True})
    assert rearmed["ok"] is True

    track_res = avatar_perform_tool(
        rt,
        {
            "op": "rhubarb_track",
            "generation": 1,
            "cue_id": 5,
            "cues": [
                {"start": 0.0, "end": 0.12, "value": "A"},
                {"start": 0.12, "end": 0.30, "value": "C"},
                {"start": 0.30, "end": 0.48, "value": "G"},
            ],
        },
    )
    assert track_res["ok"] is True
    assert track_res["attached"]["type"] == "expression_attached"
    assert track_res["track"]["metrics"]["closed_frames_preserved"] >= 1


def test_gateway_batch_stop_always_wins_over_coarriving_speak() -> None:
    rt = _make_runtime()
    res = avatar_perform_tool(
        rt,
        {
            "op": "batch",
            "commands": [
                {"op": "speak", "text": "Should never queue"},
                {"op": "stop"},
            ],
        },
    )
    assert res["ok"] is True
    assert res["stop_won"] is True
    assert rt.avatar_performer.muted is True
    assert rt.avatar_performer.state()["queued_count"] == 0
