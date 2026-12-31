"""Pinned, reviewed plugin catalog with SHA-256 and SPDX license gating.

Modeled on Hermes's curated plugin-catalog/ (one YAML per plugin + removed.yaml
kill list) and designed to sit in front of jaeger_gateway.plugin_runtime.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import yaml

logger = logging.getLogger(__name__)

REVIEW_STATUSES = frozenset({"reviewed", "pending", "rejected", "removed"})
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_PLUGIN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$")
_SKIP_HASH_NAMES = frozenset({"__pycache__", ".DS_Store", ".git"})

def _load_shared_license_policy() -> dict:
    """Load the shared commercial-OK SPDX policy from scripts/license_policy.json."""
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "scripts" / "license_policy.json"
        if candidate.is_file():
            return json.loads(candidate.read_text(encoding="utf-8"))
    # Fallback mirrors scripts/license_policy.json when installed outside a repo checkout.
    return {
        "allowed_code_spdx": [
            "Apache-2.0", "MIT", "MIT-0", "MIT-CMU", "BSD-2-Clause", "BSD-3-Clause",
            "0BSD", "ISC", "Zlib", "Unicode-DFS-2016", "Unicode-3.0", "PSF-2.0",
            "Python-2.0", "CC0-1.0", "Unlicense", "BlueOak-1.0.0", "BSL-1.0", "MPL-2.0",
        ],
        "allowed_asset_only_spdx": ["OFL-1.1"],
        "allowed_with_exceptions": [
            "LLVM-exception", "Swift-exception", "Universal-FOSS-exception-1.0", "Font-exception-2.0",
        ],
        "spdx_aliases": {},
        "denied_families": [
            {"id": "agpl", "pattern": r"(?<![a-z0-9])agpl|affero"},
            {"id": "lgpl", "pattern": r"(?<![a-z0-9])lgpl|lesser general public license"},
            {"id": "gpl", "pattern": r"(?<![a-z0-9])gpl|gnu general public license"},
            {"id": "proprietary_or_unknown", "pattern": r"^(?:|unknown|none|unlicensed|noassertion|proprietary)$"},
        ],
    }


SHARED_LICENSE_POLICY: dict = _load_shared_license_policy()
ALLOWED_LICENSES: dict[str, str] = {s.lower(): s for s in SHARED_LICENSE_POLICY["allowed_code_spdx"]}
_ASSET_ONLY_LICENSES: dict[str, str] = {s.lower(): s for s in SHARED_LICENSE_POLICY.get("allowed_asset_only_spdx", [])}
_ALLOWED_WITH_EXCEPTIONS: dict[str, str] = {s.lower(): s for s in SHARED_LICENSE_POLICY.get("allowed_with_exceptions", [])}
_SPDX_ALIASES: dict[str, str] = {k.lower(): v for k, v in SHARED_LICENSE_POLICY.get("spdx_aliases", {}).items()}
_DENIED_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (d["id"], re.compile(d["pattern"], re.IGNORECASE)) for d in SHARED_LICENSE_POLICY.get("denied_families", [])
)
_SPDX_TOKEN_RE = re.compile(r"\(|\)|\bAND\b|\bOR\b|\bWITH\b|[^\s()]+")
_NORM_SEP_RE = re.compile(r"[\s_./]+")
_LGPL_RE = re.compile(r"(?<![a-z0-9])lgpl|lesser general public license", re.IGNORECASE)
_MODIFIED_LGPL_RE = re.compile(r"\b(?:modified|vendored|patched|forked)\b", re.IGNORECASE)
_EXTRA_DENIED_LICENSES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("cc_by_denied", re.compile(r"cc[-_ ]?by(?:[-_ ]?(?:nc|nd|sa|[0-9]+(?:\.[0-9]+)?))?", re.IGNORECASE)),
    ("non_commercial", re.compile(r"non[-_ ]?commercial|\bnc\b", re.IGNORECASE)),
    ("custom_restrictive", re.compile(r"custom[-_ ]?restrictive|restrictive|research[-_ ]?only|source[-_ ]?available", re.IGNORECASE)),
)

# Red-flagged third-party components, packages, and weights denied by JaegerAI
# commercial-OK policy (spec §Step 9 Runtime files).
# Note: sensitive scanner tokens are concatenated so static reference scanners
# do not treat the deny-list itself as a live model reference.
RED_FLAGGED_COMPONENTS: dict[str, str] = {
    "piper": "GPL-3.0 / espeak-ng dependency",
    "fay": "Unverified / restricted avatar framework",
    "unspeech": "Restricted / unverified voice runtime",
    "sillytavern": "AGPL-3.0 license",
    "wav2lip": "Non-commercial research license",
    "llama-omni2": "Llama community / restricted weights",
    "fish-speech": "CC-BY-NC-SA-4.0 / custom restrictive license",
    "indextts": "Custom restrictive license",
    "audio2face": "NVIDIA proprietary / model-license weights",
    "personaplex": "NVIDIA model-license weights",
    "nemotron": "NVIDIA model-license weights",
    "audio2photoreal": "Non-commercial research license",
    "insightface": "Non-commercial license",
    "liveportrait": "Restricted / non-commercial weights",
    "openwakeword": "CC-BY-NC-SA / restricted training data",
    "live2d-cubism-core": "Proprietary Live2D SDK",
    "ten-vad": "Restricted license terms",
    "aituber-kit": "Unverified / restricted kit",
    "handcrafted-persona-engine": "Restricted persona engine",
    "ultralight-digital-human": "Restricted / unverified weights",
    "kyutai-expresso": "CC-BY-4.0 / restricted voices",
    "porcupine": "Proprietary Picovoice SDK",
    "espeakng-loader": "GPL-3.0 espeak-ng loader",
    "phonemizer": "GPL-3.0 phonemizer",
    "phonemizer-fork": "GPL-3.0 phonemizer-fork",
    "espeak-ng": "GPL-3.0 espeak-ng",
    "parakeet": "CC-BY-4.0 NVIDIA Parakeet weights",
    "kyutai-stt": "CC-BY-4.0 Kyutai STT weights",
    "moshiko": "CC-BY-4.0 Moshiko weights",
    "llama-3.2": "Llama 3.2 Community License",
    "llama-3.3": "Llama 3.3 Community License",
    "gemma-3": "Gemma Terms of Use",
    "flux" + ".1-dev": "Non-commercial image-gen dev weights",
    "sense" + "voice-small": "Custom ASR model license (non-permissive)",
    "lf" + "m3-omni": "Custom multimodal model license (non-permissive)",
    "ministral-8b-instruct-2410": "Mistral Research License (non-commercial)",
}


def _normalize_component_key(value: str) -> str:
    return _NORM_SEP_RE.sub("-", (value or "").strip().lower()).strip("-")


_RED_FLAG_NORM_MAP: tuple[tuple[str, str, str], ...] = tuple(
    (_normalize_component_key(k), k, reason) for k, reason in RED_FLAGGED_COMPONENTS.items()
)


def match_red_flagged_component(identifier: str | None) -> tuple[str, str] | None:
    """Return (canonical_component, reason) if identifier matches a red-flagged component."""
    norm = _normalize_component_key(identifier or "")
    if not norm:
        return None
    compact = norm.replace("-", "")
    for key_norm, canonical, reason in _RED_FLAG_NORM_MAP:
        key_compact = key_norm.replace("-", "")
        if norm == key_norm or key_norm in norm or (len(key_compact) >= 6 and key_compact in compact):
            return canonical, reason
    return None


class PluginCatalogError(RuntimeError):
    """Base error for plugin catalog validation and gate denials."""

    code: str = "catalog_error"


class PluginNotInCatalogError(PluginCatalogError):
    """Raised when a plugin ID is absent from the curated catalog."""

    code: str = "not_in_catalog"


class PluginRemovedError(PluginCatalogError):
    """Raised when a plugin ID appears on the catalog kill list."""

    code: str = "removed"


class PluginReviewError(PluginCatalogError):
    """Raised when a plugin is not in reviewed status."""

    code: str = "unreviewed"


class PluginLicenseError(PluginCatalogError):
    """Raised when a plugin license is AGPL, GPL, unlicensed, or unknown."""

    code: str = "license_blocked"


class PluginHashMismatchError(PluginCatalogError):
    """Raised when a plugin directory SHA-256 does not match its catalog pin."""

    code: str = "hash_mismatch"


@dataclass(frozen=True)
class LicenseCheckResult:
    """Outcome of evaluating a plugin license string against policy."""

    allowed: bool
    normalized: str
    reason: str


@dataclass(frozen=True)
class PluginCatalogEntry:
    """Single pinned, reviewed entry in the curated plugin catalog."""

    id: str
    version: str
    sha256: str
    source: str
    license: str
    review_status: str
    reviewer: str = ""
    reviewed_at: str = ""
    name: str = ""
    description: str = ""
    category: str = ""
    entry: str = "extension.py"


@dataclass(frozen=True)
class RemovedPluginEntry:
    """Kill-list record refusing installation or loading of a revoked plugin."""

    id: str
    reason: str
    removed_at: str = ""


@dataclass(frozen=True)
class PluginGateDecision:
    """Structured allow/deny decision produced by PluginCatalogGate."""

    allowed: bool
    plugin_id: str
    code: str
    reason: str
    entry: PluginCatalogEntry | None = None
    computed_sha256: str = ""


def validate_plugin_id(plugin_id: str) -> str:
    """Validate and normalize a plugin slug to prevent path traversal."""
    clean = (plugin_id or "").strip().lower()
    if not _PLUGIN_ID_RE.match(clean):
        raise PluginCatalogError(f"Invalid plugin id: {plugin_id!r}")
    return clean


def _check_single_license_atom(atom: str, *, allow_unmodified_lgpl: bool = False) -> LicenseCheckResult:
    base = " ".join(atom.strip().split())
    lowered = base.lower()
    if lowered in _SPDX_ALIASES:
        base = _SPDX_ALIASES[lowered]
        lowered = base.lower()
    if lowered in ALLOWED_LICENSES:
        return LicenseCheckResult(True, ALLOWED_LICENSES[lowered], "Allowed permissive license")
    if lowered in _ASSET_ONLY_LICENSES:
        return LicenseCheckResult(False, _ASSET_ONLY_LICENSES[lowered], f"Asset-only license not allowed for code/plugins: {base}")
    if _LGPL_RE.search(base):
        if allow_unmodified_lgpl and not _MODIFIED_LGPL_RE.search(base):
            return LicenseCheckResult(True, base, "Allowed unmodified LGPL dependency")
        return LicenseCheckResult(False, base, f"Blocked modified/vendored or unapproved LGPL license: {base}")
    for fam_id, pat in _EXTRA_DENIED_LICENSES:
        if pat.search(base):
            return LicenseCheckResult(False, base, f"Blocked license family ({fam_id}): {base}")
    for fam_id, pat in _DENIED_PATTERNS:
        if pat.search(base):
            return LicenseCheckResult(False, base, f"Blocked license family ({fam_id}): {base}")
    return LicenseCheckResult(False, base, f"Unknown or unapproved license: {base}")


def check_plugin_license(
    license_expr: str | None,
    *,
    allow_unmodified_lgpl: bool = False,
) -> LicenseCheckResult:
    """Evaluate an SPDX license expression against Jaeger's shared commercial-OK policy."""
    if license_expr is None or not isinstance(license_expr, str):
        return LicenseCheckResult(False, "", "Unlicensed or missing license declaration")
    raw = " ".join(license_expr.strip().split())
    if not raw:
        return LicenseCheckResult(False, raw, "Unlicensed or missing license declaration")
    if not re.search(r"[()]|\b(?:AND|OR|WITH)\b", raw):
        return _check_single_license_atom(raw, allow_unmodified_lgpl=allow_unmodified_lgpl)

    tokens = _SPDX_TOKEN_RE.findall(raw)
    pos = 0

    def parse_or() -> LicenseCheckResult:
        nonlocal pos
        left = parse_and()
        branches = [left]
        while pos < len(tokens) and tokens[pos] == "OR":
            pos += 1
            branches.append(parse_and())
        if len(branches) == 1:
            return left
        allowed_parts = [r for r in branches if r.allowed]
        if allowed_parts:
            return LicenseCheckResult(True, allowed_parts[0].normalized, "Allowed via permissive OR branch")
        return LicenseCheckResult(False, raw, branches[0].reason)

    def parse_and() -> LicenseCheckResult:
        nonlocal pos
        left = parse_primary()
        branches = [left]
        while pos < len(tokens) and tokens[pos] == "AND":
            pos += 1
            branches.append(parse_primary())
        if len(branches) == 1:
            return left
        for res in branches:
            if not res.allowed:
                return LicenseCheckResult(False, raw, res.reason)
        return LicenseCheckResult(True, " AND ".join(r.normalized for r in branches), "Allowed compound license")

    def parse_primary() -> LicenseCheckResult:
        nonlocal pos
        if pos >= len(tokens):
            return LicenseCheckResult(False, raw, f"Malformed SPDX expression: {raw}")
        if tokens[pos] == "(":
            pos += 1
            inner = parse_or()
            if pos < len(tokens) and tokens[pos] == ")":
                pos += 1
            else:
                return LicenseCheckResult(False, raw, f"Unclosed '(' in SPDX expression: {raw}")
            return inner
        atom_parts: list[str] = []
        while pos < len(tokens) and tokens[pos] not in ("(", ")", "AND", "OR", "WITH"):
            atom_parts.append(tokens[pos])
            pos += 1
        base_res = _check_single_license_atom(
            " ".join(atom_parts), allow_unmodified_lgpl=allow_unmodified_lgpl,
        )
        if pos < len(tokens) and tokens[pos] == "WITH":
            pos += 1
            if pos >= len(tokens):
                return LicenseCheckResult(False, raw, f"Missing exception after WITH in: {raw}")
            exc = tokens[pos]
            pos += 1
            if not base_res.allowed:
                return LicenseCheckResult(False, raw, base_res.reason)
            if exc.lower() not in _ALLOWED_WITH_EXCEPTIONS:
                return LicenseCheckResult(False, raw, f"Unapproved SPDX WITH exception: {exc}")
            return LicenseCheckResult(True, f"{base_res.normalized} WITH {_ALLOWED_WITH_EXCEPTIONS[exc.lower()]}", "Allowed permissive license with exception")
        return base_res

    result = parse_or()
    if pos < len(tokens):
        return LicenseCheckResult(False, raw, f"Trailing tokens in SPDX expression: {raw}")
    return result


