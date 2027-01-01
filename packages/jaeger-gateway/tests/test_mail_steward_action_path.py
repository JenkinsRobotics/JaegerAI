"""End-to-end synthetic tests for Mail Steward discovery, scanner, and opt-in write path.

Exercises the full Jaeger-owned pipeline through `MailStewardAddonService` and HTTP routes
using strictly fictional fixtures and a fake AppleScript subprocess runner (`FakeAppleMailRunner`):
- Account discovery (`discover_accounts`) + `all_connected` selection + exclusion, zero fabricated accounts
- Opt-in verified execute move (account-local filing AND recoverable Trash) with fresh recheck,
  post-sync barrier, and RFC Message-ID source absence + unique destination presence
- Protected holds: action-required, status/receipt, VIP sender (from 0600 VIPs.plist)
- Timeout -> UNKNOWN in durable ledger with zero blind retries across runs/restart
- Restart & disable semantics (preserves config, resets execute -> read_only, gates remain closed)
- Bad account (UID mismatch & unknown Mail.app account)
- Duplicate RFC Message-ID (aborted before move)
- Unsupported unsubscribe truthfully exposed & rejected on enable attempt

Zero live Mail.app, zero real osascript execution, zero installed Jaeger mutation.
"""

from __future__ import annotations

import hashlib
import json
import os
import plistlib
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway import GatewayAuthPolicy, ModularGatewayRuntime
from jaeger_gateway.mail_steward_service import MailStewardAddonService
from jaeger_macos.mail_steward import JsonlLedger, OutcomeStatus


def _sha256(val: str) -> str:
    return hashlib.sha256(val.encode("utf-8")).hexdigest()


