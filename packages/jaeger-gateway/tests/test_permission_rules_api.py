"""Tests for H42 user-editable permission rules and past-approval mining API."""

from __future__ import annotations

from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway import ModularGatewayRuntime
from jaeger_gateway.permissions import OwnerPermissionAllowlist
from jaeger_gateway.store import MAIN_CHAT_SESSION_ID


def test_update_rule_and_mine_approval_suggestions(tmp_path: Path) -> None:
    allowlist = OwnerPermissionAllowlist(tmp_path)
    r1 = allowlist.add_rule(tool_name="shell", pattern="shell:pytest", summary="Run pytest")
    r2 = allowlist.add_rule(tool_name="shell", pattern="shell:git", summary="Run git")

    updated = allowlist.update_rule(r1["rule_id"], effect="block", summary="Block pytest")
    assert updated is not None
    assert updated["effect"] == "block"
    assert updated["label"] == "Block pytest"
    assert allowlist.match_block("shell", {"command": "pytest -q"}) is not None

    with pytest.raises(ValueError, match="duplicate pattern"):
        allowlist.update_rule(r1["rule_id"], pattern=r2["pattern"])

    with pytest.raises(ValueError, match="effect"):
        allowlist.update_rule(r1["rule_id"], effect="maybe")

    assert allowlist.update_rule("perm_missing", summary="Nope") is None

    approvals = [
        # Repeated approved npm command -> should be suggested
        {"tool_name": "shell", "status": "approved", "decision": "allow", "prompt": "Needs approval\nAction: shell(npm test)", "resolved_at": 100.0},
        {"tool_name": "shell", "status": "approved", "decision": "allow_once", "prompt": "Needs approval\nAction: shell(npm run build)", "resolved_at": 120.0},
        # Already covered by shell:git -> should be excluded
        {"tool_name": "shell", "status": "approved", "decision": "allow", "prompt": "Needs approval\nAction: shell(git status)", "resolved_at": 130.0},
        {"tool_name": "shell", "status": "approved", "decision": "allow", "prompt": "Needs approval\nAction: shell(git diff)", "resolved_at": 135.0},
        # Denied approvals -> excluded
        {"tool_name": "shell", "status": "denied", "decision": "deny", "prompt": "Needs approval\nAction: shell(rm foo)", "resolved_at": 140.0},
        {"tool_name": "shell", "status": "denied", "decision": "deny", "prompt": "Needs approval\nAction: shell(rm bar)", "resolved_at": 145.0},
        # External-effect tool -> never suggested
        {"tool_name": "send_email", "status": "approved", "decision": "allow", "prompt": "Action: send_email(to=a@b.c)", "resolved_at": 150.0},
        {"tool_name": "send_email", "status": "approved", "decision": "allow", "prompt": "Action: send_email(to=d@e.f)", "resolved_at": 155.0},
        # Catastrophic command -> never suggested
        {"tool_name": "shell", "status": "approved", "decision": "allow", "prompt": "Action: shell(rm -rf /)", "resolved_at": 160.0},
        {"tool_name": "shell", "status": "approved", "decision": "allow", "prompt": "Action: shell(rm -rf /)", "resolved_at": 165.0},
        # Schedule proposal -> not a permission rule
        {"tool_name": "schedule-proposal", "status": "approved", "decision": "approve", "prompt": "{}", "resolved_at": 170.0},
        {"tool_name": "schedule-proposal", "status": "approved", "decision": "approve", "prompt": "{}", "resolved_at": 175.0},
        # Only 1 occurrence -> excluded when min_count=2, included when min_count=1
        {"tool_name": "remote_exec", "status": "approved", "decision": "allow", "prompt": "SSH\nAction: remote_exec({'host': 'macbook', 'command': 'uptime'})", "resolved_at": 180.0},
    ]

    suggestions = allowlist.mine_approval_suggestions(approvals, min_count=2)
    assert len(suggestions) == 1
    assert suggestions[0]["pattern"] == "shell:npm"
    assert suggestions[0]["approved_count"] == 2
    assert suggestions[0]["effect"] == "allow"

    suggestions_min1 = allowlist.mine_approval_suggestions(approvals, min_count=1)
    patterns = {s["pattern"] for s in suggestions_min1}
    assert patterns == {"shell:npm", "remote_exec:macbook"}


