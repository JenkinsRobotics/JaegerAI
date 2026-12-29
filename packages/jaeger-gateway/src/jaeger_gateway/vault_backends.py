"""Local credential vault and masked secret requests (parity map G9).

Stores credential metadata, masked secret requests, and audit events in SQLite WAL
while keeping secret material out of SQLite, logs, events, and HTTP responses.

Secret storage backends:
- KeychainSecretBackend: macOS Keychain via /usr/bin/security -i (stdin-only so
  secrets never appear in process argv).
- EncryptedFileSecretBackend: AES-256-GCM encrypted local store with a 0o600
  key file (cross-platform fallback and isolated temp/test runtime).
- MemorySecretBackend: in-memory backend for unit tests.
"""

from __future__ import annotations

import logging

import json
import os
import secrets as stdlib_secrets
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Mapping, Protocol
from urllib.parse import urlparse

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

VALID_KINDS = ("login", "api_key", "token", "note", "custom")
VALID_REQUEST_STATUSES = ("pending", "fulfilled", "denied", "expired")
MASKED_VALUE = "••••••••"
KEYCHAIN_SERVICE = "ai.jaeger.vault"

logger = logging.getLogger(__name__)


def _now() -> float:
    return time.time()


def _normalize_kind(kind: str | None) -> str:
    value = str(kind or "login").strip().lower()
    if value not in VALID_KINDS:
        raise ValueError(f"Unsupported vault entry kind {value!r}; expected one of {', '.join(VALID_KINDS)}.")
    return value


def _normalize_domain(site_domain: str | None) -> str:
    raw = str(site_domain or "").strip().lower()
    if not raw:
        return ""
    if "://" in raw:
        parsed = urlparse(raw)
        host = (parsed.hostname or "").strip().lower()
        if not host:
            raise ValueError("Invalid site_domain URL.")
        return host
    host = raw.split("/", 1)[0].split(":", 1)[0].strip()
    if any(ch.isspace() for ch in host):
        raise ValueError("site_domain must not contain whitespace.")
    return host


def _normalize_tags(tags: Any) -> list[str]:
    if not tags:
        return []
    if isinstance(tags, str):
        raw_items = [part.strip() for part in tags.split(",")]
    elif isinstance(tags, (list, tuple, set)):
        raw_items = [str(part).strip() for part in tags]
    else:
        raise ValueError("tags must be a list of strings.")
    seen: set[str] = set()
    cleaned: list[str] = []
    for item in raw_items:
        norm = item.lower()
        if norm and norm not in seen:
            seen.add(norm)
            cleaned.append(norm[:64])
    return cleaned[:32]


def _normalize_secrets_map(secrets_map: Mapping[str, Any]) -> dict[str, str]:
    if not isinstance(secrets_map, Mapping):
        raise ValueError("secrets must be a JSON object mapping field names to string values.")
    cleaned: dict[str, str] = {}
    for raw_key, raw_val in secrets_map.items():
        key = str(raw_key or "").strip()
        if not key or len(key) > 64:
            raise ValueError("Each secret field name must be 1..64 characters.")
        if raw_val is None:
            continue
        val = str(raw_val)
        if not val:
            raise ValueError(f"Secret field {key!r} must not be empty.")
        cleaned[key] = val
    if not cleaned:
        raise ValueError("At least one non-empty secret field is required.")
    return cleaned


def _normalize_fields_list(fields: Any) -> list[str]:
    if not fields:
        return ["password"]
    if isinstance(fields, str):
        raw_items = [part.strip() for part in fields.split(",")]
    elif isinstance(fields, (list, tuple, set)):
        raw_items = [str(part).strip() for part in fields]
    else:
        raise ValueError("fields must be a list of field names.")
    seen: set[str] = set()
    cleaned: list[str] = []
    for item in raw_items:
        if item and len(item) <= 64 and item not in seen:
            seen.add(item)
            cleaned.append(item)
    return cleaned[:16] or ["password"]


class SecretBackend(Protocol):
    name: str

    def set_secret(self, entry_id: str, payload: dict[str, str]) -> None: ...

    def get_secret(self, entry_id: str) -> dict[str, str] | None: ...

    def delete_secret(self, entry_id: str) -> bool: ...


class MemorySecretBackend:
    """In-memory secret backend for unit tests (never touches disk or Keychain)."""

    name = "memory"

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._store: dict[str, dict[str, str]] = {}

    def set_secret(self, entry_id: str, payload: dict[str, str]) -> None:
        with self._lock:
            self._store[entry_id] = dict(payload)

    def get_secret(self, entry_id: str) -> dict[str, str] | None:
        with self._lock:
            data = self._store.get(entry_id)
            return dict(data) if data is not None else None

    def delete_secret(self, entry_id: str) -> bool:
        with self._lock:
            return self._store.pop(entry_id, None) is not None


