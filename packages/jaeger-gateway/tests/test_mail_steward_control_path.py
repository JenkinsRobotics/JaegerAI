"""Gateway tool registration for the in-process Mail Steward add-on.

Does not set live gates, does not invoke Mail.app, does not start a second scheduler.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway import GatewayAuthPolicy, ModularGatewayRuntime
from jaeger_macos.mail_steward import ClassifierHint, InMemoryMailStore, MessageSnapshot

_ACTION_PATH_SPEC = importlib.util.spec_from_file_location(
    "_jaeger_test_mail_steward_action_path",
    Path(__file__).with_name("test_mail_steward_action_path.py"),
)
assert _ACTION_PATH_SPEC and _ACTION_PATH_SPEC.loader
_action_path_mod = importlib.util.module_from_spec(_ACTION_PATH_SPEC)
sys.modules[_ACTION_PATH_SPEC.name] = _action_path_mod
_ACTION_PATH_SPEC.loader.exec_module(_action_path_mod)
FakeAccount = _action_path_mod.FakeAccount
FakeAppleMailRunner = _action_path_mod.FakeAppleMailRunner
FakeMessage = _action_path_mod.FakeMessage
_write_vip_plist = _action_path_mod._write_vip_plist


def _out(result) -> dict:
    if isinstance(result, dict):
        return result
    if getattr(result, "ok", True) is False and not getattr(result, "output", None):
        return {"ok": False, "error": result.error}
    return json.loads(result.output)


def test_mail_steward_tool_registration_readiness_command_stop_and_negative_auth(tmp_path: Path) -> None:
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    rt.plugin_runtime.install("mail-manager")
    assert rt.plugin_runtime.set_enabled("mail-manager", True)["loaded"]
    # Unit test runs headless with no UI approval client; approve tool dispatch to verify Mail Steward's own gates.
    rt.tools._approval_handler = lambda _proposal, _verdict: True
    try:
        spec = rt.tools.get_spec("mail_steward")
        assert spec is not None
        triage = rt.tools.get_spec("plan_mail_triage")
        assert triage is not None and triage.read_only is True

        # Probe with TCC-denied runner: scan_ready is False, execute_ready is False, discovery fails honestly
        tcc_runner = FakeAppleMailRunner([])
        tcc_runner.fail_discover_with = "execution error: Not authorized to send Apple events to Mail (-1743)"
        rt.mail_steward.set_applescript_runner(tcc_runner)

        ready = _out(spec.handler({"action": "readiness"}))
        assert ready["ok"] is True
        assert ready["live_operation"] is False
        assert ready["execute_ready"] is False
        assert ready["scan_ready"] is False
        assert ready["enabled"] is False
        assert ready["native_auth_enabled"] is False
        assert "tcc_permission_denied" in ready["blocking_reasons"]
        assert "addon_disabled" in ready["blocking_reasons"]
        assert ready["live_gates"]["live_filing_allowed"] is False

        disc = _out(rt.tools.execute("mail_discover", {}, actor="owner:local"))
        assert disc["ok"] is False
        assert "TCCPermissionError" in (disc.get("error") or "")

        missing = _out(rt.tools.execute("mail_archive", {"account": "iCloud"}, actor="owner:local"))
        assert missing["ok"] is False
        assert "rfc_message_id" in (missing.get("error") or missing.get("reason") or "")

        cmd = _out(rt.tools.execute("mail_archive", {
            "account": "iCloud",
            "rfc_message_id": "<tool-1@fictional.example>",
        }, actor="owner:local"))
        assert cmd["ok"] is False
        assert cmd["reason"] in {"disabled", "live_mail_transport_unverified"}
        assert cmd.get("backend") == "none"
        assert cmd.get("live_operation") is False

        # Scan blocked: fall back to real reader; never report a successful empty inbox.
        class _Msg:
            def to_dict(self) -> dict:
                return {"id": "1", "category": "newsletter", "requires_approval": True}

        import jaeger_macos.mail_reader as mail_reader

        def _fake_list(**_k):
            return [object()]

        def _fake_plan(_msgs):
            return [_Msg()]

        orig_list = mail_reader.list_recent_mail
        orig_plan = mail_reader.plan_mail_triage
        try:
            mail_reader.list_recent_mail = _fake_list  # type: ignore[method-assign]
            mail_reader.plan_mail_triage = _fake_plan  # type: ignore[method-assign]
            fallback = _out(triage.handler({"account": "iCloud"}))
        finally:
            mail_reader.list_recent_mail = orig_list
            mail_reader.plan_mail_triage = orig_plan
        assert fallback["ok"] is True
        assert fallback["count"] == 1
        assert fallback["readback"] == "mail_reader.list_recent_mail"
        assert fallback.get("forwarded_to") != "mail_steward"

        store = InMemoryMailStore()
        store.add_message(MessageSnapshot(
            rfc_message_id="<tool-1@fictional.example>",
            account_id="iCloud",
            mailbox="INBOX",
            sender="Digest <digest@fictional-news.example>",
            subject="[Weekly] Fictional Digest",
            is_vip=False,
        ))
        rt.mail_steward.set_synthetic_runtime(message_fetcher=lambda _s: [], adapter=store)
        rt.mail_steward.update_settings({
            "enabled": True,
            "execution_mode": "read_only",
            "accounts": {
                "iCloud": {
                    "enabled": True,
                    "allowed_source_mailboxes": ["INBOX"],
                    "allowed_filing_destinations": ["Archive"],
                    "normal_trash_mailbox": "Deleted Messages",
                }
            },
        })
        syn = _out(rt.tools.execute("mail_steward", {"action": "run"}, actor="owner:local"))
        assert syn.get("live_operation") is False

        stopped = _out(rt.tools.execute("mail_steward", {"action": "stop"}, actor="owner:local"))
        assert stopped["stopped"] is True
        assert stopped["enabled"] is False
        after = _out(rt.tools.execute("mail_steward", {"action": "run"}, actor="owner:local"))
        assert after.get("skipped") is True
        assert after.get("reason") == "disabled"

        auth = GatewayAuthPolicy(tokens={"owner-secret": "owner:local"}, allow_loopback_unauthenticated=False)
        app = rt.build_app(auth=auth)

        async def _http() -> None:
            async with TestClient(TestServer(app)) as client:
                unauth = await client.get("/v1/addons/mail-steward/status")
                assert unauth.status == 401
                owner = await client.get(
                    "/v1/addons/mail-steward/status",
                    headers={"Authorization": "Bearer owner-secret"},
                )
                assert owner.status == 200
                body = await owner.json()
                assert body.get("state", body).get("live_gates", {}).get("live_filing_allowed") is False

        import asyncio
        asyncio.run(_http())
    finally:
        rt.close()


def test_typed_mail_tools_registry_dispatch_fake_mail_and_classifier_cannot_write(tmp_path: Path) -> None:
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    rt.plugin_runtime.install("mail-manager")
    assert rt.plugin_runtime.set_enabled("mail-manager", True)["loaded"]
    # Unit test runs headless with no UI approval client; approve tool dispatch to verify Mail Steward's own gates.
    rt.tools._approval_handler = lambda _proposal, _verdict: True
    try:
        for name in (
            "mail_discover", "mail_list", "mail_read", "mail_plan",
            "mail_move", "mail_archive", "mail_delete", "mail_tag", "mail_index",
            "mail_steward", "read_mail", "plan_mail_triage",
        ):
            assert rt.tools.get_spec(name) is not None, name

        offline_runner = FakeAppleMailRunner([])
        offline_runner.fail_discover_with = "execution error: mail_offline"
        rt.mail_steward.set_applescript_runner(offline_runner)

        listed = _out(rt.tools.execute("mail_list", {"account": "iCloud"}, actor="owner:local"))
        assert listed["ok"] is False
        assert "Fictional Digest" not in json.dumps(listed)

        store = InMemoryMailStore()
        store.add_message(MessageSnapshot(
            rfc_message_id="<tool-1@fictional.example>",
            account_id="iCloud",
            mailbox="INBOX",
            sender="Digest <digest@fictional-news.example>",
            subject="[Weekly] Fictional Digest",
            is_vip=False,
        ))
        store.add_message(MessageSnapshot(
            rfc_message_id="<tool-action@fictional.example>",
            account_id="iCloud",
            mailbox="INBOX",
            sender="Digest <digest@fictional-news.example>",
            subject="Action required",
            is_vip=False,
            classifier_hint=ClassifierHint(label="action_required", suggests_action=True),
        ))
        rt.mail_steward.set_synthetic_runtime(message_fetcher=lambda _s: [], adapter=store)
        rt.mail_steward.update_settings({
            "enabled": True,
            "execution_mode": "read_only",
            "filing_opt_in": True,
            "accounts": {
                "iCloud": {
                    "enabled": True,
                    "allowed_source_mailboxes": ["INBOX"],
                    "allowed_filing_destinations": ["Archive", "Newsletters"],
                    "normal_trash_mailbox": "Deleted Messages",
                }
            },
        })

        agg = _out(rt.tools.execute("mail_list", {"account": "iCloud"}, actor="owner:local"))
        assert agg["ok"] is True and agg["count"] == 2
        assert agg["include_content"] is False
        blob = json.dumps(agg)
        assert "Fictional Digest" not in blob
        assert "digest@fictional-news.example" not in blob
        assert agg["messages"][0]["message_ref"].startswith("sha256:")

        local = _out(rt.tools.execute("mail_read", {
            "account": "iCloud",
            "rfc_message_id": "<tool-1@fictional.example>",
            "include_content": True,
        }, actor="owner:local"))
        assert local["message"]["subject"] == "[Weekly] Fictional Digest"

        plan = _out(rt.tools.execute("mail_plan", {"account": "iCloud"}, actor="owner:local"))
        assert plan["proposal_only"] is True
        assert plan["classifier_cannot_authorize_write"] is True
        assert "Fictional Digest" not in json.dumps(plan)

        veto = _out(rt.tools.execute("mail_move", {
            "account": "iCloud",
            "rfc_message_id": "<tool-action@fictional.example>",
            "destination": "Newsletters",
        }, actor="owner:local"))
        assert veto["ok"] is False
        assert veto.get("status") in {"aborted_protected", "held", "planned_read_only"}
        assert store.count_by_message_id("iCloud", "INBOX", "<tool-action@fictional.example>") == 1
        assert veto["classifier_cannot_authorize_write"] is True
        assert veto["live_operation"] is False
        held_reasons = {p["reason"] for p in plan["proposals"]}
        assert "classifier_protective_veto" in held_reasons or "protected_action" in held_reasons or plan["held"] >= 1

        idx_status = _out(rt.tools.execute("mail_index", {"action": "status"}, actor="owner:local"))
        assert idx_status["ready"] is False
        assert idx_status["live_indexing"] is False
        assert idx_status["stores_content"] is False
        applied = _out(rt.tools.execute("mail_index", {"action": "apply", "account": "iCloud"}, actor="owner:local"))
        assert applied["ok"] is True
        assert applied["indexing_ready"] is False
        assert applied["live_indexing"] is False
        assert applied["count"] >= 1
        assert applied["upsert"]["inserted"] >= 1
        store.remove_message("iCloud", "INBOX", "<tool-1@fictional.example>")
        recon = _out(rt.tools.execute("mail_index", {"action": "apply", "account": "iCloud"}, actor="owner:local"))
        assert recon["deleted"] >= 1
        hits = _out(rt.tools.execute("mail_index", {"action": "search", "query": "icloud"}, actor="owner:local"))
        assert hits["cloud_content"] is False
        assert "Fictional Digest" not in json.dumps(hits)
    finally:
        rt.close()


def test_mail_tools_do_not_overwrite_live_operation_from_service(tmp_path: Path) -> None:
    from types import SimpleNamespace

    from jaeger_gateway.tools import make_tool_registrar
    from jaeger_gateway.tools.tools_mail_steward import register_mail_steward_tools
    from jaeger_tools import ToolRegistry

    class _LiveSvc:
        def execute_command(self, *_a, **_k):
            return {
                "ok": True,
                "status": "verified_moved",
                "backend": "apple_mail_transport",
                "live_operation": True,
            }

        def run_once(self, **_k):
            return {
                "ok": True,
                "mode": "execute",
                "status": "completed",
                "backend": "apple_mail_transport",
                "live_operation": True,
            }

        def disable(self):
            return {"enabled": False, "execution_mode": "read_only"}

        def readiness(self):
            return {"ok": True, "scan_ready": False}

    rt = SimpleNamespace(
        portable_core=False,
        mail_steward=_LiveSvc(),
        mail_steward_auth=SimpleNamespace(enabled=True, team_id="ABCD123456"),
        tools=ToolRegistry(workspace=tmp_path),
    )
    register_mail_steward_tools(rt, make_tool_registrar(rt))
    archived = _out(rt.tools.execute("mail_archive", {
        "account": "iCloud",
        "rfc_message_id": "<live-1@fictional.example>",
    }, actor="owner:local"))
    assert archived["live_operation"] is True
    assert archived["backend"] == "apple_mail_transport"
    ran = _out(rt.tools.execute("mail_steward", {"action": "run"}, actor="owner:local"))
    assert ran["live_operation"] is True
    ready = _out(rt.tools.execute("mail_steward", {"action": "readiness"}, actor="owner:local"))
    assert ready["native_auth_enabled"] is True
    assert ready["native_auth_team_id"] == "ABCD123456"
    assert "Hardened Runtime" not in json.dumps(ready)
    assert "ad-hoc" not in json.dumps(ready).lower()


def test_plan_mail_triage_reader_failure_is_unavailable_not_empty_success(tmp_path: Path) -> None:
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    rt.plugin_runtime.install("mail-manager")
    assert rt.plugin_runtime.set_enabled("mail-manager", True)["loaded"]
    tcc_runner = FakeAppleMailRunner([])
    tcc_runner.fail_discover_with = "execution error: Not authorized to send Apple events to Mail (-1743)"
    rt.mail_steward.set_applescript_runner(tcc_runner)
    import jaeger_macos.mail_reader as mail_reader

    orig = mail_reader.list_recent_mail

    def _boom(**_k):
        raise RuntimeError("mail.app missing in test")

    try:
        mail_reader.list_recent_mail = _boom  # type: ignore[method-assign]
        out = _out(rt.tools.get_spec("plan_mail_triage").handler({"account": "iCloud"}))
        assert out["ok"] is False
        assert out["unavailable"] is True
        assert out["count"] is None
        assert out["proposals"] is None
        assert "tcc_permission_denied" in (out.get("blocking_reasons") or [])
        assert out["reason"] == "mail_reader_unavailable"
    finally:
        mail_reader.list_recent_mail = orig
        rt.close()


def test_legacy_write_tools_cannot_bypass_steward_via_mail_reader(tmp_path: Path, monkeypatch) -> None:
    hits: list[str] = []

    def _boom_move(*_a, **_k):
        hits.append("move")
        raise AssertionError("mail_reader.move_mail_message must not run")

    def _boom_mark(*_a, **_k):
        hits.append("mark")
        raise AssertionError("mail_reader.mark_mail_message must not run")

    monkeypatch.setattr("jaeger_macos.mail_reader.move_mail_message", _boom_move)
    monkeypatch.setattr("jaeger_macos.mail_reader.mark_mail_message", _boom_mark)

    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    rt.plugin_runtime.install("mail-manager")
    assert rt.plugin_runtime.set_enabled("mail-manager", True)["loaded"]
    try:
        numeric = _out(rt.tools.execute("move_mail", {
            "message_id": "999",
            "destination_mailbox": "Archive",
            "account": "iCloud",
            "approved": True,
        }, actor="owner:local"))
        assert numeric["ok"] is False
        assert numeric["reason"] == "numeric_id_rfc_mapping_unavailable"
        assert hits == []

        rfc_move = _out(rt.tools.execute("move_mail", {
            "message_id": "<legacy-1@fictional.example>",
            "destination_mailbox": "Archive",
            "account": "iCloud",
            "approved": True,
        }, actor="owner:local"))
        assert rfc_move["ok"] is False
        assert rfc_move.get("reason") in {"disabled", "live_mail_transport_unverified"}
        assert hits == []

        mark = _out(rt.tools.execute("mark_mail", {
            "message_id": "999",
            "flagged": True,
            "account": "iCloud",
            "approved": True,
        }, actor="owner:local"))
        assert mark["ok"] is False
        assert mark["reason"] == "numeric_id_rfc_mapping_unavailable"
        assert hits == []
    finally:
        rt.close()


def test_tool_registry_to_real_transport_scanner_list_read_plan_and_vip_protection(tmp_path: Path) -> None:
    accounts = [
        FakeAccount(
            name="iCloud",
            uid="UID-ICLOUD-SCAN-1",
            enabled=True,
            mailboxes={
                "INBOX": [
                    FakeMessage(
                        local_id=101,
                        mid="news-1@fictional.example",
                        sender="Digest <digest@fictional-news.example>",
                        subject="[Weekly] Fictional Digest",
                        raw_headers=(
                            "From: Digest <digest@fictional-news.example>\r\n"
                            "List-Id: <weekly.fictional-news.example>\r\n"
                            "Precedence: bulk\r\n"
                            "Message-ID: <news-1@fictional.example>\r\n"
                        ),
                    ),
                    FakeMessage(
                        local_id=102,
                        mid="vip-1@fictional.example",
                        sender="Alice VIP <alice.vip@fictional.example>",
                        subject="Quick question",
                        raw_headers=(
                            "From: Alice VIP <alice.vip@fictional.example>\r\n"
                            "Message-ID: <vip-1@fictional.example>\r\n"
                        ),
                    ),
                ],
                "Newsletters": [],
                "Deleted Messages": [],
            },
        ),
    ]
    runner = FakeAppleMailRunner(accounts)
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    rt.plugin_runtime.install("mail-manager")
    assert rt.plugin_runtime.set_enabled("mail-manager", True)["loaded"]
    try:
        rt.mail_steward.set_applescript_runner(runner)

        # 1. Bounded probe makes scan_ready=True while execute_ready stays False (execution gates untouched)
        ready = _out(rt.tools.execute("mail_steward", {"action": "readiness"}, actor="owner:local"))
        assert ready["ok"] is True
        assert ready["scan_ready"] is True
        assert ready["execute_ready"] is False
        assert ready["live_gates"]["live_filing_allowed"] is False

        # 2. Missing VIP plist: nonempty rows, privacy-safe default, is_vip=None, all held in plan
        rt.mail_steward.update_settings({"vip_plist_path": str(tmp_path / "missing_vips.plist")})
        listed_agg = _out(rt.tools.execute("mail_list", {"account": "iCloud"}, actor="owner:local"))
        assert listed_agg["ok"] is True
        assert listed_agg["count"] == 2
        assert listed_agg["vip_available"] is False
        assert listed_agg["include_content"] is False
        assert listed_agg["live_operation"] is False
        assert all(m["is_vip"] is None for m in listed_agg["messages"])
        agg_blob = json.dumps(listed_agg)
        assert "Fictional Digest" not in agg_blob
        assert "digest@fictional-news.example" not in agg_blob
        assert "<news-1@fictional.example>" not in agg_blob

        listed_local = _out(rt.tools.execute("mail_list", {
            "account": "iCloud",
            "include_content": True,
        }, actor="owner:local"))
        assert listed_local["ok"] is True
        assert listed_local["count"] == 2
        mids = {m["rfc_message_id"] for m in listed_local["messages"]}
        assert mids == {"<news-1@fictional.example>", "<vip-1@fictional.example>"}

        read_agg = _out(rt.tools.execute("mail_read", {
            "account": "iCloud",
            "rfc_message_id": "<news-1@fictional.example>",
        }, actor="owner:local"))
        assert read_agg["ok"] is True
        assert read_agg["vip_available"] is False
        assert read_agg["message"]["is_vip"] is None
        assert "subject" not in read_agg["message"]

        read_local = _out(rt.tools.execute("mail_read", {
            "account": "iCloud",
            "rfc_message_id": "<news-1@fictional.example>",
            "include_content": True,
        }, actor="owner:local"))
        assert read_local["ok"] is True
        assert read_local["message"]["rfc_message_id"] == "<news-1@fictional.example>"
        assert read_local["message"]["subject"] == "[Weekly] Fictional Digest"

        plan_no_vip = _out(rt.tools.execute("mail_plan", {"account": "iCloud"}, actor="owner:local"))
        assert plan_no_vip["ok"] is True
        assert plan_no_vip["proposal_only"] is True
        assert plan_no_vip["vip_available"] is False
        assert plan_no_vip["count"] == 2
        assert plan_no_vip["held"] == 2
        assert plan_no_vip["eligible"] == 0
        assert "Fictional Digest" not in json.dumps(plan_no_vip)

        # 3. Valid 0600 VIPs.plist + filing rule: VIP protected, non-VIP newsletter eligible in plan
        vip_file = _write_vip_plist(tmp_path / "VIPs.plist", ["alice.vip@fictional.example"])
        rt.mail_steward.update_settings({
            "filing_opt_in": True,
            "vip_plist_path": str(vip_file),
            "accounts": {
                "iCloud": {
                    "enabled": True,
                    "allowed_source_mailboxes": ["INBOX"],
                    "allowed_filing_destinations": ["Newsletters"],
                    "normal_trash_mailbox": "Deleted Messages",
                }
            },
            "rules": [
                {
                    "rule_id": "file-newsletters",
                    "account_id": "iCloud",
                    "action": "file",
                    "destination_mailbox": "Newsletters",
                    "enabled": True,
                    "list_ids": ["weekly.fictional-news.example"],
                }
            ],
        })

        listed_vip = _out(rt.tools.execute("mail_list", {"account": "iCloud"}, actor="owner:local"))
        assert listed_vip["ok"] is True
        assert listed_vip["vip_available"] is True
        assert sorted(bool(m["is_vip"]) for m in listed_vip["messages"]) == [False, True]

        read_vip = _out(rt.tools.execute("mail_read", {
            "account": "iCloud",
            "rfc_message_id": "<vip-1@fictional.example>",
            "include_content": True,
        }, actor="owner:local"))
        assert read_vip["ok"] is True
        assert read_vip["vip_available"] is True
        assert read_vip["message"]["is_vip"] is True

        plan_vip = _out(rt.tools.execute("mail_plan", {
            "account": "iCloud",
            "include_content": True,
        }, actor="owner:local"))
        assert plan_vip["ok"] is True
        assert plan_vip["vip_available"] is True
        assert plan_vip["held"] == 1
        assert plan_vip["eligible"] == 1
        by_mid = {p["rfc_message_id"]: p for p in plan_vip["proposals"]}
        assert by_mid["<vip-1@fictional.example>"]["decision"] == "hold"
        assert by_mid["<news-1@fictional.example>"]["decision"] == "move"

        # 4. Strictly read-only ops only; zero writes
        ops = {c[0] for c in runner.calls}
        assert ops <= {"discover_accounts", "list_mailbox_page", "fetch_by_message_id"}
        assert "move_by_message_id" not in ops
        assert "sync_account" not in ops
    finally:
        rt.close()


def test_tool_registry_real_transport_tcc_and_unavailable_errors(tmp_path: Path) -> None:
    runner = FakeAppleMailRunner([
        FakeAccount(name="iCloud", uid="UID-ICLOUD-1", enabled=True, mailboxes={"INBOX": []}),
    ])
    runner.fail_discover_with = "execution error: Not authorized to send Apple events to Mail (-1743)"
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    rt.plugin_runtime.install("mail-manager")
    assert rt.plugin_runtime.set_enabled("mail-manager", True)["loaded"]
    try:
        rt.mail_steward.set_applescript_runner(runner)

        ready = _out(rt.tools.execute("mail_steward", {"action": "readiness"}, actor="owner:local"))
        assert ready["scan_ready"] is False
        assert ready["read_only_probe"]["tcc_denied"] is True
        assert "tcc_permission_denied" in ready["blocking_reasons"]

        for tool_name, args in (
            ("mail_list", {"account": "iCloud"}),
            ("mail_read", {"account": "iCloud", "rfc_message_id": "<m@fictional.example>"}),
            ("mail_plan", {"account": "iCloud"}),
        ):
            res = _out(rt.tools.execute(tool_name, args, actor="owner:local"))
            assert res["ok"] is False
            assert res["reason"] == "tcc_permission_denied"
            assert "TCCPermissionError" in (res.get("error") or "")
            assert res["live_operation"] is False

        runner.fail_discover_with = None
        unknown = _out(rt.tools.execute("mail_list", {"account": "NonExistent"}, actor="owner:local"))
        assert unknown["ok"] is False
        assert unknown["reason"] == "account_unavailable"
        assert unknown["count"] == 0
        assert unknown["messages"] == []
    finally:
        rt.close()

