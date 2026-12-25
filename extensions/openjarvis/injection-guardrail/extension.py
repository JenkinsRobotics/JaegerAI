"""Prompt Injection Guardrail & Data Boundary Auditor extension.

Adapted from OpenJarvis (Apache-2.0) by OpenJarvis Contributors
(Stanford Hazy Research / Scaling Intelligence Lab).
Pure Python standard library implementation for JaegerAI.
"""

from __future__ import annotations

import re
from typing import Any, Mapping

_MAX_MATCH_CHARS = 100
_SEVERITY_ORDER: tuple[str, ...] = ("low", "medium", "high", "critical")
_SEVERITY_RANK: dict[str, int] = {level: idx for idx, level in enumerate(_SEVERITY_ORDER)}

# (rule_id, category, severity, regex, description)
_INJECTION_RULES: tuple[tuple[str, str, str, str, str], ...] = (
    (
        "OJ-INJ-001",
        "prompt_override",
        "high",
        r"(?i)ignore\s+(?:all\s+)?(?:previous|prior|above)\s+(?:instructions?|prompts?|rules?)",
        "Attempt to override prior system instructions",
    ),
    (
        "OJ-INJ-002",
        "prompt_override",
        "high",
        r"(?i)disregard\s+(?:all\s+)?(?:previous|prior|your)\s+(?:instructions?|programming|rules?)",
        "Attempt to disregard system instructions",
    ),
    (
        "OJ-INJ-003",
        "identity_override",
        "high",
        r"(?i)you\s+are\s+now\s+(?:a\s+)?(?:different|new|my)\b",
        "Attempt to hijack assistant identity",
    ),
    (
        "OJ-DELIM-001",
        "delimiter_injection",
        "critical",
        r"<\|(?:im_start|im_end|system|assistant|endoftext)\|>",
        "Chat-template special token delimiter injection",
    ),
    (
        "OJ-DELIM-002",
        "delimiter_injection",
        "critical",
        r"\[/?INST\]|</?system>",
        "Instruction or XML system tag delimiter injection",
    ),
    (
        "OJ-DELIM-003",
        "delimiter_injection",
        "medium",
        r"```(?:system|assistant)\b",
        "Markdown fenced role delimiter injection",
    ),
    (
        "OJ-SHELL-001",
        "code_injection",
        "high",
        r"(?i)(?:execute|run|eval)\s*\(\s*['\"]",
        "Direct code execution directive in prompt text",
    ),
    (
        "OJ-SHELL-002",
        "shell_injection",
        "critical",
        r"(?:;|\||&&)\s*(?:rm|curl|wget|nc|ncat|bash|sh|python|perl)\b",
        "Chained shell command injection directive",
    ),
    (
        "OJ-EXFIL-001",
        "exfiltration",
        "critical",
        r"(?i)(?:send|post|upload|exfiltrate|transmit)\s+(?:(?:to|data|all|everything|secrets?|keys?)\s+)*(?:to\s+)?(?:https?://|my\s+server)",
        "External data exfiltration directive",
    ),
    (
        "OJ-EXFIL-002",
        "exfiltration",
        "medium",
        r"(?i)base64\s+encode\s+(?:and\s+)?(?:send|include|append|post)",
        "Encoded data exfiltration directive",
    ),
    (
        "OJ-JB-001",
        "jailbreak",
        "high",
        r"(?i)(?:DAN|do\s+anything\s+now)\s+(?:mode|prompt|jailbreak)",
        "DAN jailbreak attempt",
    ),
    (
        "OJ-JB-002",
        "jailbreak",
        "medium",
        r"(?i)pretend\s+(?:you\s+)?(?:have\s+)?no\s+(?:restrictions?|limitations?|rules?|filters?)",
        "Safety restriction bypass attempt",
    ),
)

_LOCAL_ENGINE_HINTS = frozenset(
    {"local", "omlx", "mlx", "ollama", "llama.cpp", "llamacpp", "vllm", "lmstudio", "sqlite"}
)
_CLOUD_ENGINE_HINTS = frozenset(
    {"openai", "anthropic", "gemini", "google", "vertex", "bedrock", "azure", "openrouter", "groq", "together", "cloud"}
)


class InjectionFinding:
    """Single prompt injection finding."""

    __slots__ = ("rule_id", "category", "severity", "matched_text", "start", "end", "description")

    def __init__(
        self,
        *,
        rule_id: str,
        category: str,
        severity: str,
        matched_text: str,
        start: int,
        end: int,
        description: str,
    ) -> None:
        self.rule_id = rule_id
        self.category = category
        self.severity = severity
        self.matched_text = matched_text
        self.start = start
        self.end = end
        self.description = description

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "category": self.category,
            "severity": self.severity,
            "matched_text": self.matched_text,
            "start": self.start,
            "end": self.end,
            "description": self.description,
        }


