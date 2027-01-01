"""Owner library derived from visible messages. Load diagram source only on explicit preview."""

import json
import logging
import re

from .session_visibility import SessionVisibility
from .visuals import infer_mermaid_title

logger = logging.getLogger(__name__)
_SUFFIX = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
_VISIBLE = SessionVisibility()
_BASE = f"""FROM messages JOIN sessions AS s USING(session_id)
    WHERE {_VISIBLE.sql('s')} AND {_VISIBLE.sql('messages')}
    AND json_extract(s.metadata_json, '$.source') IS NOT 'external_channel'
    AND json_extract(messages.metadata_json, '$.source') IS NOT 'external_channel'"""


def _visuals(visuals):
    if not isinstance(visuals, list):
        return
    for index, item in enumerate(visuals[:64]):
        if isinstance(item, dict) and item.get("kind") == "mermaid":
            source = item.get("source")
            if isinstance(source, str) and source.strip() and len(source) <= 65536:
                yield index, source


def _preview(db, params):
    if set(params) != {"id", "sessionId", "preview"} or params["preview"] != "diagram":
        raise NotImplementedError
    if not all(isinstance(value, str) for value in params.values()):
        raise ValueError
    match = re.fullmatch(r"diagram-([1-9][0-9]{0,17})-([0-9]{1,2})", params["id"])
    if not match:
        raise ValueError
    mid, index = map(int, match.groups())
    row = db.execute(
        f"""SELECT json_extract(messages.metadata_json,'$.visuals') {_BASE}
            AND json_type(messages.metadata_json,'$.visuals')='array'
            AND messages.id=? AND messages.session_id=? AND role='assistant'""",
        (mid, params["sessionId"]),
    ).fetchone()
    if row:
        for position, source in _visuals(json.loads(row[0])):
            if position == index:
                return {"text": source}
    raise KeyError("Diagram unavailable")


def read_library(store, params):
    items = []
    with store._connect() as db:
        if params:
            return _preview(db, params)
        # Keep the existing image window independent of diagram volume.
        rows = db.execute(f"""SELECT messages.id, session_id, messages.metadata_json, messages.created_at
            {_BASE} AND role='user' AND messages.metadata_json LIKE '%"images"%'
            ORDER BY messages.created_at DESC, messages.id DESC LIMIT 500""")
        for mid, sid, raw, created in rows:
            try:
                meta = json.loads(raw)
            except (ValueError, RecursionError, TypeError):
                logger.debug("handled exception in navigation_library", exc_info=True)
                continue
            if not isinstance(meta, dict) or not isinstance(meta.get("images"), list):
                continue
            for idx, image in enumerate(meta["images"][:64]):
                if not isinstance(image, dict) or image.get("session_id") != sid:
                    continue
                ext = _SUFFIX.get(str(image.get("mime")))
                if ext:
                    key = f"image-{mid}-{idx}"
                    items.append(dict(id=key, sessionId=sid, sessionTitle="Chat", kind="image",
                                      label="Uploaded image", value=f"{key}.{ext}", timestamp=int(created * 1000)))
        rows = db.execute(f"""SELECT messages.id, session_id, json_extract(messages.metadata_json,'$.visuals'),
            messages.created_at {_BASE} AND role='assistant' AND messages.metadata_json LIKE '%"mermaid"%'
            AND json_type(messages.metadata_json,'$.visuals')='array'
            ORDER BY messages.created_at DESC, messages.id DESC LIMIT 500""")
        for mid, sid, raw, created in rows:
            for idx, source in _visuals(json.loads(raw)):
                key = f"diagram-{mid}-{idx}"
                items.append(dict(id=key, sessionId=sid, sessionTitle="Chat", kind="diagram",
                                  label=f"{infer_mermaid_title(source)} · {mid}.{idx + 1}",
                                  value=f"{key}.mmd", timestamp=int(created * 1000)))
    return {"items": sorted(items, key=lambda item: item["timestamp"], reverse=True)}
