"""Exercise the actual RoomLink loop with deterministic provider responses."""
import asyncio
from threading import Event

import pytest
from jaeger_gateway.compat.hermes.phone_api_roomlink import _RoomLinkController
from jaeger_gateway.compat.hermes.phone_api_state import PhoneBridgeState
from jaeger_gateway.compat.hermes.phone_roomlink_runtime import run_jaeger_peer_turn


class Script:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.calls = 0

    def complete(self, messages, **kwargs):
        self.calls += 1
        answer = next(self.responses)
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, dict) else {"content": answer, "tool_calls": []}


def setup_model(monkeypatch, tmp_path, *answers):
    model = Script(*answers)
    monkeypatch.setenv("JAEGER_WORKSPACE", str(tmp_path))
    monkeypatch.setattr("jaeger_models.build_default_model", lambda **kw: model)
    return model


REQUEST = "[Current Turn]\n@jaeger, run the isolated regression tests."


def test_recover_pass_with_real_workspace_tool(tmp_path, monkeypatch):
    (tmp_path / "test_example.py").write_text("import unittest\nclass Case(unittest.TestCase):\n    def test_ok(self): self.assertTrue(True)\n")
    model = setup_model(monkeypatch, tmp_path, "(pass)", {
        "content": "", "tool_calls": [{"id": "t1", "name": "shell", "arguments": {
            "command": "python3 -B -m unittest test_example"}}]}, "Tests passed.")
    reply = run_jaeger_peer_turn(REQUEST, tmp_path)
    assert model.calls == 3 and "Tests passed" in reply


def test_no_work_cannot_claim_success(tmp_path, monkeypatch):
    model = setup_model(monkeypatch, tmp_path, "(pass)", "All tests passed.")
    reply = run_jaeger_peer_turn(REQUEST, tmp_path)
    assert model.calls == 2 and "incomplete" in reply.lower() and "passed" not in reply


def test_never_replay_past_instructions(tmp_path, monkeypatch):
    model = setup_model(monkeypatch, tmp_path, "(pass)")
    assert run_jaeger_peer_turn(REQUEST + "\n[Current Turn]\nAny news?", tmp_path) == "(pass)"
    assert model.calls == 1


def test_loop_exception_never_falls_back_to_tool_free_success(tmp_path, monkeypatch):
    model = setup_model(monkeypatch, tmp_path, RuntimeError("provider stopped"), "Done!")
    with pytest.raises(RuntimeError):
        run_jaeger_peer_turn(REQUEST, tmp_path)
    assert model.calls == 1


def test_cancel_reaches_worker(tmp_path, monkeypatch):
    started, stopped = Event(), Event()

    def worker(*args, **kwargs):
        started.set()
        if kwargs["mailbox"].abort_event.wait(2):
            stopped.set()
        return "late"

    monkeypatch.setattr("jaeger_gateway.compat.hermes.phone_api_roomlink.run_jaeger_peer_turn", worker)

    async def check():
        ctrl = _RoomLinkController(state=PhoneBridgeState(tmp_path), install_id="local", require_auth=None)
        ctrl.runs["r"] = {"status": "running"}
        task = asyncio.create_task(ctrl._run_background_turn("r", "room", REQUEST, []))
        assert await asyncio.to_thread(started.wait, 1)
        task.cancel()
        await task
        assert await asyncio.to_thread(stopped.wait, 1)
        assert ctrl.runs["r"]["status"] == "interrupted"

    asyncio.run(check())


@pytest.mark.asyncio
async def test_http_read_only_stall_recovered_and_persisted(tmp_path, monkeypatch):
    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer
    from jaeger_gateway.compat.hermes.phone_api_roomlink import (
        register_phone_roomlink_routes,
    )
    from jaeger_gateway.compat.hermes.phone_ws_rpc_groups_relay import (
        mint_room_invite_grant,
    )

    state = PhoneBridgeState(tmp_path)
    app = web.Application()
    register_phone_roomlink_routes(app, state=state, install_id="local", require_auth=None)
    grant = mint_room_invite_grant(state, room_id="r", authority_gateway_id="home", member_id="jaeger",
                                   ttl_seconds=300, status_ttl_seconds=600)
    headers = {"Authorization": f"HermesRoom {grant['grant']}", "Idempotency-Key": "only-once"}
    (tmp_path / "test_local.py").write_text(
        "import unittest, pathlib\nclass Case(unittest.TestCase):\n"
        "    def test_ok(self): pathlib.Path('ran').open('a').write('1')\n")
    setup_model(monkeypatch, tmp_path,
                {"tool_calls": [{"name": "read_file", "id": "inspect", "arguments": {"path": "test_local.py"}}]},
                "I stopped at inspection.",
                {"tool_calls": [{"name": "shell", "id": "run", "arguments": {"command": "python3 -m unittest test_local"}}]},
                "Verified.")
    body = {"input": "New messages (oldest first):\n  @hermes: @jaeger, run the isolated tests.",
            "hosted_room_dispatch": {"room_id": "r"}}
    async with TestClient(TestServer(app)) as client:
        response = await client.post("/v1/runs", headers=headers, json=body)
        rid = (await response.json())["run_id"]
        async with asyncio.timeout(10):
            while True:
                result = await (await client.get(f"/v1/runs/{rid}", headers=headers)).json()
                if result["status"] != "running":
                    break
                await asyncio.sleep(0.02)
        assert result["status"] == "completed" and result["tests_passed"], result
        assert result["tool_count"] == 2
        again = await client.post("/v1/runs", headers=headers, json=body)
        assert (await again.json())["replayed"]
    assert (tmp_path / "ran").read_text() == "1"
    assert PhoneBridgeState(tmp_path).get_section("roomlink_runs")[rid]["tests_passed"]


def test_failed_tool_not_replayed(tmp_path, monkeypatch):
    model = setup_model(monkeypatch, tmp_path,
                        {"tool_calls": [{"id": "fail", "name": "read_file", "arguments": {"path": "absent.py"}}]},
                        "I couldn't read the file.")
    reply = run_jaeger_peer_turn(REQUEST, tmp_path)
    assert model.calls == 2 and "incomplete" in reply.lower()


def test_edit_and_rerun_needs_both_receipts():
    from jaeger_gateway.compat.hermes.room_work import RoomWork

    guard = RoomWork("@jaeger, skip further inspection. Implement the regression test and rerun the suite.")
    proof = {"unit_tests_passed": True}
    assert guard.missing({"verification_receipt": proof})
    proof["edited_files"] = ["example.py"]
    assert not guard.missing({"verification_receipt": proof})
    assert not guard.may_continue({"verdict": "complete", "steps": 1, "content": "Approval needed"})
