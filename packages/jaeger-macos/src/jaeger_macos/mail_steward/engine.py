"""Safe Mail Steward orchestrator enforcing all 7 safety gates and read-only reconciliation."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable, List, Optional, Sequence, Tuple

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
    DecisionAction,
    DecisionReason,
    ExecutionMode,
    ExecutionRecord,
    MessageSnapshot,
    OptInPolicy,
    OutcomeStatus,
    ReconciliationResult,
)
from .policy import evaluate_message_eligibility
from .protection import assess_protection, normalize_message_id


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class MailSteward:
    """Fail-closed Mail Steward execution engine."""

    def __init__(
        self,
        policy: OptInPolicy,
        adapter: MailStoreAdapter,
        ledger: Optional[LedgerStore] = None,
        clock: Callable[[], str] = _utc_now_iso,
    ) -> None:
        self.policy = policy
        self.adapter = adapter
        self.ledger: LedgerStore = ledger if ledger is not None else MemoryLedger()
        self._clock = clock

    def _count_with_account(
        self,
        account_id: str,
        mailbox: str,
        rfc_message_id: str,
    ) -> Tuple[int, Optional[int]]:
        with_acct = getattr(self.adapter, "count_by_message_id_with_account", None)
        if callable(with_acct):
            box_count, acct_count = with_acct(account_id, mailbox, rfc_message_id)
            return box_count, acct_count
        return self.adapter.count_by_message_id(account_id, mailbox, rfc_message_id), None

    def process_messages(
        self,
        messages: Sequence[MessageSnapshot],
        *,
        max_actions: Optional[int] = None,
    ) -> List[ExecutionRecord]:
        """Evaluate and (if opted in) execute moves independently per message."""
        records: List[ExecutionRecord] = []
        actions_taken = 0
        for msg in messages:
            if (
                max_actions is not None
                and self.policy.execution_mode == ExecutionMode.EXECUTE
                and actions_taken >= max_actions
            ):
                norm_id = normalize_message_id(msg.rfc_message_id)
                rec = ExecutionRecord(
                    timestamp_utc=self._clock(),
                    rfc_message_id=norm_id if norm_id is not None else (msg.rfc_message_id or "<missing>"),
                    origin_account=msg.account_id,
                    origin_mailbox=msg.mailbox,
                    target_account=None,
                    target_mailbox=None,
                    status=OutcomeStatus.HELD,
                    reason="max_actions_per_run_reached",
                    details=("per-run action cap reached; remaining messages held",),
                )
                self.ledger.append(rec)
                records.append(rec)
                continue

            rec = self.process_message(msg)
            records.append(rec)
            if rec.status in (
                OutcomeStatus.VERIFIED_MOVED,
                OutcomeStatus.UNKNOWN,
                OutcomeStatus.VERIFY_FAILED_DUPLICATE,
                OutcomeStatus.VERIFY_FAILED_MISSING,
                OutcomeStatus.VERIFY_FAILED_NOT_MOVED,
            ):
                actions_taken += 1
        return records

    def process_message(self, msg: MessageSnapshot) -> ExecutionRecord:  # health: allow JH007 -- Mail Steward fail-closed gate pipeline; helper extraction tracked in docs/ROADMAP.md
        """Process a single message with all safety gates enforced."""
        norm_id = normalize_message_id(msg.rfc_message_id)
        ledger_id = norm_id if norm_id is not None else (msg.rfc_message_id or "<missing>")

        # Gate 1: Never blind-retry a message with an unresolved UNKNOWN timeout.
        if norm_id is not None and self.ledger.has_unresolved_unknown(norm_id):
            record = ExecutionRecord(
                timestamp_utc=self._clock(),
                rfc_message_id=norm_id,
                origin_account=msg.account_id,
                origin_mailbox=msg.mailbox,
                target_account=None,
                target_mailbox=None,
                status=OutcomeStatus.HELD_PRIOR_UNKNOWN,
                reason=DecisionReason.PRIOR_UNKNOWN_TIMEOUT.value,
                details=("prior timeout recorded UNKNOWN; reconcile read-only before any retry",),
            )
            self.ledger.append(record)
            return record

        # Gate 2: Independent per-message eligibility & protection evaluation.
        decision = evaluate_message_eligibility(msg, self.policy)
        if decision.action == DecisionAction.HOLD:
            record = ExecutionRecord(
                timestamp_utc=self._clock(),
                rfc_message_id=ledger_id,
                origin_account=msg.account_id,
                origin_mailbox=msg.mailbox,
                target_account=None,
                target_mailbox=None,
                status=OutcomeStatus.HELD,
                reason=decision.reason.value,
                rule_id=decision.matched_rule_id,
                details=decision.details,
            )
            self.ledger.append(record)
            return record

        assert decision.rfc_message_id is not None
        assert decision.target_account == msg.account_id
        assert decision.target_mailbox is not None

        # Gate 3: Read-only mode never mutates mail.
        if self.policy.execution_mode != ExecutionMode.EXECUTE:
            record = ExecutionRecord(
                timestamp_utc=self._clock(),
                rfc_message_id=decision.rfc_message_id,
                origin_account=msg.account_id,
                origin_mailbox=msg.mailbox,
                target_account=decision.target_account,
                target_mailbox=decision.target_mailbox,
                status=OutcomeStatus.PLANNED_READ_ONLY,
                reason=decision.reason.value,
                rule_id=decision.matched_rule_id,
                details=decision.details,
            )
            self.ledger.append(record)
            return record

        # Gate 4: Fresh live pre-move recheck right before moving.
        try:
            fresh_msg = self.adapter.fetch_message_fresh(
                msg.account_id,
                msg.mailbox,
                decision.rfc_message_id,
            )
        except RecheckTimeoutError as exc:
            record = ExecutionRecord(
                timestamp_utc=self._clock(),
                rfc_message_id=decision.rfc_message_id,
                origin_account=msg.account_id,
                origin_mailbox=msg.mailbox,
                target_account=decision.target_account,
                target_mailbox=decision.target_mailbox,
                status=OutcomeStatus.RECHECK_TIMEOUT,
                reason="recheck_timeout",
                rule_id=decision.matched_rule_id,
                phase="recheck",
                details=(str(exc) or "fresh pre-move recheck timed out; move not attempted",),
            )
            self.ledger.append(record)
            return record
        except DuplicateMessageIdError as exc:
            record = ExecutionRecord(
                timestamp_utc=self._clock(),
                rfc_message_id=decision.rfc_message_id,
                origin_account=msg.account_id,
                origin_mailbox=msg.mailbox,
                target_account=decision.target_account,
                target_mailbox=decision.target_mailbox,
                status=OutcomeStatus.ABORTED_DRIFT,
                reason="duplicate_message_id",
                rule_id=decision.matched_rule_id,
                phase="recheck",
                details=(str(exc) or "duplicate RFC Message-ID detected at recheck; move not attempted",),
            )
            self.ledger.append(record)
            return record
        except TCCPermissionError as exc:
            record = ExecutionRecord(
                timestamp_utc=self._clock(),
                rfc_message_id=decision.rfc_message_id,
                origin_account=msg.account_id,
                origin_mailbox=msg.mailbox,
                target_account=decision.target_account,
                target_mailbox=decision.target_mailbox,
                status=OutcomeStatus.HELD,
                reason="tcc_permission_denied",
                rule_id=decision.matched_rule_id,
                phase="recheck",
                details=(str(exc) or "TCC permission denied at recheck; move not attempted",),
            )
            self.ledger.append(record)
            return record
        except MailStoreError as exc:
            record = ExecutionRecord(
                timestamp_utc=self._clock(),
                rfc_message_id=decision.rfc_message_id,
                origin_account=msg.account_id,
                origin_mailbox=msg.mailbox,
                target_account=decision.target_account,
                target_mailbox=decision.target_mailbox,
                status=OutcomeStatus.ABORTED_DRIFT,
                reason="recheck_error",
                rule_id=decision.matched_rule_id,
                phase="recheck",
                details=(str(exc) or "fresh pre-move recheck failed; move not attempted",),
            )
            self.ledger.append(record)
            return record

        if fresh_msg is None:
            record = ExecutionRecord(
                timestamp_utc=self._clock(),
                rfc_message_id=decision.rfc_message_id,
                origin_account=msg.account_id,
                origin_mailbox=msg.mailbox,
                target_account=decision.target_account,
                target_mailbox=decision.target_mailbox,
                status=OutcomeStatus.ABORTED_MISSING,
                reason="message_missing_at_recheck",
                rule_id=decision.matched_rule_id,
                phase="recheck",
                details=("message no longer present in source mailbox at fresh recheck",),
            )
            self.ledger.append(record)
            return record

        fresh_protection = assess_protection(fresh_msg)
        if fresh_protection.is_protected:
            record = ExecutionRecord(
                timestamp_utc=self._clock(),
                rfc_message_id=decision.rfc_message_id,
                origin_account=msg.account_id,
                origin_mailbox=msg.mailbox,
                target_account=decision.target_account,
                target_mailbox=decision.target_mailbox,
                status=OutcomeStatus.ABORTED_PROTECTED,
                reason=fresh_protection.reasons[0].value,
                rule_id=decision.matched_rule_id,
                phase="recheck",
                details=("message became protected before move", *fresh_protection.details),
            )
            self.ledger.append(record)
            return record

        fresh_decision = evaluate_message_eligibility(fresh_msg, self.policy)
        if (
            fresh_decision.action != DecisionAction.MOVE
            or fresh_decision.target_account != decision.target_account
            or fresh_decision.target_mailbox != decision.target_mailbox
            or fresh_decision.rfc_message_id != decision.rfc_message_id
        ):
            record = ExecutionRecord(
                timestamp_utc=self._clock(),
                rfc_message_id=decision.rfc_message_id,
                origin_account=msg.account_id,
                origin_mailbox=msg.mailbox,
                target_account=decision.target_account,
                target_mailbox=decision.target_mailbox,
                status=OutcomeStatus.ABORTED_DRIFT,
                reason=fresh_decision.reason.value,
                rule_id=decision.matched_rule_id,
                phase="recheck",
                details=("eligibility or target drifted at fresh recheck", *fresh_decision.details),
            )
            self.ledger.append(record)
            return record

        # Gate 5: Single-attempt same-account move. Any timeout or ambiguous error -> UNKNOWN, never retry.
        try:
            self.adapter.move_message(
                msg.account_id,
                msg.mailbox,
                decision.target_mailbox,
                decision.rfc_message_id,
            )
        except MoveTimeoutError as exc:
            record = ExecutionRecord(
                timestamp_utc=self._clock(),
                rfc_message_id=decision.rfc_message_id,
                origin_account=msg.account_id,
                origin_mailbox=msg.mailbox,
                target_account=decision.target_account,
                target_mailbox=decision.target_mailbox,
                status=OutcomeStatus.UNKNOWN,
                reason="move_timeout",
                rule_id=decision.matched_rule_id,
                phase="move",
                details=(str(exc) or "move timed out; outcome unknown, do not blind retry",),
            )
            self.ledger.append(record)
            return record
        except MailStoreError as exc:
            reason = (
                "tcc_permission_denied"
                if isinstance(exc, TCCPermissionError)
                else ("duplicate_message_id" if isinstance(exc, DuplicateMessageIdError) else "move_error")
            )
            record = ExecutionRecord(
                timestamp_utc=self._clock(),
                rfc_message_id=decision.rfc_message_id,
                origin_account=msg.account_id,
                origin_mailbox=msg.mailbox,
                target_account=decision.target_account,
                target_mailbox=decision.target_mailbox,
                status=OutcomeStatus.UNKNOWN,
                reason=reason,
                rule_id=decision.matched_rule_id,
                phase="move",
                details=(str(exc) or "move failed with ambiguous outcome; do not blind retry",),
            )
            self.ledger.append(record)
            return record

        # Gate 6: Post-sync barrier. Any timeout or error -> UNKNOWN, never blind retry.
        try:
            self.adapter.sync_account(msg.account_id)
        except SyncTimeoutError as exc:
            record = ExecutionRecord(
                timestamp_utc=self._clock(),
                rfc_message_id=decision.rfc_message_id,
                origin_account=msg.account_id,
                origin_mailbox=msg.mailbox,
                target_account=decision.target_account,
                target_mailbox=decision.target_mailbox,
                status=OutcomeStatus.UNKNOWN,
                reason="sync_timeout",
                rule_id=decision.matched_rule_id,
                phase="sync",
                details=(str(exc) or "post-move sync timed out; outcome unknown",),
            )
            self.ledger.append(record)
            return record
        except MailStoreError as exc:
            record = ExecutionRecord(
                timestamp_utc=self._clock(),
                rfc_message_id=decision.rfc_message_id,
                origin_account=msg.account_id,
                origin_mailbox=msg.mailbox,
                target_account=decision.target_account,
                target_mailbox=decision.target_mailbox,
                status=OutcomeStatus.UNKNOWN,
                reason="sync_error",
                rule_id=decision.matched_rule_id,
                phase="sync",
                details=(str(exc) or "post-move sync failed; outcome unknown, do not blind retry",),
            )
            self.ledger.append(record)
            return record

        # Gate 7: Post-sync RFC Message-ID source absence AND exact destination presence (== 1).
        try:
            source_count, source_acct_count = self._count_with_account(
                msg.account_id,
                msg.mailbox,
                decision.rfc_message_id,
            )
            dest_count, dest_acct_count = self._count_with_account(
                decision.target_account,
                decision.target_mailbox,
                decision.rfc_message_id,
            )
        except VerifyTimeoutError as exc:
            record = ExecutionRecord(
                timestamp_utc=self._clock(),
                rfc_message_id=decision.rfc_message_id,
                origin_account=msg.account_id,
                origin_mailbox=msg.mailbox,
                target_account=decision.target_account,
                target_mailbox=decision.target_mailbox,
                status=OutcomeStatus.UNKNOWN,
                reason="verify_timeout",
                rule_id=decision.matched_rule_id,
                phase="verify",
                details=(str(exc) or "post-sync verification timed out; outcome unknown",),
            )
            self.ledger.append(record)
            return record
        except MailStoreError as exc:
            record = ExecutionRecord(
                timestamp_utc=self._clock(),
                rfc_message_id=decision.rfc_message_id,
                origin_account=msg.account_id,
                origin_mailbox=msg.mailbox,
                target_account=decision.target_account,
                target_mailbox=decision.target_mailbox,
                status=OutcomeStatus.UNKNOWN,
                reason="verify_error",
                rule_id=decision.matched_rule_id,
                phase="verify",
                details=(str(exc) or "post-sync verification failed; outcome unknown, do not blind retry",),
            )
            self.ledger.append(record)
            return record

        acct_counts = [c for c in (source_acct_count, dest_acct_count) if c is not None]
        account_count = max(acct_counts) if acct_counts else None

        if (
            dest_count > 1
            or (source_count > 0 and dest_count >= 1)
            or (account_count is not None and account_count > 1)
        ):
            status = OutcomeStatus.VERIFY_FAILED_DUPLICATE
            reason = "verify_failed_duplicate"
            details = ("post-sync verification shows duplicate RFC Message-ID across account mailboxes",)
        elif source_count == 0 and dest_count == 1:
            status = OutcomeStatus.VERIFIED_MOVED
            reason = decision.reason.value
            details = ("verified post-sync source absence and unique destination presence",)
        elif source_count > 0 and dest_count == 0:
            status = OutcomeStatus.VERIFY_FAILED_NOT_MOVED
            reason = "verify_failed_not_moved"
            details = ("post-sync verification shows message still in source and absent from destination",)
        else:
            status = OutcomeStatus.VERIFY_FAILED_MISSING
            reason = "verify_failed_missing"
            details = ("post-sync verification shows message absent from both source and destination",)

        record = ExecutionRecord(
            timestamp_utc=self._clock(),
            rfc_message_id=decision.rfc_message_id,
            origin_account=msg.account_id,
            origin_mailbox=msg.mailbox,
            target_account=decision.target_account,
            target_mailbox=decision.target_mailbox,
            status=status,
            reason=reason,
            rule_id=decision.matched_rule_id,
            phase="verify",
            source_count_after=source_count,
            destination_count_after=dest_count,
            details=details,
        )
        self.ledger.append(record)
        return record

    def reconcile_unknown(self, rfc_message_id: str) -> ReconciliationResult:
        """Read-only reconciliation for a message whose latest status is UNKNOWN."""
        norm_id = normalize_message_id(rfc_message_id)
        if norm_id is None:
            raise ValueError(f"Invalid RFC Message-ID: {rfc_message_id!r}")

        latest = self.ledger.latest_for_message(norm_id)
        if latest is None or latest.status != OutcomeStatus.UNKNOWN:
            raise ValueError(f"No unresolved UNKNOWN record for {norm_id}")
        if latest.target_account is None or latest.target_mailbox is None:
            raise ValueError(f"UNKNOWN record for {norm_id} lacks target metadata")

        self.adapter.sync_account(latest.origin_account)
        source_count, source_acct_count = self._count_with_account(
            latest.origin_account,
            latest.origin_mailbox,
            norm_id,
        )
        dest_count, dest_acct_count = self._count_with_account(
            latest.target_account,
            latest.target_mailbox,
            norm_id,
        )
        acct_counts = [c for c in (source_acct_count, dest_acct_count) if c is not None]
        account_count = max(acct_counts) if acct_counts else None

        if (
            dest_count > 1
            or (source_count > 0 and dest_count >= 1)
            or (account_count is not None and account_count > 1)
        ):
            status = OutcomeStatus.RECONCILED_DUPLICATE
            details = "reconciled: duplicate RFC Message-ID across account mailboxes"
        elif source_count == 0 and dest_count == 1:
            status = OutcomeStatus.RECONCILED_MOVED
            details = "reconciled: absent from source and uniquely present in destination"
        elif source_count > 0 and dest_count == 0:
            status = OutcomeStatus.RECONCILED_STILL_AT_SOURCE
            details = "reconciled: still present in source and absent from destination"
        else:
            status = OutcomeStatus.RECONCILED_MISSING
            details = "reconciled: absent from both source and destination"

        record = ExecutionRecord(
            timestamp_utc=self._clock(),
            rfc_message_id=norm_id,
            origin_account=latest.origin_account,
            origin_mailbox=latest.origin_mailbox,
            target_account=latest.target_account,
            target_mailbox=latest.target_mailbox,
            status=status,
            reason="reconciliation",
            rule_id=latest.rule_id,
            phase="reconcile",
            source_count_after=source_count,
            destination_count_after=dest_count,
            details=(details,),
        )
        self.ledger.append(record)

        return ReconciliationResult(
            rfc_message_id=norm_id,
            origin_account=latest.origin_account,
            origin_mailbox=latest.origin_mailbox,
            target_account=latest.target_account,
            target_mailbox=latest.target_mailbox,
            status=status,
            source_count=source_count,
            destination_count=dest_count,
            details=details,
        )