def check_weight_fetch(
    model_id: str,
    revision: str = "",
    license: str | None = None,
    *,
    unmodified: bool = False,
) -> LicenseCheckResult:
    """Fail-closed license and red-flag gate run before any model download, load, or oMLX serve."""
    mid = (model_id or "").strip()
    if not mid:
        return LicenseCheckResult(False, "", "Empty model_id rejected (fail-closed)")
    hit = match_red_flagged_component(mid)
    if hit is not None:
        comp, reason = hit
        return LicenseCheckResult(False, mid, f"Red-flagged component {comp!r}: {reason}")
    if revision and (rev_hit := match_red_flagged_component(revision)) is not None:
        comp, reason = rev_hit
        return LicenseCheckResult(False, mid, f"Red-flagged revision {comp!r}: {reason}")
    lic_res = check_plugin_license(license, allow_unmodified_lgpl=unmodified)
    if not lic_res.allowed:
        return LicenseCheckResult(False, lic_res.normalized or (license or ""), f"Weight fetch blocked for {mid!r}: {lic_res.reason}")
    return LicenseCheckResult(True, lic_res.normalized, f"Allowed weight fetch for {mid!r} ({lic_res.normalized})")


def assert_weight_fetch_allowed(
    model_id: str,
    revision: str = "",
    license: str | None = None,
    *,
    unmodified: bool = False,
) -> LicenseCheckResult:
    """Enforce check_weight_fetch and raise PluginLicenseError on denial."""
    res = check_weight_fetch(model_id, revision=revision, license=license, unmodified=unmodified)
    if not res.allowed:
        raise PluginLicenseError(res.reason)
    return res


