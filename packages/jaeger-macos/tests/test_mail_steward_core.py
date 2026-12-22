"""Synthetic unit and negative tests for jaeger_macos.mail_steward core modules.

All fixtures are strictly fictional. Zero Mail.app, network, or real user data access.
"""

from __future__ import annotations

import hashlib
import json
import os
import plistlib
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from jaeger_macos.mail_steward import (
    APPLE_MAIL_SCRIPT,
    AccountConfig,
    AppleMailTransport,
    ClassifierHint,
    DecisionAction,
    DecisionReason,
    DuplicateMessageIdError,
    ExecutionMode,
    FilingRule,
    InMemoryMailStore,
    JsonlLedger,
    LocalVIPSource,
    MailActionType,
    MailBackendTimeoutError,
    MailSteward,
    MessageSnapshot,
    MoveTimeoutError,
    OptInPolicy,
    OutcomeStatus,
    SourceMailStoreAdapter,
    TCCPermissionError,
    VIPSourceError,
    evaluate_message_eligibility,
    row_to_message_snapshot,
    verify_account_trash_name,
)


def _sha256(val: str) -> str:
    return hashlib.sha256(val.encode("utf-8")).hexdigest()


def _fictional_message(**overrides: Any) -> MessageSnapshot:
    base = MessageSnapshot(
        rfc_message_id="<msg-1001@fictional.example>",
        account_id="iCloud",
        mailbox="INBOX",
        sender="Digest Bot <digest@fictional-news.example>",
        subject="Weekly Engineering Roundup",
        headers={
            "From": "Digest Bot <digest@fictional-news.example>",
            "List-Id": "<weekly.fictional-news.example>",
            "List-Unsubscribe": "<https://fictional-news.example/unsub>",
            "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
        },
        body_preview="",
        is_flagged=False,
        is_unread=True,
        is_vip=False,
    )
    return replace(base, **overrides)


def _fictional_policy(
    *,
    mode: ExecutionMode = ExecutionMode.READ_ONLY,
    filing_opt_in: bool = True,
    marketing_trash_opt_in: bool = False,
    trash_mailbox: str | None = "Deleted Messages",
    rules: tuple[FilingRule, ...] | None = None,
) -> OptInPolicy:
    default_rules = (
        FilingRule(
            rule_id="rule-weekly-file",
            account_id="iCloud",
            action=MailActionType.FILE,
            destination_mailbox="Newsletters",
            enabled=True,
            sender_domains=frozenset({"fictional-news.example"}),
        ),
    )
    return OptInPolicy(
        execution_mode=mode,
        filing_opt_in=filing_opt_in,
        marketing_trash_opt_in=marketing_trash_opt_in,
        accounts={
            "iCloud": AccountConfig(
                account_id="iCloud",
                enabled=True,
                normal_trash_mailbox=trash_mailbox,
                allowed_source_mailboxes=frozenset({"INBOX"}),
                allowed_filing_destinations=frozenset({"Newsletters", "Archive"}),
            )
        },
        rules=default_rules if rules is None else rules,
    )


def test_missing_or_unverified_vip_never_infers_false() -> None:
    msg = _fictional_message(is_vip=None)
    decision = evaluate_message_eligibility(msg, _fictional_policy(mode=ExecutionMode.EXECUTE))
    assert decision.action == DecisionAction.HOLD
    assert decision.reason == DecisionReason.PROTECTED_AMBIGUOUS

    row = {
        "mid": "msg-2002@fictional.example",
        "sender": "digest@fictional-news.example",
        "subject": "Weekly Digest",
        "read": False,
        "flagged": False,
        "headers": {"From": "digest@fictional-news.example"},
        # is_vip omitted intentionally
    }
    conv = row_to_message_snapshot("iCloud", "INBOX", row, allow_incomplete_for_review=True, vip_verified=False)
    assert conv.action_safe is False
    assert conv.snapshot is not None
    assert conv.snapshot.is_vip is None
    assert conv.snapshot.classifier_hint is not None
    assert conv.snapshot.classifier_hint.is_ambiguous is True


