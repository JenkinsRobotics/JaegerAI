"""Restricted license gate for finished VRoid Studio / pixiv VRM exports."""

from __future__ import annotations

import datetime
import hashlib
import json
import logging
import os
import posixpath
import re
import struct
import tarfile
import zipfile
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import unquote

logger = logging.getLogger(__name__)
Issue = tuple[str, str, str, str]  # asset id, license, category, message

_EXT_RE = re.compile(r"\.(?:vroid(?:customitem|template)?|vrm)(?![A-Za-z0-9_])", re.IGNORECASE)
_DELIMS = set(" \t\r\n\"'`<>()[],;=?#!|&")
_QUOTED_RE = re.compile(r"""'([^'\n]*)'|"([^"\n]*)"|`([^`\n]*)`""")
_URL_RE = re.compile(r"""https?://[^\s"'<>\x60]+""")
_VISUAL_EXT = (
    ".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tga", ".ktx", ".ktx2",
    ".dds", ".psd", ".exr", ".tif", ".tiff", ".obj", ".fbx", ".glb", ".gltf",
    ".blend", ".stl", ".ply", ".dae", ".mtl", ".unitypackage",
)
_CODE_EXT = (
    ".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".swift", ".toml",
    ".json", ".yaml", ".yml", ".sh", ".html", ".css", ".rs", ".go", ".kt",
    ".plist", ".c", ".cpp", ".h",
)
_THIRD_PARTY_RE = re.compile(
    r"booth\.pm|hub\.vroid\.com|vroidhub\.com|vroidmarket\.com|vroid[-_ ]?(?:hub|market|preset_[a-z])|\bbooth\b",
    re.IGNORECASE,
)
_SEPARATE_LICENSE_FIELDS = (
    "license", "licenses", "own_license", "item_license", "special_license",
    "third_party_license", "third_party_licenses", "thirdPartyLicenses",
    "custom_license", "other_license", "otherLicenseUrl", "license_url",
    "licenseUrl", "special_terms", "preset_licenses",
)


def vroid_rule(policy: dict[str, Any]) -> dict[str, Any]:
    return policy.get("raw", {}).get("custom_asset_classes", {}).get("vroid_vrm", {})


def is_vrm_reference(value: str) -> bool:
    low = value.lower()
    return bool(re.search(r"\.(?:vroid(?:customitem|template)?|vrm)(?:[?#].*)?$", low))


def is_vrm_entry(entry: dict[str, Any], rule: dict[str, Any]) -> bool:
    aid = str(entry.get("id") or "")
    identifiers = [aid, str(entry.get("path") or "")]
    if any(is_vrm_reference(x) or x == rule.get("allowed_path") for x in identifiers):
        return True
    if entry.get("extracted_from_vroid"):
        return True
    descriptor = " ".join(
        str(entry.get(k) or "")
        for k in ("kind", "asset_class", "spdx_license", "source_url", "source", "origin", "id")
    )
    if re.search(r"vroid|vrm|pixiv", descriptor, re.IGNORECASE):
        return True
    return bool(_THIRD_PARTY_RE.search(descriptor))


def _text(value: Any) -> bool:
    return (
        isinstance(value, str)
        and bool(value.strip())
        and value.strip().lower() not in {"todo", "tbd", "unknown", "pending", "none", "n/a"}
    )


def _valid_date(value: Any) -> bool:
    if isinstance(value, datetime.datetime):
        return False
    if isinstance(value, datetime.date):
        return True
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return False
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        logger.debug("Invalid VRoid review date: %r", value)
        return False
    return True


def cites_required_terms(basis: Any) -> bool:
    if not _text(basis):
        return False
    low = basis.lower()
    if "vroid studio guidelines" not in low:
        return False
    if "pixiv" not in low or "terms" not in low:
        return False
    articles: set[str] = set()
    pattern = r"\barticles?\s+(\d+(?:\s*(?:,|&|/|and)\s*(?:articles?\s+)?\d+)*)"
    for match in re.finditer(pattern, low):
        articles.update(re.findall(r"\d+", match.group(1)))
    return {"12", "13"}.issubset(articles)


