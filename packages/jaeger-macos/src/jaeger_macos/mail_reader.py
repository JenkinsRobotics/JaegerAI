"""Strictly read-only Apple Mail reader, watermarked poller, proposal-only triage, and approval-gated actions.

Safety guarantees:
- read_mail_body() and list_recent_mail() are strictly read-only AppleScript queries.
- AppleMailPoller persists durable SQLite watermarks and seen IDs; it NEVER moves, marks, or deletes mail.
- plan_mail_triage() emits review-only proposals (requires_approval=True); it NEVER mutates Mail.app.
- move_mail_message() and mark_mail_message() require explicit approved=True and NEVER delete mail
  (moving to Trash / Deleted Messages / Bin is rejected).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Any, Callable, Mapping, Sequence

from .appleevents import escape_applescript, run_applescript
from .mail import MAIL_RESOLVER_AS, resolve_mailbox_call

_FIELD_SEP = "\x1f"
_RECORD_SEP = "\x1e"

_FORBIDDEN_DELETE_MAILBOXES = frozenset({
    "trash",
    "deleted",
    "deleted messages",
    "deleted items",
    "bin",
})

_JUNK_RE = re.compile(
    r"\b(casino|lottery|winner|claim your prize|crypto giveaway|wire transfer urgently|"
    r"enlargement|free bitcoin|100% free money|act now limited offer|congratulations you won)\b",
    re.IGNORECASE,
)
_IMPORTANT_RE = re.compile(
    r"\b(security alert|sign-in|verification code|2fa|two-factor|invoice|receipt|tax|irs|"
    r"bank|statement|fraud|flight|boarding pass|itinerary|medical|doctor|legal|contract|payroll|wire)\b",
    re.IGNORECASE,
)
_ACTION_RE = re.compile(
    r"\b(action required|please review|please confirm|can you|could you|rsvp|deadline|"
    r"approval needed|respond by|follow up|waiting on you|question about|need your)\b",
    re.IGNORECASE,
)
_NEWSLETTER_RE = re.compile(
    r"\b(unsubscribe|newsletter|weekly digest|daily digest|substack|roundup|edition #|view in browser)\b",
    re.IGNORECASE,
)
_ARCHIVE_SENDER_RE = re.compile(
    r"(no-?reply|noreply|notifications@|automated@|mailer-daemon|updates@|github\.com|ci@|builds@)",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class MailMessage:
    """Read-only representation of an Apple Mail message."""

    message_id: str
    subject: str
    sender: str
    date_received: str
    mailbox: str = "INBOX"
    account: str = ""
    read: bool = False
    flagged: bool = False
    body: str = ""
    snippet: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class MailTriageProposal:
    """Proposal-only triage recommendation (never executed autonomously)."""

    proposal_id: str
    message_id: str
    account: str
    mailbox: str
    subject: str
    sender: str
    category: str  # important | action_needed | newsletter | archive_candidate | junk_candidate
    recommended_action: str
    target_mailbox: str
    confidence: float
    reason: str
    requires_approval: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _run_mail_script(
    script: str,
    *,
    timeout_seconds: float = 20.0,
    runner: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if runner is not None:
        return runner(script, timeout_seconds=timeout_seconds, target="mail")
    return run_applescript(script, timeout_seconds=timeout_seconds, target="mail")


def _mailbox_target_script(account: str, mailbox: str) -> str:
    mb = (mailbox or "INBOX").strip() or "INBOX"
    acc = (account or "").strip()
    if acc:
        return MAIL_RESOLVER_AS + "\n" + resolve_mailbox_call("targetMb", acc, mb)
    if mb.upper() == "INBOX":
        return "set targetMb to inbox"
    mb_esc = escape_applescript(mb)
    return f'set targetMb to mailbox "{mb_esc}"'


def list_recent_mail(
    *,
    account: str = "",
    mailbox: str = "INBOX",
    limit: int = 25,
    unread_only: bool = False,
    include_body: bool = False,
    timeout_seconds: float = 25.0,
    runner: Callable[..., dict[str, Any]] | None = None,
) -> list[MailMessage]:
    """Strictly read-only fetch of recent Apple Mail messages."""
    lim = max(1, min(int(limit), 100))
    unread_flag = "true" if unread_only else "false"
    body_flag = "true" if include_body else "false"
    target_block = _mailbox_target_script(account, mailbox)
    acc_esc = escape_applescript(account or "")
    mb_esc = escape_applescript((mailbox or "INBOX").strip() or "INBOX")

    script = f'''
{target_block}
set fieldSep to ASCII character 31
set recSep to ASCII character 30
set outRows to {{}}
tell application "Mail"
    set msgs to messages of targetMb
    set totalCount to count of msgs
    set taken to 0
    repeat with i from 1 to totalCount
        if taken >= {lim} then exit repeat
        set m to item i of msgs
        set isRead to read status of m
        if ({unread_flag} is false) or (isRead is false) then
            set mid to (id of m) as string
            set subj to ""
            try
                set subj to subject of m as string
            end try
            set sndr to ""
            try
                set sndr to sender of m as string
            end try
            set dt to ""
            try
                set dt to (date received of m) as string
            end try
            set isFlagged to false
            try
                set isFlagged to flagged status of m
            end try
            set bodyTxt to ""
            if {body_flag} is true then
                try
                    set bodyTxt to content of m as string
                    if (length of bodyTxt) > 2000 then
                        set bodyTxt to text 1 thru 2000 of bodyTxt
                    end if
                end try
            end if
            set rowTxt to mid & fieldSep & subj & fieldSep & sndr & fieldSep & dt & fieldSep & (isRead as string) & fieldSep & (isFlagged as string) & fieldSep & bodyTxt
            set end of outRows to rowTxt
            set taken to taken + 1
        end if
    end repeat
end tell
set AppleScript's text item delimiters to recSep
return (outRows as string)
'''
    res = _run_mail_script(script, timeout_seconds=timeout_seconds, runner=runner)
    if not res.get("ok"):
        raise RuntimeError(str(res.get("error") or "Failed to list Apple Mail messages"))
    raw = str(res.get("output") or "")
    if not raw.strip():
        return []
    messages: list[MailMessage] = []
    for rec in raw.split(_RECORD_SEP):
        if not rec.strip():
            continue
        parts = rec.split(_FIELD_SEP)
        if len(parts) < 6:
            continue
        mid = parts[0].strip()
        if not mid:
            continue
        body_txt = parts[6] if len(parts) > 6 else ""
        snippet = " ".join(body_txt.split())[:240]
        messages.append(
            MailMessage(
                message_id=mid,
                subject=parts[1].strip(),
                sender=parts[2].strip(),
                date_received=parts[3].strip(),
                mailbox=mb_esc,
                account=acc_esc,
                read=parts[4].strip().lower() == "true",
                flagged=parts[5].strip().lower() == "true",
                body=body_txt,
                snippet=snippet,
            )
        )
    return messages


def read_mail_body(
    message_id: str,
    *,
    account: str = "",
    mailbox: str = "INBOX",
    max_chars: int = 12000,
    timeout_seconds: float = 20.0,
    runner: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Strictly read-only AppleScript fetch of a single Apple Mail message body."""
    mid = str(message_id or "").strip()
    if not mid:
        return {"ok": False, "error": "message_id is required"}
    cap = max(200, min(int(max_chars), 100_000))
    target_block = _mailbox_target_script(account, mailbox)
    mid_esc = escape_applescript(mid)
    is_numeric = mid.isdigit()

    lookup_block = (
        f'set foundMsg to first message of targetMb whose id is {int(mid)}'
        if is_numeric
        else f'set foundMsg to first message of targetMb whose message id is "{mid_esc}"'
    )
    script = f'''
{target_block}
set fieldSep to ASCII character 31
tell application "Mail"
    {lookup_block}
    set subj to ""
    try
        set subj to subject of foundMsg as string
    end try
    set sndr to ""
    try
        set sndr to sender of foundMsg as string
    end try
    set dt to ""
    try
        set dt to (date received of foundMsg) as string
    end try
    set isRead to read status of foundMsg
    set isFlagged to flagged status of foundMsg
    set bodyTxt to ""
    try
        set bodyTxt to content of foundMsg as string
    end try
    return ((id of foundMsg) as string) & fieldSep & subj & fieldSep & sndr & fieldSep & dt & fieldSep & (isRead as string) & fieldSep & (isFlagged as string) & fieldSep & bodyTxt
end tell
'''
    res = _run_mail_script(script, timeout_seconds=timeout_seconds, runner=runner)
    if not res.get("ok"):
        return {
            "ok": False,
            "message_id": mid,
            "error": str(res.get("error") or "Failed to read mail body"),
        }
    raw = str(res.get("output") or "")
    parts = raw.split(_FIELD_SEP, 6)
    if len(parts) < 7:
        return {"ok": False, "message_id": mid, "error": "Unexpected Mail.app response format"}
    body_full = parts[6]
    truncated = len(body_full) > cap
    body = body_full[:cap]
    return {
        "ok": True,
        "message_id": parts[0].strip() or mid,
        "account": account,
        "mailbox": (mailbox or "INBOX").strip() or "INBOX",
        "subject": parts[1].strip(),
        "sender": parts[2].strip(),
        "date_received": parts[3].strip(),
        "read": parts[4].strip().lower() == "true",
        "flagged": parts[5].strip().lower() == "true",
        "body": body,
        "truncated": truncated,
    }


