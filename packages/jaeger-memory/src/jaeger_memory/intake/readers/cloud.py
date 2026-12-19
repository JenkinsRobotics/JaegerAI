"""Cloud-drive reader (KI-3): placeholder-aware, read-only, never downloads.

Google Drive, OneDrive Personal and iCloud Drive are read from their local
File Provider mount points under ``~/Library``. Files that are online-only
exist locally as dataless placeholders; they are recorded from ``lstat``
metadata only and never opened, so no provider download is ever triggered.
Local (materialized) files are read read-only and hashed like any other file.

iCloud Drive has two local copies (``Mobile Documents/com~apple~CloudDocs`` and
the ``CloudStorage/iCloudDrive-*`` folder); both are walked under the same
source, and identical copies are linked by content hash downstream.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Sequence

from .base import ScanResult, SourceUnavailable, scan_tree
from .files import MAX_HASH_BYTES, MAX_TEXT_BYTES, extract_file, file_item

#: Local File Provider mount points, relative to the user's home directory.
CLOUD_SOURCE_ROOTS: dict[str, tuple[str, ...]] = {
    "gdrive": ("Library/CloudStorage/GoogleDrive-*",),
    "onedrive": ("Library/CloudStorage/OneDrive-Personal",),
    "icloud": (
        "Library/Mobile Documents/com~apple~CloudDocs",
        "Library/CloudStorage/iCloudDrive-*",
    ),
}


def expand_cloud_roots(home: Path | str | None = None) -> dict[str, list[Path]]:
    """Expand the configured cloud root patterns against a home directory."""
    base = Path(home).expanduser() if home else Path.home()
    expanded: dict[str, list[Path]] = {}
    for source, patterns in CLOUD_SOURCE_ROOTS.items():
        roots: list[Path] = []
        for pattern in patterns:
            if any(ch in pattern for ch in "*?["):
                roots.extend(sorted(base.glob(pattern)))
            else:
                candidate = base / pattern
                if candidate.exists():
                    roots.append(candidate)
        expanded[source] = roots
    return expanded


class CloudReader:
    """Read one cloud drive's local folders into intake items, placeholder-aware."""

    kind = "cloud"

    def __init__(
        self,
        source: str,
        roots: Sequence[Path | str],
        *,
        max_text_bytes: int = MAX_TEXT_BYTES,
        max_hash_bytes: int = MAX_HASH_BYTES,
    ) -> None:
        self.source = source
        self.roots = [Path(root).expanduser() for root in roots]
        self.labels = [root.name for root in self.roots]
        if len(set(self.labels)) != len(self.labels):
            raise ValueError(f"cloud roots for {source} must have unique folder names")
        self.max_text_bytes = max_text_bytes
        self.max_hash_bytes = max_hash_bytes

    def available(self) -> bool:
        """True while at least one local cloud folder exists."""
        return any(root.is_dir() for root in self.roots)

    def scan(self, cursor: Mapping[str, Any] | None = None, *, limit: int = 100) -> ScanResult:
        if not self.available():
            raise SourceUnavailable(f"no local folder for cloud source {self.source} is present")

        def visit(root_idx: int, path: Path, rel: str) -> dict[str, Any]:
            extraction = extract_file(
                path, max_text_bytes=self.max_text_bytes, max_hash_bytes=self.max_hash_bytes
            )
            return file_item(
                source=self.source,
                source_id=f"{self.labels[root_idx]}/{rel}",
                path=path,
                extraction=extraction,
                extra_meta={"root": str(self.roots[root_idx])},
            )

        result = scan_tree(self.roots, cursor, limit=limit, visit=visit, missing_roots="skip")
        return ScanResult(
            source=self.source,
            items=result.items,
            cursor=result.state,
            complete=result.complete,
        )
