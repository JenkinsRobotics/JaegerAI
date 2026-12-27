"""Owner terminal integration with a disposable Gateway and a real local PTY."""

import asyncio
import json
import os
import re
import shlex
import sys
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from aiohttp import WSMsgType, WSServerHandshakeError
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway import (
    GatewayStore,
    RunCoordinator,
    SessionEventHub,
    create_gateway_app,
)
from jaeger_gateway.authorized_tasks import AuthorizedGrantStore
from jaeger_gateway.tool_workspace import ToolWorkspace
from jaeger_tools import PtySessionError, PtySessionManager

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(os.name != "posix", reason="requires PTY"),
]
TERMINAL = "/v1/workspace/terminal"


@asynccontextmanager
async def terminal(tmp_path):
    root = tmp_path / "Workspace"
    root.mkdir()
    project = root / "Demo Tree"
    project.mkdir()
    store, hub = GatewayStore(tmp_path / "store"), SessionEventHub()
    sid = store.create_session(workspace=str(project))["session_id"]
    permissions = {
        "mode": "agent",
        "autonomy_mode": "full_access",
        "profile": "full",
        "elevated": True,
        "estop_active": False,
    }
    manager = PtySessionManager(root)
    coordinator = RunCoordinator(
        store=store, hub=hub, executor=lambda *_: pytest.fail("unexpected dispatch")
    )
    grants = AuthorizedGrantStore(tmp_path / "grants")
    try:
        app = create_gateway_app(
            store=store,
            hub=hub,
            coordinator=coordinator,
            tool_workspace=ToolWorkspace(root),
            terminal_manager=manager,
            execution_mode_getter=lambda: permissions.copy(),
            session_mode_getter=lambda _: permissions.copy(),
            governor=SimpleNamespace(snapshot=lambda: permissions.copy()),
            authorized_tasks=SimpleNamespace(grants=grants),
        )
        async with TestClient(TestServer(app)) as client:
            headers = {
                "Origin": str(client.make_url("/")).rstrip("/"),
                "Sec-Fetch-Site": "same-origin",
            }
            yield SimpleNamespace(
                client=client,
                store=store,
                perms=permissions,
                manager=manager,
                project=project,
                headers=headers,
                sid=sid,
                grants=grants,
            )
    finally:
        manager.close_all()
        coordinator.close()


async def ticket(env, *, status=200, cwd=None, sid=None, headers=None):
    response = await env.client.post(
        TERMINAL + "/ticket",
        headers=env.headers if headers is None else headers,
        json={"cwd": str(cwd or env.project), "session_id": sid or env.sid},
    )
    assert response.status == status, await response.text()
    return (await response.json()).get("ticket")


async def connect(env, key):
    return await env.client.ws_connect(
        TERMINAL,
        params={"ticket": key, "cwd": str(env.project), "cols": "83", "rows": "28"},
        headers=env.headers,
    )


async def output(socket, until):
    data = ""
    async with asyncio.timeout(5):
        while until not in data:
            frame = await socket.receive()
            assert frame.type in {WSMsgType.TEXT, WSMsgType.BINARY}, frame
            data += (
                frame.data.decode() if frame.type == WSMsgType.BINARY else frame.data
            )
    return data


async def test_interactive_input_cwd_size_and_exit(tmp_path, monkeypatch):
    monkeypatch.setenv("JAEGER_TEST_CREDENTIAL", "never-export-to-terminal")
    async with terminal(tmp_path) as env:
        key = await ticket(env)
        socket = await connect(env, key)
        meta = await socket.receive_str(timeout=4)
        assert meta.startswith("\x00HERMES_TERMINAL_META:")
        assert json.loads(meta.split(":", 1)[1])["cwd"] == str(env.project)
        assert not env.manager.list_sessions()
        # Even a leaked internal ID cannot grant tool access to the private shell.
        (pty_id,) = env.manager._sessions
        with pytest.raises(PtySessionError):
            env.manager.send(pty_id, "echo forbidden")
        with pytest.raises(PtySessionError):
            env.manager.read(pty_id)
        with pytest.raises(PtySessionError):
            env.manager.resize(pty_id, 100, 20)
        with pytest.raises(PtySessionError):
            env.manager.stop(pty_id)

        with pytest.raises(WSServerHandshakeError):
            await connect(env, key)
        await socket.send_str(
            'stty size; pwd; read answer; printf \'result:%s:%s\\n\' "$answer" "$JAEGER_TEST_CREDENTIAL"\r'
        )
        text = await output(socket, str(env.project))
        assert "28 83" in text
        await socket.send_str("jaeger\r")
        result = await output(socket, "result:jaeger:")
        assert "never-export" not in result
        await socket.send_str("\x1b[RESIZE:91;37]")
        await socket.send_str("stty size; exit 7\r")
        text = await output(socket, "\x00JAEGER_TERMINAL_EXIT:7")
        assert "37 91" in text
        assert (await socket.receive(timeout=3)).type == WSMsgType.CLOSE
        assert socket.close_code == 4410


