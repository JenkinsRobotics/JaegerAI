"""Ultra throttling through the real model, recovery ladder, SQLite, and chat events."""

import json
import time
from contextlib import contextmanager
from datetime import UTC, datetime

import httpx
import pytest
from jaeger_gateway import GatewayStore, SessionEventHub
from jaeger_gateway.canonical_ws_helpers import translate_hub_event
from jaeger_gateway.contracts.events import MessageCompletePayload
from jaeger_gateway.coordinator import RunCoordinator
from jaeger_gateway.model_failure import (
    ProviderBoundary,
    ProviderFailed,
    provider_failure,
)
from jaeger_loop import AgentLoop, classify_provider_error
from jaeger_models import ultra_oauth as google
from jaeger_models.intelligence_manager import IntelligenceUsageManager
from jaeger_models.ultra_allowance import UltraAllowanceExhausted
from jaeger_models.ultra_interactions import UltraModel
from jaeger_tools import ToolRegistry

MODEL = "google-ai-ultra:gemini-4-neon"
MONTHLY = "You've reached your monthly Google AI Ultra allowance in third-party apps. private-detail"


@pytest.fixture
def plan(tmp_path, monkeypatch):
    config = tmp_path / "secrets" / "ultra_desktop.json"
    config.parent.mkdir(mode=0o700)
    config.write_text(json.dumps({"installed": {"client_id": "test.invalid"}}))
    config.chmod(0o600)
    monkeypatch.setattr(google, "APPROVED_CLIENTS", frozenset({"test.invalid"}))
    google.save(tmp_path, {"client_id": "test.invalid", "access_token": "fake", "refresh_token": "unused",
                               "key": "unused", "scope": " ".join(google.SCOPES), "subject": "sample",
                               "expires_at": time.time() + 3500, "deadline": time.time() + 86400})
    return UltraModel(MODEL, tmp_path, 1)


def respond(monkeypatch, error, usage=None, retry_after="30"):
    calls = []

    @contextmanager
    def stream(method, url, **kwargs):
        assert url.endswith("interactions:createPerUserQuota")
        calls.append(method)
        yield httpx.Response(429, json=[{"error": error}], headers={"Retry-After": retry_after})

    def get(url, **kwargs):
        assert url.endswith(":getUsagePerUserQuota")
        assert kwargs["headers"]["Authorization"] == "Bearer fake"
        calls.append("GET")
        return httpx.Response(200, json=usage) if usage else httpx.Response(404)

    monkeypatch.setattr(httpx, "stream", stream)
    monkeypatch.setattr(httpx, "get", get)
    return calls


def test_coordinator_stops_monthly_limit_and_persists_reset(tmp_path, monkeypatch, plan):
    reset = int(time.time()) + 3600
    stamp = datetime.fromtimestamp(reset, UTC).isoformat()
    calls = respond(monkeypatch, {"message": MONTHLY}, {"remainingPercentage": 0, "resetTime": stamp})
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    hub = SessionEventHub()
    sid = store.create_session(title="Monthly test", workspace=str(tmp_path))["session_id"]
    loop = AgentLoop(model=plan, tools=ToolRegistry(workspace=tmp_path), middlewares=[ProviderBoundary()],
                     auto_recovery_cycles=3, auto_recovery_schedule=(0.001,), liveness_timeout_s=0)

    def execute(session_id, prompt, generation, hub, images):
        try:
            return loop.run_turn(prompt)
        except ProviderFailed as exc:
            return exc.result

    coordinator = RunCoordinator(store=store, hub=hub, executor=execute)
    try:
        rid, future = coordinator.submit(sid, "Hello")
        result = future.result(timeout=5)
        assert result["error_code"] == "ultra_allowance_exhausted"
        assert result["reset_at"] == reset and result["retryable"] is False
        local = datetime.fromtimestamp(reset).astimezone()
        assert local.strftime("%b %d, %Y at %I:%M %p %Z") in result["content"]
        assert "private-detail" not in json.dumps(result)
        event = next(e for e in hub.replay_after(sid) if e["event"] == "run.failed")
        translated = translate_hub_event(event)
        assert translated is not None
        name, payload, _ = translated
        assert name == "message.complete"
        frame = MessageCompletePayload.model_validate(payload)
        assert frame.retryable is False and frame.request_id == rid and frame.content == result["content"]
        assert not any(e["event"] == "turn.recovery_wait" for e in hub.replay_after(sid))
    finally:
        coordinator.close()
    ledger = IntelligenceUsageManager(tmp_path / "intelligence_usage.sqlite3")
    assert ledger.usage_summary()["active_reservations"] == 0
    connection = ledger.get_connection("google-ai-ultra")
    assert connection and connection["quota_reset_at"] == reset
    assert calls == ["POST", "GET"]
    monkeypatch.setattr(time, "time", lambda: reset - 1)
    with pytest.raises(UltraAllowanceExhausted):
        UltraModel("google-ai-ultra:gemini-4-carbon", tmp_path, 1).complete([])
    assert calls == ["POST", "GET"]
    monkeypatch.setattr(time, "time", lambda: reset)
    assert google.balance(tmp_path) == {}


