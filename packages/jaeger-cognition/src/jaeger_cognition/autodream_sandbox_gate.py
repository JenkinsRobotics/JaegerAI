"""Decoupled fail-closed sandbox pre-promotion gate helpers for AutoDreamEngine.

Keeps `jaeger-cognition` strictly independent of `jaeger-skills` by communicating
exclusively through `SkillProbeProtocol` (e.g. `jaeger_skills.sandbox_probe_skill`).
"""

from __future__ import annotations

import json
import logging
import re
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

logger = logging.getLogger(__name__)

_FENCED_SCRIPT_RE = re.compile(r"```(python|py|sh|bash|zsh)\s*\n(.*?)```", re.IGNORECASE | re.DOTALL)


@runtime_checkable
class SkillProbeProtocol(Protocol):
    """Decoupled sandbox probe protocol (e.g. `jaeger_skills.sandbox_probe_skill`)."""

    def __call__(self, skill_dir: Path) -> Any: ...


def materialize_skill_candidate(
    root: Path,
    slug: str,
    content_md: str,
    scripts: Mapping[str, str] | None = None,
) -> Path:
    """Write a candidate SKILL.md and any embedded or explicit scripts into an isolated temp dir."""
    safe_slug = re.sub(r"[^a-z0-9]+", "-", (slug or "").lower()).strip("-")[:42].strip("-") or "improvement"
    skill_dir = root / safe_slug
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(str(content_md or ""), encoding="utf-8")

    scripts_dir = skill_dir / "scripts"
    idx = 0
    for match in _FENCED_SCRIPT_RE.finditer(str(content_md or "")):
        lang = match.group(1).lower()
        body = match.group(2).strip()
        if not body:
            continue
        idx += 1
        ext = ".py" if lang in ("python", "py") else ".sh"
        scripts_dir.mkdir(parents=True, exist_ok=True)
        (scripts_dir / f"embedded_{idx}{ext}").write_text(body + "\n", encoding="utf-8")

    if scripts:
        for rel_name, body in scripts.items():
            clean_name = Path(str(rel_name)).name
            if not clean_name or clean_name in (".", ".."):
                continue
            scripts_dir.mkdir(parents=True, exist_ok=True)
            (scripts_dir / clean_name).write_text(str(body), encoding="utf-8")
    return skill_dir


def normalize_probe_result(result: Any) -> tuple[bool, str, dict[str, Any]]:
    """Fail-closed normalization of a `skill_probe_fn` return value."""
    if result is None:
        return False, "BLOCK", {"verdict": "BLOCK", "safe": False, "error": "probe returned None"}
    if isinstance(result, tuple) and len(result) == 2 and isinstance(result[0], bool):
        ok, detail = result
        verdict = "PASS" if ok else "BLOCK"
        return ok, verdict, {"verdict": verdict, "safe": ok, "detail": str(detail)}
    if hasattr(result, "to_dict") and callable(result.to_dict):
        raw = result.to_dict()
        if isinstance(raw, Mapping):
            verdict = str(raw.get("verdict") or ("PASS" if raw.get("safe") is True else "BLOCK")).upper()
            safe = raw.get("safe") is True and verdict in ("PASS", "WARN")
            return safe, verdict, dict(raw)
    if isinstance(result, Mapping):
        verdict = str(result.get("verdict") or ("PASS" if result.get("safe") is True else "BLOCK")).upper()
        safe = result.get("safe") is True and verdict in ("PASS", "WARN")
        return safe, verdict, dict(result)
    if hasattr(result, "safe"):
        verdict = str(getattr(result, "verdict", "PASS" if result.safe is True else "BLOCK")).upper()
        safe = result.safe is True and verdict in ("PASS", "WARN")
        return safe, verdict, {"verdict": verdict, "safe": safe}
    return False, "BLOCK", {
        "verdict": "BLOCK",
        "safe": False,
        "error": f"unrecognized probe result: {type(result).__name__}",
    }


def run_sandbox_probe_gate(
    *,
    proposal_id: str,
    slug: str,
    content_md: str,
    skill_probe_fn: SkillProbeProtocol | Callable[[Path], Any] | None,
    scripts: Mapping[str, str] | None = None,
) -> tuple[bool, str, dict[str, Any], str]:
    """Execute `skill_probe_fn` in an isolated temp dir with fail-closed error handling.

    Returns `(safe, verdict, report_dict, error_message)`.
    """
    if skill_probe_fn is None:
        report = {"verdict": "MISSING_PROBE", "safe": False, "error": "skill_probe_fn not configured"}
        return False, "MISSING_PROBE", report, "Mandatory skill_probe_fn is not configured; refusing promotion."

    try:
        with tempfile.TemporaryDirectory(prefix="autodream_skill_probe_") as td:
            skill_dir = materialize_skill_candidate(Path(td), slug, content_md, scripts=scripts)
            raw_result = skill_probe_fn(skill_dir)
    except Exception as exc:
        logger.warning("AutoDream sandbox probe raised for %s: %s", proposal_id, exc, exc_info=True)
        report = {"verdict": "ERROR", "safe": False, "error": f"{type(exc).__name__}: {exc}"}
        return False, "ERROR", report, f"Sandbox probe raised: {exc}"

    safe, verdict, report = normalize_probe_result(raw_result)
    if not safe:
        return False, verdict, report, f"Sandbox probe blocked skill promotion ({verdict})."
    return True, verdict, report, ""



LEARNING_LOOP_PROPOSAL_KINDS = frozenset({"capability_gap_skill", "status_learning_gap"})


def has_passing_independent_verification(prop: Mapping[str, Any]) -> bool:
    """Fail-closed check: learning-loop proposals must carry independent_verification.passed == True."""
    if str(prop.get("kind") or "") not in LEARNING_LOOP_PROPOSAL_KINDS:
        return True
    try:
        rep = json.loads(str(prop.get("sandbox_report_json") or "{}"))
    except (ValueError, TypeError):
        logger.debug("Unreadable sandbox_report_json; treating verification receipt as missing", exc_info=True)
        return False
    iv = rep.get("independent_verification") if isinstance(rep, Mapping) else None
    return isinstance(iv, Mapping) and iv.get("passed") is True


def merge_preserved_independent_verification(
    kind: str, previous_report_json: str, report: Mapping[str, Any]
) -> dict[str, Any]:
    """Keep a learning-loop proposal's stored independent_verification receipt when a probe report replaces it."""
    merged = dict(report)
    if str(kind or "") not in LEARNING_LOOP_PROPOSAL_KINDS or "independent_verification" in merged:
        return merged
    try:
        prev = json.loads(str(previous_report_json or "{}"))
    except (ValueError, TypeError):
        return merged
    if isinstance(prev, Mapping) and "independent_verification" in prev:
        merged["independent_verification"] = prev["independent_verification"]
    return merged


__all__ = [
    "LEARNING_LOOP_PROPOSAL_KINDS",
    "SkillProbeProtocol",
    "has_passing_independent_verification",
    "materialize_skill_candidate",
    "merge_preserved_independent_verification",
    "normalize_probe_result",
    "run_sandbox_probe_gate",
]
