"""Compatibility import for the retired group-rooms service (parity map C2).

Group rooms are removed; team pack import/export lives in team_pack_service.py. serve_launcher.py
still imports these names from here (it has uncommitted owner edits, so it was left untouched).
Switch it to team_pack_service, drop its post_room_message and rooms wiring, and delete this file.
"""

from __future__ import annotations

from typing import Any

from .team_pack_service import export_team_pack_markdown, import_team_pack_markdown

ROOMS_RETIRED_ERROR = "Group rooms were retired in Jaeger 0.0.9. Use bot-to-bot messages (/v1/bots/message) instead."


def post_room_message(_rt: Any, _room_id_or_slug: str, **_kwargs: Any) -> dict[str, Any]:
    """Group rooms are retired; always refuses."""
    return {"ok": False, "error": ROOMS_RETIRED_ERROR}


__all__ = ["ROOMS_RETIRED_ERROR", "export_team_pack_markdown", "import_team_pack_markdown", "post_room_message"]
