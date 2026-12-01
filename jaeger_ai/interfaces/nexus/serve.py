"""The NexusUI app's server: the screen (built from web/), its config, the agent routes and the shell routes.

Copied from Omni's UI server (jaeger-module-omni, jaeger_omni_v2/ui/serve.py) and made Jaeger AI's own: the agent is
the Gateway (gateway.Bridge), and /shell/* gives the screen what the Swift app's menus and bridge give the WebUI.

GET  /ui/config, /health, /agent/events (a stream), /shell/status, /shell/pending (a deep link waiting to be opened),
     /avatars/<pack>/... (a face's own files: faces.py)
POST /agent/text, /agent/message ({text, images?}: pictures as data URLs, up to 6),
      /agent/interrupt, /agent/new, /agent/audio ({pcm}: 16 kHz 16-bit mono, base64, one clip),
     /agent/face ({id}: which face to wear; a pack's persona then rides on each message),
     /shell/action ({name, arg}), /shell/open ({link}: a jaeger:// deep link)

Every POST must carry X-Jaeger and come to a loopback Host: no other web page can drive the agent or the Mac.
"""
from __future__ import annotations

import base64
import http.client
import hmac
import io
import json
import os
import queue
import secrets
import shutil
import subprocess
import sys
import threading
import urllib.error
import urllib.request
import wave
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import faces, shell, spellcheck

SCREEN = Path(os.environ.get('JAEGER_NEXUS_SCREEN') or Path.home() / '.cache/jaeger/nexus-ui/dist')   # outside the repo (Golden Rule 1)
KEEP = 10   # seconds between JSON heartbeats on the event stream (keeps mobile/Tailscale SSE watchdog live)


class _NexusHTTPServer(ThreadingHTTPServer):
    """High-backlog threaded HTTP server so parallel Tailscale/HTTP2 asset bursts never TCP-reset."""
    request_queue_size = 128
    allow_reuse_address = True
    daemon_threads = True


def _running_as_native_app() -> bool:
    return '.app/Contents/MacOS/' in str(Path(sys.executable))


def _native_token_path() -> Path:
    state = Path(os.environ.get('JAEGER_STATE_DIR') or Path.home() / '.jaeger').expanduser()
    return state / 'run/nexus-native.token'


def _issue_native_token() -> str | None:
    """Create a per-launch secret only when Nexus is hosted by Jaeger AI.app."""
    if not _running_as_native_app():
        return None
    token = secrets.token_urlsafe(32)
    path = _native_token_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, token.encode('ascii'))
    finally:
        os.close(fd)
    os.chmod(path, 0o600)
    return token


def wav(pcm: bytes, rate: int = 16000) -> bytes:
    out = io.BytesIO()
    with wave.open(out, 'wb') as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate); w.writeframes(pcm)
    return out.getvalue()