def test_protected_mail_and_asymmetric_classifier_veto_always_hold() -> None:
    policy = _fictional_policy(mode=ExecutionMode.EXECUTE)

    # VIP sender held
    d_vip = evaluate_message_eligibility(_fictional_message(is_vip=True), policy)
    assert d_vip.action == DecisionAction.HOLD
    assert d_vip.reason == DecisionReason.PROTECTED_FLAGGED

    # Flagged held
    d_flag = evaluate_message_eligibility(_fictional_message(is_flagged=True), policy)
    assert d_flag.action == DecisionAction.HOLD
    assert d_flag.reason == DecisionReason.PROTECTED_FLAGGED

    # Missing/invalid RFC Message-ID held
    d_mid = evaluate_message_eligibility(_fictional_message(rfc_message_id="not-valid"), policy)
    assert d_mid.action == DecisionAction.HOLD
    assert d_mid.reason == DecisionReason.MISSING_OR_INVALID_MESSAGE_ID

    # Asymmetric classifier veto holds an otherwise eligible message
    d_veto = evaluate_message_eligibility(
        _fictional_message(classifier_hint=ClassifierHint(label="action_required", suggests_action=True)),
        policy,
    )
    assert d_veto.action == DecisionAction.HOLD
    assert d_veto.reason == DecisionReason.CLASSIFIER_PROTECTIVE_VETO


def test_wrong_account_trash_and_permanent_delete_rejected() -> None:
    class FakeVerifyTransport:
        def capabilities(self):
            from jaeger_macos.mail_steward import BackendCapabilities
            return BackendCapabilities(supports_mailbox_verify=True)

        def verify_mailbox(self, account_id: str, mailbox: str) -> bool:
            return True

    # Exchange normal trash is "Deleted Items", NOT "Trash"
    res = verify_account_trash_name(
        "Exchange",
        {"source": "Inbox", "targets": {"trash": "Trash"}},
        "Trash",
        FakeVerifyTransport(),  # type: ignore[arg-type]
    )
    assert res.verified is False
    assert "expected account Trash" in res.reason

    # Permanent delete destination is always rejected in policy
    bad_rule = FilingRule(
        rule_id="rule-bad-del",
        account_id="iCloud",
        action=MailActionType.FILE,
        destination_mailbox="permanent_delete",
        enabled=True,
        sender_domains=frozenset({"fictional-news.example"}),
    )
    policy = _fictional_policy(mode=ExecutionMode.EXECUTE, rules=(bad_rule,))
    decision = evaluate_message_eligibility(_fictional_message(), policy)
    assert decision.action == DecisionAction.HOLD
    assert decision.reason == DecisionReason.PERMANENT_DELETE_FORBIDDEN


def test_duplicate_message_id_aborted_and_never_moved() -> None:
    store = InMemoryMailStore()
    msg1 = _fictional_message(rfc_message_id="<dup-1@fictional.example>")
    msg2 = _fictional_message(rfc_message_id="<dup-1@fictional.example>", mailbox="Archive")
    store.add_message(msg1)
    store.add_message(msg2)

    steward = MailSteward(_fictional_policy(mode=ExecutionMode.EXECUTE), store)
    rec = steward.process_message(msg1)
    assert rec.status == OutcomeStatus.ABORTED_DRIFT
    assert rec.reason == "duplicate_message_id"
    assert store.move_calls == []


def test_unknown_timeout_persists_across_restart_and_blocks_blind_retry(tmp_path: Path) -> None:
    ledger_path = tmp_path / "steward.jsonl"
    store = InMemoryMailStore()
    msg = _fictional_message(rfc_message_id="<timeout-1@fictional.example>")
    store.add_message(msg)

    def raise_timeout(*_args: Any) -> None:
        raise MoveTimeoutError("simulated move timeout")

    store.on_before_move = raise_timeout
    steward1 = MailSteward(_fictional_policy(mode=ExecutionMode.EXECUTE), store, ledger=JsonlLedger(ledger_path))
    rec1 = steward1.process_message(msg)
    assert rec1.status == OutcomeStatus.UNKNOWN
    assert rec1.reason == "move_timeout"
    assert len(store.move_calls) == 1

    # Simulate process restart with reloaded JsonlLedger: must NOT blind-retry!
    store.on_before_move = None
    steward2 = MailSteward(_fictional_policy(mode=ExecutionMode.EXECUTE), store, ledger=JsonlLedger(ledger_path))
    rec2 = steward2.process_message(msg)
    assert rec2.status == OutcomeStatus.HELD_PRIOR_UNKNOWN
    assert rec2.reason == DecisionReason.PRIOR_UNKNOWN_TIMEOUT.value
    assert len(store.move_calls) == 1  # No second move attempt!

    # Explicit read-only reconciliation clears UNKNOWN without moving
    recon = steward2.reconcile_unknown(msg.rfc_message_id)
    assert recon.status == OutcomeStatus.RECONCILED_STILL_AT_SOURCE
    assert len(store.move_calls) == 1


