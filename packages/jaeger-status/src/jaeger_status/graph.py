"""In-memory module dependency graph and repository path mapper."""

from __future__ import annotations

import logging
from collections import deque
from pathlib import Path
from typing import Sequence

from jaeger_contracts import ModuleNode

from .catalog import (
    build_module_nodes,
    compute_package_content_hash,
    compute_package_content_hash_at_commit,
    find_repo_root,
)

logger = logging.getLogger(__name__)


class ModuleGraph:
    """Deterministic dependency and impact graph over JaegerAI packages."""

    def __init__(
        self,
        nodes: Sequence[ModuleNode],
        *,
        repo_root: Path | None = None,
    ) -> None:
        ordered = sorted(nodes, key=lambda node: node.name)
        self._nodes: dict[str, ModuleNode] = {node.name: node for node in ordered}
        self._repo_root: Path | None = (
            Path(repo_root).resolve() if repo_root is not None else None
        )

    @classmethod
    def from_repo(
        cls,
        repo_root: Path | None = None,
        *,
        compute_hashes: bool = True,
    ) -> ModuleGraph:
        root = find_repo_root() if repo_root is None else Path(repo_root).resolve()
        nodes = build_module_nodes(root, compute_hashes=compute_hashes)
        return cls(nodes, repo_root=root)

    def get_node(self, module: str) -> ModuleNode | None:
        return self._nodes.get(module)

    def list_nodes(self) -> tuple[ModuleNode, ...]:
        return tuple(self._nodes.values())

    def module_names(self) -> tuple[str, ...]:
        return tuple(self._nodes.keys())

    def dependencies_of(self, module: str) -> tuple[str, ...]:
        node = self._nodes.get(module)
        return node.dependencies if node is not None else ()

    def dependents_of(self, module: str) -> tuple[str, ...]:
        node = self._nodes.get(module)
        return node.dependents if node is not None else ()

    def transitive_dependencies(self, module: str) -> tuple[str, ...]:
        """Return all transitive dependencies of ``module`` via cycle-safe BFS."""
        if module not in self._nodes:
            return ()
        visited: set[str] = {module}
        ordered: list[str] = []
        queue: deque[str] = deque(self.dependencies_of(module))
        while queue:
            current = queue.popleft()
            if current in visited:
                continue
            visited.add(current)
            ordered.append(current)
            for nxt in self.dependencies_of(current):
                if nxt not in visited:
                    queue.append(nxt)
        return tuple(ordered)

    def transitive_dependents(self, module: str) -> tuple[str, ...]:
        """Return all transitive dependents of ``module`` via cycle-safe BFS."""
        if module not in self._nodes:
            return ()
        visited: set[str] = {module}
        ordered: list[str] = []
        queue: deque[str] = deque(self.dependents_of(module))
        while queue:
            current = queue.popleft()
            if current in visited:
                continue
            visited.add(current)
            ordered.append(current)
            for nxt in self.dependents_of(current):
                if nxt not in visited:
                    queue.append(nxt)
        return tuple(ordered)

    def modules_for_paths(self, paths: Sequence[str]) -> tuple[str, ...]:
        """Map repo-relative or absolute paths to their owning package names."""
        matched: set[str] = set()
        for raw in paths:
            normalized = self._normalize_rel_path(raw)
            if not normalized:
                continue
            parts = normalized.split("/")
            for idx, part in enumerate(parts):
                if part == "packages" and idx + 1 < len(parts):
                    candidate = parts[idx + 1]
                    if candidate in self._nodes:
                        matched.add(candidate)
                    break
        return tuple(sorted(matched))

    def compute_package_hash(self, module: str) -> str:
        """Recompute live content hash from disk when ``repo_root`` is set, else return stored hash."""
        node = self._nodes.get(module)
        if node is None:
            raise KeyError(f"Unknown module: {module}")
        if self._repo_root is not None:
            pkg_dir = self._repo_root / node.folder
            if pkg_dir.is_dir():
                return compute_package_content_hash(pkg_dir)
        return node.content_hash

    def compute_package_hash_at_commit(self, module: str, commit_sha: str) -> str:
        """Compute package content hash as of commit_sha, or empty string if unavailable."""
        node = self._nodes.get(module)
        if node is None or self._repo_root is None or not str(commit_sha or "").strip():
            return ""
        return compute_package_content_hash_at_commit(self._repo_root, node.folder, commit_sha)

    def _normalize_rel_path(self, raw_path: str) -> str:
        text = str(raw_path).strip().replace("\\", "/")
        if not text:
            return ""
        if self._repo_root is not None:
            candidate = Path(raw_path)
            if candidate.is_absolute():
                try:
                    return candidate.resolve().relative_to(self._repo_root).as_posix()
                except ValueError:
                    logger.debug(
                        "Path %r is outside repo root %s; using normalized path",
                        raw_path,
                        self._repo_root,
                        exc_info=True,
                    )
        while text.startswith("./"):
            text = text[2:]
        return text.rstrip("/")


__all__ = ["ModuleGraph"]
