"""Data-only Office presets. Rendering and agent behavior stay outside this contract."""

import math
import json
from pathlib import Path
import re
import shutil
import struct


_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
_STATES = {"idle", "queued", "working", "reading", "thinking", "waiting", "resting", "dreaming", "meeting", "offline", "stopped"}


def authoring_capabilities():
    """Locate Blender without starting it or changing the environment."""
    executable = shutil.which("blender")
    if executable is None:
        for root in (Path("/Applications"), Path.home() / "Applications"):
            path = root / "Blender.app" / "Contents" / "MacOS" / "Blender"
            executable = shutil.which(str(path))
            if executable:
                break
    return {
        "blender": {"available": executable is not None, "executable": executable},
        "asset_handoff": {"2d": "PNG sprites", "3d": "self-contained GLB"},
        "workspace_asset_directory": "office-assets",
        "live_import": False,
    }


def key(value):
    if not isinstance(value, str) or not _KEY.fullmatch(value):
        raise ValueError("Expected an identifier of 1–64 letters, digits, dots, dashes or underscores")
    return value


def fields(value, allowed):
    if not isinstance(value, dict) or value.keys() - allowed:
        raise ValueError("Unsupported preset fields")
    return value


def motion(value):
    return {state: key(clip) for state, clip in fields(value, _STATES).items()}


def agent_motion(value):
    if not isinstance(value, dict) or len(value) > 64:
        raise ValueError("Expected up to 64 per-agent motion overrides")
    return {key(agent): motion(mapping) for agent, mapping in value.items()}


def layout2d(value):
    value = fields(value, {"cols", "rows", "tiles", "furniture"})
    cols, rows = value.get("cols"), value.get("rows")
    if any(type(n) is not int or not 1 <= n <= 64 for n in (cols, rows)):
        raise ValueError("A 2D layout must be between 1×1 and 64×64")
    tiles = value.get("tiles")
    if not isinstance(tiles, list) or len(tiles) != cols * rows or any(type(t) is not int or not 0 <= t <= 255 for t in tiles):
        raise ValueError("Provide one tile index (0–255) per grid cell")
    furniture = value.get("furniture", [])
    if not isinstance(furniture, list) or len(furniture) > 256:
        raise ValueError("A 2D layout supports up to 256 furniture placements")
    placements = []
    for item in furniture:
        item = fields(item, {"id", "asset", "col", "row"})
        col, row = item.get("col"), item.get("row")
        if type(col) is not int or type(row) is not int or not (0 <= col < cols and 0 <= row < rows):
            raise ValueError("Furniture must be inside the tile grid")
        placements.append({"id": key(item.get("id")), "asset": key(item.get("asset")), "col": col, "row": row})
    if len({item["id"] for item in placements}) != len(placements):
        raise ValueError("Furniture IDs must be unique")
    return {"cols": cols, "rows": rows, "tiles": tiles, "furniture": placements}


def vector(value):
    if not isinstance(value, list) or len(value) != 3 or any(
        type(n) not in (int, float) or not -10_000 <= n <= 10_000 or not math.isfinite(n) for n in value
    ):
        raise ValueError("Expected three finite coordinates between -10000 and 10000")
    return value


def layout3d(value):
    value = fields(value, {"scene", "camera", "placements"})
    result = {"scene": key(value.get("scene"))}
    if "camera" in value:
        camera = fields(value["camera"], {"position", "target"})
        result["camera"] = {k: vector(camera.get(k)) for k in ("position", "target")}
    placements = value.get("placements", {})
    if not isinstance(placements, dict) or len(placements) > 256:
        raise ValueError("A 3D layout supports up to 256 placements")
    result["placements"] = {}
    for name, item in placements.items():
        item = fields(item, {"asset", "position", "rotation"})
        result["placements"][key(name)] = {
            "asset": key(item.get("asset")),
            "position": vector(item.get("position")),
            "rotation": vector(item.get("rotation", [0, 0, 0])),
        }
    return result


def parse_preset(value):
    value = fields(value, {"version", "name", "default_view", "views", "assets", "motion", "agent_motion"})
    if type(value.get("version")) is not int or value["version"] != 1:
        raise ValueError("Expected Office preset version 1")
    name = value.get("name")
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
        raise ValueError("Provide a preset name of 1–80 characters")
    views = fields(value.get("views"), {"2d", "3d"})
    default = value.get("default_view")
    if not isinstance(default, str) or default not in views:
        raise ValueError("The default view must be configured")
    result = {}
    for mode, view in views.items():
        view = fields(view, {"theme", "layout", "seats", "motion", "agent_motion"})
        output = {}
        if "theme" in view:
            output["theme"] = key(view["theme"])
        if "layout" in view:
            output["layout"] = (layout2d if mode == "2d" else layout3d)(view["layout"])
        seats = view.get("seats", {})
        if not isinstance(seats, dict) or len(seats) > 64:
            raise ValueError("Expected up to 64 agent-to-seat bindings")
        output["seats"] = {key(agent): key(seat) for agent, seat in seats.items()}
        output["motion"] = motion(view.get("motion", {}))
        output["agent_motion"] = agent_motion(view.get("agent_motion", {}))
        result[mode] = output
    assets = value.get("assets", {})
    if not isinstance(assets, dict) or len(assets) > 64:
        raise ValueError("An Office preset supports up to 64 custom assets")
    normalized = {}
    for asset_id, filename in assets.items():
        key(asset_id)
        key(filename)
        if Path(filename).suffix.lower() not in {".png", ".glb"}:
            raise ValueError("Use a PNG or GLB filename from workspace/office-assets")
        normalized[asset_id] = filename
    shared = result[default]
    return {
        "version": 1, "name": name.strip(), "default_view": default, "views": result, "assets": normalized,
        "motion": motion(value.get("motion", shared["motion"])),
        "agent_motion": agent_motion(value.get("agent_motion", shared["agent_motion"])),
    }


def inspect_office_asset(workspace, filename):
    """Check the self-contained asset at the restricted authoring handoff."""
    key(filename)
    root = (workspace / "office-assets").resolve()
    path = (root / filename).resolve()
    if not root.is_relative_to(workspace.resolve()) or path.parent != root:
        raise ValueError("Office assets must stay inside workspace/office-assets")
    size = path.stat().st_size
    if not 0 < size <= 16 * 1024 * 1024:
        raise ValueError("Office assets must be at most 16 MiB")
    with path.open("rb") as source:
        if path.suffix.lower() == ".png":
            if source.read(8) != b"\x89PNG\r\n\x1a\n":
                raise ValueError("Invalid PNG header")
            return path
        if path.suffix.lower() != ".glb":
            raise ValueError("Only PNG and GLB Office assets are supported")
        header = source.read(20)
        if len(header) != 20:
            raise ValueError("Incomplete GLB header")
        magic, version, length, json_size, kind = struct.unpack("<4sIII4s", header)
        if (magic, version, length, kind) != (b"glTF", 2, size, b"JSON") or not 0 < json_size <= min(size - 20, 1 << 20):
            raise ValueError("Expected a bounded GLB 2.0 scene")
        scene = json.loads(source.read(json_size))
    if not isinstance(scene, dict) or not isinstance(scene.get("asset"), dict):
        raise ValueError("Invalid GLB scene")
    remaining = [scene]
    while remaining:
        item = remaining.pop()
        if isinstance(item, dict):
            if "uri" in item:
                raise ValueError("The GLB must embed all resources without URI references")
            remaining.extend(item.values())
        elif isinstance(item, list):
            remaining.extend(item)
    return path
