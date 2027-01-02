"""Phase 3 tests: XML tool-tag stream suppression, OAuth token refresh & caching, ACP session reuse, and CLI safety."""

from __future__ import annotations

import inspect
import json
from pathlib import Path
from typing import Any, Self

from jaeger_models.antigravity_acp import AntigravityAcpClient, AntigravityAcpModel
from jaeger_models.cli_subscription import CliSubscriptionModel
from jaeger_models.codex_oauth import complete_codex_oauth
from jaeger_models.providers import bind_stream_sink
from jaeger_models.structured_tools import ToolTagStreamFilter
from jaeger_models.xai_oauth import XaiOAuthModel


def test_tool_tag_stream_filter_suppresses_xml_across_arbitrary_chunk_splits() -> None:
    raw = (
        'Checking the file now.\n'
        '<jaeger_tool_calls>\n[{"name": "read_file", "arguments": {"path": "a.py"}}]\n</jaeger_tool_calls>\n'
        'All set.'
    )
    for step in (1, 3, 7, 19, len(raw)):
        filt = ToolTagStreamFilter(enabled=True)
        emitted: list[str] = []
        for i in range(0, len(raw), step):
            out = filt.feed(raw[i : i + step])
            if out:
                emitted.append(out)
        tail = filt.flush()
        if tail:
            emitted.append(tail)
        joined = "".join(emitted)
        assert "<jaeger_tool_calls>" not in joined
        assert "read_file" not in joined
        assert "Checking the file now." in joined
        assert "All set." in joined


def test_tool_tag_stream_filter_flushes_benign_angle_bracket_prose() -> None:
    filt = ToolTagStreamFilter(enabled=True)
    out = filt.feed("Compare x <jaeg") + filt.feed("er_name>") + filt.flush()
    assert out == "Compare x <jaeger_name>"


def test_xai_oauth_model_default_max_tokens_and_client_cache() -> None:
    sig = inspect.signature(XaiOAuthModel.complete)
    assert sig.parameters["max_tokens"].default == 16384

    tok = ["tok-1"]
    model = XaiOAuthModel("grok-4", token_provider=lambda: tok[0])
    c1 = model._get_client(tok[0])
    c2 = model._get_client(tok[0])
    assert c1 is c2
    tok[0] = "tok-2"
    c3 = model._get_client(tok[0])
    assert c3 is not c1


def test_claude_cli_command_disables_builtin_tools_and_session_persistence(monkeypatch: Any) -> None:
    monkeypatch.setattr("jaeger_models.cli_subscription._find_binary", lambda name: f"/usr/bin/{name}")
    model = CliSubscriptionModel("claude:sonnet")
    cmd = model._build_command("hello")
    assert "--tools" in cmd and cmd[cmd.index("--tools") + 1] == ""
    assert "--permission-mode" in cmd and cmd[cmd.index("--permission-mode") + 1] == "plan"
    assert "--no-session-persistence" in cmd


def test_codex_cli_subscription_forwards_prompt_cache_key(monkeypatch: Any) -> None:
    captured: dict[str, Any] = {}

    def _fake_complete(*_args: Any, **kwargs: Any) -> dict[str, Any]:
        captured.update(kwargs)
        return {"content": "ok", "tool_calls": [], "usage": {}}

    monkeypatch.setattr("jaeger_models.cli_subscription.complete_codex_oauth", _fake_complete)
    model = CliSubscriptionModel("codex:gpt-6-sol")
    model.complete([{"role": "user", "content": "hi"}], session_id="sess_abc123")
    assert captured["prompt_cache_key"] == "sess_abc123"


def test_codex_oauth_refreshes_token_on_401_and_retries(tmp_path: Path, monkeypatch: Any) -> None:
    auth_file = tmp_path / "auth.json"
    auth_file.write_text(
        json.dumps({"tokens": {"access_token": "expired_tok", "refresh_token": "rt_123", "account_id": "acct_1"}}),
        encoding="utf-8",
    )
    calls: list[str] = []

    class _FakeStreamResp:
        def __init__(self, status: int, lines: list[str]) -> None:
            self.status_code = status
            self._lines = lines

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_a: object) -> None:
            return None

        def read(self) -> bytes:
            return b"unauthorized"

        def iter_lines(self) -> list[str]:
            return list(self._lines)

    class _FakePostResp:
        status_code = 200

        def json(self) -> dict[str, Any]:
            return {"access_token": "fresh_tok", "refresh_token": "rt_456"}

    class _FakeClient:
        def stream(self, _method: str, _url: str, *, headers: dict[str, str], **_kw: Any) -> _FakeStreamResp:
            calls.append(headers["Authorization"])
            if headers["Authorization"] == "Bearer expired_tok":
                return _FakeStreamResp(401, [])
            completed = {
                "type": "response.completed",
                "response": {
                    "model": "gpt-6-sol",
                    "output": [{"type": "message", "content": [{"type": "output_text", "text": "refreshed ok"}]}],
                    "usage": {"input_tokens": 10, "output_tokens": 4},
                },
            }
            return _FakeStreamResp(200, [f"data: {json.dumps(completed)}"])

        def post(self, _url: str, **_kw: Any) -> _FakePostResp:
            return _FakePostResp()

    monkeypatch.setattr("jaeger_models.codex_oauth._get_codex_http_client", lambda: _FakeClient())
    res = complete_codex_oauth(
        "codex:gpt-6-sol",
        "gpt-6-sol",
        [{"role": "user", "content": "ping"}],
        auth_path=auth_file,
    )
    assert res["content"] == "refreshed ok"
    assert calls == ["Bearer expired_tok", "Bearer fresh_tok"]
    persisted = json.loads(auth_file.read_text(encoding="utf-8"))
    assert persisted["tokens"]["access_token"] == "fresh_tok"
    assert persisted["tokens"]["refresh_token"] == "rt_456"


