"""Phase 8D regression tests for Unified Workspace Intelligence (routes, WS events, tools, redaction, E-Stop)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway import GatewayAuthPolicy, ModularGatewayRuntime
from jaeger_gateway.runtime_modules.turn_context_builder import volatile_turn_tail
from jaeger_gateway.workspace_intelligence import WorkspaceContextService


@pytest.mark.asyncio
async def test_workspace_intelligence_http_tools_redaction_estop_and_drawer_toggle(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "src").mkdir()
    (ws / "src" / "app.py").write_text("def run():\n    return 42\n", encoding="utf-8")

    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=ws)
    auth = GatewayAuthPolicy(
        tokens={"owner-tok": "owner:local", "guest-tok": "guest:viewer"},
        allow_loopback_unauthenticated=False,
    )
    app = rt.build_app(auth=auth, serve_ui=False)
    sid = rt.store.create_session(title="Phase 8D Workspace Test")["session_id"]

    published: list[tuple[str, str, dict]] = []
    orig_publish = rt.hub.publish

    def _spy_publish(session_id: str, event: str, payload: dict) -> None:
        published.append((session_id, event, dict(payload)))
        orig_publish(session_id, event, payload)

    rt.hub.publish = _spy_publish  # type: ignore[method-assign]

    try:
        async with TestClient(TestServer(app)) as client:
            owner_hdr = {"Authorization": "Bearer owner-tok"}
            guest_hdr = {"Authorization": "Bearer guest-tok"}

            # 1. Fail-closed owner authorization
            assert (await client.get(f"/v1/sessions/{sid}/workspace-context", headers=guest_hdr)).status == 403
            assert (await client.put(f"/v1/sessions/{sid}/workspace-context", headers=guest_hdr, json={})).status == 403
            assert (
                await client.post(
                    f"/v1/sessions/{sid}/workspace-command",
                    headers=guest_hdr,
                    json={"command": "workspace.focusPane", "payload": {"pane": "editor"}},
                )
            ).status == 403

            # 2. Update structured multi-pane context + verify secret redaction & Cache-Control: no-store
            r_put = await client.put(
                f"/v1/sessions/{sid}/workspace-context",
                headers=owner_hdr,
                json={
                    "active_pane": "editor",
                    "open_panes": ["editor", "terminal", "review", "research"],
                    "client_available": True,
                    "editor": {
                        "active_file": "src/app.py",
                        "language": "python",
                        "cursor_line": 2,
                        "selection_excerpt": "Authorization: Bearer super_secret_token_1234567890",
                        "diagnostics": [{"severity": "error", "line": 2, "message": "unused import", "source": "ruff"}],
                    },
                    "terminal": {
                        "cwd": "ws",
                        "last_exit_code": 1,
                        "output_tail": "key sk-abc123456789012345 failed test_demo",
                    },
                    "review": {"active_file": "src/app.py", "hunk_count": 3, "rejected_hunks": 1},
                    "research": {"title": "Compaction notes", "summary": "Retain early invariants."},
                },
            )
            assert r_put.status == 200
            assert r_put.headers.get("Cache-Control") == "no-store"
            body = await r_put.json()
            assert body["ok"] is True
            assert body["active_pane"] == "editor"
            assert "super_secret_token" not in body["panes"]["editor"]["selection_excerpt"]
            assert "[REDACTED]" in body["panes"]["editor"]["selection_excerpt"]
            assert "sk-abc123456789012345" not in body["panes"]["terminal"]["output_tail"]
            assert any(ev == "workspace.contextUpdated" for _, ev, _ in published)

            # 3. Path traversal & unknown pane rejected with 400
            r_bad_path = await client.put(
                f"/v1/sessions/{sid}/workspace-context",
                headers=owner_hdr,
                json={"editor": {"active_file": "../../etc/passwd"}},
            )
            assert r_bad_path.status == 400
            r_bad_pane = await client.post(
                f"/v1/sessions/{sid}/workspace-command",
                headers=owner_hdr,
                json={"command": "workspace.focusPane", "payload": {"pane": "bogus_pane"}},
            )
            assert r_bad_pane.status == 400

            # 4. Valid command updates state & emits workspace.command WS event
            r_cmd = await client.post(
                f"/v1/sessions/{sid}/workspace-command",
                headers=owner_hdr,
                json={"command": "workspace.openFile", "payload": {"path": "src/app.py", "line": 2}},
            )
            assert r_cmd.status == 200
            cmd_body = await r_cmd.json()
            assert cmd_body["receipt"]["accepted"] is True
            assert cmd_body["receipt"]["delivered"] is True
            assert cmd_body["receipt"]["file_path"] == "src/app.py"
            assert any(ev == "workspace.command" for _, ev, _ in published)

            # 5. Volatile turn context reflects active workspace state & respects Active Context Drawer toggle
            note_on = volatile_turn_tail(rt, sid, "Check my current file")
            assert "Active Nexus Workspace Context" in note_on
            assert "src/app.py:2" in note_on
            assert "LSP: 1 errors, 0 warnings" in note_on

            r_ctx = await client.get(f"/v1/sessions/{sid}/context", headers=owner_hdr)
            assert r_ctx.status == 200
            ctx_items = {item["id"]: item for item in (await r_ctx.json())["items"]}
            assert "workspace:intelligence" in ctx_items
            assert ctx_items["workspace:intelligence"]["enabled"] is True

            # Disable workspace:intelligence via Active Context Drawer
            r_dis = await client.put(
                f"/v1/sessions/{sid}/context",
                headers=owner_hdr,
                json={"disabled_ids": ["workspace:intelligence"]},
            )
            assert r_dis.status == 200
            note_off = volatile_turn_tail(rt, sid, "Check my current file")
            assert "Active Nexus Workspace Context" not in note_off

            # 6. Agent tools inspect & command workspace cleanly
            tool_get = rt.tools._tools["workspace_get_ui_context"]  # noqa: SLF001
            res_get = tool_get.handler({"session_id": sid})
            assert res_get.ok is True
            parsed_get = json.loads(res_get.output)
            assert parsed_get["panes"]["editor"]["active_file"] == "src/app.py"

            tool_focus = rt.tools._tools["workspace_focus_pane"]  # noqa: SLF001
            res_focus = tool_focus.handler({"session_id": sid, "pane": "review"})
            assert res_focus.ok is True
            assert json.loads(res_focus.output)["receipt"]["pane"] == "review"

            tool_open = rt.tools._tools["workspace_open_file"]  # noqa: SLF001
            res_open = tool_open.handler({"session_id": sid, "path": "src/app.py", "line": 1})
            assert res_open.ok is True
            assert json.loads(res_open.output)["receipt"]["line"] == 1

            # 7. E-Stop blocks workspace commands fail-closed (HTTP 423 + tool failure)
            rt.governor.trigger_estop("safety_test")
            r_estop = await client.post(
                f"/v1/sessions/{sid}/workspace-command",
                headers=owner_hdr,
                json={"command": "workspace.focusPane", "payload": {"pane": "terminal"}},
            )
            assert r_estop.status == 423
            assert tool_focus.handler({"session_id": sid, "pane": "terminal"}).ok is False
            rt.governor.release_estop()

        # 8. State persists cleanly on disk across service restart / pane close
        reloaded = WorkspaceContextService(state_dir=tmp_path / "state", workspace=ws)
        persisted = reloaded.get_state(sid)
        assert persisted["panes"]["editor"]["active_file"] == "src/app.py"
        assert persisted["panes"]["research"]["title"] == "Compaction notes"
    finally:
        rt.close()