def _review_errors(review: Any, rule: dict[str, Any]) -> list[str]:
    if not isinstance(review, dict) or not review:
        return ["requires an explicit [asset.review] entry"]
    errors: list[str] = []
    if not _text(review.get("reviewed_by")):
        errors.append("review.reviewed_by must name the reviewer")
    if not _valid_date(review.get("review_date")):
        errors.append("review.review_date must be a valid YYYY-MM-DD date")
    if not cites_required_terms(review.get("basis")):
        errors.append("review.basis must cite VRoid Studio Guidelines and pixiv Terms Articles 12 and 13")
    for field in rule["required_confirmations"]:
        if review.get(field) is not True:
            errors.append(f"review.{field} must be true")
    if not _text(review.get("base_model")):
        errors.append("review.base_model must record the VRoid built-in base model")
    presets = review.get("presets")
    if not isinstance(presets, list) or not presets or not all(_text(p) for p in presets):
        errors.append("review.presets must list the VRoid default presets used")
    return errors


def _third_party_errors(entry: dict[str, Any], rule: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for field in _SEPARATE_LICENSE_FIELDS:
        if entry.get(field):
            errors.append(f"carries a separate license in {field!r}")
    provenance = " ".join(str(entry.get(k) or "") for k in ("source_url", "source", "origin", "name", "id"))
    if _THIRD_PARTY_RE.search(provenance):
        errors.append("third-party BOOTH, VRoid Hub, VRoid Market, or sample-model content is denied")
    review = entry.get("review")
    if isinstance(review, dict):
        for field in _SEPARATE_LICENSE_FIELDS:
            if review.get(field):
                errors.append(f"review carries a separate license in {field!r}")
        for field in ("origins", "preset_origins"):
            values = review.get(field) or []
            if not isinstance(values, list):
                errors.append(f"review.{field} must be a list")
                continue
            if any(v not in rule["allowed_origins"] for v in values):
                errors.append(f"review.{field} contains a disallowed origin")
        if review.get("components") is not None:
            components = review["components"]
            if not isinstance(components, list):
                errors.append("review.components must be a list")
            else:
                for component in components:
                    if not isinstance(component, dict):
                        errors.append("review.components entries must be tables")
                        continue
                    if component.get("origin") not in rule["allowed_origins"]:
                        errors.append("review.components contains a third-party or unknown origin")
                    if any(component.get(k) for k in (*_SEPARATE_LICENSE_FIELDS, "spdx_license")):
                        errors.append("review.components contains an item with its own license")
    return errors


def _parse_glb(data: bytes) -> tuple[dict[str, Any], bytes]:
    if len(data) < 20:
        raise ValueError("file is not a complete binary VRM")
    magic, version, length = struct.unpack("<4sII", data[:12])
    if magic != b"glTF" or version != 2 or length != len(data):
        raise ValueError("invalid GLB header")
    offset = 12
    doc: dict[str, Any] | None = None
    binary = b""
    while offset < length:
        if offset + 8 > length:
            raise ValueError("truncated GLB chunk header")
        size, kind = struct.unpack("<I4s", data[offset : offset + 8])
        offset += 8
        if offset + size > length:
            raise ValueError("truncated GLB chunk")
        chunk = data[offset : offset + size]
        offset += size
        if kind == b"JSON" and doc is None:
            doc = json.loads(chunk.decode("utf-8"))
        elif kind == b"BIN\x00":
            binary = chunk
    if not isinstance(doc, dict):
        raise ValueError("missing GLB JSON")
    return doc, binary


def _metadata_errors(doc: dict[str, Any], review: dict[str, Any]) -> list[str]:
    extensions = doc.get("extensions")
    vrm = extensions.get("VRMC_vrm") if isinstance(extensions, dict) else None
    if not isinstance(vrm, dict) or vrm.get("specVersion") != "1.0":
        return ["must be a finished VRM 1.0 export"]
    meta = vrm.get("meta")
    if not isinstance(meta, dict):
        return ["missing embedded VRM metadata"]
    errors: list[str] = []
    if not isinstance(doc.get("meshes"), list) or not doc["meshes"]:
        errors.append("finished export must contain meshes")
    expected = {
        "name": "Ares",
        "authors": ["Jenkins Robotics"],
        "licenseUrl": "https://vrm.dev/licenses/1.0/",
        "commercialUsage": "corporation",
        "allowRedistribution": True,
        "modification": "allowModificationRedistribution",
    }
    for key, value in expected.items():
        if meta.get(key) != value or (isinstance(value, bool) and meta.get(key) is not value):
            errors.append(f"embedded VRM metadata {key} must be {value!r}")
    if _THIRD_PARTY_RE.search(json.dumps(meta, ensure_ascii=False)):
        errors.append("embedded VRM metadata references third-party or sample-model content")
    copyright_info = str(meta.get("copyrightInformation") or "").lower()
    third_party = str(meta.get("thirdPartyLicenses") or "").lower()
    if "pixiv" not in copyright_info:
        errors.append("embedded copyrightInformation must preserve pixiv's rights")
    expected_tpl = (
        "Created with VRoid Studio. pixiv-provided content is subject to the VRoid Studio Terms of Use and Guidelines: "
        "https://policies.pixiv.net/en.html#vroidstudio and https://vroid.com/en/studio/guidelines"
    )
    if " ".join(third_party.split()) != expected_tpl.lower():
        errors.append("embedded thirdPartyLicenses must contain only the required pixiv/VRoid carve-out")
    other = meta.get("otherLicenseUrl")
    apache = "https://www.apache.org/licenses/LICENSE-2.0"
    notice = review.get("asset_license_notice_url")
    allowed_other = {apache}
    if _text(notice) and notice.startswith("https://github.com/JenkinsRobotics/JaegerAI/"):
        allowed_other.add(notice)
    if other not in allowed_other:
        errors.append("embedded VRM carries its own license or lacks the Apache-2.0 license for original contributions")
    for key in ("images", "buffers"):
        items = doc.get(key) or []
        if not isinstance(items, list):
            return [*errors, f"invalid GLB {key}"]
        for item in items:
            if isinstance(item, dict) and "uri" in item and not str(item["uri"]).startswith("data:"):
                errors.append(f"finished export must embed all {key}")
    return errors


def _safe_file(root: Path, rel: str) -> bool:
    current = root
    for part in PurePosixPath(rel).parts:
        current = current / part
        if current.is_symlink():
            return False
    return current.is_file()



def validate_vroid_entry(entry: dict[str, Any], rule: dict[str, Any], repo_root: Path | None) -> list[Issue]:
    aid = str(entry.get("id") or "").strip()
    lic = str(entry.get("spdx_license") or "").strip()
    issues: list[Issue] = []

    def add(category: str, message: str) -> None:
        issues.append((aid, lic or "UNKNOWN", category, f"Asset {aid!r}: {message}"))

    if not rule:
        add("vroid_policy_missing", "shared policy does not define the reviewed VRoid asset class")
        return issues
    allowed = rule["allowed_path"]
    paths = [aid, str(entry.get("path") or aid)]
    if any(re.search(r"\.vroid(?:$|[?#])", p, re.IGNORECASE) for p in paths):
        add("vroid_source_denied", ".vroid source files must never be stored or referenced in the repository")
    kind = str(entry.get("kind") or "").lower()
    if (
        entry.get("extracted_from_vroid")
        or "extract" in kind
        or any(p.lower().endswith((*_VISUAL_EXT, ".vroidcustomitem", ".vroidtemplate")) for p in paths)
    ):
        add("vroid_extracted_denied", "standalone extracted VRoid preset textures, meshes, and items are denied")
    if aid != allowed:
        add("vrm_not_allowed", f"only the finished export at {allowed!r} is allowed")
    if "path" in entry and entry["path"] != allowed:
        add("vrm_not_allowed", f"asset path must be exactly {allowed!r}")
    if lic != rule["license"]:
        add("vroid_own_license", f"must use the reviewed asset class license {rule['license']!r}; other licenses are denied")
    if kind != rule["kind"] or entry.get("asset_class", "vroid_vrm") != "vroid_vrm":
        add("vroid_class", f"kind must be {rule['kind']!r} for the reviewed VRoid asset class")
    for error in _third_party_errors(entry, rule):
        add("vroid_own_license", error)
    if entry.get("commercial_use") is not True:
        add("non_commercial", "commercial_use must be true")
    if not _text(entry.get("evidence")):
        add("missing_evidence", "missing 'evidence'")
    if entry.get("distribution") != "bundled":
        add("vroid_class", "distribution must be 'bundled'")
    if entry.get("source_url") not in rule["allowed_source_urls"]:
        add("vroid_own_license", "source_url must identify the official VRoid Studio source")
    review = entry.get("review")
    for error in _review_errors(review, rule):
        add("vroid_review_required", error)
    sha = entry.get("sha256")
    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha):
        add("vroid_integrity", "must record the reviewed file's SHA-256")
    if repo_root is not None and aid == allowed:
        if not _safe_file(repo_root, allowed):
            add("vroid_integrity", "reviewed export must exist as a regular file in the repository (no symlinks)")
        else:
            data = (repo_root / allowed).read_bytes()
            if hashlib.sha256(data).hexdigest() != sha:
                add("vroid_integrity", "file SHA-256 does not match the reviewed manifest entry")
            try:
                doc, _ = _parse_glb(data)
                errors = _metadata_errors(doc, review if isinstance(review, dict) else {})
            except (ValueError, UnicodeError, struct.error, TypeError, AttributeError) as exc:
                errors = [f"invalid finished VRM export: {exc}"]
            for error in errors:
                add("vroid_file_invalid", error)
    return issues


