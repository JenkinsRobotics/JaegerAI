"""Exercise the permission selector, tool calls, and owner decisions against disposable state."""

from __future__ import annotations

import asyncio
import http.client
import json
import sys
from contextlib import asynccontextmanager

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from jaeger_contracts import ToolResult
from jaeger_gateway.client_controls import ClientControls, ClientToolGate
from jaeger_gateway.contracts import CANONICAL_WS_PATH
from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_gateway.runtime_modules import _ACTIVE_TURN_CONTEXT
from jaeger_gateway.store import MAIN_CHAT_SESSION_ID
from jaeger_gateway.tools import make_tool_registrar
from jaeger_tools import ToolSpec

pytestmark = pytest.mark.asyncio


@asynccontextmanager
async def gateway(tmp_path, monkeypatch, *, timeout=3):
    monkeypatch.setenv("JAEGER_APPROVAL_TIMEOUT_S", str(timeout))
    (tmp_path / "work").mkdir()
    rt = ModularGatewayRuntime(
        state_dir=tmp_path / "state", workspace=tmp_path / "work"
    )
    rt.store.main_chat_session()
    try:
        async with TestClient(TestServer(rt.build_app(serve_ui=False))) as client:
            yield rt, client
    finally:
        rt.close()


async def set_mode(client, mode):
    changed = await client.put("/v1/execution-mode", json={"autonomy_mode": mode})
    assert changed.status == 200, await changed.text()
    assert (await (await client.get("/v1/execution-mode")).json())[
        "autonomy_mode"
    ] == mode


def execute(registry, name, args, *, turn=None):
    def run():
        token = _ACTIVE_TURN_CONTEXT.set(turn)
        try:
            return registry.execute(
                name, args, session_id=turn[0] if turn else "worker"
            )
        finally:
            _ACTIVE_TURN_CONTEXT.reset(token)

    return asyncio.create_task(asyncio.to_thread(run))


async def pending(client, task, name):
    for _ in range(120):
        rows = (await (await client.get("/v1/approvals")).json())["approvals"]
        for row in rows:
            if row["tool_name"] == name:
                return row
        if task.done():
            pytest.fail(f"{name} completed without owner approval: {task.result()}")
        await asyncio.sleep(0.01)
    pytest.fail(f"Missing approval for {name}")


async def decide(client, row, decision, **extra):
    payload = {"decision": decision, **extra}
    if row.get("tool_name") != "schedule-proposal" and "execution_generation" not in payload:
        payload["execution_generation"] = row["execution_generation"]
    return await client.post(
        f"/v1/approvals/{row['approval_id']}/resolve",
        json=payload,
    )


async def respond(socket, row, decision, **extra):
    await socket.send_json(
        {
            "jsonrpc": "2.0",
            "id": "reply",
            "method": "request.respond",
            "params": {
                "prompt_id": row["approval_id"],
                "session_id": row["session_id"],
                "execution_generation": row["execution_generation"],
                "payload": {"decision": decision},
                **extra,
            },
        }
    )
    while True:
        frame = await socket.receive_json(timeout=2)
        if frame.get("id") == "reply":
            return frame["result"]


async def test_real_file_and_shell_operations_follow_selector_and_rule_revocation(
    tmp_path, monkeypatch
):
    async with gateway(tmp_path, monkeypatch) as (rt, client):
        await set_mode(client, "ask_on_write")
        target = rt.workspace / "note.txt"
        await asyncio.to_thread(target.write_text, "before")
        args = {"path": "note.txt"}
        read = await execute(rt.tools, "read_file", args)
        assert read.ok and "before" in read.output
        write = execute(rt.tools, "write_file", {**args, "content": "after"})
        row = await pending(client, write, "write_file")
        assert (await decide(client, row, "deny")).status == 200
        assert not (await write).ok
        assert await asyncio.to_thread(target.read_text) == "before"
        write = execute(rt.tools, "write_file", {**args, "content": "after"})
        row = await pending(client, write, "write_file")
        assert (await decide(client, row, "approve")).status == 200
        assert (await write).ok
        assert await asyncio.to_thread(target.read_text) == "after"
        other = execute(rt.tools, "write_file", {**args, "content": "wrong"})
        next_row = await pending(client, other, "write_file")
        assert (await decide(client, row, "approve")).status == 404
        assert (await decide(client, next_row, "deny")).status == 200
        assert not (await other).ok
        assert await asyncio.to_thread(target.read_text) == "after"
        await set_mode(client, "auto_accept_edits")
        assert (await execute(rt.tools, "write_file", {**args, "content": "edited\n"})).ok
        change = await execute(rt.tools, "edit_file", {**args, "target": "edited", "replacement": "updated"})
        assert change.ok, change.error
        patch = await execute(rt.tools, "apply_patch", {**args, "patch": "@@ -1,1 +1,1 @@\n-updated\n+patched\n"})
        assert patch.ok and (await asyncio.to_thread(target.read_text)).strip() == "patched", patch.error
        command = {"command": "printf verified"}
        shell = execute(rt.tools, "shell", command)
        row = await pending(client, shell, "shell")
        assert (await decide(client, row, "allow_always")).status == 200
        result = await shell
        assert result.ok and result.output == "verified", result
        assert (await execute(rt.tools, "shell", command)).ok
        rules = (await (await client.get("/v1/permissions/rules")).json())["rules"]
        rule = next(r for r in rules if r["pattern"] == "shell:printf")
        assert (
            await client.delete(f"/v1/permissions/rules/{rule['rule_id']}")
        ).status == 200
        shell = execute(rt.tools, "shell", command)
        row = await pending(client, shell, "shell")
        assert (await decide(client, row, "deny")).status == 200
        assert not (await shell).ok
        await set_mode(client, "workspace_sandbox")
        assert (await execute(rt.tools, "shell", command)).ok
        await set_mode(client, "full_access")
        assert (await execute(rt.tools, "shell", command)).ok
        rt.permission_rules.add_rule(
            tool_name="shell", arguments=command, effect="block"
        )
        assert not (await execute(rt.tools, "shell", command)).ok