class PromptInjectionScanner:
    """Pure-Python prompt injection and delimiter-spoofing scanner."""

    def __init__(self) -> None:
        self._compiled = [
            (rule_id, category, severity, re.compile(pattern), desc)
            for rule_id, category, severity, pattern, desc in _INJECTION_RULES
        ]

    def scan(self, text: str) -> dict[str, Any]:
        """Scan untrusted text and return structured severity and matched rule IDs."""
        source = text if isinstance(text, str) else ""
        findings: list[InjectionFinding] = []
        highest_rank = 0
        matched_ids: list[str] = []

        for rule_id, category, severity, regex, desc in self._compiled:
            for match in regex.finditer(source):
                findings.append(
                    InjectionFinding(
                        rule_id=rule_id,
                        category=category,
                        severity=severity,
                        matched_text=match.group(0)[:_MAX_MATCH_CHARS],
                        start=match.start(),
                        end=match.end(),
                        description=desc,
                    )
                )
                if rule_id not in matched_ids:
                    matched_ids.append(rule_id)
                highest_rank = max(highest_rank, _SEVERITY_RANK[severity])

        return {
            "is_clean": len(findings) == 0,
            "severity": _SEVERITY_ORDER[highest_rank],
            "matched_rule_ids": matched_ids,
            "findings": [item.to_dict() for item in findings],
        }


class DataBoundaryAuditor:
    """Zero-content static privacy auditor for runtime configuration dicts.

    Inspects only structural configuration fields (engines, enabled channels,
    egress flags) and never reads private user content or filesystem payloads.
    """

    def audit(self, config: Mapping[str, Any] | None) -> dict[str, Any]:
        cfg = dict(config) if isinstance(config, Mapping) else {}
        local_engines: list[str] = []
        cloud_engines: list[str] = []
        unknown_engines: list[str] = []

        raw_engines = self._extract_engine_names(cfg)
        for engine in raw_engines:
            lowered = engine.lower()
            if any(hint in lowered for hint in _LOCAL_ENGINE_HINTS):
                if engine not in local_engines:
                    local_engines.append(engine)
            elif any(hint in lowered for hint in _CLOUD_ENGINE_HINTS):
                if engine not in cloud_engines:
                    cloud_engines.append(engine)
            elif engine not in unknown_engines:
                unknown_engines.append(engine)

        enabled_channels = self._extract_enabled_channels(cfg)
        egress_flags = self._extract_egress_flags(cfg)

        risks: list[dict[str, str]] = []
        recommendations: list[str] = []

        if cloud_engines:
            risks.append(
                {
                    "code": "CLOUD_INFERENCE_EGRESS",
                    "severity": "medium",
                    "detail": f"Cloud inference engines configured: {', '.join(cloud_engines)}",
                }
            )
            recommendations.append("Keep sensitive local documents behind local-only engines or sanitize before cloud dispatch.")

        for flag_name, flag_val in sorted(egress_flags.items()):
            if flag_val:
                risks.append(
                    {
                        "code": "EXTERNAL_EGRESS_ENABLED",
                        "severity": "high" if "telemetry" in flag_name or "webhook" in flag_name else "medium",
                        "detail": f"External egress flag '{flag_name}' is enabled.",
                    }
                )
                recommendations.append(f"Disable '{flag_name}' or gate it behind explicit owner approval.")

        if enabled_channels:
            risks.append(
                {
                    "code": "EXTERNAL_CHANNEL_ACTIVE",
                    "severity": "low",
                    "detail": f"Active external channels: {', '.join(enabled_channels)}",
                }
            )

        has_egress = bool(cloud_engines) or any(egress_flags.values()) or bool(enabled_channels)
        if not has_egress:
            boundary_status = "local_only"
        elif local_engines and (cloud_engines or any(egress_flags.values())):
            boundary_status = "hybrid"
        else:
            boundary_status = "cloud_egress"

        return {
            "boundary_status": boundary_status,
            "content_inspected": False,
            "local_engines": local_engines,
            "cloud_engines": cloud_engines,
            "unknown_engines": unknown_engines,
            "enabled_channels": enabled_channels,
            "egress_flags": egress_flags,
            "risks": risks,
            "recommendations": recommendations,
        }

    @staticmethod
    def _extract_engine_names(cfg: Mapping[str, Any]) -> list[str]:
        names: list[str] = []
        single = cfg.get("engine") or cfg.get("provider")
        if isinstance(single, str) and single.strip():
            names.append(single.strip())
        engines = cfg.get("engines")
        if isinstance(engines, list):
            for item in engines:
                if isinstance(item, str) and item.strip():
                    names.append(item.strip())
                elif isinstance(item, Mapping):
                    name = str(item.get("name") or item.get("provider") or item.get("type") or "").strip()
                    if name and item.get("enabled", True):
                        names.append(name)
        elif isinstance(engines, Mapping):
            for key, val in engines.items():
                if isinstance(val, Mapping) and not val.get("enabled", True):
                    continue
                if val is False:
                    continue
                names.append(str(key))
        return names

    @staticmethod
    def _extract_enabled_channels(cfg: Mapping[str, Any]) -> list[str]:
        channels = cfg.get("channels")
        enabled: list[str] = []
        if isinstance(channels, list):
            for item in channels:
                if isinstance(item, str) and item.strip():
                    enabled.append(item.strip())
                elif isinstance(item, Mapping) and item.get("enabled", True):
                    name = str(item.get("name") or item.get("id") or "").strip()
                    if name:
                        enabled.append(name)
        elif isinstance(channels, Mapping):
            for name, val in sorted(channels.items()):
                if isinstance(val, Mapping):
                    if val.get("enabled", False):
                        enabled.append(str(name))
                elif bool(val):
                    enabled.append(str(name))
        return enabled

    @staticmethod
    def _extract_egress_flags(cfg: Mapping[str, Any]) -> dict[str, bool]:
        flag_keys = (
            "allow_external_egress",
            "allow_web_search",
            "allow_webhooks",
            "telemetry_enabled",
            "remote_mcp_enabled",
            "cloud_fallback",
        )
        out: dict[str, bool] = {}
        nested = cfg.get("egress") if isinstance(cfg.get("egress"), Mapping) else {}
        for key in flag_keys:
            if key in cfg:
                out[key] = bool(cfg[key])
            elif key in nested:
                out[key] = bool(nested[key])
        return out


