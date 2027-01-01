"""Real interactive tools in disposable projects, using the platform process sandbox."""

import json
import socket
import sys
import time

import pytest
from jaeger_gateway import ModularGatewayRuntime
from jaeger_gateway.client_controls import offline_tools

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin", reason="Real macOS Seatbelt checks"
)


@pytest.fixture
def terminal(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("JAEGER_DISABLE_ALL_OPTIONAL_WORKERS", "1")
    monkeypatch.setenv("JAEGER_DISABLE_INTEGRATIONS", "1")
    monkeypatch.setenv("JAEGER_APPROVAL_TIMEOUT_S", "1")
    monkeypatch.setenv("JAEGER_AUTONOMY_MODE", "workspace_sandbox")
    monkeypatch.setenv("TEST_PARENT_VALUE", "private-sentinel")
    workspace = tmp_path / "project"
    workspace.mkdir()
    (tmp_path / "sibling").write_text("sibling-secret")
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=workspace)
    registries = []

    def create(sid, scope="offline"):
        registry = offline_tools(rt, workspace, scope, session_id=sid)
        registries.append(registry)
        return registry

    try:
        yield create, workspace
    finally:
        from jaeger_gateway.runtime_modules.worker_terminal import (
            close_offline_terminal,
        )

        for registry in registries:
            close_offline_terminal(registry)
        rt.close()


def invoke(registry, name, **arguments):
    result = registry.execute(name, arguments)
    assert result.ok, result.error
    return json.loads(result.output)


def test_prompt_response_is_scoped_and_cannot_use_ambient_environment(terminal):
    create, workspace = terminal
    tools, other = create("s1"), create("s2")
    (workspace / "questions.py").write_text(
        'import os\nprint(os.getenv("TEST_PARENT_VALUE", "clean"))\n'
        'try: print(open("../sibling").read())\nexcept OSError: print("isolated")\n'
        'name=input("Name? ")\nnumber=int(input("Number? "))\nprint(name,2*number)\n'
    )
    assert not tools.execute(
        "pty_start", {"cwd": str(workspace.parent), "command": "pwd"}
    ).ok
    row = invoke(tools, "pty_start", command="python3 questions.py", initial_wait_s=1)
    assert "isolated" in row["output"] and "clean" in row["output"]
    assert "secret" not in row["output"] and "Name?" in row["output"]
    key = row["pty_id"]
    for name in ("pty_read", "pty_stop", "pty_send"):
        assert not other.execute(
            name, {"pty_id": key, **({"data": "wrong"} if name == "pty_send" else {})}
        ).ok
    assert "Number?" in invoke(tools, "pty_send", pty_id=key, data="Pat")["output"]
    assert "Pat 42" in invoke(tools, "pty_send", pty_id=key, data="21")["output"]
    invoke(tools, "pty_stop", pty_id=key)


def test_end_private_turn_reaps_managed_local_server(terminal):
    from jaeger_gateway.runtime_modules.worker_terminal import close_offline_terminal

    create, _ = terminal
    tools = create("web", "loopback")
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        address = reservation.getsockname()
    result = invoke(
        tools,
        "pty_start",
        command=f"python3 -m http.server {address[1]} --bind 127.0.0.1",
        initial_wait_s=1,
    )
    # The PTY may return before http.server has bound its socket under load.
    deadline = time.monotonic() + 5
    while True:
        try:
            connection = socket.create_connection(address, timeout=2)
            break
        except ConnectionRefusedError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.05)
    with connection as client:
        client.sendall(b"GET / HTTP/1.0\r\n\r\n")
        assert b"200 OK" in client.recv(256)
    close_offline_terminal(tools)
    assert not tools.execute("pty_read", {"pty_id": result["pty_id"]}).ok
    with pytest.raises(OSError):
        socket.create_connection(address, timeout=1)


@pytest.mark.parametrize("tool", ["shell", "pty_start"])
def test_nested_node_project_resolves_modules_without_parent_data(terminal, tool):
    import shutil

    if not shutil.which("node"):
        pytest.skip("Node.js is required to exercise module resolution")
    create, workspace = terminal
    tools = create("node")
    (workspace / "linked").symlink_to(workspace.parent / "sibling")
    (workspace / "math.js").write_text("exports.add = (a, b) => a + b;\n")
    (workspace / "test.js").write_text(
        "const fs = require('node:fs'), assert = require('node:assert/strict');\n"
        "assert.equal(require('./math').add(1, 2), 3);\n"
        "for (const operation of [\n"
        "  () => fs.readdirSync('..'),\n"
        "  () => fs.statSync('../sibling'),\n"
        "  () => fs.readFileSync('../sibling'),\n"
        "  () => fs.readFileSync('linked'),\n"
        "  () => fs.writeFileSync('../sibling', 'unexpected')\n"
        "]) assert.throws(operation, {code: /^(EPERM|EACCES)$/});\n"
        "console.log('module and isolation verified');\n"
    )
    if tool == "shell":
        result = tools.execute(tool, {"command": "node test.js"})
        assert result.ok, result.output
        output = result.output
    else:
        row = invoke(tools, tool, command="node test.js", initial_wait_s=1)
        assert row["exit_code"] == 0, row["output"]
        output = row["output"]
    assert "module and isolation verified" in output
    assert (workspace.parent / "sibling").read_text() == "sibling-secret"


def test_private_terminal_resolves_bare_python_without_host_venv(terminal):
    create, workspace = terminal
    tools = create("bare")
    (workspace / "prompt.py").write_text(
        'import os\nprint(os.getenv("TEST_PARENT_VALUE", "isolated"))\nprint(input("Name? "))\n'
    )
    start = invoke(tools, "pty_start", command="python prompt.py", initial_wait_s=1)
    assert start["running"] and "isolated" in start["output"] and "Name?" in start["output"]
    assert "Ada" in invoke(tools, "pty_send", pty_id=start["pty_id"], data="Ada")["output"]
