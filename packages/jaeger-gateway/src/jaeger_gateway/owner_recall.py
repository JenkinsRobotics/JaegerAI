"""Read-only scope for authenticated Ares searches on the single-owner gateway."""
from contextvars import ContextVar

from .session_visibility import SessionVisibility

# Origin and optional target. Never accept authority from tool arguments.
SEARCH_SCOPE: ContextVar[tuple[str, str] | None] = ContextVar('ares_search', default=None)


def _eligible(alias: str) -> str:
    sid = f'{alias}.session_id'
    meta = f'{alias}.metadata_json'
    # Only Main Chat and normal gateway-generated conversation identifiers.
    return f"""({sid} = 'sess_jaeger_chat' OR {sid} GLOB 'sess_{'[0-9a-f]' * 12}')
        AND {alias}.status NOT IN ('deleted','hidden','private','restricted')
        AND coalesce(json_extract({meta},'$.kind'),'chat') = 'chat'
        AND coalesce(json_extract({meta},'$.character_id'),'default') IN ('','default')
        AND coalesce(json_extract({meta},'$.agent_id'),'default') IN ('','default','jaeger')
        AND NOT EXISTS (SELECT 1 FROM json_each({meta}) WHERE key IN
            ('source','owner_id','user_id','profile_id','bot_id','guest_id','channel_id','tenant_id')
            AND value IS NOT NULL AND value != '')
        AND NOT EXISTS (SELECT 1 FROM json_each({meta}) WHERE key IN
            ('private','hidden','restricted','guest','incognito','deleted','journal_excluded',
             'local_only','temporary','isolated')
            AND value IS NOT 0)
        AND coalesce(json_extract({meta},'$.privacy_scope'),'') NOT IN ('local_only','private','isolated')
        AND NOT EXISTS (SELECT 1 FROM external_channel_threads WHERE session_id={sid})
        AND NOT EXISTS (SELECT 1 FROM external_channel_messages WHERE session_id={sid})"""


OWNER_FILTER = ' AND '.join((
    SessionVisibility().sql('m'), _eligible('s'),
    'EXISTS (SELECT 1 FROM sessions origin WHERE origin.session_id=? AND origin.workspace=s.workspace AND ' + _eligible('origin') + ')',
    "NOT EXISTS (SELECT 1 FROM json_each(m.metadata_json) WHERE key IN "
    "('private','restricted','hidden','journal_excluded','internal') AND value IS NOT 0)",
))
