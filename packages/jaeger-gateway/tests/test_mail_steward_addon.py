"""Isolated Gateway tests for Jaeger-owned Mail Steward add-on.

Covers:
- Default-off and safe read-only mode
- Bounded account-scoped settings validation (numeric inputs, category & mapping preservation,
  wrong-account Trash rejection, live-gate enforcement blocking execute mode)
- Save -> reload persistence across service restart
- Single gateway scheduler integration (`run_mail_steward_tick`) without a second loop
- Disable behavior stops future ticks and persists across reload
- Owner-local authenticated HTTP API (`/v1/addons/mail-steward/*`)

All fixtures are strictly fictional. Zero Mail.app, network, or live-service access.
"""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any

import pytest
from aiohttp.test_utils import TestClient, TestServer, make_mocked_request

from jaeger_gateway import GatewayAuthPolicy, ModularGatewayRuntime, create_gateway_app
from jaeger_gateway.mail_steward_service import MailStewardAddonService
from jaeger_gateway.runtime_modules.scheduler_service import run_mail_steward_tick
from jaeger_macos.mail_steward import (
    ExecutionRecord,
    InMemoryMailStore,
    JsonlLedger,
    MailSteward,
    MessageSnapshot,
    OutcomeStatus,
)


def _sample_settings_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "enabled": True,
        "execution_mode": "read_only",
        "cadence_seconds": 300,
        "max_messages_per_run": 15,
        "max_actions_per_run": 0,
        "filing_opt_in": True,
        "marketing_trash_opt_in": False,
        "accounts": {
            "iCloud": {
                "enabled": True,
                "allowed_source_mailboxes": ["INBOX"],
                "allowed_filing_destinations": ["Newsletters", "Receipts"],
                "normal_trash_mailbox": "Deleted Messages",
            }
        },
        "rules": [
            {
                "rule_id": "rule-fictional-news",
                "account_id": "iCloud",
                "category": "newsletter",
                "action": "file",
                "destination_mailbox": "Newsletters",
                "enabled": True,
                "allowed_source_mailboxes": ["INBOX"],
                "sender_domains": ["fictional-news.example"],
                "sender_addresses": [],
                "list_ids": ["weekly.fictional-news.example"],
                "required_headers": [["List-Unsubscribe", "fictional-news.example"]],
                "subject_prefixes": ["[Weekly]"],
            }
        ],
    }
    payload.update(overrides)
    return payload


def _fictional_msg(
    mid: str = "<addon-1@fictional.example>",
    *,
    is_vip: bool | None = False,
    subject: str = "[Weekly] Engineering Notes",
) -> MessageSnapshot:
    return MessageSnapshot(
        rfc_message_id=mid,
        account_id="iCloud",
        mailbox="INBOX",
        sender="Digest <digest@fictional-news.example>",
        subject=subject,
        headers={
            "From": "Digest <digest@fictional-news.example>",
            "List-Id": "<weekly.fictional-news.example>",
            "List-Unsubscribe": "<https://fictional-news.example/unsub>",
        },
        is_flagged=False,
        is_unread=True,
        is_vip=is_vip,
    )


