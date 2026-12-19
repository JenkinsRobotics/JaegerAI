"""Tests for P1-4 / M7 SqliteBackupManager Gateway runtime wiring and owner-local HTTP routes."""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path
from typing import Any

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.auth import GatewayAuthPolicy
from jaeger_gateway.coordinator import RunCoordinator
from jaeger_gateway.routes_backup import BACKUP_MANAGER_KEY
from jaeger_gateway.routes_helpers import ACTOR_KEY
from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_gateway.server import create_gateway_app
from jaeger_gateway.store import GatewayStore
from jaeger_gateway.stream import SessionEventHub
from jaeger_memory.backup import SqliteBackupManager


def _create_sample_db(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT)")
        conn.execute("INSERT OR REPLACE INTO kv (k, v) VALUES ('state', ?)", (value,))
        conn.commit()
    finally:
        conn.close()


def _read_sample_db(path: Path) -> str:
    conn = sqlite3.connect(str(path))
    try:
        row = conn.execute("SELECT v FROM kv WHERE k = 'state'").fetchone()
        return str(row[0]) if row else ""
    finally:
        conn.close()


def _make_app(
    tmp_path: Path,
    *,
    backup_manager: SqliteBackupManager | None = None,
    auth: GatewayAuthPolicy | None = None,
    global_bus: Any = None,
):
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    hub = SessionEventHub()
    coord = RunCoordinator(
        store=store,
        hub=hub,
        executor=lambda sid, prompt, gen, hub, images=None: {"ok": True, "content": prompt},
    )
    app = create_gateway_app(
        store=store,
        coordinator=coord,
        hub=hub,
        auth=auth,
        backup_manager=backup_manager,
        global_bus=global_bus,
    )
    return app, store


def test_runtime_exposes_lazy_backup_manager(tmp_path: Path) -> None:
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path / "ws")
    mgr = rt.backup_manager
    assert isinstance(mgr, SqliteBackupManager)
    assert mgr.state_dir == (tmp_path / "state").resolve()
    assert mgr.backup_root == (tmp_path / "state" / "backups").resolve()


def test_backup_routes_lifecycle_verify_restore_and_prune(tmp_path: Path) -> None:
    sample_db = tmp_path / "memory.sqlite3"
    _create_sample_db(sample_db, "v1")
    events: list[tuple[str, dict[str, Any]]] = []

    class _RecordingBus:
        def publish(self, event: str, payload: dict[str, Any]) -> None:
            events.append((event, payload))

    bus = _RecordingBus()

    app, _store = _make_app(tmp_path, global_bus=bus)
    assert isinstance(app[BACKUP_MANAGER_KEY], SqliteBackupManager)

    async def _run() -> None:
        async with TestClient(TestServer(app)) as client:
            # 1. List initial discovered databases & empty backups
            resp = await client.get("/v1/system/backups")
            assert resp.status == 200
            data = await resp.json()
            assert data["ok"] is True
            assert data["total"] == 0
            discovered_paths = {d["rel_path"] for d in data["discovered_databases"]}
            assert "memory.sqlite3" in discovered_paths
            assert "gateway.sqlite3" in discovered_paths

            # 2. Create verified backup snapshot
            create_resp = await client.post("/v1/system/backups", json={"label": "pinned-v1"})
            assert create_resp.status == 201
            created = await create_resp.json()
            assert created["ok"] is True
            backup_id = created["backup"]["backup_id"]
            assert created["backup"]["label"] == "pinned-v1"
            assert created["backup"]["verified"] is True

            # 3. Inspect single backup manifest
            get_resp = await client.get(f"/v1/system/backups/{backup_id}")
            assert get_resp.status == 200
            fetched = await get_resp.json()
            assert fetched["backup"]["backup_id"] == backup_id

            # 4. Verify backup integrity
            ver_resp = await client.post(f"/v1/system/backups/{backup_id}/verify", json={"full": True})
            assert ver_resp.status == 200
            ver_data = await ver_resp.json()
            assert ver_data["ok"] is True
            assert ver_data["valid"] is True
            assert ver_data["verification"]["errors"] == []

            # 5. Mutate live database, require explicit confirm=true for restore
            _create_sample_db(sample_db, "v2-mutated")
            assert _read_sample_db(sample_db) == "v2-mutated"

            unconfirmed = await client.post(f"/v1/system/backups/{backup_id}/restore", json={})
            assert unconfirmed.status == 400
            assert (await unconfirmed.json())["code"] == "confirmation_required"

            # 6. Confirmed restore restores v1 and creates pre-restore safety backup
            restored_resp = await client.post(
                f"/v1/system/backups/{backup_id}/restore",
                json={"confirm": True, "create_safety_backup": True, "verify_first": True},
            )
            assert restored_resp.status == 200
            restored = await restored_resp.json()
            assert restored["ok"] is True
            assert restored["restore"]["safety_backup_id"] is not None
            assert "memory.sqlite3" in restored["restore"]["restored_paths"]
            assert _read_sample_db(sample_db) == "v1"

            # 7. Create extra backup then prune keeping 1 + pinned-v1
            extra_resp = await client.post("/v1/system/backups", json={"label": "ephemeral"})
            assert extra_resp.status == 201

            prune_resp = await client.post(
                "/v1/system/backups/prune",
                json={"keep_last": 1, "keep_labels": ["pinned-v1"]},
            )
            assert prune_resp.status == 200
            pruned = await prune_resp.json()
            assert pruned["ok"] is True
            assert backup_id in pruned["prune"]["kept_ids"]
            assert len(pruned["prune"]["removed_ids"]) >= 1

    asyncio.run(_run())
    event_types = [etype for etype, _ in events]
    assert "system.backup_created" in event_types
    assert "system.backup_verified" in event_types
    assert "system.backup_restored" in event_types
    assert "system.backups_pruned" in event_types


