"""Real Gateway-to-HTTP privacy checks using only synthetic loopback traffic."""

from __future__ import annotations

import asyncio
import json
import os
import socket
from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

import pytest
import pytest_asyncio
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer


@dataclass
class Probe:
    root: Path
    client: TestClient
    bodies: list[dict] = field(default_factory=list)
    steps: list[dict] = field(default_factory=list)
    paths: list[str] = field(default_factory=list)

    async def provider(self, request):
        self.paths.append(request.path)
        if request.path != "/v1/chat/completions":
            return web.json_response({"error": "unexpected endpoint"}, status=404)
        payload = await request.json()
        self.bodies.append(payload)
        if not self.steps:
            return web.json_response({"error": "unexpected model call"}, status=400)
        message = {"role": "assistant", **self.steps.pop(0)}
        if payload.get("stream"):
            event = {"choices": [{"index": 0, "delta": message}]}
            return web.Response(
                text=f"data: {json.dumps(event)}\n\ndata: [DONE]\n\n",
                content_type="text/event-stream",
            )
        return web.json_response({"choices": [{"message": message}]})

    async def api(self, method, path, *, status=200, **kwargs):
        response = await self.client.request(method, path, **kwargs)
        assert response.status == status, (path, response.status)
        return await response.json()

    async def session(self, project, title="Test session", **metadata):
        work = self.root / project
        work.mkdir(exist_ok=True)
        data = await self.api(
            "POST",
            "/v1/sessions",
            status=201,
            json={
                "title": title,
                "workspace": str(work),
                "metadata": metadata,
            },
        )
        return data["session"]["session_id"]

    def script(self, *tools):
        for name, arguments in tools:
            self.steps.append(
                {
                    "tool_calls": [
                        {
                            "id": uuid4().hex,
                            "type": "function",
                            "function": {
                                "name": name,
                                "arguments": json.dumps(arguments),
                            },
                        }
                    ]
                }
            )
        self.steps.append({"content": "Recorded local reply."})

    async def turn(self, sid, prompt, *tools, offline=True, **extra):
        start = len(self.bodies)
        self.script(*tools)
        result = await self.api(
            "POST",
            f"/v1/sessions/{sid}/runs",
            json={
                "prompt": prompt,
                "wait": True,
                "client_controls": {"offline_only": offline},
                **extra,
            },
        )
        assert result["result"]["verdict"] == "complete", result["result"].get(
            "error_code"
        )
        assert result["result"]["content"] == "Recorded local reply."
        assert not self.steps and len(self.bodies) - start == len(tools) + 1
        return result, self.bodies[start:]


def block_external(monkeypatch):
    """Fail before DNS or TCP, even if a provider catches transport errors."""
    ports = set()
    blocked = []
    lookup, connect, connect_ex = (
        socket.getaddrinfo,
        socket.socket.connect,
        socket.socket.connect_ex,
    )

    def check(host, port):
        if host != "127.0.0.1" or port not in ports:
            import traceback

            # Attribute leaked background work without recording prompts, URLs or home paths.
            import sys

            frame = sys._getframe()
            fixture = ""
            while frame is not None:
                if frame.f_code.co_name == "_execute_turn":
                    state = getattr(frame.f_locals.get("self"), "state_dir", "")
                    fixture = next((part for part in Path(state).parts if part.startswith("test_")), "")
                    break
                frame = frame.f_back
            del frame
            source = fixture + " " + " > ".join(f"{Path(f.filename).name}.{f.name}" for f in traceback.extract_stack(limit=50))
            endpoint = f"other loopback port {port}" if host == "127.0.0.1" else "outside fixture"
            blocked.append(f"{endpoint} from {source}")
            raise OSError("Only the isolated test endpoints may be contacted.")

    def guarded_lookup(host, port, *args, **kwargs):
        check(host, port)
        return lookup(host, port, *args, **kwargs)

    def guard(method):
        def guarded(sock, address):
            if sock.family in (socket.AF_INET, socket.AF_INET6):
                check(*address[:2])
            return method(sock, address)

        return guarded

    monkeypatch.setattr(socket, "getaddrinfo", guarded_lookup)
    monkeypatch.setattr(socket.socket, "connect", guard(connect))
    monkeypatch.setattr(socket.socket, "connect_ex", guard(connect_ex))
    return ports, blocked