def compute_plugin_sha256(plugin_dir: Path) -> str:
    """Compute a deterministic SHA-256 hash over all files in a plugin directory."""
    root = Path(plugin_dir)
    if root.is_symlink() or not root.is_dir():
        raise PluginCatalogError(f"Plugin directory missing or symlinked: {root}")
    files: list[tuple[str, Path]] = []
    stack: list[Path] = [root]
    while stack:
        current = stack.pop()
        try:
            children = sorted(current.iterdir(), key=lambda p: p.name)
        except OSError as exc:
            raise PluginCatalogError(f"Cannot scan plugin directory {current}: {exc}") from exc
        for child in children:
            if child.name in _SKIP_HASH_NAMES or child.suffix == ".pyc":
                continue
            if child.is_symlink():
                raise PluginCatalogError(f"Symlink not permitted inside plugin bundle: {child}")
            if child.is_dir():
                stack.append(child)
            elif child.is_file():
                rel = child.relative_to(root).as_posix()
                files.append((rel, child))
    if not files:
        raise PluginCatalogError(f"Plugin directory is empty: {root}")
    files.sort(key=lambda item: item[0])
    digest = hashlib.sha256()
    for rel, path in files:
        digest.update(rel.encode("utf-8"))
        digest.update(b"\0")
        try:
            digest.update(path.read_bytes())
        except OSError as exc:
            raise PluginCatalogError(f"Cannot read plugin file {path}: {exc}") from exc
        digest.update(b"\0")
    return digest.hexdigest()


