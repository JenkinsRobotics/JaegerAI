"""Authenticated Main Chat controls over non-private Ares conversations."""
from __future__ import annotations

import hashlib
import sqlite3

from ..coordinator import ACTIVE_RUN_CONTEXT
from ..owner_recall import SEARCH_SCOPE, _eligible


def _visible(store, origin, target=None):
    sql = f'''SELECT s.session_id, s.title, s.status FROM sessions s
              WHERE {_eligible('s')} AND s.status != 'archived'
              AND EXISTS (SELECT 1 FROM sessions o WHERE o.session_id=?
                AND o.status != 'archived' AND {_eligible('o')})'''
    with store._connect() as conn:
        if target:
            return [dict(r) for r in conn.execute(sql + ' AND s.session_id=?', (origin, target))]
        return [dict(r) for r in conn.execute(sql + ' AND s.session_id != ? ORDER BY s.updated_at DESC LIMIT 100', (origin, origin))]


def _start(rt, origin, ctx, args):
    title = str(args.get('title') or '').strip()[:190]
    prompt = str(args.get('instruction') or '').strip()
    if not title or not prompt or not ctx.get('request_id'):
        return {'ok': False, 'error': 'Need title, instruction and originating request.'}
    key = hashlib.sha256(f"{origin}\0{ctx['request_id']}\0{title}".encode()).hexdigest()
    sid = 'sess_' + key[:12]
    try:
        rt.store.create_session(session_id=sid, title=title, metadata={'kind': 'chat', 'task_parent': origin,
                                'task_key': key})
    except sqlite3.IntegrityError:
        return {'ok': False, 'error': 'Task already exists; inspect chat_tasks before retrying.'}
    # A generated instruction is never an authenticated owner message.
    rid, future = rt.coordinator.submit(sid, prompt, request_id='task_' + key,
        owner_authenticated=False, owner_schedule_proposal_allowed=False)

    def report(done):
        if rt.store.dispatch_id != origin or not _visible(rt.store, origin, sid):
            return
        result = {} if done.cancelled() or done.exception() else done.result()
        state = 'completed' if result.get('ok') and result.get('verdict', 'complete') == 'complete' else 'needs review'
        # Don't copy untrusted output or private data into an automatic wake.
        rt.reactive_wake.on_assignment_wake(session_id=origin, dedup_key=rid,
            summary_lines=[f'Task {sid} {state}. Inspect the task conversation for results.'])

    future.add_done_callback(report)
    return {'ok': True, 'session_id': sid, 'request_id': rid}


def chat_tasks(rt, args, *, write=False):
    ctx = ACTIVE_RUN_CONTEXT.get() or {}
    origin = ctx.get('session_id')
    denied = {'ok': False, 'error': 'Unavailable in this conversation.'}
    if (not origin or ctx.get('owner_authenticated') is not True or ctx.get('owner_local') is not True
            or ctx.get('reactive_wake') or SEARCH_SCOPE.get() != (origin, '')
            or origin != rt.store.dispatch_id or not _visible(rt.store, origin, origin)):
        return denied
    active = {r['session_id']: r['generation'] for r in rt.coordinator.active_runs()}
    if not write:
        rows = _visible(rt.store, origin)
        seen = {r['session_id'] for r in rows}
        for sid in active.keys() - seen - {origin}:
            rows.extend(_visible(rt.store, origin, sid))
        for row in rows:
            row['generation'] = active.get(row['session_id'], 0)
        return {'ok': True, 'sessions': rows}
    action = args.get('action')
    if action == 'start':
        return _start(rt, origin, ctx, args)
    sid, gen = args.get('target'), args.get('generation')
    if (not isinstance(sid, str) or not sid or sid == origin or type(gen) is not int or gen <= 0
            or active.get(sid) != gen or not _visible(rt.store, origin, sid)):
        return denied
    if action == 'cancel':
        return rt.coordinator.cancel_active(sid, expected_generation=gen)
    if action == 'steer' and str(args.get('instruction') or '').strip():
        return rt.coordinator.steer(sid, args['instruction'], existing_only=True, expected_generation=gen)
    return denied


def register_chat_tasks(rt, reg):
    reg('chat_tasks', 'Main Chat: list authorized Ares chats, status and current run generation. Zero means not running.',
        {'type': 'object', 'properties': {}}, lambda args: chat_tasks(rt, args), read_only=True, source='platform')
    reg('chat_task_control', 'Main Chat: start an independent Ares task with title and instruction on owner request. '
        'For steer or cancel, use target session ID and generation from chat_tasks. Never retry a stale cancellation.',
        {'type': 'object', 'properties': {'action': {'type': 'string', 'enum': ['start', 'steer', 'cancel']},
         'title': {'type': 'string'}, 'instruction': {'type': 'string'}, 'target': {'type': 'string'},
         'generation': {'type': 'integer'}}, 'required': ['action']},
        lambda args: chat_tasks(rt, args, write=True), read_only=False, source='platform')
