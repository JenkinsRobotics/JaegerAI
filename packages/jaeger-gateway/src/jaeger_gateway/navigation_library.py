"""Metadata only; no filesystem access or untrusted filenames."""

import logging

logger = logging.getLogger(__name__)
import json


def read_library(store, params):
    if params:
        raise NotImplementedError
    items = []
    suffix = {'image/png': 'png', 'image/jpeg': 'jpg', 'image/webp': 'webp'}
    from .session_visibility import SessionVisibility
    # Library only indexes ordinary chats, even for a local owner.
    visible = SessionVisibility()
    with store._connect() as db:
        rows = db.execute(f"""SELECT messages.id,session_id,messages.metadata_json,messages.created_at
            FROM messages JOIN sessions AS s USING(session_id)
            WHERE role='user' AND messages.metadata_json LIKE '%"images"%'
            AND {visible.sql('s')} AND {visible.sql('messages')}
            AND json_extract(s.metadata_json, '$.source') IS NOT 'external_channel'
            ORDER BY messages.created_at DESC,id DESC LIMIT 500""")
        for mid, sid, raw, created in rows:
            try:
                meta = json.loads(raw)
            except (ValueError, RecursionError, TypeError):
                logger.debug("handled exception in navigation_library", exc_info=True)
                continue
            if not isinstance(meta, dict) or not isinstance(meta.get('images'), list):
                continue
            for idx, image in enumerate(meta['images'][:64]):
                if not isinstance(image, dict) or image.get('session_id') != sid:
                    continue
                ext = suffix.get(str(image.get('mime')))
                if ext:
                    key = f'image-{mid}-{idx}'
                    items.append(dict(id=key, sessionId=sid, sessionTitle='Chat', kind='image',
                                      label='Uploaded image', value=f'{key}.{ext}', timestamp=int(created * 1000)))
    return {'items': items}
