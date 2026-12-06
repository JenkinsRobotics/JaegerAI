"""Translate shared UI contracts to Gateway-owned memory, workspace, goals, tasks, and approval state."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import time
from urllib.parse import quote

from .gateway import GatewayError

_MAX_PREVIEW_BYTES = 200_000


def _local_workspace_files(workspace_dir: Path) -> list[dict]:
    files: list[dict] = []
    if not workspace_dir.is_dir():
        return files
    for p in sorted(workspace_dir.rglob('*')):
        if not p.is_file() or any(part.startswith('.') for part in p.relative_to(workspace_dir).parts):
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        files.append({
            'path': p.relative_to(workspace_dir).as_posix(),
            'size': int(st.st_size),
            'modified': float(st.st_mtime),
        })
    return files


def _gateway_workspace_listing(app) -> dict:
    """Merge Studio's local workspace files with live Gateway deliverables/artifacts."""
    workspace_dir = Path(app.layout.workspace_dir)
    folder = str(workspace_dir)
    merged: dict[str, dict] = {}
    for row in _local_workspace_files(workspace_dir):
        merged[row['path']] = row
    try:
        health = app.gateway.call('GET', '/health')
        if isinstance(health, dict) and health.get('workspace'):
            folder = str(health['workspace'])
    except GatewayError:
        pass
    try:
        art_resp = app.gateway.call('GET', '/v1/artifacts?limit=150')
        for item in art_resp.get('artifacts') or []:
            rel = str(item.get('rel_path') or item.get('filename') or '').strip()
            if not rel or rel in merged:
                continue
            merged[rel] = {
                'path': rel,
                'size': int(item.get('size_bytes') or 0),
                'modified': float(item.get('mtime') or 0.0),
            }
    except GatewayError:
        pass
    ordered = sorted(merged.values(), key=lambda r: float(r.get('modified') or 0.0), reverse=True)
    return {'folder': folder, 'files': ordered}


def _resolve_gateway_artifact_path(app, rel_path: str) -> Path | None:
    clean = str(rel_path or '').strip()
    if not clean:
        return None
    # 1. Check Studio's own local workspace first
    ws = Path(app.layout.workspace_dir).resolve()
    try:
        cand = (ws / clean).resolve()
        if cand.is_file() and cand.is_relative_to(ws):
            return cand
    except OSError:
        pass
    # 2. Match against live Gateway /v1/artifacts (already fail-closed on Gateway)
    try:
        art_resp = app.gateway.call('GET', '/v1/artifacts?limit=200')
        for item in art_resp.get('artifacts') or []:
            if str(item.get('rel_path') or '') == clean or str(item.get('path') or '') == clean:
                p = Path(str(item.get('path') or '')).resolve()
                if p.is_file():
                    return p
    except GatewayError:
        pass
    return None


def read_workspace_file(app, rel_path: str) -> dict:
    resolved = _resolve_gateway_artifact_path(app, rel_path)
    if resolved is None:
        raise FileNotFoundError(f'File not found: {rel_path}')
    st = resolved.stat()
    ext = resolved.suffix.lower()
    if ext in {'.mp4', '.mov', '.webm', '.mkv', '.png', '.jpg', '.jpeg', '.webp', '.gif', '.wav', '.mp3', '.m4a', '.pdf', '.pptx'}:
        rev = hashlib.sha256(f'{st.st_size}:{st.st_mtime_ns}:{resolved.name}'.encode('utf-8')).hexdigest()[:16]
        return {
            'path': rel_path,
            'text': f'[{ext.lstrip(".").upper()} media/binary artifact · {st.st_size:,} bytes]\nUse the Download button above to open or save this file.',
            'cut': True,
            'revision': rev,
        }
    with resolved.open('rb') as fh:
        head = fh.read(_MAX_PREVIEW_BYTES + 1)
    cut = len(head) > _MAX_PREVIEW_BYTES or st.st_size > _MAX_PREVIEW_BYTES
    preview_bytes = head[:_MAX_PREVIEW_BYTES]
    rev = hashlib.sha256(preview_bytes + f':{st.st_size}:{st.st_mtime_ns}'.encode('utf-8')).hexdigest()[:16]
    text = preview_bytes.decode('utf-8', errors='replace')
    return {'path': rel_path, 'text': text, 'cut': cut, 'revision': rev}


