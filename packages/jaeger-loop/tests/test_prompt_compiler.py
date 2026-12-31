"""Acceptance tests for unified jaeger_loop.prompt_compiler (Workstream A)."""

from __future__ import annotations

from jaeger_contracts.context_receipt import ContextReceipt
from jaeger_loop.prompt_compiler import CompiledPrompt, PromptSection, compile_prompt


def test_compile_prompt_direct_task_preserves_capability_tail_and_receipt() -> None:
    compiled = compile_prompt(
        "direct",
        prompt="Inspect packages/jaeger-loop/src/jaeger_loop/loop.py",
        base_sections=[PromptSection(name="core", text="Core operating rules.")],
        available_tools=("read_file", "search_files"),
        domain_guidance="Use read_file to verify.",
        capability_tail="Live runtime truth: state_dir=/tmp/state.",
    )
    assert isinstance(compiled, CompiledPrompt)
    assert compiled.kind == "direct"
    assert compiled.policy == "standard"
    assert compiled.tools == ("read_file", "search_files")
    assert "Core operating rules." in compiled.text
    assert "Live runtime truth: state_dir=/tmp/state." in compiled.text
    assert "<milestone_update_policy>" in compiled.text

    receipt = compiled.receipt
    assert isinstance(receipt, ContextReceipt)
    wire = receipt.to_dict()
    assert wire["policy"] == "standard"
    assert wire["total_tokens"] > 0
    names = [s["name"] for s in wire["sections"]]
    assert "core" in names
    assert "domain_guidance" in names
    assert "milestone_policy" in names
    assert "capability_tail" in names
    assert sum(s["tokens"] for s in wire["sections"]) == wire["total_tokens"]


def test_compile_prompt_group_and_worker_modes() -> None:
    group = compile_prompt(
        "group",
        prompt="Compare the two approaches",
        base_sections=[("member_identity", "You are Ares."), ("group_chat_context", "Room: Core")],
        available_tools=("read_file",),
        tools_enabled=False,
    )
    assert group.kind == "group"
    assert group.tools == ()
    assert group.policy == "group_no_tools"
    assert "You are Ares." in group.text

    worker = compile_prompt(
        "worker",
        prompt="hello",
        base_sections=[("brief", "Run tests and report.")],
        available_tools=("read_file", "shell"),
    )
    assert worker.kind == "worker"
    assert worker.policy == "worker"
    assert worker.tools == ("read_file", "shell")
    assert any(s.name == "worker_preamble" for s in worker.sections)
    assert "Run tests and report." in worker.text
