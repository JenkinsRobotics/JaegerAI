"""Jaeger-owned Mail Steward add-on service: bounded settings, discovery, and opt-in execution.

Safety invariants:
- Default OFF (`enabled=False`) and safe READ_ONLY (`execution_mode="read_only"`).
- Live Mail.app invocation and execute mode remain gated behind server-side `live_gates`
  (never client-overridable via HTTP PUT /settings or settings.json).
- Isolated synthetic tests may attach a fake AppleScript subprocess runner and/or
  server-side live gates to exercise the full discovery -> scan -> verify -> write -> sync
  pipeline without ever touching live Mail.app or this Mac's installed Jaeger.
- Never infers VIP=False; duplicate/unknown operations held with zero blind retries.
- Verified unsubscribe is explicitly exposed as unsupported (`unsubscribe_supported=False`).
- Privacy: status, visible state, and HTTP ledger omit raw email bodies, sender
  addresses, subjects, raw RFC Message-IDs, and raw mailbox names. Full records
  are preserved only in the private 0600 on-disk JSONL ledger for reconciliation.
"""

from __future__ import annotations

import json
import logging
import subprocess
import threading
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from jaeger_macos.mail_steward.vip import diagnose_vip_source
from jaeger_macos.mail_steward import (
    ExecutionMode,
    JsonlLedger,
    MailLocalIndex,
    MailStoreAdapter,
    MessageSnapshot,
    discover_connected_accounts,
    get_provider_clip,
)
from jaeger_macos.mail_steward.transport import OSASCRIPT_BIN, SubprocessRunner

from .mail_steward_schema import (
    ALLOWED_SETTINGS_KEYS,
    atomic_write_json,
    default_capabilities,
    default_live_gates,
    default_settings,
    default_state,
    validate_settings_payload,
)


from .mail_steward_read_ops import _MailStewardReadMixin
from .mail_steward_runner import _MailStewardRunnerMixin


