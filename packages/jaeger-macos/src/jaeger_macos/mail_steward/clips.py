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


from .clips_catalog import (
    ACCOUNT_TO_PROVIDER,
    PROVIDER_CLIPS,
    ProviderClip,
    _count_with_account,
    _record_and_return,
    _utc_now_iso,
    get_provider_clip,
    resolve_canonical_source_mailbox,
)

__all__ = [
    "ACCOUNT_TO_PROVIDER",
    "PROVIDER_CLIPS",
    "ProviderClip",
    "execute_clip_command",
    "get_provider_clip",
    "resolve_canonical_source_mailbox",
]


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
