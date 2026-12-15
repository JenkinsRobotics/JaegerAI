"""Receipts scoped by trusted producer identity, not request fields."""
import math
import sqlite3
from contextlib import closing
from pathlib import Path

SCOPE = 'owner=? AND connection=? AND profile=?'


class InboxStore:
    def __init__(self, path, *, owner_id, connection_id, profile_id):
        self.path = Path(path)
        self.scope = (owner_id, connection_id, profile_id)
        if not all(isinstance(v, str) and v.strip() for v in self.scope):
            raise ValueError

    def initialize(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('''CREATE TABLE IF NOT EXISTS inbox(
                owner TEXT, connection TEXT, profile TEXT, delivery TEXT, session TEXT,
                job TEXT, delivered REAL, result TEXT, unread INTEGER DEFAULT 1,
                PRIMARY KEY(owner,connection,profile,delivery))''')

    def _db(self, mode='ro'):
        if not self.path.is_file():
            raise NotImplementedError
        return closing(sqlite3.connect(self.path.resolve().as_uri() + '?mode=' + mode, uri=True))

    def deliver(self, *, delivery_id, session_id, job_name, delivered_at, result):
        if not all(isinstance(v, str) and v.strip() for v in (delivery_id, session_id, job_name)):
            raise ValueError
        if not isinstance(result, str) or type(delivered_at) not in (float, int) or not math.isfinite(delivered_at):
            raise ValueError
        key = (*self.scope, delivery_id)
        data = (session_id, job_name, delivered_at, result)
        with self._db('rw') as db, db:
            db.execute('INSERT OR IGNORE INTO inbox VALUES (?,?,?,?,?,?,?,?,1)', key + data)
            if db.execute('SELECT session,job,delivered,result FROM inbox WHERE ' + SCOPE + ' AND delivery=?', key).fetchone() != data:
                raise ValueError('Conflicting delivery')
        return delivery_id

    def unread_count(self):
        with self._db() as db:
            return db.execute('SELECT COUNT(*) FROM inbox WHERE ' + SCOPE + ' AND unread=1', self.scope).fetchone()[0]

    def mark_read(self, *, delivery_id, session_id):
        with self._db('rw') as db, db:
            if not db.execute('UPDATE inbox SET unread=0 WHERE ' + SCOPE + ' AND delivery=? AND session=?',
                              (*self.scope, delivery_id, session_id)).rowcount:
                raise KeyError
        return dict(delivery_id=delivery_id, session_id=session_id, unread=False)


def read_inbox(store, params):
    with store._db() as db:
        if not params:
            rows = db.execute('SELECT delivery,session,job,delivered,substr(result,1,240),unread FROM inbox WHERE '
                              + SCOPE + ' ORDER BY delivered DESC, delivery LIMIT 500', store.scope)
            return {'items': [dict(delivery_id=d, session_id=s, job_name=j, delivered_at=t, preview=p,
                                   unread=bool(u), running=False) for d, s, j, t, p, u in rows]}
        if set(params) != {'delivery_id', 'session_id'} or not all(isinstance(v, str) for v in params.values()):
            raise ValueError
        row = db.execute('SELECT result FROM inbox WHERE ' + SCOPE + ' AND delivery=? AND session=?',
                         (*store.scope, params['delivery_id'], params['session_id'])).fetchone()
        if not row:
            raise KeyError
        return dict(params, result=row[0], running=False)
