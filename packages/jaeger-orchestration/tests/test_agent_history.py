from jaeger_orchestration.routines import BotExchangeStore


def test_agent_history(tmp_path):
    store = BotExchangeStore(tmp_path)
    first = store.enqueue(source_bot_id='ares', target_bot_id='vale', text='check')
    store.settle(first['exchange_id'], status='completed', reply='checked')
    store.enqueue(source_bot_id='vale', target_bot_id='rivet', text='revise')
    store.enqueue(source_bot_id='ares', target_bot_id='rivet', text='unrelated')
    reopened = BotExchangeStore(tmp_path)
    rows = reopened.agent_history('Vale')
    assert [r['request_text'] for r in rows] == ['check', 'revise']
    assert rows[0]['reply_text'] == 'checked'
    assert reopened.agent_history('vale', limit=1) == rows[-1:]
