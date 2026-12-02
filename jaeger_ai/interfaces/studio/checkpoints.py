"""Persist Gateway evidence through Agent's public checkpoint store."""
import json
from urllib.parse import quote


class GatewayCheckpoint:
    def __init__(self, store, request, text):
        self.store, self.request = store, request
        self.messages = [{'role': 'user', 'content': text}]
        self.save()

    def save(self):
        if self.request and hasattr(self.store, 'checkpoints'):
            self.store.checkpoints.save(self.request, self.messages)

    def event(self, event, data):
        if event == 'tool.started':
            self.messages.append({'role': 'assistant', 'content': '', 'tool_calls': [{
                'id': data.get('call_id'), 'name': data.get('tool'),
                'arguments': data.get('arguments') or {},
            }]})
        elif event in {'tool.completed', 'tool.failed'}:
            self.messages.append({'role': 'tool', 'tool_call_id': data.get('call_id'),
                                  'name': data.get('tool'),
                                  'content': str(data.get('output') or data.get('error') or '')})
        elif event == 'run.completed':
            self.messages.append({'role': 'assistant', 'content': data.get('content') or data.get('final_text') or ''})
        else:
            return
        self.save()


def continuation_evidence(store, session):
    # Only explicit recovery conversations receive a checkpoint. Ordinary chat
    # never replays a client transcript over the authoritative Gateway history.
    if not session.startswith('recovery-') or not hasattr(store, 'load'):
        return ''
    messages = store.load(session)
    return ('\nSaved recovery evidence (inspect current state before repeating effects):\n'
            + json.dumps(messages, ensure_ascii=False)[:24000]) if messages else ''


def recovery(app, ident, *, resume=False, review=''):
    from jaeger_agent.ui.work_recovery import inspect, resume as continue_task
    detail = inspect(app, ident)
    sid = app.session_map.mapping.get(detail['task']['session'])
    if sid:
        # Losing the UI connection must never start a duplicate while the
        # authoritative Gateway is still working or has already completed.
        run = app.gateway.call('GET', f'/v1/sessions/{quote(sid, safe="")}/runs/{quote(ident, safe="")}')
        status = run.get('status')
        verdict = (run.get('result') or {}).get('verdict')
        if status not in {'failed', 'cancelled', 'completed'} or (status == 'completed' and verdict == 'complete'):
            detail['can_continue'] = False
            detail['reason'] = f'Gateway work is {status or "unknown"}. Inspect the original conversation before starting more work.'
    if resume:
        if not detail['can_continue']:
            raise ValueError(detail.get('reason') or 'This task cannot be continued')
        return continue_task(app, ident, review)
    detail['message_count'] = len(detail.pop('messages'))
    return detail
