"""Installed battery provider attribution, without real processes, ports or credentials."""

import io
import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from dev.benchmark import installed_gateway_battery as installed
from dev.benchmark import installed_omlx_relay as relay

MODEL = "Qwen4-35B-A3B-oQ3e-mtp"
KEY = "synthetic-test-credential"


def test_column_probe_is_opt_in():
    defaults = installed.selected_tasks(None)
    assert defaults == installed.battery.TASKS
    assert all(task.id != "column_labels" for task in defaults)
    (column,) = installed.selected_tasks(["column_labels"])
    assert column.max_seconds == 150 and column.max_tool_calls == 20


@pytest.mark.skipif(sys.platform != "darwin", reason="Needs native macOS sandbox")
@pytest.mark.parametrize("accept_unicode", [False, True])
def test_column_probe_distinguishes_ascii_from_uppercase_unicode(
    tmp_path, accept_unicode
):
    (task,) = installed.selected_tasks(["column_labels"])
    (tmp_path / "README.md").write_text(task.seed["README.md"])
    (tmp_path / "columns.py").write_text(
        "from itertools import product\n"
        "from string import ascii_uppercase\n"
        "names = [''.join(parts) for n in (1, 2, 3) for parts in product(ascii_uppercase, repeat=n)]\n"
        "lookup = {s:i for i,s in enumerate(names, 1)}\n"
        "def column_label(n):\n"
        "    if not 1 <= n <= len(names): raise ValueError\n"
        "    return names[n - 1]\n"
        "def column_number(s):\n"
        f"    if {accept_unicode} and s == 'Δ': return 852\n"
        "    if s not in lookup: raise ValueError\n"
        "    return lookup[s]\n"
    )
    checks, _ = installed.battery.grade(
        task, tmp_path, answer="Checked.", tools=["shell"], elapsed_s=1
    )
    assert checks["artifact"] is not accept_unicode
    assert checks["scope"]


def save_receipt(db, prompt, *, tools=("read_file", "shell"), field="tool_calls"):
    with closing(sqlite3.connect(db)) as conn:
        conn.executescript("""
            CREATE TABLE requests (request_id, session_id, status, admitted_prompt, result_json);
            CREATE TABLE messages (session_id, role, content, metadata_json);
        """)
        result = {"content": "saved answer", field: [{"tool": name} for name in tools]}
        conn.execute(
            "INSERT INTO requests VALUES ('request-1','sid','completed',?,?)",
            (prompt, json.dumps(result)),
        )
        conn.execute(
            "INSERT INTO messages VALUES ('sid','assistant','saved answer',?)",
            (json.dumps({"request_id": "request-1"}),),
        )
        conn.commit()


