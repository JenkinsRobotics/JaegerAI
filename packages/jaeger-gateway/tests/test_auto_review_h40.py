"""Focused tests for G14/H40: approval modes, local JEV Auto-review, unattended policy, and history."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_gateway.runtime_modules.approval_coordinator import request_tool_approval, run_auto_review
from jaeger_gateway.runtime_modules.approval_policy import normalize_auto_review_config



class _StubScorer:
    def __init__(self, prob: float | None = None, *, error: Exception | None = None) -> None:
        self.prob = prob
        self.error = error
        self.prompts: list[str] = []

    def score_yes_prob(self, prompt: str) -> float:
        self.prompts.append(prompt)
        if self.error is not None:
            raise self.error
        assert self.prob is not None
        return self.prob


@asynccontextmanager
async def gateway(tmp_path, monkeypatch, *, timeout: float = 0.6):
    monkeypatch.setenv("JAEGER_APPROVAL_TIMEOUT_S", str(timeout))
    (tmp_path / "work").mkdir(exist_ok=True)
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path / "work")
    rt.store.main_chat_session()
    try:
        async with TestClient(TestServer(rt.build_app(serve_ui=False))) as client:
            yield rt, client
    finally:
        rt.close()


def _proposal(tool_name="shell", *, arguments=None, tier="write_local", actor="owner:local", tainted=False, tool_source=""):
    return SimpleNamespace(
        tool_name=tool_name,
        tier=tier,
        arguments=arguments if arguments is not None else {"command": "echo hi"},
        context={"tainted": tainted, "owner_prompt": "run safe check"},
        actor=actor,
        session_id="sess_test",
        tool_source=tool_source,
    )


def test_normalize_auto_review_config_validation():
    cfg = normalize_auto_review_config({"enabled": True, "min_confidence": 0.8, "unattended_policy": "auto_review"})
    assert cfg["enabled"] is True
    assert cfg["min_confidence"] == 0.8
    assert cfg["tainted_confidence"] == 0.95
    assert cfg["unattended_policy"] == "auto_review"

    with pytest.raises(ValueError, match="enabled"):
        normalize_auto_review_config({"enabled": "yes"})
    with pytest.raises(ValueError, match="unattended_policy"):
        normalize_auto_review_config({"unattended_policy": "yolo"})
    with pytest.raises(ValueError, match="min_confidence"):
        normalize_auto_review_config({"min_confidence": 0.2})
    with pytest.raises(ValueError, match="Unsupported"):
        normalize_auto_review_config({"bogus": 1})


@pytest.mark.asyncio
async def test_execution_mode_persists_auto_review_config(tmp_path, monkeypatch):
    async with gateway(tmp_path, monkeypatch) as (rt, client):
        r0 = await client.get("/v1/execution-mode")
        assert r0.status == 200
        d0 = await r0.json()
        assert d0["auto_review"]["enabled"] is False
        assert d0["auto_review"]["unattended_policy"] == "ask"

        r1 = await client.put(
            "/v1/execution-mode",
            json={
                "autonomy_mode": "auto_accept_edits",
                "auto_review": {
                    "enabled": True,
                    "min_confidence": 0.78,
                    "tainted_confidence": 0.96,
                    "unattended_policy": "deny",
                },
            },
        )
        assert r1.status == 200, await r1.text()
        d1 = await r1.json()
        assert d1["autonomy_mode"] == "auto_accept_edits"
        assert d1["auto_review"]["enabled"] is True
        assert d1["auto_review"]["min_confidence"] == 0.78
        assert d1["auto_review"]["tainted_confidence"] == 0.96
        assert d1["auto_review"]["unattended_policy"] == "deny"

        # Auto-review-only update preserves autonomy_mode
        r2 = await client.put("/v1/execution-mode", json={"auto_review": {"unattended_policy": "auto_review"}})
        assert r2.status == 200
        d2 = await r2.json()
        assert d2["autonomy_mode"] == "auto_accept_edits"
        assert d2["auto_review"]["unattended_policy"] == "auto_review"

        # Invalid auto_review rejected with 400
        r3 = await client.put("/v1/execution-mode", json={"auto_review": {"unattended_policy": "invalid"}})
        assert r3.status == 400

    # Reload runtime from same state_dir -> persists
    rt2 = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path / "work")
    try:
        assert rt2._autonomy_mode.value == "auto_accept_edits"
        assert rt2._auto_review_config["enabled"] is True
        assert rt2._auto_review_config["min_confidence"] == 0.78
        assert rt2._auto_review_config["unattended_policy"] == "auto_review"
    finally:
        rt2.close()


@pytest.mark.asyncio
async def test_auto_review_approves_safe_and_enforces_hard_invariants(tmp_path, monkeypatch):
    async with gateway(tmp_path, monkeypatch) as (rt, client):
        await client.put(
            "/v1/execution-mode",
            json={"autonomy_mode": "auto_accept_edits", "auto_review": {"enabled": True, "min_confidence": 0.75}},
        )
        rt._auto_review_scorer = _StubScorer(0.92)

        # Safe shell command approved by local JEV scorer in auto_accept_edits mode
        verdict = SimpleNamespace(reason="Needs approval")
        ok = await asyncio.to_thread(request_tool_approval, rt, _proposal("shell", arguments={"command": "ls -la"}), verdict)
        assert ok is True

        # Tainted turn requires >= 0.95 confidence, so 0.92 fails closed
        approved, reason, _ = run_auto_review(rt, _proposal("shell", tainted=True), dry_run=True)
        assert approved is False
        assert "jev_requires_owner" in reason

        # Scorer error fails closed
        rt._auto_review_scorer = _StubScorer(error=RuntimeError("offline"))
        approved_err, reason_err, _ = run_auto_review(rt, _proposal("shell"), dry_run=True)
        assert approved_err is False
        assert reason_err.startswith("jev_review_error:")

        # Restore high-confidence scorer and verify hard invariants NEVER pass
        rt._auto_review_scorer = _StubScorer(0.99)

        # External-effect tool (send_message / spend_money) NEVER auto-approved
        ap_ext, r_ext, _ = run_auto_review(rt, _proposal("send_email", tier="external_effect", arguments={"to": "a@b.com"}), dry_run=True)
        assert ap_ext is False
        assert r_ext == "external_action_requires_owner_approval"

        # Catastrophic shell command NEVER auto-approved
        ap_cat, r_cat, _ = run_auto_review(rt, _proposal("shell", arguments={"command": "rm -rf /"}), dry_run=True)
        assert ap_cat is False
        assert r_cat == "blocked_by_safety_floor"

        # Explicit owner block rule NEVER auto-approved
        rt.permission_rules.add_rule(tool_name="shell", arguments={"command": "curl https://example.com"}, effect="block")
        ap_blk, r_blk, _ = run_auto_review(rt, _proposal("shell", arguments={"command": "curl https://example.com"}), dry_run=True)
        assert ap_blk is False
        assert r_blk == "blocked_by_owner_rule"

        # ASK_ON_WRITE mode NEVER auto-approved
        await client.put("/v1/execution-mode", json={"autonomy_mode": "ask_on_write"})
        ap_ask, r_ask, _ = run_auto_review(rt, _proposal("shell"), dry_run=True)
        assert ap_ask is False
        assert r_ask == "mode_requires_owner_approval"


@pytest.mark.asyncio
async def test_unattended_deny_policy_and_api_endpoints(tmp_path, monkeypatch):
    async with gateway(tmp_path, monkeypatch, timeout=5.0) as (rt, client):
        await client.put(
            "/v1/execution-mode",
            json={"autonomy_mode": "ask_on_write", "auto_review": {"enabled": False, "unattended_policy": "deny"}},
        )
        # Ensure no live UI poll
        rt._last_ui_approval_poll_at = 0.0
        verdict = SimpleNamespace(reason="Approval required")

        # Should immediately deny without waiting 5s timeout
        t0 = asyncio.get_event_loop().time()
        ok = await asyncio.to_thread(request_tool_approval, rt, _proposal("shell"), verdict)
        elapsed = asyncio.get_event_loop().time() - t0
        assert ok is False
        assert elapsed < 1.5

        # History endpoint exposes recent auto-review / unattended decisions
        rh = await client.get("/v1/approvals/history?limit=10")
        assert rh.status == 200
        dh = await rh.json()
        assert dh["ok"] is True
        assert any(d["reason"] == "unattended_policy_deny" for d in dh["auto_review_decisions"])

        # Dry-run test endpoint evaluates without mutating audit history
        await client.put("/v1/execution-mode", json={"autonomy_mode": "auto_accept_edits"})
        rt._auto_review_scorer = _StubScorer(0.88)
        before_count = len(rt.auto_review_audit.list_recent(limit=50))
        rt_resp = await client.post(
            "/v1/approvals/auto-review/test",
            json={"tool_name": "shell", "arguments": {"command": "pytest -q"}, "owner_prompt": "run tests"},
        )
        assert rt_resp.status == 200
        dt = await rt_resp.json()
        assert dt["ok"] is True
        assert dt["approved"] is True
        assert "jev_auto_approved" in dt["reason"]
        assert dt["decision"]["dry_run"] is True
        assert len(rt.auto_review_audit.list_recent(limit=50)) == before_count
