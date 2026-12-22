"""Independent per-message eligibility and explicit opt-in policy evaluation.

Invariants enforced here:
1. Protected mail (action, status, flagged, VIP, unverified-VIP, ambiguous, invalid Message-ID)
   is ALWAYS held before any rule is considered.
2. Every message is evaluated independently against explicit opt-in rules.
3. Classifier labels are NEVER used as permission or rule-matching criteria.
4. Confirmed marketing may ONLY target the origin account's normal Trash mailbox
   (never cross-account, never permanent delete).
"""

from __future__ import annotations

from typing import List, Tuple

from .models import (
    AccountConfig,
    DecisionAction,
    DecisionReason,
    FilingDecision,
    FilingRule,
    MailActionType,
    MessageSnapshot,
    OptInPolicy,
)
from .protection import (
    assess_protection,
    extract_sender_address,
    normalize_message_id,
)

FORBIDDEN_DELETE_NAMES = frozenset(
    {"permanent_delete", "permanently_delete", "expunge", "purge", "delete_forever"}
)

_BULK_PRECEDENCE_VALUES = frozenset({"bulk", "list", "junk"})

_ESP_CAMPAIGN_HEADERS = (
    "X-Campaign",
    "X-Campaign-ID",
    "Feedback-ID",
    "X-MC-User",
    "X-Mailgun-Variables",
    "X-SG-EID",
    "X-SES-Outgoing",
)


def is_confirmed_marketing(msg: MessageSnapshot) -> Tuple[bool, Tuple[str, ...]]:
    """Verify deterministic, structural marketing signals on a message."""
    evidence: List[str] = []

    list_unsub = msg.header_value("List-Unsubscribe").strip()
    if not list_unsub:
        return False, ("missing List-Unsubscribe header",)
    evidence.append("List-Unsubscribe present")

    secondary_signals: List[str] = []

    if msg.header_value("List-Unsubscribe-Post").strip():
        secondary_signals.append("List-Unsubscribe-Post present")

    precedence = msg.header_value("Precedence").strip().lower()
    if precedence in _BULK_PRECEDENCE_VALUES:
        secondary_signals.append(f"Precedence={precedence}")

    auto_submitted = msg.header_value("Auto-Submitted").strip().lower()
    if auto_submitted.startswith("auto-generated"):
        secondary_signals.append(f"Auto-Submitted={auto_submitted}")

    for header_name in _ESP_CAMPAIGN_HEADERS:
        if msg.header_value(header_name).strip():
            secondary_signals.append(f"{header_name} present")
            break

    if not secondary_signals:
        return False, ("List-Unsubscribe present without independent bulk/ESP confirmation",)

    evidence.extend(secondary_signals)
    return True, tuple(evidence)


def _rule_has_criteria(rule: FilingRule) -> bool:
    """Fail-closed: a rule with no deterministic criteria can never match."""
    return bool(
        rule.sender_addresses
        or rule.sender_domains
        or rule.list_ids
        or rule.required_headers
        or rule.subject_prefixes
    )


def _rule_matches_message(rule: FilingRule, msg: MessageSnapshot, sender_addr: str) -> bool:
    """Check whether a single message independently satisfies a rule's criteria."""
    if rule.account_id != msg.account_id:
        return False
    if msg.mailbox not in rule.allowed_source_mailboxes:
        return False
    if not _rule_has_criteria(rule):
        return bool(getattr(rule, "match_unprotected", False))

    _, _, sender_domain = sender_addr.partition("@")

    if rule.sender_addresses:
        allowed_senders = {s.strip().lower() for s in rule.sender_addresses}
        if sender_addr not in allowed_senders:
            return False

    if rule.sender_domains:
        allowed_domains = {d.strip().lower() for d in rule.sender_domains}
        if sender_domain not in allowed_domains:
            return False

    if rule.list_ids:
        list_id_val = msg.header_value("List-Id").strip().lower()
        if not list_id_val or not any(
            lid.strip().lower() in list_id_val for lid in rule.list_ids
        ):
            return False

    if rule.required_headers:
        for hdr_name, expected_substr in rule.required_headers:
            actual = msg.header_value(hdr_name).strip().lower()
            if not actual or expected_substr.strip().lower() not in actual:
                return False

    if rule.subject_prefixes:
        subject_lower = (msg.subject or "").strip().lower()
        if not any(subject_lower.startswith(p.lower()) for p in rule.subject_prefixes):
            return False

    if not _rule_has_criteria(rule):
        return bool(getattr(rule, "match_unprotected", False))

    return True


