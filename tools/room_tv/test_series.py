import unittest
from series import SeriesAudit


class SeriesTest(unittest.IsolatedAsyncioTestCase):
    async def test_cross_segment(self):
        sent = []
        async def send(data):
            sent.append(data)
            return 10 + len(sent)
        async def recall(task):
            self.assertEqual(task, 'trial')
            return [{'kind':'observation','id':7,'segment':'ep1','summary':'A passed B a key'},
                    {'kind':'relationship','id':8,'segment':'ep1','summary':'unproven'}]
        async def infer(prompt, image, structured):
            if image:
                self.assertNotIn('passed', prompt)
                return '{"observation":"B returns the key to A"}'
            self.assertIn('passed', prompt)
            self.assertNotIn('unproven', prompt)
            return '{"kind":"plot","summary":"The loan may be over","prior":[7,8,999]}'
        await SeriesAudit('trial','ep2',send,recall).sample(b'crop',infer)
        self.assertEqual(sent[-1]['evidence'], [11,7])

    async def test_unconfirmed_and_unsupported(self):
        records = []
        async def send(data):
            records.append(data)
            return len(records)
        async def infer(prompt, image, structured):
            self.assertNotIn('private room', prompt)
            return '{"observation":"A hands B a map", "claims":[{"kind":"relationship","summary":"Possible allies"},{"kind":"transcript","summary":"private room"}]}'
        audit = SeriesAudit('trial', 'part1', send)
        await audit.sample(None, infer)
        await audit.sample(None, infer)
        await audit.sample(b'test-only', infer)
        self.assertEqual([x['kind'] for x in records], ['gap','observation','relationship'])
        self.assertEqual(records[-1]['evidence'], [2])
        self.assertNotIn('private room', str(records))
        self.assertNotIn('test-only', str(records))
