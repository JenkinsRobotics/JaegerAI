"""Protected-mail detection and RFC 5322 Message-ID validation.

Fail-closed design:
- Action, status, flagged, VIP, unverified-VIP, and ambiguous messages are ALWAYS held.
- Messages without a valid RFC Message-ID are ALWAYS held.
- Classifier hints are strictly asymmetric: they may VETO (force HOLD) when they
  indicate action/status/ambiguity, and can NEVER grant permission to move.
"""

from __future__ import annotations

import re
from email.utils import parseaddr
from typing import List, Optional, Tuple

from .models import (
    DecisionReason,
    MessageSnapshot,
    ProtectionAssessment,
)

_MSG_ID_RE = re.compile(r"^<([^\s<>@]+)@([^\s<>@]+)>$")

_ACTION_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = tuple(
    (name, re.compile(pattern, re.IGNORECASE))
    for name, pattern in (
        ("action_required", r"\baction\s+required\b"),
        ("urgent", r"\burgent\b"),
        ("verify_account", r"\bverify\s+your\b|\bverification\s+code\b"),
        ("otp_2fa", r"\bone[- ]time\s+(?:passcode|password|code)\b|\botp\b|\b2fa\b|\bsecurity\s+code\b"),
        ("security_alert", r"\bsecurity\s+alert\b|\bsuspicious\s+(?:activity|sign[- ]?in)\b|\bfraud\s+alert\b"),
        ("password_reset", r"\bpassword\s+reset\b|\breset\s+your\s+password\b"),
        ("payment_due", r"\bpayment\s+due\b|\binvoice\s+due\b|\boverdue\b|\bpast\s+due\b|\bbill\s+due\b"),
        ("signature_required", r"\bsignature\s+required\b|\bplease\s+sign\b|\bdocusign\b"),
        ("response_requested", r"\bplease\s+(?:review|respond|reply|confirm)\b|\brsvp\b"),
        ("deadline", r"\bdeadline\b|\baccount\s+suspended\b|\bexpir(?:es|ing)\s+(?:today|soon)\b"),
        ("legal_tax_medical", r"\blegal\s+notice\b|\bsubpoena\b|\btax\s+(?:document|form|statement)\b|\bw-2\b|\b1099\b|\bmedical\b|\bappointment\b"),
    )
)

_STATUS_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = tuple(
    (name, re.compile(pattern, re.IGNORECASE))
    for name, pattern in (
        ("order_confirmation", r"\border\s+(?:confirmation|confirmed|#|number)\b"),
        ("receipt", r"\breceipt\b|\bpayment\s+(?:received|confirmed)\b|\brefund\s+(?:processed|issued)\b"),
        ("shipping_delivery", r"\bshipping\s+confirmation\b|\bhas\s+shipped\b|\bout\s+for\s+delivery\b|\bpackage\s+delivered\b|\btracking\s+(?:number|#)\b"),
        ("travel_itinerary", r"\bflight\b|\bitinerary\b|\bboarding\s+pass\b|\breservation\s+confirmed\b|\bbooking\s+confirmation\b"),
        ("financial_statement", r"\bstatement\s+(?:is\s+)?ready\b|\bmonthly\s+statement\b|\bdirect\s+deposit\b|\bwire\s+transfer\b"),
        ("support_ticket", r"\bsupport\s+ticket\b|\bticket\s*#\d+\b|\bcase\s*#\d+\b|\bincident\s+(?:report|update)\b"),
        ("status_update", r"\bstatus\s+update\b|\baccount\s+update\b|\bsubscription\s+renewed\b"),
    )
)

_CLASSIFIER_ACTION_LABELS = frozenset(
    {"action", "action_required", "urgent", "security", "reply_needed", "personal"}
)
_CLASSIFIER_STATUS_LABELS = frozenset(
    {"status", "transactional", "receipt", "shipping", "order", "financial", "travel"}
)
_CLASSIFIER_AMBIGUOUS_LABELS = frozenset(
    {"ambiguous", "uncertain", "unknown", "mixed", "needs_review", "review"}
)


def normalize_message_id(raw_message_id: Optional[str]) -> Optional[str]:
    """Validate and normalize an RFC 5322 Message-ID."""
    if not raw_message_id or not isinstance(raw_message_id, str):
        return None
    cleaned = raw_message_id.strip()
    match = _MSG_ID_RE.match(cleaned)
    if not match:
        return None
    local_part, domain_part = match.group(1), match.group(2)
    return f"<{local_part}@{domain_part.lower()}>"


