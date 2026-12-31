"""Tests verifying delegate_task accepts name/title, brief/task, deliverables/output_schema, tool_scope."""

from __future__ import annotations

import inspect

from jaeger_gateway.runtime_modules import subagent_delegator
from jaeger_orchestration.worker_batches import WorkerBrief


def test_delegate_task_signature_supports_brief_deliverables_and_tool_scope() -> None:
    params = set(inspect.signature(subagent_delegator.delegate_task).parameters.keys())
    assert "title" in params
    assert "task" in params
    assert "deliverables" in params
    assert "output_schema" in params
    assert "tool_scope" in params
    assert "batch" in params


def test_worker_brief_roundtrip() -> None:
    wb = WorkerBrief(
        name="Doc Auditor",
        brief="Check subagent contract",
        deliverables=("audit.md",),
        allowed_tools=("read_file", "grep"),
    )
    assert wb.name == "Doc Auditor"
    assert wb.deliverables == ("audit.md",)
    assert wb.allowed_tools == ("read_file", "grep")
