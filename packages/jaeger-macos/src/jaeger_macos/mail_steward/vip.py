"""Fail-closed local VIP sender source reader for Apple Mail's VIPs.plist.

Owned by the Jaeger process. Zero network or cloud transmission, zero raw email
addresses or VIP display names in exceptions, logs, or __repr__.
"""

from __future__ import annotations

import email.utils
import hashlib
import logging
import os

logger = logging.getLogger(__name__)
import plistlib
import re
import stat
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, FrozenSet, List, Optional, Tuple

from .adapter import MailStoreError

DEFAULT_VIP_PLIST_PATH = Path.home() / "Library" / "Mail" / "V10" / "MailData" / "VIPs.plist"
MAX_VIP_PLIST_BYTES = 2 * 1024 * 1024  # 2 MiB safety cap

_CONTROL_OR_BIDI_RE = re.compile(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]")
_FORBIDDEN_ADDR_CHARS_RE = re.compile(r"[\s<>\"',;:\\()\[\]]")


class VIPSourceError(MailStoreError):
    """Fail-closed error raised when the local VIP source is missing, unsafe, or invalid."""


def normalize_exact_address(raw: Any) -> Optional[str]:
    """Normalize a bare email address to lowercase `local@domain`, or return None."""
    if not isinstance(raw, str):
        return None
    if _CONTROL_OR_BIDI_RE.search(raw):
        return None
    cleaned = raw.strip()
    if not cleaned or len(cleaned) > 320:
        return None
    if _FORBIDDEN_ADDR_CHARS_RE.search(cleaned):
        return None
    if cleaned.count("@") != 1:
        return None
    local, domain = cleaned.split("@", 1)
    if not local or not domain:
        return None
    if "." not in domain or domain.startswith(".") or domain.endswith(".") or ".." in domain:
        return None
    labels = domain.split(".")
    if any(not lbl or lbl.startswith("-") or lbl.endswith("-") for lbl in labels):
        return None
    return f"{local.lower()}@{domain.lower()}"


def extract_sender_addresses(
    sender: Any,
    *,
    from_header: Optional[str] = None,
) -> Tuple[str, ...]:
    """Extract exact normalized sender addresses from `sender` (and optional `From` header)."""
    if not isinstance(sender, str) or not sender.strip():
        return ()
    if _CONTROL_OR_BIDI_RE.search(sender):
        return ()

    parsed_sender = email.utils.getaddresses([sender])
    if not parsed_sender:
        return ()

    seen: List[str] = []
    for _display_name, addr in parsed_sender:
        norm = normalize_exact_address(addr)
        if norm is None:
            return ()
        if norm not in seen:
            seen.append(norm)

    if from_header is not None and from_header != "":
        if not isinstance(from_header, str) or _CONTROL_OR_BIDI_RE.search(from_header):
            return ()
        parsed_from = email.utils.getaddresses([from_header])
        if not parsed_from:
            return ()
        for _display_name, addr in parsed_from:
            norm = normalize_exact_address(addr)
            if norm is None:
                return ()
            if norm not in seen:
                seen.append(norm)

    return tuple(seen)


@dataclass(frozen=True)
class VIPSnapshot:
    """Immutable snapshot of a freshly validated VIPs.plist load."""

    _addresses: FrozenSet[str]
    entry_count: int
    raw_address_count: int
    duplicate_address_count: int
    content_sha256: str
    loaded_at_monotonic: float

    @property
    def address_count(self) -> int:
        return len(self._addresses)

    def contains_address(self, normalized_address: str) -> bool:
        return normalized_address in self._addresses

    def __repr__(self) -> str:
        return (
            f"VIPSnapshot(entry_count={self.entry_count}, "
            f"address_count={self.address_count}, "
            f"sha256={self.content_sha256[:12]}...)"
        )

    __str__ = __repr__