def _write_vip_plist(path: Path, addresses: list[str]) -> Path:
    data = {
        f"vip-{idx}": {
            "Name": f"Fictional VIP {idx}",
            "EmailAddresses": [addr],
        }
        for idx, addr in enumerate(addresses, start=1)
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as fh:
        plistlib.dump(data, fh)
    os.chmod(path, 0o600)
    return path


@dataclass
class FakeMessage:
    local_id: int
    mid: str  # bare local@domain (Apple Mail format)
    sender: str
    subject: str
    raw_headers: str
    read: bool = False
    flagged: bool = False
    junk: bool = False


@dataclass
class FakeAccount:
    name: str
    uid: str
    enabled: bool = True
    mailboxes: dict[str, list[FakeMessage]] = field(default_factory=dict)


class FakeAppleMailRunner:
    """In-memory AppleScript JSON protocol simulator for `APPLE_MAIL_SCRIPT`."""

    def __init__(self, accounts: list[FakeAccount]) -> None:
        self.accounts: dict[str, FakeAccount] = {a.name: a for a in accounts}
        self.calls: list[tuple[str, str, str, str, str]] = []
        self.fail_discover_with: str | None = None
        self.timeout_on_ops: set[tuple[str, str]] = set()  # (op, bare_mid)

    def __call__(
        self,
        cmd: Any,
        *,
        input: str = "",
        capture_output: bool = True,
        text: bool = True,
        timeout: float | None = None,
    ) -> subprocess.CompletedProcess[str]:
        _ = (capture_output, text)
        payload = json.loads(input)
        op, ac_name, ac_uid, src_mb, dst_mb, key_val, _script_timeout = payload
        self.calls.append((op, ac_name, src_mb, dst_mb, key_val))

        if (op, key_val) in self.timeout_on_ops or (op, "*") in self.timeout_on_ops:
            raise subprocess.TimeoutExpired(cmd=cmd, timeout=timeout or 5.0)

        if op == "discover_accounts":
            if self.fail_discover_with is not None:
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr=self.fail_discover_with)
            out = [
                {
                    "name": ac.name,
                    "id": ac.uid,
                    "enabled": ac.enabled,
                    "mailboxes": list(ac.mailboxes.keys()),
                }
                for ac in self.accounts.values()
            ]
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({"ok": True, "accounts": out}), stderr="")

        ac = self.accounts.get(ac_name)
        if ac is None:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="execution error: account_scope")
        if not ac.enabled:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="execution error: wrong_account")
        if ac_uid:
            if ac.uid != ac_uid:
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="execution error: wrong_account")
        elif op != "list_mailbox_page":
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="execution error: wrong_account")

        if op == "sync_account":
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({"ok": True, "synced": True}), stderr="")

        if op == "verify_mailbox":
            cnt = 1 if src_mb in ac.mailboxes else 0
            return subprocess.CompletedProcess(
                cmd, 0, stdout=json.dumps({"ok": True, "count": cnt, "verified": cnt == 1}), stderr=""
            )

        if src_mb not in ac.mailboxes:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="execution error: mailbox_not_found")

        if op == "list_mailbox_page":
            offset = int(dst_mb)
            limit = int(key_val)
            msgs = ac.mailboxes[src_mb]
            sliced = msgs[offset : offset + limit]
            rows = [
                {
                    "id": m.local_id,
                    "mid": m.mid,
                    "sender": m.sender,
                    "subject": m.subject,
                    "read": m.read,
                    "flagged": m.flagged,
                    "junk": m.junk,
                    "raw_headers": m.raw_headers,
                }
                for m in sliced
            ]
            resp = {
                "ok": True,
                "total_count": len(msgs),
                "offset": offset,
                "limit": limit,
                "has_more": (offset + len(rows)) < len(msgs),
                "rows": rows,
            }
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(resp), stderr="")

        if op == "count_by_message_id":
            box_count = sum(1 for m in ac.mailboxes[src_mb] if m.mid.lower() == key_val.lower())
            other_count = sum(
                1
                for mb_name, msgs in ac.mailboxes.items()
                if mb_name != src_mb
                for m in msgs
                if m.mid.lower() == key_val.lower()
            )
            resp = {
                "ok": True,
                "count": box_count,
                "other_count": other_count,
                "account_count": box_count + other_count,
            }
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(resp), stderr="")

        if op == "fetch_by_message_id":
            hits = [m for m in ac.mailboxes[src_mb] if m.mid.lower() == key_val.lower()]
            other_count = sum(
                1
                for mb_name, msgs in ac.mailboxes.items()
                if mb_name != src_mb
                for m in msgs
                if m.mid.lower() == key_val.lower()
            )
            if not hits:
                resp = {"ok": True, "found": False, "count": 0, "duplicate": False}
                return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(resp), stderr="")
            if len(hits) > 1 or other_count > 0:
                resp = {
                    "ok": True,
                    "found": False,
                    "count": len(hits) + other_count,
                    "duplicate": True,
                    "duplicate_across_mailboxes": other_count > 0,
                }
                return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(resp), stderr="")
            m = hits[0]
            resp = {
                "ok": True,
                "found": True,
                "count": 1,
                "duplicate": False,
                "row": {
                    "id": m.local_id,
                    "mid": m.mid,
                    "sender": m.sender,
                    "subject": m.subject,
                    "read": m.read,
                    "flagged": m.flagged,
                    "junk": m.junk,
                    "raw_headers": m.raw_headers,
                },
            }
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(resp), stderr="")

        if op == "move_by_message_id":
            if dst_mb not in ac.mailboxes:
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="execution error: mailbox_not_found")
            hits = [m for m in ac.mailboxes[src_mb] if m.mid.lower() == key_val.lower()]
            to_hits = [m for m in ac.mailboxes[dst_mb] if m.mid.lower() == key_val.lower()]
            other_count = sum(
                1
                for mb_name, msgs in ac.mailboxes.items()
                if mb_name != src_mb
                for m in msgs
                if m.mid.lower() == key_val.lower()
            )
            if not hits:
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="execution error: message_not_found")
            if len(hits) > 1:
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="execution error: duplicate_message_id")
            if to_hits:
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="execution error: already_in_destination")
            if other_count > 0:
                return subprocess.CompletedProcess(
                    cmd, 1, stdout="", stderr="execution error: duplicate_message_id_across_mailboxes"
                )
            msg = hits[0]
            if msg.flagged:
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="execution error: message_flagged")
            ac.mailboxes[src_mb].remove(msg)
            ac.mailboxes[dst_mb].append(msg)
            resp = {
                "ok": True,
                "moved": True,
                "source_count_after": 0,
                "destination_count_after": 1,
            }
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(resp), stderr="")

        if op == "set_flag_by_message_id":
            want_flag = dst_mb == "1"
            hits = [m for m in ac.mailboxes[src_mb] if m.mid.lower() == key_val.lower()]
            other_count = sum(
                1
                for mb_name, msgs in ac.mailboxes.items()
                if mb_name != src_mb
                for m in msgs
                if m.mid.lower() == key_val.lower()
            )
            if not hits:
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="execution error: message_not_found")
            if len(hits) > 1 or other_count > 0:
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="execution error: duplicate_message_id")
            hits[0].flagged = want_flag
            resp = {"ok": True, "tagged": True, "flagged": want_flag}
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(resp), stderr="")

        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="execution error: unsupported_operation")