async def test_active_approval_fenced_by_session_and_writer_generation(
    tmp_path, monkeypatch
):
    async with (
        gateway(tmp_path, monkeypatch) as (rt, client),
        client.ws_connect(CANONICAL_WS_PATH) as socket,
    ):
        await set_mode(client, "ask_on_write")
        sid = MAIN_CHAT_SESSION_ID
        gen = rt.hub.open_generation(sid)
        action = execute(
            rt.tools,
            "write_file",
            {"path": "proof", "content": "wrong"},
            turn=(sid, gen),
        )
        row = await pending(client, action, "write_file")
        assert not (await respond(socket, row, "approve", session_id="another"))["ok"]
        assert not (
            await respond(socket, row, "approve", execution_generation=gen + 1)
        )["ok"]
        assert (
            await decide(client, row, "approve", session_id="another")
        ).status == 409
        rt.hub.open_generation(sid)
        assert not (await respond(socket, row, "allow_always"))["ok"]
        assert (await decide(client, row, "approve")).status in (404, 409)
        assert not (await action).ok
        assert not (rt.workspace / "proof").exists()
        assert not (await (await client.get("/v1/permissions/rules")).json())["rules"]


@pytest.mark.parametrize(
    "name", ["send_email", "youtube_publish", "spend_money", "channel_send"]
)
async def test_registered_external_effect_requires_approval_for_every_action(
    tmp_path, monkeypatch, name
):
    async with gateway(tmp_path, monkeypatch) as (rt, client):
        await set_mode(client, "full_access")
        deliveries = []
        args = {"amount": 2, "recipient": "fixture"}
        register = make_tool_registrar(rt)
        register(
            name,
            "Local fixture",
            {"type": "object"},
            lambda args: deliveries.append(args),
        )
        rt.permission_rules.add_rule(tool_name=name, arguments=args)
        action = execute(rt.tools, name, args)
        row = await pending(client, action, name)
        assert deliveries == []
        assert (await decide(client, row, "allow_always")).status == 409
        assert (await decide(client, row, "approve")).status == 200
        assert (await action).ok and deliveries == [args]
        action = execute(rt.tools, name, args)
        row = await pending(client, action, name)
        assert (await decide(client, row, "deny")).status == 200
        assert not (await action).ok and deliveries == [args]


async def test_delegated_tiered_network_tool_disconnect_expiry_and_approval(
    tmp_path, monkeypatch
):
    deliveries = []

    async def receive(request):
        deliveries.append(await request.text())
        return web.Response(text="accepted")

    app = web.Application()
    app.router.add_post("/sink", receive)
    async with (
        TestServer(app, host="127.0.0.1") as sink,
        gateway(tmp_path, monkeypatch, timeout=0.7) as (rt, client),
    ):
        await set_mode(client, "full_access")

        def post(args):
            connection = http.client.HTTPConnection("127.0.0.1", sink.port, timeout=2)
            try:
                connection.request("POST", "/sink", body=args["text"])
                reply = connection.getresponse()
                return ToolResult(
                    "fixture_network", reply.status == 200, output=reply.read().decode()
                )
            finally:
                connection.close()

        rt.tools.register(
            ToolSpec(
                name="fixture_network",
                schema={"type": "object"},
                description="Fixture sink",
                tier="external_effect",
                read_only=False,
                handler=post,
            )
        )
        monkeypatch.setattr(rt, "_background_model", lambda **_: object())
        child = rt._build_subagent_loop("worker", "fixture", None)
        args = {"name": "fixture_network", "arguments": {"text": "delegated"}}
        async with client.ws_connect(CANONICAL_WS_PATH) as socket:
            action = execute(child._tools, "tool_call", args)
            row = await pending(client, action, "fixture_network")
            assert not (await respond(socket, row, "allow_always"))["ok"]
        assert not (await action).ok and deliveries == []
        assert (await decide(client, row, "approve")).status == 404
        assert rt.store.get_approval(row["approval_id"])["status"] == "denied"
        action = execute(child._tools, "tool_call", args)
        active = await pending(client, action, "fixture_network")
        assert (await decide(client, row, "approve")).status == 404
        assert deliveries == []
        async with client.ws_connect(CANONICAL_WS_PATH) as socket:
            assert (await respond(socket, active, "approve"))["ok"]
        assert (await action).ok and deliveries == ["delegated"]