class LocalVIPSource:
    """Fail-closed local reader for Apple Mail's `VIPs.plist`."""

    def __init__(
        self,
        plist_path: Path = DEFAULT_VIP_PLIST_PATH,
        *,
        max_bytes: int = MAX_VIP_PLIST_BYTES,
        home_dir: Optional[Path] = None,
    ) -> None:
        if not isinstance(plist_path, (Path, str)) or not str(plist_path).strip():
            raise ValueError("plist_path must be a non-empty path")
        if type(max_bytes) is not int or max_bytes <= 0 or max_bytes > MAX_VIP_PLIST_BYTES:
            raise ValueError(f"max_bytes must be between 1 and {MAX_VIP_PLIST_BYTES}")
        if home_dir is not None and (not isinstance(home_dir, (Path, str)) or not str(home_dir).strip()):
            raise ValueError("home_dir must be a non-empty path when provided")
        self._path: Path = Path(plist_path)
        self._max_bytes: int = max_bytes
        self._home_dir: Optional[Path] = Path(home_dir) if home_dir is not None else None

    def __repr__(self) -> str:
        return "LocalVIPSource(configured=True)"

    __str__ = __repr__

    @staticmethod
    def _validate_ancestor_dir_stat(
        st: os.stat_result,
        *,
        uid: int,
        require_0700: bool,
    ) -> None:
        if not stat.S_ISDIR(st.st_mode):
            raise VIPSourceError("VIP plist ancestor is not a directory")
        if st.st_uid != uid:
            raise VIPSourceError("VIP plist ancestor owner mismatch")
        mode = stat.S_IMODE(st.st_mode)
        if require_0700:
            if mode != 0o700:
                raise VIPSourceError("Mail directory must have mode 0700 for group/world-readable VIP plist")
        else:
            if (mode & 0o022) != 0:
                raise VIPSourceError("VIP plist ancestor must not be group or world writable")
            if (mode & 0o6000) != 0:
                raise VIPSourceError("VIP plist ancestor has unsafe special permission bits")

    def _open_behind_private_mail_dir(self, abs_path: Path, *, uid: int) -> int:
        home_path = self._home_dir if self._home_dir is not None else Path.home()
        if not home_path.is_absolute() or ".." in home_path.parts:
            raise VIPSourceError("VIP plist home directory path invalid")
        abs_home = Path(os.path.abspath(home_path))
        try:
            home_resolved = home_path.resolve(strict=True)
        except OSError as exc:
            raise VIPSourceError("VIP plist home directory resolution failed") from exc
        if home_resolved != abs_home:
            raise VIPSourceError("VIP plist home directory must not traverse symlinks")

        try:
            rel = abs_path.relative_to(abs_home)
        except ValueError as exc:
            raise VIPSourceError(
                "VIP plist with group or world read permissions must be inside private Mail directory"
            ) from exc

        if len(rel.parts) < 3 or rel.parts[0] != "Library" or rel.parts[1] != "Mail":
            raise VIPSourceError(
                "VIP plist with group or world read permissions must be inside private Mail directory"
            )

        dir_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
        file_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)

        cur_fd: Optional[int] = None
        mail_dir_fd: Optional[int] = None
        try:
            try:
                cur_fd = os.open(str(abs_home), dir_flags)
            except PermissionError as exc:
                raise VIPSourceError("VIP plist ancestor permission denied") from exc
            except OSError as exc:
                raise VIPSourceError(f"VIP plist ancestor open failed ({type(exc).__name__})") from exc

            self._validate_ancestor_dir_stat(os.fstat(cur_fd), uid=uid, require_0700=False)

            for idx, part in enumerate(rel.parts[:-1]):
                try:
                    next_fd = os.open(part, dir_flags, dir_fd=cur_fd)
                except PermissionError as exc:
                    raise VIPSourceError("VIP plist ancestor permission denied") from exc
                except OSError as exc:
                    raise VIPSourceError(f"VIP plist ancestor open failed ({type(exc).__name__})") from exc

                prev_fd = cur_fd
                cur_fd = next_fd
                if prev_fd is not None and prev_fd != mail_dir_fd:
                    os.close(prev_fd)

                is_mail_dir = idx == 1
                if is_mail_dir:
                    mail_dir_fd = cur_fd
                self._validate_ancestor_dir_stat(os.fstat(cur_fd), uid=uid, require_0700=is_mail_dir)

            try:
                file_fd = os.open(rel.parts[-1], file_flags, dir_fd=cur_fd)
            except PermissionError as exc:
                raise VIPSourceError("VIP plist open permission denied") from exc
            except FileNotFoundError as exc:
                raise VIPSourceError("VIP plist disappeared before open") from exc
            except OSError as exc:
                raise VIPSourceError(f"VIP plist open failed ({type(exc).__name__})") from exc

            try:
                assert mail_dir_fd is not None
                self._validate_ancestor_dir_stat(os.fstat(mail_dir_fd), uid=uid, require_0700=True)
            except Exception:
                os.close(file_fd)
                raise

            return file_fd
        finally:
            if cur_fd is not None and cur_fd != mail_dir_fd:
                os.close(cur_fd)
            if mail_dir_fd is not None:
                os.close(mail_dir_fd)

    def load_fresh(self) -> VIPSnapshot:
        """Read and strictly validate `VIPs.plist` fresh from local disk."""
        path = self._path
        uid = os.getuid()

        if ".." in path.parts:
            raise VIPSourceError("VIP plist path must not contain parent traversal")

        try:
            lst = path.lstat()
        except FileNotFoundError as exc:
            raise VIPSourceError("VIP plist file missing") from exc
        except PermissionError as exc:
            raise VIPSourceError("VIP plist permission denied") from exc
        except OSError as exc:
            raise VIPSourceError(f"VIP plist stat failed ({type(exc).__name__})") from exc

        if stat.S_ISLNK(lst.st_mode):
            raise VIPSourceError("VIP plist must not be a symlink")
        if not stat.S_ISREG(lst.st_mode):
            raise VIPSourceError("VIP plist must be a regular file")

        abs_path = Path(os.path.abspath(path))
        try:
            resolved = path.resolve(strict=True)
        except OSError as exc:
            raise VIPSourceError("VIP plist path resolution failed") from exc
        if resolved != abs_path:
            raise VIPSourceError("VIP plist path must not traverse symlinks")

        lst_mode = stat.S_IMODE(lst.st_mode)
        owner_only_file = (lst_mode & 0o7077) == 0

        if owner_only_file:
            open_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
            try:
                fd = os.open(str(path), open_flags)
            except PermissionError as exc:
                raise VIPSourceError("VIP plist open permission denied") from exc
            except FileNotFoundError as exc:
                raise VIPSourceError("VIP plist disappeared before open") from exc
            except OSError as exc:
                raise VIPSourceError(f"VIP plist open failed ({type(exc).__name__})") from exc
        else:
            if (lst_mode & 0o022) != 0:
                raise VIPSourceError("VIP plist must not be group or world writable")
            if (lst_mode & 0o7111) != 0:
                raise VIPSourceError("VIP plist has unsafe permissions")
            fd = self._open_behind_private_mail_dir(abs_path, uid=uid)

        try:
            with os.fdopen(fd, "rb") as fh:
                fst = os.fstat(fh.fileno())
                if not stat.S_ISREG(fst.st_mode):
                    raise VIPSourceError("VIP plist fd is not a regular file")
                if fst.st_dev != lst.st_dev or fst.st_ino != lst.st_ino:
                    raise VIPSourceError("VIP plist changed during open")
                if fst.st_uid != uid:
                    raise VIPSourceError("VIP plist owner mismatch")
                fst_mode = stat.S_IMODE(fst.st_mode)
                if owner_only_file:
                    if (fst_mode & 0o7077) != 0:
                        raise VIPSourceError("VIP plist has unsafe group or world permissions")
                else:
                    if (fst_mode & 0o022) != 0:
                        raise VIPSourceError("VIP plist must not be group or world writable")
                    if (fst_mode & 0o7111) != 0:
                        raise VIPSourceError("VIP plist has unsafe permissions")
                if fst.st_nlink != 1:
                    raise VIPSourceError("VIP plist must not be hardlinked")
                if fst.st_size <= 0 or fst.st_size > self._max_bytes:
                    raise VIPSourceError("VIP plist size out of bounds")
                raw = fh.read(self._max_bytes + 1)
        except VIPSourceError:
            raise
        except OSError as exc:
            raise VIPSourceError(f"VIP plist read failed ({type(exc).__name__})") from exc

        if not raw or len(raw) > self._max_bytes:
            raise VIPSourceError("VIP plist read size out of bounds")

        try:
            parsed = plistlib.loads(raw)
        except Exception as exc:
            raise VIPSourceError("VIP plist is malformed") from exc

        if not isinstance(parsed, dict):
            raise VIPSourceError("VIP plist root must be a dict")

        normalized_addresses = set()
        raw_address_count = 0
        duplicate_address_count = 0

        for key, entry in parsed.items():
            if not isinstance(key, str) or not key.strip() or _CONTROL_OR_BIDI_RE.search(key):
                raise VIPSourceError("VIP plist contains invalid entry key")
            if not isinstance(entry, dict):
                raise VIPSourceError("VIP plist entry must be a dict")
            if "Name" not in entry or not isinstance(entry["Name"], str):
                raise VIPSourceError("VIP plist entry missing valid Name string")
            if "EmailAddresses" not in entry or not isinstance(entry["EmailAddresses"], list):
                raise VIPSourceError("VIP plist entry missing valid EmailAddresses list")
            addrs = entry["EmailAddresses"]
            if len(addrs) == 0:
                raise VIPSourceError("VIP plist entry has empty EmailAddresses list")
            for raw_addr in addrs:
                norm = normalize_exact_address(raw_addr)
                if norm is None:
                    raise VIPSourceError("VIP plist contains invalid email address")
                raw_address_count += 1
                if norm in normalized_addresses:
                    duplicate_address_count += 1
                else:
                    normalized_addresses.add(norm)

        return VIPSnapshot(
            _addresses=frozenset(normalized_addresses),
            entry_count=len(parsed),
            raw_address_count=raw_address_count,
            duplicate_address_count=duplicate_address_count,
            content_sha256=hashlib.sha256(raw).hexdigest(),
            loaded_at_monotonic=time.monotonic(),
        )

    def is_available(self) -> bool:
        try:
            self.load_fresh()
        except VIPSourceError as exc:
            logger.debug("Local VIP source unavailable: %s", type(exc).__name__)
            return False
        return True

    def is_vip_sender(
        self,
        sender: str,
        *,
        from_header: Optional[str] = None,
        snapshot: Optional[VIPSnapshot] = None,
    ) -> bool:
        snap = snapshot if snapshot is not None else self.load_fresh()
        addresses = extract_sender_addresses(sender, from_header=from_header)
        if not addresses:
            raise VIPSourceError("sender address malformed; cannot verify VIP status")
        return any(snap.contains_address(addr) for addr in addresses)