def extract_sender_address(sender: str) -> Optional[str]:
    """Extract and lowercase a valid email address from a From header."""
    if not sender or not isinstance(sender, str):
        return None
    _, addr = parseaddr(sender)
    addr = addr.strip().lower()
    if not addr or "@" not in addr:
        return None
    local, _, domain = addr.partition("@")
    if not local or not domain or "." not in domain or " " in addr:
        return None
    return addr


def assess_protection(
    msg: MessageSnapshot,
    *,
    unknown_vip_policy: str = "hold",
) -> ProtectionAssessment:
    """Evaluate fail-closed protection. unknown_vip_policy: hold | proceed.

    proceed skips only is_vip is None (explicit owner action). VIP True still holds.
    Unknown is never treated as False.
    """
    reasons: List[DecisionReason] = []
    details: List[str] = []
    vip_policy = str(unknown_vip_policy or "hold").strip().lower()

    if normalize_message_id(msg.rfc_message_id) is None:
        reasons.append(DecisionReason.MISSING_OR_INVALID_MESSAGE_ID)
        details.append("missing or invalid RFC Message-ID")

    if msg.is_flagged:
        reasons.append(DecisionReason.PROTECTED_FLAGGED)
        details.append("message is flagged")
    if msg.is_vip is True:
        if DecisionReason.PROTECTED_FLAGGED not in reasons:
            reasons.append(DecisionReason.PROTECTED_FLAGGED)
        details.append("sender is marked VIP")
    elif msg.is_vip is None:
        if vip_policy == "proceed":
            details.append("VIP unknown; owner proceed (not treated as false)")
        else:
            if DecisionReason.PROTECTED_AMBIGUOUS not in reasons:
                reasons.append(DecisionReason.PROTECTED_AMBIGUOUS)
            details.append("VIP status missing or unverified")

    subject_stripped = (msg.subject or "").strip()
    if msg.in_reply_to or msg.references or re.match(r"^(?:re|fwd?)\s*:", subject_stripped, re.IGNORECASE):
        reasons.append(DecisionReason.PROTECTED_ACTION)
        details.append("message is part of a reply or forwarded thread")

    content_type = msg.header_value("Content-Type").lower()
    if "text/calendar" in content_type:
        if DecisionReason.PROTECTED_ACTION not in reasons:
            reasons.append(DecisionReason.PROTECTED_ACTION)
        details.append("calendar invite content-type")

    searchable_text = f"{msg.subject or ''}\n{msg.body_preview or ''}"
    for name, pattern in _ACTION_PATTERNS:
        if pattern.search(searchable_text):
            if DecisionReason.PROTECTED_ACTION not in reasons:
                reasons.append(DecisionReason.PROTECTED_ACTION)
            details.append(f"action indicator matched: {name}")

    for name, pattern in _STATUS_PATTERNS:
        if pattern.search(searchable_text):
            if DecisionReason.PROTECTED_STATUS not in reasons:
                reasons.append(DecisionReason.PROTECTED_STATUS)
            details.append(f"status indicator matched: {name}")

    if extract_sender_address(msg.sender) is None:
        reasons.append(DecisionReason.PROTECTED_AMBIGUOUS)
        details.append("missing or malformed sender address")

    if not subject_stripped and not msg.headers:
        if DecisionReason.PROTECTED_AMBIGUOUS not in reasons:
            reasons.append(DecisionReason.PROTECTED_AMBIGUOUS)
        details.append("empty subject and headers (ambiguous)")

    if msg.classifier_hint is not None:
        hint = msg.classifier_hint
        label_norm = (hint.label or "").strip().lower()
        if hint.suggests_action or label_norm in _CLASSIFIER_ACTION_LABELS:
            reasons.append(DecisionReason.CLASSIFIER_PROTECTIVE_VETO)
            details.append(f"classifier protective veto (action): {hint.label}")
        elif hint.suggests_status or label_norm in _CLASSIFIER_STATUS_LABELS:
            reasons.append(DecisionReason.CLASSIFIER_PROTECTIVE_VETO)
            details.append(f"classifier protective veto (status): {hint.label}")
        elif hint.is_ambiguous or label_norm in _CLASSIFIER_AMBIGUOUS_LABELS:
            reasons.append(DecisionReason.CLASSIFIER_PROTECTIVE_VETO)
            details.append(f"classifier protective veto (ambiguous): {hint.label}")

    return ProtectionAssessment(
        is_protected=bool(reasons),
        reasons=tuple(reasons),
        details=tuple(details),
    )
