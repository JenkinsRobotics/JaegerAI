"""On-demand Nexus group history recall with membership, workspace, and privacy boundaries."""

from __future__ import annotations

from contextvars import ContextVar
from typing import Any

# Origin session ID and authenticated agent identity. Never trust tool arguments for scope.
SCOPE: ContextVar[tuple[str, str] | None] = ContextVar("channel_scope", default=None)


def _visible(alias: str) -> str:
    return (
        f" AND NOT EXISTS (SELECT 1 FROM json_each({alias}.metadata_json)"
        " WHERE key IN ('private','restricted','hidden','deleted','guest','incognito','local_only',"
        "'temporary','isolated','journal_excluded','privacy_scope','tenant_id','profile_id',"
        "'channel_id','guest_id','owner_id','user_id') AND value IS NOT 0)"
    )


# Both directions of the Nexus link, current membership, workspace match, and messages
# share a single SQLite snapshot on every query (including after removal/re-join).
# Allows both specialist DMs (bot_dm/agent_chat) and the owner's primary chat (agent='jaeger').
_ROOMS = (
    """
FROM sessions d
JOIN core_group_members m ON m.member_id=:agent AND m.kind='agent'
JOIN core_groups g ON g.group_id=m.group_id AND g.status='active'
JOIN sessions s ON s.session_id=json_extract(g.metadata_json,'$.session_id') AND s.workspace=d.workspace
WHERE d.session_id=:origin AND d.status IN ('idle','running','active')
AND s.status IN ('idle','running','active')
AND (
    (
        json_extract(d.metadata_json,'$.kind') IN ('bot_dm','agent_chat')
        AND coalesce(json_extract(d.metadata_json,'$.bot_id'),json_extract(d.metadata_json,'$.agent_id'))=:agent
        AND coalesce(json_extract(d.metadata_json,'$.agent_id'),:agent)=:agent
    )
    OR (
        :agent='jaeger'
        AND coalesce(json_extract(d.metadata_json,'$.kind'),'chat')='chat'
        AND coalesce(json_extract(d.metadata_json,'$.agent_id'),'jaeger') IN ('','default','jaeger')
        AND coalesce(json_extract(d.metadata_json,'$.character_id'),'default') IN ('','default')
    )
    OR (
        json_extract(d.metadata_json,'$.kind')='group'
        AND d.session_id=s.session_id
    )
)
AND json_extract(g.metadata_json,'$.source')='nexus_sessions_groups'
AND json_extract(s.metadata_json,'$.kind')='group'
AND json_extract(s.metadata_json,'$.group_id')=g.group_id
AND EXISTS (SELECT 1 FROM json_each(s.metadata_json,'$.agent_ids') WHERE value=:agent)
AND NOT EXISTS (SELECT 1 FROM external_channel_threads WHERE session_id IN (d.session_id,s.session_id))
AND NOT EXISTS (SELECT 1 FROM external_channel_messages WHERE session_id IN (d.session_id,s.session_id))
"""
    + "".join(_visible(alias) for alias in ("d", "s", "g"))
)


def recall(runtime: Any, args: dict[str, Any]) -> dict[str, Any]:
    """List joined group channels or page recent non-private messages for one joined group."""
    scope = SCOPE.get()
    if not scope or not scope[1] or set(args) - {"group_id", "before_seq", "query"}:
        raise PermissionError("Channel recall unavailable")
    if runtime.store.awake.chat_settings().get("chat_recall") is not True:
        raise PermissionError("Channel recall disabled")
    origin, agent = scope
    params = {
        "origin": origin,
        "agent": agent,
        "gid": args.get("group_id"),
        "before": args.get("before_seq", 2**63 - 1),
        "query": args.get("query", ""),
    }
    with runtime.store._connect() as db:
        if "group_id" not in args:
            rows = db.execute("SELECT g.group_id, g.name " + _ROOMS + " ORDER BY g.name", params)
            return {"channels": [dict(row) for row in rows]}
        sql = (
            "WITH rooms AS (SELECT g.group_id, s.session_id, m.joined_at "
            + _ROOMS
            + """
            AND g.group_id=:gid)
            SELECT t.seq, t.sender_id, t.created_at, substr(t.content, 1, 3000) AS content
            FROM rooms r JOIN core_group_messages t ON t.group_id=r.group_id
            WHERE t.created_at>=r.joined_at AND t.seq<:before
            AND json_extract(t.metadata_json,'$.session_id')=r.session_id
            AND NOT EXISTS (SELECT 1 FROM json_each(t.metadata_json) WHERE key='internal' AND value IS NOT 0)
            AND instr(lower(t.content), lower(:query))>0
            """
            + _visible("t")
            + " ORDER BY t.seq DESC LIMIT 12"
        )
        return {"messages": [dict(row) for row in db.execute(sql, params)]}