def diagnose_vip_source(plist_path: Optional[Path] = None) -> dict:
    """Read-only VIP probe: modes, uid, load error. Never returns addresses."""
    path = Path(plist_path).expanduser() if plist_path is not None else (
        Path.home() / "Library" / "Mail" / "V10" / "MailData" / "VIPs.plist"
    )
    uid = os.getuid()
    euid = os.geteuid()
    mail_dir = Path.home() / "Library" / "Mail"
    try:
        path_exists = path.exists()
    except OSError as exc:
        logger.debug("VIP path exists check denied: %s", type(exc).__name__)
        path_exists = False
    info: dict = {
        "path": str(path),
        "exists": path_exists,
        "mode": None,
        "uid": None,
        "euid": euid,
        "process_uid": uid,
        "owner_match": None,
        "nlink": None,
        "mail_dir_mode": None,
        "mail_dir_quarantined": None,
        "load_ok": False,
        "error": None,
        "error_class": None,
        "entry_count": None,
        "address_count": None,
    }
    try:
        if mail_dir.exists():
            mst = mail_dir.lstat()
            info["mail_dir_mode"] = oct(stat.S_IMODE(mst.st_mode))
            try:
                listxattr = getattr(os, "listxattr", None)
                if callable(listxattr):
                    xs = listxattr(str(mail_dir))
                    info["mail_dir_quarantined"] = any("quarantine" in str(x).lower() for x in xs)
            except OSError:
                info["mail_dir_quarantined"] = None
    except OSError as exc:
        info["mail_dir_mode"] = f"stat_failed:{type(exc).__name__}"
    try:
        lst = path.lstat()
        info["mode"] = oct(stat.S_IMODE(lst.st_mode))
        info["uid"] = int(lst.st_uid)
        info["nlink"] = int(lst.st_nlink)
        info["owner_match"] = int(lst.st_uid) == uid
    except OSError as exc:
        info["error_class"] = type(exc).__name__
        info["error"] = f"stat:{type(exc).__name__}"
        return info
    try:
        snap = LocalVIPSource(path).load_fresh()
        info["load_ok"] = True
        info["entry_count"] = int(snap.entry_count)
        info["address_count"] = int(snap.address_count)
    except VIPSourceError as exc:
        info["error_class"] = "VIPSourceError"
        info["error"] = str(exc)
    except Exception as exc:
        logger.debug("Unexpected VIP probe failure: %s", type(exc).__name__, exc_info=True)
        info["error_class"] = type(exc).__name__
        info["error"] = type(exc).__name__
    return info

