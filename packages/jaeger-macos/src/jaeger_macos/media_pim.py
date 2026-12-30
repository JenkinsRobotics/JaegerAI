"""Native macOS AppleScript bridges for Contacts, Photos, Music, and Find My Shortcuts.

Reuses `jaeger_macos.appleevents.run_applescript` (serialized cross-process lock + ComputerGuard)
and `jaeger_macos.home.run_shortcut` — zero external helper daemons required.
"""

from __future__ import annotations

from typing import Any

from .appleevents import escape_applescript, run_applescript
from .home import run_shortcut


def search_contacts(query: str, *, limit: int = 10, timeout_s: float = 8.0) -> dict[str, Any]:
    """Search native Apple Contacts by name, email, or phone (read-only)."""
    clean = str(query or "").strip()
    if not clean:
        return {"ok": False, "error": "query_required", "hint": "Provide a name, email, or phone fragment to search Contacts."}
    cap = max(1, min(int(limit), 30))
    esc = escape_applescript(clean)
    script = (
        'tell application "Contacts"\n'
        f'  set matches to (every person whose name contains "{esc}")\n'
        "  set out to {}\n"
        f"  set maxN to {cap}\n"
        "  set idx to 0\n"
        "  repeat with p in matches\n"
        "    set idx to idx + 1\n"
        "    if idx > maxN then exit repeat\n"
        "    set nm to name of p\n"
        '    set em to ""\n'
        "    if (count of emails of p) > 0 then set em to value of first email of p\n"
        '    set ph to ""\n'
        "    if (count of phones of p) > 0 then set ph to value of first phone of p\n"
        '    set end of out to (nm & " | " & em & " | " & ph)\n'
        "  end repeat\n"
        '  set AppleScript\'s text item delimiters to linefeed\n'
        "  return out as text\n"
        "end tell"
    )
    res = run_applescript(script, target="contacts", timeout_seconds=timeout_s)
    if not res.get("ok"):
        return {**res, "contacts": []}
    rows = []
    for line in str(res.get("stdout") or "").splitlines():
        if not line.strip():
            continue
        parts = [p.strip() for p in line.split("|")]
        rows.append(
            {
                "name": parts[0] if len(parts) > 0 else "",
                "email": parts[1] if len(parts) > 1 else "",
                "phone": parts[2] if len(parts) > 2 else "",
            }
        )
    return {"ok": True, "count": len(rows), "contacts": rows}


def list_photo_albums(*, limit: int = 25, timeout_s: float = 8.0) -> dict[str, Any]:
    """List album names from Apple Photos (read-only)."""
    cap = max(1, min(int(limit), 50))
    script = (
        'tell application "Photos"\n'
        "  set out to {}\n"
        f"  set maxN to {cap}\n"
        "  set idx to 0\n"
        "  repeat with a in albums\n"
        "    set idx to idx + 1\n"
        "    if idx > maxN then exit repeat\n"
        "    set end of out to (name of a as text)\n"
        "  end repeat\n"
        '  set AppleScript\'s text item delimiters to linefeed\n'
        "  return out as text\n"
        "end tell"
    )
    res = run_applescript(script, target="photos", timeout_seconds=timeout_s)
    if not res.get("ok"):
        return {**res, "albums": []}
    albums = [line.strip() for line in str(res.get("stdout") or "").splitlines() if line.strip()]
    return {"ok": True, "count": len(albums), "albums": albums}


def recent_photos(*, limit: int = 10, timeout_s: float = 30.0) -> dict[str, Any]:
    """Return metadata (filename, date, name) for the latest items in Apple Photos."""
    cap = max(1, min(int(limit), 25))
    script = (
        'tell application "Photos"\n'
        "  set totalN to count of media items\n"
        '  if totalN is 0 then return ""\n'
        f"  set startN to totalN - {cap} + 1\n"
        "  if startN < 1 then set startN to 1\n"
        "  set out to {}\n"
        "  repeat with i from totalN to startN by -1\n"
        "    set itm to media item i\n"
        '    set fn to ""\n'
        "    try\n"
        "      set fn to filename of itm as text\n"
        "    end try\n"
        '    set dt to ""\n'
        "    try\n"
        "      set dt to (date of itm) as text\n"
        "    end try\n"
        '    set end of out to (fn & " | " & dt)\n'
        "  end repeat\n"
        '  set AppleScript\'s text item delimiters to linefeed\n'
        "  return out as text\n"
        "end tell"
    )
    res = run_applescript(script, target="photos", timeout_seconds=timeout_s)
    if not res.get("ok"):
        return {**res, "items": []}
    items = []
    for line in str(res.get("stdout") or "").splitlines():
        if not line.strip():
            continue
        parts = [p.strip() for p in line.split("|")]
        items.append({"filename": parts[0] if parts else "", "date": parts[1] if len(parts) > 1 else ""})
    return {"ok": True, "count": len(items), "items": items}