def move_mail_message(
    message_id: str,
    *,
    destination_mailbox: str,
    account: str = "",
    source_mailbox: str = "INBOX",
    approved: bool = False,
    timeout_seconds: float = 20.0,
    runner: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Approval-gated move of a Mail.app message. Never deletes or moves to Trash."""
    mid = str(message_id or "").strip()
    dest = str(destination_mailbox or "").strip()
    if not mid:
        return {"ok": False, "error": "message_id is required"}
    if not dest:
        return {"ok": False, "error": "destination_mailbox is required"}
    dest_leaf = dest.replace("\\", "/").split("/")[-1].strip().lower()
    if dest.lower() in _FORBIDDEN_DELETE_MAILBOXES or dest_leaf in _FORBIDDEN_DELETE_MAILBOXES:
        return {
            "ok": False,
            "error": "Deleting mail is forbidden; move_mail never moves messages to Trash/Deleted.",
        }
    if not approved:
        return {
            "ok": False,
            "requires_approval": True,
            "message_id": mid,
            "destination_mailbox": dest,
            "error": "Explicit approval (approved=True) is required before moving mail.",
        }

    src_block = _mailbox_target_script(account, source_mailbox)
    if account.strip():
        dst_block = resolve_mailbox_call("destMb", account.strip(), dest)
    else:
        dst_block = f'set destMb to mailbox "{escape_applescript(dest)}"'
    mid_esc = escape_applescript(mid)
    lookup_block = (
        f'set foundMsg to first message of targetMb whose id is {int(mid)}'
        if mid.isdigit()
        else f'set foundMsg to first message of targetMb whose message id is "{mid_esc}"'
    )
    script = f'''
{src_block}
{dst_block}
tell application "Mail"
    {lookup_block}
    move foundMsg to destMb
    return "moved"
end tell
'''
    res = _run_mail_script(script, timeout_seconds=timeout_seconds, runner=runner)
    if not res.get("ok"):
        return {"ok": False, "message_id": mid, "error": str(res.get("error") or "move failed")}
    return {
        "ok": True,
        "message_id": mid,
        "source_mailbox": source_mailbox,
        "destination_mailbox": dest,
        "account": account,
    }


def mark_mail_message(
    message_id: str,
    *,
    account: str = "",
    mailbox: str = "INBOX",
    read: bool | None = None,
    flagged: bool | None = None,
    approved: bool = False,
    timeout_seconds: float = 20.0,
    runner: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Approval-gated read/flagged status update on a Mail.app message. Never deletes."""
    mid = str(message_id or "").strip()
    if not mid:
        return {"ok": False, "error": "message_id is required"}
    if read is None and flagged is None:
        return {"ok": False, "error": "Specify at least one of read or flagged"}
    if not approved:
        return {
            "ok": False,
            "requires_approval": True,
            "message_id": mid,
            "error": "Explicit approval (approved=True) is required before marking mail.",
        }

    src_block = _mailbox_target_script(account, mailbox)
    mid_esc = escape_applescript(mid)
    lookup_block = (
        f'set foundMsg to first message of targetMb whose id is {int(mid)}'
        if mid.isdigit()
        else f'set foundMsg to first message of targetMb whose message id is "{mid_esc}"'
    )
    mutations: list[str] = []
    if read is not None:
        mutations.append(f"set read status of foundMsg to {'true' if read else 'false'}")
    if flagged is not None:
        mutations.append(f"set flagged status of foundMsg to {'true' if flagged else 'false'}")
    mut_block = "\n    ".join(mutations)
    script = f'''
{src_block}
tell application "Mail"
    {lookup_block}
    {mut_block}
    return "marked"
end tell
'''
    res = _run_mail_script(script, timeout_seconds=timeout_seconds, runner=runner)
    if not res.get("ok"):
        return {"ok": False, "message_id": mid, "error": str(res.get("error") or "mark failed")}
    return {
        "ok": True,
        "message_id": mid,
        "mailbox": mailbox,
        "account": account,
        "read": read,
        "flagged": flagged,
    }


def _proposal_id(message_id: str, category: str) -> str:
    digest = hashlib.sha256(f"{message_id}:{category}".encode("utf-8")).hexdigest()[:12]
    return f"mailprop_{digest}"


def plan_mail_triage(
    messages: Sequence[MailMessage | Mapping[str, Any]],
) -> list[MailTriageProposal]:
    """Proposal-only triage classifier. Categorizes messages without executing any move or delete."""
    proposals: list[MailTriageProposal] = []
    for item in messages:
        if isinstance(item, MailMessage):
            msg = item
        elif isinstance(item, Mapping):
            msg = MailMessage(
                message_id=str(item.get("message_id") or "").strip(),
                subject=str(item.get("subject") or ""),
                sender=str(item.get("sender") or ""),
                date_received=str(item.get("date_received") or ""),
                mailbox=str(item.get("mailbox") or "INBOX"),
                account=str(item.get("account") or ""),
                read=bool(item.get("read", False)),
                flagged=bool(item.get("flagged", False)),
                body=str(item.get("body") or ""),
                snippet=str(item.get("snippet") or ""),
            )
        else:
            continue

        combined = f"{msg.subject}\n{msg.sender}\n{msg.snippet or msg.body[:1000]}"

        if _JUNK_RE.search(combined):
            cat = "junk_candidate"
            action = "propose_move_junk"
            target = "Junk"
            conf = 0.85
            reason = "Matched unsolicited/spam keywords; proposed for Junk review."
        elif _IMPORTANT_RE.search(combined) or msg.flagged:
            cat = "important"
            action = "keep_and_flag"
            target = ""
            conf = 0.90
            reason = "Matched security/financial/travel/important keywords or already flagged."
        elif _ACTION_RE.search(combined):
            cat = "action_needed"
            action = "flag_for_reply"
            target = ""
            conf = 0.82
            reason = "Contains direct request, question, or deadline cues."
        elif _NEWSLETTER_RE.search(combined):
            cat = "newsletter"
            action = "propose_archive"
            target = "Archive"
            conf = 0.84
            reason = "Matched newsletter/digest/unsubscribe cues; proposed for Archive."
        elif _ARCHIVE_SENDER_RE.search(msg.sender):
            cat = "archive_candidate"
            action = "propose_archive"
            target = "Archive"
            conf = 0.78
            reason = "Automated/no-reply notification sender; proposed for Archive."
        else:
            cat = "important"
            action = "keep_inbox"
            target = ""
            conf = 0.65
            reason = "Personal or unclassified sender; keep in Inbox for owner review."

        proposals.append(
            MailTriageProposal(
                proposal_id=_proposal_id(msg.message_id, cat),
                message_id=msg.message_id,
                account=msg.account,
                mailbox=msg.mailbox,
                subject=msg.subject,
                sender=msg.sender,
                category=cat,
                recommended_action=action,
                target_mailbox=target,
                confidence=conf,
                reason=reason,
                requires_approval=True,
            )
        )
    return proposals


class AppleMailPoller:
    """Watermarked, strictly read-only Apple Mail poller with SQLite persistence."""

    def __init__(
        self,
        db_path: Path,
        *,
        runner: Callable[..., dict[str, Any]] | None = None,
    ) -> None:
        self._db_path = Path(db_path).expanduser().resolve()
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._runner = runner
        self._lock = threading.RLock()
        self._init_db()

    @property
    def db_path(self) -> Path:
        return self._db_path

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS mail_poller_watermark (
                    key TEXT PRIMARY KEY,
                    last_seen_id TEXT NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS mail_seen_messages (
                    message_id TEXT PRIMARY KEY,
                    account TEXT NOT NULL DEFAULT '',
                    mailbox TEXT NOT NULL DEFAULT 'INBOX',
                    seen_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS mail_triage_proposals (
                    proposal_id TEXT PRIMARY KEY,
                    message_id TEXT NOT NULL,
                    category TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'proposed',
                    payload_json TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                """
            )

    def _wm_key(self, account: str, mailbox: str) -> str:
        return f"{(account or '').strip().lower()}::{(mailbox or 'INBOX').strip().lower()}"

    def watermark(self, *, account: str = "", mailbox: str = "INBOX") -> dict[str, Any]:
        key = self._wm_key(account, mailbox)
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT last_seen_id, updated_at FROM mail_poller_watermark WHERE key = ?",
                (key,),
            ).fetchone()
            seen_count = conn.execute("SELECT COUNT(*) AS c FROM mail_seen_messages").fetchone()["c"]
        return {
            "key": key,
            "last_seen_id": str(row["last_seen_id"]) if row else "",
            "updated_at": float(row["updated_at"]) if row else 0.0,
            "seen_count": int(seen_count),
        }

    def list_proposals(
        self,
        *,
        status: str | None = "proposed",
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        lim = max(1, min(int(limit), 200))
        with self._lock, self._connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT payload_json, status, created_at FROM mail_triage_proposals "
                    "WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                    (status, lim),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT payload_json, status, created_at FROM mail_triage_proposals "
                    "ORDER BY created_at DESC LIMIT ?",
                    (lim,),
                ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            try:
                item = json.loads(r["payload_json"])
            except json.JSONDecodeError:  # health: allow JH001 -- skip a corrupt stored proposal payload row
                continue
            item["status"] = r["status"]
            item["created_at"] = r["created_at"]
            out.append(item)
        return out

    def poll_once(
        self,
        *,
        account: str = "",
        mailbox: str = "INBOX",
        limit: int = 25,
        unread_only: bool = False,
        include_body: bool = True,
    ) -> dict[str, Any]:
        """Poll Mail.app read-only, deduplicate against durable watermark/seen IDs, and emit triage proposals."""
        fetched = list_recent_mail(
            account=account,
            mailbox=mailbox,
            limit=limit,
            unread_only=unread_only,
            include_body=include_body,
            runner=self._runner,
        )
        now = time.time()
        new_messages: list[MailMessage] = []
        with self._lock, self._connect() as conn:
            for msg in fetched:
                exists = conn.execute(
                    "SELECT 1 FROM mail_seen_messages WHERE message_id = ?",
                    (msg.message_id,),
                ).fetchone()
                if exists is None:
                    new_messages.append(msg)

            # Enrich body read-only if requested and empty
            enriched: list[MailMessage] = []
            for msg in new_messages:
                if include_body and not msg.body:
                    body_res = read_mail_body(
                        msg.message_id,
                        account=account,
                        mailbox=mailbox,
                        runner=self._runner,
                    )
                    if body_res.get("ok"):
                        btxt = str(body_res.get("body") or "")
                        msg = MailMessage(
                            message_id=msg.message_id,
                            subject=msg.subject,
                            sender=msg.sender,
                            date_received=msg.date_received,
                            mailbox=msg.mailbox,
                            account=msg.account,
                            read=msg.read,
                            flagged=msg.flagged,
                            body=btxt,
                            snippet=" ".join(btxt.split())[:240],
                        )
                enriched.append(msg)
            new_messages = enriched

            proposals = plan_mail_triage(new_messages)

            for msg in new_messages:
                conn.execute(
                    "INSERT OR IGNORE INTO mail_seen_messages (message_id, account, mailbox, seen_at) "
                    "VALUES (?, ?, ?, ?)",
                    (msg.message_id, msg.account, msg.mailbox, now),
                )
            for prop in proposals:
                conn.execute(
                    "INSERT OR REPLACE INTO mail_triage_proposals "
                    "(proposal_id, message_id, category, status, payload_json, created_at) "
                    "VALUES (?, ?, ?, 'proposed', ?, ?)",
                    (
                        prop.proposal_id,
                        prop.message_id,
                        prop.category,
                        json.dumps(prop.to_dict(), ensure_ascii=True),
                        now,
                    ),
                )
            if fetched:
                newest_id = fetched[0].message_id
                conn.execute(
                    "INSERT OR REPLACE INTO mail_poller_watermark (key, last_seen_id, updated_at) "
                    "VALUES (?, ?, ?)",
                    (self._wm_key(account, mailbox), newest_id, now),
                )

        return {
            "ok": True,
            "fetched_count": len(fetched),
            "new_count": len(new_messages),
            "new_messages": [m.to_dict() for m in new_messages],
            "proposals": [p.to_dict() for p in proposals],
            "watermark": self.watermark(account=account, mailbox=mailbox),
        }


__all__ = [
    "AppleMailPoller",
    "MailMessage",
    "MailTriageProposal",
    "list_recent_mail",
    "mark_mail_message",
    "move_mail_message",
    "plan_mail_triage",
    "read_mail_body",
]
