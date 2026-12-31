"""Read-only, point-in-time Jaeger chat evidence. Exit 2 = insufficient proof, 1 = failure."""
import argparse
import json
import logging
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

PREFIX = 'Do not use any tools or perform any actions. Reply with exactly: '
REQUIRED = ('gateway', 'build', 'catalog', 'phone_options', 'iphone', 'request_route', 'runtime')


def ready(rows, now):
    return all(k in rows for k in REQUIRED) and all(
        r.get('status') == 'PASS' and r.get('expires', 0) > now for r in rows.values())


def pair(rows, sid):
    if len(rows) != 2:
        return False
    a, b = rows
    request = a.get('metadata', {}).get('request_id')
    meta = b.get('metadata', {})
    token = b.get('content', '')
    return bool(a.get('session_id') == b.get('session_id') == sid
                and a.get('role') == 'user' and b.get('role') == 'assistant'
                and request and request == meta.get('request_id') and meta.get('verdict') == 'complete'
                and re.fullmatch('READY_[0-9a-f]{10}', token) and a.get('content') == PREFIX + token)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--session', action='append', default=[], help='Dedicated synthetic probe session only')
    parser.add_argument('--self-test', action='store_true')
    args = parser.parse_args()
    if args.self_test:
        import pytest
        return pytest.main(['-q', '-p', 'no:cacheprovider', str(Path(__file__).resolve().parents[1]/'dev/tests/test_evidence_gate.py')])
    root = Path.cwd()
    sys.path.insert(0, str(root))
    from jaeger_ai.cli import _api_json, _gateway_url
    url = urlsplit(_gateway_url())
    if url.hostname != '127.0.0.1' or url.port != 33418 or url.scheme != 'http':
        parser.error('Use the local Studio gateway only')
    os.umask(0o077)
    start = time.time()
    rows = {}

    def probe(key, fn):
        try:
            status, detail = fn()
        except HTTPError as ex:
            status, detail = ('BLOCKED' if ex.code in (401, 403) else 'FAIL'), f'HTTP {ex.code}'
        except (OSError, subprocess.SubprocessError, ValueError, LookupError, TypeError, AttributeError) as ex:
            logger.warning('evidence probe %s failed: %s: %s', key, type(ex).__name__, str(ex))
            status, detail = 'FAIL', f'{type(ex).__name__}: {ex}'
        rows[key] = dict(status=status, detail=detail, observed=time.time(), expires=start+300)

    def get(path):
        return _api_json('GET', path, timeout=10)

    runtime = {}

    def health():
        d = get('/health')
        runtime.update(pid=d['pid'], commit=d['git_commit'])
        ok = d.get('ok') is True and d.get('service') == 'jaeger-gateway' and d['pid'] > 0
        return ('PASS' if ok else 'FAIL'), f"Local gateway response, PID {d['pid']}"

    def build():
        head = subprocess.check_output(['git','rev-parse','HEAD'], text=True).strip()
        dirty = bool(subprocess.check_output(['git','status','--porcelain']))
        if head != runtime.get('commit'):
            return 'FAIL', 'Running revision differs from checkout or unavailable'
        return 'BLOCKED', f'HEAD {head[:10]} matches; dirty={dirty}; no loaded artifact fingerprint'

    def catalog():
        ids = {m['id'] for m in get('/v1/models')['models'] if m.get('available') is True}
        missing = {'codex:gpt-6.3-astra', 'grok:grok-4.7'} - ids
        return ('FAIL', 'Missing: '+str(sorted(missing))) if missing else ('PASS', 'Codex Astra and Grok 4.7 listed available; not inference')

    def options():
        d = get('/api/model/options')
        return ('PASS' if d.get('providers') else 'FAIL'), 'Local client provider list only'

    def history(sid):
        messages = get(f'/v1/sessions/{sid}/messages')['messages']
        if not pair(messages, sid):
            return 'FAIL', 'Expected one challenge and one exact matching completed reply'
        return 'PASS', 'Exact persisted reply; request '+messages[0]['metadata']['request_id']+'; not fresh inference'

    def stable():
        end = get('/health')
        ok = end['pid'] == runtime.get('pid') and end['git_commit'] == runtime.get('commit') and end.get('ok') is True
        return ('PASS' if ok else 'FAIL'), 'Same gateway PID and revision at both samples' if ok else 'Gateway changed during run'

    probe('gateway', health)
    probe('build', build)
    probe('catalog', catalog)
    probe('phone_options', options)
    for sid in args.session:
        if not re.fullmatch('sess_[a-zA-Z0-9_]+', sid):
            parser.error('Invalid session ID')
        probe('history:'+sid, lambda sid=sid: history(sid))
    probe('iphone', lambda: ('BLOCKED', 'No native client observation of selection, send and reopen; device probe required'))
    probe('request_route', lambda: ('BLOCKED', 'No per-request served-model receipt collected; aggregate telemetry insufficient'))
    probe('runtime', stable)
    now = time.time()
    status = 'PASS' if ready(rows, now) else ('FAIL' if any(r['status']=='FAIL' for r in rows.values()) else 'BLOCKED')
    out = Path.home()/'.jaeger'/'verification'/'chat'/str(time.time_ns())
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    report = dict(scope='Jaeger chat pilot only', status=status, started=start, finished=now, expires=start+300, runtime=runtime, checks=rows)
    (out/'receipt.json').write_text(json.dumps(report, indent=2)+'\n')
    text = [f'# Chat evidence: {status}', '', time.strftime('%Y-%m-%d %H:%M:%S %Z', time.localtime(start))+' — snapshot valid for five minutes at most; invalidate on restart or deployment.', '']
    for k, row in sorted(rows.items(), key=lambda x:x[1]['status']=='PASS'):
        text.append(f"- **{row['status']}** `{k}` — {row['detail']}")
    (out/'report.md').write_text('\n'.join(text)+'\n')
    print('\n'.join(text),out,sep='\n')
    return {'PASS':0,'FAIL':1,'BLOCKED':2}[status]


if __name__ == '__main__':
    sys.exit(main())
