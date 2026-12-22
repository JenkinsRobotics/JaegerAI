# health: allow JH009 -- Mail Steward provider clip catalog landed on 0.0.9-dev; modular split tracked in docs/ROADMAP.md
"""Original Jaeger-owned provider clip mapping and shared Mail Steward commands.

Implements the shared command contract (`move`, `archive`, `delete`, `tag`, `unsubscribe`)
on top of Jaeger's fail-closed MailStoreAdapter / AppleMailTransport, LocalVIPSource,
and durable LedgerStore:
- Zero Hermes runtime imports.
- Zero blind numeric-ID enumeration or junk-status clearing.
- Exact same-account mailbox & unique RFC 5322 Message-ID operations with post-sync verification.
- Holds Gmail when INBOX label persists, holds Exchange category folders, marks Yahoo
  unverified live, holds missing VIP and ambiguous labels, and forbids permanent delete.
"""

from __future__ import annotations

from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Mapping, Optional, Tuple

from .adapter import (
    DuplicateMessageIdError,
    MailStoreAdapter,
    MailStoreError,
    MoveTimeoutError,
    RecheckTimeoutError,
    SyncTimeoutError,
    TCCPermissionError,
    VerifyTimeoutError,
)
from .ledger import LedgerStore, MemoryLedger
from .models import (
    DecisionReason,
    ExecutionMode,
    ExecutionRecord,
    OptInPolicy,
    OutcomeStatus,
)
from .policy import FORBIDDEN_DELETE_NAMES
from .protection import assess_protection, normalize_message_id
from .source_adapter import ALLOWED_TRASH_NAMES


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class ProviderClip:
    """Canonical provider-to-Apple-Mail mailbox mapping and safety capability flags."""

    provider: str
    account_name: str
    inbox: str = "INBOX"
    archive_box: str = "Archive"
    trash_box: str = "Trash"
    junk_box: str = "Junk"
    clears_inbox_on_move: bool = True
    category_folders_accept_moves: bool = True
    verified_live: bool = True

    def capabilities(self) -> Dict[str, Any]:
        return {
            "provider": self.provider,
            "account": self.account_name,
            "commands": ["move", "archive", "delete", "unsubscribe", "tag"],
            "move": self.clears_inbox_on_move,
            "archive": True,
            "delete": "recoverable_trash_only",
            "unsubscribe": False,
            "tag": ["flagged", "unflagged"],
            "inbox": self.inbox,
            "archive_box": self.archive_box,
            "trash_box": self.trash_box,
            "junk_box": self.junk_box,
            "clears_inbox_on_move": self.clears_inbox_on_move,
            "category_folders_accept_moves": self.category_folders_accept_moves,
            "verified_live": self.verified_live,
        }


PROVIDER_CLIPS: Dict[str, ProviderClip] = {
    "icloud": ProviderClip(
        provider="icloud",
        account_name="iCloud",
        inbox="INBOX",
        archive_box="Archive",
        trash_box="Deleted Messages",
        junk_box="Junk",
        clears_inbox_on_move=True,
        category_folders_accept_moves=True,
        verified_live=True,
    ),
    "yahoo": ProviderClip(
        provider="yahoo",
        account_name="Yahoo!",
        inbox="INBOX",
        archive_box="Archive",
        trash_box="Trash",
        junk_box="Bulk",
        clears_inbox_on_move=True,
        category_folders_accept_moves=True,
        verified_live=False,
    ),
    "gmail": ProviderClip(
        provider="gmail",
        account_name="Google",
        inbox="INBOX",
        archive_box="All Mail",
        trash_box="Trash",
        junk_box="Spam",
        clears_inbox_on_move=False,
        category_folders_accept_moves=True,
        verified_live=True,
    ),
    "exchange": ProviderClip(
        provider="exchange",
        account_name="Exchange",
        inbox="Inbox",
        archive_box="Archive",
        trash_box="Deleted Items",
        junk_box="Junk Email",
        clears_inbox_on_move=True,
        category_folders_accept_moves=False,
        verified_live=True,
    ),
}