class EncryptedFileSecretBackend:
    """AES-256-GCM encrypted local file secret store with a 0o600 key file."""

    name = "encrypted_file"

    def __init__(self, directory: Path) -> None:
        self._dir = Path(directory)
        self._dir.mkdir(parents=True, exist_ok=True)
        self._key_path = self._dir / "vault.key"
        self._blob_path = self._dir / "vault.enc"
        self._lock = threading.RLock()

    def _load_or_create_key(self) -> bytes:
        if self._key_path.exists():
            raw = self._key_path.read_bytes()
            if len(raw) == 32:
                return raw
        key = stdlib_secrets.token_bytes(32)
        fd = os.open(str(self._key_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, key)
        finally:
            os.close(fd)
        try:
            os.chmod(self._key_path, 0o600)
        except OSError:
            logger.debug("Best-effort POSIX chmod skipped", exc_info=True)
        return key

    def _read_all(self) -> dict[str, dict[str, str]]:
        if not self._blob_path.exists():
            return {}
        raw = self._blob_path.read_bytes()
        if len(raw) < 13:
            return {}
        key = self._load_or_create_key()
        nonce, ciphertext = raw[:12], raw[12:]
        plaintext = AESGCM(key).decrypt(nonce, ciphertext, b"jaeger-vault-v1")
        parsed = json.loads(plaintext.decode("utf-8"))
        return parsed if isinstance(parsed, dict) else {}

    def _write_all(self, data: dict[str, dict[str, str]]) -> None:
        key = self._load_or_create_key()
        nonce = stdlib_secrets.token_bytes(12)
        plaintext = json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ciphertext = AESGCM(key).encrypt(nonce, plaintext, b"jaeger-vault-v1")
        tmp_path = self._blob_path.with_suffix(".enc.tmp")
        fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, nonce + ciphertext)
        finally:
            os.close(fd)
        os.replace(tmp_path, self._blob_path)
        try:
            os.chmod(self._blob_path, 0o600)
        except OSError:
            logger.debug("Best-effort POSIX chmod skipped", exc_info=True)

    def set_secret(self, entry_id: str, payload: dict[str, str]) -> None:
        with self._lock:
            data = self._read_all()
            data[entry_id] = dict(payload)
            self._write_all(data)

    def get_secret(self, entry_id: str) -> dict[str, str] | None:
        with self._lock:
            data = self._read_all()
            item = data.get(entry_id)
            return dict(item) if isinstance(item, dict) else None

    def delete_secret(self, entry_id: str) -> bool:
        with self._lock:
            data = self._read_all()
            if entry_id not in data:
                return False
            del data[entry_id]
            self._write_all(data)
            return True


class KeychainSecretBackend:
    """macOS Keychain backend using /usr/bin/security -i (stdin-only secrets)."""

    name = "macos_keychain"

    def __init__(self, *, service: str = KEYCHAIN_SERVICE, runner: Any = None) -> None:
        self._service = service
        self._runner = runner or subprocess.run

    @staticmethod
    def _validate_account(entry_id: str) -> str:
        cleaned = str(entry_id or "").strip()
        if not cleaned or any(ch.isspace() or ch in '"' + "'" for ch in cleaned):
            raise ValueError("Invalid vault entry_id for Keychain account.")
        return cleaned

    def set_secret(self, entry_id: str, payload: dict[str, str]) -> None:
        account = self._validate_account(entry_id)
        encoded_hex = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8").hex()
        stdin_cmd = f'add-generic-password -U -s "{self._service}" -a "{account}" -X "{encoded_hex}"\n'
        proc = self._runner(
            ["/usr/bin/security", "-i"],
            input=stdin_cmd,
            text=True,
            capture_output=True,
            check=False,
            timeout=10,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"macOS Keychain write failed (exit {proc.returncode}).")

    def get_secret(self, entry_id: str) -> dict[str, str] | None:
        account = self._validate_account(entry_id)
        proc = self._runner(
            ["/usr/bin/security", "find-generic-password", "-s", self._service, "-a", account, "-w"],
            text=True,
            capture_output=True,
            check=False,
            timeout=10,
        )
        if proc.returncode != 0:
            return None
        raw = (proc.stdout or "").strip()
        if not raw:
            return None
        try:
            decoded = bytes.fromhex(raw).decode("utf-8")
        except ValueError:
            decoded = raw
        parsed = json.loads(decoded)
        return dict(parsed) if isinstance(parsed, dict) else None

    def delete_secret(self, entry_id: str) -> bool:
        account = self._validate_account(entry_id)
        proc = self._runner(
            ["/usr/bin/security", "delete-generic-password", "-s", self._service, "-a", account],
            text=True,
            capture_output=True,
            check=False,
            timeout=10,
        )
        return proc.returncode == 0


def default_vault_backend(db_path: Path) -> SecretBackend:
    override = (os.environ.get("JAEGER_VAULT_BACKEND") or "").strip().lower()
    if override == "memory":
        return MemorySecretBackend()
    if override in ("file", "encrypted_file"):
        return EncryptedFileSecretBackend(db_path.parent)
    if override in ("keychain", "macos_keychain"):
        return KeychainSecretBackend()

    # Keep tests and temporary directories completely isolated from the user's real Keychain.
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return EncryptedFileSecretBackend(db_path.parent)
    resolved = str(Path(db_path).resolve())
    tmp_root = str(Path(tempfile.gettempdir()).resolve())
    if resolved.startswith(("/tmp/", "/private/tmp/", "/var/folders/", tmp_root)):
        return EncryptedFileSecretBackend(db_path.parent)
    if sys.platform == "darwin" and Path("/usr/bin/security").exists():
        return KeychainSecretBackend()
    return EncryptedFileSecretBackend(db_path.parent)


