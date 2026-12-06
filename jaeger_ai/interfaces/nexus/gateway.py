"""The Gateway (127.0.0.1:33418) as the screen's agent.

Bridge has the same shape as Omni's host.Worker (listen / unlisten / send / ready / report / why), so the screen
copied from Omni keeps working. It follows the main chat's SSE stream and turns the Gateway's events into the
screen's chat events: run.started -> user, text.delta -> delta, tool.* -> tool, run.completed -> assistant + done.
"""
from __future__ import annotations

from datetime import datetime
import json
import os
import queue
import re
import threading
import time
import urllib.error
import urllib.request

try:
    from jaeger_cognition.affect import analyze_assistant_affect, analyze_user_affect
except Exception:  # noqa: BLE001
    analyze_user_affect = None
    analyze_assistant_affect = None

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

    def events(self, sid: str, after: int, timeout: float = 90.0):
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


_TIME_QUERY_RE = re.compile(
    r"\b(?:what(?:'s|s|\s+is)?\s+(?:the\s+)?(?:current\s+)?time|check\s+(?:the\s+)?clock|"
    r"tell\s+me\s+(?:the\s+)?time|current\s+time|what\s+time\s+is\s+it|time\s+right\s+now)\b",
    re.IGNORECASE,
)


def _live_clock_hud_event(duration_ms: int = 5500) -> dict:
    now = datetime.now().astimezone()
    tz = now.tzname() or 'local'
    return {
        'event': 'avatar_hud',
        'kind': 'clock',
        'title': 'LOCAL TIME',
        'value': now.strftime('%I:%M').lstrip('0') or '12:00',
        'unit': now.strftime('%p'),
        'detail': f"{now.strftime('%a, %b %d').replace(' 0', ' ')} · {tz}",
        'durationMs': duration_ms,
        'ts': time.time(),
    }


def _normalize_media_item(raw: dict) -> dict:
    sid = str(raw.get('session_id') or '').strip()
    name = str(raw.get('name') or '').strip()
    url = str(raw.get('url') or '').strip()
    if not url and sid and name:
        url = f'/agent/media/{sid}/{name}'
    kind = str(raw.get('kind') or 'image').strip().lower()
    if kind not in ('image', 'video', 'audio'):
        kind = 'image'
    out: dict = {
        'kind': kind,
        'url': url,
        'name': name or str(raw.get('title') or 'media'),
    }
    if raw.get('mime'):
        out['mime'] = str(raw['mime'])
    if raw.get('title'):
        out['title'] = str(raw['title'])
    if raw.get('caption'):
        out['caption'] = str(raw['caption'])
    if isinstance(raw.get('size_bytes'), int):
        out['sizeBytes'] = raw['size_bytes']
    elif isinstance(raw.get('sizeBytes'), int):
        out['sizeBytes'] = raw['sizeBytes']
    return out


