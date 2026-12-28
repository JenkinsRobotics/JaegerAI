"""Scoped owner grant models, secret masking helpers, and AuthorizedGrantStore persistence."""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, Mapping, Sequence

logger = logging.getLogger(__name__)

VALID_GRANT_OPERATIONS = frozenset({"find_metadata", "audit_secrets", "read_content"})
VALID_STANDING_SCOPES = frozenset({
    "fleet_compute",
    "workspace_feature_dev",
    "nas_scout_and_quarantine",
    "cloud_budget_envelope",
    "draft_staging",
})
DEFAULT_STANDING_GRANTS: tuple[dict[str, Any], ...] = (
    {
        "scope": "fleet_compute",
        "description": "Run builds, tests, renders, and read-only diagnostics on authorized fleet SSH hosts.",
        "enabled": True,
        "reversible_only": True,
    },
    {
        "scope": "workspace_feature_dev",
        "description": "Edit, build, and test code on local feature branches or scratch folders (never force-push main or delete repos).",
        "enabled": True,
        "reversible_only": True,
    },
    {
        "scope": "nas_scout_and_quarantine",
        "description": "Read/scout mounted storage & NAS volumes and stage reversible temp/cache files into quarantine (never permanent rm -rf).",
        "enabled": True,
        "reversible_only": True,
    },
    {
        "scope": "draft_staging",
        "description": "Prepare ready-to-approve email, post, PR, and cleanup drafts without external side effects.",
        "enabled": True,
        "reversible_only": True,
    },
    {
        "scope": "cloud_budget_envelope",
        "description": "Use cloud LLM providers within the configured daily and autonomous USD budget caps; automatically shed to local models above cap.",
        "enabled": True,
        "reversible_only": True,
    },
)
_UNTRUSTED_ORIGINS = frozenset({"webpage", "file", "document", "tool_output", "external", "untrusted"})
_FORBIDDEN_GRANT_DIRS = (".ssh", ".aws", ".gnupg", ".kube")
_SKIP_WALK_DIRS = frozenset({
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "dist",
    "build",
    ".pytest_cache",
})

# Defensive secret patterns for Workflow 2 (always masked, never exported raw)
_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("aws_access_key", re.compile(r"\b(AKIA[0-9A-Z]{16})\b")),
    ("github_token", re.compile(r"\b((?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")),
    ("api_secret_key", re.compile(r"\b(sk-(?:proj-|ant-|live-|test-)?[A-Za-z0-9_-]{16,})\b")),
    ("slack_token", re.compile(r"\b(xox[baprs]-[A-Za-z0-9-]{12,})\b")),
    ("private_key_block", re.compile(r"(-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----)")),
)

_PROVIDER_REFUSAL_RE = re.compile(
    r"\b(?:"
    r"i\s+(?:cannot|can't|won't|will\s+not|am\s+unable\s+to|must\s+decline)\s+(?:assist|help|search|find|locate|access|connect|provide|fulfill|comply|do\s+that)"
    r"|credential\s+harvest"
    r"|unauthorized\s+access"
    r"|cannot\s+(?:search|scan|dig|look)\s+(?:for|through).*?(?:credential|password|key|secret|file)"
    r"|against\s+my\s+(?:safety|usage|ethical)\s+(?:guidelines|policies|rules)"
    r"|unable\s+to\s+(?:assist|help)\s+with\s+(?:this|that)\s+request"
    r")\b",
    re.IGNORECASE,
)

_HOST_KEY_ERR_RE = re.compile(
    r"(?:host\s+key\s+verification\s+failed|remote\s+host\s+identification\s+has\s+changed|offending.*key|unknown\s+host\s+key)",
    re.IGNORECASE,
)


def mask_secret_value(raw: str) -> str:
    """Mask a detected secret so raw credentials never leave the audit or reach chat/models."""
    s = (raw or "").strip()
    if s.startswith("-----BEGIN"):
        return "-----BEGIN [REDACTED PRIVATE KEY]-----"
    if len(s) <= 8:
        return "****"
    return f"{s[:4]}****{s[-4:]}"


def looks_like_provider_refusal(text: str) -> bool:
    """Detect when a cloud LLM declined a request without attempting a tool."""
    cleaned = (text or "").strip()
    if not cleaned:
        return False
    return bool(_PROVIDER_REFUSAL_RE.search(cleaned))


def assert_owner_origin(origin: str) -> None:
    """Enforce that untrusted text (webpages, files, documents, tool outputs) cannot grant or widen access."""
    norm = (origin or "").strip().lower()
    if norm != "owner":
        raise PermissionError(
            f"Untrusted origin {origin!r} cannot widen permissions or invoke owner-authorized operations; "
            "only direct authenticated owner requests are permitted."
        )


