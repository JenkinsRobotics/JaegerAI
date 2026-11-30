"""Tests for Persistent Multi-Factor Relationship Graph & Predictive Thought Synthesis."""

from __future__ import annotations

from pathlib import Path

from jaeger_cognition.synthesis import CognitiveGraphEngine


def test_cognition_graph_builds_relationships_and_synthesizes_intersecting_predictions(tmp_path: Path) -> None:
    engine = CognitiveGraphEngine(tmp_path)

    engine.upsert_node(
        node_id="project:egypt_film",
        kind="project",
        label="Egypt Documentary Edit",
        salience=0.9,
        attributes={"due_soon": True},
    )
    engine.upsert_node(
        node_id="task:nas_verify",
        kind="artifact",
        label="NAS Backup Verification",
        salience=0.8,
        attributes={"status": "in_progress"},
    )
    engine.upsert_node(
        node_id="habit:morning_review",
        kind="habit",
        label="Morning Priority Briefing",
        salience=0.75,
        attributes={"preferred_window": "morning"},
    )
    edge = engine.link(
        src_id="task:nas_verify",
        relation="blocks",
        dst_id="project:egypt_film",
        weight=0.85,
        evidence="Must finish NAS sha256 verification before clearing raw SD cards.",
    )
    assert edge["weight"] >= 0.85

    q = engine.query_graph(query="egypt")
    assert len(q["nodes"]) == 1
    assert len(q["edges"]) == 1

    preds = engine.synthesize_predictions(
        context={
            "time_bucket": "morning",
            "pressure_level": "high",
            "unread_peer_messages": 2,
            "owner_energy": "normal",
        }
    )
    keys = {p["dedupe_key"] for p in preds}
    assert "blocker:task:nas_verify->project:egypt_film" in keys
    assert "window:morning:habit:morning_review" in keys
    assert "peer_bus:unread" in keys
    assert "sys_pressure:high" in keys

    top = preds[0]
    assert len(top["factors"]) >= 2
    resolved = engine.resolve_thought(top["thought_id"], status="acted")
    assert resolved is not None and resolved["status"] == "acted"