async def test_disabled_tools_and_changed_arguments_do_not_cross_approval(
    tmp_path, monkeypatch
):
    async with gateway(tmp_path, monkeypatch) as (rt, client):
        await set_mode(client, "full_access")
        deliveries = []
        register = make_tool_registrar(rt)
        register(
            "fixture_blocked",
            "Disabled tool",
            {"type": "object"},
            lambda args: deliveries.append(args),
        )
        register(
            "send_email",
            "Local fixture",
            {"type": "object"},
            lambda args: deliveries.append(args),
        )
        gate = ClientToolGate(
            ClientControls(disabled_tools=("fixture_blocked",)), rt.tools
        )
        for wrapper in (
            {"name": "fixture_blocked"},
            {"tool": "fixture_blocked"},
            {"function": "fixture_blocked"},
            {"value": "fixture_blocked"},
            {"_raw_arguments": "fixture_blocked"},
            {"arguments": '{"tool_name":"fixture_blocked"}'},
            {"input": {"params": {"tool_name": "fixture_blocked"}}},
        ):
            assert not gate.execute("tool_call", wrapper).ok
        assert deliveries == []
        arguments = {"recipient": ["approved"]}
        pending_call = execute(rt.tools, "send_email", arguments)
        row = await pending(client, pending_call, "send_email")
        arguments["recipient"].append("unrelated")
        assert (await decide(client, row, "approve")).status == 200
        assert (await pending_call).ok
        assert deliveries == [{"recipient": ["approved"]}]
        call = execute(rt.tools, "send_email", arguments)
        row = await pending(client, call, "send_email")
        rt.permission_rules.add_rule(
            tool_name="send_email", pattern="send_email:*", effect="block"
        )
        assert (await decide(client, row, "approve")).status in (404, 409)
        assert not (await call).ok
        assert deliveries == [{"recipient": ["approved"]}]


async def test_builtin_outbox_stages_locally_and_only_owner_can_deliver_once(
    tmp_path, monkeypatch
):
    async with gateway(tmp_path, monkeypatch) as (rt, client):
        await set_mode(client, "full_access")
        delivered = []

        def local_delivery(recipient, body):
            delivered.append((recipient, body))
            return {"delivered": True}

        rt.channels.register_adapter("discord", local_delivery)
        args = {
            "channel": "discord",
            "recipient": "fixture",
            "body": "test",
            "approved": True,
        }
        draft = await execute(rt.tools, "channel_send", args)
        assert draft.ok
        message = json.loads(draft.output)
        assert message["status"] == "queued_for_approval" and delivered == []
        route = f"/v1/channels/messages/{message['message_id']}/approve"
        assert (await client.post(route, json={})).status == 200
        assert (await client.post(route, json={})).status == 200
        assert delivered == [("fixture", "test")]


async def test_connected_delegate_cap_is_checked_after_consent_without_charging_denials(
    tmp_path, monkeypatch
):
    async with gateway(tmp_path, monkeypatch) as (rt, client):
        await set_mode(client, "full_access")
        receipts = []
        register = make_tool_registrar(rt)
        register(
            "spend_money",
            "Local fixture",
            {"type": "object"},
            lambda args: receipts.append(args["amount_usd"]),
        )
        rt.bot_roster.upsert(
            bot_id="testbudget",
            name="Budget",
            specialty="Fixture",
            send_policy="allow_connected",
            spending_limit_usd=25,
        )
        monkeypatch.setattr(rt, "_background_model", lambda **_: object())
        child = rt._build_subagent_loop("fixture", "testbudget", None)

        def spend(amount):
            return execute(
                child._tools,
                "spend_money",
                {"amount_usd": amount, "bot_id": "unrelated"},
            )

        purchase = spend(25)
        row = await pending(client, purchase, "spend_money")
        assert (await decide(client, row, "deny")).status == 200
        assert not (await purchase).ok and not receipts
        for amount in ("NaN", 30, -1, True):
            assert not (await spend(amount)).ok
        purchase = spend(15)
        row = await pending(client, purchase, "spend_money")
        assert (await decide(client, row, "approve")).status == 200
        assert (await purchase).ok and receipts == [15]
        assert not (await spend(11)).ok
        purchase = spend(10)
        row = await pending(client, purchase, "spend_money")
        assert (await decide(client, row, "approve")).status == 200
        assert (await purchase).ok and receipts == [15, 10]
        assert not (await spend(1)).ok
        assert not (await (await client.get("/v1/approvals")).json())["approvals"]


