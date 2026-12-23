"""Phase 8A regression tests proving retention across multiple sequential real compactions."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from jaeger_contracts import ToolResult
from jaeger_loop import AgentLoop

_INVARIANTS = (
    "X-Ledger-Contract: v2-strict",
    "DELETE /api/accounts must always return 405",
    "RECON-7741-OMEGA",
)


def test_agent_loop_retains_early_invariants_across_three_sequential_compactions(tmp_path: Path) -> None:
    """Force >= 3 real AgentLoop._compact() cycles and verify early pinned invariants survive every one."""

    class _Tools:
        def list_tools(self):
            return [{"name": "inspect_chunk", "description": "read chunk", "input_schema": {"type": "object"}}]

        def execute(self, name: str, args: dict):
            idx = int(args.get("idx", 0))
            noise = f"chunk_{idx} " + ("noisy_log_entry_alpha_beta_gamma_delta " * 140)
            return ToolResult(name, True, output=noise)

    class _MultiCompactModel:
        name = "test-compact-model"
        calls = 0
        saw_all_invariants_after_compactions = False

        def profile(self, _model_id: str):
            return SimpleNamespace(context_window=2048)

        def complete(self, messages, **_kw):
            self.calls += 1
            if self.calls <= 5:
                return {
                    "content": f"Step {self.calls}: keeping {_INVARIANTS[self.calls % len(_INVARIANTS)]}",
                    "tool_calls": [{"id": f"call_{self.calls}", "name": "inspect_chunk", "arguments": {"idx": self.calls}}],
                }
            joined = "\n".join(str(m.get("content") or "") for m in messages)
            self.saw_all_invariants_after_compactions = all(inv in joined for inv in _INVARIANTS)
            return {"content": "Verified all 3 invariants survived multiple compactions.", "tool_calls": []}

    events: list[tuple[str, dict]] = []
    bus = SimpleNamespace(publish=lambda topic, payload=None, **_kw: events.append((topic, dict(payload or {}))))
    model = _MultiCompactModel()

    # Compact 2048-token serving window + 0.55 threshold forces real ContextGuard/compactor cycles
    # repeatedly across multi-turn history + noisy tool outputs.
    loop = AgentLoop(
        model=model,
        tools=_Tools(),
        workspace=tmp_path,
        events=bus,
        compact_threshold=0.55,
    )
    seed_history = [
        {
            "role": "user",
            "content": (
                "NON-NEGOTIABLE early constraints:\n"
                f"- Header: `{_INVARIANTS[0]}`\n"
                f"- Account rule: `{_INVARIANTS[1]}`\n"
                f"- Reconcile code: `{_INVARIANTS[2]}`"
            ),
        },
        {
            "role": "assistant",
            "content": (
                f"Locked invariants: `{_INVARIANTS[0]}`, `{_INVARIANTS[1]}`, and `{_INVARIANTS[2]}`."
            ),
        },
        {
            "role": "user",
            "content": "Log dump #1: " + ("historical_event_record_0001 " * 120),
        },
        {
            "role": "assistant",
            "content": "Processed log dump #1 while preserving all invariants.",
        },
    ]
    result = loop.run_turn("Inspect chunks 1..5 and verify all 3 early invariants survive.", history=seed_history)

    compaction_events = [p for topic, p in events if topic == "context.compacted"]
    assert result["verdict"] == "complete"
    assert result["context_compactions"] >= 3, f"Expected >= 3 real compactions, got {result['context_compactions']}"
    assert len(compaction_events) == result["context_compactions"]
    assert model.saw_all_invariants_after_compactions is True, "Early invariants dropped across multi-compaction"