def test_backup_routes_validation_corruption_and_owner_gate(tmp_path: Path) -> None:
    sample_db = tmp_path / "memory.sqlite3"
    _create_sample_db(sample_db, "clean")
    app, _store = _make_app(tmp_path)

    async def _run() -> None:
        async with TestClient(TestServer(app)) as client:
            # Unknown backup -> 404
            missing = await client.get("/v1/system/backups/bkp-does-not-exist")
            assert missing.status == 404
            assert (await missing.json())["code"] == "not_found"

            # Bad include_paths type / path traversal -> 400
            bad_type = await client.post("/v1/system/backups", json={"include_paths": "memory.sqlite3"})
            assert bad_type.status == 400
            traversal = await client.post("/v1/system/backups", json={"include_paths": ["../escape.sqlite3"]})
            assert traversal.status == 400

            # Negative keep_last -> 400
            bad_prune = await client.post("/v1/system/backups/prune", json={"keep_last": -1})
            assert bad_prune.status == 400

            # Tampered backup fails verify and is refused on restore (409 corrupt_backup)
            created = await (await client.post("/v1/system/backups", json={"label": "tamper-test"})).json()
            bid = created["backup"]["backup_id"]
            backed_up_file = tmp_path / "backups" / bid / "databases" / "memory.sqlite3"
            backed_up_file.write_bytes(b"corrupted-bytes")

            ver_data = await (await client.post(f"/v1/system/backups/{bid}/verify")).json()
            assert ver_data["ok"] is True
            assert ver_data["valid"] is False
            assert len(ver_data["verification"]["errors"]) >= 1

            restore_bad = await client.post(f"/v1/system/backups/{bid}/restore", json={"confirm": True})
            assert restore_bad.status == 409
            assert (await restore_bad.json())["code"] == "corrupt_backup"

    asyncio.run(_run())

    # Non-owner actor gets 403 on read & write routes
    @web.middleware
    async def _non_owner_middleware(request: web.Request, handler):
        request[ACTOR_KEY] = {"role": "guest", "is_owner": False}
        return await handler(request)

    gated_app, _ = _make_app(tmp_path / "gated")
    gated_app.middlewares.append(_non_owner_middleware)

    async def _run_gated() -> None:
        async with TestClient(TestServer(gated_app)) as client:
            for method, url in (
                ("GET", "/v1/system/backups"),
                ("GET", "/v1/system/backups/bkp-1"),
                ("POST", "/v1/system/backups"),
                ("POST", "/v1/system/backups/bkp-1/verify"),
                ("POST", "/v1/system/backups/bkp-1/restore"),
                ("POST", "/v1/system/backups/prune"),
            ):
                resp = await client.request(method, url)
                assert resp.status == 403, f"{method} {url} -> {resp.status}" 

    asyncio.run(_run_gated())
