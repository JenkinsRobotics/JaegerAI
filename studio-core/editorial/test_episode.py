import json
import unittest
from pathlib import Path
from episode import check, digest, unique, SCHEMA, jsonschema


class Spec(unittest.TestCase):
    def setUp(self):
        self.d = json.loads(Path(__file__).with_name('fixture.json').read_text())
        self.s = self.d['scenes'][0]
        self.c = self.s['cues'][0]

    def invalid(self):
        with self.assertRaises((ValueError, jsonschema.ValidationError)):
            check(self.d)

    def approve(self):
        self.d['approval'] = dict(state='approved', reviewer='test', sha256=digest(self.d))

    def test_schema(self):
        jsonschema.Draft202012Validator.check_schema(SCHEMA)

    def test_shows(self):
        a = check(self.d)
        self.d['show_id'] = 'test_satire'
        self.assertNotEqual(a['sha256'], check(self.d)['sha256'])

    def test_concat(self):
        self.d['scenes'].append(dict(self.s, id='second'))
        self.assertEqual(check(self.d)['frames'], 180)

    def test_unknown_version(self):
        self.d['version'] = '2.0'
        self.invalid()

    def test_no_citation(self):
        self.c['refs'] = []
        self.invalid()

    def test_unknown_ref(self):
        self.c['refs'] = ['missing']
        self.invalid()

    def test_duplicate_source(self):
        self.d['sources'] *= 2
        self.invalid()

    def test_duplicate_scene(self):
        self.d['scenes'] *= 2
        self.invalid()

    def test_frame(self):
        self.c['frame'] = 90
        self.invalid()

    def test_order(self):
        self.s['cues'].insert(0,dict(self.c, frame=4))
        self.invalid()

    def test_unverified(self):
        self.approve()
        self.invalid()

    def test_stale(self):
        self.d['sources'][0]['status'] = 'verified'
        self.approve()
        self.assertEqual(check(self.d)['state'], 'approved')
        self.c['script'] = 'changed'
        self.invalid()

    def test_states(self):
        for state in ('in_review','changes_requested'):
            self.d['approval']['state'] = state
            self.assertEqual(check(self.d)['state'], state)
        self.d['approval']['state'] = 'published'
        self.invalid()

    def test_duplicate_key(self):
        with self.assertRaises(ValueError):
            json.loads('{"id":1,"id":2}', object_pairs_hook=unique)
