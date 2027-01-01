"""An exact download must survive a byte comparison, including line endings."""

import hashlib

import pytest
from jaeger_contracts import ToolResult
from jaeger_loop.task_evidence import TaskEvidence

URL = "http://127.0.0.1:18105/input.txt"
PROMPTS = (
    f"Fetch {URL} with curl. Save exactly what you fetched into result.txt. Then stop.",
    f"Use curl to fetch {URL} and save the exact response to result.txt.",
    f"Download {URL} using curl. Save the response verbatim as result.txt.",
)


def report(proof, command, *, body=None, ok=True, cwd=".", save=None):
    metadata = {"returncode": 0 if ok else 1}
    if body:
        metadata.update(
            stdout_size=len(body), stdout_sha256=hashlib.sha256(body).hexdigest()
        )
    receipt = ToolResult(
        "shell",
        ok,
        output=(body or b"").decode(errors="replace").strip(),
        metadata=metadata,
    )

    def execute(*_):
        if save is not None:
            (proof.root / "result.txt").write_bytes(save)
        return receipt

    return proof.on_tool_call(None, "shell", {"command": command, "cwd": cwd}, execute)


@pytest.mark.parametrize("prompt", PROMPTS)
@pytest.mark.parametrize("body", [b"test\n", b"\r\n  TEST \r\n", b"\xff\x00raw\n"])
def test_trimmed_or_wrong_bytes_cannot_pass(tmp_path, prompt, body):
    proof = TaskEvidence(prompt, tmp_path)
    assert proof.names == ("result.txt",)
    assert "--output" in proof.path_hint()
    report(proof, f"curl -fsS {URL}", body=body)
    path = tmp_path / "result.txt"
    for mismatch in (body.strip(), b"x" * len(body)):
        path.write_bytes(mismatch)
        assert proof.assessment()["verdict"] == "incomplete"
        assert "--output" in proof.repair_hint(tmp_path, True, True)
    path.write_bytes(body)
    assert proof.assessment()["verification"]["issues"] == []


@pytest.mark.parametrize(
    "command",
    [
        f"curl -fsS '{URL}' -o result.txt",
        f"curl --silent --output ./result.txt {URL}",
        f"/usr/bin/curl -s {URL} > result.txt",
    ],
)
def test_direct_transfer_must_be_fresh_and_remain_unchanged(tmp_path, command):
    path = tmp_path / "result.txt"
    path.write_bytes(b"old")
    proof = TaskEvidence(PROMPTS[0], tmp_path)
    report(proof, command)
    assert proof.assessment()["verdict"] == "incomplete"
    path.write_bytes(b"unrelated")
    report(proof, command)
    assert proof.assessment()["verdict"] == "incomplete"
    report(proof, command, save=b"new\n")
    assert proof.assessment()["verification"]["issues"] == []
    path.write_bytes(b"new")
    assert proof.assessment()["verdict"] == "incomplete"


@pytest.mark.parametrize(
    ("suffix", "ok", "cwd"),
    [
        ("-o other.txt", True, "."),
        ("-o result.txt", False, "."),
        ("-o result.txt", True, "subdir"),
        ("| echo ok > result.txt", True, "."),
        ("-o result.txt || true", True, "."),
        ("-o result.txt ; true", True, "."),
        ("-o result.txt", True, "." + "/other"),
        ("-o result.txt --config side.txt", True, "."),
    ],
)
def test_reject_unrelated_or_failed_commands(tmp_path, suffix, ok, cwd):
    proof = TaskEvidence(PROMPTS[0], tmp_path)
    (tmp_path / "result.txt").write_bytes(b"not proof")
    report(proof, f"curl -s {URL} {suffix}", ok=ok, cwd=cwd)
    report(proof, f"curl {URL}.other -o result.txt")
    assert proof.assessment()["verdict"] == "incomplete"


