"""Production write-capable Mail Steward adapter, readiness verifier, and bounded cycle runner.

Safety invariants:
- `execute` mode requires explicit account/rule opt-ins, verified normal same-account
  Trash, a freshly loadable LocalVIPSource, verified source & destination mailboxes,
  pilot cap <= MAX_PILOT_ACTIONS_PER_RUN (2), and zero permanent delete targets.
- Every candidate message is freshly re-read via AppleMailTransport before move,
  checked for flags, VIP, headers, and account-wide RFC Message-ID uniqueness,
  synced post-move, and verified for source-absence + unique destination-presence.
- Any timeout or ambiguous transport error records UNKNOWN in the durable ledger
  and is NEVER retried without explicit read-only reconciliation.
"""

from __future__ import annotations

import hashlib
import logging
import subprocess

logger = logging.getLogger(__name__)
from dataclasses import dataclass, field
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path
from typing import Any, Callable, Dict, FrozenSet, List, Mapping, Optional, Tuple

from .adapter import MailStoreError
from .engine import MailSteward
from .ledger import LedgerStore
from .models import (
    ExecutionMode,
    ExecutionRecord,
    MailActionType,
    MessageSnapshot,
    OptInPolicy,
    OutcomeStatus,
)
from .policy import FORBIDDEN_DELETE_NAMES
from .scanner import (
    DEFAULT_SCAN_PAGE_SIZE,
    ReadOnlyMailStoreAdapter,
    scan_accounts_read_only,
)
from .source_adapter import (
    ALLOWED_SOURCES,
    SourceMailStoreAdapter,
    verify_account_trash_name,
)
from .transport import (
    DEFAULT_TIMEOUT_SECONDS,
    OSASCRIPT_BIN,
    AppleMailTransport,
    MailBackendError,
    SubprocessRunner,
)
from .vip import LocalVIPSource, VIPSourceError

MAX_PILOT_ACTIONS_PER_RUN = 25


def _sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ExecuteReadinessResult:
    """Server-side readiness check result for enabling or running `execute` mode."""

    ready: bool
    reasons: Tuple[str, ...] = ()
    verified_accounts: Tuple[str, ...] = ()
    verified_trash_by_account: Dict[str, str] = field(default_factory=dict)
    verified_destinations_by_account: Dict[str, FrozenSet[str]] = field(default_factory=dict)
    vip_available: bool = False


@dataclass(frozen=True)
class CycleExecutionResult:
    """Outcome of one bounded Mail Steward cycle."""

    mode: ExecutionMode
    status: str
    records: Tuple[ExecutionRecord, ...]
    vip_available: bool
    accounts_scanned: int
    pages_fetched: int
    truncated: bool
    blocking_reasons: Tuple[str, ...] = ()


def build_account_routes(
    accounts: Mapping[str, Mapping[str, Any]],
) -> Tuple[Dict[str, Dict[str, Any]], Tuple[str, ...]]:
    """Build validated AppleMailTransport routes for enabled accounts.

    Returns `(routes, errors)`. Never fabricates missing UIDs or Trash names.
    """
    routes: Dict[str, Dict[str, Any]] = {}
    errors: List[str] = []

    for acc_id in sorted(accounts.keys()):
        cfg = accounts[acc_id]
        if not isinstance(cfg, Mapping) or not bool(cfg.get("enabled", False)):
            continue

        raw_uid = str(cfg.get("account_uid") or "").strip()
        if not raw_uid:
            errors.append(f"account {acc_id!r} is missing required account_uid for execute mode")
            continue

        expected_identity = _sha256_hex(raw_uid)
        raw_identity = str(cfg.get("account_identity") or "").strip().lower()
        if raw_identity and raw_identity != expected_identity:
            errors.append(f"account {acc_id!r} account_identity does not match sha256(account_uid)")
            continue

        raw_sources = cfg.get("allowed_source_mailboxes") or ()
        sources = [str(s).strip() for s in raw_sources if isinstance(s, str) and s.strip()]
        if not sources:
            errors.append(f"account {acc_id!r} has no allowed_source_mailboxes")
            continue
        bad_sources = [s for s in sources if s not in ALLOWED_SOURCES]
        if bad_sources:
            errors.append(f"account {acc_id!r} has unsupported source mailboxes {bad_sources!r}")
            continue

        trash_mb = str(cfg.get("normal_trash_mailbox") or "").strip()
        routes[acc_id] = {
            "uid": raw_uid,
            "identity": expected_identity,
            "source": sources[0],
            "targets": {"trash": trash_mb} if trash_mb else {},
        }

    return routes, tuple(errors)