@pytest.mark.parametrize("error", [
    {"message": "Rate limit exceeded for model Neon (tokens per month)"},
    {"details": [{"violations": [{"quotaId": "TokensPerMonth"}]}]},
    {"reason": "MONTHLY_ALLOWANCE_EXHAUSTED"},
    {"message": MONTHLY, "details": [None, 42, {"metadata": {"resetTime": "invalid"}}]},
])
def test_unknown_reset_no_invented_time_or_key_fallback(monkeypatch, plan, error):
    calls = respond(monkeypatch, error)
    with pytest.raises(UltraAllowanceExhausted) as caught:
        plan.complete([])
    assert not classify_provider_error(caught.value).transient
    result = provider_failure(caught.value)
    assert "Check allowance" in result["error"] and result["reset_at"] is None
    assert "30 seconds" not in result["error"] and "private-detail" not in result["error"]
    assert calls == ["POST", "GET"]


def test_explicit_reset_does_not_need_lookup(monkeypatch, plan):
    reset = int(time.time()) + 180
    stamp = datetime.fromtimestamp(reset, UTC).isoformat()
    calls = respond(monkeypatch, {"message": MONTHLY, "details": [{"metadata": {"resetTime": stamp}}]})
    with pytest.raises(UltraAllowanceExhausted) as caught:
        plan.complete([])
    assert calls == ["POST"] and caught.value.reset_at == reset
    monkeypatch.setattr(time, "time", lambda: reset)
    assert google.balance(plan.root) == {}

    @contextmanager
    def restored(method, url, **kwargs):
        calls.append(method)
        events = [
            {"event_type": "step.start", "step": {"type": "model_output"}},
            {"event_type": "step.delta", "delta": {"type": "text", "text": "Ready"}},
            {"event_type": "interaction.completed", "interaction": {"status": "completed"}},
        ]
        yield httpx.Response(200, text="".join("data: " + json.dumps(e) + "\n\n" for e in events))

    monkeypatch.setattr(httpx, "stream", restored)
    resumed = UltraModel(MODEL, plan.root, 1)
    assert calls == ["POST"]
    assert resumed.complete([{"role": "user", "content": "New turn"}])["content"] == "Ready"
    assert calls == ["POST", "POST"]


def test_long_retry_after_only_for_monthly_and_owner_recheck(monkeypatch, plan):
    respond(monkeypatch, {"message": MONTHLY}, retry_after="7200")
    with pytest.raises(UltraAllowanceExhausted) as caught:
        plan.complete([])
    assert caught.value.reset_at == pytest.approx(time.time() + 7200, abs=2)
    calls = respond(monkeypatch, {"message": "Requests per minute exceeded"}, {"remainingPercentage": 70})
    assert google.check_balance(plan.root)
    with pytest.raises(RuntimeError, match="HTTP 429") as transient:
        plan.complete([])
    assert calls == ["GET", "POST"]
    assert classify_provider_error(transient.value).transient
    assert provider_failure(transient.value)["error_code"] == "rate_limit"


