"""Isolated pytest suite for extensions/openjarvis/hybrid-minions."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any


class _StubContext:
    def __init__(self) -> None:
        self.config: dict[str, Any] = {}
        self.tools: dict[str, Any] = {}
        self.slots: dict[str, Any] = {}

    def register_tool(self, name: str, handler: Any = None, **_kwargs: Any) -> None:
        self.tools[name] = handler

    def register_slot(self, slot_type: str, impl: Any) -> None:
        self.slots[slot_type] = impl


def _load_module():
    entry = Path(__file__).parent / "extension.py"
    spec = importlib.util.spec_from_file_location("oj_hybrid_minions_test", str(entry))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_coordinator_runs_injectable_local_worker_and_reduces_tokens() -> None:
    mod = _load_module()
    coord = mod.HybridMinionsCoordinator(ram_budget_gb=32.0, max_local_chunks=6, max_chunk_chars=600)

    long_doc_1 = ("Routine log line with filler metrics 12345.\n" * 30) + "CRITICAL: OOM in worker-7\n"
    long_doc_2 = ("Another verbose trace entry xyz.\n" * 30) + "FIX: cap resident model count to 1\n"

    calls: list[str] = []

    def _fake_local_worker(job: dict[str, Any]) -> str:
        calls.append(job["job_id"])
        if "OOM" in job["content"]:
            return "Found CRITICAL OOM in worker-7."
        if "resident model" in job["content"]:
            return "Recommended cap: 1 resident model."
        return "No critical findings."

    res = coord.coordinate(
        "Identify OOM root cause and mitigation",
        [{"source": "logs/app.log", "content": long_doc_1}, {"source": "docs/runbook.md", "content": long_doc_2}],
        local_worker_fn=_fake_local_worker,
    )

    assert res["max_concurrent_local_models"] == 1
    assert res["jobs_executed"] == len(calls) >= 2
    assert res["token_reduction_ratio"] > 0.5
    assert "Found CRITICAL OOM in worker-7." in res["supervisor_brief"]
    assert "Recommended cap: 1 resident model." in res["supervisor_brief"]


def test_register_tool_and_teardown() -> None:
    mod = _load_module()
    ctx = _StubContext()
    mod.register(ctx)
    assert "plan_hybrid_minions" in ctx.tools
    assert "orchestrator" in ctx.slots

    big_doc = ("Background telemetry noise line.\n" * 60) + "Latency spike caused by cache miss.\n"
    res = ctx.tools["plan_hybrid_minions"](
        {"task": "Find latency spike cause", "documents": [big_doc], "max_chunk_chars": 500}
    )
    assert res["jobs_executed"] >= 2
    assert res["token_reduction_ratio"] > 0.3
    assert "Latency spike caused by cache miss." in res["supervisor_brief"]
    mod.teardown()