def translate(ev: str, p: dict) -> list[dict]:
    """One Gateway SSE event -> the screen's chat events (web/src/chat.ts)."""
    if ev == 'run.started':
        prompt_text = unwrap(p.get('prompt', ''))
        user: dict = {'event': 'user', 'text': prompt_text}
        if isinstance(p.get('message_id'), int):
            user['messageId'] = p['message_id']
        pics = []
        for img in p.get('images') or []:
            if not isinstance(img, dict):
                continue
            img_sid = str(img.get('session_id') or '').strip()
            img_name = str(img.get('name') or '').strip()
            if img_sid and img_name:
                pics.append(f'/agent/upload/{img_sid}/{img_name}')
        if pics:
            user['pics'] = pics
        out = [user]
        if analyze_user_affect is not None and prompt_text:
            try:
                out.append({'event': 'affect', **analyze_user_affect(prompt_text).to_dict()})
            except Exception:  # noqa: BLE001
                pass
        if prompt_text and _TIME_QUERY_RE.search(prompt_text):
            out.append(_live_clock_hud_event())
        out.append({'event': 'state', 'text': 'Thinking'})
        return out
    if ev == 'text.delta':
        return [{'event': 'delta', 'text': p.get('delta', '')}]
    if ev == 'thinking.delta':
        return [{'event': 'thinking', 'text': p.get('delta') or ''}]
    if ev == 'route.selected':
        target = str(p.get('target') or 'local')
        model = str(p.get('model') or '').strip()
        label = f"Using {target} · {model}" if model else f"Using {target} model"
        return [{'event': 'state', 'text': label}]
    if ev == 'step.thinking':
        step = int(p.get('step') or 2)
        return [{'event': 'state', 'text': f"Reviewing results (step {step})…"}]
    if ev == 'avatar.action':
        return [{'event': 'avatar', 'move': p.get('move'), 'gesture': p.get('gesture'),
                 'emotion': p.get('emotion'), 'ts': p.get('ts')}]
    if ev == 'avatar.hud':
        return [{'event': 'avatar_hud', 'kind': p.get('kind') or 'status',
                 'title': p.get('title') or '', 'value': p.get('value') or '',
                 'unit': p.get('unit') or '', 'detail': p.get('detail') or '',
                 'durationMs': int(p.get('duration_ms') or 5200),
                 'accent': p.get('accent'), 'ts': p.get('ts')}]
    if ev == 'camera.state':
        return [{'event': 'camera_state',
                 'action': p.get('action') or '',
                 'awake': bool(p.get('awake')),
                 'sleeping': bool(p.get('sleeping')),
                 'camera': p.get('camera') or 'parked',
                 'estopLatched': bool(p.get('estop_latched')),
                 'tracking': bool(p.get('tracking')),
                 'scanning': bool(p.get('scanning')),
                 'liveVision': bool(p.get('live_vision')),
                 'pose': p.get('pose') if isinstance(p.get('pose'), dict) else {},
                 'ts': p.get('ts')}]
    if ev == 'vision.observation':
        return [{'event': 'vision_obs',
                 'label': str(p.get('label') or ''),
                 'frameId': p.get('frame_id'),
                 'question': str(p.get('question') or ''),
                 'ts': p.get('ts')}]
    if ev in ('vision.started', 'vision.stopped'):
        return [{'event': 'camera_state',
                 'action': ev,
                 'awake': True if ev == 'vision.started' else None,
                 'liveVision': ev == 'vision.started',
                 'ts': p.get('ts')}]
    if ev == 'character.changed':
        return [{'event': 'character', 'characterId': p.get('character_id') or 'jaeger'}]
    if ev == 'browser.open':
        return [{'event': 'browser', 'url': p.get('url') or '', 'title': p.get('title') or '',
                 'autoplay': bool(p.get('autoplay', True)), 'ts': p.get('ts')}]
    if ev == 'approval.requested':
        return [{
            'event': 'approval',
            'action': 'requested',
            'approvalId': p.get('approval_id') or '',
            'toolName': p.get('tool_name') or 'tool',
            'prompt': p.get('prompt') or '',
            'ruleLabel': p.get('rule_label') or '',
            'fromWorker': bool(p.get('from_worker', False)),
        }]
    if ev == 'approval.resolved':
        return [{
            'event': 'approval',
            'action': 'resolved',
            'approvalId': p.get('approval_id') or '',
            'decision': p.get('decision') or '',
            'always': bool(p.get('always', False)),
        }]
    if ev == 'media.attached':
        raw_item = p.get('media')
        if isinstance(raw_item, dict) and raw_item.get('url'):
            return [{'event': 'media', 'media': [_normalize_media_item(raw_item)]}]
        return []
    if ev in ('tool.started', 'tool.completed', 'tool.failed'):
        phase = 'running' if ev == 'tool.started' else ev.split('.')[1]
        change = {'fileChange': p['file_change']} if phase == 'completed' and isinstance(p.get('file_change'), dict) else {}
        return [{'event': 'tool', 'text': p.get('tool') or 'tool', 'callId': p.get('call_id'),
                 'phase': phase, 'durationMs': p.get('duration_ms'),
                 'data': p.get('arguments') if phase == 'running' else p.get('error') or p.get('output'),
                 **change}]
    if ev == 'scheduled.result':
        if isinstance(p.get('message_id'), int) and p.get('content'):
            return [{'event': 'scheduled_result', 'messageId': p['message_id'], 'text': p['content']}]
        return []
    if ev == 'run.completed':
        if p.get('source') in ('autonomous_briefing', 'agent_to_agent'):
            return []
        text = p.get('content') or p.get('final_text') or ''
        media = [_normalize_media_item(m) for m in (p.get('media') or []) if isinstance(m, dict) and m.get('url')]
        visuals = [v for v in (p.get('visuals') or []) if isinstance(v, dict) and v.get('kind')]
        out = []
        if text or media or visuals:
            ev_asst: dict = {'event': 'assistant', 'text': text}
            if media:
                ev_asst['media'] = media
            if visuals:
                ev_asst['visuals'] = visuals
            out.append(ev_asst)
        if analyze_assistant_affect is not None and text:
            try:
                out.append({'event': 'affect', **analyze_assistant_affect(text).to_dict()})
            except Exception:  # noqa: BLE001
                pass
        out.append({'event': 'done'})
        return out
    if ev in ('run.steered', 'steer.applied'):
        prompt = str(p.get('prompt') or '').strip()
        out = []
        if prompt:
            out.append({'event': 'user', 'text': f"↳ [Steer] {prompt}"})
        out.append({'event': 'state', 'text': 'Steering current run…'})
        return out
    if ev == 'queue.updated':
        return [{'event': 'queue', 'active': bool(p.get('active')), 'queue': list(p.get('queue') or [])}]
    if ev == 'run.cancelled':
        return [{'event': 'status', 'text': 'Stopped'}, {'event': 'done'}]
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
                if e['event'] in ('browser', 'avatar', 'affect', 'avatar_hud', 'camera_state', 'vision_obs'):
                    # Live UI commands, HUD pulses, live camera state & affect cues fire in real time and should not replay on page reload.
                    self._broadcast_locked(e)
                    continue
                stored = e
                if e['event'] == 'tool' and isinstance(e.get('data'), str) and len(e['data']) > 1200:
                    stored = {**e, 'data': e['data'][:1200] + '…'}
                last = self.history[-1] if self.history else {}
                if stored['event'] in ('delta', 'thinking') and stored['event'] == last.get('event'):
                    merged = last['text'] + stored['text']
                    if stored['event'] == 'thinking' and len(merged) > 800:
                        merged = merged[:800] + '…'
                    self.history[-1] = {**stored, 'text': merged}
                elif stored != last or stored['event'] != 'state':
                    self.history.append(stored)
                self._broadcast_locked(e)
            self.seq = max(self.seq, seq or 0)
            return True

    @staticmethod
    def _compact_str(value: object, limit: int) -> object:
        if isinstance(value, str) and len(value) > limit:
            return value[:limit] + '…'
        return value

    @classmethod
    def _format_rows(cls, rows: list[dict]) -> list[dict]:
        messages = []
        for row in rows:
            role = row.get('role')
            if role not in ('user', 'assistant'):
                continue
            meta = row.get('metadata') or {}
            text = row.get('content') or row.get('text') or ''
            # Keep Main Chat strictly for owner <-> Chief-of-Staff conversation; work/autonomous logs live in Logs.
            if meta.get('source') in ('autonomous_briefing', 'agent_to_agent'):
                continue
            if role == 'assistant' and text.lstrip().startswith(('**Autonomous progress ·', '**Decision queued ·')):
                continue
            tools = []
            for part in (row.get('metadata') or {}).get('presentation') or []:
                if not isinstance(part, dict):
                    continue
                if part.get('type') == 'thinking' and part.get('text'):
                    tools.append({'name': 'Thinking', 'thinking': True,
                                  'detail': cls._compact_str(part['text'], 800)})
                elif part.get('type') == 'tool':
                    change = {'fileChange': part['fileChange']} if isinstance(part.get('fileChange'), dict) else {}
                    raw_res = part.get('error') or part.get('output')
                    tools.append({'name': part.get('toolName') or 'tool', 'callId': part.get('callId'),
                                  'phase': part.get('status'), 'durationMs': part.get('durationMs'),
                                  'result': cls._compact_str(raw_res, 1200), **change})
            pics = []
            for img in (row.get('metadata') or {}).get('images') or []:
                if not isinstance(img, dict):
                    continue
                img_sid = str(img.get('session_id') or '').strip()
                img_name = str(img.get('name') or '').strip()
                if img_sid and img_name:
                    pics.append(f'/agent/upload/{img_sid}/{img_name}')
            media = [
                _normalize_media_item(m)
                for m in ((row.get('metadata') or {}).get('media') or [])
                if isinstance(m, dict) and (m.get('url') or (m.get('session_id') and m.get('name')))
            ]
            entry: dict = {'id': row['id'], 'role': role, 'open': False, 'tools': tools,
                           'text': unwrap(text) if role == 'user' else text}
            if meta.get('job_id') and meta.get('background_session_id'):
                entry['background'] = True
            if pics:
                entry['pics'] = pics
            if media:
                entry['media'] = media
            visuals = [v for v in (meta.get('visuals') or []) if isinstance(v, dict) and v.get('kind')]
            if visuals:
                entry['visuals'] = visuals
            messages.append(entry)
        return messages

    def history_page(self, before_id: int) -> dict:
        """Fetch the next older page of the active session directly from Gateway SQLite."""
        sid = self.session
        if not sid:
            raise RuntimeError('Chat session not ready yet')
        status, page = self.gw.call('GET', f'/v1/sessions/{sid}/messages?page=latest&before_id={int(before_id)}')
        if status != 200:
            raise OSError(f'Gateway history unavailable ({status})')
        msgs = self._format_rows(page.get('messages') or [])
        return {
            'ok': True,
            'messages': msgs,
            'hasOlder': bool(page.get('has_older')),
            'oldestId': msgs[0]['id'] if msgs else None,
        }

    def _history(self, sid: str, *, max_messages: int = 80) -> tuple[list[dict], int]:
        """Read the newest pages of the WebUI log backwards, retaining the live-stream cursor.

        Caps the initial SSE snapshot to the most recent messages with bounded tool-output previews so
        mobile/Tailscale reconnects stay under ~100 KB instead of shipping multi-megabyte archives.
        Older pages are fetched on demand via /agent/history?before_id=<id>.
        """
        route = f'/v1/sessions/{sid}/messages?page=latest'
        pages = []
        collected = 0
        before = None
        seq = 0
        has_older = False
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
            collected += sum(1 for row in rows if row.get('role') in ('user', 'assistant'))
            has_older = bool(page.get('has_older'))
            if not has_older or collected >= max_messages:
                break
            if not rows:
                raise ValueError('Gateway returned no history cursor')
            before = rows[0]['id']

        messages = []
        for rows in reversed(pages):
            messages.extend(self._format_rows(rows))
        if len(messages) > max_messages:
            messages = messages[-max_messages:]
            has_older = True
        return [{'event': 'history', 'messages': messages, 'hasOlder': has_older}], seq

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
            except TimeoutError:
                # Idle/long-tool SSE read timeout while Gateway is healthy: reconnect seamlessly
                # without flapping self.ready=False or flashing a bogus Gateway error in the app.
                continue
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
            strategy = str(msg.get('multitask_strategy') or 'enqueue').strip().lower() or 'enqueue'
            body: dict = {'prompt': msg['text'], 'multitask_strategy': strategy}
            if msg.get('voice_mode'):
                body['voice_mode'] = True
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
            st, result = self.gw.call('POST', f'/v1/sessions/{self.session}/steer',
                                      {'prompt': msg['text'], 'existing_only': msg.get('existing_only') is True})
            if st not in (200, 202) or not result.get('ok'):
                raise RuntimeError(result.get('error') or 'Could not steer this run')
            return result
        elif op == 'interrupt':
            reason = str(msg.get('reason') or 'Stopped by owner').strip() or 'Stopped by owner'
            st, result = self.gw.call('POST', f'/v1/sessions/{self.session}/cancel',
                                      {'reason': reason})
            if st != 200 or result.get('ok') is not True:
                raise RuntimeError(result.get('error') or f'Gateway refused to stop the run ({st})')
            return result
        elif op == 'new':
            self.new_session()
        else:
            raise ValueError(f'unknown op {op!r}')