def _build_fictional_accounts() -> list[FakeAccount]:
    icloud_inbox = [
        FakeMessage(
            local_id=101,
            mid="news-101@fictional.example",
            sender="digest@fictional-news.example",
            subject="[Weekly] Systems Digest",
            raw_headers=(
                "From: Digest <digest@fictional-news.example>\r\n"
                "List-Id: <weekly.fictional-news.example>\r\n"
                "List-Unsubscribe: <https://fictional-news.example/unsub>\r\n"
            ),
        ),
        FakeMessage(
            local_id=102,
            mid="promo-102@fictional.example",
            sender="deals@fictional-promo.example",
            subject="Weekend Clearance Sale",
            raw_headers=(
                "From: Deals <deals@fictional-promo.example>\r\n"
                "List-Unsubscribe: <https://fictional-promo.example/unsub>\r\n"
                "Precedence: bulk\r\n"
            ),
        ),
        FakeMessage(
            local_id=103,
            mid="action-103@fictional.example",
            sender="digest@fictional-news.example",
            subject="Action Required: Verify your account",
            raw_headers="From: Digest <digest@fictional-news.example>\r\n",
        ),
        FakeMessage(
            local_id=104,
            mid="status-104@fictional.example",
            sender="digest@fictional-news.example",
            subject="Order confirmation #9912",
            raw_headers="From: Digest <digest@fictional-news.example>\r\n",
        ),
        FakeMessage(
            local_id=105,
            mid="vip-105@fictional.example",
            sender="boss@fictional-vip.example",
            subject="[Weekly] Quick Note",
            raw_headers="From: Boss <boss@fictional-vip.example>\r\n",
        ),
    ]
    return [
        FakeAccount(
            name="iCloud",
            uid="UID-ICLOUD-FICTIONAL-1",
            enabled=True,
            mailboxes={
                "INBOX": icloud_inbox,
                "Newsletters": [],
                "Deleted Messages": [],
            },
        ),
        FakeAccount(
            name="Google",
            uid="UID-GOOGLE-FICTIONAL-2",
            enabled=True,
            mailboxes={
                "INBOX": [],
                "[Gmail]/Trash": [],
            },
        ),
        FakeAccount(
            name="DormantMail",
            uid="UID-DORMANT-FICTIONAL-3",
            enabled=False,
            mailboxes={"INBOX": [], "Trash": []},
        ),
    ]