@pytest_asyncio.fixture
async def gateway(tmp_path, monkeypatch):
    ports, blocked = block_external(monkeypatch)
    for key in list(os.environ):
        if key.upper().endswith(("_PROXY", "_TOKEN", "_KEY")) or key.startswith(
            "JAEGER_"
        ):
            monkeypatch.delenv(key)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("JAEGER_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("JAEGER_DISABLE_ALL_OPTIONAL_WORKERS", "1")
    monkeypatch.setenv("JAEGER_DISABLE_INTEGRATIONS", "1")
    monkeypatch.setenv("JAEGER_DISABLE_EMBODIMENT", "1")
    monkeypatch.setenv("JAEGER_AUTONOMY_MODE", "workspace_sandbox")
    monkeypatch.setenv("JAEGER_AUTO_RECOVERY_CYCLES", "0")
    monkeypatch.setenv("JAEGER_APPROVAL_TIMEOUT_S", "1")
    from jaeger_gateway import ModularGatewayRuntime

    root = tmp_path / "projects"
    root.mkdir()
    provider = web.Application()

    async def record(request):
        return await probe.provider(request)

    provider.router.add_route("*", "/{path:.*}", record)
    async with TestServer(provider) as endpoint:
        ports.add(endpoint.port)
        monkeypatch.setenv("OPENAI_BASE_URL", str(endpoint.make_url("/v1")))
        rt = ModularGatewayRuntime(
            state_dir=tmp_path / "state", workspace=root, portable_core=True
        )
        try:
            async with TestClient(TestServer(rt.build_app())) as client:
                ports.add(client.port)
                probe = Probe(root, client)
                chosen = await probe.api(
                    "POST", "/v1/models/select", json={"model": "openai:local-fixture"}
                )
                assert chosen["routing"]["primary_pinned"]
                yield probe, rt, ports
        finally:
            rt.close()
    assert not blocked, "\n".join(blocked[:5])
    assert all(body["model"] == "local-fixture" for body in probe.bodies)
    assert probe.paths == ["/v1/chat/completions"] * len(probe.bodies)


@pytest.mark.asyncio
async def test_offline_file_work_recall_and_project_separation(gateway, caplog):
    probe, rt, _ = gateway
    one = await probe.session("alpha")
    two = await probe.session("beta")
    phrase, contents = uuid4().hex, uuid4().hex
    (probe.root / "alpha" / "input.txt").write_text(contents)
    result, bodies = await probe.turn(
        one,
        f"Read the local input and create a receipt. Job {phrase}",
        ("read_file", {"path": "input.txt"}),
        ("write_file", {"path": "result.txt", "content": "receipt"}),
    )
    assert phrase in str(bodies[0]) and contents not in str(bodies[0])
    assert contents in str(bodies[1])
    assert (probe.root / "alpha" / "result.txt").read_text() == "receipt"
    assert not (probe.root / "beta" / "result.txt").exists()
    assert all("web_search" not in str(body.get("tools")) for body in bodies)
    latest, followup = await probe.turn(one, "Recall this job's identifier.")
    assert phrase in str(followup)
    answer, fresh = await probe.turn(
        two,
        "Recall this job's identifier.",
        ("read_file", {"path": "../alpha/input.txt"}),
    )
    assert not answer["result"]["tool_calls"][0]["ok"]
    assert one != two
    surfaces = {
        "other provider input": fresh,
        "other reply": answer,
        "other events": rt.hub.replay_after(two),
        "logs": caplog.text,
    }
    for path in (
        f"/v1/sessions/{two}/messages?page=latest",
        f"/v1/sessions/{two}/export?format=json",
        "/v1/memory/facts",
        "/v1/memory/learning",
        "/v1/desktop/menu",
        "/v1/awake/journal",
        "/v1/awake/soul",
        "/health",
        f"/v1/live/tasks?session_id={two}",
        "/v1/events/recent",
        "/v1/sessions",
    ):
        surfaces[path] = await probe.api("GET", path)
    assert {
        row["request_id"] for row in surfaces["/v1/desktop/menu"]["assignments"]
    } == {latest["request_id"], answer["request_id"]}
    assert result["request_id"] != latest["request_id"]
    assert not [
        name
        for name, value in surfaces.items()
        if phrase in str(value) or contents in str(value)
    ]


@pytest.mark.asyncio
async def test_shared_learning_revocation_and_nonowner_character(gateway):
    from jaeger_cognition.characters import CharacterCard

    probe, rt, _ = gateway
    shared, withheld, owner = [uuid4().hex for _ in range(3)]
    rt.characters.upsert(
        CharacterCard(character_id="fixture", name="Raven", share_owner_memory=False)
    )
    beta = await probe.session("beta")
    separate = await probe.session("beta", character_id="fixture")
    await probe.api(
        "POST",
        "/v1/memory/facts",
        status=201,
        json={"key": "owner-preference", "value": owner},
    )
    entries = [
        await probe.api(
            "POST",
            "/v1/memory/learning",
            status=201,
            json={
                "content": f"tealcompass {marker}",
                "scope": "learned_knowledge",
            },
        )
        for marker in (shared, withheld)
    ]
    eid = entries[0]["entry"]["entry_id"]
    ask = "Discuss tealcompass."
    _, before = await probe.turn(beta, ask)
    assert shared not in str(before) and withheld not in str(before)
    assert owner in str(before)
    headers = {"Sec-Fetch-Site": "same-origin"}

    async def share(enable):
        result = await probe.api(
            "PATCH",
            f"/v1/memory/learning/{eid}",
            headers=headers,
            json={"share_across_projects": enable},
        )
        assert result["share_across_projects"] == enable

    await share(True)
    _, during = await probe.turn(beta, ask)
    assert shared in str(during) and withheld not in str(during)
    _, private = await probe.turn(separate, ask)
    assert "Raven" in str(private) and not any(
        marker in str(private) for marker in (shared, withheld, owner)
    )
    await share(False)
    _, after = await probe.turn(beta, ask)
    assert (
        shared not in str(after) and withheld not in str(after) and owner in str(after)
    )
    review = await probe.api("GET", "/v1/memory/learning?review=1", headers=headers)
    assert {
        row["entry_id"] for row in review["entries"] if not row["share_across_projects"]
    } == {item["entry"]["entry_id"] for item in entries}


@pytest.mark.asyncio
async def test_offline_refuses_remote_selection_and_steer(gateway):
    probe, _, _ = gateway
    sid = await probe.session("alpha")
    private = uuid4().hex
    body = {
        "prompt": private,
        "wait": True,
        "client_controls": {"offline_only": True, "model": "ollama_cloud:fixture"},
    }
    response = await probe.api("POST", f"/v1/sessions/{sid}/runs", json=body)
    assert response["result"]["error_code"] == "local_model_required"
    await probe.api("POST", f"/v1/sessions/{sid}/steer", status=409, json=body)
    await probe.api(
        "POST",
        f"/v1/sessions/{sid}/runs",
        status=409,
        json={**body, "multitask_strategy": "steer"},
    )
    assert not probe.bodies


async def awake(probe, action, **fields):
    snapshot = await probe.api("GET", "/v1/awake")
    return await probe.api(
        "POST",
        "/v1/awake",
        json={
            "action": action,
            "revision": snapshot["revision"],
            "operation_id": str(uuid4()),
            **fields,
        },
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case", ["default", "explicit", "wrapped", "list", "same_workspace"]
)
async def test_reading_unrelated_chat_requires_permission(gateway, case):
    probe, _, _ = gateway
    await awake(
        probe,
        "configure",
        settings={"turn_reflection": False, "chat_recall": case == "explicit"},
    )
    marker = uuid4().hex
    alpha = await probe.session("alpha", title=marker)
    beta = await probe.session("alpha" if case == "same_workspace" else "beta")
    await probe.turn(alpha, f"indigochart {marker}")
    query = {"query": "indigochart"}
    if case in {"explicit", "wrapped"}:
        query["session_id"] = alpha
    call = ("session_search", query)
    if case == "wrapped":
        call = ("tool_call", {"tool": "session_search", "arguments": json.dumps(query)})
    if case == "list":
        call = ("session_list", {})
    answer, payloads = await probe.turn(
        beta, "Summarize this project.", call, offline=False
    )
    assert marker not in str(payloads[0])
    assert marker not in str(payloads[-1]), (
        "Prior chat retrieved by model in unrelated workspace"
    )
    assert marker not in str(answer)
    if case in {"explicit", "wrapped", "list"}:
        assert not answer["result"]["tool_calls"][0]["ok"]
    else:
        assert answer["result"]["tool_calls"][0]["ok"]
    assert marker in str(await probe.api("GET", f"/v1/sessions/{alpha}/messages"))


@pytest.mark.asyncio
async def test_owner_recall_stays_in_workspace(gateway):
    probe, rt, _ = gateway
    await awake(probe, "configure", settings={"chat_recall": True, "turn_reflection": False})
    origin = await probe.session("alpha")
    sibling = await probe.session("alpha")
    unrelated = await probe.session("alpha-other")
    allowed, denied = uuid4().hex, uuid4().hex
    rt.store.append_message(sibling, "user", "violetchart " + allowed)
    rt.store.append_message(unrelated, "user", "violetchart " + denied)
    for target in ({}, {"session_id": sibling}):
        call = ("session_search", {"query": "violetchart", **target})
        answer, payloads = await probe.turn(origin, "Find earlier notes.", call, offline=False)
        assert answer["result"]["tool_calls"][0]["ok"]
        assert allowed in str(payloads[-1])
        assert denied not in str(payloads)


@pytest.mark.asyncio
async def test_active_chat_search_in_cached_workspace(gateway):
    probe, rt, _ = gateway
    await awake(probe, "configure", settings={"turn_reflection": False})
    alpha, beta = await probe.session("same"), await probe.session("same")
    markers = [uuid4().hex, uuid4().hex]
    for sid, marker in zip((alpha, beta), markers, strict=True):
        rt.store.append_message(sid, "assistant", "oldentry " + marker)
        rt.store.reset_session_context(sid)
    for idx, sid in enumerate((alpha, beta)):
        query = {"query": "oldentry", "session_id": sid}
        tool = (
            ("session_search", query)
            if idx == 0
            else ("tool_call", {"name": "session_search", "arguments": query})
        )
        answer, payloads = await probe.turn(
            sid, "Find an earlier note.", tool, offline=False
        )
        assert markers[idx] not in str(payloads[0])
        assert answer["result"]["tool_calls"][0]["ok"]
        assert markers[idx] in str(payloads[-1])
        assert markers[1 - idx] not in str(payloads)
    owner_search = rt.tools.execute("session_search", {"query": "oldentry"})
    assert owner_search.ok and all(marker in owner_search.output for marker in markers)


@pytest.mark.asyncio
@pytest.mark.parametrize("autonomous", [True, False])
async def test_workers_cannot_search_or_discover_other_transcripts(gateway, autonomous):
    probe, rt, _ = gateway
    await awake(
        probe, "configure", settings={"chat_recall": False, "turn_reflection": False}
    )
    alpha = await probe.session("alpha")
    marker = uuid4().hex
    await probe.turn(alpha, f"indigochart {marker}")
    await probe.api(
        "POST",
        "/v1/memory/facts",
        status=201,
        json={"key": "owner-preference", "value": marker},
    )
    child = rt._build_subagent_loop("worker", "fixture", None, is_autonomous=autonomous)
    tools = child._tools
    for name in (
        "session_search",
        "session_list",
        "session_delete",
        "session_reset",
        "memory_list",
        "memory_recall",
    ):
        assert tools.get_spec(name) is None, name
    assert not tools.execute("session_search", {"query": "indigochart"}).ok
    assert not tools.execute(
        "tool_call", {"name": "session_search", "arguments": {"query": "indigochart"}}
    ).ok
    assert not json.loads(
        tools.execute("tool_search", {"query": "session_search"}).output
    )["tools"]
    assert tools.get_spec("read_file") is not None
    first = len(probe.bodies)
    probe.script(
        (
            "tool_call",
            {"name": "session_search", "arguments": {"query": "indigochart"}},
        ),
        ("memory_list", {}),
    )
    result = await asyncio.to_thread(child.run_turn, "Review this project.")
    assert len(probe.bodies) == first + 3 and not probe.steps
    assert result["content"] == "Recorded local reply."
    assert marker not in str(probe.bodies[first:])
    assert len(result["tool_calls"]) == 2 and all(
        not call["ok"] for call in result["tool_calls"]
    )


@pytest.mark.asyncio
async def test_worker_memory_respects_disabled_recall(gateway):
    probe, rt, _ = gateway
    await awake(probe, "configure", settings={"chat_recall": False})
    marker = uuid4().hex
    await probe.api(
        "POST",
        "/v1/memory/facts",
        status=201,
        json={"key": "owner-preference", "value": marker},
    )
    child = rt._build_subagent_loop("worker", "fixture", None)
    result = child._tools.execute("memory_list", {})
    assert marker not in str(result)
    assert not result.ok


@pytest.mark.asyncio
async def test_public_and_local_metadata_during_journal_and_compression(gateway):
    from jaeger_gateway.auth import GatewayAuthPolicy

    probe, rt, ports = gateway
    await awake(
        probe, "configure", settings={"journal_work": True, "turn_reflection": False}
    )
    await awake(probe, "wake")
    first = await probe.session("one")
    second = await probe.session("two")
    prompt, summary = uuid4().hex, uuid4().hex
    rt.store.save_email_preferences("synthetic@example.invalid", True, False)
    result, _ = await probe.turn(first, "Catalog this item " + prompt)

    labels = []

    class Outbox:
        @staticmethod
        def stage_notification(event, recipient, label):
            labels.append((event, recipient, label))

    rt.store.stage_notification_emails(Outbox)
    rt.store.save_email_preferences("", False, False)
    assert result["request_id"] in str(labels)
    probe.steps.append({"content": summary})
    compressed = await probe.api("POST", f"/v1/sessions/{first}/compress", json={})
    assert compressed["compacted"] and summary in compressed["summary"]
    assert prompt in str(probe.bodies[-1])
    _, same = await probe.turn(first, "Continue the catalog.")
    assert summary in str(same)
    _, other = await probe.turn(second, "Continue this project.", offline=False)
    journal = await probe.api("GET", "/v1/awake/journal")
    assert result["request_id"] in str(journal["entries"])
    surfaces = {
        "notifications": labels,
        "journal": journal,
        "unrelated provider": other,
    }
    for route in (
        "/v1/awake/soul",
        "/v1/desktop/menu",
        "/v1/events/recent",
        f"/v1/sessions/{second}/export?format=json",
    ):
        surfaces[route] = await probe.api("GET", route)
    async with TestClient(TestServer(rt.build_app(auth=GatewayAuthPolicy()))) as public:
        ports.add(public.port)
        health = await public.get("/health")
        assert health.status == 200
        surfaces["health"] = await health.json()
        for route in (
            "/v1/awake/journal",
            "/v1/desktop/menu",
            "/v1/memory/facts",
            "/v1/memory/learning",
            "/v1/sessions",
            f"/v1/sessions/{first}/export?format=json",
        ):
            response = await public.get(route)
            assert response.status == 401
            surfaces[f"anonymous {route}"] = await response.json()
    assert not [
        key
        for key, value in surfaces.items()
        if prompt in str(value) or summary in str(value)
    ]


@pytest.mark.asyncio
async def test_filtered_discovery_and_nested_reset(gateway):
    probe, rt, _ = gateway
    await awake(probe, "configure", settings={"turn_reflection": False})
    old = await probe.session("alpha")
    sid = await probe.session("beta")
    rt.store.append_message(old, "user", "Previous work")
    await probe.turn(
        sid,
        "Consult the active chat's search options.",
        ("tool_search", {"query": "session_"}),
        (
            "tool_call",
            {
                "name": "tool_describe",
                "arguments": {
                    "names": ["session_list", "session_search", "session_delete"]
                },
            },
        ),
        offline=False,
    )

    def matched(body):
        message = [m for m in body["messages"] if m["role"] == "tool"][-1]
        return {row["name"] for row in json.loads(message["content"])["tools"]}

    for body in probe.bodies[-2:]:
        names = matched(body)
        assert "session_search" in names and not names.intersection(
            {"session_list", "session_delete"}
        )
    outcome, _ = await probe.turn(
        sid,
        "Review this chat.",
        ("tool_call", {"name": "session_reset", "arguments": {"session_id": old}}),
        offline=False,
    )
    assert not outcome["result"]["tool_calls"][0]["ok"]
