"""Serve the full released Operator API and JaegerAI feature modules together."""
from __future__ import annotations

import hmac
import json
import logging
import mimetypes
import os
from pathlib import Path
import re
import secrets
import sys
from urllib.error import HTTPError
from urllib.parse import urlsplit, parse_qs
from urllib.request import urlopen

from jaeger_agent.ui import host as foundation


_EXPERIENCE_VIEW_HASH = {
    'office': 'ai-office', 'assignments': 'ai-assignments', 'logs': 'ai-logs',
    'droid': 'ai-droid', 'chat': 'chat', 'settings': 'ai-settings', 'live': 'ai-live',
}

_LEGACY_ROUTE_HASH = {
    '/': 'ai-chat', '/chat': 'chat', '/settings': 'ai-settings', '/models': 'ai-models',
    '/office': 'ai-roster', '/characters': 'ai-agents', '/tasks': 'ai-work', '/goals': 'ai-goals',
    '/research-legacy': 'ai-research', '/research': 'ai-research', '/feed': 'ai-feed', '/creator': 'ai-creator',
    '/youtube-legacy': 'ai-youtube', '/youtube': 'ai-youtube', '/studio-legacy': 'ai-studio', '/studio': 'ai-studio',
    '/library-legacy': 'ai-media', '/library': 'ai-media', '/memory': 'ai-memory', '/tools': 'ai-tools',
    '/skills': 'ai-skills', '/integrations': 'ai-integrations', '/droid': 'ai-droid', '/live': 'ai-live',
}