def test_default_off_read_only_and_save_reload_preserves_categories_and_mappings(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    svc1 = MailStewardAddonService(state_dir)

    snap = svc1.snapshot()
    assert snap["settings"]["enabled"] is False
    assert snap["settings"]["execution_mode"] == "read_only"
    assert snap["settings"]["live_gates"]["live_filing_allowed"] is False
    assert snap["state"]["last_run_status"] == "idle"
    assert snap["state"]["run_count"] == 0

    # Save valid bounded settings
    saved = svc1.update_settings(_sample_settings_payload())
    assert saved["enabled"] is True
    assert saved["cadence_seconds"] == 300
    assert saved["rules"][0]["category"] == "newsletter"
    assert saved["rules"][0]["destination_mailbox"] == "Newsletters"

    # Reload from disk in a fresh service instance
    svc2 = MailStewardAddonService(state_dir)
    reloaded = svc2.get_settings()
    assert reloaded["enabled"] is True
    assert reloaded["cadence_seconds"] == 300
    assert reloaded["max_messages_per_run"] == 15
    assert reloaded["accounts"]["iCloud"]["normal_trash_mailbox"] == "Deleted Messages"
    assert reloaded["accounts"]["iCloud"]["allowed_filing_destinations"] == ["Newsletters", "Receipts"]
    assert len(reloaded["rules"]) == 1
    assert reloaded["rules"][0]["rule_id"] == "rule-fictional-news"
    assert reloaded["rules"][0]["category"] == "newsletter"
    assert reloaded["rules"][0]["destination_mailbox"] == "Newsletters"


def test_settings_validation_rejects_bad_numerics_wrong_trash_and_unverified_execute(tmp_path: Path) -> None:
    svc = MailStewardAddonService(tmp_path / "state")

    # Reject bool-as-int and out-of-bounds cadence/caps
    with pytest.raises(ValueError, match="cadence_seconds"):
        svc.update_settings(_sample_settings_payload(cadence_seconds=True))
    with pytest.raises(ValueError, match="cadence_seconds"):
        svc.update_settings(_sample_settings_payload(cadence_seconds=10))
    with pytest.raises(ValueError, match="max_messages_per_run"):
        svc.update_settings(_sample_settings_payload(max_messages_per_run=500))

    # Reject execute mode before live TCC/mail verification and separate pilot approval
    with pytest.raises(ValueError, match="read_only"):
        svc.update_settings(_sample_settings_payload(execution_mode="execute"))

    # Reject wrong-account Trash mailbox (e.g. "Trash" on Exchange instead of "Deleted Items")
    bad_accounts = {
        "Exchange": {
            "enabled": True,
            "allowed_source_mailboxes": ["Inbox"],
            "allowed_filing_destinations": ["Archive"],
            "normal_trash_mailbox": "Trash",
        }
    }
    with pytest.raises(ValueError, match="Trash"):
        svc.update_settings(_sample_settings_payload(accounts=bad_accounts, rules=[]))

    # Reject permanent delete destination
    bad_dest_accounts = {
        "iCloud": {
            "enabled": True,
            "allowed_source_mailboxes": ["INBOX"],
            "allowed_filing_destinations": ["permanent_delete"],
            "normal_trash_mailbox": "Deleted Messages",
        }
    }
    with pytest.raises(ValueError, match="forbidden"):
        svc.update_settings(_sample_settings_payload(accounts=bad_dest_accounts, rules=[]))


def test_single_scheduler_tick_save_run_disable_and_estop(tmp_path: Path) -> None:
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    rt.plugin_runtime.install("mail-manager")
    assert rt.plugin_runtime.set_enabled("mail-manager", True)["loaded"]
    try:
        # Default-off: scheduler tick does nothing
        assert run_mail_steward_tick(rt, now=1000.0) is None

        # Enable in read-only mode with fictional messages injected via synthetic fetcher
        rt.mail_steward.update_settings(_sample_settings_payload())
        store = InMemoryMailStore()
        msgs = [
            _fictional_msg("<addon-ok@fictional.example>", is_vip=False),
            _fictional_msg("<addon-novip@fictional.example>", is_vip=None),
        ]
        for m in msgs:
            store.add_message(m)

        rt.mail_steward.set_synthetic_runtime(
            message_fetcher=lambda _settings: list(msgs),
            adapter=store,
        )

        # First due tick executes read-only plan (zero moves)
        res = run_mail_steward_tick(rt, now=1000.0)
        assert res is not None
        assert res["ok"] is True
        assert res["mode"] == "read_only"
        assert res["summary"]["evaluated"] == 2
        assert res["summary"]["planned_read_only"] == 1
        assert res["summary"]["held"] == 1
        assert store.move_calls == []  # Never moves in read-only!

        # Next tick before cadence elapses is skipped
        assert run_mail_steward_tick(rt, now=1050.0) is None

        # Visible state updated and privacy-safe (no raw sender/subject)
        state = rt.mail_steward.get_state()
        assert state["run_count"] == 1
        assert state["last_run_status"] == "completed"
        state_json = str(state)
        assert "digest@fictional-news.example" not in state_json
        assert "Engineering Notes" not in state_json

        # Disable stops future ticks even when cadence elapsed, and persists across reload
        rt.mail_steward.disable()
        assert run_mail_steward_tick(rt, now=2000.0) is None
        reloaded = MailStewardAddonService(tmp_path / "state")
        assert reloaded.get_settings()["enabled"] is False
    finally:
        rt.close()


@pytest.mark.asyncio
async def test_owner_local_authenticated_http_routes(tmp_path: Path) -> None:
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    rt.plugin_runtime.install("mail-manager")
    assert rt.plugin_runtime.set_enabled("mail-manager", True)["loaded"]
    auth = GatewayAuthPolicy(
        tokens={
            "owner-secret-token": "owner:local",
            "guest-secret-token": "guest:viewer",
        },
        allow_loopback_unauthenticated=False,
        allow_private_network_unauthenticated=False,
    )
    app = rt.build_app(auth=auth)
    try:
        async with TestClient(TestServer(app)) as client:
            # 1. Unauthenticated -> 401
            r_unauth = await client.get("/v1/addons/mail-steward/status")
            assert r_unauth.status == 401

            # 2. Non-owner token -> 403
            r_guest = await client.get(
                "/v1/addons/mail-steward/status",
                headers={"Authorization": "Bearer guest-secret-token"},
            )
            assert r_guest.status == 403

            # 3. Authenticated owner on loopback -> 200 (default-off, read_only)
            owner_hdrs = {"Authorization": "Bearer owner-secret-token"}
            r_status = await client.get("/v1/addons/mail-steward/status", headers=owner_hdrs)
            assert r_status.status == 200
            body = await r_status.json()
            assert body["ok"] is True
            assert body["settings"]["enabled"] is False
            assert body["settings"]["execution_mode"] == "read_only"

            # 4. Save settings -> 200
            r_save = await client.put(
                "/v1/addons/mail-steward/settings",
                headers=owner_hdrs,
                json=_sample_settings_payload(),
            )
            assert r_save.status == 200
            saved = await r_save.json()
            assert saved["settings"]["enabled"] is True
            assert saved["settings"]["rules"][0]["category"] == "newsletter"

            # 5. Attempt to enable execute mode without verified live gates -> 400
            r_bad = await client.put(
                "/v1/addons/mail-steward/settings",
                headers=owner_hdrs,
                json=_sample_settings_payload(execution_mode="execute"),
            )
            assert r_bad.status == 400

            # 6. Inject fictional message and trigger read-only run -> 200
            store = InMemoryMailStore()
            msg = _fictional_msg("<http-1@fictional.example>", is_vip=False)
            store.add_message(msg)
            rt.mail_steward.set_synthetic_runtime(
                message_fetcher=lambda _s: [msg],
                adapter=store,
            )
            r_run = await client.post("/v1/addons/mail-steward/run", headers=owner_hdrs, json={})
            assert r_run.status == 200
            run_data = await r_run.json()
            assert run_data["ok"] is True
            assert run_data["run"]["summary"]["planned_read_only"] == 1
            assert store.move_calls == []

            # 7. Ledger endpoint returns privacy-safe records
            r_ledger = await client.get("/v1/addons/mail-steward/ledger", headers=owner_hdrs)
            assert r_ledger.status == 200
            ledger_data = await r_ledger.json()
            assert ledger_data["ok"] is True
            assert len(ledger_data["records"]) == 1
            assert ledger_data["records"][0]["status"] == OutcomeStatus.PLANNED_READ_ONLY.value

            # 8. Disable endpoint -> 200 and disabled
            r_dis = await client.post("/v1/addons/mail-steward/disable", headers=owner_hdrs, json={})
            assert r_dis.status == 200
            dis_data = await r_dis.json()
            assert dis_data["settings"]["enabled"] is False
    finally:
        rt.close()


@pytest.mark.asyncio
async def test_production_auth_policy_requires_explicit_owner_bearer_and_loopback(tmp_path: Path) -> None:
    """Regression test for P0: production allow_loopback_unauthenticated=True must NOT grant access."""
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    rt.plugin_runtime.install("mail-manager")
    assert rt.plugin_runtime.set_enabled("mail-manager", True)["loaded"]
    prod_auth = GatewayAuthPolicy(
        tokens={
            "owner-prod-token": "owner:token",
            "guest-prod-token": "guest:viewer",
        },
        allow_loopback_unauthenticated=True,
        allow_private_network_unauthenticated=True,
    )
    app = rt.build_app(auth=prod_auth)
    endpoints = [
        ("GET", "/v1/addons/mail-steward/status", None),
        ("GET", "/v1/addons/mail-steward/settings", None),
        ("PUT", "/v1/addons/mail-steward/settings", {"enabled": True}),
        ("GET", "/v1/addons/mail-steward/ledger", None),
        ("POST", "/v1/addons/mail-steward/run", {}),
        ("POST", "/v1/addons/mail-steward/disable", {}),
    ]
    try:
        async with TestClient(TestServer(app)) as client:
            # 1. Unauthenticated loopback MUST be rejected (401) across every endpoint
            for method, path, body in endpoints:
                resp = await client.request(method, path, json=body)
                assert resp.status == 401, f"unauth loopback unexpectedly got {resp.status} on {method} {path}"

            # 2. Unauthenticated loopback with Tailscale-User-Login header MUST be rejected (401)
            r_ts = await client.get(
                "/v1/addons/mail-steward/status",
                headers={"Tailscale-User-Login": "owner@example.com"},
            )
            assert r_ts.status == 401

            # 3. Guest bearer on loopback MUST be rejected (403) across every endpoint
            guest_hdrs = {"Authorization": "Bearer guest-prod-token"}
            for method, path, body in endpoints:
                resp = await client.request(method, path, headers=guest_hdrs, json=body)
                assert resp.status == 403, f"guest unexpectedly got {resp.status} on {method} {path}"

            # 4. Owner bearer on loopback MUST succeed (200)
            owner_hdrs = {"Authorization": "Bearer owner-prod-token"}
            r_owner_local = await client.get("/v1/addons/mail-steward/status", headers=owner_hdrs)
            assert r_owner_local.status == 200

            # 5. Owner bearer on loopback with proxy forwarding headers MUST be rejected (403)
            for proxy_hdr, proxy_val in (
                ("X-Forwarded-For", "203.0.113.9"),
                ("X-Real-IP", "203.0.113.9"),
                ("CF-Connecting-IP", "203.0.113.9"),
                ("Forwarded", "for=203.0.113.9"),
                ("Tailscale-User-Login", "owner@example.com"),
                ("X-Real-IP", ""),
            ):
                r_proxied = await client.get(
                    "/v1/addons/mail-steward/status",
                    headers={**owner_hdrs, proxy_hdr: proxy_val},
                )
                assert r_proxied.status == 403, f"expected 403 for {proxy_hdr}={proxy_val!r}, got {r_proxied.status}"

        # 6. Owner bearer from non-loopback remote IP MUST be rejected (403) through full create_gateway_app stack
        class _RemoteTransport:
            def get_extra_info(self, key: str, default: Any = None) -> Any:
                if key == "peername":
                    return ("192.168.1.50", 54321)
                return default

        for method, path, _body in endpoints:
            req = make_mocked_request(
                method,
                path,
                headers={
                    "Host": "127.0.0.1:8790",
                    "Authorization": "Bearer owner-prod-token",
                },
                transport=_RemoteTransport(),
            )
            assert req.remote == "192.168.1.50"
            resp = await app._handle(req)
            assert resp.status == 403, f"owner remote unexpectedly got {resp.status} on {method} {path}"

        # 7. Default create_gateway_app(auth=None) has allow_loopback_unauthenticated=True and no tokens -> fail closed (401)
        default_app = create_gateway_app(
            store=rt.store,
            coordinator=rt.coordinator,
            hub=rt.hub,
            mail_steward_service=rt.mail_steward,
        )
        async with TestClient(TestServer(default_app)) as default_client:
            r_default_unauth = await default_client.get("/v1/addons/mail-steward/status")
            assert r_default_unauth.status == 401
    finally:
        rt.close()


@pytest.mark.asyncio
async def test_post_run_force_cannot_bypass_disabled(tmp_path: Path) -> None:
    """Regression test: POST /run force=True and service.run_once(force=True) never bypass disabled."""
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    rt.plugin_runtime.install("mail-manager")
    assert rt.plugin_runtime.set_enabled("mail-manager", True)["loaded"]
    auth = GatewayAuthPolicy(
        tokens={"owner-secret": "owner:local"},
        allow_loopback_unauthenticated=True,
    )
    app = rt.build_app(auth=auth)
    fetcher_calls = 0

    def _fetcher(_settings: Any) -> list[MessageSnapshot]:
        nonlocal fetcher_calls
        fetcher_calls += 1
        return [_fictional_msg("<force-test@fictional.example>")]

    rt.mail_steward.set_synthetic_runtime(message_fetcher=_fetcher, adapter=InMemoryMailStore())
    try:
        # Direct service call with force=True while disabled must skip and never call fetcher
        direct = rt.mail_steward.run_once(force=True)
        assert direct["ok"] is True and direct["skipped"] is True and direct["reason"] == "disabled"
        assert direct.get("live_operation") is False
        assert fetcher_calls == 0

        async with TestClient(TestServer(app)) as client:
            hdrs = {"Authorization": "Bearer owner-secret"}
            # HTTP POST /run with force=True must be rejected (400)
            r_force = await client.post("/v1/addons/mail-steward/run", headers=hdrs, json={"force": True})
            assert r_force.status == 400
            assert fetcher_calls == 0
            assert rt.mail_steward.get_state()["run_count"] == 0

            # HTTP POST /run with force=False also rejected (force parameter not supported)
            r_force_false = await client.post("/v1/addons/mail-steward/run", headers=hdrs, json={"force": False})
            assert r_force_false.status == 400

            # HTTP POST /run with empty body while disabled returns skipped, never executes
            r_skip = await client.post("/v1/addons/mail-steward/run", headers=hdrs, json={})
            assert r_skip.status == 200
            skip_body = await r_skip.json()
            assert skip_body["run"]["skipped"] is True
            assert skip_body["run"]["reason"] == "disabled"
            assert fetcher_calls == 0
    finally:
        rt.close()


@pytest.mark.asyncio
async def test_status_and_http_ledger_never_disclose_raw_mid_or_mailbox_but_disk_ledger_reconciles(
    tmp_path: Path,
) -> None:
    """Regression test: raw RFC Message-ID & mailbox names never appear in status or HTTP ledger."""
    state_dir = tmp_path / "state"
    rt = ModularGatewayRuntime(state_dir=state_dir, workspace=tmp_path)
    rt.plugin_runtime.install("mail-manager")
    assert rt.plugin_runtime.set_enabled("mail-manager", True)["loaded"]
    auth = GatewayAuthPolicy(
        tokens={"owner-secret": "owner:local"},
        allow_loopback_unauthenticated=True,
    )
    app = rt.build_app(auth=auth)
    secret_mid = "<private-mid-7741@fictional.example>"
    unknown_mid = "<unknown-mid-8822@fictional.example>"

    try:
        rt.mail_steward.update_settings(_sample_settings_payload())
        store = InMemoryMailStore()
        msg = _fictional_msg(secret_mid, is_vip=False)
        store.add_message(msg)
        rt.mail_steward.set_synthetic_runtime(message_fetcher=lambda _s: [msg], adapter=store)
        rt.mail_steward.run_once()

        # Also append a durable UNKNOWN record directly to the private on-disk ledger
        unknown_rec = ExecutionRecord(
            timestamp_utc="2026-12-21T00:00:00+00:00",
            rfc_message_id=unknown_mid,
            origin_account="iCloud",
            origin_mailbox="INBOX",
            target_account="iCloud",
            target_mailbox="Newsletters",
            status=OutcomeStatus.UNKNOWN,
            reason="move_timeout",
            rule_id="rule-fictional-news",
            phase="move",
            details=("simulated timeout in INBOX -> Newsletters",),
        )
        rt.mail_steward._ledger.append(unknown_rec)

        async with TestClient(TestServer(app)) as client:
            hdrs = {"Authorization": "Bearer owner-secret"}

            # 1. GET /status must NOT disclose raw RFC Message-IDs or mailbox names
            r_status = await client.get("/v1/addons/mail-steward/status", headers=hdrs)
            assert r_status.status == 200
            status_text = await r_status.text()
            status_json = json.loads(status_text)
            assert status_json["state"]["unresolved_unknown_count"] == 1
            assert "unresolved_unknown_ids" not in status_json["state"]
            for forbidden in (secret_mid, unknown_mid, "INBOX", "Newsletters", "Receipts", "Deleted Messages"):
                assert forbidden not in status_text, f"status leaked {forbidden!r}"

            # 2. GET /ledger must NOT disclose raw RFC Message-IDs, mailbox names, or raw details
            r_ledger = await client.get("/v1/addons/mail-steward/ledger", headers=hdrs)
            assert r_ledger.status == 200
            ledger_text = await r_ledger.text()
            ledger_json = json.loads(ledger_text)
            assert ledger_json["total_count"] == 2
            assert ledger_json["unresolved_unknown_count"] == 1
            assert "unresolved_unknown_ids" not in ledger_json
            for forbidden in (secret_mid, unknown_mid, "INBOX", "Newsletters", "Receipts", "Deleted Messages"):
                assert forbidden not in ledger_text, f"HTTP ledger leaked {forbidden!r}"
            for rec in ledger_json["records"]:
                assert rec["message_ref"].startswith("sha256:")
                assert "rfc_message_id" not in rec
                assert "origin_mailbox" not in rec
                assert "target_mailbox" not in rec
                assert "details" not in rec

        # 3. Private on-disk ledger MUST preserve full raw fields at 0600 for reconciliation
        ledger_file = state_dir / "mail_steward" / "ledger.jsonl"
        assert ledger_file.is_file()
        assert stat.S_IMODE(os.stat(ledger_file).st_mode) == 0o600
        reloaded_ledger = JsonlLedger(ledger_file)
        assert reloaded_ledger.unresolved_unknown_ids() == [unknown_mid]

        recon_store = InMemoryMailStore()
        recon_store.add_message(_fictional_msg(unknown_mid, is_vip=False))
        steward = MailSteward(
            rt.mail_steward._build_policy(rt.mail_steward.get_settings()),
            recon_store,
            ledger=reloaded_ledger,
        )
        recon = steward.reconcile_unknown(unknown_mid)
        assert recon.status == OutcomeStatus.RECONCILED_STILL_AT_SOURCE
        assert reloaded_ledger.unresolved_unknown_ids() == []
    finally:
        rt.close()


@pytest.mark.asyncio
async def test_partial_settings_update_preserves_accounts_and_rules(tmp_path: Path) -> None:
    """Regression test: partial PUT /settings updates only supplied fields without dropping accounts/rules."""
    state_dir = tmp_path / "state"
    rt = ModularGatewayRuntime(state_dir=state_dir, workspace=tmp_path)
    rt.plugin_runtime.install("mail-manager")
    assert rt.plugin_runtime.set_enabled("mail-manager", True)["loaded"]
    auth = GatewayAuthPolicy(
        tokens={"owner-secret": "owner:local"},
        allow_loopback_unauthenticated=True,
    )
    app = rt.build_app(auth=auth)
    try:
        async with TestClient(TestServer(app)) as client:
            hdrs = {"Authorization": "Bearer owner-secret"}

            # Save initial full settings with accounts + rules
            r1 = await client.put("/v1/addons/mail-steward/settings", headers=hdrs, json=_sample_settings_payload())
            assert r1.status == 200

            # Partial update: change only cadence_seconds -> accounts & rules must stay intact
            r2 = await client.put("/v1/addons/mail-steward/settings", headers=hdrs, json={"cadence_seconds": 600})
            assert r2.status == 200
            body2 = await r2.json()
            assert body2["settings"]["cadence_seconds"] == 600
            assert body2["settings"]["enabled"] is True
            assert "iCloud" in body2["settings"]["accounts"]
            assert len(body2["settings"]["rules"]) == 1
            assert body2["settings"]["rules"][0]["rule_id"] == "rule-fictional-news"

            # Unknown key rejected (400) without mutating saved settings
            r_unk = await client.put("/v1/addons/mail-steward/settings", headers=hdrs, json={"bogus_key": 1})
            assert r_unk.status == 400

            # Attempting to override live_gates + execution_mode rejected (400)
            r_esc = await client.put(
                "/v1/addons/mail-steward/settings",
                headers=hdrs,
                json={"live_gates": {"live_filing_allowed": True}, "execution_mode": "execute"},
            )
            assert r_esc.status == 400

            # Clearing accounts while rules still reference iCloud rejected (400)
            r_orphan = await client.put("/v1/addons/mail-steward/settings", headers=hdrs, json={"accounts": {}})
            assert r_orphan.status == 400

        # Reload from disk confirms partial update persisted cleanly without dropping accounts/rules
        reloaded = MailStewardAddonService(state_dir).get_settings()
        assert reloaded["cadence_seconds"] == 600
        assert reloaded["execution_mode"] == "read_only"
        assert reloaded["live_gates"]["live_filing_allowed"] is False
        assert "iCloud" in reloaded["accounts"]
        assert len(reloaded["rules"]) == 1
    finally:
        rt.close()


@pytest.mark.asyncio
async def test_native_mail_auth_endpoint_disabled_by_default(tmp_path: Path) -> None:
    """Default ModularGatewayRuntime MUST disable native mail auth (no secret file, no socket, 410 on legacy TCP mint)."""
    from jaeger_gateway.mail_steward_auth import NATIVE_MAIL_SOCKET_RELPATH

    state_dir = tmp_path / "state_default"
    prod_auth = GatewayAuthPolicy(
        tokens={"owner-prod-token": "owner:token"},
        allow_loopback_unauthenticated=True,
        allow_private_network_unauthenticated=True,
    )
    rt = ModularGatewayRuntime(state_dir=state_dir, workspace=tmp_path)
    rt.plugin_runtime.install("mail-manager")
    assert rt.plugin_runtime.set_enabled("mail-manager", True)["loaded"]
    app = rt.build_app(auth=prod_auth)
    socket_path = state_dir / NATIVE_MAIL_SOCKET_RELPATH
    legacy_secret_path = state_dir / "run" / "mail-steward-native.secret"
    try:
        assert rt.mail_steward_auth.enabled is False
        assert not socket_path.exists()
        assert not legacy_secret_path.exists()

        with pytest.raises(RuntimeError, match="disabled"):
            await rt.mail_steward_auth.start_unix_proxy()

        async with TestClient(TestServer(app)) as client:
            # Legacy loopback TCP token minting endpoint is permanently disabled (410 Gone)
            assert (await client.post("/v1/addons/mail-steward/auth/session")).status == 410
            assert (
                await client.post(
                    "/v1/addons/mail-steward/auth/session",
                    headers={"Authorization": "Bearer owner-prod-token"},
                )
            ).status == 410

            # Explicit owner bearer on regular Mail Steward status still works
            assert (
                await client.get(
                    "/v1/addons/mail-steward/status",
                    headers={"Authorization": "Bearer owner-prod-token"},
                )
            ).status == 200
    finally:
        rt.close()


async def _unix_http_json(
    sock_path: Path,
    method: str,
    target: str,
    body: dict[str, Any] | None = None,
) -> tuple[int, dict[str, Any]]:
    import asyncio

    reader, writer = await asyncio.open_unix_connection(str(sock_path))
    try:
        raw_body = json.dumps(body).encode("utf-8") if body is not None else b""
        hdrs = f"{method} {target} HTTP/1.1\r\nHost: localhost\r\nAccept: application/json\r\n"
        if body is not None:
            hdrs += f"Content-Type: application/json\r\nContent-Length: {len(raw_body)}\r\n"
        else:
            hdrs += "Content-Length: 0\r\n"
        hdrs += "Connection: close\r\n\r\n"
        writer.write(hdrs.encode("ascii") + raw_body)
        await writer.drain()
        raw = await asyncio.wait_for(reader.read(65_536), timeout=3.0)
        head, _, payload = raw.partition(b"\r\n\r\n")
        first_line = head.decode("ascii", errors="replace").splitlines()[0]
        status = int(first_line.split(" ")[1])
        return status, json.loads(payload.decode("utf-8"))
    finally:
        writer.close()
        await writer.wait_closed()


@pytest.mark.asyncio
async def test_native_scoped_mail_auth_handoff_save_reload_disable_and_denials(tmp_path: Path) -> None:
    """When explicitly enabled with a valid team_id, AF_UNIX proxy enforces peer verification, allowlist, save/reload/disable."""
    import tempfile

    from jaeger_gateway.mail_steward_auth import MailStewardNativeAuth, PeerVerificationResult

    state_dir = tmp_path / "state"
    prod_auth = GatewayAuthPolicy(
        tokens={
            "owner-prod-token": "owner:token",
            "guest-prod-token": "guest:viewer",
        },
        allow_loopback_unauthenticated=True,
        allow_private_network_unauthenticated=True,
    )

    with pytest.raises(ValueError, match="team_id"):
        MailStewardNativeAuth(state_dir, enabled=True)

    allow_peer = [False]

    def _verifier(_sock: Any) -> PeerVerificationResult:
        if allow_peer[0]:
            return PeerVerificationResult(True, "verified", pid=1234, euid=os.geteuid())
        return PeerVerificationResult(False, "peer code signature rejected", pid=1234, euid=os.geteuid())

    with tempfile.TemporaryDirectory(prefix="ms-addon-", dir="/tmp") as short_dir:
        sock_file = Path(short_dir) / "mail-steward-native.sock"
        rt1 = ModularGatewayRuntime(state_dir=state_dir, workspace=tmp_path)
        rt1.plugin_runtime.install("mail-manager")
        assert rt1.plugin_runtime.set_enabled("mail-manager", True)["loaded"]
        rt1.mail_steward_auth = MailStewardNativeAuth(
            state_dir,
            enabled=True,
            team_id="ABCD123456",
            service=rt1.mail_steward,
            socket_path=sock_file,
            peer_verifier=_verifier,
        )
        app1 = rt1.build_app(auth=prod_auth)
        try:
            assert not (state_dir / "run" / "mail-steward-native.secret").exists()
            async with TestClient(TestServer(app1)) as client:
                assert sock_file.exists()
                assert stat.S_ISSOCK(os.lstat(sock_file).st_mode)
                assert stat.S_IMODE(os.lstat(sock_file).st_mode) == 0o600

                # 1. Legacy TCP auth session endpoint is permanently gone (410)
                assert (await client.post("/v1/addons/mail-steward/auth/session")).status == 410
                assert (
                    await client.post(
                        "/v1/addons/mail-steward/auth/session",
                        headers={"Authorization": "Bearer guest-prod-token"},
                    )
                ).status == 410

                # 2. Unverified same-UID peer over AF_UNIX is rejected (403) with zero settings data
                st_denied, body_denied = await _unix_http_json(sock_file, "GET", "/v1/addons/mail-steward/status")
                assert st_denied == 403
                assert body_denied["ok"] is False
                assert "settings" not in body_denied

                # 3. Verified signed peer cannot access non-Mail-Steward routes or traversal paths (403)
                allow_peer[0] = True
                for bad_method, bad_path in (
                    ("GET", "/v1/sessions"),
                    ("POST", "/v1/addons/mail-steward/auth/session"),
                    ("GET", "/v1/addons/mail-steward/../sessions"),
                    ("GET", "/v1/addons/mail-steward/%2e%2e/sessions"),
                    ("DELETE", "/v1/addons/mail-steward/settings"),
                ):
                    st_bad, _ = await _unix_http_json(sock_file, bad_method, bad_path)
                    assert st_bad == 403, f"expected 403 for {bad_method} {bad_path}"

                # 4. Verified peer succeeds on status, save, ledger, and discovery (live gates stay default-off)
                st_ok, st_body = await _unix_http_json(sock_file, "GET", "/v1/addons/mail-steward/status")
                assert st_ok == 200
                assert st_body["settings"]["enabled"] is False
                assert st_body["settings"]["live_gates"]["live_filing_allowed"] is False

                st_save, save_body = await _unix_http_json(
                    sock_file,
                    "PUT",
                    "/v1/addons/mail-steward/settings",
                    _sample_settings_payload(cadence_seconds=420),
                )
                assert st_save == 200
                assert save_body["settings"]["cadence_seconds"] == 420

                st_led, led_body = await _unix_http_json(sock_file, "GET", "/v1/addons/mail-steward/ledger?limit=10")
                assert st_led == 200
                assert led_body["ok"] is True
        finally:
            rt1.close()

        # Closing runtime unlinks the AF_UNIX socket cleanly
        assert not sock_file.exists()

        # 5. Reload in a fresh runtime (zero JAEGER_GATEWAY_TOKEN configured):
        #    unauth HTTP loopback still fails closed (401), verified AF_UNIX peer reloads saved settings & disables.
        no_token_prod_auth = GatewayAuthPolicy(
            tokens={},
            allow_loopback_unauthenticated=True,
            allow_private_network_unauthenticated=True,
        )
        rt2 = ModularGatewayRuntime(state_dir=state_dir, workspace=tmp_path)
        rt2.mail_steward_auth = MailStewardNativeAuth(
            state_dir,
            enabled=True,
            team_id="ABCD123456",
            service=rt2.mail_steward,
            socket_path=sock_file,
            peer_verifier=_verifier,
        )
        app2 = rt2.build_app(auth=no_token_prod_auth)
        try:
            async with TestClient(TestServer(app2)) as client2:
                assert (await client2.get("/v1/addons/mail-steward/settings")).status == 401

                st_get2, get2_body = await _unix_http_json(sock_file, "GET", "/v1/addons/mail-steward/settings")
                assert st_get2 == 200
                reloaded_settings = get2_body["settings"]
                assert reloaded_settings["enabled"] is True
                assert reloaded_settings["cadence_seconds"] == 420
                assert reloaded_settings["live_gates"]["live_filing_allowed"] is False

                st_dis2, dis2_body = await _unix_http_json(sock_file, "POST", "/v1/addons/mail-steward/disable", {})
                assert st_dis2 == 200
                assert dis2_body["settings"]["enabled"] is False
        finally:
            rt2.close()
        assert not sock_file.exists()
        assert MailStewardAddonService(state_dir).get_settings()["enabled"] is False


def test_runtime_state_dir_aligns_with_resolve_effective_state_dir_for_portable_core(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Gateway runtime state_dir must match resolve_effective_state_dir in standard and portable_core modes."""
    from jaeger_gateway.runtime_modules.instance_lock import resolve_effective_state_dir

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.delenv("JAEGER_STATE_DIR", raising=False)

    assert resolve_effective_state_dir(None, portable_core=False) == (fake_home / ".jaeger").resolve()
    assert resolve_effective_state_dir(None, portable_core=True) == (fake_home / ".jaeger" / "core").resolve()

    rt_core = ModularGatewayRuntime(workspace=tmp_path, portable_core=True)
    try:
        assert rt_core.state_dir == (fake_home / ".jaeger" / "core").resolve()
    finally:
        rt_core.close()
