from types import SimpleNamespace as NS

import pytest
from jaeger_gateway import GatewayStore
from jaeger_gateway.runtime_modules.reactive_wake_coordinator import ReactiveWakeCoordinator


def system(path):
    store = GatewayStore(path)
    submitted = []
    def submit(sid, prompt, **kw):
        submitted.append(kw)
    runtime = NS(store=store, governor=NS(snapshot=dict), coordinator=NS(submit=submit))
    return runtime, ReactiveWakeCoordinator(runtime, debounce_s=60), submitted


def fire(wake, sid):
    timer = wake._timers[sid]
    timer.cancel()
    timer.function(*timer.args)


@pytest.mark.parametrize("title", ["Fix Python", "Summarize outcomes", "Review evidence"])
def test_restart_recovers_original_planner_once(tmp_path, title):
    db = tmp_path / "gateway.db"
    rt, wake, _ = system(db)
    sid = rt.store.main_chat_session()["session_id"]
    rt._subagent_meta = {"worker": {"planner_model": "codex:gpt-6.3-astra"}}
    wake.on_subagent_settled(origin_session=sid, origin=None, spawn_request_id="request", agent_id="worker",
                             role="worker", title=title, status="completed", verdict="complete", steps=2, summary="done")
    wake.close()
    _, recovered, sent = system(db)
    try:
        recovered.restore_reviews()
        fire(recovered, sid)
        assert len(sent) == 1 and sent[0]["client_controls"]["model"] == "codex:gpt-6.3-astra"
        assert sent[0]["owner_authenticated"] is False
        recovered.restore_reviews()
        assert not recovered._timers
    finally:
        recovered.close()


def test_stop_targets_only_exact_parent_request():
    from jaeger_gateway.runtime_modules.worker_reviews import stop_children
    calls = []
    rt = NS(_subagent_meta={"a": {"origin_session":"one", "spawn_request_id":"p"},
                              "b": {"origin_session":"one", "spawn_request_id":"q"},
                              "c": {"origin_session":"two", "spawn_request_id":"p"}},
            subagents=NS(cancel=lambda aid, reason: calls.append(aid)))
    stop_children(rt, "one", "p")
    assert calls == ["a"]


def test_cancelled_last_sibling_releases_only_live_reports(tmp_path):
    rt, wake, sent = system(tmp_path / "gateway.db")
    sid = rt.store.main_chat_session()["session_id"]
    common = dict(origin_session=sid, origin=None, spawn_request_id="req", role="worker",
                  title="test", verdict="complete", steps=1, summary="done")
    rt._subagent_meta = {"last": {"origin_session": sid, "spawn_request_id": "req"}}
    rt.subagents = NS(list_agents=lambda **kw: [{"agent_id": "last", "status": "running"}])
    try:
        wake.on_subagent_settled(**common, agent_id="first", status="completed")
        assert sid not in wake._timers
        wake.on_subagent_settled(**common, agent_id="last", status="cancelled")
        fire(wake, sid)
        assert len(sent) == 1 and not wake.reviews.pending()
    finally:
        wake.close()


def test_stale_review_does_not_discard_new_planner_report(tmp_path):
    rt, wake, sent = system(tmp_path / "gateway.db")
    sid = rt.store.main_chat_session()["session_id"]
    try:
        for key in ("stale", "current"):
            model = "codex:" + key
            rt.store.update_session_preferences(sid, model=model, workspace=None)
            rt._subagent_meta = {key: {"planner_model": model}}
            wake.on_subagent_settled(origin_session=sid, origin=None, spawn_request_id="req", agent_id=key,
                                     role="worker", title="test", status="completed", verdict="complete",
                                     steps=1, summary="done")
        fire(wake, sid)
        assert [o["client_controls"]["model"] for o in sent] == ["codex:current"]
        assert not wake.reviews.pending()
    finally:
        wake.close()


@pytest.mark.parametrize("summary,allowed", [("The answer is 697.", True), ("Contains an sk-example marker.", False)])
def test_review_wrapper_preserves_report_privacy(tmp_path, summary, allowed):
    from jaeger_authority import evaluate_cloud_egress
    rt, wake, _ = system(tmp_path / "gateway.db")
    sid = rt.store.main_chat_session()["session_id"]
    seen = []
    rt.coordinator.submit = lambda sid, prompt, **kw: seen.append(evaluate_cloud_egress(prompt).cloud_allowed)
    try:
        wake.on_subagent_settled(origin_session=sid, origin=None, spawn_request_id="req", agent_id="worker",
                                 role="worker", title="Arithmetic", status="completed", verdict="complete",
                                 steps=1, summary=summary)
        fire(wake, sid)
        assert seen == [allowed]
    finally:
        wake.close()


def test_private_review_without_local_model_does_not_report_connectivity_failure():
    from jaeger_gateway.model_failure import provider_failure
    result = provider_failure(PermissionError("Capability tier 'private-only' requires a local model (fail-closed)"))
    assert result["error_code"] == "local_model_required"
    assert not result["retryable"]