def validate_class_declaration(data: dict[str, Any], rule: dict[str, Any]) -> list[Issue]:
    classes = data.get("asset_classes")
    if classes is None:
        return []
    if not isinstance(classes, dict) or set(classes) - {"vroid_vrm"}:
        return [("asset_classes", "UNKNOWN", "vroid_class", "Unknown custom asset class in manifest")]
    declared = classes.get("vroid_vrm")
    expected = {
        "spdx_license": rule.get("license"),
        "allowed_path": rule.get("allowed_path"),
        "review_required": True,
    }
    if not rule or declared != expected:
        return [("asset_classes.vroid_vrm", "UNKNOWN", "vroid_class", "Manifest VRoid asset class differs from shared license policy")]
    return []


def _repo_files(root: Path) -> list[str]:
    files: list[str] = []
    for current, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in {".git", "node_modules", ".venv", "__pycache__", ".pytest_cache", ".ruff_cache"})
        base = Path(current)
        for d in dirs:
            if (base / d).is_symlink():
                files.append((base / d).relative_to(root).as_posix())
        for name in sorted(names):
            if name != ".git":
                files.append((base / name).relative_to(root).as_posix())
    return files


def _extracted_path(value: str) -> bool:
    low = unquote(value).replace("\\", "/").lower().split("?", 1)[0].split("#", 1)[0]
    if low in {".vroidcustomitem", ".vroidtemplate"}:
        return False
    if low.endswith((".vroidcustomitem", ".vroidtemplate")):
        return True
    return "vroid" in low and low.endswith((*_VISUAL_EXT, ".bin"))


