"""The serving Gateway owns one Apple Home indicator for live Jaeger voice input."""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from .routes_helpers import governor_estop_active

log = logging.getLogger(__name__)


def _fresh(age: Any) -> bool:
    return type(age) in (float, int) and 0 <= age < 1.0


def capturing(rt: Any) -> bool:
    """Require fresh unmuted voice input independently of camera state. Reading status must never open either sensor."""
    if (
        not rt.modules.is_enabled("headlights")
        or rt.estop_latch.engaged
        or governor_estop_active(rt.governor)
    ):
        return False
    voice = rt.headless_voice.status()
    mic = voice.get("duplex") or {}
    return bool(
        voice.get("running") is True
        and voice.get("muted") is False
        and mic.get("running") is True
        and mic.get("muted") is False
        and mic.get("simulated") is False
        and mic.get("handle_open") is True
        and (mic.get("input_callbacks") or 0) > 0
        and _fresh(mic.get("last_input_age_s"))
    )


class HeadlightsController:
    """Serialize state transitions and verify them independently of Deck rendering."""

    def __init__(self, runtime: Any = None) -> None:
        self.runtime = runtime
        self.accessory = os.getenv("JAEGER_HEADLIGHTS_ACCESSORY", "").strip() or "Droid"
        self.cli = next(
            (
                p
                for p in (
                    shutil.which("homeclaw-cli"),
                    "/Applications/HomeClaw.app/Contents/MacOS/homeclaw-cli",
                    "/usr/local/bin/homeclaw-cli",
                    "/opt/homebrew/bin/homeclaw-cli",
                )
                if p and Path(p).is_file()
            ),
            "",
        )
        self.lit: bool | None = None
        self.last_error = ""
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._worker: threading.Thread | None = None
        self._desired: bool | None = None
        self._next_check = 0.0
        self._managed = False
        self._failures = 0
        self._verified_at: float | None = None
        self._last_verified: bool | None = None
        self._verification = "unknown"

    def _call(self, *args: str) -> dict[str, Any]:
        if not self.cli:
            raise OSError("HomeClaw CLI unavailable")
        result = subprocess.run(
            [self.cli, *args, "--json"],
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
        if result.returncode:
            raise OSError(result.stderr.strip()[:180] or "HomeClaw operation failed")
        if args[0] == "set" and not result.stdout.strip():
            return {}
        data = json.loads(result.stdout)
        if not isinstance(data, dict):
            raise TypeError("Expected a HomeClaw object")
        return data

    def _read(self) -> bool:
        data = self._call("get", self.accessory)
        if data.get("reachable") is False:
            raise OSError("HomeClaw reports accessory unreachable")
        if (data.get("reachable") is not True or data.get("refreshed") is not True
                or data.get("state_source") == "last_known"
                or data.get("read_succeeded", 1) == 0
                or data.get("read_attempted", 0) > data.get("read_succeeded", 0)):
            raise ValueError("Stale or incomplete HomeClaw reading")
        powers = [
            str(ch.get("value")).lower()
            for svc in data.get("services", [])
            for ch in svc.get("characteristics", [])
            if ch.get("name") == "power"
        ]
        if len(powers) != 1 or powers[0] not in (
            "true",
            "false",
            "1",
            "0",
            "on",
            "off",
        ):
            raise ValueError("Ambiguous HomeKit power reading")
        return powers[0] in ("true", "1", "on")

    def _power(self, on: bool) -> bool:
        value = "true" if on else "false"
        self._call("set", self.accessory, "power", value)
        if on and self._stop.is_set():
            return self._power(False)
        # A successful write response is not an independent observation.
        return self._read()

    def _want(self) -> bool:
        if self._stop.is_set():
            return False
        try:
            return capturing(self.runtime)
        except Exception as exc:  # noqa: BLE001 - any sensor failure must turn the lamp off.
            log.warning("Droid capture status unavailable: %s", exc, exc_info=True)
            return False

    def sync(self, *, shutdown: bool = False) -> None:
        if self._stop.is_set() and not shutdown:
            return
        with self._lock:
            if self._stop.is_set() and not shutdown:
                return
            want = False if shutdown else self._want()
            changed = self._desired is not want
            if not shutdown and not changed and time.monotonic() < self._next_check:
                return
            if changed:
                self._failures = 0
            self._desired = want
            self.lit = None
            self._verification = "checking"
            try:
                # Reconcile before repeating a write that may already have succeeded.
                observed = None if changed or shutdown else self._read()
                if want and not self._want():
                    want = self._desired = False
                if observed is not want:
                    observed = self._power(want)
                if want and not self._want():
                    want = self._desired = False
                    observed = self._power(False)
                if observed is not want:
                    raise OSError("HomeKit power did not match requested state")
                self._verified_at = time.monotonic()
                self._last_verified = self.lit = observed
                self._verification = "verified"
                self._failures = 0
                self.last_error = ""
                self._next_check = self._verified_at + 10
            except (
                OSError,
                TypeError,
                AttributeError,
                ValueError,
                subprocess.SubprocessError,
            ) as exc:
                err_str = str(exc)
                is_homeclaw_offline = "homeclaw is not running" in err_str.lower()
                if self.last_error != err_str or shutdown:
                    if is_homeclaw_offline and not want:
                        log.debug("Droid indicator off check skipped (HomeClaw not running): %s", err_str)
                    else:
                        log.warning(
                            "Droid indicator %s unverified: %s",
                            "on" if want else "off",
                            err_str,
                        )
                self.lit = None
                self.last_error = err_str
                error = err_str.lower()
                if "unreachable" in error or "not reachable" in error:
                    self._verification = "unreachable"
                elif "stale" in error:
                    self._verification = "stale"
                else:
                    self._verification = "unknown"
                self._failures += 1
                backoff = (5, 15, 30, 60) if is_homeclaw_offline and not want else (1, 3, 6, 10)
                self._next_check = time.monotonic() + backoff[min(3, self._failures - 1)]

    def _run(self) -> None:
        while not self._stop.is_set():
            if not self._managed and self.runtime.modules.is_enabled("headlights"):
                self._managed = True
            if self._managed:
                self.sync()
            self._stop.wait(0.25)

    def start(self) -> None:
        if self._worker is not None or sys.platform != "darwin":
            return
        self._managed = self.runtime.modules.is_enabled("headlights")
        self._worker = threading.Thread(
            target=self._run, name="jaeger-headlights", daemon=True
        )
        self._worker.start()

    def stop(self) -> None:
        if self._stop.is_set():
            return
        self._stop.set()
        if self._managed or self._desired is not None:
            self.sync(shutdown=True)
        if self._worker:
            self._worker.join(timeout=0.5)

    def status(self, *, enabled: bool | None = None) -> dict[str, Any]:
        if enabled is None:
            enabled = bool(
                self.runtime and self.runtime.modules.is_enabled("headlights")
            )
        age = None if self._verified_at is None else time.monotonic() - self._verified_at
        state = self._verification
        if state == "verified" and (age is None or age > 15):
            state = "stale"
        power = self.lit if state == "verified" else None
        return {
            "verification": state,
            "last_verified_power": self._last_verified,
            "last_verified_age_s": age,
            "consecutive_failures": self._failures,
            "enabled": enabled,
            "automatic": True,
            "accessory": self.accessory,
            "backend": "homeclaw" if self.cli else "none",
            "ready": power is not None,
            "homeclaw_available": bool(self.cli),
            "homeclaw_reachable": {"verified": True, "unreachable": False}.get(state),
            "lit": power,
            "power": power,
            "last_error": self.last_error,
        }