def test_vip_source_strict_permissions_and_privacy(tmp_path: Path) -> None:
    vip_file = tmp_path / "VIPs.plist"
    vip_payload = {
        "UUID-FICTIONAL-1": {
            "Name": "Fictional VIP Contact",
            "EmailAddresses": ["VIP.Person@Fictional.Example"],
        }
    }
    vip_file.write_bytes(plistlib.dumps(vip_payload))
    os.chmod(vip_file, 0o600)

    src = LocalVIPSource(vip_file)
    snap = src.load_fresh()
    assert snap.entry_count == 1
    assert snap.address_count == 1
    assert "vip.person" not in repr(snap).lower()
    assert "fictional vip" not in repr(snap).lower()
    assert src.is_vip_sender("Fictional VIP Contact <vip.person@fictional.example>", snapshot=snap) is True
    # Display-name spoofing never matches
    assert src.is_vip_sender("Fictional VIP Contact <other@fictional.example>", snapshot=snap) is False

    # World-readable outside 0700 ~/Library/Mail must fail closed
    os.chmod(vip_file, 0o644)
    with pytest.raises(VIPSourceError):
        src.load_fresh()

    # Symlink must fail closed
    os.chmod(vip_file, 0o600)
    link_path = tmp_path / "VIPs_link.plist"
    link_path.symlink_to(vip_file)
    with pytest.raises(VIPSourceError):
        LocalVIPSource(link_path).load_fresh()


def test_apple_mail_transport_data_passed_and_fail_closed_vip_and_tcc(tmp_path: Path) -> None:
    uid = "fictional-account-uid-001"
    routes = {"iCloud": {"uid": uid, "identity": _sha256(uid)}}
    seen_stdin: list[str] = []

    def fake_runner(cmd: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen_stdin.append(str(kwargs.get("input") or ""))
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="execution error: Not authorized to send Apple events to Mail. (-1743)")

    # Without VIP source, supports_vip_status is strictly False
    transport = AppleMailTransport(routes, runner=fake_runner, vip_source=None)
    assert transport.capabilities().supports_vip_status is False

    # TCC -1743 maps cleanly to TCCPermissionError with single attempt (zero retries)
    with pytest.raises(TCCPermissionError):
        transport.verify_mailbox("iCloud", "INBOX")
    assert len(seen_stdin) == 1
    parsed_args = json.loads(seen_stdin[0])
    assert parsed_args[0] == "verify_mailbox"
    assert parsed_args[1] == "iCloud"
    assert parsed_args[2] == uid

    # Timeout raises MailBackendTimeoutError with single attempt (zero retries)
    calls = 0

    def timeout_runner(cmd: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        nonlocal calls
        calls += 1
        raise subprocess.TimeoutExpired(cmd, timeout=5.0)

    t2 = AppleMailTransport(routes, timeout_seconds=5.0, runner=timeout_runner)
    with pytest.raises(MailBackendTimeoutError):
        t2.sync_account("iCloud")
    assert calls == 1

    # SourceMailStoreAdapter maps duplicate count cleanly
    def dup_runner(cmd: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        payload = json.dumps({"ok": True, "found": False, "count": 2, "duplicate": True, "duplicate_across_mailboxes": True})
        return subprocess.CompletedProcess(cmd, 0, stdout=payload, stderr="")

    t3 = AppleMailTransport(routes, runner=dup_runner)
    adapter = SourceMailStoreAdapter(t3)
    with pytest.raises(DuplicateMessageIdError):
        adapter.fetch_message_fresh("iCloud", "INBOX", "<dup-2@fictional.example>")


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS osacompile / Mail.sdef static check")
def test_apple_mail_script_static_compile_and_sdef_synchronize(tmp_path: Path) -> None:
    """Static-compile APPLE_MAIL_SCRIPT with osacompile (no live Mail) and verify Mail.sdef synchronize."""
    out_scpt = tmp_path / "mail_steward.scpt"
    proc = subprocess.run(
        ["/usr/bin/osacompile", "-o", str(out_scpt)],
        input=APPLE_MAIL_SCRIPT,
        text=True,
        capture_output=True,
        timeout=20,
    )
    assert proc.returncode == 0, f"osacompile failed: {proc.stderr}"
    assert out_scpt.is_file()
    assert out_scpt.stat().st_size > 0
    assert "synchronize with ac" in APPLE_MAIL_SCRIPT

    sdef_path = Path("/System/Applications/Mail.app/Contents/Resources/Mail.sdef")
    if sdef_path.is_file():
        sdef_text = sdef_path.read_text(encoding="utf-8", errors="replace")
        assert '<command name="synchronize"' in sdef_text
        assert '<parameter name="with" code="acna" type="account"' in sdef_text