def _hold(
    msg: MessageSnapshot,
    norm_id: str | None,
    reason: DecisionReason,
    details: Tuple[str, ...],
    rule_id: str | None = None,
) -> FilingDecision:
    return FilingDecision(
        rfc_message_id=norm_id,
        origin_account=msg.account_id,
        origin_mailbox=msg.mailbox,
        action=DecisionAction.HOLD,
        reason=reason,
        matched_rule_id=rule_id,
        details=details,
    )


def evaluate_message_eligibility(
    msg: MessageSnapshot,
    policy: OptInPolicy,
) -> FilingDecision:
    """Independently evaluate whether a single message is eligible to move."""
    norm_id = normalize_message_id(msg.rfc_message_id)

    protection = assess_protection(msg)
    if protection.is_protected:
        return _hold(msg, norm_id, reason=protection.reasons[0], details=protection.details)

    account: AccountConfig | None = policy.accounts.get(msg.account_id)
    if account is None or not account.enabled:
        return _hold(
            msg,
            norm_id,
            reason=DecisionReason.ACCOUNT_NOT_OPTED_IN,
            details=(f"account {msg.account_id!r} is not explicitly opted in",),
        )

    if msg.mailbox not in account.allowed_source_mailboxes:
        return _hold(
            msg,
            norm_id,
            reason=DecisionReason.ACCOUNT_NOT_OPTED_IN,
            details=(f"source mailbox {msg.mailbox!r} not in allowed sources",),
        )

    sender_addr = extract_sender_address(msg.sender)
    if sender_addr is None:
        return _hold(
            msg,
            norm_id,
            reason=DecisionReason.PROTECTED_AMBIGUOUS,
            details=("malformed sender address",),
        )

    matched_enabled: List[FilingRule] = []
    matched_disabled: List[FilingRule] = []
    for rule in policy.rules:
        if _rule_matches_message(rule, msg, sender_addr):
            if rule.enabled:
                matched_enabled.append(rule)
            else:
                matched_disabled.append(rule)

    if not matched_enabled:
        if matched_disabled:
            return _hold(
                msg,
                norm_id,
                reason=DecisionReason.RULE_DISABLED,
                rule_id=matched_disabled[0].rule_id,
                details=(f"matched rule {matched_disabled[0].rule_id!r} is disabled",),
            )
        return _hold(
            msg,
            norm_id,
            reason=DecisionReason.NO_MATCHING_RULE,
            details=("no enabled deterministic rule matched this message",),
        )

    distinct_targets = {(r.action, r.destination_mailbox) for r in matched_enabled}
    if len(distinct_targets) > 1:
        rule_ids = ", ".join(r.rule_id for r in matched_enabled)
        return _hold(
            msg,
            norm_id,
            reason=DecisionReason.MULTIPLE_CONFLICTING_RULES,
            details=(f"conflicting enabled rules matched: {rule_ids}",),
        )

    rule = matched_enabled[0]

    if rule.action == MailActionType.FILE:
        if not policy.filing_opt_in:
            return _hold(
                msg,
                norm_id,
                reason=DecisionReason.OPT_IN_DISABLED,
                rule_id=rule.rule_id,
                details=("global filing_opt_in is False",),
            )

        dest = (rule.destination_mailbox or "").strip()
        if not dest or dest == msg.mailbox:
            return _hold(
                msg,
                norm_id,
                reason=DecisionReason.DESTINATION_NOT_ALLOWED,
                rule_id=rule.rule_id,
                details=("invalid or same-as-source destination mailbox",),
            )

        if dest.lower() in FORBIDDEN_DELETE_NAMES:
            return _hold(
                msg,
                norm_id,
                reason=DecisionReason.PERMANENT_DELETE_FORBIDDEN,
                rule_id=rule.rule_id,
                details=(f"permanent delete target {dest!r} is forbidden",),
            )

        if dest not in account.allowed_filing_destinations:
            return _hold(
                msg,
                norm_id,
                reason=DecisionReason.DESTINATION_NOT_ALLOWED,
                rule_id=rule.rule_id,
                details=(f"destination {dest!r} not in account allowed_filing_destinations",),
            )

        return FilingDecision(
            rfc_message_id=norm_id,
            origin_account=msg.account_id,
            origin_mailbox=msg.mailbox,
            action=DecisionAction.MOVE,
            reason=DecisionReason.ELIGIBLE_FILING,
            action_type=MailActionType.FILE,
            target_account=msg.account_id,
            target_mailbox=dest,
            matched_rule_id=rule.rule_id,
            details=(f"independently eligible under filing rule {rule.rule_id!r}",),
        )

    if rule.action == MailActionType.TRASH_MARKETING:
        if not policy.marketing_trash_opt_in:
            return _hold(
                msg,
                norm_id,
                reason=DecisionReason.OPT_IN_DISABLED,
                rule_id=rule.rule_id,
                details=("global marketing_trash_opt_in is False",),
            )

        trash_mailbox = (account.normal_trash_mailbox or "").strip()
        if not trash_mailbox:
            return _hold(
                msg,
                norm_id,
                reason=DecisionReason.TRASH_MAILBOX_UNCONFIGURED,
                rule_id=rule.rule_id,
                details=(f"account {msg.account_id!r} has no configured normal_trash_mailbox",),
            )

        if rule.destination_mailbox is not None:
            requested_dest = rule.destination_mailbox.strip()
            if requested_dest.lower() in FORBIDDEN_DELETE_NAMES:
                return _hold(
                    msg,
                    norm_id,
                    reason=DecisionReason.PERMANENT_DELETE_FORBIDDEN,
                    rule_id=rule.rule_id,
                    details=(f"permanent delete target {requested_dest!r} is forbidden",),
                )
            if requested_dest != trash_mailbox:
                return _hold(
                    msg,
                    norm_id,
                    reason=DecisionReason.DESTINATION_NOT_ALLOWED,
                    rule_id=rule.rule_id,
                    details=(
                        f"marketing trash must target origin normal Trash {trash_mailbox!r}, "
                        f"not {requested_dest!r}",
                    ),
                )

        if trash_mailbox == msg.mailbox:
            return _hold(
                msg,
                norm_id,
                reason=DecisionReason.DESTINATION_NOT_ALLOWED,
                rule_id=rule.rule_id,
                details=("message is already in normal Trash",),
            )

        confirmed, evidence = is_confirmed_marketing(msg)
        if not confirmed:
            return _hold(
                msg,
                norm_id,
                reason=DecisionReason.MARKETING_UNCONFIRMED,
                rule_id=rule.rule_id,
                details=evidence,
            )

        return FilingDecision(
            rfc_message_id=norm_id,
            origin_account=msg.account_id,
            origin_mailbox=msg.mailbox,
            action=DecisionAction.MOVE,
            reason=DecisionReason.ELIGIBLE_CONFIRMED_MARKETING_TRASH,
            action_type=MailActionType.TRASH_MARKETING,
            target_account=msg.account_id,
            target_mailbox=trash_mailbox,
            matched_rule_id=rule.rule_id,
            details=(
                f"confirmed marketing under rule {rule.rule_id!r} -> origin normal Trash",
                *evidence,
            ),
        )

    return _hold(
        msg,
        norm_id,
        reason=DecisionReason.PROTECTED_AMBIGUOUS,
        rule_id=rule.rule_id,
        details=(f"unsupported action type: {rule.action!r}",),
    )
