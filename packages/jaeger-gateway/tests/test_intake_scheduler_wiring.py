"""Tests for IntakeRuntimeService, ResourceGovernor gating, local-only triage, and intake agent tools."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from jaeger_gateway.runtime_modules.intake_runtime_service import (
    CloudModelRefused,
    IntakeRuntimeService,
    register_intake_tools,
)
from jaeger_gateway.tools import make_tool_registrar
from jaeger_memory.intake.readers.base import Batch, make_item
from jaeger_orchestration import ResourceGovernor
from jaeger_tools import ToolRegistry


class _FakeReader:
    source = "mail"

    def __init__(self, items: list[dict[str, Any]]) -> None:
        self._items = items
        self.read_calls = 0

    def probe(self) -> str:
        return "ok"

    def init_cursor(self, lane: str) -> dict[str, Any]:
        return {"seen": 0, "lane": lane}

    def read(self, *, cursor: Any, lane: str, limit: int) -> Batch:
        self.read_calls += 1
        seen = int((cursor or {}).get("seen", 0))
        chunk = self._items[seen : seen + limit]
        return Batch(source=self.source, items=chunk, next_cursor={"seen": seen + len(chunk), "lane": lane}, status="ok")


class _StubLocalTriageClient:
    def __init__(self, *, kind: str = "reply") -> None:
        self.prompts: list[str] = []
        self._kind = kind

    def generate(self, *, model: str, prompt: str) -> str:
        self.prompts.append(prompt)
        return json.dumps(
            {
                "label": "action",
                "confidence": 0.94,
                "action": {
                    "kind": self._kind,
                    "due": "2026-05-15",
                    "summary": "Send final torque specs to Alex",
                    "draft": "Hi Alex, attaching the final torque specs now.",
                },
                "knowledge": [],
                "people": ["alex@example.test"],
            }
        )


@dataclass
class _BoardItem:
    item_id: str
    title: str


class _StubBoard:
    def __init__(self) -> None:
        self.items: dict[str, _BoardItem] = {}

    def add_item(self, *, title: str, **_: Any) -> _BoardItem:
        iid = f"board_{len(self.items) + 1}"
        rec = _BoardItem(item_id=iid, title=title)
        self.items[iid] = rec
        return rec

    def get(self, item_id: str) -> _BoardItem | None:
        return self.items.get(item_id)


def test_source_switches_default_off_and_non_owner_cannot_enable(tmp_path: Path) -> None:
    svc = IntakeRuntimeService(state_dir=tmp_path / "state", enable_triage=False)
    try:
        assert svc.switches.enabled_count() == 0
        assert all(not row["enabled"] for row in svc.switches.snapshot())

        with pytest.raises(PermissionError):
            svc.set_source_enabled("mail:all", True, actor="agent:subagent")
        assert svc.switches.enabled_count() == 0

        tick_result = svc.tick()
        assert tick_result["ran"] is False
        assert tick_result["skipped_reason"] == "no_sources_enabled"
    finally:
        svc.close()


def test_cloud_or_non_loopback_triage_model_refused(tmp_path: Path) -> None:
    with pytest.raises(CloudModelRefused):
        IntakeRuntimeService(state_dir=tmp_path / "s1", triage_model="gpt-4o", enable_triage=True)
    with pytest.raises(CloudModelRefused):
        IntakeRuntimeService(state_dir=tmp_path / "s2", triage_model="qwen3.5:9b:cloud", enable_triage=True)
    with pytest.raises(CloudModelRefused):
        IntakeRuntimeService(
            state_dir=tmp_path / "s3",
            triage_model="qwen3.5:9b",
            triage_host="10.0.0.5",
            enable_triage=True,
        )


def test_resource_governor_blocks_during_owner_work_and_estop(tmp_path: Path) -> None:
    gov = ResourceGovernor(idle_cooldown_s=60.0, idle_life_enabled=True)
    reader = _FakeReader(
        [
            make_item(
                source="mail",
                source_id="m-1",
                title="Torque specs promise",
                text="Remember to send Alex the final torque specs by Friday.",
                ts=time.time() - 60,
                link="mail://m-1",
                people=[{"role": "from", "handle": "alex@example.test", "name": "Alex"}],
            )
        ]
    )
    triage_client = _StubLocalTriageClient(kind="reply")
    board = _StubBoard()
    svc = IntakeRuntimeService(
        state_dir=tmp_path / "state",
        governor=gov,
        board=board,
        readers={"mail": reader},
        triage_client=triage_client,
        triage_model="qwen3.5:9b",
    )
    try:
        # Before opt-in, ticking must skip with no reader calls
        before_opt_in = svc.tick()
        assert before_opt_in["ran"] is False
        assert before_opt_in["skipped_reason"] == "no_sources_enabled"
        assert reader.read_calls == 0

        svc.set_source_enabled("mail:all", True, actor="owner")
        assert svc.switches.enabled_count() == 1

        # Active OWNER_WORK must preempt/skip intake polling immediately
        gov.begin_owner_work("chat_turn")
        blocked = svc.tick()
        assert blocked["ran"] is False
        assert blocked["skipped_reason"] == "owner_work_active"
        assert reader.read_calls == 0
        gov.end_owner_work()

        # E-Stop latched must also block intake polling
        gov.trigger_estop("safety_test")
        estop_blocked = svc.tick()
        assert estop_blocked["ran"] is False
        assert estop_blocked["skipped_reason"] == "estop_active"
        assert reader.read_calls == 0
        gov.release_estop()

        # Once owner work finishes and E-Stop is clear, live poll runs cleanly
        ran = svc.tick()
        assert ran["ran"] is True
        assert reader.read_calls == 1
        assert ran["live"][0]["added"] == 1
        assert ran["live"][0]["triaged"] == 1
        assert ran["live"][0]["actions"] == 1
        assert ran["live"][0]["drafts"] == 1
        assert len(board.items) == 1

        # Revoking mail:all must immediately stop further reader calls
        svc.set_source_enabled("mail:all", False, actor="owner")
        assert svc.switches.enabled_count() == 0
        after_revoke = svc.tick()
        assert after_revoke["ran"] is False
        assert after_revoke["skipped_reason"] == "no_sources_enabled"
        assert reader.read_calls == 1
    finally:
        svc.close()


def test_intake_search_and_commitments_list_agent_tools(tmp_path: Path) -> None:
    reader = _FakeReader(
        [
            make_item(
                source="mail",
                source_id="m-42",
                title="Gimbal calibration follow-up",
                text="Alex asked for the gimbal calibration report before Friday.",
                ts=time.time() - 60,
                link="mail://m-42",
                people=[{"role": "from", "handle": "alex@example.test", "name": "Alex"}],
            )
        ]
    )
    triage_client = _StubLocalTriageClient(kind="promise")
    board = _StubBoard()
    svc = IntakeRuntimeService(
        state_dir=tmp_path / "state",
        board=board,
        readers={"mail": reader},
        triage_client=triage_client,
    )
    try:
        svc.set_source_enabled("mail:all", True, actor="owner")
        tick_res = svc.tick()
        assert tick_res["ran"] is True

        registry = ToolRegistry(workspace=tmp_path)
        runtime = SimpleNamespace(
            state_dir=tmp_path / "state",
            portable_core=False,
            tools=registry,
            intake_service=svc,
        )
        reg = make_tool_registrar(runtime, registry=registry)
        register_intake_tools(runtime, reg)

        # Verify intake_search tool
        search_res = registry.execute("intake_search", {"query": "gimbal calibration", "sources": ["mail"], "limit": 5})
        assert search_res.ok, search_res.error
        search_payload = json.loads(search_res.output)
        assert search_payload["ok"] is True
        assert search_payload["local_only"] is True
        assert search_payload["count"] == 1
        assert search_payload["results"][0]["link"] == "mail://m-42"
        assert len(search_payload["citations"]) == 1

        # Verify commitments_list tool
        comm_res = registry.execute("commitments_list", {"kinds": ["promise"], "include_drafts": True})
        assert comm_res.ok, comm_res.error
        comm_payload = json.loads(comm_res.output)
        assert comm_payload["ok"] is True
        assert comm_payload["count"] == 1
        assert comm_payload["commitments"][0]["kind"] == "promise"
        assert "torque specs" in comm_payload["commitments"][0]["summary"].lower()
        assert comm_payload["commitments"][0]["board_item_id"] is not None
        assert comm_payload["drafts_count"] == 0
    finally:
        svc.close()


def test_background_thread_start_and_clean_stop(tmp_path: Path) -> None:
    svc = IntakeRuntimeService(state_dir=tmp_path / "state", enable_triage=False)
    try:
        assert svc.start_background(interval_s=0.05) is True
        assert svc.start_background(interval_s=0.05) is False  # idempotent while running
        assert svc.status()["background_running"] is True
        svc.stop()
        assert svc.status()["background_running"] is False
    finally:
        svc.close()


def test_mail_incremental_replay_and_citations_survive_reopen(tmp_path: Path) -> None:
    from jaeger_memory.intake.scheduler import SchedulerConfig

    def item(n):
        return make_item(source="mail", source_id=f"m-{n}", title=f"Fixture {n}",
                         text="quartzfixture evidence", ts=1700000000 + n, link=f"mail://m-{n}")

    def reopen(rows):
        return IntakeRuntimeService(state_dir=tmp_path, readers={"mail": _FakeReader(rows)},
                                    enable_triage=False, config=SchedulerConfig(backfill_window=(0, 0)))

    svc = reopen([item(1)])
    try:
        svc.set_source_enabled("mail:all", True, actor="owner")
        assert svc.tick()["live"][0]["added"] == 1
    finally:
        svc.close()
    svc = reopen([item(99), item(1), item(2)])  # skip old position, replay 1, add 2
    try:
        assert svc.search("quartzfixture")["count"] == 1
        assert svc.tick()["live"][0]["added"] == 1
        assert svc.tick()["live"][0]["added"] == 0
    finally:
        svc.close()
    svc = reopen([])
    try:
        found = svc.search("quartzfixture")
        assert found["count"] == 2
        assert {hit["link"] for hit in found["results"]} == {"mail://m-1", "mail://m-2"}
        assert len(found["citations"]) == 2
    finally:
        svc.close()


@pytest.mark.parametrize("stage", ["probe", "read"])
def test_revocation_during_poll_discards_inflight_data(tmp_path: Path, stage: str) -> None:
    reader = _FakeReader([make_item(source="mail", source_id="m-7", title="revokedfixture",
                                   text="revokedfixture", ts=1700000000, link="mail://m-7")])
    svc = IntakeRuntimeService(state_dir=tmp_path, readers={"mail": reader}, enable_triage=False)
    original = getattr(reader, stage)

    def revoke(**kwargs):
        svc.store.set_enabled("mail:all", False)
        return original(**kwargs)

    setattr(reader, stage, revoke)
    try:
        svc.set_source_enabled("mail:all", True, actor="owner")
        assert svc.tick()["live"][0]["status"] == "skipped"
        assert reader.read_calls == int(stage == "read")
        assert svc.search("revokedfixture")["count"] == 0
    finally:
        svc.close()


@pytest.mark.parametrize("change", ["revoke", "wrong_source"])
def test_commit_rechecks_consent_before_cursor_and_item_write(tmp_path, change):
    from jaeger_memory.intake import IntakeStore

    store = IntakeStore(state_dir=tmp_path)
    owner = IntakeStore(state_dir=tmp_path)
    try:
        owner.set_enabled("mail:all", True)
        item = make_item(source="mail" if change == "revoke" else "notes",
                         source_id="fixture", text="uncommittedfixture")
        if change == "revoke":
            owner.set_enabled("mail:all", False)
        with pytest.raises(PermissionError):
            store.commit_items(source="mail", lane="live", cursor={"seen": 1}, items=[item], require_enabled=True)
        assert store.get_watermark("mail", "live") is None
        assert not store.search("uncommittedfixture")
    finally:
        owner.close()
        store.close()