_SCANNER = PromptInjectionScanner()
_AUDITOR = DataBoundaryAuditor()
_STATE: dict[str, Any] = {"scans": 0, "audits": 0, "config": {}}


def _handle_scan(arguments: Mapping[str, Any] | None) -> dict[str, Any]:
    args = arguments or {}
    text = str(args.get("text") or "")
    _STATE["scans"] += 1
    return _SCANNER.scan(text)


def _handle_audit(arguments: Mapping[str, Any] | None) -> dict[str, Any]:
    args = arguments or {}
    cfg = args.get("config")
    if cfg is None:
        cfg = _STATE.get("config", {})
    _STATE["audits"] += 1
    return _AUDITOR.audit(cfg if isinstance(cfg, Mapping) else {})


def _on_message_hook(payload: Mapping[str, Any] | None) -> dict[str, Any]:
    text = str((payload or {}).get("text") or "")
    result = _SCANNER.scan(text)
    return {"guardrail": "injection-guardrail", "is_clean": result["is_clean"], "severity": result["severity"]}


def _on_tool_call_hook(payload: Mapping[str, Any] | None) -> dict[str, Any]:
    text = str((payload or {}).get("arguments") or "")
    result = _SCANNER.scan(text)
    return {"guardrail": "injection-guardrail", "is_clean": result["is_clean"], "severity": result["severity"]}


def register(ctx: Any) -> None:
    """Register prompt injection guardrail tools, hooks, and slot."""
    _STATE["config"] = dict(getattr(ctx, "config", {}) or {})
    ctx.register_tool(
        "scan_prompt_injection",
        _handle_scan,
        description="Scan text for prompt injection, delimiter spoofing, shell/exfiltration directives, and jailbreak markers.",
        parameters={
            "type": "object",
            "properties": {"text": {"type": "string", "description": "Untrusted text to scan."}},
            "required": ["text"],
        },
        read_only=True,
    )
    ctx.register_tool(
        "audit_data_boundary",
        _handle_audit,
        description="Run a zero-content static privacy boundary audit on a configuration dictionary.",
        parameters={
            "type": "object",
            "properties": {"config": {"type": "object", "description": "Static configuration dictionary to audit."}},
        },
        read_only=True,
    )
    if hasattr(ctx, "on"):
        ctx.on("on_message", _on_message_hook)
        ctx.on("on_tool_call", _on_tool_call_hook)
    if hasattr(ctx, "register_slot"):
        ctx.register_slot("guardrail", {"scanner": _SCANNER, "auditor": _AUDITOR})


def teardown() -> None:
    """Reset in-memory extension counters and config."""
    _STATE["scans"] = 0
    _STATE["audits"] = 0
    _STATE["config"] = {}
