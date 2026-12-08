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
            # Skip legacy transient "Work started on ..." status rows so real replies pair with user prompts.
            if meta.get('status') == 'running' and str(row.get('content') or '').startswith('Work started on '):
                continue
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
    if meta.get('status'):
        compact_meta['status'] = meta['status']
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

    def _read_older(self, path, max_pages=None):
        page = self.gateway.call('GET', path + '?page=latest')
        newest = [_compact_row(row) for row in (page.get('messages') or [])]
        pages = [newest]
        while pages[-1] and page.get('has_older') and (max_pages is None or len(pages) < max_pages):
            before = pages[-1][0]['id']
            page = self.gateway.call('GET', path + '?page=latest&before_id=' + str(before))
            older = [_compact_row(row) for row in (page.get('messages') or []) if row['id'] < before]
            if not older:
                break
            pages.append(older)
        return [row for page_rows in reversed(pages) for row in page_rows]

    def read_all(self, sid):
        path = '/v1/sessions/' + quote(sid, safe='') + '/messages'
        return self._read_older(path)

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
            records = self._read_older(path, self.max_initial_pages)
        if len(records) > self.max_cached_rows:
            records = records[-self.max_cached_rows:]
        with self.lock:
            self.cache[sid] = records
            self.cache.move_to_end(sid)
            while len(self.cache) > 3:
                self.cache.popitem(last=False)
            return list(records)