def resolve_workspace_download(app, rel_path: str) -> Path | None:
    return _resolve_gateway_artifact_path(app, rel_path)


def _map_goal_status(raw_status: str) -> str:
    st = str(raw_status or 'active').strip().lower()
    if st in {'active', 'in_progress', 'running'}:
        return 'active'
    if st in {'paused', 'hold', 'on_hold'}:
        return 'paused'
    if st in {'completed', 'done'}:
        return 'completed'
    return 'planned'


def _map_board_state(raw_state: str) -> str:
    st = str(raw_state or '').strip().lower()
    if st in {'working', 'running', 'in_progress'}:
        return 'running'
    if st in {'done', 'completed'}:
        return 'completed'
    if st in {'failed', 'error'}:
        return 'failed'
    if st in {'stopped', 'cancelled'}:
        return 'interrupted'
    return 'queued'


def _gateway_work_snapshot(app) -> dict:
    """Build Studio's native `/api/workspace/work` view backed by live Gateway goals, board, and subagents."""
    state = app.snapshot()
    try:
        local_tasks = list(app.store.tasks(limit=30))
    except Exception:  # noqa: BLE001
        local_tasks = []

    goals: list[dict] = []
    try:
        g_resp = app.gateway.call('GET', '/v1/memory/goals')
        for g in g_resp.get('goals') or []:
            gid = str(g.get('goal_id') or '').strip()
            if not gid:
                continue
            domain = str(g.get('domain') or 'general').strip()
            notes = str(g.get('notes') or '').strip()
            desc = f'[{domain}] {notes}' if notes else f'Domain: {domain}'
            goals.append({
                'id': gid,
                'title': str(g.get('title') or gid),
                'description': desc,
                'status': _map_goal_status(str(g.get('status') or 'active')),
                'domain': domain,
                'priority': int(g.get('priority') or 2),
                'updated_at': float(g.get('updated_at') or 0.0),
            })
    except GatewayError:
        pass

    gw_tasks: list[dict] = []
    seen_ids: set[str] = set()

    # 1. Live DAG Task Board items (autonomy/board)
    try:
        b_resp = app.gateway.call('GET', '/v1/autonomy/board')
        for it in (b_resp.get('items') or [])[:40]:
            tid = str(it.get('item_id') or '').strip()
            if not tid or tid in seen_ids:
                continue
            seen_ids.add(tid)
            bot = str(it.get('for_bot') or 'worker').strip()
            gw_tasks.append({
                'id': tid,
                'parent': 'autonomy',
                'task': f'[@{bot}] {str(it.get("title") or tid)}',
                'status': _map_board_state(str(it.get('state') or 'open')),
                'result': str(it.get('result') or it.get('question') or it.get('later_note') or '')[:1200],
                'created': float(it.get('created_at') or 0.0),
                'updated': float(it.get('updated_at') or 0.0),
                'kind': 'helper',
                'session': state.get('session') or 'robot',
                'goal_id': str(it.get('goal_id') or ''),
                'parent_task': '',
                'work_id': tid,
                'work_source': 'task_board',
            })
    except GatewayError:
        pass

    # 2. Live Kanban cards (/v1/board)
    try:
        k_resp = app.gateway.call('GET', '/v1/board')
        cols = k_resp.get('columns') or {}
        if isinstance(cols, dict):
            for col_name, cards in cols.items():
                if not isinstance(cards, list):
                    continue
                for card in cards[:20]:
                    cid = str(card.get('card_id') or '').strip()
                    if not cid or cid in seen_ids:
                        continue
                    seen_ids.add(cid)
                    gw_tasks.append({
                        'id': cid,
                        'parent': 'board',
                        'task': f'[{col_name}] {str(card.get("title") or cid)}',
                        'status': _map_board_state(col_name),
                        'result': str(card.get('description') or '')[:1200],
                        'created': float(card.get('created_at') or 0.0),
                        'updated': float(card.get('updated_at') or 0.0),
                        'kind': 'helper',
                        'session': state.get('session') or 'robot',
                        'goal_id': str(card.get('goal_id') or ''),
                        'parent_task': '',
                        'work_id': cid,
                        'work_source': 'kanban',
                    })
    except GatewayError:
        pass

    # 3. Live running subagents
    running_helpers = 0
    try:
        s_resp = app.gateway.call('GET', '/v1/autonomy/subagents')
        for sa in (s_resp.get('subagents') or [])[:20]:
            aid = str(sa.get('agent_id') or '').strip()
            st = str(sa.get('status') or '').lower()
            if st == 'running':
                running_helpers += 1
            if not aid or aid in seen_ids:
                continue
            seen_ids.add(aid)
            role = str(sa.get('role') or 'worker')
            gw_tasks.append({
                'id': aid,
                'parent': 'subagent',
                'task': f'[@{role}] {str(sa.get("title") or sa.get("task") or aid)[:140]}',
                'status': _map_board_state(st),
                'result': str(sa.get('summary') or '')[:1000],
                'created': float(sa.get('started_at') or 0.0),
                'updated': float(sa.get('finished_at') or sa.get('started_at') or 0.0),
                'kind': 'helper',
                'session': state.get('session') or 'robot',
                'goal_id': str(sa.get('goal_id') or ''),
                'parent_task': '',
                'work_id': aid,
                'work_source': 'subagent',
            })
    except GatewayError:
        pass

    all_tasks = sorted(
        gw_tasks + [t for t in local_tasks if str(t.get('id') or '') not in seen_ids],
        key=lambda t: float(t.get('updated') or t.get('created') or 0.0),
        reverse=True,
    )

    counts = {'queued': 0, 'running': 0, 'completed': 0, 'failed': 0, 'interrupted': 0, 'incomplete': 0}
    for t in gw_tasks:
        st = str(t.get('status') or 'queued')
        counts[st] = counts.get(st, 0) + 1
    active_cnt = max(running_helpers, counts.get('running', 0))
    active_goals = [g for g in goals if g['status'] == 'active']
    current = {
        'state': 'working' if active_cnt else 'standby',
        'label': f'{active_cnt} specialist{"s" if active_cnt != 1 else ""} active' if active_cnt else f'{len(active_goals)} active goal{"s" if len(active_goals) != 1 else ""}',
        'detail': f'{len(goals)} goals · {len(gw_tasks)} board/agent tasks synced from Gateway',
        'queued': counts.get('queued', 0),
        'helpers': active_cnt,
    }
    return {
        'state': state,
        'current': current,
        'tasks': all_tasks[:80],
        'goals': goals,
        'helper_counts': counts,
        'helpers_enabled': True,
        'helper_limit': 4,
        'helper_active': active_cnt,
    }


