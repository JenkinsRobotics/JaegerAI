"""Unit tests for strictly read-only Apple Mail reader, watermarked poller, proposal triage, and approval-gated actions."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from jaeger_macos import (
    AppleMailPoller,
    MailMessage,
    list_recent_mail,
    mark_mail_message,
    move_mail_message,
    plan_mail_triage,
    read_mail_body,
)

FS = "\x1f"
RS = "\x1e"


def _row(
    mid: str,
    subject: str,
    sender: str,
    date_s: str = "Sat Dec 19 2026",
    read: bool = False,
    flagged: bool = False,
    body: str = "",
) -> str:
    return FS.join([mid, subject, sender, date_s, "true" if read else "false", "true" if flagged else "false", body])


def test_read_mail_body_is_read_only_and_truncates() -> None:
    seen_scripts: list[str] = []

    def fake_runner(script: str, **kwargs: Any) -> dict[str, Any]:
        seen_scripts.append(script)
        return {
            "ok": True,
            "output": _row("101", "Invoice #42", "billing@acme.com", body="A" * 500),
        }

    res = read_mail_body("101", account="iCloud", mailbox="INBOX", max_chars=250, runner=fake_runner)
    assert res["ok"] is True
    assert res["message_id"] == "101"
    assert res["subject"] == "Invoice #42"
    assert len(res["body"]) == 250
    assert res["truncated"] is True
    assert len(seen_scripts) == 1
    low = seen_scripts[0].lower()
    assert "delete " not in low
    assert "move " not in low
    assert "set read status" not in low


def test_plan_mail_triage_categorizes_all_buckets_as_proposals_only() -> None:
    msgs = [
        MailMessage(message_id="1", subject="Security alert: new sign-in", sender="security@bank.com", date_received="today"),
        MailMessage(message_id="2", subject="Can you review this PR by Friday?", sender="teammate@company.com", date_received="today"),
        MailMessage(message_id="3", subject="Weekly Digest #99", sender="news@substack.com", date_received="today", snippet="Click here to unsubscribe"),
        MailMessage(message_id="4", subject="Build passed", sender="noreply@github.com", date_received="today"),
        MailMessage(message_id="5", subject="Congratulations you won a crypto giveaway!", sender="promo@spam.invalid", date_received="today"),
    ]
    proposals = plan_mail_triage(msgs)
    by_id = {p.message_id: p for p in proposals}
    assert by_id["1"].category == "important"
    assert by_id["2"].category == "action_needed"
    assert by_id["3"].category == "newsletter"
    assert by_id["4"].category == "archive_candidate"
    assert by_id["5"].category == "junk_candidate"
    assert all(p.requires_approval is True for p in proposals)


def test_apple_mail_poller_persists_watermark_and_deduplicates(tmp_path: Path) -> None:
    db = tmp_path / "mail_poller.sqlite3"
    batch_state = {"rows": [
        _row("202", "Please confirm meeting time", "alice@example.com", body="Are we still on for 3pm?"),
        _row("201", "Weekly newsletter", "digest@substack.com", body="Unsubscribe anytime"),
    ]}

    def fake_runner(script: str, **kwargs: Any) -> dict[str, Any]:
        assert "delete " not in script.lower()
        assert "move " not in script.lower()
        return {"ok": True, "output": RS.join(batch_state["rows"])}

    poller = AppleMailPoller(db, runner=fake_runner)
    r1 = poller.poll_once(account="iCloud", mailbox="INBOX", include_body=True)
    assert r1["ok"] is True
    assert r1["new_count"] == 2
    assert len(r1["proposals"]) == 2
    assert r1["watermark"]["last_seen_id"] == "202"
    assert r1["watermark"]["seen_count"] == 2

    # Second poll with same messages produces 0 new messages
    r2 = poller.poll_once(account="iCloud", mailbox="INBOX", include_body=True)
    assert r2["new_count"] == 0
    assert r2["proposals"] == []

    # Re-open poller from same SQLite DB; new message 203 is detected, old ones stay deduplicated
    batch_state["rows"].insert(0, _row("203", "Your bank statement is ready", "alerts@bank.com", body="Statement ready"))
    poller2 = AppleMailPoller(db, runner=fake_runner)
    r3 = poller2.poll_once(account="iCloud", mailbox="INBOX", include_body=True)
    assert r3["new_count"] == 1
    assert r3["new_messages"][0]["message_id"] == "203"
    assert r3["proposals"][0]["category"] == "important"
    assert len(poller2.list_proposals()) == 3


def test_move_and_mark_mail_require_approval_and_forbid_delete() -> None:
    calls: list[str] = []

    def fake_runner(script: str, **kwargs: Any) -> dict[str, Any]:
        calls.append(script)
        return {"ok": True, "output": "ok"}

    # Unapproved move -> blocked, runner never called
    r_unapp = move_mail_message("301", destination_mailbox="Archive", approved=False, runner=fake_runner)
    assert r_unapp["ok"] is False
    assert r_unapp["requires_approval"] is True
    assert len(calls) == 0

    # Trash / Deleted destination -> forbidden even if approved=True
    for bad_box in ("Trash", "Deleted Messages", "iCloud/Bin", "deleted"):
        r_del = move_mail_message("301", destination_mailbox=bad_box, approved=True, runner=fake_runner)
        assert r_del["ok"] is False
        assert "forbidden" in r_del["error"].lower()
    assert len(calls) == 0

    # Approved Archive move -> executes
    r_ok = move_mail_message("301", destination_mailbox="Archive", account="iCloud", approved=True, runner=fake_runner)
    assert r_ok["ok"] is True
    assert len(calls) == 1

    # Unapproved mark -> blocked
    m_unapp = mark_mail_message("301", read=True, approved=False, runner=fake_runner)
    assert m_unapp["ok"] is False
    assert m_unapp["requires_approval"] is True
    assert len(calls) == 1

    # Approved mark -> executes
    m_ok = mark_mail_message("301", read=True, flagged=True, approved=True, runner=fake_runner)
    assert m_ok["ok"] is True
    assert len(calls) == 2
