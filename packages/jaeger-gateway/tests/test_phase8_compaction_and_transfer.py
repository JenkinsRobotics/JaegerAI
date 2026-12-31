"""Phase 8A regression tests: multi-compaction invariant retention, /compress telemetry, and fuzzy spec recall."""

from __future__ import annotations

from pathlib import Path

import pytest

from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_models.router import ReplayModel


def test_manual_and_automatic_multi_compaction_preserves_early_invariants(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Turn-1 headers, magic codes, and MUST/FORBIDDEN rules survive 2+ real compactions with accurate counts."""
    monkeypatch.setenv("JAEGER_AUTO_COMPACT_MESSAGES", "6")
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    try:
        sess = rt.store.create_session(title="Multi-Compaction Proof", workspace=str(tmp_path))
        sid = sess["session_id"]

        # Seed Turn 1 early contract + several bulk turns
        rt.store.append_message(
            sid,
            "user",
            "CRITICAL INVARIANTS:\n"
            "1. Every JSON response MUST include header X-Ledger-Contract: v2-strict.\n"
            "2. Account deletion is FORBIDDEN; DELETE /api/entries/{id} must soft-archive only.\n"
            "3. Magic reconciliation code for POST /api/reconcile is RECON-7741-OMEGA.",
        )
        rt.store.append_message(sid, "assistant", "Implemented ledger_cp/server.py and tests pass.")
        for i in range(3):
            rt.store.append_message(sid, "user", f"Analyze large log batch #{i} " + ("detail " * 80))
            rt.store.append_message(sid, "assistant", f"Completed batch #{i} summary.")

        # Model returns an intentionally sketchy summary missing the magic code to prove deterministic preservation!
        captured_prompts: list[str] = []

        class _CaptureModel:
            name = model_id = "capture:compaction"

            def complete(self, messages, **_kw):
                sys_m = str(messages[0].get("content") or "") if messages else ""
                if "running engineering handoff summary" in sys_m.lower():
                    return {"content": "## Goal & Constraints\nBuild ledger_cp server.\n", "tool_calls": []}
                captured_prompts.append("\n".join(str(m.get("content") or "") for m in messages))
                return {"content": "Ready to add /api/reconcile.", "tool_calls": []}

        rt.model = _CaptureModel()  # type: ignore[assignment]

        # 1. Manual /compress must report context_compactions == 1 AND preserve exact invariants!
        _, fut1 = rt.coordinator.submit(sid, "/compress")
        res1 = fut1.result(timeout=15)
        assert res1["verdict"] == "complete"
        assert res1["context_compactions"] == 1
        assert "X-Ledger-Contract: v2-strict" in res1["content"]
        assert "RECON-7741-OMEGA" in res1["content"]

        # 2. Add 6 more messages so automatic compaction fires on the next turn!
        for i in range(4):
            rt.store.append_message(sid, "user", f"Second wave log analysis #{i} " + ("noise " * 60))
            rt.store.append_message(sid, "assistant", f"Wave #{i} complete.")

        _, fut2 = rt.coordinator.submit(sid, "Now add POST /api/reconcile using Turn 1 contract.")
        res2 = fut2.result(timeout=15)
        assert res2["verdict"] == "complete"
        assert int(res2.get("context_compactions") or 0) >= 1
        assert captured_prompts
        # Turn 1 exact invariants survived BOTH manual /compress AND automatic compaction!
        assert "X-Ledger-Contract: v2-strict" in captured_prompts[-1]
        assert "RECON-7741-OMEGA" in captured_prompts[-1]
        meta = (rt.store.get_session(sid) or {}).get("metadata") or {}
        assert int(meta.get("compaction_count") or 0) >= 2
    finally:
        rt.close()


def test_memory_recall_retrieves_cross_session_spec_with_phrase_variations(tmp_path: Path) -> None:
    """Cross-session memory_recall finds saved specs even when the recall query adds extra words."""
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    try:
        rt._set_execution_mode("workspace_sandbox")  # noqa: SLF001
        r_save = rt.tools.execute(
            "memory_remember",
            {
                "key": "QuartzQL v1",
                "value": "Rule 1: Q_MISSING != everything. Rule 3: None and Q_MISSING sort LAST even in DESC.",
                "category": "spec",
            },
        )
        assert r_save.ok
        # Query with extra phrase words ("QuartzQL v1 rules") must still retrieve the saved rule!
        r_rec = rt.tools.execute("memory_recall", {"key": "QuartzQL v1 rules"})
        assert r_rec.ok
        assert "Q_MISSING" in r_rec.output
        assert "sort LAST even in DESC" in r_rec.output
    finally:
        rt.close()


def test_repeated_compactions_normalize_and_dedupe_invariants(tmp_path: Path) -> None:
    """Repeated compactions must normalize bullets and never accumulate nested '- - -' prefixes."""
    from jaeger_gateway.runtime_modules.session_lifecycle import (
        dedupe_invariants,
        normalize_invariant,
        session_compress,
    )

    assert normalize_invariant("- - - - In strict modes, unknown routes are FORBIDDEN.") == (
        "In strict modes, unknown routes are FORBIDDEN"
    )
    assert normalize_invariant("## Preserved Exact Invariants") == ""
    assert dedupe_invariants([
        "- In strict modes, unknown routes are FORBIDDEN",
        "- - In strict modes, unknown routes are FORBIDDEN.",
        "in strict modes, unknown routes are forbidden",
    ]) == ["In strict modes, unknown routes are FORBIDDEN"]

    summary_reply = "## Goal & Constraints\n- Keep strict route guards.\n\n## Decisions\n- Preserved."
    model = ReplayModel([{"content": summary_reply, "tool_calls": []}] * 10)
    rt = ModularGatewayRuntime(workspace=tmp_path / "ws", state_dir=tmp_path / "state")
    try:
        # Seed pre-existing corrupted nested-bullet metadata to prove self-healing.
        sess = rt.store.create_session(
            title="Compaction Hygiene",
            metadata={
                "preserved_invariants": [
                    "- - - In strict modes, unknown routes are blocked with FORBIDDEN decision",
                    "- In strict modes, unknown routes are blocked with FORBIDDEN decision.",
                ]
            },
        )
        sid = sess["session_id"]
        rt.store.append_message(
            sid,
            "user",
            "RULE: In strict modes, unknown routes are blocked with FORBIDDEN decision.\nHeader X-Jaeger-Mode: strict",
        )
        rt.store.append_message(sid, "assistant", "Understood, enforcing strict FORBIDDEN rule.")

        for i in range(5):
            rt.store.append_message(sid, "user", f"Follow-up turn {i}: keep enforcing FORBIDDEN on unknown routes.")
            rt.store.append_message(sid, "assistant", f"Ack turn {i}.")
            comp = session_compress(rt, sid, reason="test_repeat_compaction", model=model)
            assert comp["ok"] is True
            assert comp["compacted"] is True
            assert "- - " not in comp["summary"]

        final_meta = (rt.store.get_session(sid) or {}).get("metadata") or {}
        final_invs = final_meta.get("preserved_invariants") or []
        assert final_invs
        for inv in final_invs:
            assert not str(inv).startswith("- ")
            assert "- - " not in str(inv)
        # No case-insensitive duplicates remain
        lowers = [str(inv).lower() for inv in final_invs]
        assert len(lowers) == len(set(lowers))
    finally:
        rt.close()
