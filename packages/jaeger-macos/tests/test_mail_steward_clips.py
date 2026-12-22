"""Fictional tests for Jaeger-owned provider clips and shared Mail Steward commands.

Covers:
- Provider clip mapping (iCloud, Yahoo!, Google/Gmail, Exchange) without Hermes imports
- Shared commands: move, archive, delete (recoverable Trash only), tag (flagged/unflagged only), unsubscribe (unsupported)
- Gmail INBOX-label persistence holds move/archive from INBOX
- Exchange category folders reject moves and hold
- Yahoo! marked unverified live in clip capabilities
- Missing VIP (is_vip=None) and ambiguous classifier label always hold
- No permanent delete destinations allowed
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from jaeger_macos.mail_steward import (
    AccountConfig,
    ClassifierHint,
    ExecutionMode,
    FilingRule,
    InMemoryMailStore,
    MailActionType,
    MemoryLedger,
    MessageSnapshot,
    OptInPolicy,
    OutcomeStatus,
    execute_clip_command,
    get_provider_clip,
    resolve_canonical_source_mailbox,
)


def _msg(
    mid: str = "<clip-1@fictional.example>",
    *,
    account_id: str = "iCloud",
    mailbox: str = "INBOX",
    is_vip: bool | None = False,
    is_flagged: bool = False,
    classifier_hint: ClassifierHint | None = None,
) -> MessageSnapshot:
    return MessageSnapshot(
        rfc_message_id=mid,
        account_id=account_id,
        mailbox=mailbox,
        sender="Digest <digest@fictional-news.example>",
        subject="[Weekly] Fictional Digest",
        headers={
            "From": "Digest <digest@fictional-news.example>",
            "List-Id": "<weekly.fictional-news.example>",
            "List-Unsubscribe": "<https://fictional-news.example/unsub>",
        },
        is_flagged=is_flagged,
        is_unread=True,
        is_vip=is_vip,
        classifier_hint=classifier_hint,
    )


def _policy(
    *,
    account_id: str = "iCloud",
    inbox: str = "INBOX",
    trash_box: str = "Deleted Messages",
    destinations: frozenset[str] = frozenset({"Archive", "Newsletters", "Projects"}),
    mode: ExecutionMode = ExecutionMode.EXECUTE,
) -> OptInPolicy:
    return OptInPolicy(
        execution_mode=mode,
        filing_opt_in=True,
        marketing_trash_opt_in=True,
        accounts={
            account_id: AccountConfig(
                account_id=account_id,
                enabled=True,
                normal_trash_mailbox=trash_box,
                allowed_source_mailboxes=frozenset({inbox}),
                allowed_filing_destinations=destinations,
            )
        },
        rules=(
            FilingRule(
                rule_id="rule-news",
                account_id=account_id,
                action=MailActionType.FILE,
                destination_mailbox="Newsletters",
                enabled=True,
                allowed_source_mailboxes=frozenset({inbox}),
                sender_domains=("fictional-news.example",),
            ),
        ),
    )


def test_provider_clip_mapping_and_zero_hermes_imports() -> None:
    icloud = get_provider_clip("icloud")
    assert icloud.account_name == "iCloud"
    assert icloud.trash_box == "Deleted Messages"
    assert icloud.junk_box == "Junk"
    assert icloud.clears_inbox_on_move is True
    assert icloud.category_folders_accept_moves is True
    assert icloud.verified_live is True

    yahoo = get_provider_clip("Yahoo!")
    assert yahoo.provider == "yahoo"
    assert yahoo.trash_box == "Trash"
    assert yahoo.junk_box == "Bulk"
    assert yahoo.verified_live is False
    assert yahoo.capabilities()["verified_live"] is False

    gmail = get_provider_clip("gmail")
    assert gmail.account_name == "Google"
    assert gmail.archive_box == "All Mail"
    assert gmail.junk_box == "Spam"
    assert gmail.clears_inbox_on_move is False

    exchange = get_provider_clip("Exchange")
    assert exchange.inbox == "Inbox"
    assert exchange.trash_box == "Deleted Items"
    assert exchange.junk_box == "Junk Email"
    assert exchange.category_folders_accept_moves is False

    with pytest.raises(KeyError):
        get_provider_clip("unknown_provider")

    assert not any("mail_clips" in mod for mod in sys.modules)


def test_shared_commands_move_archive_delete_tag_unsubscribe_on_icloud() -> None:
    store = InMemoryMailStore()
    ledger = MemoryLedger()
    policy = _policy()

    m_move = _msg("<cmd-move@fictional.example>")
    m_arch = _msg("<cmd-arch@fictional.example>")
    m_del = _msg("<cmd-del@fictional.example>")
    m_tag = _msg("<cmd-tag@fictional.example>")
    for m in (m_move, m_arch, m_del, m_tag):
        store.add_message(m)

    res_move = execute_clip_command(
        "move",
        provider_or_account="icloud",
        rfc_message_id=m_move.rfc_message_id,
        destination="Newsletters",
        policy=policy,
        adapter=store,
        ledger=ledger,
    )
    assert res_move["ok"] is True
    assert res_move["status"] == OutcomeStatus.VERIFIED_MOVED.value
    assert store.count_by_message_id("iCloud", "INBOX", m_move.rfc_message_id) == 0
    assert store.count_by_message_id("iCloud", "Newsletters", m_move.rfc_message_id) == 1

    res_arch = execute_clip_command(
        "archive",
        provider_or_account="iCloud",
        rfc_message_id=m_arch.rfc_message_id,
        policy=policy,
        adapter=store,
        ledger=ledger,
    )
    assert res_arch["ok"] is True
    assert res_arch["destination"] == "Archive"
    assert store.count_by_message_id("iCloud", "Archive", m_arch.rfc_message_id) == 1

    res_del = execute_clip_command(
        "delete",
        provider_or_account="icloud",
        rfc_message_id=m_del.rfc_message_id,
        policy=policy,
        adapter=store,
        ledger=ledger,
    )
    assert res_del["ok"] is True
    assert res_del["permanent"] is False
    assert res_del["destination"] == "Deleted Messages"
    assert store.count_by_message_id("iCloud", "Deleted Messages", m_del.rfc_message_id) == 1

    res_flag = execute_clip_command(
        "tag",
        provider_or_account="icloud",
        rfc_message_id=m_tag.rfc_message_id,
        tag="flagged",
        policy=policy,
        adapter=store,
        ledger=ledger,
    )
    assert res_flag["ok"] is True
    assert res_flag["tag"] == "flagged"
    fresh_tagged = store.fetch_message_fresh("iCloud", "INBOX", m_tag.rfc_message_id)
    assert fresh_tagged is not None
    assert fresh_tagged.is_flagged is True

    res_bad_tag = execute_clip_command(
        "tag",
        provider_or_account="icloud",
        rfc_message_id=m_tag.rfc_message_id,
        tag="important",
        policy=policy,
        adapter=store,
        ledger=ledger,
    )
    assert res_bad_tag["ok"] is False
    assert res_bad_tag["supported"] is False
    assert res_bad_tag["reason"] == "only_flagged_and_unflagged"

    res_unsub = execute_clip_command(
        "unsubscribe",
        provider_or_account="icloud",
        rfc_message_id=m_tag.rfc_message_id,
        policy=policy,
        adapter=store,
        ledger=ledger,
    )
    assert res_unsub["ok"] is False
    assert res_unsub["supported"] is False
    assert res_unsub["reason"] == "no_verified_unsubscribe_command"


def test_gmail_holds_when_inbox_label_persists_and_exchange_category_holds() -> None:
    store = InMemoryMailStore()
    ledger = MemoryLedger()

    gmail_msg = _msg("<gmail-1@fictional.example>", account_id="Google", mailbox="INBOX")
    exch_msg = _msg("<exch-1@fictional.example>", account_id="Exchange", mailbox="Inbox")
    store.add_message(gmail_msg)
    store.add_message(exch_msg)

    gmail_policy = _policy(
        account_id="Google",
        inbox="INBOX",
        trash_box="Trash",
        destinations=frozenset({"All Mail", "Newsletters"}),
    )
    res_gmail_arch = execute_clip_command(
        "archive",
        provider_or_account="gmail",
        rfc_message_id=gmail_msg.rfc_message_id,
        policy=gmail_policy,
        adapter=store,
        ledger=ledger,
    )
    assert res_gmail_arch["ok"] is False
    assert res_gmail_arch["status"] == OutcomeStatus.HELD.value
    assert res_gmail_arch["reason"] == "gmail_keeps_inbox_label"
    assert store.count_by_message_id("Google", "INBOX", gmail_msg.rfc_message_id) == 1

    exch_policy = _policy(
        account_id="Exchange",
        inbox="Inbox",
        trash_box="Deleted Items",
        destinations=frozenset({"Archive", "Projects"}),
    )
    res_exch_cat = execute_clip_command(
        "move",
        provider_or_account="exchange",
        rfc_message_id=exch_msg.rfc_message_id,
        source="Inbox",
        destination="Projects",
        policy=exch_policy,
        adapter=store,
        ledger=ledger,
    )
    assert res_exch_cat["ok"] is False
    assert res_exch_cat["status"] == OutcomeStatus.HELD.value
    assert res_exch_cat["reason"] == "category_folder_rejects_moves"
    assert store.count_by_message_id("Exchange", "Inbox", exch_msg.rfc_message_id) == 1


def test_missing_vip_ambiguous_label_and_permanent_delete_hold() -> None:
    store = InMemoryMailStore()
    ledger = MemoryLedger()
    policy = _policy(destinations=frozenset({"Archive", "permanent_delete"}))

    m_novip = _msg("<novip-1@fictional.example>", is_vip=None)
    m_ambig = _msg(
        "<ambig-1@fictional.example>",
        classifier_hint=ClassifierHint(label="ambiguous", is_ambiguous=True),
    )
    m_perm = _msg("<perm-1@fictional.example>")
    for m in (m_novip, m_ambig, m_perm):
        store.add_message(m)

    res_novip = execute_clip_command(
        "archive",
        provider_or_account="icloud",
        rfc_message_id=m_novip.rfc_message_id,
        policy=policy,
        adapter=store,
        ledger=ledger,
    )
    assert res_novip["ok"] is False
    assert res_novip["status"] in (OutcomeStatus.HELD.value, OutcomeStatus.ABORTED_PROTECTED.value)
    assert store.count_by_message_id("iCloud", "INBOX", m_novip.rfc_message_id) == 1

    res_ambig = execute_clip_command(
        "archive",
        provider_or_account="icloud",
        rfc_message_id=m_ambig.rfc_message_id,
        policy=policy,
        adapter=store,
        ledger=ledger,
    )
    assert res_ambig["ok"] is False
    assert res_ambig["status"] in (OutcomeStatus.HELD.value, OutcomeStatus.ABORTED_PROTECTED.value)
    assert store.count_by_message_id("iCloud", "INBOX", m_ambig.rfc_message_id) == 1

    res_perm = execute_clip_command(
        "move",
        provider_or_account="icloud",
        rfc_message_id=m_perm.rfc_message_id,
        destination="permanent_delete",
        policy=policy,
        adapter=store,
        ledger=ledger,
    )
    assert res_perm["ok"] is False
    assert res_perm["status"] == OutcomeStatus.HELD.value
    assert store.count_by_message_id("iCloud", "INBOX", m_perm.rfc_message_id) == 1


def test_exchange_inbox_alias_resolves_to_clip_and_detected_exact_name() -> None:
    assert resolve_canonical_source_mailbox("Exchange", "INBOX") == "Inbox"
    assert resolve_canonical_source_mailbox("Exchange", "") == "Inbox"
    assert resolve_canonical_source_mailbox("Exchange", "Inbox") == "Inbox"
    assert resolve_canonical_source_mailbox(
        "Exchange", "INBOX", detected_sources=("Inbox", "Archive")
    ) == "Inbox"
    assert resolve_canonical_source_mailbox("iCloud", "INBOX") == "INBOX"
    assert resolve_canonical_source_mailbox("Google", None) == "INBOX"
    assert resolve_canonical_source_mailbox("unknown-acct", "INBOX") == "INBOX"
    assert resolve_canonical_source_mailbox(
        "unknown-acct", "INBOX", detected_sources=("Inbox",)
    ) == "Inbox"
    assert resolve_canonical_source_mailbox("Exchange", "Projects") == "Projects"