@pytest.mark.asyncio
async def test_permission_rules_crud_and_mining_http_routes(tmp_path: Path) -> None:
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path / "ws")
    try:
        rt.store.main_chat_session()
        # Seed resolved approvals in the SQLite store
        for cmd in ("pytest -q", "pytest tests/test_a.py", "pytest tests/test_b.py"):
            row = rt.store.create_approval(
                MAIN_CHAT_SESSION_ID,
                "shell",
                f"Approve shell\nAction: shell({cmd})",
            )
            rt.store.resolve_approval(row["approval_id"], decision="allow")
        # Also seed a denied approval and an external-effect approval
        denied = rt.store.create_approval(MAIN_CHAT_SESSION_ID, "shell", "Approve\nAction: shell(curl http://x)")
        rt.store.resolve_approval(denied["approval_id"], decision="deny")
        for _ in range(2):
            ext = rt.store.create_approval(MAIN_CHAT_SESSION_ID, "send_email", "Send\nAction: send_email(a)")
            rt.store.resolve_approval(ext["approval_id"], decision="allow")

        async with TestClient(TestServer(rt.build_app())) as client:
            # 1. Mine suggestions
            r_sug = await client.get("/v1/permissions/rules/suggestions?min_count=2")
            assert r_sug.status == 200
            sug_body = await r_sug.json()
            assert sug_body["ok"] is True
            assert sug_body["count"] == 1
            assert sug_body["suggestions"][0]["pattern"] == "shell:pytest"
            assert sug_body["suggestions"][0]["approved_count"] == 3

            # Bad min_count -> 400
            r_bad_min = await client.get("/v1/permissions/rules/suggestions?min_count=abc")
            assert r_bad_min.status == 400

            # 2. Create rule from suggestion via POST /v1/permissions/rules
            r_create = await client.post(
                "/v1/permissions/rules",
                json={
                    "tool_name": "shell",
                    "pattern": "shell:pytest",
                    "label": "Allow local pytest runs",
                    "effect": "allow",
                },
            )
            assert r_create.status == 200
            created = (await r_create.json())["rule"]
            assert created["pattern"] == "shell:pytest"
            assert created["effect"] == "allow"
            rid = created["rule_id"]

            # Once created, suggestion disappears from mining results
            r_sug2 = await client.get("/v1/permissions/rules/suggestions?min_count=2")
            assert (await r_sug2.json())["count"] == 0

            # Catastrophic allow rule is rejected with 400
            r_cat = await client.post(
                "/v1/permissions/rules",
                json={"tool_name": "shell", "arguments": {"command": "rm -rf /"}, "effect": "allow"},
            )
            assert r_cat.status == 400

            # Create a second rule to test duplicate-pattern conflict on PATCH
            r_create2 = await client.post(
                "/v1/permissions/rules",
                json={"pattern": "shell:ruff", "label": "Allow ruff", "effect": "allow"},
            )
            assert r_create2.status == 200
            rid2 = (await r_create2.json())["rule"]["rule_id"]

            # 3. Edit rule via PATCH /v1/permissions/rules/{rule_id}
            r_patch = await client.patch(
                f"/v1/permissions/rules/{rid}",
                json={"effect": "block", "label": "Block pytest"},
            )
            assert r_patch.status == 200
            patched = (await r_patch.json())["rule"]
            assert patched["effect"] == "block"
            assert patched["label"] == "Block pytest"

            # Duplicate pattern on PATCH -> 409
            r_dup = await client.patch(
                f"/v1/permissions/rules/{rid2}",
                json={"pattern": "shell:pytest"},
            )
            assert r_dup.status == 409

            # Empty PATCH -> 400; missing rule -> 404
            assert (await client.patch(f"/v1/permissions/rules/{rid}", json={})).status == 400
            assert (await client.patch("/v1/permissions/rules/perm_nope", json={"effect": "allow"})).status == 404

            # Verify delete still works
            assert (await client.delete(f"/v1/permissions/rules/{rid2}")).status == 200

        # Non-owner caller cannot create, edit, or mine rules
        from aiohttp import web
        from jaeger_gateway.routes_helpers import ACTOR_KEY

        @web.middleware
        async def _force_external(request: web.Request, handler):
            request[ACTOR_KEY] = "external:guest"
            return await handler(request)

        ext_app = rt.build_app()
        ext_app.middlewares.append(_force_external)
        async with TestClient(TestServer(ext_app)) as ext_client:
            assert (await ext_client.post("/v1/permissions/rules", json={"pattern": "shell:ls"})).status == 403
            assert (await ext_client.patch(f"/v1/permissions/rules/{rid}", json={"effect": "allow"})).status == 403
            assert (await ext_client.get("/v1/permissions/rules/suggestions")).status == 403
    finally:
        rt.close()
