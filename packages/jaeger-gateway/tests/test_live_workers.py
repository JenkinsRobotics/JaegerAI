"""Live worker controls must be exact, acknowledge real delivery and protect private work."""

import asyncio
from threading import Event

import pytest
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway.auth import GatewayAuthPolicy
from jaeger_gateway.runtime import ModularGatewayRuntime

URL = "/v1/autonomy/subagents"


@pytest.fixture
def team(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("JAEGER_DISABLE_ALL_OPTIONAL_WORKERS", "1")
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    done, applied = Event(), Event()
    messages = []

    class Worker:
        def __init__(self, agent_id):
            self.agent_id = agent_id

        def run_turn(self, task, *, mailbox):
            rt.events.publish(
                "tool.result",
                {
                    "tool": "read_file",
                    "ok": True,
                    "step": 1,
                    "result": "private contents",
                },
                session_id=self.agent_id,
            )
            while not done.wait(0.02):
                for message in mailbox.drain():
                    messages.append((self.agent_id, message.content))
                    message.acknowledge()
                    applied.set()
                    if mailbox.abort_event.is_set():
                        return {"verdict": "cancelled"}
            return {"content": "unverified private summary", "verdict": "complete"}

    rt.subagents._loop_factory = lambda aid, role, profile: Worker(aid)
    try:
        yield rt, done, applied, messages
    finally:
        done.set()
        rt.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "message", ["Check the changed tests.", "Use the first file.", "Pause at review."]
)
async def test_only_selected_live_worker_accepts_steer_once(team, message):
    rt, done, applied, messages = team
    first, other = [
        rt.subagents.spawn("Read", role=role) for role in ("coder", "reviewer")
    ]
    async with TestClient(TestServer(rt.build_app())) as client:
        for surface in ("/v1/desktop/menu", "/v1/awake"):
            state = await (await client.get(surface)).json()
            assert state["running"] == state["running_workers"] == 2
        resp = await client.get(URL + "?view=workbench")
        payload = await resp.json()
        assert "private" not in str(payload)
        assert "inbox" not in payload and "dossiers" not in payload
        record = next(a for a in payload["subagents"] if a["agent_id"] == first)
        assert record["progress"][-1]["tool"] == "read_file"
        assert record["control_revision"] == 0
        path = f"{URL}/{first}/message"
        body = {
            "kind": "steer",
            "message": message,
            "started_at": record["started_at"],
            "control_revision": 0,
        }
        assert (await client.post(path, json={**body, "started_at": 1})).status == 409
        result = await client.post(path, json=body)
        assert result.status == 200
        assert (await result.json())["state"] == "pending"
        assert (await client.post(path, json=body)).status == 409
        assert await asyncio.to_thread(applied.wait, 2)
        assert messages == [(first, message)]
        assert rt.subagents.get_agent(first)["control_state"] == "applied"
        assert rt.subagents.get_agent(other)["status"] == "running"
        assert (
            await client.post(
                path,
                json={**body, "kind": "abort", "message": "", "control_revision": 1},
            )
        ).status == 200
        await asyncio.to_thread(rt.subagents.await_result, first, timeout=2)
        assert rt.subagents.get_agent(first)["status"] == "cancelled"
        assert rt.subagents.get_agent(other)["status"] == "running"
        done.set()
        await asyncio.to_thread(rt.subagents.await_result, other, timeout=2)
        stale = await client.post(
            f"{URL}/{other}/message",
            json={
                **body,
                "started_at": rt.subagents.get_agent(other)["started_at"],
            },
        )
        assert stale.status == 409
        assert rt.mailbox.peek(other) == []
        assert (await (await client.get("/v1/desktop/menu")).json())["running"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("audience", ["guest", "lan"])
async def test_restricted_clients_cannot_read_or_change_others_workers(team, audience):
    rt, _, _, messages = team
    worker = rt.subagents.spawn("private assignment", role="coder")
    auth = GatewayAuthPolicy(
        tokens={"guest": "guest:observer"},
        allow_loopback_unauthenticated=False,
        allow_private_network_unauthenticated=audience == "lan",
    )
    headers = {"Authorization": "Bearer guest"} if audience == "guest" else {}
    async with TestClient(
        TestServer(rt.build_app(auth=auth)), headers=headers
    ) as client:
        for endpoint in (
            URL,
            URL + "?view=workbench",
            "/v1/autonomy/digest",
            "/v1/autonomy/grants",
            "/v1/autonomy/board",
            "/v1/board",
            "/v1/agents/messages",
            "/v1/cognition/briefing",
            "/v1/cognition/state",
            "/v1/reminders",
        ):
            response = await client.get(endpoint)
            assert response.status == 403
            assert "private assignment" not in await response.text()
        response = await client.post(
            f"{URL}/{worker}/message", json={"message": "wrong audience"}
        )
        assert response.status == 403
        assert not messages


@pytest.mark.asyncio
async def test_worker_strict_controls_and_existing_chats(team):
    rt, done, _, messages = team
    from jaeger_gateway.runtime_modules.bot_dm_service import ensure_bot_dm_session

    sid = ensure_bot_dm_session(rt, "coder")
    rt.store.create_session(session_id="original", title="Owner")
    worker = rt.subagents.spawn(
        "internal assignment text", title="Analyze", role="coder"
    )
    rt._subagent_meta[worker] = {
        "origin_session": "original",
        "model_id": "chosen-model",
    }
    async with TestClient(TestServer(rt.build_app())) as client:
        response = await client.get(URL + "?view=workbench")
        assert response.headers["Cache-Control"] == "no-store"
        payload = await response.json()
        assert "internal assignment text" not in str(payload)
        row = payload["subagents"][0]
        assert row["direct_session"] == sid and row["origin_session"] == "original"
        assert row["selected_model"] == "chosen-model"
        path = f"{URL}/{worker}/message"
        base = {
            "started_at": row["started_at"],
            "control_revision": 0,
            "message": "redirect",
            "kind": "steer",
        }
        for patch in (
            {"control_revision": False},
            {"started_at": True},
            {"kind": "cancel"},
            {"other": 1},
            {"message": " "},
            {"message": None},
            {"message": "m" * 4001},
            {"message": []},
            {"kind": "abort"},
        ):
            assert (await client.post(path, json={**base, **patch})).status == 400
        assert not messages
        done.set()
        await asyncio.to_thread(rt.subagents.await_result, worker, timeout=2)
        stale = await client.post(path, json={"message": "Too late"})
        assert stale.status >= 400
        assert not rt.mailbox.peek(worker)
