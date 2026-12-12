"""Synthetic profile operations run only by check_profile_upgrade in disposable homes."""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import time
from pathlib import Path
from uuid import uuid4

CHAT = "sess_profile_history"
ACTIVE = "sess_profile_active"
RUN = "req_fixture_running"
QUEUE = "req_fixture_queued"
AFTER = "req_fixture_after"
INTERRUPTED = 86


def guard(event, args):
    # Production startup may probe local model services. No connection may leave
    # the fixture, even if an endpoint is accidentally configured.
    if event in ("socket.connect", "socket.getaddrinfo"):
        raise ConnectionRefusedError("Offline profile rehearsal")


def interrupt():
    """Interrupt real migration DDL after Awake creation and before the request change."""
    original = sqlite3.connect

    def stop(sql):
        if sql.lstrip().startswith("ALTER TABLE requests ADD COLUMN journal_eligible"):
            os._exit(INTERRUPTED)

    def traced(database, *args, **kwargs):
        conn = original(database, *args, **kwargs)
        if Path(database).name == "modular_gateway.sqlite3":
            conn.set_trace_callback(stop)
        return conn

    sqlite3.connect = traced


def check_fresh(rt):
    profile = rt.identity.get()
    assert profile.owner_name == "Owner" and profile.ai_name == "Jaeger"
    assert (
        not profile.characters
        and not profile.channels
        and not getattr(profile, "unit_id", "")
    )
    assert not profile.active_character_id and not profile.objectives
    assert not (rt.state_dir / "secrets.env").exists()
    assert not os.environ.get("OPENAI_API_KEY")
    assert not rt.provider_config.list_pinned_cloud_models()
    assert not rt.routing.load().primary
    assert not rt.permission_rules.list_rules()
    assert not rt.authorized_grants.path.exists()
    assert not any(
        grant.granted_at for grant in rt.authorized_grants.list_standing_grants()
    )
    grants = rt.authorized_grants.list_folder_grants()
    assert [(g.root, set(g.operations)) for g in grants] == [
        (str(rt.workspace), {"find_metadata", "audit_secrets"})
    ]
    assert all(
        not row["workspace"] or row["workspace"] == str(rt.workspace)
        for row in rt.store.list_sessions()
    )
    assert not rt.store.list_messages(None)
    assert not rt.store.get_session(CHAT)
    assert not rt.store.get_request(RUN)
    assert not rt.store.get_request(QUEUE)
    assert not rt.store.list_pending_approvals() and not rt.store.list_scheduled_jobs()
    if hasattr(rt.store, "awake"):
        awake = rt.store.awake
        assert awake.snapshot()["first_wake"] is None and not awake.journal()
    return [profile.personality, profile.mission]


def seed(rt, marker):
    rt.identity.update(
        ai_name=f"Agent-{marker}",
        owner_name=f"Owner-{marker}",
        personality=f"Style-{marker}",
        mission=f"Mission-{marker}",
    )
    rt.provider_config.configure_provider("openai", api_key=f"fixture-{marker}")
    rt.provider_config.add_cloud_model(f"fixture-{marker}", provider="openai")
    rt.routing.update(primary=f"fixture-{marker}", background=f"background-{marker}")
    rt.permission_rules.add_rule(
        tool_name="write_file", arguments={"path": str(rt.workspace / "example.txt")}
    )
    read_only = rt.workspace.parent / "reference"
    read_only.mkdir()
    rt.authorized_grants.grant_folder(read_only, operations=["read_content"])
    rt.authorized_grants.upsert_standing_grant("workspace_feature_dev", enabled=False)
    (rt.workspace / "example.txt").write_text(marker)
    store = rt.store
    store.create_session(
        session_id=CHAT,
        title=f"History-{marker}",
        workspace=str(rt.workspace),
        metadata={"model": f"pin-{marker}", "pinned": True},
    )
    for i in range(104):
        store.append_message(
            CHAT, "user" if i % 2 == 0 else "assistant", f"{marker} {i} ✓"
        )
    store.create_session(session_id=ACTIVE, workspace=str(rt.workspace))
    store.propose_scheduled_job(
        CHAT, prompt=f"review-{marker}", due_at=time.time() + 86400
    )
    store.admit_request(ACTIVE, "unfinished", request_id=RUN)
    store.settle_request(
        RUN,
        "running",
        {
            "tool_receipts": [
                {"call_id": "before-restart", "tool": "read_file", "status": "ok"}
            ]
        },
    )
    store.set_session_status(ACTIVE, "running")
    store.admit_request(ACTIVE, "queued", request_id=QUEUE)


