"""A repeated write must still be authorized, without overwriting identical bytes."""

import os
import sys
from pathlib import Path

import pytest
from jaeger_contracts import DecisionKind, PolicyVerdict
from jaeger_tools import ToolRegistry, register_builtin_tools


def _registry(project, policy=None):
    tools = ToolRegistry(workspace=project, policy=policy)
    register_builtin_tools(
        tools, workspace=project, include_macos=False, include_process_tools=False
    )
    return tools


def _write(tools, text, path="note.txt"):
    return tools.execute(
        "write_file", {"path": path, "content": text}, session_id="session:fixture"
    )


@pytest.mark.parametrize(
    "text",
    ["", "café\n", "a\r\nb\r", "secret-canary\0data", "軌🌍" * 100_000],
    ids=["empty", "utf8", "newlines", "nul", "large"],
)
def test_identical_write_preserves_file_and_reports_no_mutation(
    tmp_path, text, monkeypatch
):
    tools = _registry(tmp_path)
    path = tmp_path / "note.txt"
    first = _write(tools, text)
    assert first.ok and first.metadata.get("changed") is not False
    os.utime(path, ns=(1_000_000_000, 2_000_000_000))
    before = path.stat()

    def unexpected(*args, **kwargs):
        pytest.fail("repeated write must not overwrite or read the whole file at once")

    monkeypatch.setattr(Path, "write_text", unexpected)
    monkeypatch.setattr(Path, "read_bytes", unexpected)
    monkeypatch.setattr(Path, "read_text", unexpected)
    again = _write(tools, text)
    assert again.ok and again.metadata == {"changed": False}
    assert "unchanged" in again.output.lower() and "secret-canary" not in str(again)
    assert str(tmp_path) not in again.output
    assert path.stat().st_mtime_ns == before.st_mtime_ns
    assert path.stat().st_ino == before.st_ino


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (b"hello\r\n", "hello\n"),
        (b"hello\n", "hello\r\n"),
        (b"hello\n", "hello"),
        (b"hello", ""),
        (b"\xff", "\ufffd"),
        (b"z" * 100_000 + b"a", "z" * 100_000 + "b"),
    ],
    ids=["to-lf", "to-crlf", "trailing-newline", "truncate", "non-utf8", "large-tail"],
)
def test_byte_differences_still_write_and_keep_change_evidence(tmp_path, before, after):
    path = tmp_path / "note.txt"
    path.write_bytes(before)
    expected = after.replace("\n", os.linesep).encode()
    result = _write(_registry(tmp_path), after)
    assert result.ok and path.read_bytes() == expected
    if expected != before:
        assert result.metadata.get("changed") is not False and "Wrote" in result.output
        if len(before) <= 65_536 and before.isascii():
            assert result.metadata["file_change"]["path"] == "note.txt"


@pytest.mark.parametrize(
    "args", [{"path": "note.txt"}, {"path": "note.txt", "content": None}]
)
def test_missing_content_after_policy_cannot_clear_existing_file(tmp_path, args):
    class Policy:
        def evaluate(self, proposal):
            return PolicyVerdict(DecisionKind.MODIFY, authorized_arguments=args)

    path = tmp_path / "note.txt"
    path.write_text("keep")
    tools = _registry(tmp_path, Policy())
    result = _write(tools, "proposed")
    assert not result.ok and "content" in result.error.lower()
    assert path.read_text() == "keep"


def test_policy_sees_repeated_proposals_and_can_deny_before_comparison(tmp_path):
    seen = []

    class Policy:
        def evaluate(self, proposal):
            seen.append((proposal.tool_name, proposal.session_id))
            return PolicyVerdict(
                DecisionKind.ALLOW if len(seen) == 1 else DecisionKind.DENY
            )

    tools = _registry(tmp_path, Policy())
    assert _write(tools, "keep").ok
    denied = _write(tools, "keep")
    assert not denied.ok and denied.metadata["decision"] == "deny"
    assert "changed" not in denied.metadata
    assert seen == [("write_file", "session:fixture")] * 2


def test_identical_content_never_bypasses_workspace_boundary(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (tmp_path / "outside").write_text("external")
    (project / "note.txt").symlink_to(tmp_path / "outside")
    refused = _write(_registry(project), "external")
    assert not refused.ok and not refused.metadata


@pytest.mark.parametrize("replacement", [b"someone else's change", b"bad\x00data", b"\xff"])
def test_mismatched_readback_is_a_failed_write(tmp_path, monkeypatch, replacement):
    tools = _registry(tmp_path)

    def changed_before_readback(path, text, **kwargs):
        return path.write_bytes(replacement)

    monkeypatch.setattr(Path, "write_text", changed_before_readback)
    result = _write(tools, "requested")
    assert not result.ok and "verify" in result.error.lower()
    assert "someone else's change" not in str(result)
    assert (tmp_path / "note.txt").read_bytes() == replacement


@pytest.mark.skipif(sys.platform == "win32", reason="Windows locks open files against os.replace")
@pytest.mark.parametrize("request_text", ["old", "new"])
def test_replace_during_comparison_never_overwrites_the_concurrent_edit(
    tmp_path, monkeypatch, request_text
):
    tools = _registry(tmp_path)
    path = tmp_path / "note.txt"
    path.write_text("old")
    replacement = tmp_path / "replacement"
    replacement.write_text("different edit")
    fdopen = os.fdopen

    def replace_during_read(fd, mode):
        stream = fdopen(fd, mode)
        replacement.replace(path)
        return stream

    monkeypatch.setattr(os, "fdopen", replace_during_read)
    result = _write(tools, request_text)
    assert not result.ok and path.read_text() == "different edit"
