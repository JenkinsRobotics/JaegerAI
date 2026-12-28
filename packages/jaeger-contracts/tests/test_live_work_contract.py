"""Python/TypeScript field-name parity for the frozen Live Work contract."""

from __future__ import annotations

import re
from pathlib import Path

from jaeger_contracts.live_work import (
    LIVE_WORK_SCHEMA,
    LiveWorkSnapshot,
    WorkHealthSummary,
    WorkModuleHealth,
    WorkPlan,
    WorkReceipt,
    WorkRun,
    WorkStep,
    WorkToolCall,
    map_status_health,
)

ROOT = Path(__file__).resolve().parents[3]
TS = ROOT / "frontend" / "nexus" / "src" / "work" / "liveWorkContract.ts"


def _interface_fields(source: str, name: str) -> set[str]:
    match = re.search(rf"export interface {name} \{{(.*?)\}}", source, re.S)
    assert match, f"missing interface {name}"
    body = match.group(1)
    return set(re.findall(r"([A-Za-z_][A-Za-z0-9_]*)\??:", body))


def test_schema_and_health_mapping() -> None:
    assert LIVE_WORK_SCHEMA == "jaeger.work.live.v1"
    assert map_status_health("healthy") == "up"
    assert map_status_health("degraded") == "degraded"
    assert map_status_health("stale") == "degraded"
    assert map_status_health("failing") == "down"
    assert map_status_health("disabled") == "off"
    assert map_status_health("not_installed") == "off"
    assert map_status_health("unknown") == "unknown"


def test_python_to_dict_keys_match_typescript_interfaces() -> None:
    source = TS.read_text(encoding="utf-8")
    samples = {
        "WorkModuleHealth": WorkModuleHealth("jaeger-gateway", "up", "healthy", "stable", ()),
        "WorkHealthSummary": WorkHealthSummary(True, 1, 0, 0, 0, 0, (), 0),
        "WorkToolCall": WorkToolCall("c1", "read_file", "a.py", "read", 1.0),
        "WorkRun": WorkRun("r1", "turn", "jaeger", "s1", 1, "running", "task"),
        "WorkStep": WorkStep("i1", "p1", "proj", "k", "title", "working", "coder", "", (), "unverified", {}, "", True, 1.0),
        "WorkPlan": WorkPlan("p1", "proj", "title", "active", (), 0, 0, 0),
        "WorkReceipt": WorkReceipt("rc1", "step_verify", "i1", "pass"),
        "LiveWorkSnapshot": LiveWorkSnapshot(
            LIVE_WORK_SCHEMA,
            0,
            1.0,
            WorkHealthSummary(False, 0, 0, 0, 0, 0, (), 0),
            (),
            (),
            (),
        ),
    }
    for name, sample in samples.items():
        assert set(sample.to_dict()) == _interface_fields(source, name), name
