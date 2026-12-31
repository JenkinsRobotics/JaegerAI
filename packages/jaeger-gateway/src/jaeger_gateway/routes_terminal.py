"""Short-lived, interactive owner terminals on the Gateway's existing PTY manager."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from aiohttp import WSMsgType, web
from jaeger_tools import PtySessionError, PtySessionManager

from .routes_helpers import owner_local_only, strict_json_object
from .routes_workspace import _open_target, workbench_project
from .store import MAIN_CHAT_SESSION_ID, GatewayStore
from .tool_workspace import ToolWorkspace

TERMINAL_PATH = "/v1/workspace/terminal"
_RESIZE = re.compile(r"\x1b\[RESIZE:(\d{1,3});(\d{1,3})\]")
_HEADERS = {"Cache-Control": "no-store"}
_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class _Ticket:
    origin: str
    session: str
    project: str
    cwd: str
    identity: tuple[int, int]
    expires: float


def _local(request: web.Request, *, discovery: bool = False) -> bool:
    # Loopback proxies must not turn a remote viewer into a host shell.
    return (
        owner_local_only(request)
        and request.url.host in {"127.0.0.1", "localhost", "::1"}
        and not any(
            key.lower().startswith(
                ("forwarded", "x-forwarded-", "tailscale-", "x-real-ip")
            )
            for key in request.headers
        )
        and request.headers.get("Sec-Fetch-Site", "same-origin") == "same-origin"
        and (
            (discovery and not request.headers.get("Origin"))
            or request.headers.get("Origin") == f"{request.scheme}://{request.host}"
        )
    )


def _deny(message: str) -> web.Response:
    return web.json_response({"error": message}, status=403, headers=_HEADERS)


def _spawn(
    manager: PtySessionManager, ticket: _Ticket, owner: object
) -> dict[str, Any]:
    with _open_target(Path(ticket.cwd)) as (fd, info):
        if (info.st_dev, info.st_ino) != ticket.identity:
            raise PermissionError("The selected project moved.")
        return manager.start(
            "/bin/sh", cwd=ticket.cwd, owner=owner, cwd_fd=fd, initial_wait_s=0
        )


async def _interact(
    ws: web.WebSocketResponse,
    manager: PtySessionManager,
    ticket: _Ticket,
    owner: object,
    snapshot: dict[str, Any],
    authorized: Callable[[], bool],
) -> tuple[int, bytes]:
    await ws.send_str(
        "\x00HERMES_TERMINAL_META:" + json.dumps({"shell": "sh", "cwd": ticket.cwd})
    )
    pty_id = snapshot["pty_id"]
    next_check = time.monotonic() + 0.5
    while not ws.closed:
        if snapshot["output"]:
            # Process output is always binary. Only the Gateway emits control messages.
            async with asyncio.timeout(2):
                await ws.send_bytes(snapshot["output"].encode("utf-8"))
        if not snapshot["running"]:
            await ws.send_str(f"\x00JAEGER_TERMINAL_EXIT:{snapshot['exit_code']}")
            return 4410, b"Process exited"
        try:
            frame = await ws.receive(timeout=0.06)
        except TimeoutError:
            frame = None
        if frame is not None and frame.type != WSMsgType.TEXT:
            break
        if frame is not None and frame.data == "\x00JAEGER_TERMINAL_STOP":
            break
        if frame is not None or time.monotonic() >= next_check:
            if not await asyncio.to_thread(authorized):
                return 4403, b"Terminal authorization changed"
            next_check = time.monotonic() + 0.5
        if frame is not None:
            resize = _RESIZE.fullmatch(frame.data)
            if resize:
                manager.resize(pty_id, int(resize[1]), int(resize[2]), owner=owner)
            else:
                snapshot = await asyncio.to_thread(
                    manager.send,
                    pty_id,
                    frame.data,
                    enter=False,
                    wait_s=0,
                    owner=owner,
                )
                continue
        snapshot = await asyncio.to_thread(manager.read, pty_id, wait_s=0, owner=owner)
    return 1000, b"Stopped"


def register_terminal_routes(
    app: web.Application,
    *,
    store: GatewayStore,
    workspace: ToolWorkspace | None,
    manager: PtySessionManager | None,
    execution_mode_getter: Callable[[], dict[str, Any]] | None,
    session_mode_getter: Callable[[str], dict[str, Any]] | None,
    governor: Any,
    authorized_tasks: Any = None,
) -> None:
    tickets: dict[str, _Ticket] = {}
    sockets: set[web.WebSocketResponse] = set()

    def unavailable() -> str:
        if (
            os.name != "posix"
            or manager is None
            or workspace is None
            or execution_mode_getter is None
            or session_mode_getter is None
            or governor is None
        ):
            return "Terminal requires the full local Gateway on a POSIX host."
        mode = execution_mode_getter()
        if (
            mode.get("profile") != "full"
            or mode.get("elevated") is not True
            or mode.get("autonomy_mode") != "full_access"
        ):
            return "Terminal requires Full Access on the full local Gateway."
        if governor.snapshot().get("estop_active") is not False:
            return "Terminal is disabled by the emergency stop."
        return ""

    def project_for(session_id: str) -> str:
        if reason := unavailable():
            raise ValueError(reason)
        session = store.get_session(session_id)
        if (
            not session
            or session_id.strip().casefold().startswith(("sess_guest", "guest"))
            or session.get("status") in ("archived", "deleted")
        ):
            raise ValueError("Select an active owner session first.")
        metadata = session.get("metadata") or {}
        if (
            metadata.get("restricted")
            or metadata.get("archived")
            or metadata.get("internal")
            or metadata.get("actor") not in (None, "", "owner", "owner:loopback")
            or metadata.get("kind") not in (None, "", "agent_chat")
            or metadata.get("source") == "external_channel"
        ):
            raise ValueError("Terminal is only available in owner sessions.")
        if (
            session_mode_getter is None
            or session_mode_getter(session_id).get("mode") != "agent"
        ):
            raise ValueError("Terminal requires Agent mode for the selected session.")
        project = session.get("workspace") or ""
        if session_id == MAIN_CHAT_SESSION_ID and not project and workspace:
            project = str(workspace.root)
        extra_roots: list[Path] = []
        if project:
            proj_path = Path(project).expanduser()
            browse_only = False
            grants_store = getattr(authorized_tasks, "grants", None)
            if grants_store is not None and callable(getattr(grants_store, "list_folder_grants", None)):
                resolved_proj = proj_path.resolve(strict=False)
                for row in grants_store.list_folder_grants(resolve_roots=False):
                    grant_root = Path(row.root).expanduser().resolve(strict=False)
                    if (resolved_proj == grant_root or resolved_proj.is_relative_to(grant_root)) and set(row.operations) <= {"read_content", "find_metadata"}:
                        browse_only = True
                        break
            if not browse_only:
                extra_roots.append(proj_path)
        return workbench_project(workspace, project, extra_roots=tuple(extra_roots))

    def issue(origin: str, sid: str, cwd: str) -> _Ticket:
        project = project_for(sid)
        cwd = workbench_project(workspace, cwd or project, extra_roots=(Path(project),))
        if not Path(cwd).is_relative_to(project):
            raise ValueError("Open the terminal inside the selected project.")
        with _open_target(Path(cwd)) as (_, info):
            return _Ticket(
                origin,
                sid,
                project,
                cwd,
                (info.st_dev, info.st_ino),
                time.monotonic() + 10,
            )

    def authorized(ticket: _Ticket) -> bool:
        try:
            if project_for(ticket.session) != ticket.project:
                return False
            with _open_target(Path(ticket.cwd)) as (_, info):
                return ticket.identity == (info.st_dev, info.st_ino)
        except (OSError, ValueError):
            _log.debug("Terminal access or project changed", exc_info=True)
            return False

    async def backends(request: web.Request) -> web.Response:
        if not _local(request, discovery=True):
            return _deny("Terminal is local to the Gateway owner.")
        reason = unavailable()
        status = (
            "unavailable" if manager is None else "needs_setup" if reason else "ready"
        )
        return web.json_response(
            {
                "active": "local",
                "backends": [
                    {
                        "name": "local",
                        "label": "Local shell",
                        "active": True,
                        "status": status,
                        "detail": reason,
                        "description": "Full Access host shell in the selected Build session. Closing the connection stops the shell.",
                    }
                ],
            },
            headers=_HEADERS,
        )

    async def ticket(request: web.Request) -> web.Response:
        if not _local(request):
            return _deny("Terminal requires the local Gateway owner's browser.")
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        sid, cwd = body.get("session_id"), body.get("cwd", "")
        if (
            not isinstance(sid, str)
            or not sid
            or not isinstance(cwd, str)
            or set(body) - {"session_id", "cwd"}
        ):
            return _deny("Select an owner session and its project first.")
        try:
            grant = await asyncio.to_thread(issue, request.headers["Origin"], sid, cwd)
        except ValueError as error:
            return _deny(str(error))
        except OSError:
            return _deny("The project is no longer available.")
        now = time.monotonic()
        for key in tuple(tickets):
            if tickets[key].expires < now:
                del tickets[key]
        if len(tickets) >= 32:
            return web.json_response(
                {"error": "Too many pending terminal requests. Retry in 10 seconds."},
                status=429,
            )
        key = secrets.token_urlsafe(32)
        tickets[key] = grant
        return web.json_response({"ticket": key}, headers=_HEADERS)

    async def terminal(request: web.Request) -> web.StreamResponse:
        if not _local(request) or manager is None:
            return _deny("Terminal requires the local Gateway owner's browser.")
        grant = tickets.pop(request.query.get("ticket", ""), None)
        if (
            not grant
            or grant.expires < time.monotonic()
            or request.headers["Origin"] != grant.origin
            or request.query.get("cwd", grant.cwd) != grant.cwd
            or "attach" in request.query
            or not await asyncio.to_thread(authorized, grant)
        ):
            return _deny("Terminal authorization expired. Open the terminal again.")
        try:
            cols, rows = (
                int(request.query.get("cols", "80")),
                int(request.query.get("rows", "24")),
            )
            if not (2 <= cols <= 500 and 2 <= rows <= 500):
                raise ValueError
        except ValueError:
            return web.json_response({"error": "Invalid terminal size."}, status=400)

        ws = web.WebSocketResponse(heartbeat=15, max_msg_size=32768)
        await ws.prepare(request)
        sockets.add(ws)
        owner = object()
        snapshot = None
        spawn = asyncio.create_task(asyncio.to_thread(_spawn, manager, grant, owner))
        try:
            try:
                snapshot = await asyncio.shield(spawn)
            except asyncio.CancelledError:
                # A disconnected client cannot orphan a child between spawn and registration.
                snapshot = await spawn
                raise
            manager.resize(snapshot["pty_id"], cols, rows, owner=owner)
            code, reason = await _interact(
                ws, manager, grant, owner, snapshot, lambda: authorized(grant)
            )
        except PtySessionError as error:
            code, reason = 4411, str(error).encode()[:120]
        except OSError:
            code, reason = 4411, b"Local shell unavailable"
        finally:
            sockets.discard(ws)
            if snapshot:
                # A peer disconnect can cancel this handler before a worker
                # picks up stop(). Keep the queued teardown alive and join it.
                stop = asyncio.create_task(
                    asyncio.to_thread(manager.stop, snapshot["pty_id"], owner=owner)
                )
                try:
                    with contextlib.suppress(PtySessionError):
                        await asyncio.shield(stop)
                except asyncio.CancelledError:
                    await asyncio.gather(stop, return_exceptions=True)
                    raise
        await ws.close(code=code, message=reason)
        return ws

    async def shutdown(_app: web.Application) -> None:
        tickets.clear()
        for ws in tuple(sockets):
            await ws.close(code=1001, message=b"Gateway stopping")

    app.on_shutdown.append(shutdown)
    app.router.add_get(TERMINAL_PATH + "/backends", backends)
    app.router.add_post(TERMINAL_PATH + "/ticket", ticket)
    app.router.add_get(TERMINAL_PATH, terminal, allow_head=False)
