"""Data-only verifiable work completion contracts."""

from collections.abc import Mapping
import json

_BLOCKED_NAMES = {
    "secrets.json", "secrets.env", "credentials.json", "identity.json",
    "entity_identity.json", "owner_profile.json", "remote_hosts.json",
    "mcp_servers.json", "permission_rules.json", "id_rsa", "id_ed25519",
}
_BLOCKED_SUFFIXES = (
    ".db", ".sqlite", ".sqlite3", ".wal", ".shm",
    ".db-wal", ".db-shm", ".sqlite-wal", ".sqlite-shm", ".sqlite3-wal", ".sqlite3-shm",
    ".pem", ".key", ".p12", ".pfx",
)


def normalize_completion(value):
    """Accept a small data-only contract. Never accept a command."""
    if not isinstance(value, Mapping) or "artifacts" not in value or set(value) - {"artifacts", "checks"}:
        raise ValueError("Provide an artifacts list and optional data checks.")
    paths = value["artifacts"]
    if not isinstance(paths, list) or not 1 <= len(paths) <= 4:
        raise ValueError("Declare between one and four expected workspace files.")
    clean = []
    for path in paths:
        if not isinstance(path, str) or not 1 <= len(path) <= 240 or "\\" in path or "\x00" in path:
            raise ValueError("Artifact paths must be workspace-relative file paths.")
        parts = path.split("/")
        if any(not part or part.startswith(".") or part.casefold() in _BLOCKED_NAMES for part in parts):
            raise ValueError("Artifact paths cannot leave the workspace or point to hidden or credential files.")
        leaf = parts[-1].casefold()
        if any(leaf.endswith(ext) for ext in _BLOCKED_SUFFIXES):
            raise ValueError("Credential and database files are not deliverable files.")
        clean.append(path)
    if len({p.casefold() for p in clean}) != len(clean):
        raise ValueError("Artifact paths must be unique.")
    result = {"artifacts": clean}
    checks = value.get("checks", [])
    if not isinstance(checks, list) or len(checks) > 12:
        raise ValueError("Provide at most twelve data checks.")
    normalized = []
    for check in checks:
        if not isinstance(check, Mapping) or set(check) != {"path", "pointer", "equals"}:
            raise ValueError("A JSON check needs path, pointer, and equals.")
        path, pointer = check["path"], check["pointer"]
        if not isinstance(path, str) or path not in clean:
            raise ValueError("A data check must target a declared artifact.")
        if not isinstance(pointer, str) or len(pointer) > 240 or (pointer and not pointer.startswith("/")):
            raise ValueError("Use an RFC 6901 JSON pointer, or an empty pointer for the whole document.")
        if any(part.replace("~0", "").replace("~1", "").find("~") >= 0 for part in pointer.split("/")):
            raise ValueError("An invalid escape appears in the JSON pointer.")
        try:
            encoded = json.dumps(check["equals"], allow_nan=False)
        except (TypeError, ValueError, RecursionError) as exc:
            raise ValueError("The expected value must be JSON data.") from exc
        if len(encoded) > 8192:
            raise ValueError("An expected value must be at most 8 KiB of JSON.")
        normalized.append({"path": path, "pointer": pointer, "equals": json.loads(encoded)})
    if normalized:
        result["checks"] = normalized
    return result
