import hashlib
import re

from ...agent_registry import resolve_agent_id

_RESERVED = frozenset(("default", "chief", "hermes", "jaeger"))
_SAFE = re.compile(r"^[a-z][a-z0-9_-]*$")
_BAD = (
    "session_id", "agent_id", "model", "workspace", "metadata",
    "parent_session_id", "room_plumbing",
)

def _id(v):
    if not isinstance(v, str):
        return None
    s = v
    if not s or not _SAFE.fullmatch(s) or s in _RESERVED:
        return None
    return s

def agent_rows(agents):
    out = {}
    for a in agents or ():
        if not isinstance(a, dict) or a.get("disabled") or a.get("enabled") is False:
            continue
        i = _id(a.get("agent_id"))
        if not i or i in out:
            continue
        out[i] = {
            "name": i,
            "display_name": a.get("name") or i,
            "description": a.get("description") or "",
            "provider": "",
            "model": "",
            "path": "",
            "is_default": False,
            "has_avatar": False,
            "previous_names": [],
            "skill_count": 0,
        }
    return out

def select_profile(params, available, *, fallback="default"):
    p = params.get("profile")
    if p in (None, ""):
        p = fallback
    if not isinstance(p, str):
        raise ValueError("invalid profile")
    if p == "default" or p in (available or {}):
        return p
    raise ValueError("invalid profile")

def session_profile(row):
    from ...session_listing_policy import (
        INTERNAL_LISTING_SOURCES,
        _INTERNAL_EXACT_IDS,
        _INTERNAL_ID_PREFIXES,
    )

    if not isinstance(row, dict) or not isinstance(row.get("metadata", {}), dict):
        return None
    sid = str(row.get("session_id") or "")
    if sid in _INTERNAL_EXACT_IDS or sid.startswith(_INTERNAL_ID_PREFIXES):
        return None
    md = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
    src = str(md.get("source") or "").strip().lower()
    if md.get("internal") or md.get("hidden") or src == "external_channel" or src in INTERNAL_LISTING_SOURCES:
        return None
    if row.get("room_id") or md.get("room_id") or src == "bot_room" or row.get("source") == "bot_room":
        return None
    kinds = (row.get("kind"), md.get("kind"))
    if any(kind not in (None, "", "chat", "agent_chat") for kind in kinds):
        return None

    # Preserve unassigned legacy chats without choosing between conflicting owners.
    owners = set()
    for record in (md, row):
        for key in ("bot_id", "agent_id", "owner_agent"):
            if key not in record:
                continue
            value = record[key]
            if not isinstance(value, str) or not value or value != value.strip():
                return None
            owner = resolve_agent_id(value)
            if owner in _RESERVED:
                owner = "default"
            elif not _id(owner):
                return None
            owners.add(owner)
    if not owners and "agent_chat" not in kinds:
        return "default"
    return owners.pop() if len(owners) == 1 else None

def home_id(profile, store=None):
    if profile == "default":
        return getattr(store, "dispatch_id", "sess_jaeger_chat")
    p = _id(profile)
    if not p:
        raise ValueError("invalid profile")
    return "sess_phone_home_" + p

def prepare_create(params, profile, device_id):
    p = dict(params or ())
    for k in _BAD:
        if k in p and p[k] is not None and not (k == "room_plumbing" and p[k] is False):
            raise ValueError(k)
    if p.get("messages"):
        raise ValueError("messages")
    if p.get("hidden") is True and p.get("title") != "Bot Chat":
        raise ValueError("hidden")
    if p.get("cwd_explicit"):
        raise ValueError("cwd_explicit")
    out = {"source": "mobile", "title": p.get("title")}
    if profile != "default":
        if not _id(profile):
            raise ValueError("invalid profile")
        out["agent_id"] = profile
    key = p.get("idempotency_key")
    if key and (not device_id or not isinstance(key, str) or "\0" in key or len(key) > 256):
        raise ValueError("invalid chat key")
    if key:
        blob = (f"{device_id}\0{key}" if profile == "default"
                else f"{device_id}\0{profile}\0{key}")
        out["session_id"] = "sess_phone_" + hashlib.sha256(
            blob.encode("utf-8")).hexdigest()[:32]
    return out