@pytest.mark.asyncio
async def test_account_discovery_all_connected_exclusion_and_no_fabricated_accounts(tmp_path: Path) -> None:
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    rt.plugin_runtime.install("mail-manager")
    assert rt.plugin_runtime.set_enabled("mail-manager", True)["loaded"]
    auth = GatewayAuthPolicy(
        tokens={"owner-token": "owner:local", "guest-token": "guest:viewer"},
        allow_loopback_unauthenticated=True,
    )
    app = rt.build_app(auth=auth)
    try:
        async with TestClient(TestServer(app)) as client:
            # 1. Auth gate on discover endpoint
            assert (await client.get("/v1/addons/mail-steward/accounts/discover")).status == 401
            assert (
                await client.get(
                    "/v1/addons/mail-steward/accounts/discover",
                    headers={"Authorization": "Bearer guest-token"},
                )
            ).status == 403

            owner_hdrs = {"Authorization": "Bearer owner-token"}

            # 2. Bounded probe when Mail.app is offline / TCC-denied: fail-closed, zero fabricated accounts
            offline_runner = FakeAppleMailRunner([])
            offline_runner.fail_discover_with = "execution error: mail_offline"
            rt.mail_steward.set_applescript_runner(offline_runner)
            r_closed = await client.get("/v1/addons/mail-steward/accounts/discover", headers=owner_hdrs)
            assert r_closed.status == 200
            closed_body = await r_closed.json()
            assert closed_body["available"] is False
            assert closed_body["accounts"] == []
            assert "mail_offline" in (closed_body["error"] or "")

            # 3. Attach fake AppleScript runner -> discovers real accounts with exact UID & sha256 identity
            runner = FakeAppleMailRunner(_build_fictional_accounts())
            rt.mail_steward.set_applescript_runner(runner)

            # Exclude Google via settings
            r_set = await client.put(
                "/v1/addons/mail-steward/settings",
                headers=owner_hdrs,
                json={"account_selection_mode": "all_connected", "excluded_accounts": ["Google"]},
            )
            assert r_set.status == 200

            r_disc = await client.get("/v1/addons/mail-steward/accounts/discover", headers=owner_hdrs)
            assert r_disc.status == 200
            disc_body = await r_disc.json()
            assert disc_body["ok"] is True
            assert disc_body["available"] is True
            by_id = {a["account_id"]: a for a in disc_body["accounts"]}
            assert set(by_id.keys()) == {"iCloud", "Google", "DormantMail"}
            assert by_id["iCloud"]["account_uid"] == "UID-ICLOUD-FICTIONAL-1"
            assert by_id["iCloud"]["account_identity"] == _sha256("UID-ICLOUD-FICTIONAL-1")
            assert by_id["iCloud"]["detected_source_mailboxes"] == ["INBOX"]
            assert by_id["iCloud"]["detected_trash_mailbox"] == "Deleted Messages"
            assert by_id["iCloud"]["excluded"] is False
            assert by_id["Google"]["detected_trash_mailbox"] == "[Gmail]/Trash"
            assert by_id["Google"]["excluded"] is True
            assert by_id["DormantMail"]["enabled"] is False

            # 4. Discovery failure (TCC denied) -> zero fabricated accounts
            runner.fail_discover_with = "execution error: Not authorized to send Apple events to Mail (-1743)"
            r_err = await client.get("/v1/addons/mail-steward/accounts/discover", headers=owner_hdrs)
            assert r_err.status == 200
            err_body = await r_err.json()
            assert err_body["available"] is False
            assert err_body["accounts"] == []
            assert "TCCPermissionError" in err_body["error"]
    finally:
        rt.close()


def _setup_execute_service(tmp_path: Path):
    state_dir = tmp_path / "state"
    vip_path = _write_vip_plist(tmp_path / "VIPs.plist", ["boss@fictional-vip.example"])
    runner = FakeAppleMailRunner(_build_fictional_accounts())

    svc = MailStewardAddonService(state_dir, applescript_runner=runner)

    # Server-side live gates unlock execute mode ONLY in isolated test (never via PUT /settings)
    svc.set_live_gates(live_tcc_verified=True, live_mail_verified=True, pilot_approved=True)
    svc.update_settings(
        {
            "enabled": True,
            "execution_mode": "execute",
            "cadence_seconds": 300,
            "max_messages_per_run": 25,
            "max_actions_per_run": 2,
            "filing_opt_in": True,
            "marketing_trash_opt_in": True,
            "vip_plist_path": str(vip_path),
            "account_selection_mode": "all_connected",
            "excluded_accounts": ["Google"],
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
                    "rule_id": "rule-file-news",
                    "account_id": "iCloud",
                    "category": "newsletter",
                    "action": "file",
                    "destination_mailbox": "Newsletters",
                    "enabled": True,
                    "allowed_source_mailboxes": ["INBOX"],
                    "sender_domains": ["fictional-news.example"],
                },
                {
                    "rule_id": "rule-trash-promo",
                    "account_id": "iCloud",
                    "category": "marketing",
                    "action": "trash_marketing",
                    "destination_mailbox": None,
                    "enabled": True,
                    "allowed_source_mailboxes": ["INBOX"],
                    "sender_domains": ["fictional-promo.example"],
                },
            ],
        }
    )
    return state_dir, vip_path, runner, svc


def test_disable_during_scan_stops_moves_and_preserves_disabled_status(tmp_path: Path) -> None:
    _, _, runner, svc = _setup_execute_service(tmp_path)
    disabled = False

    def wrapped_runner(*args, **kwargs):
        nonlocal disabled
        result = runner(*args, **kwargs)
        if not disabled:
            disabled = True
            svc.disable()
        return result

    svc._applescript_runner = wrapped_runner
    res = svc.run_once(now_monotonic=1000.0)
    assert res["ok"] is True
    assert disabled and not any(call[0] == "move_by_message_id" for call in runner.calls)
    assert svc._settings["enabled"] is False
    assert svc._settings["execution_mode"] == "read_only"
    assert svc._state["last_run_status"] == "disabled"
    skipped = svc.run_once(now_monotonic=1001.0)
    assert skipped["ok"] is True
    assert skipped["skipped"] is True
    assert skipped["reason"] == "disabled"
    assert skipped["backend"] == "none"
    assert skipped["live_operation"] is False