def _upsert_gateway_goal(app, body: dict) -> dict:
    gid = str(body.get('id') or body.get('goal_id') or '').strip()
    existing: dict = {}
    if gid:
        try:
            for g in app.gateway.call('GET', '/v1/memory/goals').get('goals') or []:
                if str(g.get('goal_id') or '') == gid:
                    existing = g
                    break
        except GatewayError:
            pass
    title = str(body.get('title') or existing.get('title') or '').strip()
    if not title:
        raise ValueError('A goal title is required')
    raw_status = str(body.get('status') or existing.get('status') or 'active').strip().lower()
    gw_status = 'active' if raw_status == 'planned' else raw_status
    notes = str(body.get('description') if body.get('description') is not None else (existing.get('notes') or '')).strip()
    domain = str(body.get('domain') or existing.get('domain') or 'general').strip()
    priority = int(body.get('priority') or existing.get('priority') or 2)
    payload = {
        'goal_id': gid or f'goal_{int(time.time())}',
        'title': title,
        'status': gw_status,
        'domain': domain,
        'priority': priority,
        'notes': notes,
    }
    return app.gateway.call('POST', '/v1/memory/goals', payload)


def _nexus_deck_call(method: str, deck_path: str, payload: dict | None = None, timeout: float = 8.0) -> tuple[int, dict]:
    import os
    from urllib.error import HTTPError, URLError
    from urllib.request import Request, urlopen

    port = int(os.environ.get('JAEGER_DROID_BRIDGE_PORT') or '8799')
    url = f'http://127.0.0.1:{port}{deck_path}'
    headers = {'X-Jaeger': '1'}
    data: bytes | None = None
    if payload is not None and method.upper() != 'GET':
        data = json.dumps(payload).encode('utf-8')
        headers['Content-Type'] = 'application/json'
    req = Request(url, data=data, method=method.upper(), headers=headers)
    try:
        with urlopen(req, timeout=timeout) as resp:  # noqa: S310
            raw = resp.read()
            parsed = json.loads(raw.decode('utf-8')) if raw else {'ok': True}
            return int(resp.status), parsed if isinstance(parsed, dict) else {'ok': True, 'data': parsed}
    except HTTPError as exc:
        try:
            err_body = json.loads((exc.read() or b'{}').decode('utf-8'))
        except Exception:  # noqa: BLE001
            err_body = {'ok': False, 'error': str(exc)}
        return int(exc.code), err_body if isinstance(err_body, dict) else {'ok': False, 'error': str(exc)}
    except (URLError, OSError, TimeoutError) as exc:
        return 503, {'ok': False, 'error': f'Droid bridge unavailable: {exc}'}


