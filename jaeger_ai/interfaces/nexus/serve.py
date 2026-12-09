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
import time
import urllib.error
import urllib.request
import wave
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from . import faces, host_duplex, live_turn, shell, spellcheck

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


class HeadlightsController:
    """Opt-in physical 'I'm Live' status lamp scoped strictly to the desk light plug.

    Supports two explicit (never-toggle) backends in priority order:
      1. Native macOS Shortcuts ``Desk Light On`` and ``Desk Light Off`` (when both exist).
      2. HomeClaw CLI explicit power set on one configured accessory (default ``Computer``).
    """

    def __init__(self) -> None:
        self.on_name = (os.environ.get('JAEGER_HEADLIGHTS_ON_SHORTCUT') or 'Desk Light On').strip()
        self.off_name = (os.environ.get('JAEGER_HEADLIGHTS_OFF_SHORTCUT') or 'Desk Light Off').strip()
        self.accessory = (os.environ.get('JAEGER_HEADLIGHTS_ACCESSORY') or 'Computer').strip()
        self._lock = threading.Lock()
        self._probe_at = 0.0
        self._installed: dict[str, bool] = {self.on_name: False, self.off_name: False}
        self._homeclaw_cli: str = ''
        self._homeclaw_reachable: bool = False
        self.lit = False
        self.last_reason = ''
        self.last_error = ''

    def _find_homeclaw_cli(self) -> str:
        for cand in (shutil.which('homeclaw-cli'), '/usr/local/bin/homeclaw-cli', '/opt/homebrew/bin/homeclaw-cli'):
            if cand and Path(cand).is_file():
                return cand
        return ''

    def probe_shortcuts(self, *, force: bool = False) -> bool:
        import time as _t
        now = _t.monotonic()
        with self._lock:
            if not force and (now - self._probe_at) < 15.0:
                return bool(self._installed.get(self.on_name) and self._installed.get(self.off_name))
        found: set[str] = set()
        if sys.platform == 'darwin' and shutil.which('shortcuts'):
            try:
                proc = subprocess.run(['shortcuts', 'list'], capture_output=True, text=True, timeout=3.0, check=False)
                if proc.returncode == 0:
                    found = {line.strip() for line in proc.stdout.splitlines() if line.strip()}
            except (OSError, subprocess.SubprocessError):
                pass
        hc_cli = self._find_homeclaw_cli() if sys.platform == 'darwin' else ''
        hc_reach = False
        hc_lit: bool | None = None
        if hc_cli and self.accessory:
            try:
                proc = subprocess.run(
                    [hc_cli, 'get', self.accessory, '--no-refresh', '--json'],
                    capture_output=True,
                    text=True,
                    timeout=4.0,
                    check=False,
                )
                if proc.returncode == 0 and proc.stdout.strip().startswith('{'):
                    info = json.loads(proc.stdout)
                    hc_reach = bool(info.get('reachable'))
                    for svc in info.get('services') or []:
                        for ch in svc.get('characteristics') or []:
                            if ch.get('name') == 'power':
                                hc_lit = str(ch.get('value')).lower() in ('true', '1', 'on')
            except (OSError, subprocess.SubprocessError, ValueError):
                pass
        with self._lock:
            self._probe_at = now
            self._installed = {self.on_name: self.on_name in found, self.off_name: self.off_name in found}
            self._homeclaw_cli = hc_cli
            self._homeclaw_reachable = hc_reach
            if hc_lit is not None and not (self._installed[self.on_name] and self._installed[self.off_name]):
                self.lit = hc_lit
            return bool(self._installed[self.on_name] and self._installed[self.off_name])

    def _active_backend(self) -> str:
        if self.probe_shortcuts():
            return 'shortcuts'
        with self._lock:
            if self._homeclaw_cli:
                return 'homeclaw'
        return 'none'

    def is_ready(self) -> bool:
        if self.probe_shortcuts():
            return True
        with self._lock:
            return bool(self._homeclaw_cli and self._homeclaw_reachable)

    def set_power(self, on: bool, *, reason: str = 'operator', estop_latched: bool = False) -> dict:
        if on and estop_latched:
            return {'ok': False, 'error': 'estop_active', 'lit': self.lit}
        if self.probe_shortcuts():
            target = self.on_name if on else self.off_name
            try:
                proc = subprocess.run(['shortcuts', 'run', target], capture_output=True, text=True, timeout=8.0, check=False)
            except (OSError, subprocess.SubprocessError) as exc:
                self.last_error = str(exc)
                return {'ok': False, 'error': str(exc), 'lit': self.lit}
            if proc.returncode != 0:
                err = (proc.stderr or proc.stdout or f'shortcuts exited {proc.returncode}').strip()
                self.last_error = err
                return {'ok': False, 'error': err, 'lit': self.lit}
            self.lit = bool(on)
            self.last_reason = reason
            self.last_error = ''
            return {'ok': True, 'backend': 'shortcuts', 'lit': self.lit, 'shortcut': target, 'reason': reason}

        with self._lock:
            hc_cli = self._homeclaw_cli
        if hc_cli and self.accessory:
            val = 'true' if on else 'false'
            try:
                proc = subprocess.run(
                    [hc_cli, 'set', self.accessory, 'power', val, '--json'],
                    capture_output=True,
                    text=True,
                    timeout=10.0,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                self.last_error = str(exc)
                return {'ok': False, 'backend': 'homeclaw', 'error': str(exc), 'lit': self.lit}
            if proc.returncode != 0:
                err = (proc.stderr or proc.stdout or f'homeclaw-cli exited {proc.returncode}').strip()
                self.last_error = err
                self.probe_shortcuts(force=True)
                return {'ok': False, 'backend': 'homeclaw', 'accessory': self.accessory, 'error': err, 'lit': self.lit}
            self.lit = bool(on)
            self.last_reason = reason
            self.last_error = ''
            return {'ok': True, 'backend': 'homeclaw', 'accessory': self.accessory, 'lit': self.lit, 'reason': reason}

        return {
            'ok': False,
            'error': 'shortcuts_not_installed',
            'needed': [self.on_name, self.off_name],
            'lit': self.lit,
        }

    def status(self, *, enabled: bool = False) -> dict:
        sc = self.probe_shortcuts()
        with self._lock:
            hc_cli = bool(self._homeclaw_cli)
            hc_reach = bool(self._homeclaw_reachable)
        backend = 'shortcuts' if sc else ('homeclaw' if hc_cli else 'none')
        ready = bool(sc or (hc_cli and hc_reach))
        return {
            'enabled': bool(enabled),
            'backend': backend,
            'ready': ready,
            'shortcuts_installed': sc,
            'homeclaw_available': hc_cli,
            'homeclaw_reachable': hc_reach,
            'accessory': self.accessory,
            'lit': bool(self.lit),
            'on_shortcut': self.on_name,
            'off_shortcut': self.off_name,
            'last_reason': self.last_reason,
            'last_error': self.last_error,
        }


class Screen:
    def __init__(self, bridge, actions: shell.Actions, config: dict, port: int = 0):
        self.bridge, self.actions, self.config = bridge, actions, config
        self._identity_name_cache: tuple[float, str] = (0.0, str(config.get('name') or 'Jaeger'))
        self.native_token = _issue_native_token()
        self.cancel_scope = live_turn.CancelScope()
        self.smart_turn = live_turn.SmartTurnEndpointer()
        self.live_metrics = live_turn.LiveMultimodalMetrics()
        self._webui_enabled = True
        _saved = shell.load()
        self._deck_wallpaper_mode = str(_saved.get('deck_wallpaper_mode') or 'auto').strip().lower()
        if self._deck_wallpaper_mode not in ('auto', 'on', 'off'):
            self._deck_wallpaper_mode = 'auto'
        self._screen_input_enabled = bool(_saved.get('screen_input_enabled', False))
        self._quiet_start_override = _saved.get('quiet_start_hour')
        self._quiet_end_override = _saved.get('quiet_end_hour')
        self._autonomy_cache: tuple[float, dict] = (0.0, {})
        self._audio_out_cache: tuple[float, dict] = (0.0, {})
        self.headlights = HeadlightsController()
        self.native_deck = None
        if sys.platform == 'darwin' and not os.environ.get('JAEGER_DISABLE_NATIVE_DECK'):
            try:
                from jaeger_hardware import NativeStreamDeckController
                self.native_deck = NativeStreamDeckController(
                    state_provider=self.deck_state,
                    action_handler=self.deck_action,
                    settings_path=shell.STATE / 'streamdeck.json',
                    default_wallpaper=shell.STATE / 'deck-wallpaper.png',
                )
            except Exception:  # noqa: BLE001
                self.native_deck = None
        self.host_duplex = host_duplex.HostFullDuplexController(self)
        from .watch_live import LivePlaybackWatch
        self.watch_live = LivePlaybackWatch(self)
        self.pending: dict | None = None   # NotificationDestination's one-slot mailbox
        self.http = _NexusHTTPServer(('127.0.0.1', port), self._handler())

    @property
    def url(self):
        return f'http://127.0.0.1:{self.http.server_port}/'

    def start(self):
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        if self.native_deck is not None and not os.environ.get('PYTEST_CURRENT_TEST'):
            try:
                self.native_deck.start()
            except Exception:  # noqa: BLE001
                pass
        return self

    def stop(self):
        if self.native_deck is not None:
            try:
                self.native_deck.stop()
            except Exception:  # noqa: BLE001
                pass
        self.watch_live.stop()
        try:
            self.host_duplex.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            if self.headlights.lit:
                self.headlights.set_power(False, reason='app_quit')
        except Exception:  # noqa: BLE001
            pass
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
        part = lambda k: (lambda r: f"{r.get('module') or ''} · {r.get('model')} ({r.get('compute')})" if r else None)((v.report or {}).get(k) if v else None)
        return {'ready': bool(b.ready), 'brain': f"Jaeger Gateway{f' · {model}' if model else ''}" if b.ready else 'Connecting to the Gateway…',
                'voice': part('voice') or (v.why if v else None), 'hearing': part('hearing') or 'Gateway /v1/droid/transcribe',
                'why': b.why, 'session': b.session}

    def voice_engines(self) -> dict:
        v = self.bridge.voice
        saved = shell.load()
        if v is None:
            return {'ok': False, 'ready': False, 'why': 'Voice worker disabled', 'saved': saved, 'engines': []}
        if not v.ready:
            return {'ok': False, 'ready': False, 'why': v.why, 'saved': saved, 'engines': []}
        res = v.engines()
        voice_rep = res.get('voice') or {}
        return {'ok': True, 'ready': True, 'saved': saved, **voice_rep}

    def set_voice_engine(self, engine: str, *, voice: str | None = None, instruct: str | None = None, ref_audio: str | None = None, test_phrase: str = '') -> dict:
        v = self.bridge.voice
        if v is None or not v.ready:
            raise RuntimeError(v.why if v else 'Voice worker is not running.')
        res = v.set_engine(engine, voice=voice, instruct=instruct, ref_audio=ref_audio)
        rep = res.get('voice') or {}
        chosen_engine = str(rep.get('engine') or engine)
        chosen_voice = str(rep.get('voice') or voice or 'default')
        chosen_instruct = str(rep.get('instruct') or instruct or '')
        shell.save(voice_engine=chosen_engine, voice_id=chosen_voice, voice_instruct=chosen_instruct)
        try:
            self.bridge.gw.call('PUT', '/v1/identity', {'voice_engine': chosen_engine, 'voice_id': chosen_voice}, timeout=2.0)
        except Exception:  # noqa: BLE001
            pass
        sample = None
        if test_phrase:
            if self.host_duplex.running:
                sample = self.host_duplex.speak_direct(test_phrase)
            else:
                sample = self.speak(test_phrase, voice=chosen_voice)
        return {'ok': True, 'voice': rep, 'ms': res.get('ms'), 'sample': sample}

    def active_voice_id(self) -> str:
        saved_v = str(shell.load().get('voice_id') or '').strip()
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
        if saved_v:
            return saved_v
        f = next((f for f in self.config.get('faces', []) if f.get('id') == cid), None)
        return str((f or {}).get('voice') or 'default')

    def speak(self, text: str, voice: str | None = None, generation: int | None = None, engine: str | None = None, instruct: str | None = None) -> dict:
        if self.cancel_scope.is_stale(generation):
            self.cancel_scope.note_stale_drop()
            self.live_metrics.record('stale_speech_dropped', stage='pre_tts', generation=generation)
            return {'ok': True, 'cancelled': True, 'rate': 24000, 'pcm': '', 'ms': 0, 'generation': self.cancel_scope.generation}
        v = self.bridge.voice
        if v is None:
            raise RuntimeError('Local neural voice worker is not enabled.')
        if not v.ready:
            raise RuntimeError(v.why or 'Local neural voice is warming up — try again in a few seconds.')
        chosen = (voice or '').strip() or self.active_voice_id()
        res = v.say(text, voice=chosen, engine=engine, instruct=instruct)
        if self.cancel_scope.is_stale(generation):
            self.cancel_scope.note_stale_drop()
            self.live_metrics.record('stale_speech_dropped', stage='post_tts', generation=generation)
            return {'ok': True, 'cancelled': True, 'rate': 24000, 'pcm': '', 'ms': 0, 'generation': self.cancel_scope.generation}
        ms = res.get('ms')
        self.live_metrics.record('tts_ready', tts_first_audio_ms=ms, chars=len(text), engine=res.get('engine'))
        return {
            'ok': True,
            'cancelled': False,
            'rate': res['rate'],
            'pcm': res['pcm'],
            'engine': res.get('engine'),
            'voice': res.get('voice', chosen),
            'ms': ms,
            'generation': self.cancel_scope.generation,
        }

    def transcribe(self, pcm_b64: str) -> str:
        """Hearing: voice worker Whisper when available, cleanly falling back to Gateway /v1/droid/transcribe."""
        import time as _time
        t0 = _time.monotonic()
        v = self.bridge.voice
        if v is not None and v.ready and (v.report or {}).get('hearing'):
            try:
                text = v.hear(pcm_b64).strip()
                self.live_metrics.record('stt_done', stt_ms=round((_time.monotonic() - t0) * 1000.0, 1), backend='voice_worker')
                return text
            except RuntimeError:
                pass  # Fall through cleanly when voice_worker only runs Kokoro TTS
        gw = self.bridge.gw
        req = gw._req('POST', '/v1/droid/transcribe?speaker_gate=0')
        req.data = wav(base64.b64decode(pcm_b64))
        req.add_header('Content-Type', 'audio/wav')
        try:
            with urllib.request.urlopen(req, timeout=60) as r:  # noqa: S310 (loopback)
                payload = json.loads(r.read() or b'{}')
                text = str(payload.get('transcript') or '').strip()
                self.live_metrics.record(
                    'stt_done',
                    stt_ms=round((_time.monotonic() - t0) * 1000.0, 1),
                    backend='gateway_whisper',
                    notice=str(payload.get('notice') or ''),
                )
                return text
        except urllib.error.HTTPError as e:
            raise RuntimeError((json.loads(e.read() or b'{}') or {}).get('error') or f'hearing failed ({e.code})') from e

    def _enrich_modules_snapshot(self, raw: Any) -> dict:
        data = dict(raw) if isinstance(raw, dict) else {'ok': False, 'preset': 'assistant', 'presets': [], 'modules': {}}
        mods = data.get('modules') if isinstance(data.get('modules'), dict) else {}
        enriched: dict = {}
        for k, v in mods.items():
            enriched[k] = dict(v) if isinstance(v, dict) else {'id': k, 'enabled': bool(v)}
        duplex_st = self.host_duplex.status()
        duplex_audio = duplex_st.get('audio') if isinstance(duplex_st.get('audio'), dict) else {}
        if 'voice_duplex' in enriched:
            enriched['voice_duplex']['available'] = bool(duplex_audio.get('available', True))
            enriched['voice_duplex']['running'] = bool(self.host_duplex.running)
        watch_st = self.watch_live.status()
        if 'watch_with_me' in enriched:
            enriched['watch_with_me']['running'] = bool(watch_st.get('running'))
        if 'webui_surface' in enriched:
            enriched['webui_surface']['available'] = True
            enriched['webui_surface']['running'] = bool(self._webui_enabled or len(self.bridge.subs) > 0)
        if 'stream_deck' in enriched:
            enriched['stream_deck']['available'] = True
            enriched['stream_deck']['running'] = bool(enriched['stream_deck'].get('enabled', True))
        if 'menubar_app' in enriched:
            enriched['menubar_app']['available'] = True
        if 'headlights' in enriched:
            hl_st = self.headlights.status(enabled=bool(enriched['headlights'].get('enabled', False)))
            enriched['headlights']['available'] = bool(hl_st.get('ready'))
            enriched['headlights']['running'] = bool(hl_st.get('lit'))
            if not hl_st.get('ready'):
                enriched['headlights']['reason'] = (
                    'plug_unreachable' if hl_st.get('homeclaw_available') else 'shortcuts_not_installed'
                )
        data['modules'] = enriched
        return data

    def get_modules(self) -> dict:
        code, data = self.bridge.gw.call('GET', '/v1/system/modules', timeout=2.0)
        if code != 200 or not isinstance(data, dict):
            return {'ok': False, 'error': 'Gateway modules unavailable', 'preset': 'assistant', 'presets': [], 'modules': {}}
        return self._enrich_modules_snapshot(data)

    def _is_module_enabled(self, module_id: str, *, default: bool = True) -> bool:
        snap = self.get_modules()
        if not snap.get('ok'):
            return default
        entry = (snap.get('modules') or {}).get(module_id)
        if isinstance(entry, dict) and 'enabled' in entry:
            return bool(entry['enabled'])
        return default

    def set_modules(self, payload: dict) -> dict:
        code, data = self.bridge.gw.call('POST', '/v1/system/modules', payload, timeout=8.0)
        if code != 200 or not isinstance(data, dict):
            err = data.get('error') if isinstance(data, dict) else f'HTTP {code}'
            return {'ok': False, 'error': str(err or 'Failed to update modules')}
        changed = data.get('changed') if isinstance(data.get('changed'), dict) else {}
        local_effects: dict = {}
        if 'voice_duplex' in changed:
            try:
                if changed['voice_duplex']:
                    if not self.host_duplex.running:
                        local_effects['voice_duplex'] = self.host_duplex.start()
                else:
                    if self.host_duplex.running:
                        local_effects['voice_duplex'] = self.host_duplex.stop()
            except Exception as exc:  # noqa: BLE001
                local_effects['voice_duplex'] = {'ok': False, 'error': str(exc)}
        if 'watch_with_me' in changed and not changed['watch_with_me']:
            try:
                local_effects['watch_with_me'] = self.watch_live.stop()
            except Exception as exc:  # noqa: BLE001
                local_effects['watch_with_me'] = {'ok': False, 'error': str(exc)}
        if 'webui_surface' in changed:
            self._webui_enabled = bool(changed['webui_surface'])
            local_effects['webui_surface'] = {'ok': True, 'webui_live': self._webui_enabled}
        if 'headlights' in changed and not changed['headlights'] and self.headlights.lit:
            local_effects['headlights'] = self.headlights.set_power(False, reason='module_disabled')
        out = self._enrich_modules_snapshot(data)
        out['local_effects'] = local_effects
        return out

    def deck_state(self) -> dict:
        """Rich live state snapshot for Elgato Stream Deck physical Droid interface (loopback)."""
        _, droid = self.bridge.gw.call('GET', '/v1/droid/status', timeout=1.5)
        _, watch = self.bridge.gw.call('GET', '/v1/watch/status', timeout=1.5)
        _, lv = self.bridge.gw.call('GET', '/v1/droid/live-vision', timeout=1.5)
        _, det = self.bridge.gw.call('GET', '/v1/droid/detections', timeout=1.0)
        _, sysm = self.bridge.gw.call('GET', '/v1/system/monitor', timeout=1.5)
        _, ident = self.bridge.gw.call('GET', '/v1/identity', timeout=1.5)
        _, mods_raw = self.bridge.gw.call('GET', '/v1/system/modules', timeout=1.0)
        _, gw_health = self.bridge.gw.call('GET', '/health', timeout=1.0)
        routing_d = (gw_health.get('routing') if isinstance(gw_health, dict) and isinstance(gw_health.get('routing'), dict) else {})
        q_start = int(self._quiet_start_override if self._quiet_start_override is not None else routing_d.get('quiet_start_hour', 22))
        q_end = int(self._quiet_end_override if self._quiet_end_override is not None else routing_d.get('quiet_end_hour', 6))
        from datetime import datetime as _dt
        cur_hour = _dt.now().hour
        if q_start > q_end:
            quiet_hours = (cur_hour >= q_start) or (cur_hour < q_end)
        elif q_start < q_end:
            quiet_hours = q_start <= cur_hour < q_end
        else:
            quiet_hours = False
        gw_online = bool(self.bridge.ready or (isinstance(gw_health, dict) and gw_health.get('ok')))
        if self._deck_wallpaper_mode == 'on':
            wallpaper_visible = True
        elif self._deck_wallpaper_mode == 'off':
            wallpaper_visible = False
        else:
            wallpaper_visible = bool(gw_online and not quiet_hours)
        mods_snap = self._enrich_modules_snapshot(mods_raw) if isinstance(mods_raw, dict) and mods_raw.get('ok') else {}
        mods_map = mods_snap.get('modules') if isinstance(mods_snap.get('modules'), dict) else {}
        preset = str(mods_snap.get('preset') or 'assistant')
        stream_deck_enabled = bool((mods_map.get('stream_deck') or {}).get('enabled', True))

        droid_d = droid if isinstance(droid, dict) else {}
        pose = droid_d.get('pose') if isinstance(droid_d.get('pose'), dict) else {}
        watch_d = watch if isinstance(watch, dict) else {}
        streams = watch_d.get('audio_streams') if isinstance(watch_d.get('audio_streams'), dict) else {}
        lv_status = (lv.get('status') if isinstance(lv, dict) else {}) or {}
        det_d = det if isinstance(det, dict) else {}
        cur_sys = (sysm.get('current') if isinstance(sysm, dict) else {}) or {}
        act_sys = (sysm.get('agent_activity') if isinstance(sysm, dict) else {}) or {}
        id_obj = (ident.get('identity') if isinstance(ident, dict) and isinstance(ident.get('identity'), dict) else ident) if isinstance(ident, dict) else {}

        cam_awake = bool(droid_d.get('awake'))
        duplex_st = self.host_duplex.status()
        duplex_audio = duplex_st.get('audio') if isinstance(duplex_st.get('audio'), dict) else {}
        duplex_running = bool(self.host_duplex.running)
        duplex_aec = bool(duplex_audio.get('voice_processing_aec'))
        live_vision_running = bool(lv_status.get('running'))
        objects_count = len(det_d.get('objects') or []) + len(det_d.get('semantic_objects') or [])
        faces_count = len(det_d.get('faces') or [])
        watch_st = self.watch_live.status()
        webui_clients = len(self.bridge.subs)
        webui_live = bool(self._webui_enabled or webui_clients > 0)
        droid_awake = bool(cam_awake or duplex_running or live_vision_running)

        resources = {
            'ram_used_gb': round(float(cur_sys.get('ram_used_gb') or 0.0), 1),
            'ram_total_gb': round(float(cur_sys.get('ram_total_gb') or 32.0), 0),
            'ram_pct': round(float(cur_sys.get('ram_used_pct') or 0.0), 0),
            'gpu_pct': round(float(cur_sys.get('gpu_utilization_pct') or 0.0), 0),
            'cpu_pct': round(float(cur_sys.get('cpu_pct') or 0.0), 0),
            'pressure_level': str(cur_sys.get('pressure_level') or 'nominal'),
            'active_model': str(act_sys.get('active_model') or ''),
            'thinking': bool(act_sys.get('thinking')),
        }
        estop_now = bool(
            droid_d.get('estop_active')
            or (droid_d.get('estop_latched') and droid_d.get('estop_reason') != 'privacy_shutter')
        )
        eyes_mode = 'tracking' if (cam_awake and bool(pose.get('tracking'))) else ('fixed' if cam_awake else 'parked')
        active_senses = sum([
            1 if duplex_running else 0,
            1 if cam_awake else 0,
            1 if live_vision_running else 0,
            1 if self._screen_input_enabled else 0,
            1 if bool(watch_st.get('running')) else 0,
        ])
        autonomy_snap, approvals_snap = self._autonomy_and_approvals_snapshot(
            awake=bool(droid_awake),
            estop=estop_now,
            active_senses=active_senses,
        )
        audio_out_snap = self._audio_output_snapshot()
        return {
            'ok': True,
            'session': self.bridge.session,
            'ready': bool(self.bridge.ready),
            'ai_name': str(id_obj.get('ai_name') or 'Jaeger').strip() or 'Jaeger',
            'unit_id': str(id_obj.get('unit_id') or '').strip(),
            'droid_awake': droid_awake,
            'camera_awake': cam_awake,
            'camera_sleeping': bool(droid_d.get('sleeping')),
            'tracking': bool(pose.get('tracking')),
            'eyes_mode': eyes_mode,
            'live_vision_running': live_vision_running,
            'screen_input_enabled': bool(self._screen_input_enabled),
            'webui_live': webui_live,
            'webui_clients': webui_clients,
            'camera_privacy_parked': bool(droid_d.get('estop_latched') and droid_d.get('estop_reason') == 'privacy_shutter'),
            'estop_latched': estop_now,
            'pose': pose,
            'watch_media_segments': int(streams.get('media_segments_buffered') or 0),
            'watch_live': watch_st,
            'room_bleed_suppressed': int(streams.get('room_bleed_suppressed') or 0),
            'host_duplex_running': duplex_running,
            'host_duplex_aec': duplex_aec,
            'vad_state': str(duplex_audio.get('vad_state') or 'off'),
            'mic_rms': round(float(duplex_audio.get('last_rms') or 0.0), 4),
            'speaking': bool(duplex_audio.get('playing')),
            'objects_count': objects_count,
            'faces_count': faces_count,
            'resources': resources,
            'autonomy': autonomy_snap,
            'approvals': approvals_snap,
            'audio_output': audio_out_snap,
            'inputs': {
                'webui': {'live': webui_live, 'clients': webui_clients},
                'camera': {'live': cam_awake, 'tracking': bool(pose.get('tracking'))},
                'eyes': {'live': cam_awake, 'tracking': bool(pose.get('tracking')), 'mode': eyes_mode},
                'mic': {'live': duplex_running, 'aec': duplex_aec},
                'live_vision': {'live': live_vision_running},
                'screen': {'live': bool(self._screen_input_enabled)},
                'watch_audio': {'live': bool(watch_st.get('running'))},
            },
            'preset': preset,
            'modules': mods_map,
            'stream_deck_enabled': stream_deck_enabled,
            'quiet_hours': quiet_hours,
            'quiet_window': {'start_hour': q_start, 'end_hour': q_end},
            'deck_wallpaper_mode': self._deck_wallpaper_mode,
            'deck_wallpaper_visible': wallpaper_visible,
            'native_deck': self.native_deck.status() if self.native_deck is not None else {'owner': 'none'},
            'headlights': self.headlights.status(enabled=bool((mods_map.get('headlights') or {}).get('enabled', False))),
            'cancel_generation': self.cancel_scope.generation,
        }

    def _autonomy_and_approvals_snapshot(self, *, awake: bool, estop: bool, active_senses: int, force: bool = False) -> tuple[dict, dict]:
        now = time.monotonic()
        cached_ts, cached = self._autonomy_cache
        if not force and cached and (now - cached_ts) < 2.0:
            raw = cached
        else:
            _, cog = self.bridge.gw.call('GET', '/v1/cognition/state', timeout=1.2)
            _, ap = self.bridge.gw.call('GET', '/v1/approvals', timeout=1.2)
            raw = {
                'cog': cog if isinstance(cog, dict) else {},
                'ap': ap if isinstance(ap, dict) else {},
            }
            self._autonomy_cache = (now, raw)

        cog = raw.get('cog') or {}
        ap_raw = raw.get('ap') or {}
        approvals_list = ap_raw.get('approvals') if isinstance(ap_raw.get('approvals'), list) else []
        pending_items = [
            {
                'id': str(item.get('approval_id') or item.get('id') or ''),
                'tool_name': str(item.get('tool_name') or 'action'),
                'prompt': str(item.get('prompt') or '')[:140],
            }
            for item in approvals_list[:8]
            if isinstance(item, dict)
        ]

        res = cog.get('resources') if isinstance(cog.get('resources'), dict) else {}
        auto_st = cog.get('autonomy') if isinstance(cog.get('autonomy'), dict) else {}
        auto_cfg = auto_st.get('config') if isinstance(auto_st.get('config'), dict) else {}
        mind = cog.get('mind') if isinstance(cog.get('mind'), dict) else {}

        idle_enabled = bool(res.get('idle_life_enabled', False))
        init_enabled = bool(auto_cfg.get('enabled', False))
        goal_mode = str(auto_cfg.get('auto_goal_mode') or ('off' if not init_enabled else 'balanced')).strip().lower()
        mind_mode = str(mind.get('mode') or ('estop' if estop else ('serving_owner' if awake else 'observing')))

        if estop:
            level, base_score, label = 0, 0, 'E-STOP'
        elif not awake and not idle_enabled:
            level, base_score, label = 0, 0, 'STANDBY'
        elif idle_enabled:
            level, base_score, label = 4, 82, 'IDLE'
        elif init_enabled and goal_mode in ('balanced', 'proactive'):
            level, base_score, label = 3, 60 if goal_mode == 'balanced' else 70, 'COPILOT'
        elif init_enabled and goal_mode == 'conservative':
            level, base_score, label = 2, 38, 'ASSIST'
        else:
            level, base_score, label = 1, 16, 'PASSIVE'

        sense_bonus = 0 if (estop or level == 0) else min(18, active_senses * 3 + (3 if active_senses >= 3 else 0))
        score = max(0, min(100, base_score + sense_bonus))

        autonomy_snap = {
            'score': score,
            'level': level,
            'label': label,
            'auto_goal_mode': goal_mode,
            'initiative_enabled': init_enabled,
            'idle_life_enabled': idle_enabled,
            'mind_mode': mind_mode,
            'active_senses': active_senses,
        }
        approvals_snap = {
            'pending_count': len(approvals_list),
            'items': pending_items,
        }
        return autonomy_snap, approvals_snap

    def _audio_output_snapshot(self, *, force: bool = False) -> dict:
        now = time.monotonic()
        cached_ts, cached = self._audio_out_cache
        if not force and cached and (now - cached_ts) < 3.0:
            return cached
        snap: dict = {
            'ok': False,
            'default_id': None,
            'default_name': '',
            'is_internal': False,
            'short_label': 'MONITOR',
            'outputs': [],
        }
        try:
            from jaeger_droid import find_internal_speaker_device, list_coreaudio_devices
            info = list_coreaudio_devices()
            outputs = [d for d in (info.get('devices') or []) if isinstance(d, dict) and d.get('has_output')]
            def_id = info.get('default_output')
            cur = next((d for d in outputs if d.get('id') == def_id), None)
            internal = find_internal_speaker_device(info)
            is_internal = bool(cur and internal and cur.get('id') == internal.get('id'))
            name = str((cur or {}).get('name') or '')
            short = 'MAC SPK' if is_internal else ('LG DISP' if 'lg' in name.lower() else ('JUMP' if 'jump' in name.lower() else 'MONITOR'))
            snap = {
                'ok': bool(info.get('ok')),
                'default_id': def_id,
                'default_name': name,
                'is_internal': is_internal,
                'short_label': short,
                'internal_id': internal.get('id') if isinstance(internal, dict) else None,
                'outputs': [
                    {
                        'id': d.get('id'),
                        'name': d.get('name'),
                        'transport': d.get('transport'),
                        'is_virtual': bool(d.get('is_virtual')),
                        'is_default': d.get('id') == def_id,
                    }
                    for d in outputs
                ],
            }
        except Exception:  # noqa: BLE001
            pass
        self._audio_out_cache = (now, snap)
        return snap

    def _wallpapers_dir(self) -> Path:
        d = shell.STATE / 'deck-wallpapers'
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _safe_wallpaper_name(self, raw_name: str) -> str:
        base = Path(str(raw_name or 'wallpaper.png')).name
        cleaned = ''.join(ch if (ch.isalnum() or ch in '._-') else '_' for ch in base).strip('._')
        if not cleaned:
            cleaned = f'wallpaper_{int(time.time())}.png'
        ext = Path(cleaned).suffix.lower()
        if ext not in ('.png', '.jpg', '.jpeg', '.webp'):
            cleaned = Path(cleaned).stem + '.png'
        return cleaned[:80]

    def list_wallpapers(self) -> dict:
        wdir = self._wallpapers_dir()
        nd = self.native_deck.status() if self.native_deck is not None else {}
        nd_s = nd.get('settings') if isinstance(nd.get('settings'), dict) else {}
        active_path = str(nd_s.get('wallpaper_path') or '')
        gallery_set = set(nd_s.get('wallpaper_gallery') or [])
        items: list[dict] = []
        seen_paths: set[str] = set()
        legacy = shell.STATE / 'deck-wallpaper.png'
        candidates: list[tuple[str, Path, bool]] = []
        if legacy.is_file():
            candidates.append(('deck-wallpaper.png', legacy, True))
        for p in sorted(wdir.iterdir(), key=lambda x: x.stat().st_mtime if x.is_file() else 0, reverse=True):
            if p.is_file() and p.suffix.lower() in ('.png', '.jpg', '.jpeg', '.webp'):
                candidates.append((p.name, p, False))
        active_resolved = str(Path(active_path).expanduser().resolve()) if active_path and Path(active_path).expanduser().exists() else ''
        for name, p, is_legacy in candidates:
            sp = str(p.resolve())
            if sp in seen_paths:
                continue
            seen_paths.add(sp)
            items.append({
                'name': name,
                'path': str(p),
                'size_bytes': p.stat().st_size,
                'url': f'/deck/wallpaper-file/{name}',
                'active': (str(p) == active_path or (bool(active_resolved) and sp == active_resolved)),
                'in_gallery': (str(p) in gallery_set),
                'legacy': is_legacy,
            })
        return {
            'ok': True,
            'wallpapers': items,
            'active_path': active_path,
            'gallery': list(nd_s.get('wallpaper_gallery') or []),
            'standby_mode': str(nd_s.get('standby_mode') or 'photo'),
            'slideshow_interval_s': int(nd_s.get('slideshow_interval_s') or 300),
        }

    def upload_wallpaper(self, body: dict) -> dict:
        from PIL import Image

        raw_b64 = str(body.get('data_base64') or '').strip()
        if ',' in raw_b64 and raw_b64.startswith('data:'):
            raw_b64 = raw_b64.split(',', 1)[1]
        if not raw_b64:
            return {'ok': False, 'error': 'data_base64 is required'}
        try:
            raw = base64.b64decode(raw_b64, validate=False)
        except Exception as exc:  # noqa: BLE001
            return {'ok': False, 'error': f'Invalid base64 image: {exc}'}
        if len(raw) > 15 * 1024 * 1024:
            return {'ok': False, 'error': 'Image exceeds 15 MB limit'}
        try:
            with Image.open(io.BytesIO(raw)) as im:
                im.verify()
        except Exception as exc:  # noqa: BLE001
            return {'ok': False, 'error': f'Unsupported or corrupt image: {exc}'}

        wdir = self._wallpapers_dir()
        safe_name = self._safe_wallpaper_name(str(body.get('filename') or 'wallpaper.png'))
        if safe_name == 'deck-wallpaper.png':
            safe_name = f'custom_{int(time.time())}.png'
        dest = (wdir / safe_name).resolve()
        if wdir.resolve() not in dest.parents:
            return {'ok': False, 'error': 'Invalid filename'}
        if dest.exists():
            dest = (wdir / f'{dest.stem}_{int(time.time())}{dest.suffix}').resolve()
        dest.write_bytes(raw)

        if self.native_deck is not None:
            nd_s = (self.native_deck.status().get('settings') or {})
            gallery = list(nd_s.get('wallpaper_gallery') or [])
            cur_wp = str(nd_s.get('wallpaper_path') or '').strip()
            if cur_wp and Path(cur_wp).expanduser().is_file() and cur_wp not in gallery:
                gallery.append(cur_wp)
            if str(dest) not in gallery:
                gallery.append(str(dest))
            updates: dict = {'wallpaper_gallery': gallery}
            if body.get('set_active', True):
                updates['wallpaper_path'] = str(dest)
            self.native_deck.invalidate_wallpaper_cache(str(dest))
            self.native_deck.update_settings(**updates)
        return {'ok': True, 'name': dest.name, 'path': str(dest), 'url': f'/deck/wallpaper-file/{dest.name}', **self.list_wallpapers()}

    def delete_wallpaper(self, name: str) -> dict:
        clean = Path(str(name or '')).name
        if not clean or clean in ('.', '..') or clean == 'deck-wallpaper.png':
            return {'ok': False, 'error': 'Cannot delete default or invalid wallpaper name'}
        wdir = self._wallpapers_dir().resolve()
        target = (wdir / clean).resolve()
        if wdir not in target.parents or not target.is_file():
            return {'ok': False, 'error': 'Wallpaper not found'}
        t_str = str(target)
        target.unlink()
        if self.native_deck is not None:
            nd_s = (self.native_deck.status().get('settings') or {})
            gallery = [p for p in (nd_s.get('wallpaper_gallery') or []) if p != t_str]
            updates: dict = {'wallpaper_gallery': gallery}
            if str(nd_s.get('wallpaper_path') or '') == t_str:
                fallback = gallery[0] if gallery else (str(shell.STATE / 'deck-wallpaper.png') if (shell.STATE / 'deck-wallpaper.png').is_file() else '')
                updates['wallpaper_path'] = fallback
            self.native_deck.invalidate_wallpaper_cache(t_str)
            self.native_deck.update_settings(**updates)
        return {'ok': True, 'deleted': clean, **self.list_wallpapers()}

    def resolve_wallpaper_file(self, name: str) -> Path | None:
        clean = Path(str(name or '')).name
        if not clean or clean in ('.', '..'):
            return None
        if clean == 'deck-wallpaper.png':
            legacy = (shell.STATE / 'deck-wallpaper.png').resolve()
            return legacy if legacy.is_file() else None
        wdir = self._wallpapers_dir().resolve()
        target = (wdir / clean).resolve()
        if wdir in target.parents and target.is_file() and target.suffix.lower() in ('.png', '.jpg', '.jpeg', '.webp'):
            return target
        return None

    def deck_action(self, action: str, args: dict | None = None) -> dict:
        """Execute a quick physical Stream Deck button action against the active Jaeger session & gimbal."""
        act = (action or '').strip().lower()
        params = args if isinstance(args, dict) else {}
        if act not in ('estop.toggle', 'estop', 'system.status', 'droid.sysmon'):
            if not self._is_module_enabled('stream_deck', default=True):
                return {'ok': False, 'error': 'stream_deck_disabled', 'action': act}
        if act in ('mode.cycle', 'preset.cycle'):
            res = self.set_modules({'cycle_preset': True})
            return {**res, 'action': 'mode.cycle'}
        if act == 'preset.apply':
            res = self.set_modules({'preset': str(params.get('preset') or 'assistant')})
            return {**res, 'action': 'preset.apply'}
        if act in ('module.toggle', 'module.set'):
            mod = str(params.get('module') or '').strip()
            body: dict = {'module': mod}
            if 'enabled' in params:
                body['enabled'] = bool(params['enabled'])
            res = self.set_modules(body)
            return {**res, 'action': act}
        if act in ('voice.interrupt', 'interrupt', 'stop'):
            if self.host_duplex.running:
                return self.host_duplex.interrupt()
            new_gen = self.cancel_scope.cancel()
            self.live_metrics.record('barge_in', generation=new_gen, trigger='stream_deck')
            res = self.bridge.send({'op': 'interrupt'})
            return {'ok': True, 'action': 'voice.interrupt', 'generation': new_gen, 'bridge': res}
        if act in ('duplex.toggle', 'host_duplex.toggle'):
            return self.host_duplex.toggle()
        if act in ('duplex.start', 'host_duplex.start'):
            return self.host_duplex.start()
        if act in ('duplex.stop', 'host_duplex.stop'):
            return self.host_duplex.stop()
        if act in ('droid.look_now', 'look', 'what_holding'):
            prompt = str(params.get('prompt') or 'What am I holding right now? Check your camera.').strip()
            res = self.bridge.send({'op': 'text', 'text': prompt})
            return {'ok': True, 'action': 'droid.look_now', 'prompt': prompt, 'bridge': res}
        if act in ('autonomy.cycle', 'autonomy.set'):
            st = self.deck_state()
            cur_lvl = int((st.get('autonomy') or {}).get('level') or 1)
            if act == 'autonomy.set' and 'level' in params:
                target_lvl = max(1, min(4, int(params['level'])))
            else:
                target_lvl = (cur_lvl % 4) + 1
            level_map = {
                1: {'idle': False, 'enabled': False, 'auto_goal_mode': 'off', 'label': 'PASSIVE'},
                2: {'idle': False, 'enabled': True, 'auto_goal_mode': 'conservative', 'label': 'ASSIST'},
                3: {'idle': False, 'enabled': True, 'auto_goal_mode': 'balanced', 'label': 'COPILOT'},
                4: {'idle': True, 'enabled': True, 'auto_goal_mode': 'proactive', 'label': 'IDLE'},
            }
            cfg = level_map[target_lvl]
            c1, d1 = self.bridge.gw.call('POST', '/v1/system/idle-life', {'enabled': cfg['idle']}, timeout=4.0)
            c2, d2 = self.bridge.gw.call('POST', '/v1/cognition/autonomy', {'enabled': cfg['enabled'], 'auto_goal_mode': cfg['auto_goal_mode']}, timeout=4.0)
            self._autonomy_cache = (0.0, {})
            auto_snap, ap_snap = self._autonomy_and_approvals_snapshot(
                awake=bool(st.get('droid_awake')),
                estop=bool(st.get('estop_latched')),
                active_senses=int((st.get('autonomy') or {}).get('active_senses') or 0),
                force=True,
            )
            return {'ok': (c1 == 200 or c2 == 200), 'action': act, 'level': target_lvl, 'label': cfg['label'], 'autonomy': auto_snap, 'approvals': ap_snap, 'idle_res': d1, 'cog_res': d2}
        if act in ('approvals.approve_next', 'approvals.deny_next'):
            decision = 'deny' if act == 'approvals.deny_next' else 'approve'
            _, ap = self.bridge.gw.call('GET', '/v1/approvals', timeout=2.0)
            items = ap.get('approvals') if isinstance(ap, dict) and isinstance(ap.get('approvals'), list) else []
            if not items:
                return {'ok': True, 'action': act, 'resolved': False, 'pending_count': 0}
            first = items[0] if isinstance(items[0], dict) else {}
            aid = str(first.get('approval_id') or first.get('id') or '').strip()
            if not aid:
                return {'ok': False, 'action': act, 'error': 'approval_id missing'}
            code, data = self.bridge.gw.call('POST', f'/v1/approvals/{aid}/resolve', {'decision': decision}, timeout=5.0)
            self._autonomy_cache = (0.0, {})
            return {'ok': code == 200, 'action': act, 'resolved': code == 200, 'approval_id': aid, 'decision': decision, 'result': data}
        if act in ('droid.eyes_cycle', 'droid.eyes_set'):
            st = self.deck_state()
            cur_mode = str(st.get('eyes_mode') or ('tracking' if (st.get('camera_awake') and st.get('tracking')) else ('fixed' if st.get('camera_awake') else 'parked')))
            if act == 'droid.eyes_set' and params.get('mode'):
                target_mode = str(params['mode']).strip().lower()
            else:
                order = ('parked', 'tracking', 'fixed')
                target_mode = order[(order.index(cur_mode) + 1) % len(order)] if cur_mode in order else 'tracking'
            if target_mode == 'tracking':
                c1, d1 = self.bridge.gw.call('POST', '/v1/droid/act', {'action': 'camera_on'}, timeout=6.0)
                c2, d2 = self.bridge.gw.call('POST', '/v1/droid/act', {'action': 'track_person', 'enabled': True}, timeout=6.0)
                return {'ok': c1 == 200 and c2 == 200, 'action': act, 'eyes_mode': 'tracking', 'camera': d1, 'track': d2}
            if target_mode == 'fixed':
                c1, d1 = self.bridge.gw.call('POST', '/v1/droid/act', {'action': 'camera_on'}, timeout=6.0)
                c2, d2 = self.bridge.gw.call('POST', '/v1/droid/act', {'action': 'track_person', 'enabled': False}, timeout=6.0)
                return {'ok': c1 == 200 and c2 == 200, 'action': act, 'eyes_mode': 'fixed', 'camera': d1, 'track': d2}
            c1, d1 = self.bridge.gw.call('POST', '/v1/droid/act', {'action': 'track_person', 'enabled': False}, timeout=6.0)
            c2, d2 = self.bridge.gw.call('POST', '/v1/droid/act', {'action': 'camera_off'}, timeout=6.0)
            return {'ok': c2 == 200, 'action': act, 'eyes_mode': 'parked', 'track': d1, 'camera': d2}
        if act in ('screen.toggle', 'screen.set'):
            if act == 'screen.set' and 'enabled' in params:
                self._screen_input_enabled = bool(params['enabled'])
            else:
                self._screen_input_enabled = not bool(self._screen_input_enabled)
            shell.save(screen_input_enabled=bool(self._screen_input_enabled))
            return {'ok': True, 'action': act, 'screen_input_enabled': bool(self._screen_input_enabled)}
        if act in ('audio.output_toggle', 'audio.output_set'):
            try:
                from jaeger_droid import find_internal_speaker_device, list_coreaudio_devices, set_default_coreaudio_output
                info = list_coreaudio_devices()
                outputs = [d for d in (info.get('devices') or []) if isinstance(d, dict) and d.get('has_output')]
                if act == 'audio.output_set' and params.get('device_id') is not None:
                    target_id = int(params['device_id'])
                else:
                    internal = find_internal_speaker_device(info)
                    int_id = internal.get('id') if isinstance(internal, dict) else None
                    cur_id = info.get('default_output')
                    physical_ext = [d for d in outputs if not d.get('is_virtual') and d.get('id') != int_id]
                    if cur_id == int_id:
                        pick = next((d for d in physical_ext if any(k in str(d.get('name') or '').lower() for k in ('display', 'monitor', 'lg', 'hdmi'))), None) or (physical_ext[0] if physical_ext else None)
                        target_id = int(pick['id']) if pick else (int(int_id) if int_id is not None else None)
                    else:
                        target_id = int(int_id) if int_id is not None else (int(physical_ext[0]['id']) if physical_ext else None)
                if target_id is None:
                    return {'ok': False, 'action': act, 'error': 'No alternate audio output device found'}
                res = set_default_coreaudio_output(target_id)
                ao = self._audio_output_snapshot(force=True)
                return {'ok': bool(res.get('ok')), 'action': act, 'result': res, 'audio_output': ao}
            except Exception as exc:  # noqa: BLE001
                return {'ok': False, 'action': act, 'error': str(exc)}
        if act in ('droid.camera_toggle', 'camera_toggle'):
            st = self.deck_state()
            target = 'camera_off' if st.get('camera_awake') else 'camera_on'
            code, data = self.bridge.gw.call('POST', '/v1/droid/act', {'action': target}, timeout=6.0)
            return {'ok': code == 200, 'action': target, 'result': data}
        if act in ('droid.camera_on', 'droid.wake', 'camera_on'):
            code, data = self.bridge.gw.call('POST', '/v1/droid/act', {'action': 'camera_on'}, timeout=6.0)
            return {'ok': code == 200, 'action': 'camera_on', 'result': data}
        if act in ('droid.camera_off', 'droid.park', 'camera_off'):
            code, data = self.bridge.gw.call('POST', '/v1/droid/act', {'action': 'camera_off'}, timeout=6.0)
            return {'ok': code == 200, 'action': 'camera_off', 'result': data}
        if act in ('droid.track_toggle', 'track_toggle'):
            st = self.deck_state()
            enabled = not bool(st.get('tracking'))
            code, data = self.bridge.gw.call('POST', '/v1/droid/act', {'action': 'track_person', 'enabled': enabled}, timeout=6.0)
            return {'ok': code == 200, 'action': 'track_person', 'enabled': enabled, 'result': data}
        if act in ('droid.center', 'center'):
            code, data = self.bridge.gw.call('POST', '/v1/droid/act', {'action': 'center'}, timeout=6.0)
            return {'ok': code == 200, 'action': 'center', 'result': data}
        if act in ('droid.look_left', 'look_left'):
            code, data = self.bridge.gw.call('POST', '/v1/droid/act', {'action': 'look_at', 'pan_delta': -25.0}, timeout=6.0)
            return {'ok': code == 200, 'action': 'look_left', 'result': data}
        if act in ('droid.look_right', 'look_right'):
            code, data = self.bridge.gw.call('POST', '/v1/droid/act', {'action': 'look_at', 'pan_delta': 25.0}, timeout=6.0)
            return {'ok': code == 200, 'action': 'look_right', 'result': data}
        if act in ('droid.look_around', 'look_around'):
            code, data = self.bridge.gw.call('POST', '/v1/droid/act', {'action': 'look_around'}, timeout=6.0)
            return {'ok': code == 200, 'action': 'look_around', 'result': data}
        if act in ('deck.settings', 'deck.brightness'):
            if self.native_deck is None:
                return {'ok': False, 'error': 'native_deck_unavailable'}
            allowed_keys = (
                'awake_brightness',
                'idle_brightness',
                'quiet_brightness',
                'wallpaper_path',
                'wallpaper_mode',
                'standby_mode',
                'slideshow_interval_s',
                'wallpaper_gallery',
                'key_layout',
            )
            allowed = {k: params[k] for k in allowed_keys if k in params}
            if params.get('reset_key_layout'):
                from jaeger_hardware import DEFAULT_KEY_LAYOUT
                allowed['key_layout'] = list(DEFAULT_KEY_LAYOUT)
            if 'wallpaper_mode' in allowed:
                wm = str(allowed['wallpaper_mode']).strip().lower()
                if wm in ('auto', 'on', 'off'):
                    self._deck_wallpaper_mode = wm
                    shell.save(deck_wallpaper_mode=wm)
            if 'quiet_start_hour' in params:
                self._quiet_start_override = max(0, min(23, int(params['quiet_start_hour'])))
                shell.save(quiet_start_hour=self._quiet_start_override)
            if 'quiet_end_hour' in params:
                self._quiet_end_override = max(0, min(23, int(params['quiet_end_hour'])))
                shell.save(quiet_end_hour=self._quiet_end_override)
            st_nd = self.native_deck.update_settings(**allowed)
            return {'ok': True, 'action': 'deck.settings', 'native_deck': st_nd}
        if act in ('deck.wallpaper', 'wallpaper', 'deck.wallpaper_mode'):
            req_mode = str(params.get('mode') or '').strip().lower()
            order = ('auto', 'on', 'off')
            if not req_mode:
                idx = order.index(self._deck_wallpaper_mode) if self._deck_wallpaper_mode in order else 0
                req_mode = order[(idx + 1) % len(order)]
            if req_mode not in order:
                return {'ok': False, 'error': f'Invalid wallpaper mode: {req_mode!r}. Use auto, on, or off.'}
            self._deck_wallpaper_mode = req_mode
            shell.save(deck_wallpaper_mode=req_mode)
            st = self.deck_state()
            return {
                'ok': True,
                'action': 'deck.wallpaper',
                'deck_wallpaper_mode': req_mode,
                'deck_wallpaper_visible': bool(st.get('deck_wallpaper_visible')),
                'quiet_hours': bool(st.get('quiet_hours')),
            }
        if act in ('droid.headlights_toggle', 'headlights.toggle', 'headlights'):
            st = self.deck_state()
            hl = st.get('headlights') or {}
            want_on = not bool(hl.get('lit'))
            if want_on and not bool(hl.get('enabled')):
                return {'ok': False, 'error': 'headlights_disabled', 'action': 'droid.headlights_toggle', 'headlights': hl}
            res = self.headlights.set_power(want_on, reason='stream_deck', estop_latched=bool(st.get('estop_latched')))
            return {**res, 'action': 'droid.headlights_toggle'}
        if act in ('droid.headlights_on', 'headlights.on'):
            st = self.deck_state()
            hl = st.get('headlights') or {}
            if not bool(hl.get('enabled')):
                return {'ok': False, 'error': 'headlights_disabled', 'action': 'droid.headlights_on', 'headlights': hl}
            res = self.headlights.set_power(True, reason='stream_deck', estop_latched=bool(st.get('estop_latched')))
            return {**res, 'action': 'droid.headlights_on'}
        if act in ('droid.headlights_off', 'headlights.off'):
            res = self.headlights.set_power(False, reason='stream_deck')
            return {**res, 'action': 'droid.headlights_off'}
        if act in ('droid.wake_ritual', 'wake_ritual', 'c3po_wake', 'droid.first_boot'):
            first_boot = bool(params.get('first_boot')) or act == 'droid.first_boot'
            with_camera = bool(params.get('with_camera')) or act == 'droid.first_boot'
            st_now = self.deck_state()
            estop = bool(st_now.get('estop_latched'))

            # Default wake -> fast, clean Voice Chat Mode (camera/vision/watch stay off until toggled on)
            try:
                if with_camera:
                    self.bridge.gw.call(
                        'POST',
                        '/v1/system/modules',
                        {'modules': {'voice_duplex': True, 'camera_gimbal': True, 'people_recognition': True}},
                        timeout=3.0,
                    )
                else:
                    self.bridge.gw.call('POST', '/v1/system/modules', {'preset': 'voice'}, timeout=3.0)
            except Exception:  # noqa: BLE001
                pass

            # Turn physical Headlights ("I'm Live" lamp) ON if opted in and E-Stop is not latched
            hl_res = None
            if self._is_module_enabled('headlights', default=False):
                hl_res = self.headlights.set_power(True, reason='droid.wake_ritual', estop_latched=estop)

            # Start native Apple hardware AEC full-duplex voice + warm chime + background primary model pre-warm
            try:
                self.bridge.gw.call('POST', '/v1/system/warm', {'keep_alive': '15m'}, timeout=1.5)
            except Exception:  # noqa: BLE001
                pass
            duplex_res = self.host_duplex.start() if not self.host_duplex.running else self.host_duplex.status()
            self.host_duplex.play_wake_chime()

            custom_line = str(params.get('prompt') or '').strip()
            if not with_camera:
                line = custom_line or "Hey, I'm here. What's on your mind?"
                spoken = self.host_duplex.speak_direct(line)
                return {
                    'ok': True,
                    'action': 'droid.wake_ritual',
                    'mode': 'voice_chat',
                    'line': line,
                    'spoken': spoken,
                    'headlights': hl_res,
                    'duplex': duplex_res,
                }

            import time as _t
            # Optional full camera wake ritual (when explicitly requested via with_camera=True / first_boot)
            code_w, wake_d = self.bridge.gw.call('POST', '/v1/droid/act', {'action': 'camera_on'}, timeout=6.0)
            if custom_line:
                self.bridge.gw.call('POST', '/v1/droid/act', {'action': 'track_person', 'enabled': True}, timeout=4.0)
                spoken = self.host_duplex.speak_direct(custom_line)
                return {
                    'ok': code_w == 200,
                    'action': 'droid.wake_ritual',
                    'mode': 'custom',
                    'line': custom_line,
                    'spoken': spoken,
                    'wake': wake_d,
                    'headlights': hl_res,
                    'duplex': duplex_res,
                }

            beat1 = "Hey... okay, I'm here. Give me a second to focus..."
            spoken_1 = self.host_duplex.speak_direct(beat1)
            scan: dict = {'total_faces': 0, 'known_names': [], 'unknown_count': 0, 'faces': []}
            sweep_angles = [None, -18.0, 18.0, 0.0]
            for idx_pan, pan in enumerate(sweep_angles):
                if pan is not None:
                    self.bridge.gw.call('POST', '/v1/droid/act', {'action': 'look_at', 'pan_deg': pan, 'tilt_deg': 2.0}, timeout=3.0)
                    _t.sleep(0.65)
                else:
                    _t.sleep(1.05 if idx_pan == 0 else 0.45)
                st_s, s_data = self.bridge.gw.call('POST', '/v1/droid/people/scan', {'center_on_primary': True}, timeout=5.0)
                if st_s == 200 and isinstance(s_data, dict):
                    scan = s_data
                    if int(scan.get('total_faces') or 0) > 0:
                        break
            self.bridge.gw.call('POST', '/v1/droid/act', {'action': 'track_person', 'enabled': True}, timeout=4.0)
            total_faces = int(scan.get('total_faces') or 0)
            known_names = [str(n) for n in (scan.get('known_names') or []) if str(n).strip()]
            unknown_count = int(scan.get('unknown_count') or 0)
            if total_faces == 0:
                beat2 = "Hmm... I'm looking around and I don't actually see anyone in frame yet. Where are you?"
            elif known_names and unknown_count == 0:
                if len(known_names) == 1:
                    beat2 = f"There you are, {known_names[0]}. How are you doing?"
                else:
                    joined = ', '.join(known_names[:-1]) + f" and {known_names[-1]}"
                    beat2 = f"There you are — hey {joined}. How are you all doing?"
            elif known_names and unknown_count > 0:
                lead = known_names[0]
                if unknown_count == 1:
                    beat2 = f"There you are, {lead}. Looks like you've got company — who's with you?"
                else:
                    beat2 = f"There you are, {lead}. Looks like you've got {unknown_count} new faces with you — who's in the room?"
            elif total_faces == 1:
                beat2 = "There you are. How are you doing?"
            else:
                beat2 = f"There you all are — looks like {total_faces} of you in here. How are you doing? Who am I talking to first?"
            spoken_2 = self.host_duplex.speak_direct(beat2)
            full_line = f"{beat1} {beat2}"
            try:
                sid = self.bridge.session or 'sess_jaeger_chat'
                room_note = str(scan.get('summary') or '').strip()
                self.bridge.gw.call(
                    'POST',
                    f'/v1/sessions/{sid}/messages',
                    {
                        'role': 'assistant',
                        'content': full_line,
                        'metadata': {
                            'source': 'droid.wake_ritual',
                            'room_scan': scan,
                            'room_summary': room_note,
                        },
                    },
                    timeout=2.0,
                )
            except Exception:  # noqa: BLE001
                pass
            return {
                'ok': code_w == 200,
                'action': 'droid.wake_ritual',
                'mode': 'first_boot' if first_boot else 'live_wake',
                'line': full_line,
                'beat1': beat1,
                'beat2': beat2,
                'scan': scan,
                'spoken': {'beat1': spoken_1, 'beat2': spoken_2},
                'wake': wake_d,
                'headlights': hl_res,
                'duplex': duplex_res,
            }
        if act in ('droid.os1_calibration_start', 'os1_calibration'):
            duplex_res = self.host_duplex.start() if not self.host_duplex.running else self.host_duplex.status()
            self.bridge.gw.call('POST', '/v1/droid/act', {'action': 'camera_on'}, timeout=6.0)
            self.bridge.gw.call('POST', '/v1/droid/act', {'action': 'track_person', 'enabled': True}, timeout=4.0)
            prompt = (
                "Begin a warm, understated Her OS1 + B-Bot style first-time operator registration right now. "
                "First call identify_room_people to see who is actually in front of you. "
                "Then speak naturally in 1-2 short sentences (no bullet lists, no robotic jargon): greet whoever is there, "
                "ask for their name so you can remember their face, and over the next few turns gently ask 3-4 quick questions "
                "one at a time (voice vibe, how they want you to partner/challenge them, candor/banter level, autonomy posture). "
                "If you don't have a personal name yet, do NOT default to 'Jaeger' — genuinely think over a grounded, human-sounding name "
                "for yourself (or ask if they have a name in mind) and lock everything in with remember_person and save_operator_calibration."
            )
            res = self.bridge.send({'op': 'text', 'text': prompt})
            return {'ok': True, 'action': 'droid.os1_calibration_start', 'duplex': duplex_res, 'bridge': res}
        if act in ('droid.sleep_mode', 'sleep_mode'):
            import time as _sleep_t
            if params.get('from_agent'):
                # Give the agent's 1-line spoken goodbye a brief moment to start & finish playing cleanly
                wait_start = _sleep_t.monotonic()
                initial_delay = min(3.0, max(0.0, float(params.get('delay_s') or 1.8)))
                if initial_delay > 0:
                    _sleep_t.sleep(initial_delay)
                while self.host_duplex.running and self.host_duplex.is_speaking and (_sleep_t.monotonic() - wait_start) < 6.0:
                    _sleep_t.sleep(0.15)
            self.host_duplex.stop()
            self.watch_live.stop()
            if self.headlights.lit or self._is_module_enabled('headlights', default=False):
                self.headlights.set_power(False, reason='droid.sleep_mode')
            self.bridge.gw.call('POST', '/v1/droid/live-vision/stop', {}, timeout=3.0)
            code_p, park_d = self.bridge.gw.call('POST', '/v1/droid/act', {'action': 'camera_off'}, timeout=6.0)
            try:
                self.bridge.gw.call('POST', '/v1/system/modules', {'preset': 'privacy', 'modules': {'minecraft': False}}, timeout=3.0)
            except Exception:  # noqa: BLE001
                pass
            # Release resident local TTS model (~950 MB MLX) so sleep holds zero heavy resources except WAKE trigger
            voice_sleep = None
            if self.bridge.voice is not None and self.bridge.voice.ready:
                try:
                    voice_sleep = self.bridge.voice.sleep()
                except Exception:  # noqa: BLE001
                    voice_sleep = {'ok': False}
            return {
                'ok': code_p == 200,
                'action': 'droid.sleep_mode',
                'standby': True,
                'park': park_d,
                'voice_sleep': voice_sleep,
                'headlights': self.headlights.status(enabled=self._is_module_enabled('headlights', default=False)),
            }
        if act in ('droid.live_vision_toggle', 'live_vision.toggle'):
            st = self.deck_state()
            ep = '/v1/droid/live-vision/stop' if st.get('live_vision_running') else '/v1/droid/live-vision/start'
            code_lv, lv_d = self.bridge.gw.call('POST', ep, {'interval_s': 4.0}, timeout=5.0)
            return {'ok': code_lv == 200, 'action': 'droid.live_vision_toggle', 'running': not st.get('live_vision_running'), 'result': lv_d}
        if act in ('webui.toggle', 'droid.webui_toggle'):
            self._webui_enabled = not self._webui_enabled
            if self._webui_enabled:
                import webbrowser as _wb
                url = str(params.get('url') or self.url or 'http://127.0.0.1:8799/').strip()
                try:
                    _wb.open(url)
                except Exception:  # noqa: BLE001
                    pass
            return {'ok': True, 'action': 'webui.toggle', 'webui_live': self._webui_enabled}
        if act in ('system.status', 'droid.sysmon'):
            st = self.deck_state()
            r = st.get('resources') or {}
            ins = st.get('inputs') or {}
            live_in = [k for k, v in ins.items() if isinstance(v, dict) and v.get('live')]
            line = (
                f"{st.get('ai_name') or 'Jaeger'} {st.get('unit_id') or ''} "
                f"{'awake' if st.get('droid_awake') else 'in standby'}. "
                f"RAM {r.get('ram_used_gb', 0)} of {int(r.get('ram_total_gb', 32))} gigabytes, "
                f"{r.get('pressure_level', 'nominal')} pressure. "
                f"Active inputs: {', '.join(live_in) if live_in else 'none'}."
            ).strip()
            spoken = self.host_duplex.speak_direct(line) if self.host_duplex.running else None
            return {'ok': True, 'action': 'system.status', 'summary': line, 'spoken': spoken, 'state': st}
        if act in ('droid.snap_note', 'snap_note'):
            prompt = str(params.get('prompt') or 'Look through your camera right now using droid_look and save a concise summary of what you see into memory.').strip()
            res = self.bridge.send({'op': 'text', 'text': prompt})
            return {'ok': True, 'action': 'droid.snap_note', 'bridge': res}
        if act in ('daily.brief', 'brief'):
            prompt = str(params.get('prompt') or 'Give me a concise 3-sentence spoken briefing of my schedule and top reminders today.').strip()
            res = self.bridge.send({'op': 'text', 'text': prompt})
            return {'ok': True, 'action': 'daily.brief', 'bridge': res}
        if act in ('chat.new_topic', 'new_topic'):
            res = self.bridge.send({'op': 'new'})
            return {'ok': True, 'action': 'chat.new_topic', 'bridge': res}
        if act in ('watch.recap', 'recap'):
            prompt = str(params.get('prompt') or 'Use watch_along_recall and give a quick one-sentence recap of what we were just watching.').strip()
            res = self.bridge.send({'op': 'text', 'text': prompt})
            return {'ok': True, 'action': 'watch.recap', 'bridge': res}
        if act == 'watch.toggle':
            if self.watch_live.status().get('running'):
                return self.watch_live.stop()
            pid = int(params.get('pid') or 0)
            if pid <= 1:
                from jaeger_droid import list_audio_playback_processes
                procs = list_audio_playback_processes()
                active = next((p for p in procs if p.get('running_output') and int(p.get('pid') or 0) > 1), None)
                if active is None:
                    return {'ok': False, 'error': 'No active Mac audio playback app detected. Start YouTube/TV playback or pass an explicit PID.'}
                pid = int(active['pid'])
            return self.watch_live.start(pid)
        if act == 'watch.start':
            return self.watch_live.start(int(params.get('pid') or 0))
        if act == 'watch.stop':
            return self.watch_live.stop()
        if act in ('estop.toggle', 'estop', 'estop.restart'):
            # Fail-closed E-Stop: immediately halt audio/vision/camera/headlights, persist everything OFF,
            # blank & release Stream Deck HID, and cleanly restart Jaeger AI.app into WAKE JAEGER standby.
            try:
                if self.host_duplex.running:
                    self.host_duplex.interrupt(defer_gateway=False)
            except Exception:  # noqa: BLE001
                pass
            try:
                self.host_duplex.stop()
            except Exception:  # noqa: BLE001
                pass
            try:
                self.watch_live.stop()
            except Exception:  # noqa: BLE001
                pass
            hl_res = None
            try:
                hl_res = self.headlights.set_power(False, reason='estop')
            except Exception:  # noqa: BLE001
                pass
            try:
                self.bridge.gw.call('POST', '/v1/droid/live-vision/stop', {}, timeout=2.5)
            except Exception:  # noqa: BLE001
                pass
            try:
                self.bridge.gw.call('POST', '/v1/droid/act', {'action': 'camera_off'}, timeout=4.0)
            except Exception:  # noqa: BLE001
                pass
            code, data = self.bridge.gw.call(
                'POST',
                '/v1/system/estop',
                {'active': True, 'reason': str(params.get('reason') or 'estop_reset')},
                timeout=4.0,
            )
            try:
                self.bridge.gw.call(
                    'POST',
                    '/v1/system/modules',
                    {'preset': 'privacy', 'modules': {'minecraft': False}},
                    timeout=3.0,
                )
            except Exception:  # noqa: BLE001
                pass
            if self.native_deck is not None:
                try:
                    self.native_deck.stop()
                except Exception:  # noqa: BLE001
                    pass
            want_restart = params.get('restart') is not False
            restart_info = self._schedule_app_restart(reason='estop') if want_restart else {'scheduled': False, 'reason': 'disabled_by_param'}
            return {
                'ok': code == 200 or bool(restart_info.get('scheduled')),
                'action': 'estop.restart',
                'estop_latched': True,
                'standby_reset': True,
                'restarting': bool(restart_info.get('scheduled')),
                'restart': restart_info,
                'headlights': hl_res,
                'result': data,
            }
        raise ValueError(f'Unknown deck action: {action!r}')

    def _schedule_app_restart(self, *, reason: str = 'estop') -> dict:
        """Spawn a detached macOS restarter that quits Jaeger AI cleanly and reopens it in Wake standby."""
        if os.environ.get('PYTEST_CURRENT_TEST') or os.environ.get('JAEGER_DISABLE_APP_RESTART') == '1':
            return {'scheduled': False, 'reason': 'test_environment'}
        import subprocess
        import sys
        app_candidates = [
            Path.home() / 'Applications/Jaeger AI.app',
            Path('/Applications/Jaeger AI.app'),
        ]
        app_bundle = next((p for p in app_candidates if p.is_dir()), None)
        app_str = str(app_bundle) if app_bundle is not None else ''
        repo_root = str(Path(__file__).resolve().parents[3])
        helper_code = (
            "import os, signal, socket, subprocess, sys, time\n"
            f"app = {app_str!r}\n"
            f"repo = {repo_root!r}\n"
            "my_pid = os.getpid()\n"
            "time.sleep(0.35)\n"
            "def port_open(p):\n"
            "    try:\n"
            "        with socket.create_connection(('127.0.0.1', p), timeout=0.25):\n"
            "            return True\n"
            "    except OSError:\n"
            "        return False\n"
            "def find_pids():\n"
            "    out = subprocess.run(['ps', '-ax', '-o', 'pid=,command='], capture_output=True, text=True).stdout\n"
            "    needles = ('Jaeger AI.app/Contents/MacOS/Jaeger AI', 'jaeger_ai.interfaces.studio', 'jaeger_ai.interfaces.nexus', 'jaeger_ai.core.gateway.server', 'jaeger_ai/interfaces/nexus/voice_worker.py')\n"
            "    pids = []\n"
            "    for line in out.splitlines():\n"
            "        parts = line.strip().split(None, 1)\n"
            "        if len(parts) != 2:\n"
            "            continue\n"
            "        try:\n"
            "            pid = int(parts[0])\n"
            "        except ValueError:\n"
            "            continue\n"
            "        if pid == my_pid:\n"
            "            continue\n"
            "        if any(n in parts[1] for n in needles):\n"
            "            pids.append(pid)\n"
            "    return pids\n"
            "if app:\n"
            "    subprocess.run(['/usr/bin/osascript', '-e', 'tell application \"Jaeger AI\" to quit'], capture_output=True, timeout=3)\n"
            "for pid in find_pids():\n"
            "    try:\n"
            "        os.kill(pid, signal.SIGTERM)\n"
            "    except OSError:\n"
            "        pass\n"
            "deadline = time.monotonic() + 5.0\n"
            "while time.monotonic() < deadline:\n"
            "    if not any(port_open(p) for p in (33418, 8798, 8799)) and not find_pids():\n"
            "        break\n"
            "    time.sleep(0.2)\n"
            "for pid in find_pids():\n"
            "    try:\n"
            "        os.kill(pid, signal.SIGKILL)\n"
            "    except OSError:\n"
            "        pass\n"
            "time.sleep(0.6)\n"
            "if app and os.path.isdir(app):\n"
            "    subprocess.Popen(['/usr/bin/open', '-n', '-a', app], start_new_session=True, close_fds=True)\n"
            "else:\n"
            "    subprocess.Popen([sys.executable, '-B', '-m', 'jaeger_ai.interfaces.nexus'], cwd=repo, start_new_session=True, close_fds=True)\n"
        )
        try:
            subprocess.Popen(
                [sys.executable, '-B', '-c', helper_code],
                start_new_session=True,
                close_fds=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'},
            )
            return {'scheduled': True, 'reason': reason, 'target': app_str or 'module'}
        except OSError as exc:
            return {'scheduled': False, 'reason': reason, 'error': str(exc)}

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
                if path == '/api/modules': return self._json(screen.get_modules())
                if path == '/deck/state': return self._json(screen.deck_state())
                if path == '/deck/settings':
                    return self._json({'ok': True, 'native_deck': screen.native_deck.status() if screen.native_deck else {'owner': 'none'}})
                if path == '/deck/wallpapers':
                    return self._json(screen.list_wallpapers())
                if path.startswith('/deck/wallpaper-file/'):
                    wname = unquote(path.removeprefix('/deck/wallpaper-file/'))
                    wfile = screen.resolve_wallpaper_file(wname)
                    if wfile is None:
                        return self._json({'error': 'Wallpaper not found'}, 404)
                    mime = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp'}.get(wfile.suffix.lower(), 'application/octet-stream')
                    data = wfile.read_bytes()
                    self.send_response(200)
                    self.send_header('Content-Type', mime)
                    self.send_header('Content-Length', str(len(data)))
                    self.send_header('Cache-Control', 'no-store')
                    self.end_headers()
                    self.wfile.write(data)
                    return
                if path == '/duplex/status': return self._json({'ok': True, **screen.host_duplex.status()})
                if path == '/duplex/devices':
                    from jaeger_droid import list_coreaudio_devices
                    return self._json(list_coreaudio_devices())
                if path == '/watch/processes':
                    try:
                        from jaeger_droid import list_audio_playback_processes
                        return self._json({'ok': True, 'processes': list_audio_playback_processes()})
                    except Exception as exc:  # noqa: BLE001
                        return self._json({'ok': False, 'error': str(exc), 'processes': []})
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
                if path == '/agent/live-metrics':
                    return self._json(screen.live_metrics.snapshot(cancel_scope=screen.cancel_scope))
                if path == '/agent/voice/engines':
                    return self._json(screen.voice_engines())
                if path == '/favicon.ico':
                    icon = SCREEN / 'jaeger-mark.svg'
                    if icon.is_file():
                        data = icon.read_bytes()
                        self.send_response(200)
                        self.send_header('Content-Type', 'image/svg+xml')
                        self.send_header('Content-Length', str(len(data)))
                        self.send_header('Cache-Control', 'public, max-age=86400')
                        self.end_headers()
                        self.wfile.write(data)
                    else:
                        self.send_response(204)
                        self.end_headers()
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
                try:
                    super().do_GET()
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def _events(self):
                b = screen.bridge
                q = b.listen()
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
                self.send_header('Cache-Control', 'no-store, no-transform')
                self.send_header('X-Accel-Buffering', 'no')
                self.send_header('Connection', 'close')
                self.end_headers()
                self.close_connection = True
                try:
                    # Flush an immediate initial frame so EventSource transitions out of CONNECTING
                    # without waiting KEEP seconds and proxies deliver headers promptly.
                    self.wfile.write(b'data: {"event":"ping"}\n\n')
                    self.wfile.flush()
                    last_ping = time.monotonic()
                    while True:
                        try:
                            e = q.get(timeout=1.0)
                        except queue.Empty:
                            now = time.monotonic()
                            if now - last_ping >= KEEP:
                                self.wfile.write(b'data: {"event":"ping"}\n\n')
                                self.wfile.flush()
                                last_ping = now
                            continue
                        if e is None:
                            break
                        self.wfile.write(b'data: ' + json.dumps(e, separators=(',', ':')).encode() + b'\n\n')
                        self.wfile.flush()
                        last_ping = time.monotonic()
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
                archive_request = path.startswith('/v1/conversation-archive/')
                if archive_request and (
                    self.client_address[0] not in ('127.0.0.1', '::1')
                    or origin not in (None, f'http://{host}')
                    or self.headers.get('X-Jaeger-Import') != '1'
                    or any(key in self.headers for key in (
                        'Tailscale-User-Login', 'Tailscale-User-Name',
                        'Forwarded', 'X-Forwarded-Host', 'X-Forwarded-For',
                    ))
                ):
                    return self._json({'error': 'Import & Sync requires the local owner'}, 403)
                gw = urlparse(screen.bridge.gw.url)
                if archive_request and gw.hostname not in ('127.0.0.1', 'localhost', '::1'):
                    return self._json({'error': 'Import & Sync will only send data to a local Gateway'}, 403)
                conn_type = http.client.HTTPSConnection if gw.scheme == 'https' else http.client.HTTPConnection
                is_stream = path.startswith('/v1/droid/camera-stream') or path.endswith('/events')
                proxy_timeout = None if is_stream else (600 if path in ('/v1/models/pull', '/v1/models/eval', '/v1/models/roundtable') else 65)
                conn = conn_type(gw.hostname, gw.port, timeout=600 if archive_request else proxy_timeout)
                started = False
                try:
                    length = int(self.headers.get('Content-Length', '0'))
                    if not 0 <= length <= (512 if archive_request else 40) * 1024 * 1024:
                        return self._json({'error': 'Request too large'}, 413)
                    headers = {k: self.headers[k] for k in ('Content-Type', 'Accept', 'Range', 'Last-Event-ID')
                               if k in self.headers}
                    token = screen.bridge.gw._req('GET', '/health').get_header('Authorization')
                    if token and not archive_request:
                        headers['Authorization'] = token
                    if archive_request:
                        for key in ('X-Jaeger-Import', 'X-Jaeger-Export-SHA256'):
                            if key in self.headers:
                                headers[key] = self.headers[key]
                        headers['Content-Length'] = str(length)

                        def upload_chunks():
                            remaining = length
                            while remaining:
                                chunk = self.rfile.read(min(remaining, 256 * 1024))
                                if not chunk:
                                    raise OSError('Incomplete archive upload')
                                remaining -= len(chunk)
                                yield chunk

                        body = upload_chunks() if length else None
                    else:
                        body = self.rfile.read(length) if length else None
                    conn.request(self.command, path, body, headers)
                    response = conn.getresponse()
                    self.send_response(response.status)
                    for k in ('Content-Type', 'Content-Length', 'Content-Range', 'Cache-Control', 'Content-Disposition', 'X-Content-Type-Options'):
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

            def do_PUT(self):
                path = urlparse(self.path).path
                if path.startswith(('/workspace-api/', '/v1/')):
                    return self.workspace_api()
                return self._json({'error': 'No such route'}, 404)

            def do_PATCH(self):
                path = urlparse(self.path).path
                if path.startswith(('/workspace-api/', '/v1/')):
                    return self.workspace_api()
                return self._json({'error': 'No such route'}, 404)

            def do_DELETE(self):
                path = urlparse(self.path).path
                if path.startswith(('/workspace-api/', '/v1/')):
                    return self.workspace_api()
                return self._json({'error': 'No such route'}, 404)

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
                    if path == '/agent/steer': return self._json(screen.bridge.send({'op': 'steer', 'text': str(body.get('text', ''))[:4000], 'existing_only': body.get('existing_only') is True}))
                    if path == '/agent/text': return self._json(screen.bridge.send({'op': 'text', 'text': str(body.get('text', ''))[:4000]}))
                    elif path == '/agent/message':
                        # text plus attached pictures (data URLs); images go to the Gateway's vision model
                        imgs = [str(i) for i in (body.get('images') or []) if isinstance(i, str)][:6]
                        return self._json(screen.bridge.send({'op': 'text', 'text': str(body.get('text', ''))[:4000], 'images': imgs}))
                    elif path == '/agent/interrupt':
                        if screen.host_duplex.running:
                            return self._json(screen.host_duplex.interrupt())
                        new_gen = screen.cancel_scope.cancel()
                        screen.live_metrics.record('barge_in', generation=new_gen)
                        voice = getattr(screen.bridge, 'voice', None)
                        if voice is not None and hasattr(voice, 'cancel_tts'):
                            threading.Thread(target=voice.cancel_tts, name='jaeger-browser-cancel-tts', daemon=True).start()
                        res = screen.bridge.send({'op': 'interrupt', 'reason': 'Voice barge-in'})
                        return self._json({**(res if isinstance(res, dict) else {'ok': True}), 'generation': new_gen})
                    elif path == '/duplex/start':
                        return self._json(screen.host_duplex.start())
                    elif path == '/duplex/stop':
                        return self._json(screen.host_duplex.stop())
                    elif path == '/duplex/toggle':
                        return self._json(screen.host_duplex.toggle())
                    elif path == '/agent/new': screen.bridge.send({'op': 'new'})
                    elif path == '/agent/face': return self._json(screen.wear(str(body.get('id', ''))))
                    elif path == '/agent/voice/engine':
                        return self._json(screen.set_voice_engine(
                            str(body.get('engine') or 'auto'),
                            voice=str(body.get('voice') or '').strip() or None,
                            instruct=str(body['instruct']) if 'instruct' in body and body['instruct'] is not None else None,
                            ref_audio=str(body['ref_audio']) if 'ref_audio' in body and body['ref_audio'] is not None else None,
                            test_phrase=str(body.get('test_phrase') or '').strip(),
                        ))
                    elif path == '/agent/speak':
                        gen = body.get('generation')
                        text = str(body.get('text', ''))[:4000]
                        req_engine = str(body.get('engine') or '').strip() or None
                        if req_engine is None and isinstance(gen, int):
                            req_engine = screen.host_duplex._duplex_tts_engine()
                        result = screen.speak(
                            text,
                            voice=body.get('voice'),
                            generation=int(gen) if isinstance(gen, int) else None,
                            engine=req_engine,
                        )
                        if result.get('pcm'):
                            screen.host_duplex.own_voice_guard.record_assistant_speech(text)
                            watch_live = getattr(screen, 'watch_live', None)
                            if watch_live is not None and getattr(watch_live, 'running', False):
                                try:
                                    screen.bridge.gw.call('POST', '/v1/watch/room-check',
                                                          {'assistant_playback': text}, timeout=0.35)
                                except (RuntimeError, OSError):
                                    pass
                        return self._json(result)
                    elif path == '/agent/turn-check':
                        return self._json(screen.smart_turn.evaluate_pcm16(str(body.get('pcm', '')), trailing_silence_ms=float(body.get('trailing_silence_ms') or 0.0)))
                    elif path in ('/agent/audio', '/agent/transcribe'):
                        gen = screen.cancel_scope.generation
                        raw_heard = screen.transcribe(str(body.get('pcm', '')))
                        heard = host_duplex._clean_transcript_for_chat(raw_heard) if path == '/agent/audio' else raw_heard.strip()
                        filtered_reason = ''
                        if heard:
                            if screen.cancel_scope.is_stale(gen):
                                return self._json({'heard': '', 'filtered': 'stale_utterance'})
                            own = screen.host_duplex.own_voice_guard.check_candidate(heard)
                            if own.is_own_voice:
                                screen.live_metrics.record('own_voice_rejected', similarity=own.similarity)
                                return self._json({'heard': '', 'filtered': 'own_voice_filtered'})
                            watch_live = getattr(screen, 'watch_live', None)
                            if watch_live is not None and getattr(watch_live, 'running', False):
                                st_chk, chk = screen.bridge.gw.call('POST', '/v1/watch/room-check', {'text': heard}, timeout=0.35)
                                if st_chk == 200 and isinstance(chk, dict) and chk.get('accepted') is False:
                                    filtered_reason = str(chk.get('reason') or 'speaker_bleed_filtered')
                                    screen.live_metrics.record('room_bleed_filtered', text=heard[:120], overlap=chk.get('overlap_ratio'))
                            if not filtered_reason and path == '/agent/audio':
                                if screen.cancel_scope.is_stale(gen):
                                    return self._json({'heard': '', 'filtered': 'stale_utterance'})
                                gen = screen.cancel_scope.new_response()
                                screen.bridge.send({
                                    'op': 'text',
                                    'text': heard,
                                    'voice_mode': True,
                                    'multitask_strategy': 'interrupt',
                                })
                        out = {'heard': '' if filtered_reason else heard, 'generation': gen}
                        if filtered_reason:
                            out['filtered'] = filtered_reason
                        return self._json(out)
                    elif path == '/api/modules':
                        return self._json(screen.set_modules(body))
                    elif path == '/deck/settings':
                        return self._json(screen.deck_action('deck.settings', body))
                    elif path == '/deck/wallpapers':
                        return self._json(screen.upload_wallpaper(body))
                    elif path == '/deck/wallpapers/delete':
                        return self._json(screen.delete_wallpaper(str(body.get('name') or '')))
                    elif path == '/deck/action':
                        return self._json(screen.deck_action(str(body.get('action') or ''), body.get('args') or {}))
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