class MailStewardAddonService(_MailStewardReadMixin, _MailStewardRunnerMixin):
    """Jaeger-owned Mail Steward add-on settings, account discovery, visible state, and worker."""

    def __init__(
        self,
        state_dir: Path,
        *,
        global_bus: Any = None,
        applescript_runner: SubprocessRunner | None = None,
        osascript_bin: str = OSASCRIPT_BIN,
    ) -> None:
        self._root = Path(state_dir).expanduser().resolve() / "mail_steward"
        self._settings_path = self._root / "settings.json"
        self._state_path = self._root / "state.json"
        self._ledger_path = self._root / "ledger.jsonl"
        self._global_bus = global_bus

        self._lock = threading.RLock()
        self._run_lock = threading.Lock()
        self._next_due_monotonic: float = 0.0
        self._generation: int = 0

        # Server-side-only activation gates (never writable via HTTP PUT /settings).
        self._live_gates: dict[str, Any] = default_live_gates()

        # Injectable AppleScript subprocess runner for isolated synthetic tests.
        # When None, real /usr/bin/osascript is NEVER invoked while live gates are closed.
        self._applescript_runner: SubprocessRunner | None = applescript_runner
        self._osascript_bin: str = osascript_bin

        # Legacy synthetic runtime hooks (unit tests).
        self._synthetic_fetcher: Callable[[Mapping[str, Any]], Sequence[MessageSnapshot]] | None = None
        self._synthetic_adapter: MailStoreAdapter | None = None

        self._settings: dict[str, Any] = self._load_settings()
        self._state: dict[str, Any] = self._load_state()
        self._ledger = JsonlLedger(self._ledger_path)
        self._index = MailLocalIndex(self._root / "index.sqlite3")
        self._live_indexing = False

    @property
    def root_dir(self) -> Path:
        return self._root

    def set_synthetic_runtime(
        self,
        *,
        message_fetcher: Callable[[Mapping[str, Any]], Sequence[MessageSnapshot]] | None,
        adapter: MailStoreAdapter | None,
    ) -> None:
        """Attach an isolated synthetic fetcher/adapter for unit/integration testing."""
        with self._lock:
            self._synthetic_fetcher = message_fetcher
            self._synthetic_adapter = adapter

    def set_applescript_runner(
        self,
        runner: SubprocessRunner | None,
        *,
        osascript_bin: str = OSASCRIPT_BIN,
    ) -> None:
        """Attach an isolated fake AppleScript runner to test the real transport/executor path."""
        with self._lock:
            self._applescript_runner = runner
            self._osascript_bin = osascript_bin

    def set_live_gates(
        self,
        *,
        live_tcc_verified: bool,
        live_mail_verified: bool,
        pilot_approved: bool,
        blocking_reasons: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        """Update server-side activation gates (never exposed to HTTP settings mutation)."""
        tcc_ok = bool(live_tcc_verified)
        mail_ok = bool(live_mail_verified)
        pilot_ok = bool(pilot_approved)
        allowed = tcc_ok and mail_ok and pilot_ok
        if blocking_reasons is not None:
            reasons = [str(r) for r in blocking_reasons if str(r).strip()]
        else:
            reasons = []
            if not (tcc_ok and mail_ok):
                reasons.append(
                    "live TCC/Mail.app read-only verification under installed Jaeger identity not completed"
                )
            if not pilot_ok:
                reasons.append("separate two-message post-sync pilot approval not granted")

        gates = {
            "live_tcc_verified": tcc_ok,
            "live_mail_verified": mail_ok,
            "pilot_approved": pilot_ok,
            "live_filing_allowed": allowed,
            "blocking_reasons": reasons,
        }
        with self._lock:
            self._live_gates = gates
            self._generation += 1
            self._settings["live_gates"] = json.loads(json.dumps(gates))
            if not allowed and self._settings.get("execution_mode") == ExecutionMode.EXECUTE.value:
                self._settings["execution_mode"] = ExecutionMode.READ_ONLY.value
            return json.loads(json.dumps(self._live_gates))

    def _probe_read_only_transport(self, *, timeout_seconds: float = 5.0) -> dict[str, Any]:
        """Run a bounded read-only probe against the active transport/runner without launching Mail.app."""
        with self._lock:
            runner = self._applescript_runner
            osascript_bin = self._osascript_bin
        active_runner = runner if runner is not None else subprocess.run
        try:
            res = discover_connected_accounts(
                timeout_seconds=timeout_seconds,
                runner=active_runner,
                osascript_bin=osascript_bin,
            )
        except OSError as exc:
            return {
                "available": False,
                "error": f"{type(exc).__name__}: {exc}",
                "tcc_denied": False,
                "account_count": 0,
            }
        err = res.error or None
        return {
            "available": bool(res.available),
            "error": err,
            "tcc_denied": bool(err and "TCCPermissionError" in err),
            "account_count": len(res.accounts),
        }

    def readiness(self) -> dict[str, Any]:
        """Actual gate/readiness snapshot. Uses bounded read-only probe; never sets execution gates."""
        with self._lock:
            gates = json.loads(json.dumps(self._live_gates))
            settings = json.loads(json.dumps(self._settings))
            has_synthetic_adapter = self._synthetic_adapter is not None
            has_synthetic = has_synthetic_adapter or self._applescript_runner is not None
        if has_synthetic_adapter and self._applescript_runner is None:
            probe = {"available": True, "error": None, "tcc_denied": False, "account_count": 0}
        else:
            probe = self._probe_read_only_transport()
        reasons = [str(r) for r in (gates.get("blocking_reasons") or []) if str(r).strip()]
        if not settings.get("enabled", False):
            reasons.append("addon_disabled")
        scan_ready = bool(has_synthetic_adapter or probe["available"])
        if not scan_ready:
            if probe.get("tcc_denied"):
                reasons.append("tcc_permission_denied")
            if probe.get("error"):
                reasons.append(str(probe["error"]))
            else:
                reasons.append("scan_unavailable")
        execute_ready = scan_ready and bool(gates.get("live_filing_allowed", False))
        return {
            "ok": True,
            "live_operation": False,
            "enabled": bool(settings.get("enabled", False)),
            "execution_mode": str(settings.get("execution_mode", ExecutionMode.READ_ONLY.value)),
            "scan_ready": scan_ready,
            "execute_ready": execute_ready,
            "synthetic_runtime": has_synthetic,
            "read_only_probe": probe,
            "live_gates": gates,
            "blocking_reasons": reasons,
            "vip_diagnostics": self.vip_diagnostics(),
            "indexing": {
                "ready": False,
                "live_indexing": False,
                "pending_reason": "live_indexing_not_started",
                "stable_key": "account_id+rfc_message_id",
                "stores_content": False,
                "cloud_content": False,
                **self._index.stats(),
            },
        }

    def vip_diagnostics(self) -> dict[str, Any]:
        """Read-only VIP probe under this process identity. No addresses."""
        configured = str(self._settings.get("vip_plist_path") or "").strip()
        return diagnose_vip_source(Path(configured) if configured else None)

    def pilot_status(self) -> dict[str, Any]:
        """Owner-facing four-provider archive pilot blockers. Never writes Mail."""
        ready = self.readiness()
        vip = dict(ready.get("vip_diagnostics") or self.vip_diagnostics())
        remaining = list(ready.get("blocking_reasons") or [])
        if not vip.get("load_ok"):
            remaining.append("vip_unavailable")
        providers = []
        for account in ("iCloud", "Yahoo!", "Google", "Exchange"):
            try:
                clip = get_provider_clip(account)
            except KeyError:
                logging.getLogger(__name__).debug("No Mail Steward provider clip registered for %s", account)
                continue
            providers.append({
                "account": clip.account_name,
                "preferred_command": "mail_archive",
                "archive_mailbox": clip.archive_box,
                "junk_mailbox": clip.junk_box,
                "trash_mailbox": clip.trash_box,
                "source_mailbox": clip.inbox,
                "permanent_delete": False,
            })
        return {
            "ok": True,
            "live_operation": False,
            "write_owner": "MailStewardAddonService.execute_command",
            "preferred_command": "mail_archive",
            "providers": providers,
            "execute_ready": bool(ready.get("execute_ready")),
            "blocking_reasons": remaining,
            "live_gates": ready.get("live_gates"),
            "vip": {
                "load_ok": vip.get("load_ok"),
                "error": vip.get("error"),
                "error_class": vip.get("error_class"),
                "mode": vip.get("mode"),
                "owner_match": vip.get("owner_match"),
                "euid": vip.get("euid"),
                "mail_dir_mode": vip.get("mail_dir_mode"),
                "mail_dir_quarantined": vip.get("mail_dir_quarantined"),
                "entry_count": vip.get("entry_count"),
            },
            "live_path": [
                "restart Jaeger so this process loads the checkout",
                "mail_vip_diagnostics then mail_pilot",
                "independently verify live_tcc + live_mail (server-side gates; not HTTP)",
                "owner enable + filing_opt_in + execution_mode execute after gates",
                "owner MCP-approve each mail_archive(account, rfc_message_id)",
                "verify via mail_list source empty / archive count",
            ],
        }

    def _with_provenance(self, payload: Mapping[str, Any], *, backend: str) -> dict[str, Any]:
        """Attach actual backend/live_operation. Never invent a live write; never force False over a live write."""
        out = dict(payload)
        out["backend"] = backend
        status = str(out.get("status") or "")
        wrote = status == "verified_moved"
        live_execute_cycle = (
            backend == "apple_mail_transport"
            and str(out.get("mode") or "") == ExecutionMode.EXECUTE.value
            and status == "completed"
        )
        out["live_operation"] = bool(backend == "apple_mail_transport" and (wrote or live_execute_cycle))
        return out

    def capabilities(self) -> dict[str, Any]:
        return default_capabilities()

    def _load_settings(self) -> dict[str, Any]:
        if not self._settings_path.is_file():
            return default_settings(self._live_gates)
        try:
            raw = json.loads(self._settings_path.read_text(encoding="utf-8"))
            if isinstance(raw, Mapping):
                candidate = dict(raw)
                return validate_settings_payload(candidate, live_gates=self._live_gates)
        except Exception:
            logging.getLogger(__name__).debug("Failed to load Mail Steward settings; using defaults", exc_info=True)
        return default_settings(self._live_gates)

    def _load_state(self) -> dict[str, Any]:
        if not self._state_path.is_file():
            return default_state()
        try:
            raw = json.loads(self._state_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                merged = default_state()
                merged.update({k: raw[k] for k in merged if k in raw})
                merged["running"] = False
                return merged
        except Exception:
            logging.getLogger(__name__).debug("Failed to load Mail Steward state; using defaults", exc_info=True)
        return default_state()

    def get_settings(self) -> dict[str, Any]:
        with self._lock:
            out = json.loads(json.dumps(self._settings))
            out["live_gates"] = json.loads(json.dumps(self._live_gates))
            return out

    def update_settings(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Safely merge a partial or full settings payload without dropping omitted fields.

        - Omitted top-level fields (including `accounts` and `rules`) retain their saved values.
        - Unknown top-level keys are rejected with ValueError.
        - `live_gates` is server-managed and never client-overridable.
        """
        if not isinstance(payload, Mapping):
            raise ValueError("settings payload must be a JSON object")
        for key in payload:
            if key not in ALLOWED_SETTINGS_KEYS:
                raise ValueError(f"unknown settings field: {key!r}")
        with self._lock:
            merged = json.loads(json.dumps(self._settings))
            for key, val in payload.items():
                if key == "live_gates":
                    continue
                merged[key] = val
            validated = validate_settings_payload(
                merged,
                live_gates=self._live_gates,
                enforce_live_gates=True,
            )
            self._settings = validated
            self._generation += 1
            if not validated["enabled"]:
                self._next_due_monotonic = 0.0
            atomic_write_json(self._settings_path, validated)
            return json.loads(json.dumps(self._settings))

    def cancel_active_cycle(self) -> None:
        """Invalidate in-flight write guards without changing the saved account configuration."""
        with self._lock:
            self._generation += 1

    def disable(self) -> dict[str, Any]:
        """Disable the worker and reset execution_mode to read_only without removing saved config."""
        with self._lock:
            updated = json.loads(json.dumps(self._settings))
            updated["enabled"] = False
            updated["execution_mode"] = ExecutionMode.READ_ONLY.value
            updated["live_gates"] = json.loads(json.dumps(self._live_gates))
            self._settings = updated
            self._generation += 1
            self._next_due_monotonic = 0.0
            atomic_write_json(self._settings_path, self._settings)
            self._state["last_run_status"] = "disabled"
            atomic_write_json(self._state_path, self._state)
            return json.loads(json.dumps(self._settings))

    def is_enabled(self) -> bool:
        with self._lock:
            return bool(self._settings.get("enabled", False))

    def is_due(self, now_monotonic: float) -> bool:
        with self._lock:
            if not self._settings.get("enabled", False):
                return False
            return now_monotonic >= self._next_due_monotonic