def compare(rt, marker):
    profile = rt.identity.get()
    assert (profile.owner_name, profile.ai_name) == (
        f"Owner-{marker}",
        f"Agent-{marker}",
    )
    assert (profile.personality, profile.mission) == (
        f"Style-{marker}",
        f"Mission-{marker}",
    )
    assert os.environ.get("OPENAI_API_KEY") == f"fixture-{marker}"
    assert (rt.state_dir / "secrets.env").stat().st_mode & 0o077 == 0
    routing = rt.routing.load()
    assert (routing.primary, routing.background) == (
        f"fixture-{marker}",
        f"background-{marker}",
    )
    pins = rt.provider_config.list_pinned_cloud_models()
    assert (
        len(pins) == 1
        and pins[0]["id"].endswith(f"fixture-{marker}")
        and pins[0]["pinned"]
    )
    rules = rt.permission_rules.list_rules()
    assert len(rules) == 1 and rules[0]["tool_name"] == "write_file"
    assert str(rt.workspace).lower() in rules[0]["pattern"]
    grants = rt.authorized_grants.list_folder_grants()
    assert not rt.authorized_grants.has_standing_grant("workspace_feature_dev")
    assert {grant.root: set(grant.operations) for grant in grants} == {
        str(rt.workspace): {"find_metadata", "audit_secrets"},
        str(rt.workspace.parent / "reference"): {"read_content"},
    }
    assert (rt.workspace / "example.txt").read_text() == marker
    store = rt.store
    chat = store.get_session(CHAT)
    assert chat["workspace"] == str(rt.workspace)
    assert chat["metadata"] == {"model": f"pin-{marker}", "pinned": True}
    history = store.list_messages(CHAT)
    assert [(row["role"], row["content"]) for row in history] == [
        ("user" if i % 2 == 0 else "assistant", f"{marker} {i} ✓") for i in range(104)
    ]
    assert store.search_messages(marker, session_id=CHAT)
    assert store.get_request(RUN)["status"] == "failed"
    assert store.get_request(QUEUE)["status"] == "interrupted"
    assert store.get_session(ACTIVE)["status"] == "idle"
    (proposal,) = store.list_pending_approvals()
    assert (
        proposal["session_id"] == CHAT and proposal["tool_name"] == "schedule-proposal"
    )
    assert json.loads(proposal["prompt"])["prompt"] == f"review-{marker}"
    assert not store.list_scheduled_jobs()
    handoff = store.list_messages(ACTIVE)
    assert len(handoff) == 1 and "read_file" in handoff[0]["content"]
    assert handoff[0]["metadata"]["verdict"] == "interrupted"
    for rid, prompt in ((RUN, "unfinished"), (QUEUE, "queued")):
        _, replay = store.admit_request(ACTIVE, prompt, request_id=rid)
        assert replay


def experience(store, create):
    awake = store.awake
    if create:
        assert awake.snapshot()["first_wake"] is None and not awake.journal()
        awake.apply(
            {
                "action": "configure",
                "operation_id": str(uuid4()),
                "revision": 0,
                "settings": {
                    "journal_work": True,
                    "workspace": False,
                    "menu_size": 120,
                },
            }
        )
        awake.apply({"action": "wake", "operation_id": str(uuid4()), "revision": 1})
        store.admit_request(CHAT, "synthetic receipt", request_id=AFTER)
        store.settle_request(AFTER, "completed", {"ok": True, "verdict": "complete"})
    snapshot = awake.snapshot()
    assert snapshot["first_wake"] and snapshot["revision"] == 2 and snapshot["custom"]
    assert (
        snapshot["settings"]["menu_size"] == 120
        and not snapshot["settings"]["workspace"]
    )
    entries = awake.journal()
    assert [entry["request_id"] for entry in entries] == [AFTER]
    return {
        "born": snapshot["first_wake"],
        "settings": snapshot["settings"],
        "journal": entries,
    }


def run(mode, marker):
    home = Path.home().resolve()
    root = home.parent
    if not sys.flags.isolated or not __debug__:
        raise SystemExit("This worker requires an isolated, unoptimized interpreter")
    assert home.name == "home" and Path.cwd() == root / "project"
    assert (
        root.parent.name.startswith("jaeger-upgrade-")
        and (root / ".disposable").read_text() == marker
    )
    os.umask(0o077)
    sys.addaudithook(guard)
    if mode == "interrupt":
        interrupt()
    packages = Path(os.environ["FIXTURE_PACKAGES"])
    sys.path[:0] = [str(item) for item in packages.glob("jaeger-*/src")]
    from jaeger_gateway import ModularGatewayRuntime

    for name in (
        "jaeger_gateway.store",
        "jaeger_cognition.identity",
        "jaeger_models.provider_config",
    ):
        assert Path(sys.modules[name].__file__).resolve().is_relative_to(packages)
    rt = ModularGatewayRuntime()
    result = {}
    try:
        assert rt.state_dir == home / ".jaeger" and rt.workspace == root / "project"
        if mode.startswith("seed") or mode == "empty":
            result["soul"] = check_fresh(rt)
        if mode.startswith("seed"):
            seed(rt, marker)
        if mode in ("upgrade", "restart", "rollback"):
            compare(rt, marker)
        if mode in ("upgrade", "restart"):
            result["awake"] = experience(rt.store, mode == "upgrade")
        if mode == "rollback":
            assert not hasattr(rt.store, "awake") and not rt.store.get_request(AFTER)
        if mode == "verify-second":
            compare(rt, marker)
            assert (
                rt.store.awake.snapshot()["first_wake"] is None
                and not rt.store.awake.journal()
            )
    finally:
        rt.close()
    print(json.dumps(result))


if __name__ == "__main__":
    run(*sys.argv[1:])