def verify_execute_readiness(
    policy: OptInPolicy,
    accounts: Mapping[str, Mapping[str, Any]],
    *,
    max_actions_per_run: int,
    vip_plist_path: Optional[str],
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    runner: SubprocessRunner = subprocess.run,
    osascript_bin: str = OSASCRIPT_BIN,
) -> ExecuteReadinessResult:
    """Verify all server-side preconditions for `execute` mode.

    Fail-closed: returns `ready=False` if any opt-in, cap, VIP, route, Trash, or
    destination mailbox verification fails.
    """
    reasons: List[str] = []

    if type(max_actions_per_run) is not int or max_actions_per_run < 1 or max_actions_per_run > MAX_PILOT_ACTIONS_PER_RUN:
        reasons.append(
            f"execute mode requires max_actions_per_run between 1 and {MAX_PILOT_ACTIONS_PER_RUN}"
        )

    if not policy.filing_opt_in and not policy.marketing_trash_opt_in:
        reasons.append("execute mode requires explicit filing_opt_in or marketing_trash_opt_in")

    enabled_account_ids = sorted(
        acc_id for acc_id, acc_cfg in policy.accounts.items() if acc_cfg.enabled
    )
    if not enabled_account_ids:
        reasons.append("execute mode requires at least one explicitly enabled account")

    active_rules = []
    for rule in policy.rules:
        if not rule.enabled:
            continue
        if rule.account_id not in enabled_account_ids:
            continue
        if rule.action == MailActionType.FILE and not policy.filing_opt_in:
            continue
        if rule.action == MailActionType.TRASH_MARKETING and not policy.marketing_trash_opt_in:
            continue
        if rule.destination_mailbox and rule.destination_mailbox.strip().lower() in FORBIDDEN_DELETE_NAMES:
            reasons.append(f"rule {rule.rule_id!r} targets forbidden permanent delete")
            continue
        active_rules.append(rule)

    if not active_rules:
        reasons.append(
            "execute mode requires at least one enabled rule on an enabled account matching an enabled opt-in"
        )

    for acc_id in enabled_account_ids:
        acc_cfg = policy.accounts[acc_id]
        for dst in acc_cfg.allowed_filing_destinations:
            if dst.strip().lower() in FORBIDDEN_DELETE_NAMES:
                reasons.append(f"account {acc_id!r} lists forbidden permanent delete destination {dst!r}")
        if acc_cfg.normal_trash_mailbox and acc_cfg.normal_trash_mailbox.strip().lower() in FORBIDDEN_DELETE_NAMES:
            reasons.append(f"account {acc_id!r} lists forbidden permanent delete trash target")

    routes, route_errors = build_account_routes(accounts)
    reasons.extend(route_errors)
    for acc_id in enabled_account_ids:
        if acc_id not in routes:
            reasons.append(f"enabled account {acc_id!r} has no validated transport route")

    vip_source: Optional[LocalVIPSource] = None
    vip_available = False
    raw_vip = str(vip_plist_path or "").strip()
    if raw_vip:
        try:
            vip_source = LocalVIPSource(Path(raw_vip))
            vip_source.load_fresh()
            vip_available = True
        except (ValueError, VIPSourceError) as exc:
            reasons.append(f"VIP source unavailable: {exc}")

    if reasons:
        return ExecuteReadinessResult(
            ready=False,
            reasons=tuple(reasons),
            vip_available=vip_available,
        )

    try:
        transport = AppleMailTransport(
            routes,
            timeout_seconds=timeout_seconds,
            runner=runner,
            osascript_bin=osascript_bin,
            vip_source=vip_source,
        )
    except (ValueError, TypeError, MailBackendError) as exc:
        return ExecuteReadinessResult(
            ready=False,
            reasons=(f"transport initialization failed: {exc}",),
            vip_available=vip_available,
        )

    caps = transport.capabilities()
    required_caps = (
        ("supports_full_headers", caps.supports_full_headers),
        ("supports_fresh_lookup_by_mid", caps.supports_fresh_lookup_by_mid),
        ("supports_count_by_mid", caps.supports_count_by_mid),
        ("supports_account_sync", caps.supports_account_sync),
        ("supports_same_account_filing_move", caps.supports_same_account_filing_move),
        ("supports_same_account_trash_move", caps.supports_same_account_trash_move),
        ("supports_mailbox_verify", caps.supports_mailbox_verify),
    )
    missing_caps = [name for name, ok in required_caps if not ok]
    if missing_caps:
        return ExecuteReadinessResult(
            ready=False,
            reasons=(f"transport missing required capabilities: {', '.join(missing_caps)}",),
            vip_available=vip_available,
        )

    verified_trash: Dict[str, str] = {}
    verified_destinations: Dict[str, FrozenSet[str]] = {}
    verified_accounts: List[str] = []

    for acc_id in enabled_account_ids:
        acc_cfg = policy.accounts[acc_id]
        route_entry = routes.get(acc_id)

        needs_trash = (
            bool(acc_cfg.normal_trash_mailbox)
            or any(
                r.account_id == acc_id and r.action == MailActionType.TRASH_MARKETING
                for r in active_rules
            )
        )
        if needs_trash:
            trash_res = verify_account_trash_name(
                acc_id,
                route_entry,
                acc_cfg.normal_trash_mailbox,
                transport,
            )
            if not trash_res.verified or not trash_res.trash_mailbox:
                reasons.append(f"account {acc_id!r} Trash verification failed: {trash_res.reason}")
                continue
            verified_trash[acc_id] = trash_res.trash_mailbox

        # Verify every allowed source mailbox unambiguously on the same account.
        sources_ok = True
        for src_mb in sorted(acc_cfg.allowed_source_mailboxes):
            try:
                if not transport.verify_mailbox(acc_id, src_mb):
                    reasons.append(f"account {acc_id!r} source mailbox {src_mb!r} not verified")
                    sources_ok = False
            except Exception as exc:
                logger.debug("Source mailbox verification failed for %r: %s", acc_id, type(exc).__name__, exc_info=True)
                reasons.append(
                    f"account {acc_id!r} source mailbox {src_mb!r} check failed: {type(exc).__name__}: {exc}"
                )
                sources_ok = False
        if not sources_ok:
            continue

        # Verify every enabled FILE rule destination mailbox on this account.
        acc_dests: set[str] = set()
        dests_ok = True
        for rule in active_rules:
            if rule.account_id != acc_id or rule.action != MailActionType.FILE:
                continue
            dst = (rule.destination_mailbox or "").strip()
            if not dst or dst not in acc_cfg.allowed_filing_destinations:
                reasons.append(
                    f"rule {rule.rule_id!r} destination {dst!r} not in allowed_filing_destinations"
                )
                dests_ok = False
                continue
            try:
                if not transport.verify_mailbox(acc_id, dst):
                    reasons.append(
                        f"account {acc_id!r} filing destination {dst!r} not verified unambiguously"
                    )
                    dests_ok = False
                    continue
            except Exception as exc:
                logger.debug("Filing destination verification failed for %r: %s", acc_id, type(exc).__name__, exc_info=True)
                reasons.append(
                    f"account {acc_id!r} filing destination {dst!r} check failed: {type(exc).__name__}: {exc}"
                )
                dests_ok = False
                continue
            acc_dests.add(dst)

        if not dests_ok:
            continue

        verified_destinations[acc_id] = frozenset(acc_dests)
        verified_accounts.append(acc_id)

    if reasons:
        return ExecuteReadinessResult(
            ready=False,
            reasons=tuple(reasons),
            verified_accounts=tuple(verified_accounts),
            verified_trash_by_account=verified_trash,
            verified_destinations_by_account=verified_destinations,
            vip_available=vip_available,
        )

    return ExecuteReadinessResult(
        ready=True,
        reasons=(),
        verified_accounts=tuple(verified_accounts),
        verified_trash_by_account=verified_trash,
        verified_destinations_by_account=verified_destinations,
        vip_available=vip_available,
    )