class Handler(foundation.Handler):
    def reply(self, code, data, content_type="application/json"):
        try:
            return super().reply(code, data, content_type)
        except (BrokenPipeError, ConnectionResetError):
            return None

    def events(self):
        import queue
        import select
        import socket
        import time

        try:
            cursor = int(self.headers.get("Last-Event-ID", "0"))
        except ValueError:
            cursor = 0
        listener = self.app.listen(cursor)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        try:
            self.wfile.write(b": connected\n\n")
            self.wfile.flush()
            last_ping = time.monotonic()
            while not self.app.closed:
                try:
                    event = listener.get(timeout=1.0)
                    body = f"id: {event['id']}\ndata: {json.dumps(event, default=str)}\n\n".encode()
                    self.wfile.write(body)
                    self.wfile.flush()
                    last_ping = time.monotonic()
                except queue.Empty:
                    try:
                        readable, _, _ = select.select([self.connection], [], [], 0)
                        if readable:
                            peek = self.connection.recv(1, socket.MSG_PEEK)
                            if not peek:
                                break
                    except OSError:
                        break
                    now = time.monotonic()
                    if now - last_ping >= 15.0:
                        self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
                        last_ping = now
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            self.app.unlisten(listener)

    def trusted(self, mutation=False):
        from .origins import refused
        why = refused(self.headers, self.server.server_port, self.server.allowed_origins)
        if not why and mutation and (self.headers.get('X-Jaeger-Request') != '1' or
                self.headers.get('Content-Type', '').split(';')[0] != 'application/json'):
            why = 'Expected a Jaeger JSON request'
        if why:
            self.reply(403, {'error': why})
            return False
        return True

    def _gateway_path(self):
        path = urlsplit(self.path).path
        if path.startswith('/experience/'):
            return self.path.removeprefix('/experience')
        if path.startswith(('/agent/', '/shell/', '/composer/', '/avatars/')):
            return self.path
        if path.startswith("/workspace-api/"):
            return self.path.removeprefix("/workspace-api")
        if path.startswith("/v1/"):
            return self.path
        return None

    def route(self, method, path, body):
        if method == 'POST' and path == '/texts/file' and body.get('create_only') is True:
            self.route_reply(*self._create_editor_file(body))
            return True
        if method == 'POST' and path == '/api/chat/clipboard':
            origin = urlsplit(self.headers.get('Origin', ''))
            host = urlsplit('//' + self.headers.get('Host', ''))
            if (origin.hostname not in {'localhost', '127.0.0.1', '::1'}
                    or origin.netloc != host.netloc
                    or self.client_address[0] not in {'127.0.0.1', '::1'}):
                raise ValueError('Native clipboard is available only to local Studio windows')
            from ..nexus.shell import clipboard_read
            self.route_reply(200, clipboard_read())
            return True
        if method == 'POST' and path == '/api/product/estop-restart':
            # Forward to live Droid/Stream Deck bridge (:8799) if running; else use in-process Screen
            from urllib.request import Request as _Req
            bridge_port = int(os.environ.get('JAEGER_DROID_BRIDGE_PORT') or '8799')
            payload = json.dumps({'action': 'estop.restart', 'params': {'reason': str(body.get('reason') or 'studio_estop')}}).encode('utf-8')
            try:
                req = _Req(
                    f'http://127.0.0.1:{bridge_port}/deck/action',
                    data=payload,
                    headers={'Content-Type': 'application/json', 'X-Jaeger': '1'},
                    method='POST',
                )
                with urlopen(req, timeout=8) as resp:  # noqa: S310 (loopback)
                    self.route_reply(200, json.loads(resp.read() or b'{}'))
                    return True
            except OSError:
                self.server.live.url()
                res = self.server.live.screen.deck_action('estop.restart', {'reason': str(body.get('reason') or 'studio_estop')})
                self.route_reply(200, res)
                return True
        if method == 'POST' and path == '/api/product/open-link':
            from ..nexus.shell import deep_link
            destination = deep_link(body.get('link', ''))
            if destination is None:
                raise ValueError('Invalid Jaeger link')
            if destination['target'] == 'conversation':
                self.app.open_gateway_conversation(destination['session_id'])
                page = 'chat'
            else:
                self.server.live.url()
                self.server.live.screen.pending = destination
                page = 'ai-live'
            self.route_reply(200, {'page': page})
            return True
        from .routes import answer
        found = answer(self.app, method, path, body)
        if found is not None:
            self.route_reply(*found)
            return True
        return super().route(method, path, body)

    def _create_editor_file(self, body):
        from tempfile import TemporaryDirectory

        from jaeger_agent.ui.robot.settings import atomic_write
        from jaeger_agent.ui.robot.texts import NEW_IN, contained

        texts = self.server.screen.texts
        relative, text = body.get('path'), body.get('text')
        target = contained(texts.root, relative)
        if Path(relative).parent.as_posix() not in NEW_IN:
            raise ValueError(f"New files are made in {', '.join(NEW_IN)}")
        problem = texts.check(relative, text)
        if problem:
            raise ValueError(problem)
        target.parent.mkdir(parents=True, exist_ok=True)
        # Publish the complete file atomically while refusing to replace another save.
        with TemporaryDirectory(dir=target.parent, prefix='.studio-new-') as directory:
            staged = Path(directory) / target.name
            atomic_write(staged, text)
            try:
                os.link(staged, target)
            except FileExistsError:
                return 409, {'error': 'A file with that name already exists. Open it to edit it, or choose a different name.'}
        return 200, {'path': relative, 'kind': texts.kind_of(relative)}

    def _proxy(self, method):
        path = self._gateway_path()
        if path is None:
            return False
        if not self.trusted():
            return True
        # Standard feature clients also upload images/audio and send empty POSTs.
        # Browser writes still require a verified same origin, not a forgeable form.
        if method != 'GET' and not self.headers.get('Origin'):
            self.reply(403, {'error': 'Same-origin workspace request required'})
            return True
        try:
            length = int(self.headers.get('Content-Length') or 0)
            if not 0 <= length <= 40 * 1024 * 1024:
                raise ValueError()
        except ValueError:
            self.reply(413, {'error': 'Invalid request size'})
            return True
        live = self.path.startswith(('/experience/', '/agent/', '/shell/', '/composer/', '/avatars/'))
        from .gateway import Gateway
        wants_voice = urlsplit(self.path).path == '/experience/' and not parse_qs(urlsplit(self.path).query).get('view')
        try:
            target = Gateway(self.server.live.url(voice=wants_voice), token='') if live else self.app.gateway
        except (ImportError, OSError, TypeError):
            logging.getLogger(__name__).exception('Live experience startup failed')
            self.reply(503, {'error': 'Live experience failed to start. Check the Studio service log.'})
            return True
        request = target.request(method, path)
        if method != 'GET':
            request.data = self.rfile.read(length) if length else None
        for key in ('Content-Type', 'Accept', 'Range', 'Last-Event-ID', 'X-Jaeger'):
            if key in self.headers:
                request.add_header(key, self.headers[key])
        # The upstream source editor checks these too. Only translate them after
        # the local origin guard succeeds; never forward a caller's credentials.
        request.add_header('Origin', target.url)
        request.add_header('Sec-Fetch-Site', 'same-origin')
        try:
            response = urlopen(request, timeout=600)
        except HTTPError as error:
            response = error
        except OSError:
            self.reply(502, {'error': 'JaegerAI Gateway is unavailable'})
            return True
        with response:
            self.send_response(response.status)
            ctype = response.headers.get('Content-Type') or ''
            is_sse = 'text/event-stream' in ctype.lower()
            for key in ('Content-Type', 'Content-Length', 'Content-Range', 'Cache-Control', 'Content-Disposition'):
                if response.headers.get(key) is not None:
                    self.send_header(key, response.headers[key])
            if is_sse:
                self.send_header('Connection', 'close')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers()
            try:
                if is_sse:
                    import select
                    import socket

                    up_fp = getattr(response, 'fp', None)
                    up_raw = getattr(up_fp, 'raw', None)
                    up_sock = getattr(up_raw, '_sock', None)
                    if up_sock is not None:
                        up_sock.settimeout(1.0)
                    while True:
                        try:
                            chunk = response.read1(65536)
                        except TimeoutError:
                            readable, _, _ = select.select([self.connection], [], [], 0)
                            if readable:
                                peek = self.connection.recv(1, socket.MSG_PEEK)
                                if not peek:
                                    break
                            continue
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        self.wfile.flush()
                else:
                    while chunk := response.read1(65536):
                        self.wfile.write(chunk)
                        self.wfile.flush()
            except OSError:
                pass
            self.close_connection = True
        return True

    def _features(self):
        path = urlsplit(self.path).path
        if path == "/ai" or path.startswith("/ai/"):
            file = self.server.feature_dist / "index.html"
        elif path.startswith("/workspace-bundle/"):
            file = (self.server.feature_dist / path.removeprefix("/workspace-bundle/")).resolve()
            if not file.is_relative_to(self.server.feature_dist.resolve()):
                self.reply(403, {"error": "Invalid asset path"})
                return True
        else:
            return False
        if not self.trusted():
            return True
        if not file.is_file():
            self.reply(503, {"error": "Build JaegerAI feature pages with jaeger open --build"})
        else:
            self.reply(200, file.read_bytes(), mimetypes.guess_type(file.name)[0] or "application/octet-stream")
        return True

    def _compat_redirect(self):
        split = urlsplit(self.path)
        path, query = split.path, parse_qs(split.query)
        view = (query.get('view') or [''])[0].lower()
        target = None
        if path in {'/experience', '/experience/'} and query.get('proxy') != ['1'] and query.get('raw') != ['1']:
            target = _EXPERIENCE_VIEW_HASH.get(view, 'ai-live')
        elif (path == '/ai' or path.startswith('/ai/')) and not Path(path.removeprefix('/ai')).suffix:
            target = _EXPERIENCE_VIEW_HASH.get(view) or _LEGACY_ROUTE_HASH.get(path.removeprefix('/ai').rstrip('/') or '/', 'ai-chat')
        elif (path == '/ui' or path.startswith('/ui/')) and path != '/ui/config' and not Path(path.removeprefix('/ui')).suffix:
            sub = path.removeprefix('/ui').rstrip('/')
            target = _EXPERIENCE_VIEW_HASH.get(view) or (_LEGACY_ROUTE_HASH.get(sub, 'chat') if sub else 'chat')
        if target is None:
            return False
        if self.trusted():
            is_embedded_iframe = (
                (self.headers.get('Sec-Fetch-Dest') or '').strip().lower() == 'iframe'
                or 'nexus' in query
                or 'foundation' in query
            )
            if is_embedded_iframe:
                # Never 302-redirect an old cached iframe back to `/` (which nests Studio inside Studio!).
                # Self-heal by purging stale Service Worker caches and reloading the top window cleanly.
                safe_target = re.sub(r'[^a-zA-Z0-9_-]+', '', target) or 'chat'
                body = (
                    "<!doctype html><html><head><meta charset='utf-8'></head><body><script>"
                    "(async function(){"
                    "try{if('serviceWorker' in navigator){const rs=await navigator.serviceWorker.getRegistrations();"
                    "await Promise.all(rs.map(r=>r.unregister()));}"
                    "if('caches' in window){const ks=await caches.keys();await Promise.all(ks.map(k=>caches.delete(k)));}"
                    "}catch(e){}"
                    f"try{{window.top.location.replace('/#{safe_target}');}}catch(e){{location.replace('/#{safe_target}');}}"
                    "})();</script></body></html>"
                ).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Cache-Control', 'no-store, must-revalidate')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return True
            self.send_response(302)
            self.send_header('Location', f'/#{target}')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', '0')
            self.end_headers()
        return True

    def end_headers(self):
        split = urlsplit(getattr(self, 'path', '') or '')
        req_path = split.path or '/'
        query = parse_qs(split.query)
        if req_path in {'/', '/index.html', '/sw.js'}:
            self.send_header('Cache-Control', 'no-store, must-revalidate')
        if req_path in {'/', '/index.html'}:
            is_menu_preview = query.get('surface') == ['menu'] and query.get('preview') == ['1']
            if not is_menu_preview:
                self.send_header('X-Frame-Options', 'DENY')
                self.send_header('Content-Security-Policy', "frame-ancestors 'none'")
        super().end_headers()

    def do_GET(self):
        if self._compat_redirect() or self._proxy("GET") or self._features():
            return
        path = urlsplit(self.path).path
        if path == '/api/settings':
            if not self.trusted():
                return
            self.reply(200, self.app.projected_settings())
            return
        if path == '/api/conversation/export':
            if not self.trusted():
                return
            from .gateway import GatewayError
            session = parse_qs(urlsplit(self.path).query).get('session', [''])[0]
            try:
                self.reply(200, self.app.export_conversation(session))
            except ValueError as error:
                self.reply(400, {'error': str(error)})
            except GatewayError as error:
                self.reply(502, {'error': str(error)})
            return
        if path in {'/api/workspace', '/api/workspace/work', '/api/workspace/file', '/api/workspace/download', '/api/chat/bots', '/api/deck/state', '/api/deck/settings', '/api/deck/wallpapers'} or path.startswith('/api/deck/wallpaper-file/'):
            if not self.trusted():
                return
            if path.startswith('/api/deck/wallpaper-file/'):
                import os
                from urllib.error import HTTPError, URLError
                from urllib.request import urlopen
                port = int(os.environ.get('JAEGER_DROID_BRIDGE_PORT') or '8799')
                rel = path.removeprefix('/api/deck/wallpaper-file/')
                try:
                    with urlopen(f'http://127.0.0.1:{port}/deck/wallpaper-file/{rel}', timeout=5.0) as resp:  # noqa: S310
                        data = resp.read()
                        ctype = resp.headers.get('Content-Type') or 'image/png'
                        self.reply(200, data, ctype)
                except HTTPError as exc:
                    self.reply(int(exc.code), {'error': 'Wallpaper not found'})
                except (URLError, OSError, TimeoutError):
                    self.reply(503, {'error': 'Droid bridge unavailable'})
                return
            from .routes import answer, read_workspace_file, resolve_workspace_download
            if path in {'/api/workspace', '/api/workspace/work', '/api/chat/bots', '/api/deck/state', '/api/deck/settings', '/api/deck/wallpapers'}:
                found = answer(self.app, 'GET', path, {})
                if found is not None:
                    self.route_reply(*found)
                    return
            elif path == '/api/workspace/file':
                rel = parse_qs(urlsplit(self.path).query).get('path', [''])[0]
                try:
                    self.reply(200, read_workspace_file(self.app, rel))
                except FileNotFoundError as exc:
                    self.reply(404, {'error': str(exc)})
                return
            elif path == '/api/workspace/download':
                rel = parse_qs(urlsplit(self.path).query).get('path', [''])[0]
                target = resolve_workspace_download(self.app, rel)
                if target is None:
                    self.reply(404, {'error': 'File not found'})
                    return
                import re
                import shutil
                st = target.stat()
                ctype = mimetypes.guess_type(target.name)[0] or 'application/octet-stream'
                safe_name = re.sub(r'[^A-Za-z0-9._ -]+', '_', target.name).strip() or 'download'
                self.send_response(200)
                self.send_header('Content-Type', ctype)
                self.send_header('Content-Length', str(st.st_size))
                self.send_header('Content-Disposition', f'attachment; filename="{safe_name}"')
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.end_headers()
                with target.open('rb') as fh:
                    shutil.copyfileobj(fh, self.wfile, length=65536)
                return
        return super().do_GET()

    def do_POST(self):
        path = urlsplit(self.path).path
        if path == '/native/macos-tool':
            host = (self.headers.get('Host') or '').rsplit(':', 1)[0]
            supplied = self.headers.get('X-Jaeger-Native') or ''
            token = getattr(self.server, 'native_token', None) or ''
            if (not token or host not in {'127.0.0.1', 'localhost'}
                    or self.client_address[0] not in {'127.0.0.1', '::1'}
                    or not hmac.compare_digest(supplied, token)):
                self.reply(403, {'ok': False, 'error': 'Native Jaeger Mac app authorization required'})
                return
            try:
                length = int(self.headers.get('Content-Length') or 0)
                if not 0 < length <= 64 * 1024:
                    self.reply(400, {'ok': False, 'error': 'Invalid native request size'})
                    return
                body = json.loads(self.rfile.read(length).decode('utf-8'))
                if not isinstance(body, dict):
                    raise ValueError('Native tool payload must be a JSON object')
                dispatch = _load_macos_dispatcher()
                result = dispatch(str(body.get('family') or ''), body.get('args') or {})
                self.reply(200, result if isinstance(result, dict) else {'ok': False, 'error': 'Invalid native result'})
            except (TypeError, ValueError) as exc:
                self.reply(400, {'ok': False, 'error': str(exc)})
            except Exception as exc:  # noqa: BLE001
                self.reply(503, {'ok': False, 'error': f'{type(exc).__name__}: {exc}'})
            return
        if self._proxy("POST"):
            return
        if path in {'/api/workspace/goals', '/api/workspace/goals/run', '/api/chat/attachments', '/api/chat/bot-dm', '/api/chat/main', '/api/chat/fresh-topic', '/api/deck/settings', '/api/deck/action', '/api/deck/wallpapers', '/api/deck/wallpapers/delete'}:
            if not self.trusted(mutation=True):
                return
            try:
                length = int(self.headers.get('Content-Length') or 0)
                max_len = 34_000_000 if path == '/api/chat/attachments' else (22_000_000 if path == '/api/deck/wallpapers' else 256_000)
                if not 0 < length <= max_len:
                    self.reply(413, {'error': 'Invalid request size'})
                    return
                raw = self.rfile.read(length) if length else b'{}'
                body = json.loads(raw.decode('utf-8')) if raw else {}
            except Exception:  # noqa: BLE001
                self.reply(400, {'error': 'Invalid JSON'})
                return
            from .routes import answer
            try:
                found = answer(self.app, 'POST', path, body if isinstance(body, dict) else {})
                if found is not None:
                    self.route_reply(*found)
                    return
            except Exception as exc:  # noqa: BLE001
                self.reply(400, {'error': str(exc)})
                return
        return super().do_POST()

    def do_PUT(self):
        if not self._proxy("PUT"):
            self.reply(404, {"error": "Unknown API"})

    def do_PATCH(self):
        if not self._proxy("PATCH"):
            self.reply(404, {"error": "Unknown API"})

    def do_DELETE(self):
        if not self._proxy("DELETE"):
            self.reply(404, {"error": "Unknown API"})