async def test_terminal_denies_invalid_authority_and_project(tmp_path):
    async with terminal(tmp_path) as env:
        for bad in (
            {},
            {"Origin": "https://other.invalid"},
            {"Sec-Fetch-Site": "cross-site"},
            {"Tailscale-User-Login": "other"},
            {"X-Forwarded-Host": "localhost"},
        ):
            await ticket(
                env, status=403, headers=({**env.headers, **bad} if bad else {})
            )
        for key, bad in (
            ("mode", "plan"),
            ("autonomy_mode", "read_only"),
            ("profile", "core"),
            ("elevated", False),
            ("estop_active", True),
        ):
            original = env.perms[key]
            env.perms[key] = bad
            await ticket(env, status=403)
            env.perms[key] = original
        for metadata in (
            {"kind": "guest", "restricted": True},
            {"source": "external_channel"},
            {"kind": "scheduled_job"},
            {"actor": "guest:viewer"},
            {"archived": True},
        ):
            other = env.store.create_session(
                workspace=str(env.project), metadata=metadata
            )
            await ticket(env, status=403, sid=other["session_id"])
        for sid in ("sess_guest_example", "guest:viewer"):
            env.store.create_session(session_id=sid, workspace=str(env.project))
            await ticket(env, status=403, sid=sid)
        outside = tmp_path / "readable"
        outside.mkdir()
        env.grants.grant_folder(outside, operations=["read_content"])
        sid = env.store.create_session(workspace=str(outside))["session_id"]
        await ticket(env, status=403, cwd=outside, sid=sid)
        await ticket(env, status=403, cwd=env.project.parent)
        link = env.project / "link"
        link.symlink_to(outside, target_is_directory=True)
        await ticket(env, status=403, cwd=link)
        await ticket(env, status=403, sid="unknown")


@pytest.mark.parametrize("action", ["stop", "close", "queued-close", "revoke"])
async def test_closing_tab_or_revoking_permission_stops_running_process(
    tmp_path, action, monkeypatch
):
    async with terminal(tmp_path) as env:
        socket = await connect(env, await ticket(env))
        await socket.receive_str(timeout=4)
        await socket.send_str("printf 'PID=%s\\n' \"$$\"; exec sleep 45\r")

        text = await output(socket, "PID=")
        while not (match := re.search(r"PID=(\d+)", text)):
            text += await output(socket, "\n")
        pid = int(match[1])
        os.kill(pid, 0)
        if action == "revoke":
            env.perms["mode"] = "plan"
            async with asyncio.timeout(5):
                async for _ in socket:
                    continue
            assert socket.close_code == 4403
        elif action == "stop":
            await socket.send_str("\x00JAEGER_TERMINAL_STOP")
            async with asyncio.timeout(5):
                async for _ in socket:
                    continue
            assert socket.close_code == 1000
            assert not env.manager._sessions
        else:
            if action == "queued-close":
                # Let aiohttp deliver the disconnect while teardown is still
                # queued, as happens when the executor has no idle worker.
                to_thread = asyncio.to_thread

                async def queued(func, *args, **kwargs):
                    if func == env.manager.stop:
                        await asyncio.sleep(0)
                    return await to_thread(func, *args, **kwargs)

                monkeypatch.setattr(asyncio, "to_thread", queued)
            await socket.close()
        async with asyncio.timeout(6):
            while True:
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    break
                await asyncio.sleep(0.05)
        assert not env.manager._sessions


async def test_ticket_rechecks_revocation_and_directory_identity_at_upgrade(tmp_path):
    async with terminal(tmp_path) as env:
        key = await ticket(env)
        env.perms["estop_active"] = True
        with pytest.raises(WSServerHandshakeError):
            await connect(env, key)
        env.perms["estop_active"] = False
        key = await ticket(env)
        env.project.rename(env.project.with_name("moved"))
        env.project.mkdir()
        with pytest.raises(WSServerHandshakeError):
            await connect(env, key)
        assert not env.manager._sessions


async def test_interrupt_preserves_shell_and_shell_exit_reaps_background_child(
    tmp_path,
):
    async with terminal(tmp_path) as env:
        socket = await connect(env, await ticket(env))
        await socket.receive_str(timeout=4)
        # No exec between readiness and sleep: interrupt the same foreground
        # process that announced its readiness, with default SIGINT handling.
        job = (
            "import signal,time; signal.signal(signal.SIGINT, signal.SIG_DFL); "
            "print('started-' + 'sleep', flush=True); time.sleep(30)"
        )
        await socket.send_str(f"{shlex.quote(sys.executable)} -c {shlex.quote(job)}\r")
        await output(socket, "started-sleep")
        await socket.send_str("\x03")
        await output(socket, "$ ")
        await socket.send_str("printf 'after-%s\\n' interrupt\r")
        await output(socket, "after-interrupt")
        await socket.send_str("sleep 30 & printf 'child-%s\\n' \"$!\"; exit 0\r")
        result = await output(socket, "\x00JAEGER_TERMINAL_EXIT:0")
        pid = int(re.search(r"child-(\d+)", result)[1])
        await socket.receive(timeout=3)
        async with asyncio.timeout(5):
            while True:
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    break
                await asyncio.sleep(0.05)
        assert not env.manager._sessions
