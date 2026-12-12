from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from jaeger_cognition.autodream import AutoDreamEngine


@dataclass
class _Entry:
    content: str
    tags: tuple[str, ...]


class _FakeLearningStore:
    def __init__(self) -> None:
        self.entries: list[_Entry] = []

    def generalized_entries(self, *, scope: str = "", limit: int = 80):
        if scope == "learned_knowledge":
            return self.entries[:limit]
        return []


def test_autodream_crystallizes_and_iteratively_refines_procedural_skills(tmp_path: Path) -> None:
    store = _FakeLearningStore()
    store.entries = [
        _Entry("Completed inbox triage via apple_reminders -> apple_notes -> apple_calendar", ("workflow_reflection", "inbox_triage")),
        _Entry("Repeated weekly sweep via apple_reminders -> apple_notes", ("workflow_reflection", "inbox_triage")),
    ]
    engine = AutoDreamEngine(tmp_path, learning_store=store)
    created_v1 = engine._draft_workflow_proposals()
    assert created_v1 == 1

    proposals = engine.list_proposals()
    assert len(proposals) == 1
    assert proposals[0]["slug"] == "autodream-workflow-inbox-triage"
    assert proposals[0]["kind"] == "workflow_skill"
    assert "apple_reminders -> apple_notes -> apple_calendar" in proposals[0]["content_md"]

    # Adding only 1 more run does not spam a new refinement yet
    store.entries.append(_Entry("Another run via apple_reminders -> owner_timeline", ("workflow_reflection", "inbox_triage")))
    assert engine._draft_workflow_proposals() == 0

    # Adding a 4th verified run (+2 above v1) produces a v2 procedural refinement proposal
    store.entries.append(_Entry("Refined run via apple_reminders -> apple_notes -> owner_timeline", ("workflow_reflection", "inbox_triage")))
    assert engine._draft_workflow_proposals() == 1

    proposals_after = engine.list_proposals()
    slugs = {p["slug"] for p in proposals_after}
    assert "autodream-workflow-inbox-triage-v2" in slugs
    v2 = next(p for p in proposals_after if p["slug"] == "autodream-workflow-inbox-triage-v2")
    assert v2["kind"] == "workflow_skill_refinement"
    assert "owner_timeline" in v2["content_md"]
