"""Tests for WorkerBrief, structured output validation, and WorkerBatchRunner."""

from __future__ import annotations

import json

from jaeger_orchestration.worker_batches import WorkerBatchRunner, WorkerBrief


def test_worker_brief_stores_name_deliverables_and_tools() -> None:
    brief = WorkerBrief.from_mapping({
        "name": "Schema Auditor",
        "brief": "Validate JSON contract",
        "deliverables": ["report.md", "diff.patch"],
        "tool_scope": ["read_file", "grep"],
        "output_schema": {"type": "object", "required": ["status"]},
        "role_preset": "review",
    })
    d = brief.to_dict()
    assert d["name"] == "Schema Auditor"
    assert d["deliverables"] == ["report.md", "diff.patch"]
    assert d["allowed_tools"] == ["read_file", "grep"]
    assert d["role_preset"] == "review"


def test_worker_batch_runner_validates_output_schema() -> None:
    schema = {"type": "object", "properties": {"status": {"type": "string"}}, "required": ["status"]}
    runner = WorkerBatchRunner(max_workers=2)
    summary = runner.run(
        [
            {"name": "w1", "brief": "task 1", "output_schema": schema},
            {"name": "w2", "brief": "task 2", "output_schema": schema},
        ],
        executor=lambda b: json.dumps({"status": "ok"}) if b.name == "w1" else "not json",
    )
    assert summary.batch_id.startswith("batch_")
    assert summary.passed_count == 1
    assert summary.failed_count == 1
    assert summary.items[0].ok is True and summary.items[0].schema_valid is True
    assert summary.items[1].ok is False and summary.items[1].schema_valid is False
