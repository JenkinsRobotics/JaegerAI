"""Authoritative package catalog discovery, ARCHITECTURE.md parsing, and hashing."""

from __future__ import annotations

import hashlib
import logging
import subprocess
import threading
import time
import re
import tomllib
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

from jaeger_contracts import ModuleNode

_BACKTICK_RE = re.compile(r"`([^`]+)`")
_PEP508_NAME_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")
_PEP503_NORM_RE = re.compile(r"[-_.]+")

_EXCLUDED_DIR_NAMES = frozenset(
    {
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".git",
        ".venv",
        "venv",
        "node_modules",
        ".turbo",
        ".next",
        ".cache",
        "build",
        "htmlcov",
        ".tox",
        ".eggs",
    }
)
_EXCLUDED_FILE_NAMES = frozenset({".DS_Store", "Thumbs.db"})
_EXCLUDED_SUFFIXES = frozenset({".pyc", ".pyo", ".pyd"})


def find_repo_root(start: Path | None = None) -> Path:
    """Locate the JaegerAI repository root by walking upward for ARCHITECTURE.md and packages/."""
    origin = Path(__file__).resolve() if start is None else Path(start).resolve()
    current = origin if origin.is_dir() else origin.parent
    for candidate in (current, *current.parents):
        if (candidate / "docs" / "architecture" / "ARCHITECTURE.md").is_file() and (
            candidate / "packages"
        ).is_dir():
            return candidate
    raise FileNotFoundError(
        f"Could not locate JaegerAI repository root starting from {origin}"
    )


def _category_from_subsection(heading: str) -> str:
    lowered = heading.lower()
    if "8.1" in lowered or "core agent" in lowered:
        return "core_agent"
    if "8.2" in lowered or "core plumbing" in lowered:
        return "core_plumbing"
    if "8.3" in lowered or "integration" in lowered:
        return "integration"
    if "8.4" in lowered or "optional add-on" in lowered:
        return "optional_addon"
    return ""