def _file_tokens(text: str) -> Iterator[tuple[int, str]]:
    for lineno, line in enumerate(text.splitlines(), 1):
        segments = _segments(line)
        scalar = re.match(r"^\s*(?:-\s+)?[A-Za-z0-9_.-]+\s*[:=]\s*([^\s]+)\s*$", line)
        if scalar and scalar.group(1)[0] not in "\"'" + chr(96):
            segments.append(scalar.group(1))
        for segment in dict.fromkeys(segments):
            for match in _EXT_RE.finditer(segment):
                start = match.start()
                while start > 0 and segment[start - 1] not in _DELIMS:
                    start -= 1
                token = segment[start : match.end()].replace("\\", "/")
                stem = token[: len(token) - len(match.group(0))]
                if not stem or stem.endswith("/") or stem.endswith("*") or token == "extensions.VRM":
                    continue  # Bare extensions, wildcard filters, and the glTF extension identifier.
                yield lineno, token


def _segments(line: str) -> list[str]:
    spans: list[tuple[int, int]] = []
    segments: list[str] = []
    for match in _QUOTED_RE.finditer(line):
        segments.append(next(g for g in match.groups() if g is not None))
        spans.append(match.span())
    for match in _URL_RE.finditer(line):
        if not any(a <= match.start() < b for a, b in spans):
            segments.append(match.group(0))
    return segments


