import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location('gate', Path(__file__).resolve().parents[2]/'scripts/evidence_gate.py')
assert spec is not None and spec.loader is not None
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)


def test_no_partial_or_stale_green():
    assert not g.ready({}, 100)
    rows = {key: {'status':'PASS', 'expires':101} for key in g.REQUIRED}
    assert g.ready(rows, 100)
    assert not g.ready(rows, 101)
    for status in ('FAIL', 'BLOCKED', 'SKIPPED', 'STALE'):
        rows['iphone']['status'] = status
        assert not g.ready(rows, 100)
    del rows['iphone']
    assert not g.ready(rows, 100)


def test_transcript_readback():
    token = 'READY_1234567890'
    user = dict(session_id='s', role='user', content=g.PREFIX+token, metadata={'request_id':'a'})
    bot = dict(session_id='s', role='assistant', content=token, metadata={'request_id':'a','verdict':'complete'})
    assert g.pair([user, bot], 's')
    for bad in [dict(bot, content='I verified it'), dict(bot, session_id='other'), dict(bot, metadata={'request_id':'b','verdict':'complete'}), dict(bot, metadata={'request_id':'a','verdict':'failed'})]:
        assert not g.pair([user, bad], 's')
    assert not g.pair([user, bot, bot], 's')