def _split_markdown_row(line: str) -> list[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    return [cell.strip() for cell in stripped.split("|")]


def _is_separator_row(cells: list[str]) -> bool:
    if not cells:
        return False
    return all(bool(cell) and set(cell) <= {"-", ":", " "} for cell in cells)


def _parse_owned_state_cell(cell: str) -> tuple[str, ...]:
    cleaned = cell.strip()
    lowered = cleaned.lower()
    if not cleaned or lowered.startswith("none") or lowered.startswith("in-memory"):
        return ()
    backticked = [m.strip() for m in _BACKTICK_RE.findall(cleaned) if m.strip()]
    if backticked:
        return tuple(dict.fromkeys(backticked))
    parts = [part.strip() for part in cleaned.split(",") if part.strip()]
    filtered = [p for p in parts if not p.lower().startswith("none")]
    return tuple(dict.fromkeys(filtered))


def _parse_documented_deps_cell(cell: str) -> tuple[str, ...]:
    cleaned = cell.strip()
    if not cleaned or cleaned.lower().startswith("none"):
        return ()
    backticked = [m.strip() for m in _BACKTICK_RE.findall(cleaned) if m.strip()]
    normalized: list[str] = []
    for token in backticked:
        norm = _PEP503_NORM_RE.sub("-", token).lower()
        if not norm.startswith("jaeger-"):
            norm = f"jaeger-{norm}"
        normalized.append(norm)
    return tuple(dict.fromkeys(normalized))


def parse_architecture_section8(arch_path: Path) -> dict[str, dict[str, Any]]:
    """Parse Section 8 markdown tables in ``docs/architecture/ARCHITECTURE.md``."""
    text = Path(arch_path).read_text(encoding="utf-8")
    lines = text.splitlines()

    in_section8 = False
    current_category = ""
    header_indices: dict[str, int] | None = None
    entries: dict[str, dict[str, Any]] = {}

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("## "):
            if stripped.startswith("## 8."):
                in_section8 = True
                current_category = ""
                header_indices = None
                continue
            if in_section8:
                break
            continue

        if not in_section8:
            continue

        if stripped.startswith("### "):
            current_category = _category_from_subsection(stripped)
            header_indices = None
            continue

        if not stripped.startswith("|"):
            header_indices = None
            continue

        cells = _split_markdown_row(stripped)
        if _is_separator_row(cells):
            continue

        if header_indices is None:
            lowered_cells = [c.lower() for c in cells]
            pkg_idx = next((i for i, c in enumerate(lowered_cells) if "package" in c), -1)
            deps_idx = next((i for i, c in enumerate(lowered_cells) if "dependenc" in c), -1)
            state_idx = next((i for i, c in enumerate(lowered_cells) if "owned state" in c), -1)
            if pkg_idx >= 0:
                header_indices = {
                    "package": pkg_idx,
                    "deps": deps_idx,
                    "state": state_idx,
                }
            continue

        pkg_idx = header_indices["package"]
        if pkg_idx >= len(cells):
            continue

        raw_pkg_cell = cells[pkg_idx]
        bt_matches = _BACKTICK_RE.findall(raw_pkg_cell)
        folder_ref = bt_matches[0].strip() if bt_matches else raw_pkg_cell.strip()
        if not folder_ref.startswith("packages/jaeger-"):
            continue

        pkg_name = folder_ref.removeprefix("packages/").strip("/")
        deps_idx = header_indices["deps"]
        state_idx = header_indices["state"]

        documented_deps = (
            _parse_documented_deps_cell(cells[deps_idx])
            if 0 <= deps_idx < len(cells)
            else ()
        )
        owned_state = (
            _parse_owned_state_cell(cells[state_idx])
            if 0 <= state_idx < len(cells)
            else ()
        )

        entries[pkg_name] = {
            "category": current_category,
            "owned_state": owned_state,
            "documented_deps": documented_deps,
            "folder": f"packages/{pkg_name}",
        }

    return entries


def parse_pyproject_jaeger_deps(pyproject_path: Path) -> tuple[str, ...]:
    """Read ``[project].dependencies`` via stdlib ``tomllib`` and extract ``jaeger-*`` names."""
    path = Path(pyproject_path)
    if not path.is_file():
        return ()

    data = tomllib.loads(path.read_text(encoding="utf-8"))
    project = data.get("project")
    if not isinstance(project, dict):
        return ()

    raw_deps = project.get("dependencies")
    if not isinstance(raw_deps, list):
        return ()

    deps: set[str] = set()
    for item in raw_deps:
        if not isinstance(item, str):
            continue
        match = _PEP508_NAME_RE.match(item)
        if not match:
            continue
        normalized = _PEP503_NORM_RE.sub("-", match.group(1)).lower()
        if normalized.startswith("jaeger-"):
            deps.add(normalized)

    return tuple(sorted(deps))


def _is_excluded_rel_path(rel_path: Path) -> bool:
    for part in rel_path.parts:
        if part in _EXCLUDED_DIR_NAMES or part.endswith(".egg-info"):
            return True
    if rel_path.name in _EXCLUDED_FILE_NAMES:
        return True
    if rel_path.suffix in _EXCLUDED_SUFFIXES:
        return True
    return False


_PACKAGE_HASH_CACHE_LOCK = threading.Lock()
# (signature, digest, computed_at_ns)
_PACKAGE_HASH_CACHE: dict[str, tuple[tuple[tuple[str, int, int], ...], str, int]] = {}
# Git-style racy-clean margin: a cached digest is trusted only when every file
# mtime is more than this many nanoseconds older than the time the digest was computed.
_RACY_MTIME_MARGIN_NS = 2_000_000_000


def compute_package_content_hash(package_dir: Path) -> str:
    """Compute a deterministic SHA-256 hex digest over all real source, manifests, and tests.

    Uses a stat-signature cache (rel_posix, st_size, st_mtime_ns) so repeated
    evaluations avoid re-reading unchanged files. The cached digest is reused
    only when the signature matches and every file mtime is safely older than
    the time that digest was computed. Otherwise the file bytes are rehashed,
    so a same-size rewrite that preserves mtime is still detected.
    """
    root = Path(package_dir)
    files: list[tuple[str, Path, int, int]] = []

    if root.is_dir():
        for file_path in root.rglob("*"):
            if not file_path.is_file():
                continue
            rel = file_path.relative_to(root)
            if _is_excluded_rel_path(rel):
                continue
            st = file_path.stat()
            files.append((rel.as_posix(), file_path, st.st_size, st.st_mtime_ns))

    files.sort(key=lambda item: item[0])
    cache_key = str(root.resolve()) if root.exists() else str(root)
    sig = tuple((rel_posix, size, mtime_ns) for rel_posix, _, size, mtime_ns in files)

    with _PACKAGE_HASH_CACHE_LOCK:
        cached = _PACKAGE_HASH_CACHE.get(cache_key)
        if cached is not None and cached[0] == sig and _cached_digest_is_trustworthy(sig, cached[2]):
            return cached[1]

    digest = _hash_package_entries(
        (rel_posix, file_path.read_bytes()) for rel_posix, file_path, _, _ in files
    )
    with _PACKAGE_HASH_CACHE_LOCK:
        _PACKAGE_HASH_CACHE[cache_key] = (sig, digest, time.time_ns())
    return digest




_COMMIT_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")
_COMMIT_HASH_CACHE_LOCK = threading.Lock()
_COMMIT_HASH_CACHE: dict[tuple[str, str, str], str] = {}


def _hash_package_entries(entries) -> str:
    """Hash sorted (rel_posix, content_bytes) pairs identically to compute_package_content_hash."""
    hasher = hashlib.sha256()
    for rel_posix, content in entries:
        hasher.update(rel_posix.encode("utf-8"))
        hasher.update(b"\x00")
        hasher.update(str(len(content)).encode("ascii"))
        hasher.update(b"\x00")
        hasher.update(content)
        hasher.update(b"\x00")
    return hasher.hexdigest()


def compute_package_content_hash_at_commit(
    repo_root: Path,
    package_rel_path: str,
    commit_sha: str,
) -> str:
    """Compute the package content hash as of a historical git commit.

    Uses the exact same path exclusion filter and SHA-256 framing as
    compute_package_content_hash. Returns "" safely and deterministically
    when the commit is missing, git history is unavailable (e.g. shallow CI
    checkouts), or the package did not exist at that commit.
    """
    sha = str(commit_sha or "").strip()
    if not _COMMIT_SHA_RE.match(sha):
        return ""
    rel_prefix = str(package_rel_path or "").strip().strip("/").replace("\\", "/")
    if not rel_prefix:
        return ""
    root = Path(repo_root).resolve()
    cache_key = (str(root), rel_prefix, sha)
    with _COMMIT_HASH_CACHE_LOCK:
        cached = _COMMIT_HASH_CACHE.get(cache_key)
        if cached is not None:
            return cached

    try:
        ls_proc = subprocess.run(
            ["git", "-C", str(root), "ls-tree", "-r", "-z", sha, "--", rel_prefix],
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        logger.debug("git ls-tree failed for %s at %s", rel_prefix, sha, exc_info=True)
        return ""

    if ls_proc.returncode != 0 or not ls_proc.stdout:
        with _COMMIT_HASH_CACHE_LOCK:
            _COMMIT_HASH_CACHE[cache_key] = ""
        return ""

    prefix_slash = f"{rel_prefix}/"
    blob_entries: list[tuple[str, str]] = []
    for raw_entry in ls_proc.stdout.split(b"\x00"):
        if not raw_entry:
            continue
        tab_idx = raw_entry.find(b"\t")
        if tab_idx == -1:
            continue
        meta = raw_entry[:tab_idx].decode("ascii", errors="replace").split()
        if len(meta) != 3:
            continue
        mode, obj_type, oid = meta
        if obj_type != "blob" or mode not in ("100644", "100755"):
            continue
        full_path = raw_entry[tab_idx + 1:].decode("utf-8", errors="surrogateescape")
        if not full_path.startswith(prefix_slash):
            continue
        rel_posix = full_path[len(prefix_slash):]
        if _is_excluded_rel_path(Path(rel_posix)):
            continue
        blob_entries.append((rel_posix, oid))

    if not blob_entries:
        with _COMMIT_HASH_CACHE_LOCK:
            _COMMIT_HASH_CACHE[cache_key] = ""
        return ""

    blob_entries.sort(key=lambda item: item[0])
    batch_input = "".join(f"{oid}\n" for _, oid in blob_entries).encode("ascii")
    try:
        cat_proc = subprocess.run(
            ["git", "-C", str(root), "cat-file", "--batch"],
            input=batch_input,
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        logger.debug("git cat-file failed for %s at %s", rel_prefix, sha, exc_info=True)
        return ""

    if cat_proc.returncode != 0:
        return ""

    buf = cat_proc.stdout
    pos = 0
    total = len(buf)
    hashed_items: list[tuple[str, bytes]] = []
    for rel_posix, _oid in blob_entries:
        nl = buf.find(b"\n", pos)
        if nl == -1:
            return ""
        header = buf[pos:nl].decode("ascii", errors="replace").split()
        if len(header) < 3 or header[1] != "blob":
            return ""
        try:
            size = int(header[2])
        except ValueError:
            logger.debug("Invalid git cat-file blob size header for %s at %s", rel_posix, sha, exc_info=True)
            return ""
        content_start = nl + 1
        content_end = content_start + size
        if content_end > total:
            return ""
        hashed_items.append((rel_posix, buf[content_start:content_end]))
        pos = content_end + 1  # trailing LF after blob

    digest = _hash_package_entries(hashed_items)
    with _COMMIT_HASH_CACHE_LOCK:
        _COMMIT_HASH_CACHE[cache_key] = digest
    return digest


def _cached_digest_is_trustworthy(
    sig: tuple[tuple[str, int, int], ...],
    computed_at_ns: int,
) -> bool:
    """Return True only when every cached file mtime is safely older than computed_at_ns."""
    threshold = computed_at_ns - _RACY_MTIME_MARGIN_NS
    for _rel, _size, mtime_ns in sig:
        if mtime_ns >= threshold:
            return False
    return True


def discover_repo_packages(repo_root: Path) -> tuple[str, ...]:
    """Return sorted names of all ``packages/jaeger-*`` directories in ``repo_root``."""
    packages_dir = Path(repo_root) / "packages"
    if not packages_dir.is_dir():
        return ()
    return tuple(
        sorted(
            entry.name
            for entry in packages_dir.iterdir()
            if entry.is_dir() and entry.name.startswith("jaeger-")
        )
    )


def _detect_python_package(package_dir: Path, package_name: str) -> str:
    expected = package_name.replace("-", "_")
    src_dir = package_dir / "src"
    if src_dir.is_dir():
        expected_dir = src_dir / expected
        if expected_dir.is_dir() and (expected_dir / "__init__.py").is_file():
            return expected
        candidates = sorted(
            child.name
            for child in src_dir.iterdir()
            if child.is_dir()
            and child.name not in _EXCLUDED_DIR_NAMES
            and not child.name.endswith(".egg-info")
            and (child / "__init__.py").is_file()
        )
        if candidates:
            return candidates[0]

    flat_dir = package_dir / expected
    if flat_dir.is_dir() and (flat_dir / "__init__.py").is_file():
        return expected

    return ""


def build_module_nodes(
    repo_root: Path,
    *,
    compute_hashes: bool = True,
) -> tuple[ModuleNode, ...]:
    """Build deterministic ``ModuleNode`` descriptors for every ``packages/jaeger-*`` package."""
    root = Path(repo_root).resolve()
    package_names = discover_repo_packages(root)

    arch_path = root / "docs" / "architecture" / "ARCHITECTURE.md"
    arch_entries = parse_architecture_section8(arch_path) if arch_path.is_file() else {}

    deps_by_pkg: dict[str, tuple[str, ...]] = {}
    dependents_map: dict[str, set[str]] = {name: set() for name in package_names}

    for name in package_names:
        pkg_dir = root / "packages" / name
        deps = tuple(
            dep for dep in parse_pyproject_jaeger_deps(pkg_dir / "pyproject.toml") if dep != name
        )
        deps_by_pkg[name] = deps
        for dep in deps:
            if dep in dependents_map:
                dependents_map[dep].add(name)

    nodes: list[ModuleNode] = []
    for name in package_names:
        pkg_dir = root / "packages" / name
        arch_meta = arch_entries.get(name, {})
        nodes.append(
            ModuleNode(
                name=name,
                folder=f"packages/{name}",
                category=str(arch_meta.get("category") or ""),
                python_package=_detect_python_package(pkg_dir, name),
                dependencies=deps_by_pkg[name],
                dependents=tuple(sorted(dependents_map[name])),
                owned_state=tuple(arch_meta.get("owned_state") or ()),
                content_hash=compute_package_content_hash(pkg_dir) if compute_hashes else "",
            )
        )

    return tuple(nodes)


__all__ = [
    "build_module_nodes",
    "compute_package_content_hash",
    "compute_package_content_hash_at_commit",
    "discover_repo_packages",
    "find_repo_root",
    "parse_architecture_section8",
    "parse_pyproject_jaeger_deps",
]