def _is_test_or_doc(rel: str) -> bool:
    p = PurePosixPath(rel)
    return (
        any(part in {"tests", "__tests__", "docs"} for part in p.parts)
        or p.name.startswith("test_")
        or ".test." in p.name
        or ".spec." in p.name
    )


def _allowed_reference(token: str, rel: str, allowed: str) -> bool:
    if token in {allowed, "/" + allowed, PurePosixPath(allowed).name}:
        return True
    if token.startswith(("./", "../")):
        return posixpath.normpath(posixpath.join(posixpath.dirname(rel), token)) == allowed
    return False


def _head(path: Path, size: int) -> bytes:
    with path.open("rb") as handle:
        return handle.read(size)


def _read_glb_json(path: Path) -> dict[str, Any] | None:
    with path.open("rb") as handle:
        head = handle.read(20)
        if len(head) < 20 or head[:4] != b"glTF":
            return None
        size, kind = struct.unpack("<I4s", head[12:20])
        if kind != b"JSON":
            return None
        try:
            doc = json.loads(handle.read(size).decode("utf-8"))
        except (ValueError, UnicodeError) as exc:
            logger.debug("Cannot read GLB metadata from %s: %s", path, exc)
            return None
    return doc if isinstance(doc, dict) else None


def _contains_vrm(doc: Any) -> bool:
    if not isinstance(doc, dict):
        return False
    ext = doc.get("extensions")
    if isinstance(ext, dict) and ({"VRM", "VRMC_vrm"} & set(ext)):
        return True
    used = doc.get("extensionsUsed")
    if isinstance(used, list) and any(x in ("VRM", "VRMC_vrm") for x in used):
        return True
    asset = doc.get("asset")
    return isinstance(asset, dict) and "vroid" in str(asset.get("generator") or "").lower()


def _archive_names(path: Path) -> list[str]:
    low = path.name.lower()
    try:
        if low.endswith((".zip", ".unitypackage")) and zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as archive:
                return archive.namelist()
        if low.endswith((".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tar.xz")):
            with tarfile.open(path, "r:*") as archive:
                return archive.getnames()
    except (OSError, zipfile.BadZipFile, tarfile.TarError) as exc:
        raise ValueError(f"Cannot inspect archive {path}: {exc}") from exc
    return []


def _view_hash(view: Any, binary: bytes) -> str | None:
    if not isinstance(view, dict) or view.get("buffer", 0) != 0:
        return None
    start = int(view.get("byteOffset", 0))
    size = int(view.get("byteLength", 0))
    if start >= 0 and size > 0 and start + size <= len(binary):
        return hashlib.sha256(binary[start : start + size]).hexdigest()
    return None


def _embedded_parts(root: Path, allowed: str) -> set[str]:
    if not _safe_file(root, allowed):
        return set()
    try:
        doc, binary = _parse_glb((root / allowed).read_bytes())
        hashes = {_view_hash(view, binary) for view in (doc.get("bufferViews") or [])}
        return {h for h in hashes if h is not None}
    except (ValueError, UnicodeError, struct.error, TypeError, AttributeError) as exc:
        # The invalid approved-path file is also reported by validate_vroid_entry.
        logger.debug("Cannot read embedded VRM content from %s: %s", allowed, exc)
        return set()


def _other_vroid_references(text: str) -> Iterator[tuple[str, str, int]]:
    if not re.search(r"vroid|booth\.pm|vroidhub|vroidmarket", text, re.IGNORECASE):
        return
    for lineno, line in enumerate(text.splitlines(), 1):
        for candidate in (c for segment in _segments(line) for c in segment.split()):
            if _extracted_path(candidate):
                yield candidate, "vroid_extracted_denied", lineno
            elif re.match(r"https?://", candidate, re.IGNORECASE) and _THIRD_PARTY_RE.search(candidate):
                yield candidate, "vroid_own_license", lineno