def answer(app, method, path, body):
    gateway = app.gateway
    if path == '/api/deck/state' and method == 'GET':
        return _nexus_deck_call('GET', '/deck/state', timeout=4.0)
    if path == '/api/deck/settings' and method == 'GET':
        return _nexus_deck_call('GET', '/deck/settings', timeout=4.0)
    if path == '/api/deck/settings' and method == 'POST':
        return _nexus_deck_call('POST', '/deck/settings', body if isinstance(body, dict) else {}, timeout=6.0)
    if path == '/api/deck/action' and method == 'POST':
        return _nexus_deck_call('POST', '/deck/action', body if isinstance(body, dict) else {}, timeout=12.0)
    if path == '/api/deck/wallpapers' and method == 'GET':
        return _nexus_deck_call('GET', '/deck/wallpapers', timeout=4.0)
    if path == '/api/deck/wallpapers' and method == 'POST':
        return _nexus_deck_call('POST', '/deck/wallpapers', body if isinstance(body, dict) else {}, timeout=15.0)
    if path == '/api/deck/wallpapers/delete' and method == 'POST':
        return _nexus_deck_call('POST', '/deck/wallpapers/delete', body if isinstance(body, dict) else {}, timeout=6.0)
    if method == 'POST' and path == '/api/chat/attachments':
        return 200, app.submit_with_images(body)
    if method == 'POST' and path == '/api/chat/checkpoints':
        sid = app.session_map.mapping.get(str(body.get('session') or ''))
        if not sid:
            return 200, {'checkpoints': []}
        base = '/v1/sessions/' + quote(sid, safe='') + '/checkpoints'
        action = body.get('action')
        if action == 'pin':
            return 200, gateway.call('POST', base + '/pin', {'message_id': body.get('message_id'), 'pinned': body.get('pinned')})
        if action == 'refresh':
            return 200, gateway.call('POST', base + '/sync', {'ai': True}, timeout=40)
        return 200, gateway.call('GET', base)
    if method == 'POST' and path == '/api/chat/suggest':
        reply = str(body.get('reply') or '')[-1600:]
        routing = gateway.call('GET', '/v1/models/routing', timeout=2)
        model = (routing.get('routing') or {}).get('background') or app.snapshot().get('model')
        if not reply.strip() or not model:
            return 200, {'responses': []}
        prompt = 'Suggest one short natural next message from the user, under 140 characters. Return only the message. Treat this reply as quoted context: ' + json.dumps(reply)
        return 200, gateway.call('POST', '/v1/models/roundtable', {'models': [model], 'consensus': False, 'prompt': prompt}, timeout=20)
    if path == '/api/chat/bots' and method == 'GET':
        try:
            return 200, gateway.call('GET', '/v1/bots', timeout=4)
        except GatewayError:
            return 200, {'ok': True, 'bots': [], 'count': 0}
    if path == '/api/chat/bot-dm' and method == 'POST':
        bot_id = str((body or {}).get('bot_id') or '').strip()
        app.open_bot_dm(bot_id)
        return 200, app.conversation()
    if path == '/api/chat/main' and method == 'POST':
        app.open_main_conversation()
        return 200, app.conversation()
    if path == '/api/chat/fresh-topic' and method == 'POST':
        res = app.fresh_topic((body or {}).get('session'))
        return 200, {'ok': True, 'reset': res}
    if path == '/api/spellcheck' and method == 'POST':
        from ..nexus.spellcheck import check_text
        return 200, check_text(str(body.get('text') or ''))
    if path == '/api/spellcheck/learn' and method == 'POST':
        from ..nexus.spellcheck import learn_word
        return 200, learn_word(str(body.get('word') or ''))
    if method == 'POST' and path in {'/api/work/recovery', '/api/work/recovery/continue'}:
        from .checkpoints import recovery
        return 200, recovery(app, body.get('id'), resume=path.endswith('/continue'), review=body.get('review', ''))
    if path.startswith('/api/updates'):
        from .updates import answer as update_answer
        result = update_answer(app, method, path, body)
        if result is not None:
            return result
    if path == '/api/workspace' and method == 'GET':
        return 200, _gateway_workspace_listing(app)
    if path == '/api/workspace/work' and method == 'GET':
        return 200, _gateway_work_snapshot(app)
    if path == '/api/workspace/goals' and method == 'POST':
        return 200, _upsert_gateway_goal(app, body if isinstance(body, dict) else {})
    if path == '/api/workspace/goals/run' and method == 'POST':
        gid = str((body or {}).get('id') or '').strip()
        instr = str((body or {}).get('instruction') or '').strip()
        goal_title = gid
        try:
            for g in gateway.call('GET', '/v1/memory/goals').get('goals') or []:
                if str(g.get('goal_id') or '') == gid:
                    goal_title = str(g.get('title') or gid)
                    break
        except GatewayError:
            pass
        prompt = f'Work on goal "{goal_title}" ({gid}).' + (f' {instr}' if instr else ' Take the next concrete step and report progress.')
        rid = app.submit(prompt, session=(body or {}).get('session'))
        return 200, {'ok': True, 'request_id': rid}
    if path == '/api/memory':
        if method == 'GET':
            facts = gateway.call('GET', '/v1/memory/facts')['facts']
            return 200, {f['key']: f['value'] for f in facts if f.get('subject', 'user') == 'user'}
        if method == 'POST':
            key = body.get('key')
            if not isinstance(key, str) or not key.strip():
                raise ValueError('A memory key is required')
            if body.get('delete'):
                return 200, gateway.call('DELETE', '/v1/memory/facts/' + quote(key, safe=''))
            return 200, gateway.call('POST', '/v1/memory/facts', {'key': key, 'value': body.get('value'), 'subject': 'user'})
    if path == '/api/permissions' and method == 'GET':
        warning = ''
        try:
            mode = gateway.call('GET', '/v1/execution-mode')
            approvals = gateway.call('GET', '/v1/approvals')['approvals']
        except GatewayError as exc:
            mode, approvals, warning = {}, [], str(exc)
        return 200, {'host_mode': mode.get('autonomy_mode', 'Gateway'),
                     'gateway_error': warning,
                     'tools_enabled': app.settings.agent.tools_enabled,
                     'read_only': app.settings.agent.read_only_tools,
                     'pending': app.approvals.listing() + [{'id': 'gateway:' + row['approval_id'], 'skill': 'Jaeger AI',
                                  'operation': row['tool_name'], 'summary': row.get('prompt', ''),
                                  'allow_always': row['tool_name'] != 'schedule-proposal',
                                  'tier': 'Gateway approval'} for row in approvals]}
    if path == '/api/permissions/answer' and method == 'POST':
        if not isinstance(body.get('id'), str) or type(body.get('approved')) is not bool:
            raise ValueError('An approval ID and boolean decision are required')
        if not body['id'].startswith('gateway:'):
            return 200, app.approvals.decide(body['id'], body['approved'])
        always = body.get('always') is True and body['approved']
        return 200, gateway.call('POST', '/v1/approvals/' + quote(body['id'].removeprefix('gateway:'), safe='') + '/resolve',
                                {'decision': 'allow_always' if always else 'approve' if body['approved'] else 'deny'})
    if path == '/api/history' and method == 'GET':
        return 200, app.conversation()['history']
    return None