def test_end_to_end_verified_moves_protected_holds_restart_and_disable(tmp_path: Path) -> None:
    state_dir, vip_path, runner, svc = _setup_execute_service(tmp_path)

    # Unsubscribe is truthfully exposed as unsupported and rejected if enabled
    caps = svc.snapshot()["capabilities"]
    assert caps["unsubscribe_supported"] is False
    assert caps["unsubscribe_policy"] == "disabled"
    with pytest.raises(ValueError, match="unsubscribe"):
        svc.update_settings({"unsubscribe_policy": "one_click"})

    res = svc.run_once(now_monotonic=1000.0)
    assert res["ok"] is True
    assert res["mode"] == "execute"
    assert res["status"] == "completed"
    assert res["accounts_scanned"] == 1  # iCloud only (Google excluded, DormantMail disabled)
    assert res["summary"]["evaluated"] == 5
    assert res["summary"]["verified_moved"] == 2
    assert res["summary"]["held"] == 3
    assert res["summary"]["unknown"] == 0

    # Verify actual mailbox state in FakeAppleMailRunner:
    # - Newsletter filed to account-local Newsletters
    # - Confirmed marketing moved to account-local recoverable Trash ("Deleted Messages")
    # - Action, status, and VIP messages all held in INBOX
    icloud = runner.accounts["iCloud"]
    assert [m.mid for m in icloud.mailboxes["Newsletters"]] == ["news-101@fictional.example"]
    assert [m.mid for m in icloud.mailboxes["Deleted Messages"]] == ["promo-102@fictional.example"]
    assert [m.mid for m in icloud.mailboxes["INBOX"]] == [
        "action-103@fictional.example",
        "status-104@fictional.example",
        "vip-105@fictional.example",
    ]

    # Verify full safety pipeline ran: discover -> verify -> scan -> fresh recheck -> move -> sync -> count
    ops_seen = {c[0] for c in runner.calls}
    assert {
        "discover_accounts",
        "verify_mailbox",
        "list_mailbox_page",
        "fetch_by_message_id",
        "move_by_message_id",
        "sync_account",
        "count_by_message_id",
    }.issubset(ops_seen)

    # Privacy check: snapshot and HTTP ledger never leak raw MIDs or mailbox names
    snap_text = json.dumps(svc.snapshot())
    ledger_text = json.dumps(svc.list_ledger_records())
    for forbidden in ("news-101@fictional.example", "promo-102@fictional.example", "Newsletters", "Deleted Messages"):
        assert forbidden not in snap_text
        assert forbidden not in ledger_text

    # Restart preserves the owner-selected mode; live gates are still separately closed.
    svc_restarted = MailStewardAddonService(state_dir, applescript_runner=runner)
    reloaded = svc_restarted.get_settings()
    assert reloaded["enabled"] is True
    assert reloaded["execution_mode"] == "execute"
    assert reloaded["live_gates"]["live_filing_allowed"] is False
    assert "iCloud" in reloaded["accounts"]
    assert len(reloaded["rules"]) == 2

    # Disable stops future runs and preserves saved configuration across another restart
    disabled = svc_restarted.disable()
    assert disabled["enabled"] is False
    assert disabled["execution_mode"] == "read_only"
    skipped = svc_restarted.run_once(force=True)
    assert skipped["ok"] is True and skipped["skipped"] is True
    assert skipped["reason"] == "disabled"
    assert skipped["backend"] == "none" and skipped["live_operation"] is False

    svc_after_disable = MailStewardAddonService(state_dir)
    assert svc_after_disable.get_settings()["enabled"] is False
    assert "iCloud" in svc_after_disable.get_settings()["accounts"]
    assert len(svc_after_disable.get_settings()["rules"]) == 2