def scan_vroid_repo(
    root: Path,
    rule: dict[str, Any],
    declared_ids: set[str],
) -> list[Issue]:
    issues: list[Issue] = []
    if not rule:
        return issues
    allowed = rule["allowed_path"]
    seen: set[tuple[str, str]] = set()

    def add(asset: str, category: str, message: str) -> None:
        key = (asset, category)
        if key not in seen:
            seen.add(key)
            issues.append((asset, "DENIED" if category != "unlisted_in_manifest" else "UNLISTED", category, message))

    def check_reference(token: str, location: str, rel: str) -> None:
        low = token.lower()
        if re.search(r"\.vroid(?:customitem|template)$", low):
            add(token, "vroid_extracted_denied", f"{location}: VRoid custom item/template references are denied")
        elif low.endswith(".vroid"):
            add(token, "vroid_source_denied", f"{location}: references a forbidden .vroid source file")
        elif _allowed_reference(token, rel, allowed):
            if allowed not in declared_ids:
                add(allowed, "unlisted_in_manifest", f"{location}: {token!r} requires a reviewed manifest entry")
        else:
            for exempt in rule["runtime_upload_references"]:
                if rel == exempt["file"] and token == exempt["reference"]:
                    return
            add(token, "vrm_not_allowed", f"{location}: references VRM {token!r}; only {allowed!r} is allowed")

    embedded = _embedded_parts(root, allowed)
    self_files = {
        "models/ASSETS-LICENSES.toml",
        "scripts/license_policy.json",
    }
    for rel in _repo_files(root):
        path = root / rel
        low = rel.lower()
        if re.search(r"\.vroid$", low):
            add(rel, "vroid_source_denied", f"{rel}: .vroid source files are denied anywhere in the repository")
            continue
        if low.endswith(".vrm"):
            if rel != allowed:
                add(rel, "vrm_not_allowed", f"{rel}: only {allowed!r} is allowed")
            elif path.is_symlink():
                add(rel, "vroid_file_invalid", f"{rel}: symlinked VRM files are denied")
            elif rel not in declared_ids:
                add(rel, "vroid_review_required", f"{rel}: requires an explicit reviewed manifest entry")
            continue
        if _extracted_path(rel):
            add(rel, "vroid_extracted_denied", f"{rel}: extracted VRoid preset assets are denied")
            continue
        if path.is_symlink() or not path.is_file():
            continue
        try:
            members = _archive_names(path)
        except ValueError as exc:
            add(rel, "vroid_archive", str(exc))
            members = []
        for member in members:
            if is_vrm_reference(member) or _extracted_path(member):
                add(rel, "vroid_archive", f"{rel}: archive contains forbidden VRM/VRoid content {member!r}")

        head = _head(path, 4)
        if head == b"glTF" and _contains_vrm(_read_glb_json(path)):
            add(rel, "vrm_not_allowed", f"{rel}: contains a VRM/VRoid model under a different filename")
            continue
        if low.endswith(_VISUAL_EXT):
            data = path.read_bytes()
            if low.endswith(".gltf"):
                try:
                    doc = json.loads(data.decode("utf-8"))
                except (ValueError, UnicodeError) as exc:
                    add(rel, "vroid_file_invalid", f"{rel}: cannot inspect glTF content: {exc}")
                    continue
                if _contains_vrm(doc):
                    add(rel, "vrm_not_allowed", f"{rel}: contains a VRM/VRoid model")
                    continue
            if (embedded and hashlib.sha256(data).hexdigest() in embedded) or re.search(rb"vroid(?:[ _-]?studio)?", data, re.IGNORECASE):
                add(rel, "vroid_extracted_denied", f"{rel}: standalone asset contains or matches VRoid preset content")
                continue

        if rel in self_files or _is_test_or_doc(rel) or not low.endswith(_CODE_EXT):
            continue
        if low.endswith("package-lock.json"):
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for lineno, token in _file_tokens(text):
            check_reference(token, f"{rel}:{lineno}", rel)
        for candidate, category, lineno in _other_vroid_references(text):
            add(candidate, category, f"{rel}:{lineno}: references disallowed VRoid content {candidate!r}")
    return issues
