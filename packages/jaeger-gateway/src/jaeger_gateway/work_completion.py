"""Deterministic result checks on explicit workspace deliverables."""

import hashlib
import json
import os
from pathlib import Path
import re
import stat

from jaeger_contracts.completion import normalize_completion

_MAX_FILE_SIZE = 16 * 1024 * 1024


class _ContentMismatch(ValueError):
    pass


def _unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON key")
    return obj


def _bad_constant(_value):
    raise ValueError("non-finite JSON constant")


def _json_at(value, pointer):
    for part in pointer.split("/")[1:]:
        key = part.replace("~1", "/").replace("~0", "~")
        if isinstance(value, list) and re.fullmatch(r"0|[1-9][0-9]{0,8}", key):
            value = value[int(key)]
        elif isinstance(value, dict):
            value = value[key]
        else:
            raise KeyError(key)
    return value


def _same_json(left, right):
    if type(left) in (int, float) and type(right) in (int, float):
        return left == right
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(_same_json(left[k], value) for k, value in right.items())
    if isinstance(left, list):
        return len(left) == len(right) and all(_same_json(a, b) for a, b in zip(left, right))
    return left == right


def _verify_open_stream(stream, name, checks):
    before = os.fstat(stream.fileno())
    if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= _MAX_FILE_SIZE:
        raise ValueError("expected a nonempty regular file at most 16 MiB")
    digest = hashlib.sha256()
    content = bytearray() if checks else None
    size = 0
    while block := stream.read(65536):
        size += len(block)
        if size > _MAX_FILE_SIZE:
            raise ValueError("file exceeded size limit during verification")
        digest.update(block)
        if content is not None:
            content.extend(block)
    after = os.fstat(stream.fileno())
    if size != before.st_size or (before.st_mtime_ns, before.st_ctime_ns, before.st_size) != (
        after.st_mtime_ns, after.st_ctime_ns, after.st_size
    ):
        raise ValueError("file changed during verification")
    receipt = {"path": name, "size_bytes": size, "sha256": digest.hexdigest()}
    if content is not None:
        try:
            data = json.loads(content, object_pairs_hook=_unique_object, parse_constant=_bad_constant)
            for check in checks:
                pointer = check["pointer"]
                if not _same_json(_json_at(data, pointer), check["equals"]):
                    raise _ContentMismatch(f"JSON value does not match the approved check at {pointer or '/ (document)'!r}: {name}")
        except _ContentMismatch:
            raise
        except (ValueError, KeyError, IndexError, RecursionError) as exc:
            raise _ContentMismatch(f"The approved JSON check could not be evaluated: {name}") from exc
        receipt["verified_checks"] = [{"kind": "json_equals", "pointer": check["pointer"]} for check in checks]
    return receipt


def _check_file_windows_fallback(workspace: Path, name: str, checks):
    """Cross-platform fallback when POSIX dir_fd/O_DIRECTORY/O_NOFOLLOW are unavailable (e.g., Windows)."""
    root = workspace.resolve()
    current = root
    for part in name.split("/"):
        current = current / part
        st = os.lstat(current)
        if stat.S_ISLNK(st.st_mode):
            raise ValueError("symlinks are not allowed")
    resolved = current.resolve()
    if not resolved.is_relative_to(root):
        raise ValueError("path escapes workspace")
    before_open = os.lstat(resolved)
    if not stat.S_ISREG(before_open.st_mode):
        raise ValueError("not a regular file")
    with open(resolved, "rb") as stream:
        return _verify_open_stream(stream, name, checks)


def _check_file(workspace, name, checks):
    """Follow no symlinks, including intermediate components; do not open devices for reading."""
    has_posix_dirfd = (
        hasattr(os, "O_DIRECTORY")
        and hasattr(os, "O_NOFOLLOW")
        and hasattr(os, "O_NONBLOCK")
        and os.open in getattr(os, "supports_dir_fd", set())
        and os.stat in getattr(os, "supports_dir_fd", set())
    )
    if not has_posix_dirfd:
        return _check_file_windows_fallback(Path(workspace), name, checks)
    folder_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    parent = os.open(workspace, folder_flags)
    parts = name.split("/")
    try:
        for directory in parts[:-1]:
            child = os.open(directory, folder_flags, dir_fd=parent)
            os.close(parent)
            parent = child
        before_open = os.stat(parts[-1], dir_fd=parent, follow_symlinks=False)
        if not stat.S_ISREG(before_open.st_mode):
            raise ValueError("not a regular file")
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(fd, "rb") as stream:
            return _verify_open_stream(stream, name, checks)
    finally:
        os.close(parent)


def verify_workspace_completion(workspace, value):
    try:
        spec = normalize_completion(value)
    except ValueError as exc:
        return {"status": "failed", "error": str(exc)}
    verified = []
    for name in spec["artifacts"]:
        try:
            verified.append(_check_file(Path(workspace).resolve(), name, [c for c in spec.get("checks", []) if c["path"] == name]))
        except _ContentMismatch as exc:
            return {"status": "failed", "error": str(exc)}
        except (OSError, ValueError):
            return {"status": "failed", "error": f"Expected artifact is missing, unreadable, or invalid: {name}"}
    return {"status": "verified", "kind": "workspace_files", "artifacts": verified}
