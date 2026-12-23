"""Phase 7F.2 unit tests: privacy-safe prefix divergence diagnostics, Codex encrypted-reasoning replay, and sticky cache headers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jaeger_models.cache_health import (
    PrefixDivergenceTracker,
    compute_prefix_fingerprint,
)
from jaeger_models.codex_oauth import (
    _parse_completed_response,
    build_codex_responses_body,
    complete_codex_oauth,
)
from jaeger_models.invocation import complete_model


def test_prefix_divergence_tracker_is_privacy_safe_and_diagnoses_mutations() -> None:
    tracker = PrefixDivergenceTracker()
    secret_text = "SUPER_SECRET_API_TOKEN_DO_NOT_RECORD"
    tools = [{"type": "function", "name": "read_file", "parameters": {"type": "object"}}]

    fp1 = compute_prefix_fingerprint(
        provider="codex_oauth",
        model="gpt-6-sol",
        session_id="sess_1",
        prompt_cache_key="pck_abc",
        instructions=f"System with {secret_text}",
        tools=tools,
        input_items=[{"role": "user", "content": "Hello"}],
        now=1.0,
    )
    assert secret_text not in json.dumps(fp1.to_dict())
    assert tracker.record(fp1) is None

    # Append-only growth should NOT trigger divergence
    fp2 = compute_prefix_fingerprint(
        provider="codex_oauth",
        model="gpt-6-sol",
        session_id="sess_1",
        prompt_cache_key="pck_abc",
        instructions=f"System with {secret_text}",
        tools=tools,
        input_items=[{"role": "user", "content": "Hello"}, {"role": "assistant", "content": "Hi"}],
        now=2.0,
    )
    assert tracker.record(fp2) is None

    # Mutating instructions + tools + item 0 MUST diagnose all three reasons with zero secret leakage
    fp3 = compute_prefix_fingerprint(
        provider="codex_oauth",
        model="gpt-6-sol",
        session_id="sess_1",
        prompt_cache_key="pck_changed",
        instructions="Changed instructions",
        tools=[*tools, {"type": "function", "name": "shell", "parameters": {"type": "object"}}],
        input_items=[{"role": "user", "content": "Mutated"}, {"role": "assistant", "content": "Hi"}],
        now=3.0,
    )
    div = tracker.record(fp3)
    assert div is not None
    assert "cache_key_changed" in div.reasons
    assert "instructions_changed" in div.reasons
    assert "tools_changed" in div.reasons
    assert "input_prefix_mutated_at_0" in div.reasons
    assert secret_text not in json.dumps(div.to_dict())
    assert len(tracker.recent_events(session_id="sess_1")) == 1


def test_codex_oauth_captures_and_replays_encrypted_reasoning_and_canonical_args() -> None:
    parsed = _parse_completed_response(
        {
            "model": "gpt-6-sol",
            "output": [
                {
                    "type": "reasoning",
                    "id": "rs_123",
                    "encrypted_content": "gAAAA_opaque_blob",
                    "summary": [{"type": "summary_text", "text": "Checking files"}],
                },
                {
                    "type": "function_call",
                    "call_id": "call_1",
                    "name": "read_file",
                    "arguments": '{"b":2,"a":1}',
                },
            ],
            "usage": {"input_tokens": 1000, "output_tokens": 50, "input_tokens_details": {"cached_tokens": 800}},
        },
        model_id="codex:gpt-6-sol",
        model_slug="gpt-6-sol",
        streamed_text=[],
        streamed_thinking=[],
    )
    assert len(parsed["codex_reasoning_items"]) == 1
    assert parsed["codex_reasoning_items"][0]["_issuer_model"] == "gpt-6-sol"

    # Same model replays reasoning cleanly (without private _issuer_model key) right before function_call
    messages = [
        {"role": "system", "content": "You are Jaeger."},
        {"role": "user", "content": "Inspect app.py"},
        {
            "role": "assistant",
            "content": "",
            "codex_reasoning_items": parsed["codex_reasoning_items"],
            "tool_calls": parsed["tool_calls"],
        },
        {"role": "tool", "tool_call_id": "call_1", "content": "file body"},
    ]
    body = build_codex_responses_body("gpt-6-sol", messages, session_id="sess_alpha", reasoning_effort="medium")
    assert body["include"] == ["reasoning.encrypted_content"]
    assert body["reasoning"] == {"effort": "medium", "summary": "auto"}
    assert body["prompt_cache_key"].startswith("pck_")
    assert body["input"][1]["type"] == "reasoning"
    assert "_issuer_model" not in body["input"][1]
    assert body["input"][2]["type"] == "function_call"
    assert body["input"][2]["arguments"] == '{"a":1,"b":2}'

    # Different model MUST skip foreign encrypted reasoning blob (prevents HTTP 400 on mid-chat switch)
    body_other = build_codex_responses_body("gpt-5.6-sol", messages, session_id="sess_alpha")
    assert all(it.get("type") != "reasoning" for it in body_other["input"])


def test_codex_oauth_sends_sticky_session_headers_and_retries_on_encrypted_blob_400(tmp_path: Path, monkeypatch: Any) -> None:
    auth = tmp_path / "auth.json"
    auth.write_text(json.dumps({"tokens": {"access_token": "tok_1", "account_id": "acct_1"}}), encoding="utf-8")

    captured_headers: list[dict[str, str]] = []
    captured_bodies: list[dict[str, Any]] = []

    class _Resp:
        def __init__(self, status: int, lines: list[str], body_txt: str = "") -> None:
            self.status_code = status
            self._lines = lines
            self._body_txt = body_txt

        def __enter__(self) -> _Resp:
            return self

        def __exit__(self, *_a: Any) -> None:
            return None

        def read(self) -> bytes:
            return self._body_txt.encode("utf-8")

        def iter_lines(self):
            yield from self._lines

    class _Client:
        def stream(self, _method: str, _url: str, *, headers: dict[str, str], json: dict[str, Any], timeout: Any):
            captured_headers.append(dict(headers))
            captured_bodies.append(dict(json))
            if len(captured_bodies) == 1:
                return _Resp(400, [], '{"error":"invalid_encrypted_content"}')
            done = {
                "type": "response.completed",
                "response": {
                    "model": "gpt-6-sol",
                    "output": [{"type": "message", "content": [{"type": "output_text", "text": "ok"}]}],
                    "usage": {"input_tokens": 500, "output_tokens": 10, "input_tokens_details": {"cached_tokens": 400}},
                },
            }
            return _Resp(200, [f"data: {__import__('json').dumps(done)}"])

    monkeypatch.setattr("jaeger_models.codex_oauth._get_codex_http_client", lambda: _Client())
    res = complete_codex_oauth(
        "codex:gpt-6-sol",
        "gpt-6-sol",
        [
            {"role": "system", "content": "Sys"},
            {"role": "user", "content": "Hi"},
            {
                "role": "assistant",
                "content": "",
                "codex_reasoning_items": [{"type": "reasoning", "encrypted_content": "stale", "_issuer_model": "gpt-6-sol"}],
            },
            {"role": "user", "content": "Next"},
        ],
        auth_path=auth,
        session_id="sess_sticky_77",
        reasoning_effort="medium",
    )
    assert res["content"] == "ok"
    assert len(captured_bodies) == 2
    assert captured_headers[0]["session_id"] == "sess_sticky_77"
    assert captured_headers[0]["x-client-request-id"] == "sess_sticky_77"
    assert captured_headers[0]["originator"] == "jaeger-ai"
    assert any(it.get("type") == "reasoning" for it in captured_bodies[0]["input"])
    assert all(it.get("type") != "reasoning" for it in captured_bodies[1]["input"])


def test_complete_model_negotiates_session_id_without_breaking_minimal_adapters() -> None:
    seen_rich: dict[str, Any] = {}

    class _RichModel:
        def complete(self, messages: Any, *, tools: Any = None, session_id: str | None = None) -> dict[str, Any]:
            seen_rich["session_id"] = session_id
            return {"content": "ok"}

    class _MinimalModel:
        def complete(self, messages: Any, *, tools: Any = None) -> dict[str, Any]:
            return {"content": "minimal"}

    assert complete_model(_RichModel(), [], tools=[], session_id="sess_99")["content"] == "ok"
    assert seen_rich["session_id"] == "sess_99"
    assert complete_model(_MinimalModel(), [], tools=[], session_id="sess_99")["content"] == "minimal"
