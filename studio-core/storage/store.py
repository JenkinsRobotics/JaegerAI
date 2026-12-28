"""Local production records. No worker, renderer or publication authority."""
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager

from editorial import episode


class Conflict(ValueError):
    pass


class Store:
    def __init__(self, path, clock=time.time):
        self.clock = clock
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA foreign_keys=ON')
        if self.db.execute('PRAGMA user_version').fetchone()[0] not in (0, 1):
            self.close()
            raise Conflict('unknown database version')
        self.db.executescript('''
        BEGIN IMMEDIATE;
        CREATE TABLE IF NOT EXISTS revisions(
          digest TEXT PRIMARY KEY, show TEXT NOT NULL, episode TEXT NOT NULL,
          rev INTEGER NOT NULL, body TEXT NOT NULL, created REAL NOT NULL,
          UNIQUE(show,episode,rev));
        CREATE TABLE IF NOT EXISTS approvals(
          digest TEXT PRIMARY KEY REFERENCES revisions, reviewer TEXT NOT NULL,
          recorded REAL NOT NULL, invalidated REAL);
        CREATE TABLE IF NOT EXISTS jobs(
          id INTEGER PRIMARY KEY, digest TEXT NOT NULL REFERENCES revisions,
          kind TEXT NOT NULL, payload TEXT NOT NULL, created REAL NOT NULL,
          status TEXT NOT NULL CHECK(status IN ('queued','running','done','failed','superseded')),
          attempt INTEGER NOT NULL DEFAULT 0, token TEXT, expires REAL, result TEXT,
          UNIQUE(digest,kind,payload));
        CREATE INDEX IF NOT EXISTS ready ON jobs(kind,status,id);
        PRAGMA user_version=1;
        COMMIT;''')

    def close(self):
        self.db.close()

    @contextmanager
    def _write(self):
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            yield self.db.execute

    def _head(self, show, key):
        return self.db.execute('''SELECT * FROM revisions WHERE show=? AND episode=?
                                  ORDER BY rev DESC LIMIT 1''', (show, key)).fetchone()

    def _current(self, digest):
        row = self.db.execute('SELECT * FROM revisions WHERE digest=?', (digest,)).fetchone()
        if not row or self._head(row['show'], row['episode'])['digest'] != digest:
            raise Conflict('unknown or superseded revision')
        return json.loads(row['body'])

    def save(self, doc, parent=None):
        body = json.dumps(doc, sort_keys=True, allow_nan=False)
        doc = json.loads(body)
        info = episode.check(doc)
        if info['state'] == 'approved':
            raise Conflict('record review separately')
        key = (doc['show_id'], doc['episode_id'])
        with self._write() as sql:
            head = self._head(*key)
            if parent != (head['digest'] if head else None) or doc['revision'] != (head['rev'] if head else 0) + 1:
                raise Conflict('wrong parent or revision')
            now = self.clock()
            sql('INSERT INTO revisions VALUES(?,?,?,?,?,?)', (info['sha256'], *key, doc['revision'], body, now))
            sql('UPDATE approvals SET invalidated=? WHERE digest=?', (now, parent))
            sql("""UPDATE jobs SET status='superseded',token=NULL,expires=NULL
                   WHERE digest=? AND status IN ('queued','running')""", (parent,))
        return info['sha256']

    def history(self, show, key):
        return [dict(r) for r in self.db.execute('''SELECT r.*,a.reviewer,a.recorded,a.invalidated
            FROM revisions r LEFT JOIN approvals a USING(digest)
            WHERE show=? AND episode=? ORDER BY rev''', (show, key))]

    def approve(self, digest, reviewer):
        with self._write() as sql:
            doc = self._current(digest)
            if doc['approval']['state'] != 'in_review':
                raise Conflict('not submitted for review')
            doc['approval'] = dict(state='approved', reviewer=reviewer, sha256=digest)
            episode.check(doc)
            sql('INSERT INTO approvals VALUES(?,?,?,NULL)', (digest, reviewer, self.clock()))

    def enqueue(self, digest, kind, payload):
        if kind not in ('preflight', 'qc') or not isinstance(payload, dict):
            raise ValueError('expected preflight or qc metadata')
        args = (digest, kind, json.dumps(payload, sort_keys=True, allow_nan=False))
        with self._write() as sql:
            self._current(digest)
            sql('''INSERT INTO jobs(digest,kind,payload,created,status) VALUES(?,?,?,?,'queued')
                ON CONFLICT(digest,kind,payload) DO NOTHING''', (*args, self.clock()))
            return sql('SELECT id FROM jobs WHERE digest=? AND kind=? AND payload=?', args).fetchone()[0]

    def job(self, job_id):
        row = self.db.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
        if not row:
            raise KeyError(job_id)
        return dict(row)

    def claim(self, kind, seconds=300):
        if type(seconds) is not int or not 1 <= seconds <= 86400:
            raise ValueError('invalid lease')
        with self._write() as sql:
            now = self.clock()
            row = sql('''SELECT id FROM jobs WHERE kind=? AND (status='queued' OR
                      (status='running' AND expires<=?)) ORDER BY id LIMIT 1''', (kind, now)).fetchone()
            if row:
                sql('''UPDATE jobs SET status='running',attempt=attempt+1,token=?,expires=?
                       WHERE id=?''', (uuid.uuid4().hex, now + seconds, row[0]))
                return self.job(row[0])

    def finish(self, job_id, token, status, result):
        if status not in ('done', 'failed'):
            raise ValueError('invalid final state')
        data = json.dumps(result, allow_nan=False)
        with self._write() as sql:
            changed = sql('''UPDATE jobs SET status=?,result=?,token=NULL,expires=NULL
                WHERE id=? AND token=? AND status='running' AND expires>?''',
                (status, data, job_id, token, self.clock()))
            if not changed.rowcount:
                raise Conflict('inactive lease')