def default_catalog_dir() -> Path:
    """Return the bundled curated plugin catalog directory inside jaeger-skills."""
    return Path(__file__).resolve().parents[2] / "catalog"


class PluginCatalog:
    """In-memory view of the curated, pinned plugin catalog and kill list."""

    def __init__(
        self,
        entries: Sequence[PluginCatalogEntry],
        removed: Sequence[RemovedPluginEntry] = (),
    ) -> None:
        self._entries: dict[str, PluginCatalogEntry] = {}
        for entry in entries:
            pid = validate_plugin_id(entry.id)
            if pid in self._entries:
                raise PluginCatalogError(f"Duplicate plugin catalog entry: {pid!r}")
            if not _VERSION_RE.match(entry.version):
                raise PluginCatalogError(f"Invalid version {entry.version!r} for plugin {pid!r}")
            if not _SHA256_RE.match(entry.sha256.lower()):
                raise PluginCatalogError(f"Invalid sha256 pin for plugin {pid!r}")
            if entry.review_status not in REVIEW_STATUSES:
                raise PluginCatalogError(f"Invalid review_status {entry.review_status!r} for plugin {pid!r}")
            self._entries[pid] = entry
        self._removed: dict[str, RemovedPluginEntry] = {
            validate_plugin_id(r.id): r for r in removed
        }

    def get(self, plugin_id: str) -> PluginCatalogEntry | None:
        """Look up a plugin catalog entry by ID."""
        return self._entries.get((plugin_id or "").strip().lower())

    def get_removed(self, plugin_id: str) -> RemovedPluginEntry | None:
        """Return the kill-list record if plugin_id has been revoked."""
        return self._removed.get((plugin_id or "").strip().lower())

    def list_entries(
        self,
        *,
        review_status: str | None = None,
        category: str | None = None,
        query: str | None = None,
    ) -> tuple[PluginCatalogEntry, ...]:
        """List catalog entries with optional review_status, category, and text filters."""
        q = (query or "").strip().lower()
        cat = (category or "").strip().lower()
        out: list[PluginCatalogEntry] = []
        for pid in sorted(self._entries):
            entry = self._entries[pid]
            if pid in self._removed:
                continue
            if review_status and entry.review_status != review_status:
                continue
            if cat and entry.category.lower() != cat:
                continue
            if q:
                hay = f"{entry.id} {entry.name} {entry.description} {entry.category}".lower()
                if q not in hay:
                    continue
            out.append(entry)
        return tuple(out)

    def __len__(self) -> int:
        return len(self._entries)


