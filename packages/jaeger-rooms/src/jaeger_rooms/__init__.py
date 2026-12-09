"""jaeger-rooms: SQLite WAL Group Rooms, Context Channels, @mention turn routing & 1-file TEAM.md packs."""

from .router import RoomTurnRouter, extract_mentions
from .store import MAX_REACTIONS_PER_MESSAGE, Room, RoomError, RoomMessage, RoomStore
from .team_pack import TeamPack, install_team_pack, parse_team_pack, render_team_pack

__all__ = [
    "MAX_REACTIONS_PER_MESSAGE",
    "Room",
    "RoomError",
    "RoomMessage",
    "RoomStore",
    "RoomTurnRouter",
    "TeamPack",
    "extract_mentions",
    "install_team_pack",
    "parse_team_pack",
    "render_team_pack",
]
