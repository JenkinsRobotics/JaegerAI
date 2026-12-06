#!/usr/bin/env python3
"""Build an additive, single-page Jaeger-only profile for a 15-key Elgato Stream Deck."""
from __future__ import annotations

import argparse
import base64
import json
from pathlib import Path
import uuid
import zipfile

PLUGIN_ID = "com.jaegerai.control"
KEYS = (
    (("mode-cycle", "MODE"), ("headlights", "LIGHTS"), ("look-now", "LOOK"), ("interrupt", "STOP"), ("estop", "E-STOP")),
    (("duplex", "VOICE"), ("camera", "CAMERA"), ("wake-ritual", "WAKE"), ("live-vision", "VISION"), ("track", "TRACK")),
    (("watch", "WATCH"), ("daily-brief", "BRIEF"), ("sleep-mode", "SLEEP"), ("webui", "WEB UI"), ("sysmon", "SYS MON")),
)


def elgato_page_id(value: uuid.UUID) -> str:
    return (base64.b32encode(value.bytes).decode("ascii").rstrip("=")
            .translate(str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ234567", "0123456789ABCDEFGHIJKLMNOPQRSTVW")) + "Z")


def build(path: Path, model: str) -> None:
    plugin = json.loads((Path(__file__).parent / f"{PLUGIN_ID}.sdPlugin" / "manifest.json").read_bytes())
    actions = {action["UUID"]: action["Name"] for action in plugin["Actions"]}
    plugin_data = {"Name": plugin["Name"], "UUID": PLUGIN_ID, "Version": plugin["Version"]}
    keys = {}
    for y, row in enumerate(KEYS):
        for x, (key, label) in enumerate(row):
            action_id = f"{PLUGIN_ID}.{key}"
            keys[f"{x},{y}"] = {
                "ActionID": str(uuid.uuid4()), "LinkedTitle": True, "Name": actions[action_id],
                "Plugin": plugin_data, "Resources": None, "Settings": {}, "State": 0,
                "States": [{"Title": label, "ShowTitle": True}], "UUID": action_id,
            }
    assert len(keys) == 15
    root_id, page_id, empty_id = (uuid.uuid4() for _ in range(3))
    root = f"{str(root_id).upper()}.sdProfile"
    profile = {
        "Device": {"Model": model, "UUID": ""}, "Name": "Jaeger Only",
        "Pages": {"Current": str(page_id), "Default": str(empty_id), "Pages": [str(page_id)]}, "Version": "2.0",
    }
    with zipfile.ZipFile(path, "x", compression=zipfile.ZIP_DEFLATED) as archive:
        def write_json(name: str, value: dict) -> None:
            for parent in reversed(Path(name).parents):
                directory = f"{parent}/"
                if str(parent) != "." and directory not in archive.namelist():
                    archive.writestr(directory, b"")
            archive.writestr(name, json.dumps(value, separators=(",", ":")))

        write_json(f"{root}/manifest.json", profile)
        for ident, contents in ((page_id, keys), (empty_id, {})):
            write_json(f"{root}/Profiles/{elgato_page_id(ident)}/manifest.json", {
                "Controllers": [{"Type": "Keypad", "Actions": contents}],
            })


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New .streamDeckProfile file to create")
    parser.add_argument("--model", default="20GAA9902", help="Verified compatible 5×3 device model (default: 20GAA9902)")
    args = parser.parse_args()
    if args.output.suffix.lower() != ".streamdeckprofile":
        parser.error("output must end in .streamDeckProfile")
    build(args.output, args.model)
    print(args.output)


if __name__ == "__main__":
    main()