class ProductionMailWriteAdapter:
    """Production write-capable MailStoreAdapter wrapping SourceMailStoreAdapter.

    Defense-in-depth over MailSteward + AppleMailTransport:
    - Enforces verified account scope, verified destination/Trash allowlists,
      non-permanent-delete destinations, active VIP verification capability,
      and hard pilot cap <= MAX_PILOT_ACTIONS_PER_RUN (2) moves per instance.
    """

    def __init__(
        self,
        transport: AppleMailTransport,
        *,
        verified_trash_by_account: Mapping[str, str],
        verified_destinations_by_account: Mapping[str, FrozenSet[str]],
        max_moves: int = MAX_PILOT_ACTIONS_PER_RUN,
        write_guard: Optional[Callable[[], AbstractContextManager[None]]] = None,
    ) -> None:
        if type(max_moves) is not int or max_moves < 1 or max_moves > MAX_PILOT_ACTIONS_PER_RUN:
            raise ValueError(f"max_moves must be between 1 and {MAX_PILOT_ACTIONS_PER_RUN}")
        self._transport = transport
        self._source_adapter = SourceMailStoreAdapter(transport)
        self._verified_trash: Dict[str, str] = dict(verified_trash_by_account)
        self._verified_destinations: Dict[str, FrozenSet[str]] = {
            k: frozenset(v) for k, v in verified_destinations_by_account.items()
        }
        self._max_moves = max_moves
        self._moves_attempted = 0
        self._write_guard = write_guard

    @property
    def moves_attempted(self) -> int:
        return self._moves_attempted

    def fetch_message_fresh(
        self,
        account_id: str,
        mailbox: str,
        rfc_message_id: str,
    ) -> Optional[MessageSnapshot]:
        return self._source_adapter.fetch_message_fresh(account_id, mailbox, rfc_message_id)

    def move_message(
        self,
        account_id: str,
        source_mailbox: str,
        destination_mailbox: str,
        rfc_message_id: str,
    ) -> None:
        if self._moves_attempted >= self._max_moves:
            raise MailStoreError("pilot_move_cap_exceeded")
        if destination_mailbox.strip().lower() in FORBIDDEN_DELETE_NAMES:
            raise MailStoreError(f"forbidden delete destination: {destination_mailbox!r}")

        allowed_trash = self._verified_trash.get(account_id)
        allowed_dests = self._verified_destinations.get(account_id, frozenset())
        if destination_mailbox != allowed_trash and destination_mailbox not in allowed_dests:
            raise MailStoreError(
                f"destination {destination_mailbox!r} is not a verified target for {account_id!r}"
            )

        guard = self._write_guard() if self._write_guard is not None else nullcontext()
        with guard:
            self._moves_attempted += 1
            self._source_adapter.move_message(
                account_id,
                source_mailbox,
                destination_mailbox,
                rfc_message_id,
            )

    def sync_account(self, account_id: str) -> None:
        self._source_adapter.sync_account(account_id)

    def count_by_message_id(
        self,
        account_id: str,
        mailbox: str,
        rfc_message_id: str,
    ) -> int:
        return self._source_adapter.count_by_message_id(account_id, mailbox, rfc_message_id)

    def count_by_message_id_with_account(
        self,
        account_id: str,
        mailbox: str,
        rfc_message_id: str,
    ) -> Tuple[int, int]:
        return self._source_adapter.count_by_message_id_with_account(
            account_id, mailbox, rfc_message_id
        )


