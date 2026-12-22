"""Core immutable data models and enums for Jaeger Mail Steward."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, FrozenSet, Optional, Tuple


class ExecutionMode(str, Enum):
    """Top-level execution mode. Always defaults to READ_ONLY."""

    READ_ONLY = "read_only"
    EXECUTE = "execute"


class MailActionType(str, Enum):
    """Permitted filing action types when explicitly opted in."""

    FILE = "file"
    TRASH_MARKETING = "trash_marketing"


class DecisionAction(str, Enum):
    """Per-message decision produced by policy evaluation."""

    HOLD = "hold"
    MOVE = "move"


class DecisionReason(str, Enum):
    """Structured reason codes for every HOLD or MOVE decision."""

    OPT_IN_DISABLED = "opt_in_disabled"
    ACCOUNT_NOT_OPTED_IN = "account_not_opted_in"
    NO_MATCHING_RULE = "no_matching_rule"
    RULE_DISABLED = "rule_disabled"
    DESTINATION_NOT_ALLOWED = "destination_not_allowed"
    TRASH_MAILBOX_UNCONFIGURED = "trash_mailbox_unconfigured"
    CROSS_ACCOUNT_FORBIDDEN = "cross_account_forbidden"
    PERMANENT_DELETE_FORBIDDEN = "permanent_delete_forbidden"

    PROTECTED_FLAGGED = "protected_flagged"
    PROTECTED_ACTION = "protected_action"
    PROTECTED_STATUS = "protected_status"
    PROTECTED_AMBIGUOUS = "protected_ambiguous"
    MISSING_OR_INVALID_MESSAGE_ID = "missing_or_invalid_message_id"
    MULTIPLE_CONFLICTING_RULES = "multiple_conflicting_rules"
    MARKETING_UNCONFIRMED = "marketing_unconfirmed"
    CLASSIFIER_PROTECTIVE_VETO = "classifier_protective_veto"

    PRIOR_UNKNOWN_TIMEOUT = "prior_unknown_timeout"

    ELIGIBLE_FILING = "eligible_filing"
    ELIGIBLE_CONFIRMED_MARKETING_TRASH = "eligible_confirmed_marketing_trash"


class OutcomeStatus(str, Enum):
    """Durable execution outcome recorded in the steward ledger."""

    PLANNED_READ_ONLY = "planned_read_only"
    HELD = "held"
    HELD_PRIOR_UNKNOWN = "held_prior_unknown"
    ABORTED_DRIFT = "aborted_drift"
    ABORTED_PROTECTED = "aborted_protected"
    ABORTED_MISSING = "aborted_missing"
    RECHECK_TIMEOUT = "recheck_timeout"
    VERIFIED_MOVED = "verified_moved"
    VERIFY_FAILED_NOT_MOVED = "verify_failed_not_moved"
    VERIFY_FAILED_DUPLICATE = "verify_failed_duplicate"
    VERIFY_FAILED_MISSING = "verify_failed_missing"
    UNKNOWN = "unknown"
    RECONCILED_MOVED = "reconciled_moved"
    RECONCILED_STILL_AT_SOURCE = "reconciled_still_at_source"
    RECONCILED_DUPLICATE = "reconciled_duplicate"
    RECONCILED_MISSING = "reconciled_missing"


@dataclass(frozen=True)
class ClassifierHint:
    """Advisory-only classifier output.

    SECURITY INVARIANT: A ClassifierHint can NEVER grant permission to move or
    trash a message. It may only act as a fail-closed protective veto (forcing
    HOLD when it indicates action/status/ambiguity/uncertainty).
    """

    label: str
    confidence: float = 0.0
    source: str = "classifier"
    suggests_action: bool = False
    suggests_status: bool = False
    is_ambiguous: bool = False


@dataclass(frozen=True)
class MessageSnapshot:
    """Point-in-time snapshot of a single message in a specific account/mailbox."""

    rfc_message_id: str
    account_id: str
    mailbox: str
    sender: str
    subject: str
    headers: Dict[str, str] = field(default_factory=dict)
    body_preview: str = ""
    is_flagged: bool = False
    is_unread: bool = True
    is_vip: Optional[bool] = None
    has_attachments: bool = False
    in_reply_to: Optional[str] = None
    references: Tuple[str, ...] = ()
    classifier_hint: Optional[ClassifierHint] = None

    def header_value(self, name: str) -> str:
        """Case-insensitive header lookup."""
        target = name.lower()
        for key, value in self.headers.items():
            if key.lower() == target:
                return value
        return ""


@dataclass(frozen=True)
class AccountConfig:
    """Explicit per-account configuration.

    `normal_trash_mailbox` must be explicitly configured for confirmed marketing
    trash moves. Cross-account moves are always forbidden.
    """

    account_id: str
    enabled: bool = False
    normal_trash_mailbox: Optional[str] = None
    allowed_source_mailboxes: FrozenSet[str] = field(
        default_factory=lambda: frozenset({"INBOX"})
    )
    allowed_filing_destinations: FrozenSet[str] = field(default_factory=frozenset)


@dataclass(frozen=True)
class FilingRule:
    """Explicit opt-in rule for independently eligible filing or marketing trash.

    Every rule is evaluated independently per message against deterministic
    message attributes (sender, domain, List-Id, headers). Rules NEVER accept
    classifier labels as match criteria.
    """

    rule_id: str
    account_id: str
    action: MailActionType
    destination_mailbox: Optional[str] = None
    enabled: bool = False
    category: str = ""
    allowed_source_mailboxes: FrozenSet[str] = field(
        default_factory=lambda: frozenset({"INBOX"})
    )
    sender_addresses: FrozenSet[str] = field(default_factory=frozenset)
    sender_domains: FrozenSet[str] = field(default_factory=frozenset)
    list_ids: FrozenSet[str] = field(default_factory=frozenset)
    required_headers: Tuple[Tuple[str, str], ...] = ()
    subject_prefixes: Tuple[str, ...] = ()
    match_unprotected: bool = False


@dataclass(frozen=True)
class OptInPolicy:
    """Top-level explicit opt-in configuration.

    Safe-by-default: execution_mode defaults to READ_ONLY, filing and marketing
    trash are both disabled unless explicitly opted in.
    """

    execution_mode: ExecutionMode = ExecutionMode.READ_ONLY
    filing_opt_in: bool = False
    marketing_trash_opt_in: bool = False
    accounts: Dict[str, AccountConfig] = field(default_factory=dict)
    rules: Tuple[FilingRule, ...] = ()


@dataclass(frozen=True)
class ProtectionAssessment:
    """Result of protected-mail screening for a single message."""

    is_protected: bool
    reasons: Tuple[DecisionReason, ...] = ()
    details: Tuple[str, ...] = ()


@dataclass(frozen=True)
class FilingDecision:
    """Independent per-message eligibility decision."""

    rfc_message_id: Optional[str]
    origin_account: str
    origin_mailbox: str
    action: DecisionAction
    reason: DecisionReason
    action_type: Optional[MailActionType] = None
    target_account: Optional[str] = None
    target_mailbox: Optional[str] = None
    matched_rule_id: Optional[str] = None
    details: Tuple[str, ...] = ()


@dataclass(frozen=True)
class ExecutionRecord:
    """Immutable audit record stored in the ledger for every evaluated message."""

    timestamp_utc: str
    rfc_message_id: str
    origin_account: str
    origin_mailbox: str
    target_account: Optional[str]
    target_mailbox: Optional[str]
    status: OutcomeStatus
    reason: str
    rule_id: Optional[str] = None
    phase: Optional[str] = None
    source_count_after: Optional[int] = None
    destination_count_after: Optional[int] = None
    details: Tuple[str, ...] = ()


@dataclass(frozen=True)
class ReconciliationResult:
    """Read-only reconciliation outcome for a prior UNKNOWN record."""

    rfc_message_id: str
    origin_account: str
    origin_mailbox: str
    target_account: str
    target_mailbox: str
    status: OutcomeStatus
    source_count: int
    destination_count: int
    details: str