@pytest.fixture
def trial(monkeypatch, tmp_path):
    task_ids = [
        "stdlib_feature_hidden_cases",
        "cli_flag_feature",
        "long_pipeline_artifact",
    ]
    (tmp_path / "jaeger").touch()
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin/python").touch()
    folder = tmp_path / "trial"
    folder.mkdir()
    state = SimpleNamespace(
        fault="", launches=[], calls=[], folder=folder, preflights=0
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "battery",
            "--root",
            str(tmp_path),
            "--venv",
            str(tmp_path),
            "--omlx-model",
            MODEL,
            "--cases",
            *task_ids,
        ],
    )
    monkeypatch.setenv("OMLX_API_KEY", KEY)
    monkeypatch.setenv("OMLX_BASE_URL", "https://ignored.invalid")
    monkeypatch.setattr(installed.tempfile, "mkdtemp", lambda **_: str(folder))
    monkeypatch.setattr(installed.socket.socket, "bind", lambda *_: None)
    monkeypatch.setattr(
        installed.socket.socket, "getsockname", lambda *_: ("127.0.0.1", 15432)
    )
    monkeypatch.setattr(relay.OmlxRelay, "server_activate", lambda self: None)
    monkeypatch.setattr(relay.OmlxRelay, "serve_forever", lambda self: None)
    monkeypatch.setattr(relay.OmlxRelay, "shutdown", lambda self: None)

    def bind(server):
        server.server_port = 13245
        state.server = server

    def launch(*args, env, **kwargs):
        assert KEY not in str(env)
        assert env["OMLX_API_KEY"] == state.server.token
        assert env["OMLX_BASE_URL"] == "http://127.0.0.1:13245"
        assert env["OLLAMA_HOST"] == env["OMLX_BASE_URL"]
        assert env["JAEGER_MODEL"] == f"omlx:{MODEL}"
        directory = Path(env["JAEGER_STATE_DIR"]) / "run"
        directory.mkdir(parents=True)
        (directory / "gateway.lock").write_text(json.dumps({"port": 15432, "pid": os.getpid()}))
        (directory / "gateway-client.key").write_text("fixture-local-only")
        state.launches.append(env)

        def wait(timeout):
            if state.fault != "missing_receipt":
                save_receipt(
                    Path(env["JAEGER_STATE_DIR"]) / "modular_gateway.sqlite3",
                    state.prompt,
                    tools=state.tools,
                )
            return 0

        return SimpleNamespace(poll=lambda: None, terminate=lambda: None, wait=wait)

    class Endpoint:
        def __init__(self, host, port, timeout):
            assert host == "127.0.0.1"
            self.port = port

        def request(self, method, path, headers=None, body=None):
            if self.port == 11434:
                assert method == "GET" and path == "/api/ps" and not headers
                state.preflights += 1
                self.body = json.dumps(
                    {"models": [1] if state.fault == "busy" else []}
                ).encode()
                return
            assert (
                self.port == getattr(state, "port", 8000)
                and method == "POST"
                and path == relay.CHAT
            )
            assert headers["Authorization"] == f"Bearer {KEY}"
            assert json.loads(body)["model"] == MODEL
            state.calls.append(path)
            served = (
                "other"
                if state.fault == "mixed" and len(state.calls) % 2 == 0
                else MODEL
            )
            chunk = json.dumps(
                {"model": served, "choices": [{"delta": {"content": "ok"}}]}
            )
            self.body = f"data: {chunk}\n\ndata: [DONE]\n\n".encode()
            if len(state.calls) % 2 == 0:
                if state.fault == "provider_error":
                    self.body = f'data: {chunk}\n\ndata: {{"error":{{"message":"private abort reason"}}}}\n\ndata: [DONE]\n\n'.encode()
                elif state.fault == "truncated":
                    self.body = f"data: {chunk}\n\n".encode()
                elif state.fault == "keepalive_only":
                    self.body = self.body.replace(
                        b'"content": "ok"', b'"role": "assistant", "content": ""'
                    )
                elif state.fault == "abort":
                    self.body = self.body.replace(
                        b'"delta":', b'"finish_reason": "abort", "delta":'
                    )
                elif state.fault == "http_error":
                    self.status = 503

        def getresponse(self):
            data = io.BytesIO(self.body)
            data.status = getattr(self, "status", 200)
            return data

        def close(self):
            return

    def run_one(origin, model, provider, task, approve, offline_only):
        assert not approve and offline_only
        assert "OMLX_API_KEY" not in os.environ
        assert model == f"omlx:{MODEL}" and not provider
        env = state.launches[-1]
        path = Path(env["JAEGER_STATE_DIR"])
        import gateway_turn

        assert gateway_turn._auth(origin) == {"Authorization": "Bearer fixture-local-only"}
        with pytest.raises(ValueError, match="origin"):
            gateway_turn._auth("http://127.0.0.1:15433")
        (path / "model_routing.json").write_text(
            json.dumps({"primary": model, "primary_pinned": state.fault != "unpinned"})
        )
        state.prompt = task.prompt
        state.tools = list(task.required_tools)
        server = state.server
        prompt = "unrelated" if state.fault == "wrong_task" else task.prompt
        data = json.dumps(
            {
                "model": MODEL,
                "messages": [
                    {
                        "role": "user",
                        "content": "<system-reminder>\nfixture\n</system-reminder>\n\n"
                        + prompt,
                    }
                ],
                "tools": [] if state.fault == "no_tools" else [{"type": "function"}],
                "stream": True,
            }
        ).encode()
        raw = (
            f"POST {relay.CHAT} HTTP/1.0\r\nAuthorization: Bearer {server.token}\r\nContent-Length: {len(data)}\r\n\r\n".encode()
            + data
        )
        if state.fault != "stale" or len(state.launches) == 1:
            for _ in range(2):
                client = SimpleNamespace(
                    makefile=lambda *_: io.BytesIO(raw), sendall=lambda _: None
                )
                server.RequestHandlerClass(client, ("127.0.0.1", 1), server)
        return {
            "task": task.id,
            "status": "completed",
            "answer": "saved answer",
            "model": model,
            "tools": list(task.required_tools),
            "passed": True,
            "functional_passed": True,
            "seconds": 1,
        }

    monkeypatch.setattr(relay.OmlxRelay, "server_bind", bind)
    monkeypatch.setattr(relay.http.client, "HTTPConnection", Endpoint)
    monkeypatch.setattr(installed.subprocess, "Popen", launch)
    monkeypatch.setattr(installed.comparison, "wait_for_gateway", lambda *_: None)
    monkeypatch.setattr(
        installed.comparison, "require_offline_controls", lambda *_: None
    )
    monkeypatch.setattr(installed.battery, "BENCH_ROOT", None)
    monkeypatch.setattr(installed.battery, "run_one", run_one)
    return state