def _issue_native_token(operator_root: Path) -> str | None:
    """Create a per-launch loopback secret for Gateway -> Jaeger AI.app macOS PIM calls."""
    if sys.platform != 'darwin':
        return None
    token = secrets.token_urlsafe(32)
    path = operator_root.expanduser().resolve().parent / 'run' / 'nexus-native.token'
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, token.encode('ascii'))
    finally:
        os.close(fd)
    os.chmod(path, 0o600)
    return token


def _load_macos_dispatcher():
    """Import ``jaeger_macos.dispatch_apple_tool``, supporting editable Studio checkouts."""
    try:
        from jaeger_macos import dispatch_apple_tool
        return dispatch_apple_tool
    except ImportError:
        repo_root = Path(__file__).resolve().parents[3]
        for rel in ('packages/jaeger-contracts/src', 'packages/jaeger-macos/src'):
            candidate = str(repo_root / rel)
            if Path(candidate).is_dir() and candidate not in sys.path:
                sys.path.insert(0, candidate)
        from jaeger_macos import dispatch_apple_tool
        return dispatch_apple_tool


def _gateway_ws_url(gateway) -> str:
    """Return the canonical `/v1/rpc/ws` URL for the configured Gateway without any secret token."""
    raw = str(getattr(gateway, "url", "") or "").strip().rstrip("/")
    if not raw:
        return ""
    if raw.startswith("https://"):
        base = "wss://" + raw[len("https://"):]
    elif raw.startswith("http://"):
        base = "ws://" + raw[len("http://"):]
    elif raw.startswith(("ws://", "wss://")):
        base = raw
    else:
        return ""
    return base if base.endswith("/v1/rpc/ws") else f"{base}/v1/rpc/ws"


def _canonical_ws_enabled() -> bool:
    """Canonical Gateway `/v1/rpc/ws` chat transport is ON by default in 1.0.8."""
    return (os.environ.get("JAEGER_STUDIO_LEGACY_SSE") or "").strip().lower() not in {"1", "true", "yes", "on"}


def create_server(operator, *, port, dist, feature_dist):
    foundation.STATIC = Path(dist)
    server = foundation.create_server(operator, port)
    server.RequestHandlerClass = Handler
    server.native_token = _issue_native_token(Path(operator.root))
    from .origins import configured
    server.allowed_origins = configured()
    server.feature_dist = Path(feature_dist)
    from .live import LiveExperience
    server.live = LiveExperience(operator.gateway)
    operator._live_experience = server.live
    server.screen.config.update(title="Jaeger AI", name=operator.settings.robot_name,
                                product="jaeger-ai", foundation_version="1.6.1",
                                gateway_ws_url=_gateway_ws_url(operator.gateway),
                                canonical_ws_chat=_canonical_ws_enabled(),
                                has_operator_host=True)
    return server