def test_antigravity_acp_suppresses_tool_xml_and_reuses_warm_session() -> None:
    """ACP model suppresses streamed <jaeger_tool_calls> XML and reuses session on incremental step 2."""
    sent_methods: list[tuple[str, Any]] = []
    client = AntigravityAcpClient(binary="/bin/true")
    client._ensure_started = lambda timeout_s=20.0: None  # type: ignore[method-assign]

    def _fake_send(payload: dict[str, Any]) -> None:
        sent_methods.append((str(payload.get("method") or ""), payload.get("params")))

    def _fake_wait(req_id: int, **kwargs: Any) -> dict[str, Any]:
        _ = req_id
        method = sent_methods[-1][0]
        if method == "session/new":
            return {"sessionId": "acp_sess_1"}
        if method == "session/set_model":
            return {}
        if method == "session/prompt":
            on_update = kwargs.get("on_update")
            if callable(on_update):
                for part in (
                    "Working... ",
                    "<jaeger_tool_",
                    'calls>[{"name":"read_file","arguments":{"path":"x.py"}}]</jaeger_',
                    "tool_calls>",
                    " Done.",
                ):
                    on_update({"update": {"sessionUpdate": "agent_message_chunk", "content": {"text": part}}})
            return {"usage": {"inputTokens": 12, "outputTokens": 6}}
        return {}

    client._send = _fake_send  # type: ignore[method-assign]
    client._wait_response = _fake_wait  # type: ignore[method-assign]

    model = AntigravityAcpModel("agy-acp:gemini-4-neon-high", client=client)
    tools = [{"name": "read_file", "description": "Read a file", "parameters": {"type": "object", "properties": {}}}]
    deltas: list[tuple[str, str]] = []

    with bind_stream_sink(lambda kind, txt: deltas.append((kind, txt))):
        msgs1 = [{"role": "user", "content": "Inspect x.py"}]
        res1 = model.complete(msgs1, tools=tools, session_id="gw_sess_1")
        msgs2 = [*msgs1, {"role": "assistant", "content": "Reading"}, {"role": "tool", "content": "x = 1"}]
        res2 = model.complete(msgs2, tools=tools, session_id="gw_sess_1")

    assert len(res1["tool_calls"]) == 1 and res1["tool_calls"][0]["name"] == "read_file"
    assert len(res2["tool_calls"]) == 1
    streamed = "".join(txt for kind, txt in deltas if kind == "text")
    assert "<jaeger_tool_calls>" not in streamed
    assert "read_file" not in streamed
    assert "Working..." in streamed and "Done." in streamed
    # Only ONE session/new across both steps — step 2 reused acp_sess_1 with incremental delta prompt!
    new_calls = [m for m, _p in sent_methods if m == "session/new"]
    prompt_calls = [p for m, p in sent_methods if m == "session/prompt"]
    assert len(new_calls) == 1
    assert len(prompt_calls) == 2
    assert "Inspect x.py" not in prompt_calls[1]["prompt"][0]["text"]
    assert "x = 1" in prompt_calls[1]["prompt"][0]["text"]


def test_grok_hosted_turn_preserves_jaeger_protocol_and_disables_cli_tools(monkeypatch):
    monkeypatch.setattr("jaeger_models.cli_subscription._find_binary", lambda name: f"/usr/bin/{name}")
    command = CliSubscriptionModel("grok:grok-4.7")._build_command("Read the project")
    assert "--disable-web-search" in command
    excluded = command[command.index("--disallowed-tools") + 1].split(",")
    assert {"glob", "search_tool", "read_file", "shell", "write_file", "CreatePlan"} <= set(excluded)
    assert command[command.index("--tools") + 1] == ""
    assert command[command.index("--max-turns") + 1] == "1"
    assert command[command.index("--permission-mode") + 1] == "plan"
    assert "--no-memory" in command and "--no-subagents" in command
    instructions = command[command.index("--system-prompt-override") + 1]
    assert "JAEGER TOOL PROTOCOL" in instructions and "completed history" in instructions
    assert "Read the project" not in instructions
