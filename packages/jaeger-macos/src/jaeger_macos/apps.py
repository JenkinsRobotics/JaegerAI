"""Discover the installed Apple apps and the AppleScript commands they declare."""

from pathlib import Path
import plistlib
import xml.etree.ElementTree as ET
from xml.parsers.expat import ExpatError

import logging
logger = logging.getLogger(__name__)


def apple_apps(bundle_id: str = "") -> dict:
    roots = (Path("/System/Applications"), Path("/System/Applications/Utilities"),
             Path("/System/Library/CoreServices"), Path("/Applications"), Path.home() / "Applications")
    apps = {}
    for root in roots:
        for app in sorted(root.glob("*.app")):
            try:
                with (app / "Contents/Info.plist").open("rb") as handle:
                    info = plistlib.load(handle)
            except (OSError, ValueError, ExpatError, plistlib.InvalidFileException) as exc:
                logger.debug("apple_apps: suppressed %s: %s", type(exc).__name__, exc)
                continue
            identifier = info.get("CFBundleIdentifier", "")
            if not identifier.startswith("com.apple.") or (bundle_id and identifier != bundle_id):
                continue
            if identifier in apps:
                continue
            dictionaries = sorted((app / "Contents/Resources").glob("*.sdef"))
            entry = {"name": app.stem, "bundle_id": identifier, "has_scripting_dictionary": bool(dictionaries)}
            if bundle_id:
                commands = set()
                for dictionary in dictionaries:
                    try:
                        doc = ET.parse(dictionary)
                    except (OSError, ET.ParseError) as exc:
                        return {"ok": False, "error": str(exc)}
                    commands.update(cmd.attrib["name"] for cmd in doc.iter("command") if "name" in cmd.attrib)
                entry["declared_commands"] = sorted(commands)
            apps[identifier] = entry
    if bundle_id and not apps:
        return {"ok": False, "error": "Apple app was not found in the application directories"}
    return {"ok": True, "apps": sorted(apps.values(), key=lambda item: item["name"].casefold()), "count": len(apps)}
