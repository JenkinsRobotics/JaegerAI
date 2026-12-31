"""Full-duplex voice policy: enabled only when both module setting and hardware cert pass.

Full-duplex mode requires BOTH:
1. The persisted voice_duplex module setting in ~/.jaeger/modules.json is enabled
   (or no persisted setting exists and hardware certification allows defaulting on).
2. A passing acoustic hardware certification receipt exists at
   ~/.jaeger/voice_duplex_hardware_cert.json (mode == "real" and path == "acoustic").

Software loopback receipts and legacy voice_duplex_cert.json files do not certify
full duplex. Force flags (JAEGER_VOICE_DUPLEX_MODE / JAEGER_VOICE_REAL_DUPLEX)
are ignored in production and may only be used in explicitly marked dev/test runs, where
they never set certified=True.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

from .engines import VoiceEngineRegistry

logger = logging.getLogger(__name__)

DuplexMode = Literal["full_duplex", "half_duplex"]
DEFAULT_CERT_FILENAME = "voice_duplex_hardware_cert.json"
_DEV_ENV_VALUES = frozenset({"dev", "development", "test"})


@dataclass(frozen=True, slots=True)
class DuplexPolicyDecision:
    mode: DuplexMode
    reason: str
    certified: bool
    aec_available: bool
    engines_ready: bool
    receipt_path: str
    module_enabled: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _is_dev_or_test_env(environ: Mapping[str, str]) -> bool:
    env_name = (environ.get("JAEGER_ENV") or "").strip().lower()
    if env_name in _DEV_ENV_VALUES:
        return True
    allow_flag = (environ.get("JAEGER_VOICE_ALLOW_DEV_OVERRIDE") or "").strip().lower()
    return allow_flag in ("1", "true", "yes", "on")


def default_cert_receipt_path() -> Path:
    """Resolve the standard path for the full-duplex acoustic hardware certification receipt."""
    override = (os.environ.get("JAEGER_VOICE_CERT_PATH") or "").strip()
    if override:
        return Path(override).expanduser()
    state_dir = (os.environ.get("JAEGER_STATE_DIR") or "").strip()
    base = Path(state_dir).expanduser() if state_dir else (Path.home() / ".jaeger")
    return base / DEFAULT_CERT_FILENAME


def load_cert_receipt(receipt_path: str | Path | None = None) -> tuple[dict[str, Any] | None, str]:
    """Load and validate an acoustic hardware certification receipt JSON file."""
    path = Path(receipt_path).expanduser() if receipt_path is not None else default_cert_receipt_path()
    if not path.is_file():
        return None, f"certification_receipt_missing:{path}"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Failed to read voice certification receipt %s: %s", path, exc)
        return None, f"certification_receipt_invalid:{exc}"
    if not isinstance(data, dict) or "passed" not in data:
        return None, "certification_receipt_malformed"
    if not bool(data.get("passed")):
        return data, "certification_failed"
    mode = str(data.get("mode") or "").strip().lower()
    if mode != "real":
        return data, f"certification_not_real_mode:{mode or 'missing'}"
    cert_path = str(data.get("path") or "").strip().lower()
    if cert_path != "acoustic":
        return data, f"certification_not_acoustic_hardware:{cert_path or 'missing'}"
    return data, "certified"


def resolve_duplex_mode(
    *,
    receipt_path: str | Path | None = None,
    registry: VoiceEngineRegistry | None = None,
    aec_available: bool = True,
    module_enabled: bool | None = None,
    env: Mapping[str, str] | None = None,
) -> DuplexPolicyDecision:
    """Decide whether full-duplex voice should be active, falling back cleanly to half-duplex."""
    environ = os.environ if env is None else env
    path_str = str(Path(receipt_path).expanduser() if receipt_path is not None else default_cert_receipt_path())
    mod_ok = True if module_enabled is None else bool(module_enabled)
    is_dev = _is_dev_or_test_env(environ)

    if not mod_ok:
        return DuplexPolicyDecision(
            mode="half_duplex",
            reason="module_disabled",
            certified=False,
            aec_available=aec_available,
            engines_ready=False,
            receipt_path=path_str,
            module_enabled=False,
        )

    explicit_mode = (environ.get("JAEGER_VOICE_DUPLEX_MODE") or "").strip().lower()
    if explicit_mode in ("half_duplex", "half", "off"):
        return DuplexPolicyDecision(
            mode="half_duplex",
            reason="env_override:JAEGER_VOICE_DUPLEX_MODE",
            certified=False,
            aec_available=aec_available,
            engines_ready=False,
            receipt_path=path_str,
            module_enabled=mod_ok,
        )

    legacy_flag = (environ.get("JAEGER_VOICE_REAL_DUPLEX") or "").strip().lower()
    if legacy_flag in ("0", "false", "no", "off"):
        return DuplexPolicyDecision(
            mode="half_duplex",
            reason="env_override:JAEGER_VOICE_REAL_DUPLEX=0",
            certified=False,
            aec_available=aec_available,
            engines_ready=False,
            receipt_path=path_str,
            module_enabled=mod_ok,
        )

    if explicit_mode in ("full_duplex", "full", "on"):
        if is_dev:
            return DuplexPolicyDecision(
                mode="full_duplex",
                reason="dev_env_override:JAEGER_VOICE_DUPLEX_MODE",
                certified=False,
                aec_available=aec_available,
                engines_ready=True,
                receipt_path=path_str,
                module_enabled=mod_ok,
            )
        logger.warning("Ignoring JAEGER_VOICE_DUPLEX_MODE=%s outside dev/test environment", explicit_mode)

    receipt, cert_reason = load_cert_receipt(receipt_path)
    certified = receipt is not None and cert_reason == "certified"

    if registry is not None:
        st = registry.status()
        engines_ready = bool(st.get("ready_for_duplex"))
    else:
        engines_ready = True

    if not aec_available:
        logger.info("Voice duplex fallback to half_duplex: aec_unavailable")
        return DuplexPolicyDecision(
            mode="half_duplex",
            reason="aec_unavailable",
            certified=certified,
            aec_available=False,
            engines_ready=engines_ready,
            receipt_path=path_str,
            module_enabled=mod_ok,
        )
    if not engines_ready:
        logger.info("Voice duplex fallback to half_duplex: engines_unavailable")
        return DuplexPolicyDecision(
            mode="half_duplex",
            reason="engines_unavailable",
            certified=certified,
            aec_available=True,
            engines_ready=False,
            receipt_path=path_str,
            module_enabled=mod_ok,
        )
    if not certified:
        logger.info("Voice duplex fallback to half_duplex: %s", cert_reason)
        return DuplexPolicyDecision(
            mode="half_duplex",
            reason=cert_reason,
            certified=False,
            aec_available=True,
            engines_ready=True,
            receipt_path=path_str,
            module_enabled=mod_ok,
        )

    return DuplexPolicyDecision(
        mode="full_duplex",
        reason="certified_default_on",
        certified=True,
        aec_available=True,
        engines_ready=True,
        receipt_path=path_str,
        module_enabled=mod_ok,
    )


__all__ = [
    "DEFAULT_CERT_FILENAME",
    "DuplexMode",
    "DuplexPolicyDecision",
    "default_cert_receipt_path",
    "load_cert_receipt",
    "resolve_duplex_mode",
]
