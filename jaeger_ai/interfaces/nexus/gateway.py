"""The Gateway (127.0.0.1:33418) as the screen's agent.

Bridge has the same shape as Omni's host.Worker (listen / unlisten / send / ready / report / why), so the screen
copied from Omni keeps working. It follows the main chat's SSE stream and turns the Gateway's events into the
screen's chat events: run.started -> user, text.delta -> delta, tool.* -> tool, run.completed -> assistant + done.
"""
from __future__ import annotations

import json
import os
import queue
import threading
import time
import urllib.error
import urllib.request

DEFAULT = 'http://127.0.0.1:33418'


def gateway_url() -> str:
    """The same lookup order as the Swift app's (JAEGER_SHELL_GATEWAY_URL, then JAEGER_GATEWAY_URL)."""
    return (os.environ.get('JAEGER_SHELL_GATEWAY_URL') or os.environ.get('JAEGER_GATEWAY_URL') or DEFAULT).rstrip('/')


def caller_token() -> str:
    """Use explicit credentials only. The modular Gateway owns its loopback policy."""
    # A token left by the legacy menu-bar client is not a modular Gateway credential.
    # Sending it causes the Gateway to reject an otherwise valid local request.
    return (os.environ.get('JAEGER_CALLER_TOKEN') or '').strip()


class Gateway:
    def __init__(self, url: str | None = None):
        self.url = (url or gateway_url()).rstrip('/')

    def _req(self, method: str, path: str, body: object = None) -> urllib.request.Request:
        r = urllib.request.Request(self.url + path, method=method,
                                   data=None if body is None else json.dumps(body).encode())
        r.add_header('Content-Type', 'application/json')
        tok = caller_token()
        if tok:
            r.add_header('Authorization', f'Bearer {tok}')
        return r

    def call(self, method: str, path: str, body: object = None, timeout: float = 5.0):
        """(status, json) — status 0 when the Gateway cannot be reached."""
        try:
            with urllib.request.urlopen(self._req(method, path, body), timeout=timeout) as r:  # noqa: S310 (loopback)
                return r.status, json.loads(r.read() or b'{}')
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read() or b'{}')
            except ValueError:
                return e.code, {}
        except (OSError, ValueError):
            return 0, {}

    def events(self, sid: str, after: int, timeout: float = 30.0):
        """Yield (seq, event, payload) from the session's SSE stream; returns when the stream ends."""
        with urllib.request.urlopen(self._req('GET', f'/v1/sessions/{sid}/events?after_seq={after}'), timeout=timeout) as r:  # noqa: S310
            seq, ev, data = None, 'message', []
            for raw in r:
                line = raw.decode('utf-8', 'replace').rstrip('\r\n')
                if not line:
                    if data:
                        try:
                            yield seq, ev, json.loads('\n'.join(data))
                        except ValueError:
                            pass
                    seq, ev, data = None, 'message', []
                elif line.startswith(':'):
                    continue
                elif line.startswith('id:'):
                    seq = int(line[3:].strip() or 0)
                elif line.startswith('event:'):
                    ev = line[6:].strip()
                elif line.startswith('data:'):
                    data.append(line[5:].lstrip())


IN_CHARACTER = '[In character: '   # a face's persona rides on each message (faces.py); the screen never shows it


def wrap(text: str, persona: str | None) -> str:
    return f"{IN_CHARACTER}{persona}]\n\n{text}" if persona else text


def unwrap(text: str) -> str:
    """The person's own words: a worn face's persona line taken off the front."""
    if text.startswith(IN_CHARACTER) and ']\n\n' in text:
        return text.split(']\n\n', 1)[1]
    return text


def translate(ev: str, p: dict) -> list[dict]:
    """One Gateway SSE event -> the screen's chat events (web/src/chat.ts)."""
    if ev == 'run.started':
        user = {'event': 'user', 'text': unwrap(p.get('prompt', ''))}
        if isinstance(p.get('message_id'), int):
            user['messageId'] = p['message_id']
        return [user, {'event': 'state', 'text': 'Thinking'}]
    if ev == 'text.delta':
        return [{'event': 'delta', 'text': p.get('delta', '')}]
    if ev == 'thinking.delta':
        return [{'event': 'thinking', 'text': p.get('delta') or ''}]
    if ev == 'avatar.action':
        return [{'event': 'avatar', 'move': p.get('move'), 'gesture': p.get('gesture'),
                 'emotion': p.get('emotion'), 'ts': p.get('ts')}]
    if ev == 'character.changed':
        return [{'event': 'character', 'characterId': p.get('character_id') or 'jaeger'}]
    if ev == 'browser.open':
        return [{'event': 'browser', 'url': p.get('url') or '', 'title': p.get('title') or '',
                 'autoplay': bool(p.get('autoplay', True)), 'ts': p.get('ts')}]
    if ev in ('tool.started', 'tool.completed', 'tool.failed'):
        phase = 'running' if ev == 'tool.started' else ev.split('.')[1]
        change = {'fileChange': p['file_change']} if phase == 'completed' and isinstance(p.get('file_change'), dict) else {}
        return [{'event': 'tool', 'text': p.get('tool') or 'tool', 'callId': p.get('call_id'),
                 'phase': phase, 'durationMs': p.get('duration_ms'),
                 'data': p.get('arguments') if phase == 'running' else p.get('error') or p.get('output'),
                 **change}]
    if ev == 'run.completed':
        text = p.get('content') or p.get('final_text') or ''
        return ([{'event': 'assistant', 'text': text}] if text else []) + [{'event': 'done'}]
    if ev == 'run.cancelled':
        return [{'event': 'done'}]
    if ev == 'run.failed':
        return [{'event': 'status', 'text': f"error: {p.get('error') or 'the run failed'}"}, {'event': 'done'}]
    return []


