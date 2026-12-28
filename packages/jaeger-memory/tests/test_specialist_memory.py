"""Unit tests for per-specialist durable memory isolation and owner visibility (F-020)."""

from __future__ import annotations

from pathlib import Path

import jaeger_memory.specialist_memory as sm_mod
from jaeger_memory import SpecialistMemoryStore


def test_specialist_memory_isolation_and_persistence(tmp_path: Path):
    store = SpecialistMemoryStore(tmp_path)
    n1 = store.record("coder", "Always run pytest with -q on jaeger-gateway", key="test_cmd", category="workflow", tags=["pytest"])
    n2 = store.record("researcher", "Prefer primary sources and cite URLs", key="citation_rule", category="style")

    assert n1.specialist_id == "coder"
    assert n2.specialist_id == "researcher"

    coder_notes = store.recall("coder")
    researcher_notes = store.recall("researcher")
    assert [n.key for n in coder_notes] == ["test_cmd"]
    assert [n.key for n in researcher_notes] == ["citation_rule"]
    assert store.recall("coder", query="citation") == []
    assert store.recall("ops") == []

    updated = store.record("coder", "Run pytest -q with PYTHONPATH pointing to clone", key="test_cmd", category="workflow")
    assert updated.note_id == n1.note_id
    assert len(store.recall("coder")) == 1
    assert "PYTHONPATH" in store.recall("coder", query="PYTHONPATH")[0].content

    assert store.delete("researcher", n1.note_id) is False
    assert len(store.recall("coder")) == 1

    reopened = SpecialistMemoryStore(tmp_path)
    assert len(reopened.recall("coder")) == 1
    assert len(reopened.recall("researcher")) == 1

    summary = {item["specialist_id"]: item["note_count"] for item in reopened.list_specialists()}
    assert summary == {"coder": 1, "researcher": 1}
    # Owner overview is served by the gateway identity helper (owner_memory_overview),
    # covered in test_specialist_memory_identity_f020.py; the unused store helpers were removed.
    assert not hasattr(reopened, "list_all_for_owner")
    assert not hasattr(reopened, "render_prompt_block")
    repo_root = Path(__file__).resolve().parents[3]
    assert Path(sm_mod.__file__).resolve().is_relative_to(repo_root / "packages" / "jaeger-memory")