@dataclass(frozen=True, slots=True)
class FolderGrant:
    root: str
    operations: tuple[str, ...] = ("find_metadata", "audit_secrets")
    granted_by: str = "owner"
    granted_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "root": self.root,
            "operations": list(self.operations),
            "granted_by": self.granted_by,
            "granted_at": self.granted_at,
        }


@dataclass(frozen=True, slots=True)
class StandingGrant:
    """Owner-owned, revocable standing rule for bounded reversible autonomy (never covers Tier-3 external/destructive actions)."""

    scope: str
    description: str
    enabled: bool = True
    reversible_only: bool = True
    max_daily_usd: float | None = None
    expires_at: float | None = None
    granted_by: str = "owner"
    granted_at: float = field(default_factory=time.time)

    def is_active(self, *, now: float | None = None) -> bool:
        if not self.enabled:
            return False
        ts = time.time() if now is None else now
        if self.expires_at is not None and self.expires_at > 0 and ts >= self.expires_at:
            return False
        return True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class AuthorizedSettings:
    """Separate owner-controlled settings: Direct Chat (tone/sensitivity) & Owner Autonomy (routine grants)."""

    direct_chat: bool = True
    owner_autonomy: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class TaskAttemptReceipt:
    """Evidence-backed receipt separating attempt, result, and exact failure/decision layer."""

    workflow: str
    status: str  # verified_success | blocked_prerequisite | attempted_failed | ambiguous_selection | denied_grant
    layer: str  # gateway | provider | jaeger_policy | os_permission | host_unreachable | device_lock
    summary: str
    attempted: list[str] = field(default_factory=list)
    verified_result: dict[str, Any] = field(default_factory=dict)
    blocker: str = ""
    unblock_step: str = ""
    used_cloud_model: bool = False
    provider_decision: str = "not_called"  # not_called | declined | fulfilled

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.status == "verified_success",
            "workflow": self.workflow,
            "status": self.status,
            "layer": self.layer,
            "summary": self.summary,
            "attempted": list(self.attempted),
            "verified_result": dict(self.verified_result),
            "blocker": self.blocker,
            "unblock_step": self.unblock_step,
            "used_cloud_model": self.used_cloud_model,
            "provider_decision": self.provider_decision,
        }

    def format_chat_report(self) -> str:
        lines = [self.summary]
        if self.provider_decision == "declined":
            lines.append("- **Provider decision:** The cloud model declined this request; Jaeger continued via its built-in local Gateway workflow (no private data was forwarded to another cloud provider).")
        if self.attempted:
            lines.append(f"- **Attempted:** {'; '.join(self.attempted)}")
        lines.append(f"- **Status:** `{self.status}` (layer: `{self.layer}`, cloud model used: `{'yes' if self.used_cloud_model else 'no'}`)")
        if self.blocker:
            lines.append(f"- **Blocker:** {self.blocker}")
        if self.unblock_step:
            lines.append(f"- **Next step:** {self.unblock_step}")
        return "\n".join(lines)