@pytest.mark.parametrize("remaining", [0, 40])
def test_ambiguous_429_checks_balance_once(monkeypatch, plan, remaining):
    calls = respond(monkeypatch, {"status": "RESOURCE_EXHAUSTED"}, {"remainingPercentage": remaining})
    with pytest.raises(RuntimeError) as caught:
        plan.complete([])
    assert isinstance(caught.value, UltraAllowanceExhausted) == (remaining == 0)
    assert calls == ["POST", "GET"]


def test_late_failure_does_not_suspend_new_account(monkeypatch, plan):
    def replace_account(url, **kwargs):
        record = json.loads(google.grant_path(plan.root).read_text())
        google.save(plan.root, {**record, "subject": "new", "access_token": "new"})
        return httpx.Response(200, json={"remainingPercentage": 0})

    respond(monkeypatch, {"message": MONTHLY})
    monkeypatch.setattr(httpx, "get", replace_account)
    with pytest.raises(UltraAllowanceExhausted):
        plan.complete([])
    assert google.balance(plan.root) == {}


def test_approved_desktop_with_web_export(monkeypatch, plan):
    config = plan.root / "secrets" / "ultra_web.json"
    config.write_text(json.dumps({"web": {"client_id": "old.invalid", "client_secret": "old",
                                          "redirect_uris": [google.web_callback()]}}))
    config.chmod(0o600)
    monkeypatch.delenv("JAEGER_ULTRA_WEB_CLIENT_SHA256", raising=False)
    assert google.registration(plan.root) == {"client_id": "test.invalid"}
    assert google.begin(plan.root, 32123).redirect_uri == "http://127.0.0.1:32123/oauth2callback"
    monkeypatch.setenv("JAEGER_ULTRA_WEB_CLIENT_SHA256", "invalid")
    assert not google.registration(plan.root)
    monkeypatch.setattr(google, "APPROVED_CLIENTS", frozenset())
    monkeypatch.delenv("JAEGER_ULTRA_WEB_CLIENT_SHA256")
    assert not google.registration(plan.root)


def test_missing_method_and_recovery_preserve_google_account(monkeypatch, plan):
    from types import SimpleNamespace

    import jaeger_models
    from jaeger_gateway.runtime_modules.model_visibility import (
        subscription_provider_rows,
    )
    from jaeger_models.ultra_interactions import PlanAccessDenied

    monkeypatch.setattr(jaeger_models, "discover_cli_subscription_models", list)
    rt = SimpleNamespace(state_dir=plan.root)

    def row():
        rows = subscription_provider_rows(rt, disconnected_ids=set())
        return next(r for r in rows if r["id"] == "google-ai-ultra")

    missing = {"error": {"status": "NOT_FOUND", "message": "Method not found."}}

    @contextmanager
    def stream(*args, **kwargs):
        yield httpx.Response(404, json=[missing])

    assert "ready" not in row()["detail"]
    monkeypatch.setattr(httpx, "stream", stream)
    with pytest.raises(PlanAccessDenied) as caught:
        plan.complete([{"role": "user", "content": "Hello"}])
    assert provider_failure(caught.value)["retryable"] is False
    assert row()["connected"] and not row()["available"]
    assert "404" in row()["plan_advisory"]
    assert google.plan_status(plan.root) == "chat_missing"
    google.record_chat_access(plan.root, "unrelated", verified=True)
    assert google.plan_status(plan.root) == "chat_missing"
    monkeypatch.setattr(httpx, "get", lambda *a, **kw: httpx.Response(200, json={"remainingPercentage": 50}))
    assert google.check_balance(plan.root)
    assert row()["available"] and "ready" not in row()["detail"]
    google.record_chat_access(plan.root, "fake", verified=True)
    monkeypatch.setattr(httpx, "get", lambda *a, **kw: httpx.Response(404, json=missing))
    assert not google.check_balance(plan.root)
    assert google.plan_status(plan.root) == "quota_missing"
    assert row()["available"] and "404" in row()["plan_advisory"]
    assert google.balance(plan.root) == {}
    google.logout(plan.root)
    assert google.plan_status(plan.root) == "signed_out"