def test_timeout_unknown_no_blind_retries_across_restart(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    vip_path = _write_vip_plist(tmp_path / "VIPs.plist", ["boss@fictional-vip.example"])
    accounts = [
        FakeAccount(
            name="iCloud",
            uid="UID-ICLOUD-TIMEOUT",
            enabled=True,
            mailboxes={
                "INBOX": [
                    FakeMessage(
                        local_id=201,
                        mid="timeout-201@fictional.example",
                        sender="digest@fictional-news.example",
                        subject="[Weekly] Timeout Case",
                        raw_headers="From: Digest <digest@fictional-news.example>\r\n",
                    )
                ],
                "Newsletters": [],
                "Deleted Messages": [],
            },
        )
    ]
    runner = FakeAppleMailRunner(accounts)
    runner.timeout_on_ops.add(("move_by_message_id", "timeout-201@fictional.example"))

    svc1 = MailStewardAddonService(state_dir, applescript_runner=runner)
    svc1.set_live_gates(live_tcc_verified=True, live_mail_verified=True, pilot_approved=True)
    svc1.update_settings(
        {
            "enabled": True,
            "execution_mode": "execute",
            "max_actions_per_run": 1,
            "filing_opt_in": True,
            "vip_plist_path": str(vip_path),
            "account_selection_mode": "all_connected",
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
                    "rule_id": "rule-timeout",
                    "account_id": "iCloud",
                    "action": "file",
                    "destination_mailbox": "Newsletters",
                    "enabled": True,
                    "sender_domains": ["fictional-news.example"],
                }
            ],
        }
    )

    r1 = svc1.run_once(now_monotonic=100.0)
    assert r1["summary"]["unknown"] == 1
    assert svc1.get_state()["unresolved_unknown_count"] == 1
    move_calls_after_r1 = [c for c in runner.calls if c[0] == "move_by_message_id"]
    assert len(move_calls_after_r1) == 1

    # Clear timeout and restart service: second run MUST hold as HELD_PRIOR_UNKNOWN with ZERO blind retry
    runner.timeout_on_ops.clear()
    svc2 = MailStewardAddonService(state_dir, applescript_runner=runner)
    svc2.set_live_gates(live_tcc_verified=True, live_mail_verified=True, pilot_approved=True)
    svc2.update_settings({"execution_mode": "execute"})

    r2 = svc2.run_once(now_monotonic=500.0)
    assert r2["summary"]["held_prior_unknown"] == 1
    assert r2["summary"]["verified_moved"] == 0
    move_calls_after_r2 = [c for c in runner.calls if c[0] == "move_by_message_id"]
    assert len(move_calls_after_r2) == 1  # Strictly zero blind retry!

    # Disk ledger preserves raw MID for read-only reconciliation
    disk_ledger = JsonlLedger(state_dir / "mail_steward" / "ledger.jsonl")
    assert disk_ledger.unresolved_unknown_ids() == ["<timeout-201@fictional.example>"]


