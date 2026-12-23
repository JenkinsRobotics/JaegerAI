"""Phase 6B tests: two-stage proactive pruning & iterative structured LLM compaction."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from jaeger_memory.compactor import DIGEST_TAG, compact_messages
from jaeger_memory.context_guard import ContextBudget, ContextGuard, DIGEST_PREFIX


def test_compactor_stage1_prunes_stale_tool_output_before_discarding_turns(tmp_path: Path) -> None:
    """When pruning bulky older tool outputs fits the window, keep every turn without LLM summarization."""
    called = False

    def _no_call(prompt: str) -> str:
        nonlocal called
        called = True
        return "should not run"

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": "System instructions."},
        {"role": "user", "content": "Inspect server.py"},
        {"role": "assistant", "content": "Reading", "tool_calls": [{"id": "c1", "name": "read_file", "arguments": {"path": "src/server.py"}}]},
        {"role": "tool", "tool_call_id": "c1", "name": "read_file", "content": "x = 1\n" * 1_500},
        {"role": "assistant", "content": "Found port mismatch in src/server.py."},
        {"role": "user", "content": "Fix it"},
        {"role": "assistant", "content": "Done."},
        {"role": "user", "content": "Verify"},
        {"role": "assistant", "content": "All green."},
    ]
    out = compact_messages(
        messages,
        ctx_window=2_000,
        threshold=0.70,
        keep_turns=2,
        state_root=tmp_path,
        summarizer=_no_call,
        prune_only_if_sufficient=True,
    )
    assert called is False
    # All original user/assistant messages remain intact; only the old tool blob was pruned/offloaded.
    assert any("Found port mismatch in src/server.py." in str(m.get("content") or "") for m in out)
    assert len(str(out[3]["content"])) < len(str(messages[3]["content"]))


def test_compactor_stage2_invokes_structured_llm_summarizer_iteratively(tmp_path: Path) -> None:
    """When pruning alone isn't enough, Stage 2 calls the summarizer and merges prior digests iteratively."""
    prompts_seen: list[str] = []

    def _fake_llm(prompt: str) -> str:
        prompts_seen.append(prompt)
        return (
            "## Goal & Constraints\nBuild SQLite finance tracker without paid APIs.\n"
            "## Architectural Decisions\nUse WAL mode in db/ledger.py.\n"
            "## Files Read & Modified\n- db/ledger.py\n"
            "## Exact Next Step\nAdd unit tests for CSV import."
        )

    msgs: list[dict[str, Any]] = [
        {"role": "system", "content": "Core system."},
        {"role": "user", "content": f"{DIGEST_TAG}\nPrior decision: keep SQLite embedded only."},
        {"role": "assistant", "content": "Acknowledged."},
        {"role": "user", "content": "Design db/ledger.py with WAL mode and strict schema checks. " + ("detail " * 80)},
        {"role": "assistant", "content": "Implemented WAL schema in db/ledger.py with atomic migrations. " + ("notes " * 80)},
        {"role": "user", "content": "Add balance rollup query in db/ledger.py. " + ("more " * 80)},
        {"role": "assistant", "content": "Added rollup query and verified zero drift. " + ("ok " * 80)},
        {"role": "user", "content": "Now write CSV importer"},
        {"role": "assistant", "content": "Starting CSV importer"},
        {"role": "user", "content": "Run tests"},
    ]
    out = compact_messages(
        msgs,
        ctx_window=500,
        threshold=0.50,
        keep_turns=2,
        state_root=tmp_path,
        summarizer=_fake_llm,
    )
    assert len(prompts_seen) == 1
    assert "[PRIOR STATE SUMMARY — UPDATE IN PLACE]" in prompts_seen[0]
    assert "## Architectural Decisions" in prompts_seen[0]
    digest_msgs = [m for m in out if DIGEST_TAG in str(m.get("content") or "")]
    assert len(digest_msgs) == 1
    assert "Use WAL mode in db/ledger.py." in digest_msgs[0]["content"]
    assert "Add unit tests for CSV import." in digest_msgs[0]["content"]


def test_context_guard_large_window_preserves_rich_structured_summary() -> None:
    """Large >=32k windows allocate up to 4800 chars for structured summaries rather than chopping at 1200."""
    long_structured = (
        "## Goal & Constraints\n" + ("Keep strict zero-regression contract. " * 25) + "\n"
        "## Architectural Decisions\n" + ("Decision record for module isolation. " * 25) + "\n"
        "## Files Read & Modified\n- packages/jaeger-loop/src/jaeger_loop/loop.py\n"
    )
    assert len(long_structured) > 1_600
    guard = ContextGuard(
        ContextBudget(ctx_window=64_000, reserve_for_completion=2_000, safety_margin=500),
        summarizer=lambda _p: long_structured,
    )
    # Build enough history to force Stage 2 digest on a 64k window
    msgs: list[dict[str, Any]] = []
    for i in range(40):
        msgs.append({"role": "user", "content": f"Turn {i}: " + ("engineering context " * 280)})
        msgs.append({"role": "assistant", "content": f"Completed step {i}: " + ("verified result " * 280)})
    msgs.append({"role": "user", "content": "Final verification step"})
    res = guard.trim_to_fit(msgs, system_prompt="Core prompt.", tools=())
    assert res.digested is True
    first = str(res.messages[0]["content"])
    assert first.startswith(DIGEST_PREFIX)
    assert len(first) > 1_500
    assert "packages/jaeger-loop/src/jaeger_loop/loop.py" in first