@pytest.mark.parametrize(
    "fault", ["", "mixed", "no_tools", "wrong_task", "stale", "unpinned"]
)
def test_attribution_is_per_task_and_cannot_borrow_a_previous_success(
    trial, fault, capsys
):
    trial.fault = fault
    assert installed.main() == int(bool(fault))
    text = (trial.folder / "trials.jsonl").read_text()
    public = capsys.readouterr().out
    assert KEY not in text + public
    assert len({env["OMLX_API_KEY"] for env in trial.launches}) == 3
    assert trial.preflights == 3
    rows = [json.loads(line) for line in text.splitlines()]
    assert len(rows) == 3
    for i, row in enumerate(rows):
        expected = not fault or (fault == "stale" and i == 0)
        assert row["model_confirmed"] == row["trace_review"]["accepted"] == expected
        evidence = row["provider_evidence"]
        if expected:
            assert row["confirmed_calls"] == 2
            assert evidence["responses"] == {"confirmed": 2}
        elif fault == "mixed":
            assert evidence["responses"] == {"confirmed": 1, "model_mismatch": 1}
        elif fault == "no_tools":
            assert evidence["prompt_matches"] == 2 and evidence["tool_matches"] == 0
        elif fault == "wrong_task":
            assert evidence["prompt_matches"] == 0
        elif fault == "stale":
            assert evidence["attempts"] == 0
        assert trial.launches[i]["OMLX_API_KEY"] not in text + public


def test_busy_ollama_blocks_before_a_gateway_is_launched(trial):
    trial.fault = "busy"
    with pytest.raises(RuntimeError, match="resident"):
        installed.main()
    assert not trial.launches and not trial.calls


def test_isolated_omlx_port_leaves_default_server_alone(trial):
    trial.port = 18290
    sys.argv.extend(["--omlx-port", str(trial.port)])
    assert installed.main() == 0
    assert len(trial.calls) == 6


@pytest.mark.parametrize("port", [0, 11434, 33418, 65536])
def test_invalid_or_other_service_port_rejected_before_probe(trial, port):
    sys.argv.extend(["--omlx-port", str(port)])
    with pytest.raises(SystemExit):
        installed.main()
    assert trial.preflights == 0 and not trial.calls


@pytest.mark.parametrize(
    "fault", ["provider_error", "truncated", "keepalive_only", "abort", "http_error"]
)
def test_rejected_provider_attempts_are_counted_without_sensitive_details(
    trial, fault, capsys
):
    trial.fault = fault
    assert installed.main() == 1
    text = (trial.folder / "trials.jsonl").read_text()
    assert "private abort reason" not in text + capsys.readouterr().out
    for line in text.splitlines():
        row = json.loads(line)
        assert row["confirmed_calls"] == 0
        assert not row["trace_review"]["accepted"]
        assert row["provider_evidence"] == {
            "attempts": 2,
            "streamed": 2,
            "prompt_matches": 2,
            "tool_matches": 2,
            "responses": {"confirmed": 1, fault: 1},
        }


def test_omlx_prefill_keepalive_and_tool_only_completion_are_distinct():
    opening = {
        "model": MODEL,
        "choices": [{"delta": {"role": "assistant", "content": ""}}],
    }
    action = {
        "model": MODEL,
        "choices": [
            {
                "delta": {
                    "tool_calls": [
                        {
                            "index": 0,
                            "function": {"name": "read_file", "arguments": "{}"},
                        }
                    ]
                }
            }
        ],
    }
    finish = {"model": MODEL, "choices": [{"delta": {}, "finish_reason": "tool_calls"}]}
    usage = {"model": MODEL, "choices": [], "usage": {"prompt_tokens": 10}}
    frames = [opening, action, finish, usage]
    stream = (
        b": keep-alive\n\n"
        + b"".join(f"data: {json.dumps(f)}\n\n".encode() for f in frames)
        + b"data: [DONE]\n\n"
    )
    assert relay.confirmed_response(stream, MODEL, streaming=True)