def test_bad_account_and_duplicate_mid_fail_closed_with_zero_moves(tmp_path: Path) -> None:
    vip_path = _write_vip_plist(tmp_path / "VIPs.plist", ["boss@fictional-vip.example"])

    # Case A: Saved account_uid mismatch against discovered account -> held, zero moves
    runner_bad_uid = FakeAppleMailRunner(_build_fictional_accounts())
    svc_bad_uid = MailStewardAddonService(tmp_path / "state-bad-uid", applescript_runner=runner_bad_uid)
    svc_bad_uid.set_live_gates(live_tcc_verified=True, live_mail_verified=True, pilot_approved=True)
    svc_bad_uid.update_settings(
        {
            "enabled": True,
            "execution_mode": "execute",
            "max_actions_per_run": 1,
            "filing_opt_in": True,
            "vip_plist_path": str(vip_path),
            "account_selection_mode": "all_connected",
            "accounts": {
                "iCloud": {
                    "enabled": True,
                    "account_uid": "WRONG-UID-999",
                    "allowed_source_mailboxes": ["INBOX"],
                    "allowed_filing_destinations": ["Newsletters"],
                    "normal_trash_mailbox": "Deleted Messages",
                }
            },
            "rules": [
                {
                    "rule_id": "rule-bad-uid",
                    "account_id": "iCloud",
                    "action": "file",
                    "destination_mailbox": "Newsletters",
                    "enabled": True,
                    "sender_domains": ["fictional-news.example"],
                }
            ],
        }
    )
    res_bad_uid = svc_bad_uid.run_once(now_monotonic=100.0)
    assert res_bad_uid["status"] == "held"
    assert res_bad_uid["reason"] == "account_identity_mismatch"
    assert [c for c in runner_bad_uid.calls if c[0] == "move_by_message_id"] == []

    # Case B: Explicit non-existent account in Apple Mail -> verify_execute_readiness holds, zero moves
    runner_missing_acc = FakeAppleMailRunner(_build_fictional_accounts())
    svc_missing = MailStewardAddonService(tmp_path / "state-missing-acc", applescript_runner=runner_missing_acc)
    svc_missing.set_live_gates(live_tcc_verified=True, live_mail_verified=True, pilot_approved=True)
    svc_missing.update_settings(
        {
            "enabled": True,
            "execution_mode": "execute",
            "max_actions_per_run": 1,
            "filing_opt_in": True,
            "vip_plist_path": str(vip_path),
            "account_selection_mode": "explicit",
            "accounts": {
                "GhostAccount": {
                    "enabled": True,
                    "account_uid": "UID-GHOST-1",
                    "allowed_source_mailboxes": ["INBOX"],
                    "allowed_filing_destinations": ["Newsletters"],
                    "normal_trash_mailbox": "Trash",
                }
            },
            "rules": [
                {
                    "rule_id": "rule-ghost",
                    "account_id": "GhostAccount",
                    "action": "file",
                    "destination_mailbox": "Newsletters",
                    "enabled": True,
                    "sender_domains": ["fictional-news.example"],
                }
            ],
        }
    )
    res_missing = svc_missing.run_once(now_monotonic=100.0)
    assert res_missing["status"] == "held"
    assert any("account_scope" in reason for reason in res_missing["blocking_reasons"])
    assert [c for c in runner_missing_acc.calls if c[0] == "move_by_message_id"] == []

    # Case C: Duplicate RFC Message-ID across mailboxes -> aborted at fresh recheck, zero moves
    dup_accounts = [
        FakeAccount(
            name="iCloud",
            uid="UID-ICLOUD-DUP",
            enabled=True,
            mailboxes={
                "INBOX": [
                    FakeMessage(
                        local_id=301,
                        mid="dup-301@fictional.example",
                        sender="digest@fictional-news.example",
                        subject="[Weekly] Duplicate Copy",
                        raw_headers="From: Digest <digest@fictional-news.example>\r\n",
                    )
                ],
                "Newsletters": [
                    FakeMessage(
                        local_id=302,
                        mid="dup-301@fictional.example",
                        sender="digest@fictional-news.example",
                        subject="[Weekly] Duplicate Copy",
                        raw_headers="From: Digest <digest@fictional-news.example>\r\n",
                    )
                ],
                "Deleted Messages": [],
            },
        )
    ]
    runner_dup = FakeAppleMailRunner(dup_accounts)
    svc_dup = MailStewardAddonService(tmp_path / "state-dup", applescript_runner=runner_dup)
    svc_dup.set_live_gates(live_tcc_verified=True, live_mail_verified=True, pilot_approved=True)
    svc_dup.update_settings(
        {
            "enabled": True,
            "execution_mode": "execute",
            "max_actions_per_run": 1,
            "filing_opt_in": True,
            "vip_plist_path": str(vip_path),
            "account_selection_mode": "all_connected",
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
                    "rule_id": "rule-dup",
                    "account_id": "iCloud",
                    "action": "file",
                    "destination_mailbox": "Newsletters",
                    "enabled": True,
                    "sender_domains": ["fictional-news.example"],
                }
            ],
        }
    )
    res_dup = svc_dup.run_once(now_monotonic=100.0)
    assert res_dup["status"] == "completed"
    assert res_dup["summary"]["aborted"] == 1
    assert res_dup["summary"]["verified_moved"] == 0
    assert [c for c in runner_dup.calls if c[0] == "move_by_message_id"] == []

    disk_ledger = JsonlLedger(tmp_path / "state-dup" / "mail_steward" / "ledger.jsonl")
    recs = disk_ledger.records()
    assert len(recs) == 1
    assert recs[0].status == OutcomeStatus.ABORTED_DRIFT
    assert recs[0].reason == "duplicate_message_id"