def export_photo(
    *,
    filename: str = "",
    index_from_latest: int = 1,
    timeout_s: float = 30.0,
) -> dict[str, Any]:
    """Export a photo from Apple Photos into ~/.cache/jaeger/photos-export/ so vision tools can inspect it."""
    import uuid
    from pathlib import Path

    export_dir = Path.home() / ".cache" / "jaeger" / "photos-export" / uuid.uuid4().hex[:12]
    export_dir.mkdir(parents=True, exist_ok=True)
    clean_name = str(filename or "").strip()
    offset = max(1, min(int(index_from_latest or 1), 100))
    dest_esc = escape_applescript(str(export_dir))
    if clean_name:
        needle_esc = escape_applescript(clean_name)
        script = (
            'tell application "Photos"\n'
            f'  set matches to (media items whose filename is "{needle_esc}")\n'
            "  if (count of matches) is 0 then error \"Photo not found\"\n"
            "  set targetItem to item 1 of matches\n"
            f'  export {{targetItem}} to POSIX file "{dest_esc}"\n'
            "  return (filename of targetItem as text)\n"
            "end tell"
        )
    else:
        script = (
            'tell application "Photos"\n'
            "  set totalN to count of media items\n"
            '  if totalN is 0 then error "No photos in library"\n'
            f"  set idx to totalN - {offset} + 1\n"
            "  if idx < 1 then set idx to 1\n"
            "  set targetItem to media item idx\n"
            f'  export {{targetItem}} to POSIX file "{dest_esc}"\n'
            "  return (filename of targetItem as text)\n"
            "end tell"
        )
    res = run_applescript(script, target="photos", timeout_seconds=timeout_s)
    if not res.get("ok"):
        return {**res, "path": ""}
    exported = sorted(p for p in export_dir.iterdir() if p.is_file())
    if not exported:
        return {"ok": False, "error": "photos_export_empty", "path": ""}
    return {
        "ok": True,
        "path": str(exported[0]),
        "filename": str(res.get("stdout") or exported[0].name).strip(),
        "count": len(exported),
    }


def music_now_playing(*, timeout_s: float = 6.0) -> dict[str, Any]:
    """Read current Apple Music playback state and track metadata."""
    script = (
        'tell application "Music"\n'
        "  set st to player state as text\n"
        '  if st is "stopped" then return "stopped|||"\n'
        "  set tr to current track\n"
        '  return st & "|" & (name of tr as text) & "|" & (artist of tr as text) & "|" & (album of tr as text)\n'
        "end tell"
    )
    res = run_applescript(script, target="music", timeout_seconds=timeout_s)
    if not res.get("ok"):
        return res
    parts = [p.strip() for p in str(res.get("stdout") or "").strip().split("|")]
    return {
        "ok": True,
        "state": parts[0] if len(parts) > 0 else "unknown",
        "track": parts[1] if len(parts) > 1 else "",
        "artist": parts[2] if len(parts) > 2 else "",
        "album": parts[3] if len(parts) > 3 else "",
    }


def music_control(action: str, *, timeout_s: float = 6.0) -> dict[str, Any]:
    """Control Apple Music transport (`play`, `pause`, `playpause`, `next`, `previous`)."""
    act = str(action or "").strip().lower()
    mapping = {
        "play": "play",
        "pause": "pause",
        "playpause": "playpause",
        "toggle": "playpause",
        "next": "next track",
        "previous": "previous track",
    }
    cmd = mapping.get(act)
    if not cmd:
        return {
            "ok": False,
            "error": f"unsupported_music_action:{act}",
            "hint": "Use one of: play, pause, playpause, next, previous.",
        }
    res = run_applescript(f'tell application "Music" to {cmd}', target="music", timeout_seconds=timeout_s)
    return {"ok": bool(res.get("ok")), "action": act, **{k: v for k, v in res.items() if k != "ok"}}


def check_find_my_shortcut(shortcut_name: str = "Find My Location", *, timeout_s: float = 12.0) -> dict[str, Any]:
    """Run an owner-configured Apple Shortcut for location / Find My checks (no private APIs)."""
    clean = str(shortcut_name or "").strip() or "Find My Location"
    res = run_shortcut(clean, timeout_s=timeout_s)
    if not res.get("ok"):
        return {
            **res,
            "shortcut": clean,
            "hint": f"Create a macOS Shortcut named '{clean}' returning current location/device status to enable Find My checks.",
        }
    return {"ok": True, "shortcut": clean, "output": str(res.get("stdout") or "").strip()}


__all__ = [
    "check_find_my_shortcut",
    "list_photo_albums",
    "music_control",
    "music_now_playing",
    "recent_photos",
    "search_contacts",
]
