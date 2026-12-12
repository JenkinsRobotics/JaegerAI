"""Bounded, request-specific cleanup for the synchronous Gateway turn driver."""

from __future__ import annotations

import asyncio
import uuid

import aiohttp


async def _rpc(ws, method, params):
    key = uuid.uuid4().hex
    await ws.send_json(
        {"jsonrpc": "2.0", "id": key, "method": method, "params": params}
    )
    while True:
        frame = await ws.receive_json()
        if frame.get("id") == key:
            return frame.get("result") or {}


def _belongs_to_request(message, rid):
    if message.get("role") != "user":
        return False
    if message.get("request_id") is not None:
        return message["request_id"] == rid
    # Applied corrections are user rows without a request ID of their own.
    metadata = message.get("metadata") or {}
    return metadata.get("steered") is True and metadata.get("parent_request_id") == rid


async def _stop_active(client, base, sid, rid):
    # Never POST /cancel: it targets whichever turn is active when it arrives.
    async with client.ws_connect(base + "/v1/rpc/ws") as ws:
        snapshot = await _rpc(
            ws,
            "session.resume",
            {
                "session_id": sid,
                "subscribe": False,
                "message_limit": 1,
            },
        )
        handle = snapshot.get("handle", {})
        gen = handle.get("execution_generation")
        messages = snapshot.get("messages") or []
        if (
            handle.get("session_id") != sid
            or handle.get("execution_state") not in ("running", "waiting_approval")
            or type(gen) is not int
            or gen < 1
            or not messages
            or not _belongs_to_request(messages[-1], rid)
        ):
            return False
        # Check the active ID *after* sampling the generation. The coordinator
        # checks the same generation under lock, fencing a subsequent turn.
        async with client.get(
            f"{base}/v1/sessions/{sid}/queue", allow_redirects=False
        ) as response:
            queue = await response.json()
        if (
            queue.get("ok") is not True
            or queue.get("session_id") != sid
            or queue.get("active") is not True
            or queue.get("active_request_id") != rid
        ):
            return False
        reply = await _rpc(
            ws, "prompt.stop", {"session_id": sid, "execution_generation": gen}
        )
        return (
            reply.get("ok") is True
            and reply.get("session_id") == sid
            and reply.get("execution_generation") == gen
        )


async def _stop(base, sid, rid, headers):
    path = f"{base}/v1/sessions/{sid}"
    async with aiohttp.ClientSession(headers=headers, raise_for_status=True) as client:

        async def status():
            async with client.get(
                f"{path}/runs/{rid}", allow_redirects=False
            ) as response:
                record = await response.json()
            if (
                record.get("ok") is True
                and record.get("session_id") == sid
                and record.get("request_id") == rid
            ):
                return record.get("status")
            return None

        current = await status()
        if current == "queued":
            async with client.delete(
                f"{path}/queue/{rid}", allow_redirects=False, raise_for_status=False
            ) as response:
                popped = response.status == 404
                if not popped:
                    response.raise_for_status()
                    reply = await response.json()
                    if reply.get("cancelled") != rid or reply.get("ok") is not True:
                        return False
            if popped:
                # A worker can claim the item before DELETE and persist "running"
                # afterwards. Recheck this request under the original grace period.
                while (current := await status()) == "queued":
                    await asyncio.sleep(0.05)
                if current != "running":
                    return current in ("interrupted", "cancelled")
        elif current != "running":
            return False
        if current == "running" and not await _stop_active(client, base, sid, rid):
            return False

        # prompt.stop acknowledges a mailbox signal, not a settled request.
        while (current := await status()) in ("running", "queued"):
            await asyncio.sleep(0.1)
        return current in ("interrupted", "cancelled")


_STOP_ERRORS = (
    aiohttp.ClientError,
    OSError,
    asyncio.TimeoutError,
    ValueError,
    TypeError,
    AttributeError,
)


def stop_timed_out(base, sid, rid, headers, grace):
    try:
        return asyncio.run(asyncio.wait_for(_stop(base, sid, rid, headers), grace))
    except _STOP_ERRORS:
        return False