@pytest.mark.asyncio
async def test_shared_clip_commands_over_transport_and_http(tmp_path: Path) -> None:
    vip_path = _write_vip_plist(tmp_path / "VIPs.plist", ["vip@fictional.example"])
    inbox_msgs = [
        FakeMessage(
            local_id=501,
            mid="cmd-arch@fictional.example",
            sender="digest@fictional-news.example",
            subject="[Weekly] Digest",
            raw_headers=(
                "From: digest@fictional-news.example\r\n"
                "List-Id: <weekly.fictional-news.example>\r\n"
                "List-Unsubscribe: <https://fictional-news.example/unsub>\r\n"
            ),
        ),
        FakeMessage(
            local_id=502,
            mid="cmd-tag@fictional.example",
            sender="digest@fictional-news.example",
            subject="[Weekly] Tag Target",
            raw_headers=(
                "From: digest@fictional-news.example\r\n"
                "List-Id: <weekly.fictional-news.example>\r\n"
            ),
        ),
        FakeMessage(
            local_id=503,
            mid="cmd-del@fictional.example",
            sender="promo@fictional-shop.example",
            subject="Flash Sale",
            raw_headers=(
                "From: promo@fictional-shop.example\r\n"
                "List-Unsubscribe: <https://fictional-shop.example/unsub>\r\n"
                "Precedence: bulk\r\n"
            ),
        ),
    ]
    icloud = FakeAccount(
        name="iCloud",
        uid="uid-icloud-cmd",
        mailboxes={
            "INBOX": list(inbox_msgs),
            "Archive": [],
            "Deleted Messages": [],
        },
    )
    runner = FakeAppleMailRunner([icloud])
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state-cmd", workspace=tmp_path)
    rt.plugin_runtime.install("mail-manager")
    assert rt.plugin_runtime.set_enabled("mail-manager", True)["loaded"]
    try:
        svc = rt.mail_steward
        svc.set_applescript_runner(runner)
        svc.set_live_gates(live_tcc_verified=True, live_mail_verified=True, pilot_approved=True)
        svc.update_settings(
            {
                "enabled": True,
                "execution_mode": "execute",
                "max_actions_per_run": 5,
                "filing_opt_in": True,
                "marketing_trash_opt_in": True,
                "vip_plist_path": str(vip_path),
                "account_selection_mode": "all_connected",
                "accounts": {
                    "iCloud": {
                        "enabled": True,
                        "allowed_source_mailboxes": ["INBOX"],
                        "allowed_filing_destinations": ["Archive"],
                        "normal_trash_mailbox": "Deleted Messages",
                    }
                },
            }
        )

        auth_policy = GatewayAuthPolicy(tokens={"owner-secret": "owner:local"}, allow_loopback_unauthenticated=True)
        app = rt.build_app(auth=auth_policy)
        headers = {"Authorization": "Bearer owner-secret"}
        async with TestClient(TestServer(app)) as client:
            r_arch = await client.post(
                "/v1/addons/mail-steward/command",
                headers=headers,
                json={"command": "archive", "provider": "icloud", "rfc_message_id": "<cmd-arch@fictional.example>"},
            )
            assert r_arch.status == 200
            arch_data = await r_arch.json()
            assert arch_data["ok"] is True
            assert arch_data["status"] == "verified_moved"

            r_tag = await client.post(
                "/v1/addons/mail-steward/command",
                headers=headers,
                json={"command": "tag", "provider": "icloud", "rfc_message_id": "<cmd-tag@fictional.example>", "tag": "flagged"},
            )
            assert r_tag.status == 200
            tag_data = await r_tag.json()
            assert tag_data["ok"] is True
            assert tag_data["tag"] == "flagged"

            r_del = await client.post(
                "/v1/addons/mail-steward/command",
                headers=headers,
                json={"command": "delete", "provider": "icloud", "rfc_message_id": "<cmd-del@fictional.example>"},
            )
            assert r_del.status == 200
            del_data = await r_del.json()
            assert del_data["ok"] is True
            assert del_data["permanent"] is False

            r_unsub = await client.post(
                "/v1/addons/mail-steward/command",
                headers=headers,
                json={"command": "unsubscribe", "provider": "icloud", "rfc_message_id": "<cmd-tag@fictional.example>"},
            )
            assert r_unsub.status == 200
            unsub_data = await r_unsub.json()
            assert unsub_data["ok"] is False
            assert unsub_data["supported"] is False

        assert [m.mid for m in icloud.mailboxes["Archive"]] == ["cmd-arch@fictional.example"]
        assert [m.mid for m in icloud.mailboxes["Deleted Messages"]] == ["cmd-del@fictional.example"]
        assert icloud.mailboxes["INBOX"][0].flagged is True
    finally:
        rt.close()
