"""Mail Steward cycle runner, command execution, and state/ledger mixin."""

from __future__ import annotations

import json
import logging
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Mapping

from jaeger_macos.mail_steward.adapter import MailStoreError
from jaeger_macos.mail_steward.vip import DEFAULT_VIP_PLIST_PATH
from jaeger_macos.mail_steward import (
    AppleMailTransport,
    ExecutionMode,
    InMemoryMailStore,
    LocalVIPSource,
    MailSteward,
    MailStoreAdapter,
    SourceMailStoreAdapter,
    build_account_routes,
    discover_connected_accounts,
    execute_clip_command,
    get_provider_clip,
    resolve_effective_accounts,
    run_mail_steward_cycle,
)

from .mail_steward_schema import (
    atomic_write_json,
    redact_ledger_record,
    summarize_records,
    utc_now_iso,
)


class _MailStewardRunnerMixin:
    """State reporting, cycle execution, and Mail Steward command handlers."""

    def get_state(self) -> dict[str, Any]:
        with self._lock:
            st = json.loads(json.dumps(self._state))
            unresolved = self._ledger.unresolved_unknown_ids()
            st["enabled"] = bool(self._settings.get("enabled", False))
            st["execution_mode"] = str(self._settings.get("execution_mode", ExecutionMode.READ_ONLY.value))
            st["unresolved_unknown_count"] = len(unresolved)
            st["live_gates"] = json.loads(json.dumps(self._live_gates))
            st["capabilities"] = self.capabilities()
            return st

    def snapshot(self) -> dict[str, Any]:
        """Return a privacy-safe status snapshot without raw mailbox names or RFC Message-IDs."""
        settings = self.get_settings()
        safe_settings = {
            "enabled": settings["enabled"],
            "execution_mode": settings["execution_mode"],
            "cadence_seconds": settings["cadence_seconds"],
            "max_messages_per_run": settings["max_messages_per_run"],
            "max_actions_per_run": settings["max_actions_per_run"],
            "filing_opt_in": settings["filing_opt_in"],
            "marketing_trash_opt_in": settings["marketing_trash_opt_in"],
            "account_selection_mode": settings.get("account_selection_mode", "all_connected"),
            "excluded_account_count": len(settings.get("excluded_accounts") or []),
            "unsubscribe_policy": settings.get("unsubscribe_policy", "disabled"),
            "account_count": len(settings.get("accounts") or {}),
            "rule_count": len(settings.get("rules") or []),
            "live_gates": settings["live_gates"],
        }
        return {
            "settings": safe_settings,
            "state": self.get_state(),
            "capabilities": self.capabilities(),
        }

    def list_ledger_records(self, *, limit: int = 50) -> dict[str, Any]:
        """Return privacy-redacted HTTP ledger records; private raw ledger stays on disk."""
        cap = max(1, min(int(limit), 200))
        with self._lock:
            all_recs = self._ledger.records()
            recent = [redact_ledger_record(r) for r in all_recs[-cap:]]
            unresolved = self._ledger.unresolved_unknown_ids()
        return {
            "records": recent,
            "total_count": len(all_recs),
            "unresolved_unknown_count": len(unresolved),
        }

    def _record_held_state(
        self,
        *,
        error_code: str,
        vip_available: bool,
    ) -> dict[str, Any]:
        with self._lock:
            self._state["running"] = False
            self._state["run_count"] = int(self._state.get("run_count", 0)) + 1
            self._state["last_run_at"] = utc_now_iso()
            self._state["last_run_status"] = "held"
            self._state["last_error"] = error_code
            self._state["vip_available"] = vip_available
            atomic_write_json(self._state_path, self._state)
            return dict(self._state["last_summary"])

    def _publish_completed(self, mode_value: str, summary: Mapping[str, int]) -> None:
        if self._global_bus is not None:
            try:
                self._global_bus.publish(
                    "mail_steward.run.completed",
                    {
                        "mode": mode_value,
                        "summary": dict(summary),
                        "unresolved_unknown_count": len(self._ledger.unresolved_unknown_ids()),
                    },
                )
            except Exception:
                logging.getLogger(__name__).debug("Failed to publish mail_steward.run.completed event", exc_info=True)

    def run_once(
        self,
        *,
        now_monotonic: float | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """Run one bounded Mail Steward cycle under Jaeger's process.

        `force` is ignored and can never bypass `enabled=False`.
        """
        _ = force
        now_m = time.monotonic() if now_monotonic is None else float(now_monotonic)
        with self._lock:
            settings = json.loads(json.dumps(self._settings))
            if not settings.get("enabled", False):
                return self._with_provenance(
                    {"ok": True, "skipped": True, "reason": "disabled"}, backend="none"
                )
            fetcher = self._synthetic_fetcher
            adapter = self._synthetic_adapter
            runner = self._applescript_runner
            osascript_bin = self._osascript_bin
            gates = json.loads(json.dumps(self._live_gates))
            run_generation = self._generation

        @contextmanager
        def _write_guard() -> Iterator[None]:
            with self._lock:
                if (
                    self._generation != run_generation
                    or not self._settings.get("enabled", False)
                ):
                    raise MailStoreError("mail_automation_disabled")
                yield

        if not self._run_lock.acquire(blocking=False):
            return {"ok": True, "skipped": True, "reason": "already_running"}

        try:
            with self._lock:
                self._state["running"] = True
                self._next_due_monotonic = now_m + float(settings["cadence_seconds"])

            vip_available = False
            vip_path = str(settings.get("vip_plist_path") or "").strip()
            if vip_path:
                try:
                    vip_available = LocalVIPSource(Path(vip_path)).is_available()
                except Exception:
                    logging.getLogger(__name__).debug("VIP availability probe failed", exc_info=True)
                    vip_available = False

            # Path 1: Legacy synthetic fetcher hook (unit tests)
            if fetcher is not None:
                policy = self._build_policy(settings)
                active_adapter: MailStoreAdapter = adapter if adapter is not None else InMemoryMailStore()
                steward = MailSteward(policy, active_adapter, ledger=self._ledger)
                raw_messages = list(fetcher(settings))
                bounded_messages = raw_messages[: int(settings["max_messages_per_run"])]
                records = steward.process_messages(
                    bounded_messages,
                    max_actions=int(settings["max_actions_per_run"]),
                )
                summary = summarize_records(records)
                with self._lock:
                    self._state["running"] = False
                    self._state["run_count"] = int(self._state.get("run_count", 0)) + 1
                    self._state["last_run_at"] = utc_now_iso()
                    self._state["last_run_status"] = "completed"
                    self._state["last_error"] = None
                    self._state["last_summary"] = summary
                    self._state["vip_available"] = vip_available
                    atomic_write_json(self._state_path, self._state)
                self._publish_completed(policy.execution_mode.value, summary)
                return self._with_provenance(
                    {
                        "ok": True,
                        "mode": policy.execution_mode.value,
                        "status": "completed",
                        "summary": summary,
                    },
                    backend="synthetic",
                )

            # Path 2: Fail closed when live transport is unverified and no test runner is attached
            if runner is None and not (
                gates.get("live_tcc_verified", False) and gates.get("live_mail_verified", False)
            ):
                last_summary = self._record_held_state(
                    error_code="live_mail_transport_unverified",
                    vip_available=vip_available,
                )
                return {
                    "ok": True,
                    "mode": ExecutionMode.READ_ONLY.value,
                    "status": "held",
                    "reason": "live_mail_transport_unverified",
                    "summary": last_summary,
                }

            # Path 3: Real Jaeger-owned AppleMailTransport -> scanner -> executor -> MailSteward
            active_runner = runner if runner is not None else subprocess.run
            selection_mode = str(settings.get("account_selection_mode", "all_connected"))
            excluded_accounts = list(settings.get("excluded_accounts") or [])
            saved_accounts = settings.get("accounts") or {}

            discovered_tuple = ()
            if selection_mode == "all_connected":
                disc = discover_connected_accounts(
                    runner=active_runner,
                    osascript_bin=osascript_bin,
                )
                if not disc.available:
                    last_summary = self._record_held_state(
                        error_code="account_discovery_failed",
                        vip_available=vip_available,
                    )
                    return {
                        "ok": True,
                        "mode": ExecutionMode.READ_ONLY.value,
                        "status": "held",
                        "reason": "account_discovery_failed",
                        "blocking_reasons": [disc.error or "account discovery failed"],
                        "summary": last_summary,
                    }
                discovered_tuple = disc.accounts

            effective_accounts, resolve_errors = resolve_effective_accounts(
                saved_accounts,
                selection_mode=selection_mode,
                excluded_accounts=excluded_accounts,
                discovered_accounts=discovered_tuple,
            )
            if resolve_errors:
                last_summary = self._record_held_state(
                    error_code="account_identity_mismatch",
                    vip_available=vip_available,
                )
                return {
                    "ok": True,
                    "mode": ExecutionMode.READ_ONLY.value,
                    "status": "held",
                    "reason": "account_identity_mismatch",
                    "blocking_reasons": list(resolve_errors),
                    "summary": last_summary,
                }

            policy = self._build_policy(settings, effective_accounts=effective_accounts)
            cycle = run_mail_steward_cycle(
                policy,
                effective_accounts,
                ledger=self._ledger,
                max_messages_per_run=int(settings["max_messages_per_run"]),
                max_actions_per_run=int(settings["max_actions_per_run"]),
                vip_plist_path=vip_path or None,
                runner=active_runner,
                osascript_bin=osascript_bin,
                write_guard=_write_guard,
            )
            summary = summarize_records(cycle.records)

            with self._lock:
                self._state["running"] = False
                self._state["run_count"] = int(self._state.get("run_count", 0)) + 1
                self._state["last_run_at"] = utc_now_iso()
                still_enabled = bool(self._settings.get("enabled", False))
                self._state["last_run_status"] = (
                    cycle.status if still_enabled else "disabled"
                )
                self._state["last_error"] = (
                    "execute_readiness_failed" if cycle.status == "held" else None
                )
                self._state["last_summary"] = summary
                self._state["vip_available"] = cycle.vip_available
                atomic_write_json(self._state_path, self._state)

            if cycle.status == "completed" and still_enabled:
                self._publish_completed(cycle.mode.value, summary)

            return self._with_provenance(
                {
                    "ok": True,
                    "mode": cycle.mode.value,
                    "status": cycle.status,
                    "summary": summary,
                    "accounts_scanned": cycle.accounts_scanned,
                    "pages_fetched": cycle.pages_fetched,
                    "truncated": cycle.truncated,
                    "blocking_reasons": list(cycle.blocking_reasons),
                },
                backend="synthetic" if (fetcher is not None or adapter is not None or runner is not None) else "apple_mail_transport",
            )
        except Exception as exc:
            logging.getLogger(__name__).warning("Mail Steward cycle failed: %s", type(exc).__name__, exc_info=True)
            with self._lock:
                self._state["running"] = False
                self._state["last_run_at"] = utc_now_iso()
                self._state["last_run_status"] = "error"
                self._state["last_error"] = f"{type(exc).__name__}"
                atomic_write_json(self._state_path, self._state)
            return {
                "ok": False,
                "status": "error",
                "error": f"{type(exc).__name__}",
            }
        finally:
            self._run_lock.release()

    def execute_command(
        self,
        command: str,
        *,
        provider_or_account: str,
        rfc_message_id: str,
        source: str | None = None,
        destination: str | None = None,
        tag: str | None = None,
    ) -> dict[str, Any]:
        """Execute one shared Mail Steward command (move/archive/delete/tag/unsubscribe)."""
        clip = get_provider_clip(provider_or_account)
        with self._lock:
            settings = json.loads(json.dumps(self._settings))
            adapter = self._synthetic_adapter
            runner = self._applescript_runner
            osascript_bin = self._osascript_bin
            run_generation = self._generation

        @contextmanager
        def _write_guard() -> Iterator[None]:
            with self._lock:
                if (
                    self._generation != run_generation
                    or not self._settings.get("enabled", False)
                ):
                    raise MailStoreError("mail_automation_disabled")
                yield

        if not self._run_lock.acquire(blocking=False):
            return {"ok": False, "skipped": True, "reason": "already_running"}

        try:
            if (command or "").strip().lower() == "unsubscribe":
                policy = self._build_policy(settings)
                return self._with_provenance(
                    execute_clip_command(
                        "unsubscribe",
                        provider_or_account=clip.provider,
                        rfc_message_id=rfc_message_id,
                        policy=policy,
                        adapter=adapter if adapter is not None else InMemoryMailStore(),
                        ledger=self._ledger,
                    ),
                    backend="synthetic" if adapter is not None else "none",
                )

            if adapter is not None:
                policy = self._build_policy(settings)
                return self._with_provenance(
                    execute_clip_command(
                        command,
                        provider_or_account=clip.provider,
                        rfc_message_id=rfc_message_id,
                        source=source,
                        destination=destination,
                        tag=tag,
                        policy=policy,
                        adapter=adapter,
                        ledger=self._ledger,
                        write_guard=_write_guard,
                    ),
                    backend="synthetic",
                )

            # Fail closed before invoking live Apple Mail transport when disabled or unverified.
            if not settings.get("enabled", False):
                return self._with_provenance(
                    {
                        "ok": False,
                        "provider": clip.provider,
                        "account": clip.account_name,
                        "command": command,
                        "status": "held",
                        "reason": "disabled",
                    },
                    backend="none",
                )
            if not self._live_gates.get("live_filing_allowed", False):
                return self._with_provenance(
                    {
                        "ok": False,
                        "provider": clip.provider,
                        "account": clip.account_name,
                        "command": command,
                        "status": "held",
                        "reason": "live_mail_transport_unverified",
                    },
                    backend="none",
                )

            # Explicit owner-enabled command path uses the live Jaeger transport.
            # Read-only discovery has already been exercised under this process;
            # eligibility and post-move checks remain in execute_clip_command.
            active_runner = runner if runner is not None else subprocess.run
            selection_mode = str(settings.get("account_selection_mode", "all_connected"))
            excluded_accounts = list(settings.get("excluded_accounts") or [])
            saved_accounts = settings.get("accounts") or {}

            discovered_tuple = ()
            if selection_mode == "all_connected":
                disc = discover_connected_accounts(
                    runner=active_runner,
                    osascript_bin=osascript_bin,
                )
                if not disc.available:
                    return {
                        "ok": False,
                        "provider": clip.provider,
                        "account": clip.account_name,
                        "command": command,
                        "status": "held",
                        "reason": "account_discovery_failed",
                    }
                discovered_tuple = disc.accounts

            effective_accounts, resolve_errors = resolve_effective_accounts(
                saved_accounts,
                selection_mode=selection_mode,
                excluded_accounts=excluded_accounts,
                discovered_accounts=discovered_tuple,
            )
            if resolve_errors:
                return {
                    "ok": False,
                    "provider": clip.provider,
                    "account": clip.account_name,
                    "command": command,
                    "status": "held",
                    "reason": "account_identity_mismatch",
                }

            routes, route_errors = build_account_routes(effective_accounts)
            if route_errors or clip.account_name not in routes:
                return {
                    "ok": False,
                    "provider": clip.provider,
                    "account": clip.account_name,
                    "command": command,
                    "status": "held",
                    "reason": "account_route_unavailable",
                }

            vip_path = str(settings.get("vip_plist_path") or "").strip()
            vip_source = LocalVIPSource(Path(vip_path) if vip_path else DEFAULT_VIP_PLIST_PATH)

            transport = AppleMailTransport(
                routes,
                runner=active_runner,
                osascript_bin=osascript_bin,
                vip_source=vip_source,
            )
            src_adapter = SourceMailStoreAdapter(transport)
            policy = self._build_policy(settings, effective_accounts=effective_accounts)
            return self._with_provenance(
                execute_clip_command(
                    command,
                    provider_or_account=clip.provider,
                    rfc_message_id=rfc_message_id,
                    source=source,
                    destination=destination,
                    tag=tag,
                    policy=policy,
                    adapter=src_adapter,
                    ledger=self._ledger,
                    write_guard=_write_guard,
                ),
                backend="apple_mail_transport",
            )
        finally:
            self._run_lock.release()