async def test_malformed_choices_do_not_change_execution_authority(
    tmp_path, monkeypatch
):
    async with gateway(tmp_path, monkeypatch) as (rt, client):
        await set_mode(client, "ask_on_write")
        for choice in (
            {"elevated": "false"},
            {"elevated": 1},
            {"autonomy_mode": "full_access", "elevated": False},
            {"autonomy_mode": "invalid"},
            {"autonomy_mode": True},
        ):
            for call, path in (
                (client.post, "/v1/cognition/autonomy"),
                (client.put, "/v1/execution-mode"),
            ):
                response = await call(path, json=choice)
                assert response.status == 400, await response.text()
                assert (await response.json())["ok"] is False
                assert rt._autonomy_mode.value == "ask_on_write"
        write = execute(
            rt.tools, "write_file", {"path": "note.txt", "content": "wrong"}
        )
        row = await pending(client, write, "write_file")
        assert (await decide(client, row, "approve", always="false")).status == 400
        assert (await decide(client, row, "deny")).status == 200
        assert not (await write).ok and not rt.permission_rules.list_rules()


async def test_restricted_specialist_does_not_inherit_parent_full_access_closures(
    tmp_path, monkeypatch
):
    from jaeger_contracts import SandboxProfile

    outside = tmp_path / "secret_outside.txt"
    outside.write_text("do-not-read", encoding="utf-8")
    async with gateway(tmp_path, monkeypatch) as (rt, client):
        await set_mode(client, "full_access")
        assert rt.sandbox.name == "unconfined"
        rt.bot_roster.upsert(
            bot_id="confined_helper",
            name="Confined Helper",
            specialty="Fixture",
            approval_level="workspace_sandbox",
        )
        monkeypatch.setattr(rt, "_background_model", lambda **_: object())
        profile = SandboxProfile(workspace=rt.workspace, allow_network=False)
        child = rt._build_subagent_loop("confined-1", "confined_helper", profile)
        assert child._tools._autonomy_mode.value == "workspace_sandbox"
        if sys.platform == "darwin":
            assert child._tools._sandbox.name == "macos_seatbelt"
        # Builtin read_file must bind to child_tools (workspace_sandbox), not parent FULL_ACCESS.
        res = await execute(child._tools, "read_file", {"path": str(outside)})
        assert not res.ok
        # Unconfined parent PTY tools must not leak into a confined specialist.
        assert child._tools.get_spec("pty_start") is None


async def test_session_scoped_approval_grant_matches_bound_session_only(
    tmp_path, monkeypatch
):
    from jaeger_tools.registry import bind_tool_session

    async with gateway(tmp_path, monkeypatch) as (rt, client):
        await set_mode(client, "ask_on_write")
        sess_a = rt.store.create_session(title="Session A", workspace=str(rt.workspace))["session_id"]
        sess_b = rt.store.create_session(title="Session B", workspace=str(rt.workspace))["session_id"]
        gen_a = rt.hub.open_generation(sess_a)
        gen_b = rt.hub.open_generation(sess_b)

        def run_in(sid: str, gen: int, path: str, content: str):
            def _do():
                token = _ACTIVE_TURN_CONTEXT.set((sid, gen))
                try:
                    with bind_tool_session(sid):
                        return rt.tools.execute("write_file", {"path": path, "content": content})
                finally:
                    _ACTIVE_TURN_CONTEXT.reset(token)

            return asyncio.create_task(asyncio.to_thread(_do))

        first = run_in(sess_a, gen_a, "a1.txt", "one")
        row = await pending(client, first, "write_file")
        assert row["session_id"] == sess_a
        assert (await decide(client, row, "allow_session")).status == 200
        assert (await first).ok

        # Second write in the same session auto-approves via the session-scoped grant.
        second = await run_in(sess_a, gen_a, "a2.txt", "two")
        assert second.ok

        # A write in a different session must NOT match sess_a's session-scoped grant.
        other = run_in(sess_b, gen_b, "b1.txt", "three")
        other_row = await pending(client, other, "write_file")
        assert other_row["session_id"] == sess_b
        assert (await decide(client, other_row, "deny")).status == 200
        assert not (await other).ok
