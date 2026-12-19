"""Triage: junk rules first, local-only model enforcement, dedupe, history cutoff, no cloud fallback."""

from __future__ import annotations

import time

import pytest

from jaeger_memory.intake import (
    CloudModelRefused,
    ModelUnavailable,
    OllamaClient,
    TriageEngine,
    TRIAGE_JUNK,
    TRIAGE_KNOWLEDGE,
    TRIAGE_PENDING,
    content_hash,
)


def _seed(store, *, source: str = "mail", source_id: str = "m1", text: str = "body", title: str = "subject", ts: float = 0.0, lane: str = "live", people=None):
    store.commit_items(
        cursor={"after": source_id},
        items=[{"source": source, "source_id": source_id, "text": text, "title": title, "ts": ts, "people": people or [], "lane": lane}],
        source=source,
        lane=lane,
    )
    return store.item_by_source_id(source, source_id)


def test_junk_rules_run_before_the_model(store, fake_model) -> None:
    engine = TriageEngine(store, client=fake_model)
    newsletter = _seed(store, source_id="n1", title="Weekly newsletter", text="unsubscribe here", ts=time.time())
    receipt = _seed(store, source_id="r1", title="Your receipt", text="receipt for order confirmation", ts=time.time())
    assert engine.triage_item(newsletter).state == TRIAGE_JUNK
    assert engine.triage_item(receipt).state == TRIAGE_JUNK
    assert fake_model.calls == [], "junk must never spend a model call"


def test_actionable_item_is_triaged_action_and_old_history_is_knowledge_only(store) -> None:
    class Model:
        def __init__(self) -> None:
            self.calls = 0

        def generate(self, *, model: str, prompt: str) -> str:
            self.calls += 1
            return '{"label":"action","confidence":0.9,"action":{"kind":"reply","summary":"confirm parts"},"knowledge":[]}'

    model = Model()
    engine = TriageEngine(store, client=model, action_cutoff_days=14)

    fresh = _seed(store, source_id="fresh", text="please confirm", ts=time.time() - 60)
    verdict = engine.triage_item(fresh)
    assert verdict.state == "action" and verdict.payload["action"]["kind"] == "reply"

    old = _seed(store, source_id="old", text="please confirm the older order", ts=time.time() - 40 * 86_400)
    verdict = engine.triage_item(old)
    assert verdict.state == TRIAGE_KNOWLEDGE
    assert "action" not in verdict.payload, "old history must not create a task"
    assert verdict.payload["reason"] == "history_knowledge_only"
    assert verdict.rule == "history_cutoff"

    backfill = _seed(store, source_id="bf", text="please confirm the backfilled order", ts=time.time(), lane="backfill")
    assert engine.triage_item(backfill).state == TRIAGE_KNOWLEDGE


def test_cloud_and_hosted_models_are_refused_before_any_request(store) -> None:
    for bad in ("qwen3.5:9b:cloud", "qwen3:14b-cloud", "gpt-4o", "claude-3-5", "cloud-llama"):
        with pytest.raises(CloudModelRefused):
            TriageEngine(store, model=bad, client=None)
        with pytest.raises(CloudModelRefused):
            TriageEngine(store, model=bad, client=object())
    with pytest.raises(CloudModelRefused):
        OllamaClient("localhost", 11434, api_key="paid-key")
    with pytest.raises(CloudModelRefused):
        TriageEngine(store, model="qwen3.5:9b", host="10.0.0.5")
    with pytest.raises(CloudModelRefused):
        TriageEngine(store, model="")


def test_local_model_downtime_leaves_item_pending(store) -> None:
    class Down:
        def generate(self, *, model: str, prompt: str) -> str:
            raise ModelUnavailable("local model unreachable")

    item = _seed(store, source_id="d1", text="hello", ts=time.time())
    verdict = TriageEngine(store, client=Down()).triage_item(item)
    assert verdict.state == TRIAGE_PENDING
    assert store.item(item["item_id"])["triage_state"] == TRIAGE_PENDING
    assert store.pending_items(), "the item must still be waiting for a local model"


def test_unparseable_model_output_is_error_and_retryable(store) -> None:
    class Garbage:
        def generate(self, *, model: str, prompt: str) -> str:
            return "not json at all"

    item = _seed(store, source_id="g1", text="hello", ts=time.time())
    engine = TriageEngine(store, client=Garbage())
    assert engine.triage_item(item).state == "error"
    assert engine.retry_errors() == 1
    assert store.item(item["item_id"])["triage_state"] == TRIAGE_PENDING


def test_duplicate_content_is_linked_not_retriaged(store) -> None:
    class Once:
        def __init__(self) -> None:
            self.calls = 0

        def generate(self, *, model: str, prompt: str) -> str:
            self.calls += 1
            return '{"label":"knowledge","confidence":0.8,"knowledge":[{"subject":"Droid","section":"concepts","fact":"Parts confirmed"}]}'

    model = Once()
    engine = TriageEngine(store, client=model)
    first = _seed(store, source_id="mail-1", text="identical body text", ts=time.time())
    engine.triage_item(first)
    assert model.calls == 1

    second = _seed(store, source="notes", source_id="note-1", text="identical body text", ts=time.time())
    verdict = engine.triage_item(second)
    assert model.calls == 1, "a duplicate must be linked, not re-triaged"
    assert verdict.payload["duplicate_of"] == first["item_id"]
    assert verdict.state == TRIAGE_KNOWLEDGE
    assert content_hash("identical body text") == second["content_hash"]


def test_triage_prompt_contains_only_redacted_truncated_text(store, fake_model) -> None:
    item = _seed(store, source_id="s1", text=f"token sk-PLANTEDSECRET1234567890 end " + "x" * 20_000, ts=time.time())
    engine = TriageEngine(store, client=fake_model)
    engine.triage_item(item)
    prompt = fake_model.calls[0]["prompt"]
    assert "PLANTEDSECRET" not in prompt, "the model input must be redacted"
    assert len(prompt) < 12_000, "the model input must be truncated"


def test_every_model_call_targets_the_local_model_id(store) -> None:
    class Recorder:
        def __init__(self) -> None:
            self.models: list[str] = []

        def generate(self, *, model: str, prompt: str) -> str:
            self.models.append(model)
            return '{"label":"knowledge","confidence":0.5,"knowledge":[]}'

    recorder = Recorder()
    engine = TriageEngine(store, client=recorder)
    engine.triage_item(_seed(store, source_id="m1", text="hi", ts=time.time()))
    assert recorder.models == ["qwen3.5:9b"]
    assert engine.model == "qwen3.5:9b"