class Bridge:
    """Follows one Gateway session; the screen's POSTs become runs on it."""

    def __init__(self, gw: Gateway):
        self.gw, self.subs, self.lock = gw, set(), threading.Lock()
        self.session, self.seq, self.ready, self.why = None, 0, False, ''
        self.history: list[dict] = []
        self.report = {'agent': {'model': None}}
        self.voice = None   # voice.Voice: each finished reply is spoken (the avatar's mouth follows the sound)
        self.persona = None   # legacy fallback only; active character now rides cleanly in system prompt via character_id
        self.character_id: str | None = None
        self.embodiment: str | None = None
        self._stop = threading.Event()

    def start(self):
        threading.Thread(target=self._follow, daemon=True).start()
        return self

    def close(self):
        self._stop.set()
        self._emit(None)

    def listen(self):
        q = queue.Queue()
        with self.lock:
            # Snapshot and subscribe under the same lock. A browser reconnect is
            # not a new conversation: replay must begin with one authoritative
            # history replacement, never a transient reset that mobile Safari
            # can display before it suspends the stream again.
            replay = self.history if self.history[:1] and self.history[0].get('event') == 'history' \
                else [{'event': 'history', 'messages': []}, *self.history]
            for e in replay:
                q.put(e)
            self.subs.add(q)
        return q

    def unlisten(self, q):
        with self.lock:
            self.subs.discard(q)

    def _broadcast_locked(self, e):
        for q in self.subs:
            q.put(e)

    def _emit(self, e):
        with self.lock:
            self._broadcast_locked(e)

    def _record(self, sid, seq, events):
        with self.lock:
            if sid != self.session or (seq and seq <= self.seq):
                return False
            for e in events:
                if e['event'] in ('browser', 'avatar'):
                    # Live UI commands fire in real time and should not replay on page reload.
                    self._broadcast_locked(e)
                    continue
                last = self.history[-1] if self.history else {}
                if e['event'] in ('delta', 'thinking') and e['event'] == last.get('event'):
                    self.history[-1] = {**e, 'text': last['text'] + e['text']}
                elif e != last or e['event'] != 'state':
                    self.history.append(e)
                self._broadcast_locked(e)
            self.seq = max(self.seq, seq or 0)
            return True

    def _history(self, sid: str) -> tuple[list[dict], int]:
        """Read the WebUI log backwards, retaining the newest page's live-stream cursor."""
        route = f'/v1/sessions/{sid}/messages?page=latest'
        pages = []
        before = None
        while True:
            path = route if before is None else f'{route}&before_id={before}'
            status, page = self.gw.call('GET', path)
            if status != 200:
                raise OSError(f'Gateway history unavailable ({status})')
            if before is None:
                seq = int(page.get('after_seq') or 0)
            rows = page['messages']
            if before is not None and any(row['id'] >= before for row in rows):
                raise ValueError('Gateway returned overlapping history pages')
            pages.append(rows)
            if not page.get('has_older'):
                break
            if not rows:
                raise ValueError('Gateway returned no history cursor')
            before = rows[0]['id']

        messages = []
        for rows in reversed(pages):
            for row in rows:
                role = row.get('role')
                if role not in ('user', 'assistant'):
                    continue
                text = row.get('content') or row.get('text') or ''
                tools = []
                for part in (row.get('metadata') or {}).get('presentation') or []:
                    if not isinstance(part, dict):
                        continue
                    if part.get('type') == 'thinking' and part.get('text'):
                        tools.append({'name': 'Thinking', 'thinking': True, 'detail': part['text']})
                    elif part.get('type') == 'tool':
                        change = {'fileChange': part['fileChange']} if isinstance(part.get('fileChange'), dict) else {}
                        tools.append({'name': part.get('toolName') or 'tool', 'callId': part.get('callId'),
                                      'phase': part.get('status'), 'durationMs': part.get('durationMs'),
                                      'result': part.get('error') or part.get('output'), **change})
                messages.append({'id': row['id'], 'role': role, 'open': False, 'tools': tools,
                                 'text': unwrap(text) if role == 'user' else text})
        return [{'event': 'history', 'messages': messages}], seq

    def _open(self, sid: str | None):
        """Point at a session (None: the main chat)."""
        if sid is None:
            st, j = self.gw.call('GET', '/v1/chat/session')
            if st in (401, 403):
                raise PermissionError('Gateway rejected Nexus credentials')
            sid = (j.get('session') or {}).get('session_id') if st == 200 else None
        if not sid:
            raise OSError('no chat session')
        history, seq = self._history(sid)
        with self.lock:
            self.session, self.history, self.seq = sid, history, seq
            for e in history:
                self._broadcast_locked(e)

    def new_session(self):
        """Start a topic boundary without orphaning the owner's conversation log."""
        st, j = self.gw.call('GET', '/v1/chat/session')
        if st in (401, 403):
            raise PermissionError('Gateway rejected Nexus credentials')
        sid = (j.get('session') or {}).get('session_id') if st == 200 else None
        if not sid:
            raise RuntimeError('the Gateway did not return the master chat')
        st, result = self.gw.call(
            'POST', f'/v1/sessions/{sid}/reset', {'reason': 'user_new_topic'}
        )
        if st != 200 or result.get('ok') is not True:
            raise RuntimeError(result.get('error') or 'the Gateway did not start a new topic')
        self._open(sid)

    def _follow(self):
        while not self._stop.is_set():
            try:
                if self.session is None:
                    self._open(None)
                st, h = self.gw.call('GET', '/health')
                self.report = {'agent': {'model': h.get('model') or h.get('active_model')}}
                self.ready, self.why = True, ''
                sid = self.session
                for seq, ev, p in self.gw.events(sid, self.seq):
                    if self._stop.is_set() or sid != self.session:
                        break
                    events = translate(ev, p if isinstance(p, dict) else {})
                    if not self._record(sid, seq, events):
                        continue
                    for e in events:
                        if e['event'] == 'assistant' and self.voice is not None and os.environ.get('JAEGER_AUTO_SPEAK') == '1':
                            threading.Thread(target=self._speak, args=(e['text'],), daemon=True).start()
            except (OSError, ValueError) as exc:
                denied = isinstance(exc, PermissionError) or (
                    isinstance(exc, urllib.error.HTTPError) and exc.code in (401, 403)
                )
                self.ready = False
                self.why = ('Gateway rejected Nexus credentials' if denied
                            else f'Gateway session unavailable at {self.gw.url} ({type(exc).__name__})')
                self.session = None   # reopen (and reload history) once it is back
                self._stop.wait(2.0)

    def _speak(self, text: str):
        """The whole reply in her voice, once the Gateway's model is done (one GPU job at a time on this Mac).
        ponytail: the whole reply, not sentence by sentence; stream sentences when first-sound time matters."""
        try:
            self._emit({'event': 'state', 'text': 'speaking'})
            v = self.voice.say(text)
            self._emit({'event': 'voice', 'text': text, 'pcm': v['pcm'], 'rate': v['rate'], 'marks': v.get('marks', []), 'ms': v.get('ms')})
        except RuntimeError as exc:
            self._emit({'event': 'status', 'text': f'voice: {exc}'})

    def send(self, msg: dict):
        if not self.ready or not self.session:
            raise RuntimeError(self.why or 'the Gateway is not ready yet')
        op = msg.get('op')
        if op == 'text':
            body: dict = {'prompt': msg['text'], 'multitask_strategy': 'enqueue'}
            if self.character_id is not None:
                body['character_id'] = self.character_id
            if self.embodiment:
                body['embodiment'] = self.embodiment
            images = [str(i) for i in (msg.get('images') or []) if isinstance(i, str)][:6]
            if images:
                # data URLs -> bare base64 for the Gateway's vision step
                body['images'] = [i.split(',', 1)[1] if i.startswith('data:') and ',' in i else i for i in images]
            st, j = self.gw.call('POST', f'/v1/sessions/{self.session}/runs', body)
            if st not in (200, 202):
                raise RuntimeError(j.get('error') or f'Gateway refused the message ({st})')
            return j
        elif op == 'steer':
            st, result = self.gw.call('POST', f'/v1/sessions/{self.session}/steer', {'prompt': msg['text']})
            if st not in (200, 202) or not result.get('ok'):
                raise RuntimeError(result.get('error') or 'Could not steer this run')
            return result
        elif op == 'interrupt':
            st, result = self.gw.call('POST', f'/v1/sessions/{self.session}/cancel',
                                      {'reason': 'Stopped by owner'})
            if st != 200 or result.get('ok') is not True:
                raise RuntimeError(result.get('error') or f'Gateway refused to stop the run ({st})')
            return result
        elif op == 'new':
            self.new_session()
        else:
            raise ValueError(f'unknown op {op!r}')
