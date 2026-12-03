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


class GatewayHistory:
    def __init__(self, gateway):
        self.gateway, self.cache = gateway, OrderedDict()
        self.lock = threading.RLock()

    def read(self, sid):
        path = '/v1/sessions/' + quote(sid, safe='') + '/messages'
        with self.lock:
            previous = self.cache.get(sid)
            if previous:
                records = list(previous)
                while True:
                    page = self.gateway.call('GET', path + '?page=latest&after_id=' + str(records[-1]['id']))
                    fresh = page.get('messages', [])
                    if not fresh:
                        break
                    last = records[-1]['id']
                    records += [row for row in fresh if row['id'] > last]
                    if records[-1]['id'] == last or len(fresh) < 60:
                        break
            else:
                page = self.gateway.call('GET', path + '?page=latest')
                records = page.get('messages', [])
                while page.get('has_older') and records:
                    before = records[0]['id']
                    page = self.gateway.call('GET', path + '?page=latest&before_id=' + str(before))
                    older = [row for row in page.get('messages', []) if row['id'] < before]
                    if not older:
                        break
                    records = older + records
            self.cache[sid] = records
            self.cache.move_to_end(sid)
            while len(self.cache) > 3:
                self.cache.popitem(last=False)
            return records
