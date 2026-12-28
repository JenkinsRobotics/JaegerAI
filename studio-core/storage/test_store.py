import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from storage.store import Conflict, Store, episode


class Database(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/'studio.sqlite'
        self.now = 100
        self.s = self.open()
        self.doc = json.loads(Path(episode.__file__).with_name('fixture.json').read_text())
        self.doc['sources'][0]['status'] = 'verified'
        self.doc['approval']['state'] = 'in_review'
        self.key = self.doc['show_id'], self.doc['episode_id']
        self.d = self.s.save(self.doc)

    def open(self):
        s = Store(self.path, lambda: self.now)
        self.addCleanup(s.close)
        return s

    def test_history(self):
        self.s.approve(self.d, 'test')
        self.doc['revision'] = 2
        new = self.s.save(self.doc, self.d)
        a,b = self.open().history(*self.key)
        self.assertEqual(json.loads(a['body'])['revision'], 1)
        self.assertEqual(a['invalidated'], 100)
        self.assertIsNone(b['reviewer'])
        self.assertEqual(b['digest'], new)
        with self.assertRaises(Conflict): self.s.approve(self.d, 'late')

    def test_conflict(self):
        self.doc['revision'] = 3
        with self.assertRaises(Conflict): self.s.save(self.doc, self.d)
        self.doc['revision'] = 2
        with self.assertRaises(Conflict): self.s.save(self.doc)
        self.s.save(self.doc, self.d)
        with self.assertRaises(Conflict): self.open().save(self.doc, self.d)

    def test_unverified(self):
        self.doc['revision'] = 2
        self.doc['sources'][0]['status'] = 'unchecked'
        new = self.s.save(self.doc, self.d)
        with self.assertRaises(ValueError): self.s.approve(new, 'test')

    def test_embedded(self):
        self.doc['revision'] = 2
        self.doc['approval'] = dict(state='approved', reviewer='test', sha256=episode.digest(self.doc))
        with self.assertRaises(Conflict): self.s.save(self.doc, self.d)

    def test_jobs(self):
        i = self.s.enqueue(self.d,'qc',{'a':1,'b':2})
        other = self.open()
        self.assertEqual(i, other.enqueue(self.d,'qc',{'b':2,'a':1}))
        lease = other.claim('qc')
        self.assertIsNone(self.s.claim('qc'))
        other.finish(i,lease['token'],'done',{'frames':90})
        self.assertEqual(json.loads(self.open().job(i)['result']), {'frames':90})
        with self.assertRaises(Conflict): other.finish(i,lease['token'],'failed',{})

    def test_crash(self):
        i = self.s.enqueue(self.d,'preflight',{})
        code = '''import os,sys
from storage.store import Store
s = Store(sys.argv[1],lambda:100)
print(s.claim('preflight',5)['token'],flush=True)
os._exit(17)'''
        p = subprocess.run([sys.executable,'-c',code,str(self.path)],capture_output=True,text=True)
        self.assertEqual(p.returncode,17,p.stderr)
        old = p.stdout.strip()
        s = self.open()
        self.assertEqual(s.job(i)['token'],old)
        self.assertIsNone(s.claim('preflight'))
        self.now += 5
        with self.assertRaises(Conflict): s.finish(i,old,'done',{})
        lease = s.claim('preflight')
        self.assertEqual(lease['attempt'],2)
        with self.assertRaises(Conflict): s.finish(i,old,'done',{})
        s.finish(i,lease['token'],'failed',{'error':'missing'})
        self.assertEqual(self.open().job(i)['status'],'failed')

    def test_superseded(self):
        i = self.s.enqueue(self.d,'qc',{})
        j = self.s.enqueue(self.d,'preflight',{})
        lease = self.s.claim('qc')
        self.doc['revision'] = 2
        self.s.save(self.doc,self.d)
        for n in (i,j): self.assertEqual(self.s.job(n)['status'],'superseded')
        with self.assertRaises(Conflict): self.s.finish(i,lease['token'],'done',{})
        with self.assertRaises(Conflict): self.s.enqueue(self.d,'qc',{})

    def test_atomic(self):
        self.s.approve(self.d,'test')
        self.s.enqueue(self.d,'qc',{})
        self.s.db.execute("CREATE TRIGGER fail BEFORE UPDATE ON jobs BEGIN SELECT RAISE(ABORT,'test'); END")
        self.doc['revision'] = 2
        with self.assertRaises(sqlite3.IntegrityError): self.s.save(self.doc,self.d)
        a, = self.open().history(*self.key)
        self.assertIsNone(a['invalidated'])