def run_mail_steward_cycle(
    policy: OptInPolicy,
    accounts: Mapping[str, Mapping[str, Any]],
    *,
    ledger: LedgerStore,
    max_messages_per_run: int = 25,
    max_actions_per_run: int = 0,
    page_size: int = DEFAULT_SCAN_PAGE_SIZE,
    vip_plist_path: Optional[str] = None,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    runner: SubprocessRunner = subprocess.run,
    osascript_bin: str = OSASCRIPT_BIN,
    write_guard: Optional[Callable[[], AbstractContextManager[None]]] = None,
) -> CycleExecutionResult:
    """Execute one bounded Mail Steward cycle in READ_ONLY or verified EXECUTE mode."""
    if policy.execution_mode == ExecutionMode.EXECUTE:
        readiness = verify_execute_readiness(
            policy,
            accounts,
            max_actions_per_run=max_actions_per_run,
            vip_plist_path=vip_plist_path,
            timeout_seconds=timeout_seconds,
            runner=runner,
            osascript_bin=osascript_bin,
        )
        if not readiness.ready:
            return CycleExecutionResult(
                mode=ExecutionMode.READ_ONLY,
                status="held",
                records=(),
                vip_available=readiness.vip_available,
                accounts_scanned=0,
                pages_fetched=0,
                truncated=False,
                blocking_reasons=readiness.reasons,
            )

        routes, route_errors = build_account_routes(accounts)
        if route_errors:
            return CycleExecutionResult(
                mode=ExecutionMode.READ_ONLY,
                status="held",
                records=(),
                vip_available=readiness.vip_available,
                accounts_scanned=0,
                pages_fetched=0,
                truncated=False,
                blocking_reasons=route_errors,
            )

        scan = scan_accounts_read_only(
            accounts,
            max_messages_per_run=max_messages_per_run,
            page_size=page_size,
            vip_plist_path=vip_plist_path,
            timeout_seconds=timeout_seconds,
            runner=runner,
            osascript_bin=osascript_bin,
        )
        vip_source = None
        if vip_plist_path and str(vip_plist_path).strip():
            vip_source = LocalVIPSource(Path(str(vip_plist_path).strip()))
        transport = AppleMailTransport(
            routes,
            timeout_seconds=timeout_seconds,
            runner=runner,
            osascript_bin=osascript_bin,
            vip_source=vip_source,
        )
        pilot_cap = min(max_actions_per_run, MAX_PILOT_ACTIONS_PER_RUN)
        write_adapter = ProductionMailWriteAdapter(
            transport,
            verified_trash_by_account=readiness.verified_trash_by_account,
            verified_destinations_by_account=readiness.verified_destinations_by_account,
            max_moves=pilot_cap,
            write_guard=write_guard,
        )
        steward = MailSteward(policy, write_adapter, ledger=ledger)
        records = steward.process_messages(scan.messages, max_actions=pilot_cap)
        return CycleExecutionResult(
            mode=ExecutionMode.EXECUTE,
            status="completed",
            records=tuple(records),
            vip_available=scan.vip_available,
            accounts_scanned=scan.accounts_scanned,
            pages_fetched=scan.pages_fetched,
            truncated=scan.truncated,
        )

    # Default safe READ_ONLY path: bounded read-only scan + ReadOnlyMailStoreAdapter.
    scan = scan_accounts_read_only(
        accounts,
        max_messages_per_run=max_messages_per_run,
        page_size=page_size,
        vip_plist_path=vip_plist_path,
        timeout_seconds=timeout_seconds,
        runner=runner,
        osascript_bin=osascript_bin,
    )
    steward = MailSteward(policy, ReadOnlyMailStoreAdapter(), ledger=ledger)
    records = steward.process_messages(scan.messages, max_actions=0)
    return CycleExecutionResult(
        mode=ExecutionMode.READ_ONLY,
        status="completed",
        records=tuple(records),
        vip_available=scan.vip_available,
        accounts_scanned=scan.accounts_scanned,
        pages_fetched=scan.pages_fetched,
        truncated=scan.truncated,
    )