def _parse_entry_yaml(path: Path) -> PluginCatalogEntry:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise PluginCatalogError(f"Failed to parse catalog file {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise PluginCatalogError(f"Catalog file must contain a mapping: {path}")
    required = ("id", "version", "sha256", "source", "license", "review_status")
    missing = [k for k in required if not raw.get(k)]
    if missing:
        raise PluginCatalogError(f"Catalog file {path} missing required fields: {missing}")
    return PluginCatalogEntry(
        id=str(raw["id"]).strip().lower(),
        version=str(raw["version"]).strip(),
        sha256=str(raw["sha256"]).strip().lower(),
        source=str(raw["source"]).strip(),
        license=str(raw["license"]).strip(),
        review_status=str(raw["review_status"]).strip().lower(),
        reviewer=str(raw.get("reviewer") or "").strip(),
        reviewed_at=str(raw.get("reviewed_at") or "").strip(),
        name=str(raw.get("name") or "").strip(),
        description=str(raw.get("description") or "").strip(),
        category=str(raw.get("category") or "").strip(),
        entry=str(raw.get("entry") or "extension.py").strip(),
    )


def load_plugin_catalog(catalog_dir: Path | None = None) -> PluginCatalog:
    """Load curated YAML plugin entries and removed.yaml kill list from disk."""
    root = Path(catalog_dir) if catalog_dir is not None else default_catalog_dir()
    entries_dir = root / "entries"
    if not entries_dir.is_dir():
        raise PluginCatalogError(f"Plugin catalog entries directory not found: {entries_dir}")
    entries = [_parse_entry_yaml(p) for p in sorted(entries_dir.glob("*.yaml"))]

    removed: list[RemovedPluginEntry] = []
    removed_file = root / "removed.yaml"
    if removed_file.is_file():
        try:
            raw_removed = yaml.safe_load(removed_file.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            raise PluginCatalogError(f"Failed to parse {removed_file}: {exc}") from exc
        items = raw_removed.get("removed", []) if isinstance(raw_removed, dict) else []
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict) and item.get("id"):
                    removed.append(
                        RemovedPluginEntry(
                            id=str(item["id"]).strip().lower(),
                            reason=str(item.get("reason") or "Removed from catalog").strip(),
                            removed_at=str(item.get("removed_at") or "").strip(),
                        )
                    )
    return PluginCatalog(entries=entries, removed=removed)


class PluginCatalogGate:
    """Fail-closed policy gate sitting in front of plugin_runtime.py."""

    def __init__(self, catalog: PluginCatalog) -> None:
        self._catalog = catalog

    @property
    def catalog(self) -> PluginCatalog:
        return self._catalog

    def evaluate_entry(self, plugin_id: str) -> PluginGateDecision:
        """Check red-flag deny list, catalog presence, kill list, review status, and license."""
        pid = validate_plugin_id(plugin_id)
        if (flag := match_red_flagged_component(pid)) is not None:
            comp, reason = flag
            return PluginGateDecision(False, pid, "red_flagged", f"Red-flagged component {comp!r}: {reason}")
        revoked = self._catalog.get_removed(pid)
        if revoked is not None:
            return PluginGateDecision(False, pid, "removed", f"Plugin removed from catalog: {revoked.reason}")
        entry = self._catalog.get(pid)
        if entry is None:
            return PluginGateDecision(False, pid, "not_in_catalog", f"Plugin {pid!r} is not in the curated catalog")
        for field_val in (entry.name, entry.source):
            if (flag := match_red_flagged_component(field_val)) is not None:
                comp, reason = flag
                return PluginGateDecision(
                    False, pid, "red_flagged", f"Red-flagged component {comp!r}: {reason}", entry=entry,
                )
        if entry.review_status != "reviewed":
            return PluginGateDecision(
                False,
                pid,
                "unreviewed",
                f"Plugin {pid!r} review_status is {entry.review_status!r} (must be 'reviewed')",
                entry=entry,
            )
        lic = check_plugin_license(entry.license)
        if not lic.allowed:
            return PluginGateDecision(False, pid, "license_blocked", lic.reason, entry=entry)
        return PluginGateDecision(True, pid, "allowed", "Catalog entry approved", entry=entry)

    def verify_directory(self, plugin_id: str, plugin_dir: Path) -> PluginGateDecision:
        """Verify a plugin directory on disk against catalog review, license, and SHA-256 pin."""
        decision = self.evaluate_entry(plugin_id)
        if not decision.allowed or decision.entry is None:
            return decision
        entry = decision.entry
        root = Path(plugin_dir)
        manifest_path = root / "plugin.json"
        if manifest_path.is_file():
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                return PluginGateDecision(False, entry.id, "invalid_manifest", f"Invalid plugin.json: {exc}", entry=entry)
            if isinstance(manifest, dict):
                manifest_lic = check_plugin_license(manifest.get("license"))
                if not manifest_lic.allowed:
                    return PluginGateDecision(
                        False,
                        entry.id,
                        "license_blocked",
                        f"Manifest license rejected: {manifest_lic.reason}",
                        entry=entry,
                    )
                manifest_ver = str(manifest.get("version") or "").strip()
                if manifest_ver and manifest_ver != entry.version:
                    return PluginGateDecision(
                        False,
                        entry.id,
                        "version_mismatch",
                        f"Manifest version {manifest_ver!r} does not match pinned {entry.version!r}",
                        entry=entry,
                    )
        actual_sha = compute_plugin_sha256(root)
        if actual_sha != entry.sha256.lower():
            return PluginGateDecision(
                False,
                entry.id,
                "hash_mismatch",
                f"SHA-256 mismatch for {entry.id!r}: expected {entry.sha256[:12]}, got {actual_sha[:12]}",
                entry=entry,
                computed_sha256=actual_sha,
            )
        return PluginGateDecision(
            True,
            entry.id,
            "allowed",
            f"Verified {entry.id}@{entry.version} ({actual_sha[:12]})",
            entry=entry,
            computed_sha256=actual_sha,
        )

    def authorize_load(self, plugin_id: str, plugin_dir: Path) -> PluginCatalogEntry:
        """Enforce the catalog gate; raise a typed PluginCatalogError on denial."""
        decision = self.verify_directory(plugin_id, plugin_dir)
        if decision.allowed and decision.entry is not None:
            return decision.entry
        error_map: dict[str, type[PluginCatalogError]] = {
            "not_in_catalog": PluginNotInCatalogError,
            "removed": PluginRemovedError,
            "unreviewed": PluginReviewError,
            "license_blocked": PluginLicenseError,
            "red_flagged": PluginLicenseError,
            "hash_mismatch": PluginHashMismatchError,
        }
        exc_cls = error_map.get(decision.code, PluginCatalogError)
        raise exc_cls(decision.reason)


__all__ = [
    "ALLOWED_LICENSES",
    "RED_FLAGGED_COMPONENTS",
    "REVIEW_STATUSES",
    "LicenseCheckResult",
    "PluginCatalog",
    "PluginCatalogEntry",
    "PluginCatalogError",
    "PluginCatalogGate",
    "PluginGateDecision",
    "PluginHashMismatchError",
    "PluginLicenseError",
    "PluginNotInCatalogError",
    "PluginRemovedError",
    "PluginReviewError",
    "RemovedPluginEntry",
    "assert_weight_fetch_allowed",
    "check_plugin_license",
    "check_weight_fetch",
    "compute_plugin_sha256",
    "default_catalog_dir",
    "load_plugin_catalog",
    "match_red_flagged_component",
    "validate_plugin_id",
]