ACCOUNT_TO_PROVIDER: Dict[str, str] = {
    clip.account_name.lower(): clip.provider for clip in PROVIDER_CLIPS.values()
}


def get_provider_clip(provider_or_account: str) -> ProviderClip:
    """Resolve a ProviderClip by provider key (`icloud`, `gmail`, ...) or account name (`iCloud`, `Google`, ...)."""
    if not isinstance(provider_or_account, str) or not provider_or_account.strip():
        raise KeyError("unknown provider ''; choose from icloud, yahoo, gmail, exchange")
    key = provider_or_account.strip().lower()
    if key in PROVIDER_CLIPS:
        return PROVIDER_CLIPS[key]
    if key in ACCOUNT_TO_PROVIDER:
        return PROVIDER_CLIPS[ACCOUNT_TO_PROVIDER[key]]
    raise KeyError(
        f"unknown provider {provider_or_account!r}; choose from {', '.join(PROVIDER_CLIPS)}"
    )


_INBOX_ALIAS = "inbox"


def resolve_canonical_source_mailbox(
    account_id: str,
    mailbox: str | None,
    *,
    detected_sources: Tuple[str, ...] = (),
) -> str:
    """Map default/INBOX aliases to the account's exact source mailbox.

    Uses provider clip inbox plus discovered mailbox names. Never invents
    accounts. Ambiguous case-folded hits keep the requested string.
    """
    requested = str(mailbox or "").strip()
    detected = tuple(str(s).strip() for s in detected_sources if str(s).strip())
    if requested:
        if requested in detected:
            return requested
        folded = requested.casefold()
        hits = [name for name in detected if name.casefold() == folded]
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            return requested
    clip = None
    try:
        clip = get_provider_clip(account_id)
    except KeyError:
        clip = None
    want_inbox = (not requested) or requested.casefold() == _INBOX_ALIAS
    if want_inbox and clip is not None:
        if clip.inbox in detected:
            return clip.inbox
        folded_inbox = [name for name in detected if name.casefold() == clip.inbox.casefold()]
        if len(folded_inbox) == 1:
            return folded_inbox[0]
        inboxish = [name for name in detected if name.casefold() == _INBOX_ALIAS]
        if len(inboxish) == 1:
            return inboxish[0]
        return clip.inbox
    if want_inbox and detected:
        inboxish = [name for name in detected if name.casefold() == _INBOX_ALIAS]
        if len(inboxish) == 1:
            return inboxish[0]
    return requested or "INBOX"


