"""Gateway transcript projection. UI caches never become model history."""
from collections import OrderedDict
import threading
from urllib.parse import quote



def turns(records, session):
    result, pending = [], []
    for row in records:
        if row['role'] == 'user':
            pending.append(row)
        elif row['role'] == 'assistant':
            meta = row.get('metadata') or {}
            result.append({'id': row['id'], 'session': session,
                           'user_message_ids': [item['id'] for item in pending],
                           'request_id': meta.get('request_id', ''),
                           'user': '\n\n'.join(item['content'] for item in pending),
                           'answer': row['content'], 'media': meta.get('media', []), 'created': row.get('created_at', 0),
                           'outcome': {'error': 'failed', 'failed': 'failed', 'budget_exhausted': 'failed',
                                       'loop_halted': 'interrupted'}.get(meta.get('verdict'), 'completed')})
            pending = []
    return result


def _compact_row(row):
    if not isinstance(row, dict):
        return row
    meta = row.get('metadata') if isinstance(row.get('metadata'), dict) else {}
    compact_meta = {}
    if meta.get('request_id'):
        compact_meta['request_id'] = meta['request_id']
    if meta.get('verdict'):
        compact_meta['verdict'] = meta['verdict']
    if meta.get('media'):
        compact_meta['media'] = meta['media']
    return {
        'id': row['id'],
        'role': row.get('role', ''),
        'content': row.get('content', ''),
        'created_at': row.get('created_at', 0),
        'metadata': compact_meta,
    }


class GatewayHistory:
    def __init__(self, gateway, *, max_initial_pages: int = 3, max_cached_rows: int = 240):
        self.gateway, self.cache = gateway, OrderedDict()
        self.max_initial_pages = max(1, int(max_initial_pages))
        self.max_cached_rows = max(60, int(max_cached_rows))
        self.lock = threading.RLock()

    def read(self, sid):
        path = '/v1/sessions/' + quote(sid, safe='') + '/messages'
        with self.lock:
            previous = list(self.cache.get(sid) or [])
        if previous:
            records = previous
            for _ in range(4):
                page = self.gateway.call('GET', path + '?page=latest&after_id=' + str(records[-1]['id']))
                fresh = [_compact_row(r) for r in (page.get('messages') or [])]
                if not fresh:
                    break
                last = records[-1]['id']
                records += [row for row in fresh if row['id'] > last]
                if records[-1]['id'] == last or len(fresh) < 60:
                    break
        else:
            page = self.gateway.call('GET', path + '?page=latest')
            records = [_compact_row(r) for r in (page.get('messages') or [])]
            pages_fetched = 1
            while page.get('has_older') and records and pages_fetched < self.max_initial_pages:
                before = records[0]['id']
                page = self.gateway.call('GET', path + '?page=latest&before_id=' + str(before))
                older = [_compact_row(row) for row in (page.get('messages') or []) if row['id'] < before]
                if not older:
                    break
                records = older + records
                pages_fetched += 1
        if len(records) > self.max_cached_rows:
            records = records[-self.max_cached_rows:]
        with self.lock:
            self.cache[sid] = records
            self.cache.move_to_end(sid)
            while len(self.cache) > 3:
                self.cache.popitem(last=False)
            return list(records)