class Screen:
    def __init__(self, bridge, actions: shell.Actions, config: dict, port: int = 0):
        self.bridge, self.actions, self.config = bridge, actions, config
        self._identity_name_cache: tuple[float, str] = (0.0, str(config.get('name') or 'Jaeger'))
        self.native_token = _issue_native_token()
        self.pending: dict | None = None   # NotificationDestination's one-slot mailbox
        self.http = _NexusHTTPServer(('127.0.0.1', port), self._handler())

    @property
    def url(self):
        return f'http://127.0.0.1:{self.http.server_port}/'

    def start(self):
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        return self

    def stop(self):
        self.http.shutdown(); self.http.server_close()

    def wear(self, face_id: str) -> dict:
        clean = (face_id or 'jaeger').strip() or 'jaeger'
        f = next((f for f in self.config['faces'] if f['id'] == clean), None)
        self.bridge.persona = None
        self.bridge.character_id = clean
        self.bridge.embodiment = (f.get('kind') if f is not None else 'flat') or 'flat'
        self.config['worn'] = clean
        shell.save(face=clean)
        # Keep Gateway active character in sync when switching from Nexus Chat toolbar
        try:
            self.bridge.gw.call('POST', f'/v1/characters/{clean}/activate', timeout=2.0)
        except Exception:
            pass
        return {'worn': clean}

    def live_config(self) -> dict:
        """Return UI config with the owner's live personalized default assistant name from /v1/identity."""
        import time as _time
        now = _time.monotonic()
        ts, cached = self._identity_name_cache
        name = cached
        if now - ts > 10.0:
            try:
                status, data = self.bridge.gw.call('GET', '/v1/identity', timeout=1.2)
                if status == 200 and isinstance(data, dict):
                    ident = data.get('identity') if isinstance(data.get('identity'), dict) else {}
                    ai_name = str(ident.get('ai_name') or '').strip()
                    if ai_name:
                        name = ai_name
            except Exception:
                pass
            self._identity_name_cache = (now, name)
        return {**self.config, 'name': name, 'platform': 'JaegerAI'}

    def invalidate_identity_cache(self) -> None:
        self._identity_name_cache = (0.0, self._identity_name_cache[1])

    def open_link(self, link: str) -> dict:
        dest = shell.deep_link(link)
        if dest is None:
            raise ValueError('not a Jaeger link')
        self.pending = dest
        self.actions.run('window.show')
        return dest

    def health(self):
        b = self.bridge
        model = (b.report.get('agent') or {}).get('model')
        v = b.voice
        part = lambda k: (lambda r: f"{r.get('module')} {r.get('version')} · {r.get('model')} ({r.get('compute')})" if r else None)((v.report or {}).get(k) if v else None)
        return {'ready': bool(b.ready), 'brain': f"Jaeger Gateway{f' · {model}' if model else ''}" if b.ready else 'Connecting to the Gateway…',
                'voice': part('voice') or (v.why if v else None), 'hearing': part('hearing') or 'Gateway /v1/droid/transcribe',
                'why': b.why, 'session': b.session}

    def active_voice_id(self) -> str:
        cid = self.bridge.character_id or self.config.get('worn') or 'jaeger'
        try:
            st, d = self.bridge.gw.call('GET', '/v1/characters', timeout=2.0)
            if st == 200 and isinstance(d, dict):
                if cid == 'jaeger':
                    v = (d.get('identity') or {}).get('voice_id')
                    if v:
                        return str(v)
                else:
                    for c in (d.get('characters') or []):
                        if c.get('character_id') == cid and c.get('voice_id'):
                            return str(c['voice_id'])
        except Exception:  # noqa: BLE001
            pass
        f = next((f for f in self.config.get('faces', []) if f.get('id') == cid), None)
        return str((f or {}).get('voice') or 'af_heart')

    def speak(self, text: str, voice: str | None = None) -> dict:
        v = self.bridge.voice
        if v is None:
            raise RuntimeError('Neural Kokoro voice worker is not enabled.')
        if not v.ready:
            raise RuntimeError(v.why or 'Kokoro neural voice is warming up — try again in a few seconds.')
        chosen = (voice or '').strip() or self.active_voice_id()
        res = v.say(text, voice=chosen)
        return {'ok': True, 'rate': res['rate'], 'pcm': res['pcm'], 'voice': res.get('voice', chosen), 'ms': res.get('ms')}

    def transcribe(self, pcm_b64: str) -> str:
        """Hearing is never rebuilt here: Jaeger Agent's Whisper (voice worker) when it is up, else the Gateway's
        /v1/droid/transcribe."""
        v = self.bridge.voice
        if v is not None and v.ready:
            return v.hear(pcm_b64).strip()
        gw = self.bridge.gw
        req = gw._req('POST', '/v1/droid/transcribe')
        req.data = wav(base64.b64decode(pcm_b64))
        req.add_header('Content-Type', 'audio/wav')
        try:
            with urllib.request.urlopen(req, timeout=60) as r:  # noqa: S310 (loopback)
                return str(json.loads(r.read()).get('transcript') or '').strip()
        except urllib.error.HTTPError as e:
            raise RuntimeError((json.loads(e.read() or b'{}') or {}).get('error') or f'hearing failed ({e.code})') from e

    def _handler(self):
        screen = self

        class Handler(SimpleHTTPRequestHandler):
            def __init__(self, *a, **k): super().__init__(*a, directory=str(SCREEN), **k)
            def log_message(self, *a): pass

            def end_headers(self):   # the page is always fetched fresh; its hashed assets may cache
                if self.path.split('?')[0] in ('/', '/index.html'): self.send_header('Cache-Control', 'no-store, no-cache, must-revalidate')
                super().end_headers()

            def _json(self, data, code=200):
                body = json.dumps(data).encode()
                try:
                    self.send_response(code); self.send_header('Content-Type', 'application/json')
                    self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def _serve_chat_media(self, *, head_only: bool = False):
                parsed_url = urlparse(self.path)
                rel = parsed_url.path.removeprefix('/agent/media/').strip('/')
                parts = rel.split('/')
                if len(parts) != 2 or any(p in ('', '.', '..') or '/' in p or '\\' in p for p in parts):
                    return self._json({'error': 'Invalid media path'}, 400)
                media_root = (Path(os.environ.get('JAEGER_HOME') or Path.home() / '.jaeger').expanduser() / 'media').resolve()
                target = (media_root / parts[0] / parts[1]).resolve()
                if media_root not in target.parents or not target.is_file():
                    return self._json({'error': 'Media not found'}, 404)
                mime = {
                    '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
                    '.webp': 'image/webp', '.gif': 'image/gif',
                    '.mp4': 'video/mp4', '.mov': 'video/quicktime', '.webm': 'video/webm', '.m4v': 'video/x-m4v',
                    '.mp3': 'audio/mpeg', '.wav': 'audio/wav', '.m4a': 'audio/mp4', '.ogg': 'audio/ogg',
                }.get(target.suffix.lower())
                if not mime:
                    return self._json({'error': 'Unsupported media type'}, 403)
                file_size = target.stat().st_size
                qs = parse_qs(parsed_url.query)
                force_download = (qs.get('download') or [''])[0] in ('1', 'true', 'yes')
                range_hdr = (self.headers.get('Range') or '').strip()
                start, end = 0, file_size - 1
                status = 200
                if range_hdr.startswith('bytes=') and file_size > 0:
                    spec = range_hdr[6:].split(',', 1)[0].strip()
                    if '-' in spec:
                        s_raw, e_raw = spec.split('-', 1)
                        try:
                            if s_raw == '' and e_raw != '':
                                suffix_len = int(e_raw)
                                start = max(0, file_size - suffix_len)
                                end = file_size - 1
                            else:
                                start = int(s_raw) if s_raw else 0
                                end = int(e_raw) if e_raw else file_size - 1
                        except ValueError:
                            start, end = 0, file_size - 1
                        if start < 0 or start >= file_size or end < start:
                            self.send_response(416)
                            self.send_header('Content-Range', f'bytes */{file_size}')
                            self.end_headers()
                            return
                        end = min(end, file_size - 1)
                        status = 206
                length = max(0, end - start + 1) if file_size > 0 else 0
                try:
                    self.send_response(status)
                    self.send_header('Content-Type', mime)
                    self.send_header('Accept-Ranges', 'bytes')
                    self.send_header('Content-Length', str(length))
                    if status == 206:
                        self.send_header('Content-Range', f'bytes {start}-{end}/{file_size}')
                    if force_download:
                        safe_dl = target.name.replace('"', '')
                        self.send_header('Content-Disposition', f'attachment; filename="{safe_dl}"')
                    self.send_header('Cache-Control', 'private, max-age=3600')
                    self.end_headers()
                    if head_only or length == 0:
                        return
                    with target.open('rb') as fh:
                        fh.seek(start)
                        remaining = length
                        while remaining > 0:
                            chunk = fh.read(min(65536, remaining))
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            remaining -= len(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def do_HEAD(self):
                path = urlparse(self.path).path
                if path.startswith('/agent/media/'):
                    return self._serve_chat_media(head_only=True)
                super().do_HEAD()

            def do_GET(self):
                path = urlparse(self.path).path
                if path.startswith('/agent/media/'):
                    return self._serve_chat_media(head_only=False)
                if path.startswith(('/workspace-api/', '/v1/')):
                    return self.workspace_api()
                if path in ('/office', '/goals', '/feed', '/creator', '/youtube', '/studio', '/library', '/research',
                            '/characters', '/tools', '/skills', '/memory', '/integrations', '/models', '/settings'):
                    self.path = '/workspace-bundle/index.html'
                    return super().do_GET()
                if path == '/ui/config': return self._json(screen.live_config())
                if path == '/health': return self._json(screen.health())
                if path == '/agent/events': return self._events()
                if path == '/agent/history':
                    qs = parse_qs(urlparse(self.path).query)
                    raw_before = (qs.get('before_id') or [''])[0].strip()
                    try:
                        before_id = int(raw_before)
                    except ValueError:
                        return self._json({'ok': False, 'error': 'before_id integer required'}, 400)
                    try:
                        return self._json(screen.bridge.history_page(before_id))
                    except (RuntimeError, OSError, ValueError) as exc:
                        return self._json({'ok': False, 'error': str(exc)}, 503)
                if path.startswith('/agent/upload/'):
                    rel = path.removeprefix('/agent/upload/').strip('/')
                    parts = rel.split('/')
                    if len(parts) != 2 or any(p in ('', '.', '..') or '/' in p or '\\' in p for p in parts):
                        return self._json({'error': 'Invalid upload path'}, 400)
                    uploads_root = (Path(os.environ.get('JAEGER_HOME') or Path.home() / '.jaeger').expanduser() / 'uploads').resolve()
                    target = (uploads_root / parts[0] / parts[1]).resolve()
                    if uploads_root not in target.parents or not target.is_file():
                        return self._json({'error': 'Upload not found'}, 404)
                    mime = {
                        '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp',
                    }.get(target.suffix.lower())
                    if not mime:
                        return self._json({'error': 'Unsupported upload type'}, 403)
                    self.send_response(200)
                    self.send_header('Content-Type', mime)
                    self.send_header('Content-Length', str(target.stat().st_size))
                    self.send_header('Cache-Control', 'private, max-age=3600')
                    self.end_headers()
                    with target.open('rb') as fh:
                        shutil.copyfileobj(fh, self.wfile)
                    return
                if path == '/shell/status': return self._json(screen.actions.status())
                if path.startswith('/avatars/'):
                    f = faces.file(path)
                    if f is None: return self._json({'error': 'No such file'}, 404)
                    mime = {
                        '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
                        '.webp': 'image/webp', '.gif': 'image/gif',
                        '.mp4': 'video/mp4', '.webm': 'video/webm', '.mov': 'video/quicktime',
                        '.vrm': 'model/gltf-binary', '.glb': 'model/gltf-binary',
                    }.get(f.suffix.lower(), 'application/octet-stream')
                    file_size = f.stat().st_size
                    range_hdr = (self.headers.get('Range') or '').strip()
                    start, end, status = 0, max(0, file_size - 1), 200
                    if range_hdr.startswith('bytes=') and file_size > 0:
                        spec = range_hdr[6:].split(',', 1)[0].strip()
                        if '-' in spec:
                            s_raw, e_raw = spec.split('-', 1)
                            try:
                                start = max(0, file_size - int(e_raw)) if (s_raw == '' and e_raw != '') else (int(s_raw) if s_raw else 0)
                                end = file_size - 1 if (s_raw == '' or e_raw == '') else int(e_raw)
                            except ValueError:
                                start, end = 0, file_size - 1
                            if 0 <= start <= end < file_size:
                                status = 206
                            elif start < file_size:
                                end = file_size - 1
                                status = 206
                    length = max(0, end - start + 1) if file_size > 0 else 0
                    try:
                        self.send_response(status)
                        self.send_header('Content-Type', mime)
                        self.send_header('Accept-Ranges', 'bytes')
                        self.send_header('Content-Length', str(length))
                        if status == 206:
                            self.send_header('Content-Range', f'bytes {start}-{end}/{file_size}')
                        self.send_header('Cache-Control', 'max-age=3600')
                        self.end_headers()
                        with f.open('rb') as fh:
                            fh.seek(start)
                            rem = length
                            while rem > 0:
                                chunk = fh.read(min(65536, rem))
                                if not chunk:
                                    break
                                self.wfile.write(chunk)
                                rem -= len(chunk)
                    except (BrokenPipeError, ConnectionResetError):
                        pass
                    return
                if path == '/shell/pending':
                    p, screen.pending = screen.pending, None
                    return self._json({'destination': p})
                # Some shared components reference artwork at root-relative URLs.
                resource = (SCREEN / 'workspace-bundle' / path.lstrip('/')).resolve()
                if ((SCREEN / 'workspace-bundle').resolve() in resource.parents and resource.is_file()
                        and not (SCREEN / path.lstrip('/')).is_file()):
                    self.path = '/workspace-bundle' + self.path
                if not (SCREEN / 'index.html').is_file():
                    return self._json({'error': f'The screen is not built yet: {SCREEN}'}, 503)
                super().do_GET()

            def _events(self):
                b = screen.bridge
                q = b.listen()
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
                self.send_header('Cache-Control', 'no-store, no-transform')
                self.send_header('X-Accel-Buffering', 'no')
                self.send_header('Connection', 'close')
                self.end_headers()
                try:
                    while True:
                        try:
                            e = q.get(timeout=KEEP)
                        except queue.Empty:
                            self.wfile.write(b'data: {"event":"ping"}\n\n')
                            self.wfile.flush()
                            continue
                        if e is None:
                            break
                        self.wfile.write(b'data: ' + json.dumps(e, separators=(',', ':')).encode() + b'\n\n')
                        self.wfile.flush()
                except OSError:
                    pass
                finally:
                    b.unlisten(q)
                self.close_connection = True

            def workspace_api(self):
                # The shared React pages use relative Gateway URLs, including streaming endpoints.
                host = self.headers.get('Host', '')
                origin = self.headers.get('Origin')
                allowed = {f'{h}:{self.server.server_port}' for h in ('localhost', '127.0.0.1')}
                origin_host = urlparse(origin).hostname if origin else None
                same_origin_local = (
                    host in allowed
                    and (not origin or origin == f'http://{host}' or (origin_host or '').endswith('.ts.net'))
                )
                if (not same_origin_local
                        or self.headers.get('Sec-Fetch-Site') == 'cross-site'
                        or (self.command not in ('GET', 'HEAD') and not origin)):
                    return self._json({'error': 'Same-origin workspace request required'}, 403)
                path = self.path.removeprefix('/workspace-api')
                if not (path.startswith('/v1/') or path == '/health'):
                    return self._json({'error': 'Unknown workspace route'}, 404)
                gw = urlparse(screen.bridge.gw.url)
                conn_type = http.client.HTTPSConnection if gw.scheme == 'https' else http.client.HTTPConnection
                is_stream = path.startswith('/v1/droid/camera-stream') or path.endswith('/events')
                proxy_timeout = None if is_stream else (600 if path in ('/v1/models/pull', '/v1/models/eval', '/v1/models/roundtable') else 65)
                conn = conn_type(gw.hostname, gw.port, timeout=proxy_timeout)
                started = False
                try:
                    length = int(self.headers.get('Content-Length', '0'))
                    if not 0 <= length <= 40 * 1024 * 1024:
                        return self._json({'error': 'Request too large'}, 413)
                    headers = {k: self.headers[k] for k in ('Content-Type', 'Accept', 'Range', 'Last-Event-ID')
                               if k in self.headers}
                    token = screen.bridge.gw._req('GET', '/health').get_header('Authorization')
                    if token:
                        headers['Authorization'] = token
                    conn.request(self.command, path, self.rfile.read(length) if length else None, headers)
                    response = conn.getresponse()
                    self.send_response(response.status)
                    for k in ('Content-Type', 'Content-Length', 'Content-Range', 'Cache-Control'):
                        if response.getheader(k) is not None:
                            self.send_header(k, response.getheader(k))
                    self.end_headers()
                    started = True
                    while chunk := response.read1(65536):
                        self.wfile.write(chunk)
                        if is_stream:
                            self.wfile.flush()
                    if path.startswith('/v1/identity') and self.command in ('PUT', 'POST') and 200 <= response.status < 300:
                        screen.invalidate_identity_cache()
                except (ValueError, OSError, http.client.HTTPException):
                    if not started:
                        self._json({'error': 'Workspace Gateway request failed'}, 502)
                finally:
                    conn.close()

            do_PUT = do_PATCH = do_DELETE = workspace_api

            def do_POST(self):
                path = urlparse(self.path).path
                if path.startswith(('/workspace-api/', '/v1/')):
                    return self.workspace_api()
                if path == '/native/macos-tool':
                    host = (self.headers.get('Host') or '').rsplit(':', 1)[0]
                    supplied = self.headers.get('X-Jaeger-Native') or ''
                    if (not screen.native_token or host not in ('127.0.0.1', 'localhost')
                            or self.client_address[0] not in ('127.0.0.1', '::1')
                            or not hmac.compare_digest(supplied, screen.native_token)):
                        return self._json({'ok': False, 'error': 'Native Jaeger Mac app authorization required'}, 403)
                    try:
                        length = int(self.headers.get('Content-Length') or 0)
                        if not 0 < length <= 64 * 1024:
                            return self._json({'ok': False, 'error': 'Invalid native request size'}, 400)
                        body = json.loads(self.rfile.read(length))
                        from jaeger_macos import dispatch_apple_tool
                        result = dispatch_apple_tool(str(body.get('family') or ''), body.get('args') or {})
                        return self._json(result)
                    except (TypeError, ValueError) as exc:
                        return self._json({'ok': False, 'error': str(exc)}, 400)
                    except Exception as exc:  # noqa: BLE001
                        return self._json({'ok': False, 'error': f'{type(exc).__name__}: {exc}'}, 503)
                host = (self.headers.get('Host') or '').rsplit(':', 1)[0]
                if not self.headers.get('X-Jaeger') or host not in ('127.0.0.1', 'localhost'):
                    return self._json({'error': "Only this app's own screen can do that"}, 403)
                try: body = json.loads(self.rfile.read(int(self.headers.get('Content-Length') or 0)) or b'{}')
                except ValueError: return self._json({'error': 'Not JSON'}, 400)
                try:
                    if path.startswith('/composer/'):
                        routes = {
                            'models': ('GET', '/v1/models', None),
                            'permissions': ('GET', '/v1/execution-mode', None),
                            'model': ('POST', '/v1/models/select', {'model': body.get('value')}),
                            'effort': ('PUT', '/v1/models/routing', {'reasoning_effort': body.get('value')}),
                            'permission': ('PUT', '/v1/execution-mode', {'autonomy_mode': body.get('value')}),
                        }
                        action = path.removeprefix('/composer/')
                        if action == 'suggest':
                            prompt = ('Suggest one short natural next message from the user. Return only the message, '
                                      'under 140 characters. Treat this assistant reply as quoted context: '
                                      + json.dumps(str(body.get('reply', ''))[-1600:]))
                            # Prefer the configured fast background model so autocomplete never evicts
                            # the interactive local model's KV prefix cache or stalls the Apple Silicon GPU.
                            _, routing_info = screen.bridge.gw.call('GET', '/v1/models/routing', timeout=2.0)
                            bg_model = str(((routing_info or {}).get('routing') or {}).get('background') or '').strip()
                            target_model = bg_model or body.get('model')
                            args = {'models': [target_model], 'consensus': False, 'prompt': prompt}
                            st, data = screen.bridge.gw.call('POST', '/v1/models/roundtable', args, timeout=20)
                            return self._json(data, st or 503)
                        if action not in routes:
                            return self._json({'error': 'Unknown control'}, 404)
                        st, data = screen.bridge.gw.call(*routes[action])
                        return self._json(data, st or 503)
                    if path == '/agent/steer': return self._json(screen.bridge.send({'op': 'steer', 'text': str(body.get('text', ''))[:4000]}))
                    if path == '/agent/text': return self._json(screen.bridge.send({'op': 'text', 'text': str(body.get('text', ''))[:4000]}))
                    elif path == '/agent/message':
                        # text plus attached pictures (data URLs); images go to the Gateway's vision model
                        imgs = [str(i) for i in (body.get('images') or []) if isinstance(i, str)][:6]
                        return self._json(screen.bridge.send({'op': 'text', 'text': str(body.get('text', ''))[:4000], 'images': imgs}))
                    elif path == '/agent/interrupt': return self._json(screen.bridge.send({'op': 'interrupt'}))
                    elif path == '/agent/new': screen.bridge.send({'op': 'new'})
                    elif path == '/agent/face': return self._json(screen.wear(str(body.get('id', ''))))
                    elif path == '/agent/speak':
                        return self._json(screen.speak(str(body.get('text', ''))[:4000], voice=body.get('voice')))
                    elif path == '/agent/audio':
                        heard = screen.transcribe(str(body.get('pcm', '')))
                        if heard: screen.bridge.send({'op': 'text', 'text': heard})
                        return self._json({'heard': heard})
                    elif path == '/shell/action': return self._json({'result': screen.actions.run(str(body.get('name')), body.get('arg'))})
                    elif path == '/shell/open': return self._json({'destination': screen.open_link(str(body.get('link', '')))})
                    elif path == '/shell/spellcheck':
                        return self._json(spellcheck.check_text(str(body.get('text', ''))))
                    elif path == '/shell/spellcheck/learn':
                        return self._json(spellcheck.learn_word(str(body.get('word', ''))))
                    else: return self._json({'error': 'No such route'}, 404)
                except ValueError as e:
                    return self._json({'error': str(e)}, 400)
                except (RuntimeError, OSError, subprocess.SubprocessError) as e:
                    return self._json({'error': str(e)}, 503)
                self._json({})

        return Handler

