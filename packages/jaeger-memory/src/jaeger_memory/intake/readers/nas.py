"""NAS share reader (KI-3): resumable, read-only, never mounts, never stores credentials.

Both UniFi UNAS shares are read only while they are already mounted by the owner
(``/Volumes/Personal-Drive`` and the robotics NAS volume). When a share is
unmounted the reader reports the source as unavailable and keeps its watermark;
when it is mounted again the walk resumes from the saved cursor. The reader
never runs ``mount``, never touches ``smbutil``/Keychain and never asks for a
password.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from .base import ScanResult, SourceUnavailable, lstat_entry, scan_tree
from .files import MAX_HASH_BYTES, MAX_TEXT_BYTES, extract_file, file_item

#: Two NAS shares; read only while mounted, never mounted by Jaeger.
NAS_SOURCES: dict[str, str] = {
    "nas_personal": "/Volumes/Personal-Drive",
    "nas_robotics": "/Volumes/Jenkins_Robotics",
}


class NasReader:
    """Read one mounted NAS share into intake items, resumably and read-only."""

    kind = "nas"

    def __init__(
        self,
        source: str,
        root: Path | str,
        *,
        max_text_bytes: int = MAX_TEXT_BYTES,
        max_hash_bytes: int = MAX_HASH_BYTES,
    ) -> None:
        self.source = source
        self.root = Path(root).expanduser()
        self.max_text_bytes = max_text_bytes
        self.max_hash_bytes = max_hash_bytes

    def available(self) -> bool:
        """True while the share is mounted at its mount point."""
        return self.root.is_dir()

    def scan(self, cursor: Mapping[str, Any] | None = None, *, limit: int = 100) -> ScanResult:
        if not self.available():
            raise SourceUnavailable(f"NAS share {self.source} is not mounted at {self.root}")

        def visit(root_idx: int, path: Path, rel: str) -> dict[str, Any]:
            extraction = extract_file(
                path, max_text_bytes=self.max_text_bytes, max_hash_bytes=self.max_hash_bytes
            )
            return file_item(
                source=self.source,
                source_id=rel,
                path=path,
                extraction=extraction,
                extra_meta={"root": str(self.root)},
            )

        result = scan_tree([self.root], cursor, limit=limit, visit=visit, missing_roots="unavailable")
        return ScanResult(
            source=self.source,
            items=result.items,
            cursor=result.state,
            complete=result.complete,
        )

    def root_stat(self) -> Any:
        """Mount-point metadata (used by status reporting; never a mount attempt)."""
        return lstat_entry(self.root)