def _record_and_return(
    ledger: LedgerStore,
    *,
    clock: Callable[[], str],
    clip: ProviderClip,
    command: str,
    rfc_message_id: str,
    source: str,
    destination: Optional[str],
    status: OutcomeStatus,
    reason: str,
    ok: bool,
    details: Tuple[str, ...] = (),
    phase: Optional[str] = None,
    source_count_after: Optional[int] = None,
    destination_count_after: Optional[int] = None,
    extra: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    rec = ExecutionRecord(
        timestamp_utc=clock(),
        rfc_message_id=rfc_message_id,
        origin_account=clip.account_name,
        origin_mailbox=source,
        target_account=clip.account_name if ok else None,
        target_mailbox=destination if ok else None,
        status=status,
        reason=reason,
        rule_id=f"clip:{clip.provider}:{command}",
        details=details,
        phase=phase,
        source_count_after=source_count_after,
        destination_count_after=destination_count_after,
    )
    ledger.append(rec)
    out: Dict[str, Any] = {
        "ok": ok,
        "provider": clip.provider,
        "account": clip.account_name,
        "command": command,
        "status": status.value,
        "reason": reason,
        "source": source,
        "destination": destination,
        "rfc_message_id": rfc_message_id,
        "verified_live": clip.verified_live,
    }
    if extra:
        out.update(extra)
    return out


def _count_with_account(
    adapter: MailStoreAdapter,
    account_id: str,
    mailbox: str,
    rfc_message_id: str,
) -> Tuple[int, Optional[int]]:
    with_acct = getattr(adapter, "count_by_message_id_with_account", None)
    if callable(with_acct):
        box_count, acct_count = with_acct(account_id, mailbox, rfc_message_id)
        return int(box_count), int(acct_count)
    return int(adapter.count_by_message_id(account_id, mailbox, rfc_message_id)), None


def execute_clip_command(  # health: allow JH007 -- Mail Steward clip command state machine; helper extraction tracked in docs/ROADMAP.md
    command: str,
    *,
    provider_or_account: str,
    rfc_message_id: str,
    policy: OptInPolicy,
    adapter: MailStoreAdapter,
    source: Optional[str] = None,
    destination: Optional[str] = None,
    tag: Optional[str] = None,
    ledger: Optional[LedgerStore] = None,
    write_guard: Optional[Callable[[], AbstractContextManager[None]]] = None,
    clock: Callable[[], str] = _utc_now_iso,
    unknown_vip_policy: str = "hold",
    allow_gmail_inbox_archive: bool = False,
) -> Dict[str, Any]:
    """Execute one shared Mail Steward command through Jaeger's fail-closed engine/adapter."""
    clip = get_provider_clip(provider_or_account)
    active_ledger: LedgerStore = ledger if ledger is not None else MemoryLedger()
    cmd = (command or "").strip().lower()
    src = (source or clip.inbox).strip() or clip.inbox
    norm_id = normalize_message_id(rfc_message_id)
    ledger_id = norm_id if norm_id is not None else (str(rfc_message_id or "").strip() or "<missing>")

    if cmd == "unsubscribe":
        return {
            "ok": False,
            "supported": False,
            "provider": clip.provider,
            "account": clip.account_name,
            "command": "unsubscribe",
            "reason": "no_verified_unsubscribe_command",
            "rfc_message_id": ledger_id,
            "verified_live": clip.verified_live,
        }

    if cmd not in {"move", "archive", "delete", "tag"}:
        return {
            "ok": False,
            "supported": False,
            "provider": clip.provider,
            "account": clip.account_name,
            "command": cmd,
            "reason": "unsupported_command",
            "rfc_message_id": ledger_id,
        }

    if norm_id is None:
        return _record_and_return(
            active_ledger,
            clock=clock,
            clip=clip,
            command=cmd,
            rfc_message_id=ledger_id,
            source=src,
            destination=destination,
            status=OutcomeStatus.HELD,
            reason=DecisionReason.MISSING_OR_INVALID_MESSAGE_ID.value,
            ok=False,
            details=("missing or invalid RFC Message-ID",),
        )

    if active_ledger.has_unresolved_unknown(norm_id):
        return _record_and_return(
            active_ledger,
            clock=clock,
            clip=clip,
            command=cmd,
            rfc_message_id=norm_id,
            source=src,
            destination=destination,
            status=OutcomeStatus.HELD_PRIOR_UNKNOWN,
            reason=DecisionReason.PRIOR_UNKNOWN_TIMEOUT.value,
            ok=False,
            details=("prior timeout recorded UNKNOWN; reconcile read-only before retry",),
        )

    acc_cfg = policy.accounts.get(clip.account_name)
    if acc_cfg is None or not acc_cfg.enabled:
        return _record_and_return(
            active_ledger,
            clock=clock,
            clip=clip,
            command=cmd,
            rfc_message_id=norm_id,
            source=src,
            destination=destination,
            status=OutcomeStatus.HELD,
            reason=DecisionReason.ACCOUNT_NOT_OPTED_IN.value,
            ok=False,
            details=(f"account {clip.account_name!r} is not enabled",),
        )

    if cmd == "tag":
        want_tag = (tag or "").strip().lower()
        if want_tag not in {"flagged", "unflagged"}:
            return {
                "ok": False,
                "supported": False,
                "provider": clip.provider,
                "account": clip.account_name,
                "command": "tag",
                "reason": "only_flagged_and_unflagged",
                "tag": tag,
                "rfc_message_id": norm_id,
            }
        if policy.execution_mode != ExecutionMode.EXECUTE:
            return _record_and_return(
                active_ledger,
                clock=clock,
                clip=clip,
                command="tag",
                rfc_message_id=norm_id,
                source=src,
                destination=None,
                status=OutcomeStatus.PLANNED_READ_ONLY,
                reason="read_only_mode",
                ok=False,
                extra={"tag": want_tag},
            )
        set_flag_fn = getattr(adapter, "set_flag_by_message_id", None)
        if not callable(set_flag_fn):
            return _record_and_return(
                active_ledger,
                clock=clock,
                clip=clip,
                command="tag",
                rfc_message_id=norm_id,
                source=src,
                destination=None,
                status=OutcomeStatus.HELD,
                reason="tag_not_supported_by_adapter",
                ok=False,
                extra={"tag": want_tag},
            )

        try:
            fresh = adapter.fetch_message_fresh(clip.account_name, src, norm_id)
        except RecheckTimeoutError as exc:
            return _record_and_return(
                active_ledger,
                clock=clock,
                clip=clip,
                command="tag",
                rfc_message_id=norm_id,
                source=src,
                destination=None,
                status=OutcomeStatus.RECHECK_TIMEOUT,
                reason="recheck_timeout",
                ok=False,
                details=(str(exc),),
                extra={"tag": want_tag},
            )
        except (DuplicateMessageIdError, TCCPermissionError, MailStoreError) as exc:
            return _record_and_return(
                active_ledger,
                clock=clock,
                clip=clip,
                command="tag",
                rfc_message_id=norm_id,
                source=src,
                destination=None,
                status=OutcomeStatus.ABORTED_DRIFT,
                reason="recheck_error",
                ok=False,
                details=(str(exc),),
                extra={"tag": want_tag},
            )

        if fresh is None:
            return _record_and_return(
                active_ledger,
                clock=clock,
                clip=clip,
                command="tag",
                rfc_message_id=norm_id,
                source=src,
                destination=None,
                status=OutcomeStatus.ABORTED_MISSING,
                reason="missing_at_source",
                ok=False,
                extra={"tag": want_tag},
            )
        if fresh.is_vip is None and str(unknown_vip_policy or "hold").strip().lower() != "proceed":
            return _record_and_return(
                active_ledger,
                clock=clock,
                clip=clip,
                command="tag",
                rfc_message_id=norm_id,
                source=src,
                destination=None,
                status=OutcomeStatus.ABORTED_PROTECTED,
                reason=DecisionReason.PROTECTED_AMBIGUOUS.value,
                ok=False,
                details=("VIP status missing or unverified",),
                extra={"tag": want_tag},
            )
        if fresh.classifier_hint is not None and fresh.classifier_hint.is_ambiguous:
            return _record_and_return(
                active_ledger,
                clock=clock,
                clip=clip,
                command="tag",
                rfc_message_id=norm_id,
                source=src,
                destination=None,
                status=OutcomeStatus.ABORTED_PROTECTED,
                reason=DecisionReason.CLASSIFIER_PROTECTIVE_VETO.value,
                ok=False,
                details=("ambiguous classifier hint",),
                extra={"tag": want_tag},
            )

        try:
            box_cnt, acct_cnt = _count_with_account(adapter, clip.account_name, src, norm_id)
        except VerifyTimeoutError as exc:
            return _record_and_return(
                active_ledger,
                clock=clock,
                clip=clip,
                command="tag",
                rfc_message_id=norm_id,
                source=src,
                destination=None,
                status=OutcomeStatus.RECHECK_TIMEOUT,
                reason="pre_tag_count_timeout",
                ok=False,
                details=(str(exc),),
                extra={"tag": want_tag},
            )
        if box_cnt != 1 or (acct_cnt is not None and acct_cnt != 1):
            return _record_and_return(
                active_ledger,
                clock=clock,
                clip=clip,
                command="tag",
                rfc_message_id=norm_id,
                source=src,
                destination=None,
                status=OutcomeStatus.ABORTED_DRIFT,
                reason="duplicate_or_missing_message_id",
                ok=False,
                extra={"tag": want_tag},
            )

        want_flag = want_tag == "flagged"
        guard_ctx = write_guard() if write_guard is not None else nullcontext()
        try:
            with guard_ctx:
                set_flag_fn(clip.account_name, src, norm_id, want_flag)
                adapter.sync_account(clip.account_name)
                post = adapter.fetch_message_fresh(clip.account_name, src, norm_id)
        except (MoveTimeoutError, SyncTimeoutError, VerifyTimeoutError, RecheckTimeoutError) as exc:
            return _record_and_return(
                active_ledger,
                clock=clock,
                clip=clip,
                command="tag",
                rfc_message_id=norm_id,
                source=src,
                destination=None,
                status=OutcomeStatus.UNKNOWN,
                reason="tag_timeout_unknown",
                ok=False,
                details=(str(exc),),
                phase="tag",
                extra={"tag": want_tag},
            )
        except MailStoreError as exc:
            return _record_and_return(
                active_ledger,
                clock=clock,
                clip=clip,
                command="tag",
                rfc_message_id=norm_id,
                source=src,
                destination=None,
                status=OutcomeStatus.HELD,
                reason=f"tag_error: {exc}",
                ok=False,
                extra={"tag": want_tag},
            )

        if post is None or post.is_flagged is not want_flag:
            return _record_and_return(
                active_ledger,
                clock=clock,
                clip=clip,
                command="tag",
                rfc_message_id=norm_id,
                source=src,
                destination=None,
                status=OutcomeStatus.VERIFY_FAILED_NOT_MOVED,
                reason="tag_postcondition_failed",
                ok=False,
                extra={"tag": want_tag},
            )

        return _record_and_return(
            active_ledger,
            clock=clock,
            clip=clip,
            command="tag",
            rfc_message_id=norm_id,
            source=src,
            destination=None,
            status=OutcomeStatus.VERIFIED_MOVED,
            reason=f"tagged_{want_tag}",
            ok=True,
            extra={"tag": want_tag},
        )

    # move / archive / delete
    if cmd == "archive":
        dst = clip.archive_box
    elif cmd == "delete":
        dst = acc_cfg.normal_trash_mailbox or clip.trash_box
    else:
        dst = (destination or "").strip()

    if not dst:
        return _record_and_return(
            active_ledger,
            clock=clock,
            clip=clip,
            command=cmd,
            rfc_message_id=norm_id,
            source=src,
            destination=None,
            status=OutcomeStatus.HELD,
            reason="destination_required",
            ok=False,
        )

    if dst.lower() in FORBIDDEN_DELETE_NAMES:
        return _record_and_return(
            active_ledger,
            clock=clock,
            clip=clip,
            command=cmd,
            rfc_message_id=norm_id,
            source=src,
            destination=dst,
            status=OutcomeStatus.HELD,
            reason=DecisionReason.PERMANENT_DELETE_FORBIDDEN.value,
            ok=False,
            details=(f"permanent delete target {dst!r} is forbidden",),
        )

    if dst == src:
        return _record_and_return(
            active_ledger,
            clock=clock,
            clip=clip,
            command=cmd,
            rfc_message_id=norm_id,
            source=src,
            destination=dst,
            status=OutcomeStatus.HELD,
            reason="source_and_destination_match",
            ok=False,
        )

    if (
        not clip.clears_inbox_on_move
        and src == clip.inbox
        and dst != clip.trash_box
        and not (allow_gmail_inbox_archive and cmd == "archive")
    ):
        return _record_and_return(
            active_ledger,
            clock=clock,
            clip=clip,
            command=cmd,
            rfc_message_id=norm_id,
            source=src,
            destination=dst,
            status=OutcomeStatus.HELD,
            reason="gmail_keeps_inbox_label",
            ok=False,
            details=("Gmail INBOX label persists on move/archive from INBOX; held fail-closed",),
            extra={"clears_inbox": False},
        )

    if not clip.category_folders_accept_moves and dst not in {
        clip.inbox,
        clip.archive_box,
        clip.trash_box,
        clip.junk_box,
    }:
        return _record_and_return(
            active_ledger,
            clock=clock,
            clip=clip,
            command=cmd,
            rfc_message_id=norm_id,
            source=src,
            destination=dst,
            status=OutcomeStatus.HELD,
            reason="category_folder_rejects_moves",
            ok=False,
            details=(f"{clip.account_name} category folder {dst!r} rejects moves",),
        )

    if cmd == "delete":
        normalized_trash = dst.removeprefix("[Gmail]/") if clip.account_name == "Google" else dst
        if normalized_trash not in ALLOWED_TRASH_NAMES:
            return _record_and_return(
                active_ledger,
                clock=clock,
                clip=clip,
                command=cmd,
                rfc_message_id=norm_id,
                source=src,
                destination=dst,
                status=OutcomeStatus.HELD,
                reason=DecisionReason.TRASH_MAILBOX_UNCONFIGURED.value,
                ok=False,
            )
    else:
        if dst not in acc_cfg.allowed_filing_destinations:
            return _record_and_return(
                active_ledger,
                clock=clock,
                clip=clip,
                command=cmd,
                rfc_message_id=norm_id,
                source=src,
                destination=dst,
                status=OutcomeStatus.HELD,
                reason=DecisionReason.DESTINATION_NOT_ALLOWED.value,
                ok=False,
            )

    if policy.execution_mode != ExecutionMode.EXECUTE:
        return _record_and_return(
            active_ledger,
            clock=clock,
            clip=clip,
            command=cmd,
            rfc_message_id=norm_id,
            source=src,
            destination=dst,
            status=OutcomeStatus.PLANNED_READ_ONLY,
            reason="read_only_mode",
            ok=False,
            extra={"permanent": False} if cmd == "delete" else None,
        )

    try:
        fresh = adapter.fetch_message_fresh(clip.account_name, src, norm_id)
    except RecheckTimeoutError as exc:
        return _record_and_return(
            active_ledger,
            clock=clock,
            clip=clip,
            command=cmd,
            rfc_message_id=norm_id,
            source=src,
            destination=dst,
            status=OutcomeStatus.RECHECK_TIMEOUT,
            reason="recheck_timeout",
            ok=False,
            details=(str(exc),),
        )
    except (DuplicateMessageIdError, TCCPermissionError, MailStoreError) as exc:
        return _record_and_return(
            active_ledger,
            clock=clock,
            clip=clip,
            command=cmd,
            rfc_message_id=norm_id,
            source=src,
            destination=dst,
            status=OutcomeStatus.ABORTED_DRIFT,
            reason="recheck_error",
            ok=False,
            details=(str(exc),),
        )

    if fresh is None:
        return _record_and_return(
            active_ledger,
            clock=clock,
            clip=clip,
            command=cmd,
            rfc_message_id=norm_id,
            source=src,
            destination=dst,
            status=OutcomeStatus.ABORTED_MISSING,
            reason="missing_at_source",
            ok=False,
        )

    assessment = assess_protection(fresh, unknown_vip_policy=unknown_vip_policy)
    if assessment.is_protected:
        return _record_and_return(
            active_ledger,
            clock=clock,
            clip=clip,
            command=cmd,
            rfc_message_id=norm_id,
            source=src,
            destination=dst,
            status=OutcomeStatus.ABORTED_PROTECTED,
            reason=assessment.reasons[0].value,
            ok=False,
            details=assessment.details,
        )

    try:
        box_cnt, acct_cnt = _count_with_account(adapter, clip.account_name, src, norm_id)
    except VerifyTimeoutError as exc:
        return _record_and_return(
            active_ledger,
            clock=clock,
            clip=clip,
            command=cmd,
            rfc_message_id=norm_id,
            source=src,
            destination=dst,
            status=OutcomeStatus.RECHECK_TIMEOUT,
            reason="pre_move_count_timeout",
            ok=False,
            details=(str(exc),),
        )

    if box_cnt != 1 or (acct_cnt is not None and acct_cnt != 1):
        return _record_and_return(
            active_ledger,
            clock=clock,
            clip=clip,
            command=cmd,
            rfc_message_id=norm_id,
            source=src,
            destination=dst,
            status=OutcomeStatus.ABORTED_DRIFT,
            reason="duplicate_or_missing_message_id",
            ok=False,
        )

    guard_ctx = write_guard() if write_guard is not None else nullcontext()
    phase = "move"
    try:
        with guard_ctx:
            adapter.move_message(clip.account_name, src, dst, norm_id)
            phase = "sync"
            adapter.sync_account(clip.account_name)
            phase = "verify"
            src_after, _ = _count_with_account(adapter, clip.account_name, src, norm_id)
            dst_after, _ = _count_with_account(adapter, clip.account_name, dst, norm_id)
    except (MoveTimeoutError, SyncTimeoutError, VerifyTimeoutError) as exc:
        return _record_and_return(
            active_ledger,
            clock=clock,
            clip=clip,
            command=cmd,
            rfc_message_id=norm_id,
            source=src,
            destination=dst,
            status=OutcomeStatus.UNKNOWN,
            reason=f"{phase}_timeout",
            ok=False,
            details=(str(exc),),
            phase=phase,
        )
    except MailStoreError as exc:
        return _record_and_return(
            active_ledger,
            clock=clock,
            clip=clip,
            command=cmd,
            rfc_message_id=norm_id,
            source=src,
            destination=dst,
            status=OutcomeStatus.HELD,
            reason=f"move_error: {exc}",
            ok=False,
            phase=phase,
        )

    if src_after != 0 or dst_after != 1:
        fail_status = (
            OutcomeStatus.VERIFY_FAILED_NOT_MOVED
            if src_after == 1 and dst_after == 0
            else OutcomeStatus.VERIFY_FAILED_DUPLICATE
            if dst_after > 1 or (src_after >= 1 and dst_after >= 1)
            else OutcomeStatus.VERIFY_FAILED_MISSING
        )
        return _record_and_return(
            active_ledger,
            clock=clock,
            clip=clip,
            command=cmd,
            rfc_message_id=norm_id,
            source=src,
            destination=dst,
            status=fail_status,
            reason="post_sync_verify_failed",
            ok=False,
            phase="verify",
            source_count_after=src_after,
            destination_count_after=dst_after,
        )

    extra_fields: Dict[str, Any] = {
        "clears_inbox": clip.clears_inbox_on_move and src == clip.inbox,
    }
    if cmd == "delete":
        extra_fields["permanent"] = False

    return _record_and_return(
        active_ledger,
        clock=clock,
        clip=clip,
        command=cmd,
        rfc_message_id=norm_id,
        source=src,
        destination=dst,
        status=OutcomeStatus.VERIFIED_MOVED,
        reason=f"{cmd}_verified",
        ok=True,
        phase="verify",
        source_count_after=src_after,
        destination_count_after=dst_after,
        extra=extra_fields,
    )
