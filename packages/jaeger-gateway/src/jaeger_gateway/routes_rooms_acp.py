"""Compatibility import for the retired group-rooms route module (parity map C2).

Group rooms (/v1/rooms*) are removed. Team pack and ACP routes live in routes_team_packs_acp.py.
server.py still imports `register_rooms_acp_routes` from here (server.py has uncommitted owner
edits, so it was left untouched). Switch that import to
`routes_team_packs_acp.register_team_packs_acp_routes` and delete this file.
"""

from __future__ import annotations

from .routes_team_packs_acp import register_team_packs_acp_routes as register_rooms_acp_routes

__all__ = ["register_rooms_acp_routes"]
