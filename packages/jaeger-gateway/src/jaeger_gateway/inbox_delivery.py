"""Local, single-owner gateway only. Never derive inbox scope from a request."""
from collections.abc import Mapping

from .navigation_inbox import InboxStore
from .store_db import MAIN_CHAT_SESSION_ID


def inbox_for(store):
    """The gateway database is the isolation boundary. Initialize once at startup."""
    return InboxStore(store.db_path, owner_id='local_owner', connection_id='local_gateway',
                      profile_id=MAIN_CHAT_SESSION_ID)


def deliver_completed_job(store, delivery: Mapping) -> str | None:
    """Post-commit scheduler callback. Mirror only the persisted owner handoff."""
    sid = getattr(store, 'dispatch_id', MAIN_CHAT_SESSION_ID)
    if delivery.get('session_id') != sid:
        return None
    job_id = delivery.get('job_id')
    message_id = delivery.get('message_id')
    if not isinstance(job_id, str) or not job_id.strip() or type(message_id) is not int:
        return None
    with store._connect() as db:
        row = db.execute('''
            SELECT m.content, m.created_at FROM scheduled_jobs j
            JOIN messages m ON m.session_id=j.session_id AND m.id=?
            JOIN sessions s ON s.session_id=j.session_id
            WHERE j.job_id=? AND j.session_id=? AND j.status='done'
              AND s.status NOT IN ('archived','deleted','hidden')
              AND json_extract(s.metadata_json,'$.source') IS NULL
              AND NOT coalesce(json_extract(s.metadata_json,'$.archived'),0)
              AND NOT coalesce(json_extract(s.metadata_json,'$.hidden'),0)
              AND NOT coalesce(json_extract(s.metadata_json,'$.private'),0)
              AND NOT EXISTS (SELECT 1 FROM external_channel_threads WHERE session_id=s.session_id)
              AND NOT EXISTS (SELECT 1 FROM external_channel_messages WHERE session_id=s.session_id)
              AND result_json_is_complete(j.result_json)
              AND json_type(j.result_json,'$.content')='text'
              AND trim(json_extract(j.result_json,'$.content')) != ''
              AND NOT coalesce(json_extract(j.result_json,'$.silent'),0)
              AND NOT coalesce(json_extract(j.result_json,'$.private'),0)
              AND NOT coalesce(json_extract(j.metadata_json,'$.private'),0)
              AND json_extract(j.result_json,'$.delivery.kind')='owner_chat'
              AND json_extract(j.result_json,'$.delivery.message_id')=m.id
              AND m.role='assistant' AND m.created_at=j.completed_at
              AND json_extract(m.metadata_json,'$.job_id')=j.job_id
              AND json_extract(m.metadata_json,'$.background_session_id')=
                  'sess_job_' || coalesce(j.series_id,j.job_id)
        ''', (message_id, job_id, sid)).fetchone()
    if row is None:
        return None
    return inbox_for(store).deliver(delivery_id=f'scheduled:{job_id}', session_id=sid,
                                    job_name=job_id, delivered_at=row['created_at'], result=row['content'])
