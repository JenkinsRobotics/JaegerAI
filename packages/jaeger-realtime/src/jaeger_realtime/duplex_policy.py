"""Default-on full-duplex voice policy with clean automatic fallback to half-duplex."""

from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

from .engines import VoiceEngineRegistry

logger = logging.getLogger(__name__)

DuplexMode = Literal["full_duplex", "half_duplex"]
DEFAULT_CERT_FILENAME = "voice_duplex_cert.json"


@dataclass(frozen=True, slots=True)
class DuplexPolicyDecision:
    mode: DuplexMode
    reason: str
    certified: bool
    aec_available: bool
    engines_ready: bool
    receipt_path: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def default_cert_receipt_path() -> Path:
    """Resolve the standard path for the full-duplex hardware certification receipt."""
    override = (os.environ.get("JAEGER_VOICE_CERT_PATH") or "").strip()
    if override:
        return Path(override).expanduser()
    state_dir = (os.environ.get("JAEGER_STATE_DIR") or "").strip()
    base = Path(state_dir).expanduser() if state_dir else (Path.home() / ".jaeger")
    return base / DEFAULT_CERT_FILENAME


def load_cert_receipt(receipt_path: str | Path | None = None) -> tuple[dict[str, Any] | None, str]:
    """Load and validate a certification receipt JSON file."""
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
    return data, "certified"


def resolve_duplex_mode(
    *,
    receipt_path: str | Path | None = None,
    registry: VoiceEngineRegistry | None = None,
    aec_available: bool = True,
    env: dict[str, str] | None = None,
) -> DuplexPolicyDecision:
    """Decide whether full-duplex voice should be active, falling back cleanly to half-duplex."""
    environ = os.environ if env is None else env
    path_str = str(Path(receipt_path).expanduser() if receipt_path is not None else default_cert_receipt_path())

    explicit_mode = (environ.get("JAEGER_VOICE_DUPLEX_MODE") or "").strip().lower()
    if explicit_mode in ("full_duplex", "full", "on"):
        return DuplexPolicyDecision(
            mode="full_duplex",
            reason="env_override:JAEGER_VOICE_DUPLEX_MODE",
            certified=True,
            aec_available=aec_available,
            engines_ready=True,
            receipt_path=path_str,
        )
    if explicit_mode in ("half_duplex", "half", "off"):
        return DuplexPolicyDecision(
            mode="half_duplex",
            reason="env_override:JAEGER_VOICE_DUPLEX_MODE",
            certified=False,
            aec_available=aec_available,
            engines_ready=False,
            receipt_path=path_str,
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
        )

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
        )

    return DuplexPolicyDecision(
        mode="full_duplex",
        reason="certified_default_on",
        certified=True,
        aec_available=True,
        engines_ready=True,
        receipt_path=path_str,
    )


__all__ = [
    "DEFAULT_CERT_FILENAME",
    "DuplexMode",
    "DuplexPolicyDecision",
    "default_cert_receipt_path",
    "load_cert_receipt",
    "resolve_duplex_mode",
]