def test_verified_provider_cannot_compensate_for_missing_shutdown_receipt(trial):
    trial.fault = "missing_receipt"
    assert installed.main() == 1
    for line in (trial.folder / "trials.jsonl").read_text().splitlines():
        row = json.loads(line)
        assert row["model_confirmed"] and not row["persistence"]["verified"]
        assert not row["trace_review"]["accepted"] and not row["functional_passed"]


@pytest.mark.parametrize("field", ["tool_calls", "tool_receipts"])
def test_stored_receipt_is_read_only_and_safe_to_publish(tmp_path, field):
    db = tmp_path / "scratch ?#1.sqlite3"
    save_receipt(db, "private prompt", field=field)
    before = db.read_bytes()
    proof = installed.check_persistence(
        db,
        "private prompt",
        {
            "status": "completed",
            "answer": "saved answer",
            "tools": ["read_file", "shell"],
        },
    )
    assert proof["verified"] and proof["stored_tools_match"]
    assert (
        proof["request_completed"]
        and proof["assistant_rows"] == proof["matching_nonempty_replies"] == 1
    )
    assert all(type(value) in {bool, int} for value in proof.values())
    assert db.read_bytes() == before and list(tmp_path.iterdir()) == [db]


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE messages SET content='  '",
        "UPDATE messages SET content='different'",
        "UPDATE messages SET metadata_json='{}'",
        "UPDATE messages SET metadata_json='malformed'",
        "UPDATE messages SET session_id='other'",
        "INSERT INTO messages SELECT * FROM messages",
        "INSERT INTO requests SELECT * FROM requests",
        "UPDATE requests SET request_id='different'",
        "UPDATE requests SET status='failed'",
        "UPDATE requests SET admitted_prompt='other'",
        "UPDATE requests SET result_json='{}'",
        "UPDATE requests SET result_json='bad'",
        "UPDATE requests SET result_json='[]'",
        "UPDATE requests SET result_json=json_set(result_json,'$.tool_calls[0].tool','shell')",
    ],
)
def test_duplicate_or_misattributed_receipt_fails_closed(tmp_path, sql):
    db = tmp_path / "trial.sqlite3"
    save_receipt(db, "private prompt")
    with closing(sqlite3.connect(db)) as conn:
        conn.execute(sql)
        conn.commit()
    assert not installed.check_persistence(
        db,
        "private prompt",
        {
            "status": "completed",
            "answer": "saved answer",
            "tools": ["read_file", "shell"],
        },
    )["verified"]


def test_stale_main_database_is_not_credited_while_a_journal_is_pending(tmp_path):
    db = tmp_path / "trial.sqlite3"
    save_receipt(db, "private prompt")
    wal = tmp_path / "trial.sqlite3-wal"
    wal.write_bytes(b"pending")
    proof = installed.check_persistence(
        db,
        "private prompt",
        {
            "status": "completed",
            "answer": "saved answer",
            "tools": ["read_file", "shell"],
        },
    )
    assert not proof["verified"] and wal.read_bytes() == b"pending"


def test_answer_preview_and_observed_tool_order_are_both_verified(tmp_path):
    db = tmp_path / "trial.sqlite3"
    save_receipt(db, "private prompt")
    content = "long fixture " * 50
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("UPDATE messages SET content=?", (content,))
        conn.execute(
            "UPDATE requests SET result_json=json_set(result_json,'$.content',?)",
            (content,),
        )
        conn.commit()
    row = {
        "status": "completed",
        "answer": content[:300],
        "tools": ["read_file", "shell"],
    }
    assert installed.check_persistence(db, "private prompt", row)["verified"]
    for mismatch in (
        {"tools": ["shell", "read_file"]},
        {"answer": "different"},
        {"status": "unconfirmed"},
    ):
        assert not installed.check_persistence(
            db, "private prompt", {**row, **mismatch}
        )["verified"]


def test_installed_battery_can_use_an_explicit_isolated_ui(trial, tmp_path, monkeypatch):
    ui = tmp_path / "built-ui"
    ui.mkdir()
    (ui / "index.html").write_text("<title>Test</title>")
    monkeypatch.setattr(sys, "argv", [*sys.argv, "--ui-dist", str(ui)])
    assert installed.main() == 0
    assert len(trial.launches) == 3
    assert all(env["JAEGER_UI_DIST"] == str(ui.resolve()) for env in trial.launches)
