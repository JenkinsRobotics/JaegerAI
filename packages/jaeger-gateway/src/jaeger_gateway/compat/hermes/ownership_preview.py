"""Read-only reconciliation preview for already visibility-checked local rows."""
from dataclasses import dataclass

from ...agent_registry import resolve_agent_id
from .phone_profiles import _id, session_profile


@dataclass(frozen=True)
class Preview:
    status: str
    candidate: str | None = None


def preview_owner(row, *, active_ids, creation_owner=None):
    """creation_owner must come from a verified same-gateway creation record."""
    if not isinstance(row, dict) or not isinstance(row.get('metadata', {}), dict):
        return Preview('invalid')
    md = row.get('metadata', {})
    if session_profile(row) is None or md.get('room_id') or row.get('room_id'):
        return Preview('excluded')
    owners = set()
    for value in (md.get('bot_id'), md.get('agent_id'), row.get('agent_id'), row.get('bot_id')):
        if value is None or value == '':
            continue
        if not isinstance(value, str) or not value.strip():
            return Preview('invalid')
        owners.add(resolve_agent_id(value))
    persisted = bool(owners)
    if creation_owner is not None:
        if not isinstance(creation_owner, str) or not creation_owner.strip():
            return Preview('invalid')
        owners.add(resolve_agent_id(creation_owner))
    if not owners:
        return Preview('unassigned')
    if len(owners) != 1:
        return Preview('conflict')
    owner = owners.pop()
    if not _id(owner) or owner not in active_ids:
        return Preview('review')
    return Preview('consistent' if persisted else 'candidate', owner)