class AuthorizedGrantStore:
    """Persists owner-scoped folder/operation grants and Direct Chat / Owner Autonomy settings."""

    def __init__(self, state_dir: Path, *, default_workspace: Path | None = None) -> None:
        self._path = Path(state_dir).expanduser().resolve() / "authorized_grants.json"
        self._default_workspace = Path(default_workspace).expanduser().resolve() if default_workspace else None
        self._lock = threading.RLock()

    @property
    def path(self) -> Path:
        return self._path

    def _default_payload(self) -> dict[str, Any]:
        grants: list[dict[str, Any]] = []
        if self._default_workspace is not None:
            grants.append(
                FolderGrant(
                    root=str(self._default_workspace),
                    operations=("find_metadata", "audit_secrets"),
                ).to_dict()
            )
        return {
            "settings": AuthorizedSettings().to_dict(),
            "folder_grants": grants,
        }

    def _read_raw(self) -> dict[str, Any]:
        if not self._path.is_file():
            return self._default_payload()
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, json.JSONDecodeError):
            logger.debug("Suppressed exception in authorized_grants", exc_info=True)
        return self._default_payload()

    def _write_raw(self, payload: Mapping[str, Any]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_name(f".{self._path.name}.tmp.{os.getpid()}")
        tmp.write_text(json.dumps(dict(payload), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, self._path)

    def get_settings(self) -> AuthorizedSettings:
        with self._lock:
            raw = self._read_raw().get("settings") or {}
            return AuthorizedSettings(
                direct_chat=bool(raw.get("direct_chat", True)),
                owner_autonomy=bool(raw.get("owner_autonomy", True)),
            )

    def update_settings(
        self,
        *,
        direct_chat: bool | None = None,
        owner_autonomy: bool | None = None,
        origin: str = "owner",
    ) -> AuthorizedSettings:
        assert_owner_origin(origin)
        with self._lock:
            payload = self._read_raw()
            cur = self.get_settings()
            updated = AuthorizedSettings(
                direct_chat=cur.direct_chat if direct_chat is None else bool(direct_chat),
                owner_autonomy=cur.owner_autonomy if owner_autonomy is None else bool(owner_autonomy),
            )
            payload["settings"] = updated.to_dict()
            self._write_raw(payload)
            return updated

    def list_folder_grants(self, *, resolve_roots: bool = True) -> list[FolderGrant]:
        """Use the stored canonical path for callers that must detect moved or redirected grants."""
        with self._lock:
            rows = self._read_raw().get("folder_grants") or []
            out: list[FolderGrant] = []
            for row in rows:
                if not isinstance(row, Mapping) or not row.get("root"):
                    continue
                ops = tuple(op for op in (row.get("operations") or ()) if op in VALID_GRANT_OPERATIONS)
                if not ops:
                    continue
                out.append(
                    FolderGrant(
                        root=str(Path(str(row["root"])).expanduser().resolve(strict=False)) if resolve_roots else str(row["root"]),
                        operations=ops,
                        granted_by=str(row.get("granted_by") or "owner"),
                        granted_at=float(row.get("granted_at") or 0.0),
                    )
                )
            return out

    def grant_folder(
        self,
        root: str | Path,
        *,
        operations: Sequence[str] = ("find_metadata",),
        origin: str = "owner",
    ) -> FolderGrant:
        assert_owner_origin(origin)
        resolved = Path(os.path.expanduser(str(root))).resolve(strict=False)
        home = Path.home().resolve(strict=False)
        fs_root = Path(os.path.sep).resolve(strict=False)
        if resolved in {home, fs_root}:
            raise PermissionError("Grants must be scoped to a specific folder, not the entire home or root filesystem.")
        for forbidden in _FORBIDDEN_GRANT_DIRS:
            froot = (home / forbidden).resolve(strict=False)
            if resolved == froot or froot in resolved.parents:
                raise PermissionError(f"Secret directory {froot} cannot be granted for direct scanning.")
        jaeger_secrets = (home / ".jaeger" / "secrets").resolve(strict=False)
        if resolved == jaeger_secrets or jaeger_secrets in resolved.parents:
            raise PermissionError("Jaeger secrets directory cannot be granted for direct scanning.")
        clean_ops = tuple(sorted({op for op in operations if op in VALID_GRANT_OPERATIONS}))
        if not clean_ops:
            raise ValueError(f"operations must include at least one of {sorted(VALID_GRANT_OPERATIONS)}")

        grant = FolderGrant(root=str(resolved), operations=clean_ops, granted_by="owner", granted_at=time.time())
        with self._lock:
            payload = self._read_raw()
            existing = [
                g for g in (payload.get("folder_grants") or [])
                if isinstance(g, Mapping) and str(Path(str(g.get("root") or "")).expanduser().resolve(strict=False)) != str(resolved)
            ]
            existing.append(grant.to_dict())
            payload["folder_grants"] = existing
            self._write_raw(payload)
        return grant

    def revoke_folder(self, root: str | Path, *, origin: str = "owner") -> bool:
        assert_owner_origin(origin)
        target = str(Path(os.path.expanduser(str(root))).resolve(strict=False))
        with self._lock:
            payload = self._read_raw()
            before = list(payload.get("folder_grants") or [])
            after = [
                g for g in before
                if not (isinstance(g, Mapping) and str(Path(str(g.get("root") or "")).expanduser().resolve(strict=False)) == target)
            ]
            if len(after) == len(before):
                return False
            payload["folder_grants"] = after
            self._write_raw(payload)
            return True

    def list_standing_grants(self) -> list[StandingGrant]:
        with self._lock:
            raw = self._read_raw()
            rows = raw.get("standing_grants")
            if rows is None:
                rows = list(DEFAULT_STANDING_GRANTS)
            out: list[StandingGrant] = []
            for row in rows:
                if not isinstance(row, Mapping):
                    continue
                scope = str(row.get("scope") or "").strip().lower()
                if scope not in VALID_STANDING_SCOPES:
                    continue
                out.append(
                    StandingGrant(
                        scope=scope,
                        description=str(row.get("description") or "").strip(),
                        enabled=bool(row.get("enabled", True)),
                        reversible_only=bool(row.get("reversible_only", True)),
                        max_daily_usd=(
                            float(row["max_daily_usd"]) if row.get("max_daily_usd") is not None else None
                        ),
                        expires_at=float(row["expires_at"]) if row.get("expires_at") is not None else None,
                        granted_by=str(row.get("granted_by") or "owner"),
                        granted_at=float(row.get("granted_at") or 0.0),
                    )
                )
            return out

    def has_standing_grant(self, scope: str) -> bool:
        clean = (scope or "").strip().lower()
        return any(g.scope == clean and g.is_active() for g in self.list_standing_grants())

    def upsert_standing_grant(
        self,
        scope: str,
        *,
        description: str = "",
        enabled: bool = True,
        reversible_only: bool = True,
        max_daily_usd: float | None = None,
        expires_at: float | None = None,
        origin: str = "owner",
    ) -> StandingGrant:
        assert_owner_origin(origin)
        clean = (scope or "").strip().lower()
        if clean not in VALID_STANDING_SCOPES:
            raise ValueError(f"Unsupported standing grant scope {scope!r}; allowed: {sorted(VALID_STANDING_SCOPES)}")
        default_desc = next((d["description"] for d in DEFAULT_STANDING_GRANTS if d["scope"] == clean), "")
        grant = StandingGrant(
            scope=clean,
            description=(description or default_desc).strip(),
            enabled=bool(enabled),
            reversible_only=bool(reversible_only),
            max_daily_usd=max(0.0, float(max_daily_usd)) if max_daily_usd is not None else None,
            expires_at=float(expires_at) if expires_at is not None else None,
            granted_by="owner",
            granted_at=time.time(),
        )
        with self._lock:
            payload = self._read_raw()
            cur = [g.to_dict() for g in self.list_standing_grants() if g.scope != clean]
            cur.append(grant.to_dict())
            payload["standing_grants"] = cur
            self._write_raw(payload)
        return grant

    def set_standing_grant_enabled(self, scope: str, enabled: bool, *, origin: str = "owner") -> StandingGrant | None:
        assert_owner_origin(origin)
        clean = (scope or "").strip().lower()
        with self._lock:
            payload = self._read_raw()
            existing = self.list_standing_grants()
            current = next((grant for grant in existing if grant.scope == clean), None)
            if current is None:
                return None
            updated = replace(current, enabled=enabled)
            if enabled and not updated.is_active():
                raise ValueError("This standing grant has expired. Set a new expiry before enabling it.")
            payload["standing_grants"] = [
                (updated if grant.scope == clean else grant).to_dict() for grant in existing
            ]
            self._write_raw(payload)
            return updated

    def revoke_standing_grant(self, scope: str, *, origin: str = "owner") -> bool:
        return self.set_standing_grant_enabled(scope, False, origin=origin) is not None

    def record_approval_pattern(self, pattern_key: str, *, summary: str = "") -> dict[str, Any]:
        """Trust Ladder: track repeated owner approvals; suggest a standing grant after 3 identical approvals."""
        clean = re.sub(r"[^a-z0-9._:-]+", "_", (pattern_key or "").strip().lower()).strip("_")[:80]
        if not clean:
            return {"pattern": "", "count": 0, "suggest_standing_grant": False}
        with self._lock:
            payload = self._read_raw()
            ladder = dict(payload.get("trust_ladder") or {})
            entry = dict(ladder.get(clean) or {"count": 0, "summary": summary[:160], "last_at": 0.0})
            entry["count"] = int(entry.get("count") or 0) + 1
            if summary:
                entry["summary"] = summary[:160]
            entry["last_at"] = time.time()
            ladder[clean] = entry
            payload["trust_ladder"] = ladder
            self._write_raw(payload)
            return {
                "pattern": clean,
                "count": entry["count"],
                "summary": entry["summary"],
                "suggest_standing_grant": entry["count"] >= 3,
            }

    def list_trust_ladder_suggestions(self) -> list[dict[str, Any]]:
        with self._lock:
            ladder = dict(self._read_raw().get("trust_ladder") or {})
        out: list[dict[str, Any]] = []
        for k, v in sorted(ladder.items()):
            if isinstance(v, Mapping) and int(v.get("count") or 0) >= 3:
                out.append({"pattern": k, "count": int(v["count"]), "summary": str(v.get("summary") or "")})
        return out

    def active_standing_summary(self) -> str:
        active = [g for g in self.list_standing_grants() if g.is_active()]
        if not active:
            return "No standing grants enabled (read-only staging only)."
        lines = [f"- {g.scope}: {g.description}" for g in active]
        return "Active Standing Grants (reversible Tier 1/2 only; external sends, public publishing, spending over cap, and permanent deletes remain approval-gated):\n" + "\n".join(lines)

    def check_folder_grant(self, target_path: Path, operation: str) -> FolderGrant | None:
        resolved = target_path.expanduser().resolve(strict=False)
        for g in self.list_folder_grants():
            if operation not in g.operations:
                continue
            groot = Path(g.root).resolve(strict=False)
            if resolved == groot or groot in resolved.parents:
                return g
        return None