@pytest.mark.parametrize(
    "prompt",
    [
        f"Work offline. Do not fetch {URL} with curl. Save the exact response to result.txt.",
        f"How can I fetch {URL} with curl and save the exact response to result.txt?",
        f"Fetch {URL} with curl. Save the summary to result.txt.",
        f"Fetch {URL} with curl. Save the exact response to ../result.txt.",
        f"Fetch {URL} with curl. Save the exact response to .env.",
        f"Fetch {URL} and {URL}.new with curl. Save the exact response to result.txt.",
        f"Do not fetch {URL} with curl. Save the exact response to result.txt.",
        f"Read only. Fetch {URL} with curl. Save the exact response to result.txt.",
    ],
)
def test_no_inferred_download_when_scope_or_intent_is_unclear(tmp_path, prompt):
    assert TaskEvidence(prompt, tmp_path).names == ()


@pytest.mark.parametrize("quote", ["'", '"', ""])
def test_query_separators_must_be_literal_data(tmp_path, quote):
    url = URL + "?type=raw&item=3"
    proof = TaskEvidence(PROMPTS[1].replace(URL, url), tmp_path)
    report(proof, f"curl -fsS {quote}{url}{quote} -o result.txt", save=b"test\n")
    if quote:
        assert proof.assessment()["verification"]["issues"] == []
    else:
        assert proof.assessment()["verdict"] == "incomplete"


@pytest.mark.parametrize("suffix", [" &", " && true", "&echo ok", " || true"])
def test_quoted_query_does_not_authorize_shell_operators(tmp_path, suffix):
    url = URL + "?user=1&item=2"
    proof = TaskEvidence(PROMPTS[1].replace(URL, url), tmp_path)
    report(proof, f"curl -fsS '{url}' -o result.txt{suffix}", save=b"test\n")
    assert proof.assessment()["verdict"] == "incomplete"


@pytest.mark.parametrize("direct", [True, False])
@pytest.mark.parametrize("query", ["", "?type=raw&item=3"])
def test_real_shell_transfer_and_trimmed_copy(tmp_path, direct, query):
    import shutil
    import sys
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from jaeger_loop import AgentLoop
    from jaeger_models import ReplayModel
    from jaeger_tools import ToolRegistry, register_builtin_tools

    if sys.platform == "win32" or not shutil.which("curl"):
        pytest.skip("Requires POSIX curl")
    body = b"sample text\r\n"

    class Fixture(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != "/sample" + query:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with HTTPServer(("127.0.0.1", 0), Fixture) as server:
        url = f"http://127.0.0.1:{server.server_port}/sample{query}"
        command = f"curl -fsS '{url}'" + (" --output result.txt" if direct else "")
        replies = [
            {"tool_calls": [{"name": "shell", "arguments": {"command": command}}]}
        ]
        if not direct:
            replies.append(
                {
                    "tool_calls": [
                        {
                            "name": "write_file",
                            "arguments": {
                                "path": "result.txt",
                                "content": body.decode().strip(),
                            },
                        }
                    ]
                }
            )
        model = ReplayModel(replies + [{"content": "Saved."}] * 5)
        tools = ToolRegistry(workspace=tmp_path)
        register_builtin_tools(
            tools, workspace=tmp_path, include_macos=False, allow_network=True
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            result = AgentLoop(workspace=tmp_path, tools=tools, model=model).run_turn(
                PROMPTS[1].replace(URL, url), max_steps=6
            )
        finally:
            server.shutdown()
            thread.join(timeout=3)
    assert (tmp_path / "result.txt").read_bytes() == (body if direct else body.strip())
    if direct:
        assert result["verdict"] == "complete"
        assert (
            result["verification"]["artifacts"][0]["sha256"]
            == hashlib.sha256(body).hexdigest()
        )
    else:
        assert result["verdict"] == "incomplete"
        assert "exact byte match" in result["error"]


@pytest.mark.parametrize("prompt", PROMPTS)
def test_direct_retry_accepts_new_write_of_identical_bytes_but_never_a_stale_file(tmp_path, prompt):
    import os

    proof = TaskEvidence(prompt, tmp_path)
    path = tmp_path / "result.txt"
    command = f"curl -fsS --output result.txt {URL}"
    body = b"same bytes\n"
    report(proof, command + " && wc -c result.txt", save=body)
    os.utime(path, (10, 10))
    report(proof, command)
    assert proof.assessment()["verdict"] == "incomplete"
    report(proof, command, save=body)
    assert proof.assessment()["verification"]["issues"] == []
    path.write_bytes(body.rstrip())
    assert proof.assessment()["verdict"] == "incomplete"
